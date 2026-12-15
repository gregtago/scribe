"""Surveillance des dossiers et file d'attente de traitement.

- Un scan initial océrise les PDF déjà présents.
- Un observateur (watchdog) détecte les nouveaux fichiers.
- Une nouvelle analyse périodique sert de filet de sécurité.
- Un unique thread de travail traite les PDF les uns après les autres
  (l'OCR est gourmand : inutile de saturer la machine).
- Les fichiers déposés en cours de route (détectés en direct) sont prioritaires
  sur le gros lot initial : un PDF ajouté maintenant passe devant la file.
- L'avancement est publié via un StatusReporter (lu par l'app de la barre des
  tâches).

Dossiers surveillés
-------------------
La liste des dossiers se gère depuis la fenêtre de Scribe, qui l'écrit dans
``dossiers.json``. Le service la relit dès qu'elle change et ajuste sa
surveillance à chaud : aucun redémarrage. Un dossier introuvable (disque
débranché) est signalé et laissé de côté, sans bloquer les autres. Tant que
la liste n'existe pas, c'est ``watch_dir`` de ``config.toml`` qui est suivi.

Ménagement des ressources
-------------------------
La scrutation (polling) parcourt RÉCURSIVEMENT chaque dossier surveillé à
chaque tour : son intervalle est explicite (``poll_interval``, une minute au
moins) et l'analyse complète de sécurité est nettement plus espacée.

Les fichiers OneDrive « en ligne uniquement » sont écartés SANS être ouverts
(voir ``cloud``) : les ouvrir forcerait leur téléchargement.

Chaque PDF océrisé est réécrit sur place : cette réécriture est elle-même vue
comme une modification par l'observateur. Deux garde-fous évitent que le
fichier revienne en file : une fenêtre de grâce après nos propres écritures,
et le contrôle du registre AVANT la mise en file.

Un fichier en échec n'est plus retenté indéfiniment : sa cause est mémorisée
(voir ``causes`` et ``problems``) et décide de la suite.
"""

from __future__ import annotations

import itertools
import logging
import os
import queue
import threading
import time
from pathlib import Path

from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer
from watchdog.observers.polling import PollingObserver

from . import causes, cloud, control, folders
from .config import Config
from .problems import ProblemStore
from .processor import process_pdf
from .state import ProcessedStore
from .status import StatusReporter

logger = logging.getLogger("scribe.watcher")

# Priorités de file (plus petit = traité en premier).
PRIORITY_LIVE = 0      # fichier déposé/détecté en direct
PRIORITY_SCAN = 1      # fichier trouvé lors d'un scan complet

# Durée pendant laquelle on ignore les événements portant sur un fichier que
# Scribe vient lui-même de réécrire (la synchronisation OneDrive peut répercuter
# l'écriture avec un peu de retard).
_SELF_WRITE_GRACE = 60.0

# Rythme de la boucle principale : relecture de la liste des dossiers si elle
# a changé, demandes de l'app compagnon, nouveaux essais arrivés à échéance.
# Chaque tour ne coûte qu'un « stat » et une lecture de répertoire.
_TICK = 5.0
# Un dossier introuvable est recherché de nouveau à ce rythme (un lecteur
# réseau absent peut mettre plusieurs secondes à répondre : pas à chaque tour).
_MISSING_RECHECK = 60.0

# Issues de l'attente de stabilité.
_STABLE, _EMPTY, _UNSTABLE, _GONE, _STOPPED = "ok", "vide", "instable", "disparu", "arrêt"


def _is_candidate(path: Path, config: Config) -> bool:
    """Filtre : PDF uniquement, hors dossier de sauvegarde et fichiers temp."""
    if path.suffix.lower() != ".pdf":
        return False
    if path.name.startswith("ocr_") or path.name.endswith(".tmp"):
        return False
    if config.backup_dir and config.backup_dir in path.parts:
        return False
    return True


def _iter_pdfs(root: Path, config: Config):
    """Parcourt un dossier et renvoie (chemin, stat) pour chaque PDF candidat.

    ``os.scandir`` fournit sous Windows les attributs de chaque fichier en
    même temps que son nom : savoir qu'un fichier est resté dans le nuage ne
    coûte alors AUCUN accès disque supplémentaire.
    """
    stack = [str(root)]
    while stack:
        current = stack.pop()
        try:
            entries = os.scandir(current)
        except OSError:
            continue
        with entries:
            for entry in entries:
                try:
                    if entry.is_dir(follow_symlinks=False):
                        if not (config.backup_dir and entry.name == config.backup_dir):
                            stack.append(entry.path)
                        continue
                    path = Path(entry.path)
                    if _is_candidate(path, config):
                        yield path, entry.stat()
                except OSError:
                    continue


class _Handler(FileSystemEventHandler):
    """Met en file d'attente chaque PDF créé ou modifié (en priorité)."""

    def __init__(self, enqueue, config: Config) -> None:
        self._enqueue = enqueue
        self._config = config

    def _consider(self, path_str: str) -> None:
        path = Path(path_str)
        if _is_candidate(path, self._config):
            self._enqueue(path, PRIORITY_LIVE)

    def on_created(self, event: FileSystemEvent) -> None:
        if not event.is_directory:
            self._consider(event.src_path)

    def on_modified(self, event: FileSystemEvent) -> None:
        if not event.is_directory:
            self._consider(event.src_path)

    def on_moved(self, event: FileSystemEvent) -> None:
        if not event.is_directory:
            self._consider(event.dest_path)


class OcrService:
    """Orchestrateur : observateur + file d'attente + thread de travail."""

    def __init__(
        self,
        config: Config,
        state: ProcessedStore,
        reporter: StatusReporter | None = None,
        control_dir=None,
        problems: ProblemStore | None = None,
        use_folder_list: bool = True,
    ) -> None:
        self._config = config
        self._state = state
        self._reporter = reporter
        # Dossier de données : drapeau de pause, dossiers.json, demandes.
        self._control_dir = control_dir
        self._problems = problems if problems is not None else ProblemStore()
        # Faux quand un config.toml a été désigné expressément : c'est alors
        # son ``watch_dir`` qui fait foi, pas la liste de la fenêtre Scribe.
        self._use_folder_list = use_folder_list and control_dir is not None
        self._queue: queue.PriorityQueue = queue.PriorityQueue()
        self._seq = itertools.count()
        self._pending: set[str] = set()
        self._pending_lock = threading.Lock()
        self._self_writes: dict[str, float] = {}
        self._stop = threading.Event()
        self._worker: threading.Thread | None = None
        # -- dossiers surveillés ------------------------------------------
        self._observer = None
        self._folders: list[str] = []        # dossiers présents, résolus
        self._missing: list[str] = []        # dossiers demandés mais introuvables
        self._watches: dict[str, object] = {}
        self._labels: dict[str, str] = {}    # chemin résolu -> chemin tel que listé
        self._folders_sig: object = ()       # () = liste jamais lue
        self._missing_checked = 0.0
        self._online: dict[str, int] = {}    # PDF en ligne écartés, par dossier

    # -- dossiers surveillés ----------------------------------------------
    def _wanted_folders(self) -> list[str]:
        """Dossiers demandés : dossiers.json s'il existe, sinon config.toml."""
        if self._use_folder_list:
            listed = folders.load(self._control_dir)
            if listed is not None:
                return listed
        if self._config.watch_dir is None:
            return []
        return [str(self._config.watch_dir)]

    def _is_watched(self, key: str) -> bool:
        return any(folders.contains(f, key) for f in self._folders)

    def _sync_folders(self) -> None:
        """Aligne la surveillance sur la liste demandée, et scanne les ajouts."""
        if self._use_folder_list:
            self._folders_sig = folders.signature(self._control_dir)
        self._missing_checked = time.monotonic()

        present: list[str] = []
        missing: list[str] = []
        for wanted in self._wanted_folders():
            path = Path(wanted).expanduser()
            try:
                ok = path.is_dir()
                resolved = str(path.resolve()) if ok else wanted
            except OSError:
                ok, resolved = False, wanted
            (present if ok else missing).append(resolved)
            self._labels[resolved] = wanted
        present = folders.simplify(present)

        removed = [f for f in self._folders if f not in present]
        added = [f for f in present if f not in self._folders]
        if missing != self._missing:
            for f in missing:
                if f not in self._missing:
                    logger.warning("Dossier surveillé introuvable, ignoré : %s", f)
        self._folders = present
        self._missing = missing

        for folder in removed:
            self._unwatch(folder)
            self._online.pop(folder, None)
            logger.info("Dossier retiré de la surveillance : %s", folder)
        for folder in added:
            self._watch(folder)
            logger.info("Dossier surveillé : %s", folder)

        self._publish_folders()
        for folder in added:
            self._scan_folder(folder)
        if removed or added:
            self._publish_online()

    def _watch(self, folder: str) -> None:
        if self._observer is None:      # mode --once : pas de surveillance
            return
        try:
            handler = _Handler(self.enqueue, self._config)
            self._watches[folder] = self._observer.schedule(
                handler, folder, recursive=True)
        except Exception:  # noqa: BLE001 - un dossier ne doit pas tuer le service
            logger.exception("Surveillance impossible : %s", folder)

    def _unwatch(self, folder: str) -> None:
        watch = self._watches.pop(folder, None)
        if watch is None or self._observer is None:
            return
        try:
            self._observer.unschedule(watch)
        except Exception:  # noqa: BLE001
            logger.debug("Arrêt de surveillance impossible : %s", folder,
                         exc_info=True)

    def _publish_folders(self) -> None:
        if self._reporter:
            # Publié sous le chemin TEL QUE LISTÉ : c'est lui que la fenêtre
            # affiche, et le chemin résolu peut en différer (lecteur substitué,
            # nom court, jonction).
            self._reporter.set_folders(
                [{"path": self._labels.get(f, f), "ok": True} for f in self._folders]
                + [{"path": f, "ok": False} for f in self._missing]
            )

    def _publish_online(self) -> None:
        if self._reporter:
            self._reporter.set_online(sum(self._online.values()))

    def _publish_problems(self) -> None:
        if self._reporter:
            self._reporter.set_problems(self._problems.visible())

    # -- mise en file d'attente ------------------------------------------
    def _recently_written_by_us(self, key: str) -> bool:
        """Vrai si nous venons nous-mêmes de réécrire ce fichier."""
        now = time.monotonic()
        with self._pending_lock:
            # Purge au passage : ce dictionnaire ne doit pas grossir sans fin.
            expired = [
                k for k, t in self._self_writes.items()
                if now - t > _SELF_WRITE_GRACE
            ]
            for k in expired:
                del self._self_writes[k]
            written_at = self._self_writes.get(key)
        return written_at is not None and now - written_at <= _SELF_WRITE_GRACE

    def enqueue(self, pdf: Path, priority: int = PRIORITY_LIVE, st=None) -> bool:
        """Ajoute un PDF à la file, sauf s'il n'y a manifestement rien à faire.

        Renvoie True si le fichier a effectivement été mis en file.

        Le chemin canonique n'est résolu qu'UNE fois puis transporté avec la
        tâche : sur un lecteur réseau ou un dossier synchronisé, ``resolve()``
        coûte un accès disque.
        """
        # EN PREMIER, et sans ouvrir le fichier : un PDF resté dans le nuage
        # n'est pas à nous. Les contrôles suivants (empreinte du contenu,
        # recherche d'une couche texte) le feraient télécharger.
        if cloud.is_online_only(pdf, st):
            return False

        try:
            key = str(pdf.resolve())
        except OSError:
            return False

        if self._recently_written_by_us(key):
            return False
        # Échec déjà connu sur ce fichier inchangé : on ne s'acharne pas.
        known = self._problems.count()
        blocked = self._problems.blocked(pdf, key)
        if self._problems.count() != known:
            self._publish_problems()   # le fichier a changé : échec oublié
        if blocked:
            return False
        # Contrôle AVANT mise en file : évite de faire tourner le worker (et
        # d'incrémenter les compteurs) pour un fichier déjà traité et inchangé.
        if self._state.is_processed(pdf, key):
            return False

        with self._pending_lock:
            if key in self._pending:
                return False
            self._pending.add(key)
        self._queue.put((priority, next(self._seq), pdf, key))
        if self._reporter:
            self._reporter.on_enqueued()
        return True

    # -- attente de stabilité --------------------------------------------
    def _wait_until_stable(self, pdf: Path) -> str:
        """Attend que la taille du fichier ne bouge plus (copie terminée).

        Un fichier resté à 0 octet est signalé comme VIDE dès qu'il est
        stable : auparavant il monopolisait le traitement pendant deux
        minutes, à chaque analyse.
        """
        last = -1
        stable_for = 0.0
        step = 1.0
        deadline = time.monotonic() + 120  # abandon après 2 min
        while time.monotonic() < deadline:
            try:
                size = pdf.stat().st_size
            except OSError:
                return _GONE
            if size == last:
                stable_for += step
                if stable_for >= self._config.stable_seconds:
                    return _STABLE if size > 0 else _EMPTY
            else:
                stable_for = 0.0
                last = size
            # Attente interruptible : l'arrêt du service est immédiat.
            if self._stop.wait(step):
                return _STOPPED
        return _UNSTABLE

    # -- pause ------------------------------------------------------------
    def _is_paused(self) -> bool:
        return self._control_dir is not None and control.is_paused(self._control_dir)

    def _pause_because(self, cause: causes.Cause) -> None:
        """Pause décidée par le service : tous les fichiers échoueraient."""
        if self._control_dir is None:
            return
        logger.error("Mise en pause automatique : %s. %s",
                     cause.label, cause.solution)
        control.set_paused(self._control_dir, True)
        if self._reporter:
            self._reporter.set_paused(True)
            self._reporter.set_pause_reason(cause.label)

    # -- échecs -----------------------------------------------------------
    def _fail(self, pdf: Path, key: str, cause: causes.Cause, detail: str) -> str:
        """Enregistre un échec selon sa cause. Renvoie l'issue à publier."""
        if cause.kind == causes.NORMAL:
            # Pas un problème : le fichier est laissé intact et réputé traité.
            logger.info("%s, laissé intact : %s", cause.label, pdf)
            self._state.mark(pdf, key)
            if self._problems.clear(key):
                self._publish_problems()
            return cause.label

        entry = self._problems.record(pdf, key, cause, detail)
        logger.warning(
            "Échec (%s) : %s — %s%s", cause.label, pdf, detail or "sans détail",
            " — nouvel essai automatique prévu" if entry["next_try"] else "",
        )
        self._publish_problems()
        if cause.kind == causes.BLOQUANT:
            self._pause_because(cause)
        return "erreur"

    # -- boucle de travail -----------------------------------------------
    def _work_loop(self) -> None:
        paused_announced = False
        while not self._stop.is_set():
            # En pause : on ne retire rien de la file, on attend la reprise.
            if self._is_paused():
                if not paused_announced and self._reporter:
                    self._reporter.set_paused(True)
                    paused_announced = True
                self._stop.wait(1.0)
                continue
            if paused_announced and self._reporter:
                self._reporter.set_paused(False)
                paused_announced = False

            try:
                _prio, _seq, pdf, key = self._queue.get(timeout=1.0)
            except queue.Empty:
                continue
            status = "ignoré"
            if self._reporter:
                self._reporter.on_start(pdf)
            try:
                status = self._handle(pdf, key)
            except Exception:  # noqa: BLE001 - un fichier ne doit pas tuer le service
                status = "erreur"
                logger.exception("Erreur inattendue sur %s", pdf)
            finally:
                with self._pending_lock:
                    self._pending.discard(key)
                if self._reporter:
                    self._reporter.on_done(pdf, status)
                self._queue.task_done()

    def _handle(self, pdf: Path, key: str) -> str:
        """Traite un fichier sorti de la file. Renvoie l'issue à publier."""
        if not pdf.exists():
            if self._problems.clear(key):
                self._publish_problems()
            return "disparu"
        # Le dossier a pu être retiré de la liste depuis la mise en file.
        if not self._is_watched(key):
            return "dossier retiré"
        # L'utilisateur a pu « libérer de l'espace » entre-temps.
        if cloud.is_online_only(pdf):
            return "en ligne"
        if self._state.is_processed(pdf, key):
            return "déjà fait"

        stable = self._wait_until_stable(pdf)
        if stable == _GONE:
            return "disparu"
        if stable == _STOPPED:
            return "interrompu"
        if stable == _EMPTY:
            return self._fail(pdf, key, causes.VIDE, "")
        if stable == _UNSTABLE:
            return self._fail(pdf, key, causes.INSTABLE,
                              "taille encore variable après 2 minutes")
        if self._state.is_processed(pdf, key):
            return "déjà fait"

        try:
            processed = process_pdf(pdf, self._config)
        except Exception as exc:  # noqa: BLE001 - rangé dans une cause lisible
            if not pdf.exists():
                return "disparu"
            cause, detail = causes.classify(exc)
            if cause is causes.INCONNUE:
                # Seule la cause inconnue mérite la trace complète au journal.
                logger.exception("Échec non identifié sur %s", pdf)
            return self._fail(pdf, key, cause, detail)

        if processed:
            # Le fichier vient d'être réécrit par nos soins : on neutralise
            # l'événement de modification que cela va provoquer.
            with self._pending_lock:
                self._self_writes[key] = time.monotonic()
        self._state.mark(pdf, key)
        if self._problems.clear(key):
            self._publish_problems()
        return "ok" if processed else "ignoré"

    # -- scan complet -----------------------------------------------------
    def _scan_folder(self, folder: str) -> tuple[int, int, int]:
        """Scanne un dossier. Renvoie (PDF examinés, mis en file, en ligne)."""
        seen = queued = online = 0
        for pdf, st in _iter_pdfs(Path(folder), self._config):
            if self._stop.is_set():
                break
            seen += 1
            if cloud.is_online_only(pdf, st):
                online += 1
                continue
            if self.enqueue(pdf, PRIORITY_SCAN, st):
                queued += 1
        self._online[folder] = online
        return seen, queued, online

    def scan_all(self) -> None:
        seen = queued = online = 0
        for folder in list(self._folders):
            if self._stop.is_set():
                return
            s, q, o = self._scan_folder(folder)
            seen, queued, online = seen + s, queued + q, online + o
        self._publish_online()
        en_ligne = f", dont {online} en ligne (non téléchargés, ignorés)" if online else ""
        if queued:
            logger.info(
                "Scan : %d fichier(s) mis en file d'attente sur %d PDF examinés%s.",
                queued, seen, en_ligne,
            )
        else:
            logger.debug("Scan : rien à faire (%d PDF examinés%s).", seen, en_ligne)

    # -- entretien périodique ---------------------------------------------
    def _tick(self) -> None:
        """Un tour de boucle principale : léger, toutes les quelques secondes."""
        if self._control_dir is not None:
            # 1. La liste des dossiers a-t-elle changé ? Un dossier manquant
            #    est-il revenu ?
            changed = (
                self._use_folder_list
                and folders.signature(self._control_dir) != self._folders_sig
            )
            recheck = (
                self._missing
                and time.monotonic() - self._missing_checked >= _MISSING_RECHECK
            )
            if changed or recheck:
                self._sync_folders()

            # 2. Demandes de l'app compagnon.
            for request in control.take_requests(self._control_dir):
                self._apply_request(request)

        # 3. Nouveaux essais automatiques arrivés à échéance.
        for pdf, _key in self._problems.due():
            self.enqueue(pdf, PRIORITY_SCAN)

    def _apply_request(self, request: dict) -> None:
        action, key = request.get("action"), str(request.get("key"))
        if action == control.ACTION_RETRY:
            logger.info("Nouvel essai demandé : %s", key)
            self._problems.clear(key)
            self._publish_problems()
            self.enqueue(Path(key), PRIORITY_LIVE)
        elif action == control.ACTION_IGNORE:
            logger.info("Ne plus signaler : %s", key)
            if self._problems.ignore(key):
                self._publish_problems()

    def _maintenance(self) -> None:
        """Entretien des registres : entrées dont le fichier a disparu."""
        self._state.prune()
        if self._problems.prune():
            self._publish_problems()

    # -- cycle de vie -----------------------------------------------------
    def _make_observer(self):
        if self._config.use_polling:
            # L'intervalle est EXPLICITE : la valeur par défaut de watchdog
            # (1 seconde) relit toute l'arborescence chaque seconde.
            return PollingObserver(timeout=self._config.poll_interval)
        return Observer()

    def run(self) -> None:
        logger.info(
            "Ressources : %d cœur(s) pour l'OCR, priorité « %s », "
            "scrutation toutes les %.0f s, analyse complète toutes les %.0f s.",
            self._config.effective_jobs, self._config.priority,
            self._config.poll_interval, self._config.rescan_seconds,
        )
        self._worker = threading.Thread(
            target=self._work_loop, name="scribe-worker", daemon=True
        )
        self._worker.start()

        # Entretien des registres au démarrage : les entrées dont le fichier a
        # disparu s'accumulaient indéfiniment et alourdissaient chaque écriture.
        self._maintenance()
        self._publish_problems()

        self._observer = self._make_observer()
        self._observer.start()
        # Met en place la surveillance et scanne les fichiers déjà présents.
        self._sync_folders()
        if not self._folders:
            logger.warning("Aucun dossier à surveiller pour l'instant.")
        logger.info(
            "Service démarré (%s).",
            "polling" if self._config.use_polling else "événements natifs",
        )

        rescan = self._config.rescan_seconds
        next_rescan = time.monotonic() + rescan
        try:
            while not self._stop.wait(_TICK):
                try:
                    self._tick()
                    if rescan > 0 and time.monotonic() >= next_rescan:
                        # Une analyse complète pendant que la file est encore
                        # pleine ne sert à rien : elle relit tout pour rien.
                        if self._queue.empty():
                            self._maintenance()
                            self.scan_all()
                        next_rescan = time.monotonic() + rescan
                except Exception:  # noqa: BLE001 - la boucle doit survivre
                    logger.exception("Incident dans la boucle de surveillance")
        finally:
            self._observer.stop()
            self._observer.join(timeout=5)
            self._state.flush()
            logger.info("Service arrêté.")

    def run_once(self) -> None:
        """Traite les PDF présents puis s'arrête (sans surveillance)."""
        self._worker = threading.Thread(
            target=self._work_loop, name="scribe-worker", daemon=True
        )
        self._worker.start()
        self._publish_problems()
        self._sync_folders()      # sans observateur : simple scan des dossiers
        self._publish_online()
        # Attente de la fin de la file, mais SANS blocage définitif : si le
        # thread de travail venait à mourir (moteur OCR défaillant, par
        # exemple), un simple queue.join() attendrait indéfiniment.
        # On surveille ``unfinished_tasks`` — le compteur sur lequel join()
        # s'appuie — et non ``empty()`` : un fichier retiré de la file n'est
        # pas pour autant traité, il ne l'est qu'au task_done() du worker.
        while self._queue.unfinished_tasks > 0:
            if not self._worker.is_alive():
                logger.error(
                    "Le thread de traitement s'est interrompu : "
                    "arrêt du mode --once."
                )
                break
            # En pause (décidée par l'utilisateur ou par le service), la file
            # ne se videra pas : le mode --once ne doit pas attendre sans fin.
            if self._is_paused():
                logger.warning("Scribe est en pause : arrêt du mode --once.")
                break
            time.sleep(0.2)
        self.stop()
        self._worker.join(timeout=5)
        self._state.flush()

    def stop(self) -> None:
        self._stop.set()
