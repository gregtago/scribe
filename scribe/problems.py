"""Registre des fichiers en échec (``erreurs.json``).

Il répond à deux besoins :

1. **Montrer** à l'utilisateur, dans la fenêtre de Scribe, quels fichiers
   n'ont pas pu être traités, pourquoi, et quoi faire — y compris après un
   redémarrage du poste.
2. **Ne pas s'acharner.** Sans mémoire des échecs, un fichier illisible était
   retenté à chaque analyse complète, indéfiniment. Ici, selon la nature de
   la cause (voir ``causes``) :

   - ``probleme`` : plus aucun essai tant que le fichier n'a pas changé
     (taille ou date) ou que l'utilisateur n'a pas cliqué sur « Réessayer » ;
   - ``passager`` / ``bloquant`` : nouvel essai automatique, de plus en plus
     espacé (2 min, 10 min, 1 h, puis toutes les 2 h).

« Ne plus signaler » masque l'entrée et arrête les essais, jusqu'à ce que le
fichier change.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from pathlib import Path

from .causes import PROBLEME, Cause

logger = logging.getLogger("scribe.problems")

# Délais avant un nouvel essai automatique, selon le nombre d'échecs.
RETRY_DELAYS = (120.0, 600.0, 3600.0, 7200.0)

# Nombre maximal d'entrées publiées dans status.json.
_MAX_PUBLISHED = 100


def _retry_delay(count: int) -> float:
    return RETRY_DELAYS[min(max(count, 1), len(RETRY_DELAYS)) - 1]


class ProblemStore:
    """Registre persistant des échecs. ``path=None`` : en mémoire seulement."""

    def __init__(self, path: str | Path | None = None) -> None:
        self._path = Path(path) if path is not None else None
        self._lock = threading.Lock()
        self._data: dict[str, dict] = {}
        self._load()

    # -- persistance ------------------------------------------------------
    def _load(self) -> None:
        if self._path is None or not self._path.exists():
            return
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            logger.warning("Registre des échecs illisible, repris à vide : %s",
                           self._path)
            return
        if isinstance(data, dict):
            self._data = {k: v for k, v in data.items() if isinstance(v, dict)}

    def _write_locked(self) -> None:
        if self._path is None:
            return
        tmp = self._path.with_suffix(self._path.suffix + ".tmp")
        try:
            tmp.write_text(
                json.dumps(self._data, ensure_ascii=False, separators=(",", ":")),
                encoding="utf-8",
            )
            tmp.replace(self._path)
        except OSError:
            logger.warning("Écriture du registre des échecs impossible : %s",
                           self._path)

    # -- signature du fichier --------------------------------------------
    @staticmethod
    def _signature(pdf: Path) -> tuple[int, int] | None:
        try:
            st = pdf.stat()
        except OSError:
            return None
        return st.st_size, int(st.st_mtime)

    # -- enregistrement ---------------------------------------------------
    def record(self, pdf: Path, key: str, cause: Cause, detail: str = "") -> dict:
        """Mémorise un échec. Renvoie l'entrée enregistrée."""
        sig = self._signature(pdf)
        now = time.time()
        with self._lock:
            previous = self._data.get(key) or {}
            # Les échecs ne se cumulent que pour une même cause : un fichier
            # d'abord verrouillé puis illisible repart d'un compteur neuf.
            same = previous.get("cause") == cause.code
            count = (previous.get("count", 0) if same else 0) + 1
            entry = {
                "path": str(pdf),
                "cause": cause.code,
                "label": cause.label,
                "solution": cause.solution,
                "kind": cause.kind,
                "detail": detail,
                "size": sig[0] if sig else None,
                "mtime": sig[1] if sig else None,
                "at": time.strftime("%d/%m/%Y %H:%M"),
                "count": count,
                "next_try": (None if cause.kind == PROBLEME
                             else now + _retry_delay(count)),
                "ignored": False,
            }
            self._data[key] = entry
            self._write_locked()
        return entry

    def clear(self, key: str) -> bool:
        """Oublie un échec (fichier traité, disparu, ou « Réessayer »)."""
        with self._lock:
            if self._data.pop(key, None) is None:
                return False
            self._write_locked()
        return True

    def ignore(self, key: str) -> bool:
        """« Ne plus signaler » : masque l'entrée et arrête les essais."""
        with self._lock:
            entry = self._data.get(key)
            if entry is None or entry.get("ignored"):
                return False
            entry["ignored"] = True
            entry["next_try"] = None
            self._write_locked()
        return True

    # -- interrogation ----------------------------------------------------
    def blocked(self, pdf: Path, key: str) -> bool:
        """Faut-il s'abstenir de (re)traiter ce fichier pour l'instant ?

        Un fichier dont la taille ou la date a changé depuis l'échec n'est
        plus le même : l'entrée est oubliée et il repart au traitement.
        """
        with self._lock:
            entry = self._data.get(key)
            if entry is None:
                return False
            entry = dict(entry)

        sig = self._signature(pdf)
        if sig is None or (entry.get("size"), entry.get("mtime")) != sig:
            self.clear(key)
            return False

        next_try = entry.get("next_try")
        if entry.get("ignored") or next_try is None:
            return True
        return time.time() < next_try

    def due(self) -> list[tuple[Path, str]]:
        """Fichiers dont le nouvel essai automatique est arrivé à échéance."""
        now = time.time()
        with self._lock:
            return [
                (Path(e["path"]), key)
                for key, e in self._data.items()
                if not e.get("ignored")
                and e.get("next_try") is not None
                and e["next_try"] <= now
            ]

    def visible(self) -> list[dict]:
        """Entrées à montrer à l'utilisateur, les plus récentes en premier."""
        with self._lock:
            items = [
                {
                    "key": key,
                    "path": e.get("path", key),
                    "file": Path(e.get("path", key)).name,
                    "cause": e.get("cause"),
                    "label": e.get("label", ""),
                    "solution": e.get("solution", ""),
                    "kind": e.get("kind"),
                    "detail": e.get("detail", ""),
                    "at": e.get("at", ""),
                    "count": e.get("count", 1),
                    "auto_retry": e.get("next_try") is not None,
                }
                for key, e in self._data.items()
                if not e.get("ignored")
            ]
        items.reverse()   # ordre d'insertion inversé : le dernier échec d'abord
        return items[:_MAX_PUBLISHED]

    def count(self) -> int:
        with self._lock:
            return sum(1 for e in self._data.values() if not e.get("ignored"))

    # -- entretien --------------------------------------------------------
    def prune(self) -> int:
        """Retire les entrées dont le fichier n'existe plus."""
        with self._lock:
            snapshot = {k: e.get("path", k) for k, e in self._data.items()}
        gone = [k for k, p in snapshot.items() if not Path(p).exists()]
        if not gone:
            return 0
        with self._lock:
            for k in gone:
                self._data.pop(k, None)
            self._write_locked()
        return len(gone)
