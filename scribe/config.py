"""Chargement et validation de la configuration (config.toml)."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .resources import PRIORITY_LEVELS, resolve_jobs


# Planchers imposés à la lecture de config.toml (voir load_config).
MIN_POLL_INTERVAL = 60.0      # scrutation des dossiers : au plus une par minute
MIN_RESCAN_SECONDS = 7200.0   # analyse complète : au plus une toutes les 2 h


@dataclass
class Config:
    """Paramètres du service, lus depuis config.toml."""

    # Dossier surveillé tant que la fenêtre de Scribe n'a pas établi de liste
    # (dossiers.json). None : aucun, Scribe attend qu'on lui en indique un.
    watch_dir: Path | None
    languages: list[str] = field(default_factory=lambda: ["fra"])
    keep_backup: bool = False
    backup_dir: str = "_originaux"
    optimize: int = 1
    deskew: bool = True
    rotate_pages: bool = True
    use_polling: bool = True
    stable_seconds: float = 5.0
    rescan_seconds: float = 7200.0
    log_file: str = "scribe.log"
    # -- ménagement des ressources ---------------------------------------
    jobs: int = 0                 # 0 = automatique (la moitié des cœurs)
    priority: str = "basse"       # normale | basse | inactive
    poll_interval: float = 60.0   # secondes entre deux scrutations des dossiers
    skip_if_text: bool = True     # ne pas relancer l'OCR si le PDF porte déjà du texte

    @property
    def language_arg(self) -> str:
        """Chaîne de langues attendue par Tesseract, ex. 'fra+eng'."""
        return "+".join(self.languages) if self.languages else "fra"

    @property
    def effective_jobs(self) -> int:
        """Nombre de cœurs réellement accordés à l'OCR."""
        return resolve_jobs(self.jobs)


def load_config(path: str | Path) -> Config:
    """Lit config.toml et renvoie un objet Config validé.

    Lève FileNotFoundError si le fichier est absent et ValueError si un
    réglage est invalide.

    Un dossier surveillé absent n'est PAS une erreur : la liste des dossiers
    se gère depuis la fenêtre de Scribe (``dossiers.json``), et un dossier
    introuvable — disque débranché, lecteur réseau hors ligne — y est
    simplement signalé. Auparavant le service refusait de démarrer.
    """
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(
            f"Fichier de configuration introuvable : {path}\n"
            "Copiez 'config.example.toml' en 'config.toml' puis adaptez-le."
        )

    with path.open("rb") as fh:
        data = tomllib.load(fh)

    # ``watch_dir`` est facultatif : l'installeur ne le demande plus, les
    # dossiers se choisissent dans la fenêtre de Scribe. ATTENTION : une
    # valeur vide ne doit surtout pas devenir Path("") — c'est-à-dire le
    # dossier courant, que Scribe se mettrait à océriser.
    raw = str(data.get("watch_dir", "")).strip()
    watch_dir = Path(raw).expanduser() if raw else None

    priority = str(data.get("priority", "basse")).strip().lower()
    if priority not in PRIORITY_LEVELS:
        raise ValueError(
            f"Valeur de 'priority' invalide : {priority!r}. "
            f"Valeurs possibles : {', '.join(PRIORITY_LEVELS)}."
        )

    # Une scrutation trop rapprochée est la première cause de disque qui
    # travaille en permanence. Les planchers ci-dessous s'imposent AUSSI aux
    # configurations existantes, qui portent en toutes lettres les anciennes
    # valeurs (15 s et 30 min) écrites par l'installeur : sans cela, relever
    # la valeur par défaut resterait sans effet sur un poste déjà installé.
    poll_interval = max(
        MIN_POLL_INTERVAL, float(data.get("poll_interval", MIN_POLL_INTERVAL))
    )
    rescan_seconds = float(data.get("rescan_seconds", MIN_RESCAN_SECONDS))
    if rescan_seconds > 0:            # 0 = analyse complète désactivée
        rescan_seconds = max(MIN_RESCAN_SECONDS, rescan_seconds)

    return Config(
        watch_dir=watch_dir,
        languages=list(data.get("languages", ["fra"])),
        keep_backup=bool(data.get("keep_backup", False)),
        backup_dir=str(data.get("backup_dir", "_originaux")),
        optimize=int(data.get("optimize", 1)),
        deskew=bool(data.get("deskew", True)),
        rotate_pages=bool(data.get("rotate_pages", True)),
        use_polling=bool(data.get("use_polling", True)),
        stable_seconds=float(data.get("stable_seconds", 5.0)),
        rescan_seconds=rescan_seconds,
        log_file=str(data.get("log_file", "scribe.log")),
        jobs=int(data.get("jobs", 0)),
        priority=priority,
        poll_interval=poll_interval,
        skip_if_text=bool(data.get("skip_if_text", True)),
    )
