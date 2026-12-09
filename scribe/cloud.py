"""Fichiers « en ligne uniquement » (OneDrive, Fichiers à la demande).

Un fichier OneDrive peut n'exister sur le poste que sous la forme d'une
coquille : son nom, sa taille et sa date sont là, mais son contenu est resté
dans le nuage. Dès qu'un programme l'OUVRE, Windows le télécharge.

Scribe ouvrait chaque PDF inconnu pour regarder s'il portait déjà du texte :
sur une arborescence d'étude, cela revenait à faire redescendre tout OneDrive
sur le poste — réseau, disque, puis OCR sur des dossiers que personne n'avait
ouverts depuis des années.

Windows signale ces coquilles par des attributs de fichier, lisibles SANS
ouvrir le fichier (un simple ``stat``, qui ne déclenche aucun téléchargement).
"""

from __future__ import annotations

import os

# Attributs Windows (winnt.h). Python ne les expose pas tous dans ``stat``.
FILE_ATTRIBUTE_OFFLINE = 0x1000
FILE_ATTRIBUTE_RECALL_ON_OPEN = 0x40000
FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS = 0x400000

_ONLINE_ONLY = (
    FILE_ATTRIBUTE_OFFLINE
    | FILE_ATTRIBUTE_RECALL_ON_OPEN
    | FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS
)


def attributes_online_only(attributes: int) -> bool:
    """Ces attributs Windows désignent-ils un fichier resté dans le nuage ?"""
    return bool(attributes & _ONLINE_ONLY)


def is_online_only(path, st: os.stat_result | None = None) -> bool:
    """Vrai si le contenu du fichier n'est pas présent sur le disque.

    ``st`` permet de réutiliser un ``stat`` déjà obtenu (parcours de dossier).
    Hors Windows, ou si le fichier est inaccessible, renvoie False : dans le
    doute on ne masque pas un fichier.
    """
    try:
        if st is None:
            st = os.stat(path)
    except OSError:
        return False
    return attributes_online_only(getattr(st, "st_file_attributes", 0))
