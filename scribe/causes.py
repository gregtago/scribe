"""Causes d'échec : dire en clair ce qui s'est passé, et quoi faire.

Jusqu'ici un fichier en échec apparaissait sous la seule mention « erreur »,
la cause n'étant lisible que dans le journal, en termes techniques. Et comme
rien n'était mémorisé, le même fichier était retenté à chaque analyse
complète, indéfiniment : un PDF illisible relançait un OCR complet des
dizaines de fois par jour.

Chaque échec est désormais rangé dans une **cause**, qui porte :

- un libellé lisible ;
- une conduite à tenir ;
- une **nature**, qui décide de la suite :

  ============  ==========================================================
  ``normal``    Ce n'est pas un problème (PDF signé, protégé). Le fichier
                est laissé intact et considéré comme traité.
  ``passager``  Devrait se résoudre seul (fichier ouvert ailleurs, copie en
                cours). Nouvel essai automatique, de plus en plus espacé.
  ``probleme``  Demande une intervention. Plus aucun essai tant que le
                fichier n'a pas changé ou qu'on ne l'a pas demandé.
  ``bloquant``  Tous les fichiers échoueraient de la même façon (disque
                plein, moteur absent). Scribe se met en pause.
  ============  ==========================================================

Les exceptions d'OCRmyPDF sont reconnues par leur NOM de classe : leur
emplacement a changé d'une version à l'autre, pas leur nom.
"""

from __future__ import annotations

import errno
from dataclasses import dataclass

NORMAL = "normal"
PASSAGER = "passager"
PROBLEME = "probleme"
BLOQUANT = "bloquant"


@dataclass(frozen=True)
class Cause:
    code: str        # identifiant stable (registre, tests)
    label: str       # ce qui s'est passé
    solution: str    # ce qu'il convient de faire
    kind: str        # normal | passager | probleme | bloquant


SIGNE = Cause(
    "signe",
    "PDF signé électroniquement",
    "Rien à faire. Scribe laisse ce document intact : y ajouter une couche "
    "texte invaliderait sa signature.",
    NORMAL,
)
PROTEGE = Cause(
    "protege",
    "PDF protégé par un mot de passe",
    "Rien à faire. Scribe ne peut pas lire ce document et le laisse intact. "
    "Pour le rendre recherchable, enregistrez-en une copie sans protection.",
    NORMAL,
)
VERROUILLE = Cause(
    "verrouille",
    "Fichier ouvert dans un autre logiciel, ou accès refusé",
    "Fermez le document s'il est ouvert (lecteur PDF, logiciel de rédaction). "
    "Scribe réessaiera de lui-même. Si le message persiste alors que le "
    "document est fermé, vérifiez les droits d'accès du dossier.",
    PASSAGER,
)
INSTABLE = Cause(
    "instable",
    "Fichier en cours de copie ou de synchronisation",
    "Rien à faire en principe : Scribe réessaiera quand le fichier sera "
    "complet. Si le message persiste, vérifiez que la synchronisation "
    "OneDrive n'est pas bloquée.",
    PASSAGER,
)
NUAGE = Cause(
    "nuage",
    "Fichier OneDrive indisponible sur ce poste",
    "Le contenu du fichier n'a pas pu être obtenu de OneDrive. Vérifiez que "
    "OneDrive est démarré et connecté ; Scribe réessaiera de lui-même.",
    PASSAGER,
)
ENDOMMAGE = Cause(
    "endommage",
    "PDF endommagé ou illisible",
    "Ouvrez le document pour vérifier qu'il s'affiche. S'il est abîmé, "
    "numérisez-le de nouveau ou redemandez-le à son expéditeur. Scribe ne "
    "réessaiera pas tant que le fichier n'aura pas changé.",
    PROBLEME,
)
VIDE = Cause(
    "vide",
    "Fichier vide (0 octet)",
    "Le fichier ne contient rien : la numérisation ou la copie a "
    "probablement échoué. Numérisez ou copiez de nouveau le document.",
    PROBLEME,
)
DISQUE_PLEIN = Cause(
    "disque_plein",
    "Disque plein",
    "Libérez de l'espace sur le disque, puis cliquez sur « Reprendre ». "
    "Scribe s'est mis en pause pour ne pas échouer sur tous les fichiers.",
    BLOQUANT,
)
MOTEUR_ABSENT = Cause(
    "moteur_absent",
    "Moteur de reconnaissance de texte introuvable",
    "L'installation de Scribe est incomplète (Tesseract ou Ghostscript "
    "manquant). Réinstallez Scribe, puis cliquez sur « Reprendre ».",
    BLOQUANT,
)
INCONNUE = Cause(
    "inconnue",
    "Échec de la reconnaissance de texte",
    "Cliquez sur « Réessayer ». Si l'échec se répète, copiez le détail "
    "technique et transmettez-le pour analyse. Scribe ne réessaiera pas de "
    "lui-même tant que le fichier n'aura pas changé.",
    PROBLEME,
)

ALL = (SIGNE, PROTEGE, VERROUILLE, INSTABLE, NUAGE, ENDOMMAGE, VIDE,
       DISQUE_PLEIN, MOTEUR_ABSENT, INCONNUE)

# Nom de classe d'exception -> cause.
_BY_NAME = {
    "DigitalSignatureError": SIGNE,
    "EncryptedPdfError": PROTEGE,
    "PasswordError": PROTEGE,
    "OutputFileAccessError": VERROUILLE,
    "InputFileError": ENDOMMAGE,
    "PdfError": ENDOMMAGE,
    "DataLossError": ENDOMMAGE,
    "MissingDependencyError": MOTEUR_ABSENT,
}

# Codes d'erreur Windows.
_WIN_DISK_FULL = {39, 112}               # HANDLE_DISK_FULL, DISK_FULL
_WIN_LOCKED = {5, 32, 33}                # ACCESS_DENIED, SHARING/LOCK_VIOLATION
_WIN_CLOUD = range(358, 405)             # famille ERROR_CLOUD_FILE_*


def _detail(exc: BaseException) -> str:
    """Détail technique court, pour la cause « inconnue » et le journal."""
    text = " ".join(str(exc).split())
    name = type(exc).__name__
    full = f"{name} : {text}" if text else name
    return full if len(full) <= 400 else full[:397] + "…"


def classify(exc: BaseException) -> tuple[Cause, str]:
    """Range une exception dans une cause. Renvoie (cause, détail technique)."""
    detail = _detail(exc)

    if isinstance(exc, OSError):
        winerror = getattr(exc, "winerror", None)
        if exc.errno == errno.ENOSPC or winerror in _WIN_DISK_FULL:
            return DISQUE_PLEIN, detail
        if winerror is not None and winerror in _WIN_CLOUD:
            return NUAGE, detail
        if isinstance(exc, PermissionError) or winerror in _WIN_LOCKED:
            return VERROUILLE, detail

    for klass in type(exc).__mro__:
        cause = _BY_NAME.get(klass.__name__)
        if cause is not None:
            return cause, detail

    return INCONNUE, detail
