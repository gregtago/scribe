"""Liste des dossiers surveillés (``dossiers.json``).

La liste est tenue par l'application de la barre des tâches, qui tourne dans
la session de l'utilisateur ; le service la RELIT de lui-même dès que le
fichier change. Il n'y a donc ni redémarrage du service ni droits
d'administrateur à demander pour ajouter ou retirer un dossier.

Tant que ce fichier n'existe pas, le service surveille le dossier indiqué par
``watch_dir`` dans ``config.toml`` (celui choisi à l'installation).

Le service n'écrit JAMAIS ce fichier : il appartient à l'utilisateur.

Module volontairement sans dépendance : il est embarqué dans l'application
compagnon, qui n'a ni moteur OCR ni watchdog.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

FILE_NAME = "dossiers.json"


def file_path(data_dir: str | Path) -> Path:
    return Path(data_dir) / FILE_NAME


def norm(path: str | Path) -> str:
    """Forme de comparaison : absolue, insensible à la casse sous Windows."""
    return os.path.normcase(os.path.abspath(str(path)))


def contains(parent: str | Path, child: str | Path) -> bool:
    """Vrai si ``child`` est ``parent`` lui-même ou l'un de ses sous-dossiers."""
    p, c = norm(parent), norm(child)
    if p == c:
        return True
    return c.startswith(p.rstrip("\\/") + os.sep)


def simplify(folders: list[str]) -> list[str]:
    """Retire les doublons et les dossiers déjà couverts par un autre.

    Surveiller à la fois un dossier et l'un de ses sous-dossiers ferait
    parcourir deux fois les mêmes fichiers.
    """
    kept: list[str] = []
    # Les plus courts d'abord : un parent précède toujours ses sous-dossiers.
    for folder in sorted(dict.fromkeys(folders), key=lambda f: len(norm(f))):
        if not any(contains(k, folder) for k in kept):
            kept.append(folder)
    # On rend l'ordre d'origine, plus naturel à l'affichage.
    return [f for f in dict.fromkeys(folders) if f in kept]


def load(data_dir: str | Path) -> list[str] | None:
    """Lit la liste. None si le fichier est absent ou illisible."""
    try:
        data = json.loads(file_path(data_dir).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    items = data.get("dossiers") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return None
    return simplify([str(i) for i in items if isinstance(i, str) and i.strip()])


def save(data_dir: str | Path, folders: list[str]) -> None:
    """Écrit la liste (écriture atomique). Lève OSError en cas d'échec."""
    target = file_path(data_dir)
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(
        json.dumps({"dossiers": simplify(folders)}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    tmp.replace(target)


def signature(data_dir: str | Path) -> tuple[int, int] | None:
    """Empreinte bon marché du fichier, pour détecter une modification."""
    try:
        st = file_path(data_dir).stat()
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size)


def check_addition(folders: list[str], new: str) -> tuple[str, list[str]]:
    """Que se passerait-il si l'on ajoutait ``new`` à la liste ?

    Renvoie un couple (verdict, dossiers concernés) :

    - ``("couvert", [parent])`` : déjà surveillé, directement ou par un
      dossier parent. Rien à ajouter.
    - ``("englobe", [enfants])`` : le nouveau dossier contient des dossiers
      déjà listés ; ils deviennent inutiles et seront remplacés par lui.
    - ``("ok", [])`` : ajout simple.
    """
    for folder in folders:
        if contains(folder, new):
            return "couvert", [folder]
    children = [f for f in folders if contains(new, f)]
    if children:
        return "englobe", children
    return "ok", []


def add(folders: list[str], new: str) -> list[str]:
    """Ajoute un dossier ; les dossiers qu'il englobe sont remplacés."""
    verdict, concerned = check_addition(folders, new)
    if verdict == "couvert":
        return list(folders)
    return [f for f in folders if f not in concerned] + [new]


def remove(folders: list[str], old: str) -> list[str]:
    return [f for f in folders if norm(f) != norm(old)]
