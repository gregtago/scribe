"""Pause/reprise partagée entre le service et l'app compagnon.

Mécanisme volontairement simple et robuste : un fichier « drapeau »
(``paused.flag``) dans le dossier de données. S'il existe, le service est en
pause. L'app de la barre des tâches crée ou supprime ce fichier ; le service
le consulte avant de traiter chaque fichier.
"""

from __future__ import annotations

from pathlib import Path

FLAG_NAME = "paused.flag"


def flag_path(data_dir: str | Path) -> Path:
    return Path(data_dir) / FLAG_NAME


def is_paused(data_dir: str | Path) -> bool:
    return flag_path(data_dir).exists()


def set_paused(data_dir: str | Path, paused: bool) -> None:
    f = flag_path(data_dir)
    if paused:
        try:
            f.write_text("paused", encoding="utf-8")
        except OSError:
            pass
    else:
        f.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# Demandes de l'app compagnon au service (« Réessayer », « Ne plus signaler »)
# ---------------------------------------------------------------------------
# Même principe que le drapeau de pause : de petits fichiers déposés dans le
# dossier de données, un par demande. Le service les lit puis les retire. Un
# fichier par demande évite toute écriture concurrente sur un fichier commun.

REQUEST_PREFIX = "demande-"
ACTION_RETRY = "reessayer"
ACTION_IGNORE = "ignorer"


def post_request(data_dir: str | Path, action: str, key: str) -> bool:
    """Dépose une demande pour le service. Renvoie False si l'écriture échoue."""
    import json
    import time

    target = Path(data_dir) / f"{REQUEST_PREFIX}{time.time_ns()}.json"
    tmp = target.with_suffix(".tmp")
    try:
        tmp.write_text(json.dumps({"action": action, "key": key},
                                  ensure_ascii=False), encoding="utf-8")
        tmp.replace(target)
    except OSError:
        return False
    return True


def take_requests(data_dir: str | Path) -> list[dict]:
    """Lit les demandes en attente, dans l'ordre, et les retire."""
    import json

    requests: list[dict] = []
    try:
        files = sorted(Path(data_dir).glob(f"{REQUEST_PREFIX}*.json"))
    except OSError:
        return requests
    for f in files:
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            data = None
        try:
            f.unlink()
        except OSError:
            continue   # illisible ET indélébile : on ne la rejoue pas en boucle
        if isinstance(data, dict) and data.get("action") and data.get("key"):
            requests.append(data)
    return requests
