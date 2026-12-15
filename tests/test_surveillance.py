"""Tests des dossiers surveillés, des fichiers en ligne et des causes d'échec.

Ils protègent les apports de la version 1.2.0 :

1. **Les fichiers OneDrive « en ligne uniquement » ne sont jamais ouverts.**
   Les ouvrir forcerait leur téléchargement : c'était la première cause de
   consommation sur une arborescence d'étude.
2. **La liste des dossiers surveillés se modifie à chaud**, sans redémarrage,
   et un dossier introuvable ne bloque pas les autres.
3. **Un échec a une cause lisible**, et n'est plus retenté indéfiniment.
4. **Les réglages de scrutation ont un plancher**, qui s'impose aussi aux
   installations existantes.

Le moteur OCR est simulé (voir ``test_ressources``).

Lancement : python tests/test_surveillance.py   (ou pytest tests/)
"""

from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# Installe le moteur OCR simulé et fournit les PDF de test.
from tests.test_ressources import _OCR_CALLS, _Exceptions, _make_pdfs  # noqa: E402

import ocrmypdf  # noqa: E402  (le module simulé)

from scribe import causes, cloud, control, folders  # noqa: E402
from scribe.config import Config, load_config  # noqa: E402
from scribe.problems import ProblemStore  # noqa: E402
from scribe.state import ProcessedStore  # noqa: E402
from scribe.status import StatusReporter  # noqa: E402
from scribe.watcher import OcrService  # noqa: E402
import scribe.watcher as watcher  # noqa: E402


class _Banc:
    """Un poste jetable : dossier de données + dossiers surveillés."""

    def __init__(self, *noms: str) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="scribe-test-")).resolve()
        self.data = self.root / "donnees"
        self.data.mkdir()
        self.dossiers = {}
        for nom in noms or ("surveille",):
            d = self.root / nom
            d.mkdir()
            _make_pdfs(d)           # scan.pdf (image) + acte.pdf (textuel)
            self.dossiers[nom] = d
        premier = next(iter(self.dossiers.values()))
        self.config = Config(watch_dir=premier, stable_seconds=1,
                             poll_interval=1, rescan_seconds=0)
        self.store = ProcessedStore(self.root / "registre.json")
        self.problems = ProblemStore(self.data / "erreurs.json")
        self._n = 0

    def service(self) -> tuple[OcrService, Path]:
        self._n += 1
        chemin = self.root / f"status-{self._n}.json"
        self.reporter = StatusReporter(chemin, flush_interval=0.2)
        return OcrService(self.config, self.store, self.reporter,
                          control_dir=self.data, problems=self.problems), chemin

    def cycle(self) -> dict:
        """Un passage complet (--once) ; renvoie l'état publié."""
        service, chemin = self.service()
        service.run_once()
        self.reporter.stop()
        return json.loads(chemin.read_text(encoding="utf-8"))

    def fin(self) -> None:
        self.store.stop()


def _attendre(condition, delai: float = 20.0) -> bool:
    limite = time.monotonic() + delai
    while time.monotonic() < limite:
        if condition():
            return True
        time.sleep(0.1)
    return False


class _OcrDefaillant:
    """Remplace le moteur simulé par un moteur qui lève une exception."""

    def __init__(self, exc: BaseException) -> None:
        self._exc = exc

    def __enter__(self):
        self._normal = ocrmypdf.ocr

        def _echec(source, dest, **kwargs):
            _OCR_CALLS.append(kwargs)
            raise self._exc

        ocrmypdf.ocr = _echec
        return self

    def __exit__(self, *exc) -> None:
        ocrmypdf.ocr = self._normal


class _EnLigne:
    """Fait passer certains fichiers pour des coquilles OneDrive."""

    def __init__(self, *noms: str) -> None:
        self._noms = set(noms)

    def __enter__(self):
        self._normal = cloud.is_online_only
        cloud.is_online_only = lambda path, st=None: Path(path).name in self._noms
        return self

    def __exit__(self, *exc) -> None:
        cloud.is_online_only = self._normal


# --- fichiers en ligne -----------------------------------------------------
def test_les_attributs_windows_des_fichiers_en_ligne_sont_reconnus():
    assert cloud.attributes_online_only(0x400000), "RECALL_ON_DATA_ACCESS"
    assert cloud.attributes_online_only(0x40000), "RECALL_ON_OPEN"
    assert cloud.attributes_online_only(0x1000), "OFFLINE"
    # Fichier local ordinaire (ARCHIVE), et fichier « toujours conserver sur
    # cet appareil » (PINNED) : présents sur le disque, donc à traiter.
    assert not cloud.attributes_online_only(0x20)
    assert not cloud.attributes_online_only(0x20 | 0x80000)


def test_un_fichier_en_ligne_n_est_jamais_ouvert():
    """Le cœur du correctif : ouvrir le fichier le ferait télécharger."""
    banc = _Banc()
    scan = banc.dossiers["surveille"] / "scan.pdf"
    ouverts: list[str] = []

    # Toute ouverture du fichier en ligne — par quelque module que ce soit —
    # est interceptée : empreinte du registre, recherche de couche texte, OCR.
    import builtins
    import pikepdf
    open_normal, pike_normal = builtins.open, pikepdf.Pdf.open
    path_open_normal = Path.open

    def _espion(fichier, *a, **k):
        if str(fichier).endswith("scan.pdf"):
            ouverts.append(str(fichier))
        return open_normal(fichier, *a, **k)

    def _espion_path(self, *a, **k):
        if self.name == "scan.pdf":
            ouverts.append(str(self))
        return path_open_normal(self, *a, **k)

    def _espion_pike(fichier, *a, **k):
        if str(fichier).endswith("scan.pdf"):
            ouverts.append(str(fichier))
        return pike_normal(fichier, *a, **k)

    builtins.open, Path.open, pikepdf.Pdf.open = _espion, _espion_path, _espion_pike
    _OCR_CALLS.clear()
    try:
        with _EnLigne("scan.pdf"):
            etat = banc.cycle()
    finally:
        builtins.open, Path.open, pikepdf.Pdf.open = (
            open_normal, path_open_normal, pike_normal)

    assert ouverts == [], f"le fichier en ligne a été ouvert : {ouverts}"
    assert len(_OCR_CALLS) == 0, "un fichier en ligne est parti à l'OCR"
    assert etat["online"] == 1, "le fichier en ligne n'est pas compté"
    assert etat["total"] == 1, "seul le PDF local devait être examiné"
    assert scan.exists()
    banc.fin()


def test_un_fichier_devenu_local_est_traite_au_passage_suivant():
    banc = _Banc()
    with _EnLigne("scan.pdf"):
        banc.cycle()

    _OCR_CALLS.clear()
    etat = banc.cycle()          # le fichier est maintenant sur le disque

    assert etat["ocr"] == 1, "le fichier redevenu local n'a pas été océrisé"
    assert etat["online"] == 0
    banc.fin()


def test_un_fichier_passe_en_ligne_pendant_l_attente_n_est_pas_traite():
    """« Libérer de l'espace » entre la mise en file et le traitement."""
    banc = _Banc()
    service, chemin = banc.service()
    scan = banc.dossiers["surveille"] / "scan.pdf"
    service._sync_folders()
    assert str(scan) in service._pending, "le scan devait être en file"

    _OCR_CALLS.clear()
    with _EnLigne("scan.pdf"):
        service.run_once()
    banc.reporter.stop()

    assert len(_OCR_CALLS) == 0, "un fichier passé en ligne a été océrisé"
    banc.fin()


# --- dossiers surveillés ---------------------------------------------------
def test_la_liste_de_dossiers_refuse_les_doublons_et_les_imbrications():
    base = str(Path(tempfile.mkdtemp(prefix="scribe-dossiers-")))
    parent, enfant, autre = base + "/Etude", base + "/Etude/Ventes", base + "/Scan"

    assert folders.check_addition([parent], enfant) == ("couvert", [parent])
    assert folders.check_addition([parent], parent)[0] == "couvert"
    assert folders.check_addition([enfant, autre], parent) == ("englobe", [enfant])
    assert folders.check_addition([parent], autre) == ("ok", [])
    # Un nom qui commence pareil n'est pas un sous-dossier.
    assert folders.check_addition([parent], base + "/Etude2") == ("ok", [])

    assert folders.add([enfant, autre], parent) == [autre, parent]
    assert folders.add([parent], enfant) == [parent]
    assert folders.simplify([enfant, parent, autre, parent]) == [parent, autre]
    assert folders.remove([parent, autre], parent) == [autre]


def test_la_liste_de_dossiers_survit_a_un_aller_retour_sur_disque():
    data = Path(tempfile.mkdtemp(prefix="scribe-dossiers-"))
    assert folders.load(data) is None, "pas de fichier : c'est config.toml qui fait foi"

    folders.save(data, ["C:/Etude/Scan", "C:/Etude/Dossiers"])
    assert folders.load(data) == ["C:/Etude/Scan", "C:/Etude/Dossiers"]

    folders.save(data, [])
    assert folders.load(data) == [], "une liste vide est une liste valable"

    folders.file_path(data).write_text("{ illisible", encoding="utf-8")
    assert folders.load(data) is None


def test_sans_liste_c_est_le_dossier_de_config_toml_qui_est_surveille():
    banc = _Banc("a", "b")       # config.watch_dir = a
    etat = banc.cycle()

    assert [f["path"] for f in etat["folders"]] == [str(banc.dossiers["a"])]
    assert etat["ocr"] == 1, "seul le dossier de config.toml devait être traité"
    banc.fin()


def test_plusieurs_dossiers_listes_sont_tous_traites():
    banc = _Banc("a", "b", "c")
    folders.save(banc.data, [str(banc.dossiers["b"]), str(banc.dossiers["c"])])
    _OCR_CALLS.clear()
    etat = banc.cycle()

    assert etat["ocr"] == 2, "les deux dossiers listés devaient être traités"
    assert len(_OCR_CALLS) == 2
    assert {f["path"] for f in etat["folders"]} == {
        str(banc.dossiers["b"]), str(banc.dossiers["c"])}
    # Le dossier « a » n'est plus listé : il n'a pas été touché.
    assert not banc.store.is_processed(banc.dossiers["a"] / "scan.pdf")
    banc.fin()


def test_un_dossier_introuvable_est_signale_sans_bloquer_les_autres():
    banc = _Banc("a")
    absent = str(banc.root / "disque-debranche")
    folders.save(banc.data, [absent, str(banc.dossiers["a"])])
    etat = banc.cycle()

    par_chemin = {f["path"]: f["ok"] for f in etat["folders"]}
    assert par_chemin[absent] is False, "le dossier absent n'est pas signalé"
    assert par_chemin[str(banc.dossiers["a"])] is True
    assert etat["ocr"] == 1, "le dossier présent devait être traité malgré l'absent"
    banc.fin()


def test_un_dossier_ajoute_ou_retire_est_pris_en_compte_sans_redemarrage():
    banc = _Banc("a", "b")
    folders.save(banc.data, [str(banc.dossiers["a"])])
    service, chemin = banc.service()

    tick_normal = watcher._TICK
    watcher._TICK = 0.2
    fil = threading.Thread(target=service.run, daemon=True)
    fil.start()
    try:
        scan_a = banc.dossiers["a"] / "scan.pdf"
        scan_b = banc.dossiers["b"] / "scan.pdf"
        assert _attendre(lambda: banc.store.is_processed(scan_a)), \
            "le dossier initial n'a pas été traité"
        assert not banc.store.is_processed(scan_b)

        # Ajout à chaud, comme le fait la fenêtre de Scribe.
        folders.save(banc.data, [str(banc.dossiers["a"]), str(banc.dossiers["b"])])
        assert _attendre(lambda: banc.store.is_processed(scan_b)), \
            "le dossier ajouté n'a pas été pris en compte sans redémarrage"

        # Retrait à chaud : un nouveau PDF déposé là ne doit plus être traité.
        folders.save(banc.data, [str(banc.dossiers["a"])])
        assert _attendre(lambda: service._folders == [str(banc.dossiers["a"])]), \
            "le dossier retiré est toujours surveillé"
        modele, _ = _make_pdfs(banc.root)     # un scan vierge, hors surveillance
        (banc.dossiers["b"] / "nouveau.pdf").write_bytes(modele.read_bytes())
        (banc.dossiers["a"] / "nouveau.pdf").write_bytes(modele.read_bytes())
        assert _attendre(
            lambda: banc.store.is_processed(banc.dossiers["a"] / "nouveau.pdf")), \
            "un PDF déposé dans le dossier encore surveillé n'a pas été traité"
        assert not banc.store.is_processed(banc.dossiers["b"] / "nouveau.pdf"), \
            "un PDF déposé dans le dossier retiré a été traité"
    finally:
        watcher._TICK = tick_normal
        service.stop()
        fil.join(timeout=10)
        banc.reporter.stop()
        banc.fin()


def test_un_fichier_en_file_d_un_dossier_retire_n_est_pas_traite():
    banc = _Banc("a")
    folders.save(banc.data, [str(banc.dossiers["a"])])
    service, chemin = banc.service()
    service._sync_folders()              # scan.pdf est en file
    folders.save(banc.data, [])          # … puis le dossier est retiré
    service._sync_folders()

    _OCR_CALLS.clear()
    service.run_once()
    banc.reporter.stop()

    assert len(_OCR_CALLS) == 0, "un fichier d'un dossier retiré a été océrisé"
    banc.fin()


# --- causes d'échec --------------------------------------------------------
def test_chaque_exception_est_rangee_dans_la_bonne_cause():
    class DigitalSignatureError(Exception):
        pass

    class InputFileError(Exception):
        pass

    class PdfError(Exception):
        pass

    verrou = PermissionError(13, "Permission denied")
    plein = OSError(28, "No space left on device")
    partage = OSError(22, "utilisé par un autre processus")
    partage.winerror = 32
    nuage = OSError(22, "fournisseur de fichiers cloud non démarré")
    nuage.winerror = 362

    attendu = [
        (DigitalSignatureError("signed"), causes.SIGNE),
        (_Exceptions.EncryptedPdfError("mot de passe"), causes.PROTEGE),
        (InputFileError("not a PDF"), causes.ENDOMMAGE),
        (PdfError("damaged"), causes.ENDOMMAGE),
        (_Exceptions.MissingDependencyError("tesseract"), causes.MOTEUR_ABSENT),
        (verrou, causes.VERROUILLE),
        (partage, causes.VERROUILLE),
        (plein, causes.DISQUE_PLEIN),
        (nuage, causes.NUAGE),
        (RuntimeError("OCRmyPDF a renvoyé le code 15"), causes.INCONNUE),
    ]
    for exc, cause in attendu:
        obtenue, detail = causes.classify(exc)
        assert obtenue is cause, f"{exc!r} rangée en « {obtenue.code} »"
        assert type(exc).__name__ in detail

    for cause in causes.ALL:
        assert cause.label and cause.solution, f"{cause.code} : libellé ou solution vide"


def test_un_pdf_signe_est_laisse_intact_et_n_est_pas_une_erreur():
    class DigitalSignatureError(Exception):
        pass

    banc = _Banc()
    scan = banc.dossiers["surveille"] / "scan.pdf"
    avant = scan.read_bytes()
    with _OcrDefaillant(DigitalSignatureError("signed")):
        etat = banc.cycle()

    assert etat["errors"] == 0, "un PDF signé ne doit pas être compté en erreur"
    assert etat["problems"] == [], "un PDF signé n'a pas à être signalé"
    assert scan.read_bytes() == avant, "le PDF signé a été modifié"
    assert banc.store.is_processed(scan), "il serait retenté à chaque analyse"
    banc.fin()


def test_un_pdf_endommage_est_explique_et_n_est_plus_retente():
    """Sans mémoire des échecs, il relançait l'OCR à chaque analyse complète."""
    class InputFileError(Exception):
        pass

    banc = _Banc()
    scan = banc.dossiers["surveille"] / "scan.pdf"
    with _OcrDefaillant(InputFileError("pas un PDF valide")):
        etat = banc.cycle()

        assert etat["errors"] == 1
        (probleme,) = etat["problems"]
        assert probleme["file"] == "scan.pdf"
        assert probleme["label"] == causes.ENDOMMAGE.label
        assert probleme["solution"], "aucune conduite à tenir n'est proposée"
        assert "pas un PDF valide" in probleme["detail"]
        assert probleme["auto_retry"] is False

        _OCR_CALLS.clear()
        etat = banc.cycle()
        assert len(_OCR_CALLS) == 0, "le PDF endommagé a été retenté pour rien"
        assert len(etat["problems"]) == 1, "l'échec doit rester affiché"

    # Le registre des échecs survit à un redémarrage.
    assert ProblemStore(banc.data / "erreurs.json").count() == 1

    # Le fichier est remplacé (nouvelle numérisation) : il repart au traitement.
    scan.write_bytes(scan.read_bytes() + b"\n% nouvelle numerisation\n")
    _OCR_CALLS.clear()
    etat = banc.cycle()
    assert etat["ocr"] == 1, "le fichier remplacé n'a pas été retraité"
    assert etat["problems"] == [], "l'échec résolu est toujours affiché"
    banc.fin()


def test_reessayer_et_ne_plus_signaler():
    class InputFileError(Exception):
        pass

    banc = _Banc()
    with _OcrDefaillant(InputFileError("illisible")):
        (probleme,) = banc.cycle()["problems"]
    cle = probleme["key"]

    # « Ne plus signaler » : l'échec disparaît de la liste, sans nouvel essai.
    assert control.post_request(banc.data, control.ACTION_IGNORE, cle)
    service, chemin = banc.service()
    service._sync_folders()
    service._tick()
    _OCR_CALLS.clear()
    service.run_once()
    banc.reporter.stop()
    etat = json.loads(chemin.read_text(encoding="utf-8"))
    assert etat["problems"] == [], "l'échec ignoré est toujours signalé"
    assert len(_OCR_CALLS) == 0, "« Ne plus signaler » a relancé un traitement"
    assert control.take_requests(banc.data) == [], "la demande n'a pas été retirée"

    # « Réessayer » : le fichier repart, même sans avoir changé.
    assert control.post_request(banc.data, control.ACTION_RETRY, cle)
    service, chemin = banc.service()
    service._sync_folders()
    service._tick()
    _OCR_CALLS.clear()
    service.run_once()
    banc.reporter.stop()
    etat = json.loads(chemin.read_text(encoding="utf-8"))
    assert etat["ocr"] == 1, "« Réessayer » n'a pas relancé le traitement"
    assert etat["problems"] == []
    banc.fin()


def test_un_fichier_verrouille_est_retente_automatiquement_mais_pas_en_boucle():
    banc = _Banc()
    with _OcrDefaillant(PermissionError(13, "Permission denied")):
        (probleme,) = banc.cycle()["problems"]
        assert probleme["label"] == causes.VERROUILLE.label
        assert probleme["auto_retry"] is True

        # Pas de nouvel essai avant l'échéance : sinon chaque scrutation
        # relancerait l'OCR sur le fichier verrouillé.
        _OCR_CALLS.clear()
        banc.cycle()
        assert len(_OCR_CALLS) == 0, "nouvel essai avant l'échéance"
        assert banc.problems.due() == []

    # Échéance atteinte : le service le reprend de lui-même.
    for entree in banc.problems._data.values():
        entree["next_try"] = time.time() - 1
    service, chemin = banc.service()
    service._sync_folders()
    assert len(banc.problems.due()) == 1
    service._tick()
    service.run_once()
    banc.reporter.stop()
    etat = json.loads(chemin.read_text(encoding="utf-8"))
    assert etat["ocr"] == 1, "le nouvel essai automatique n'a pas eu lieu"
    assert etat["problems"] == []
    banc.fin()


def test_un_echec_au_remplacement_ne_laisse_pas_de_fichier_temporaire():
    """L'original est verrouillé au moment du remplacement final."""
    import shutil

    banc = _Banc()
    move_normal = shutil.move

    def _verrou(src, dst, *a, **k):
        raise PermissionError(13, "Permission denied")

    shutil.move = _verrou
    try:
        etat = banc.cycle()
    finally:
        shutil.move = move_normal

    restes = sorted(p.name for p in banc.dossiers["surveille"].iterdir())
    assert restes == ["acte.pdf", "scan.pdf"], f"fichier abandonné : {restes}"
    assert etat["problems"][0]["label"] == causes.VERROUILLE.label
    banc.fin()


def test_un_fichier_vide_est_signale_sans_bloquer_le_traitement():
    banc = _Banc()
    (banc.dossiers["surveille"] / "vide.pdf").write_bytes(b"")
    debut = time.monotonic()
    etat = banc.cycle()

    assert time.monotonic() - debut < 30, "un fichier vide a bloqué le traitement"
    labels = [p["label"] for p in etat["problems"]]
    assert labels == [causes.VIDE.label]
    assert etat["ocr"] == 1, "le scan valide devait tout de même être traité"
    banc.fin()


def test_le_disque_plein_met_scribe_en_pause_avec_le_motif():
    banc = _Banc()
    with _OcrDefaillant(OSError(28, "No space left on device")):
        etat = banc.cycle()

    assert control.is_paused(banc.data), "Scribe aurait dû se mettre en pause"
    assert etat["paused"] is True
    assert etat["pause_reason"] == causes.DISQUE_PLEIN.label
    assert etat["problems"][0]["label"] == causes.DISQUE_PLEIN.label
    control.set_paused(banc.data, False)
    banc.fin()


# --- réglages --------------------------------------------------------------
def test_les_planchers_s_imposent_aux_configurations_existantes():
    dossier = Path(tempfile.mkdtemp(prefix="scribe-config-"))
    fichier = dossier / "config.toml"

    # Ce qu'un poste installé en 1.1.0 porte en toutes lettres.
    fichier.write_text(
        'watch_dir = "C:/absent"\npoll_interval = 15\nrescan_seconds = 1800\n',
        encoding="utf-8")
    config = load_config(fichier)
    assert config.poll_interval == 60, "la scrutation doit passer à 60 s"
    assert config.rescan_seconds == 7200, "l'analyse complète doit passer à 2 h"

    # Des valeurs plus prudentes sont respectées ; 0 désactive toujours.
    fichier.write_text(
        'watch_dir = "C:/absent"\npoll_interval = 300\nrescan_seconds = 0\n',
        encoding="utf-8")
    config = load_config(fichier)
    assert config.poll_interval == 300
    assert config.rescan_seconds == 0

    # Valeurs par défaut.
    fichier.write_text('watch_dir = "C:/absent"\n', encoding="utf-8")
    config = load_config(fichier)
    assert (config.poll_interval, config.rescan_seconds) == (60, 7200)


def test_un_dossier_absent_dans_config_toml_n_empeche_plus_le_demarrage():
    dossier = Path(tempfile.mkdtemp(prefix="scribe-config-"))
    fichier = dossier / "config.toml"
    fichier.write_text('watch_dir = "Z:/disque-debranche"\n', encoding="utf-8")
    assert load_config(fichier).watch_dir == Path("Z:/disque-debranche")


def test_sans_dossier_configure_scribe_ne_surveille_rien():
    """L'installeur ne demande plus de dossier : watch_dir peut être vide.

    Le piège : Path("") désigne le dossier COURANT. Scribe ne doit surtout pas
    se mettre à océriser le dossier d'où il a été lancé.
    """
    import os

    dossier = Path(tempfile.mkdtemp(prefix="scribe-config-"))
    fichier = dossier / "config.toml"
    for contenu in ('watch_dir = ""\n', 'languages = ["fra"]\n'):
        fichier.write_text(contenu, encoding="utf-8")
        assert load_config(fichier).watch_dir is None, contenu

    banc = _Banc()
    banc.config.watch_dir = None
    ici = os.getcwd()
    os.chdir(banc.dossiers["surveille"])     # un dossier courant plein de PDF
    _OCR_CALLS.clear()
    try:
        etat = banc.cycle()
    finally:
        os.chdir(ici)

    assert etat["folders"] == [], "aucun dossier ne devait être surveillé"
    assert etat["total"] == 0 and len(_OCR_CALLS) == 0, \
        "Scribe a traité le dossier courant alors que rien n'était configuré"
    banc.fin()


def test_init_config_sans_dossier_ecrit_une_configuration_valable():
    from scribe import __main__ as principal
    from scribe import paths

    dossier = Path(tempfile.mkdtemp(prefix="scribe-config-"))
    normal = paths.data_dir
    paths.data_dir = lambda: dossier
    try:
        assert principal.main(["--init-config"]) == 0
    finally:
        paths.data_dir = normal

    config = load_config(dossier / "config.toml")
    assert config.watch_dir is None
    assert (config.poll_interval, config.rescan_seconds) == (60, 7200)


def _main() -> int:
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    echecs = 0
    for test in tests:
        try:
            test()
        except AssertionError as exc:
            echecs += 1
            print(f"ÉCHEC   {test.__name__}\n        {exc}")
        else:
            print(f"OK      {test.__name__}")
    print(f"\n{len(tests) - echecs}/{len(tests)} test(s) réussi(s).")
    return 1 if echecs else 0


if __name__ == "__main__":
    raise SystemExit(_main())
