"""Application compagnon : icône dans la barre des tâches + fenêtre de suivi.

Contrairement au service Windows (isolé du bureau), cette petite application
tourne dans la session de l'utilisateur et peut donc afficher une icône en bas
à droite et une fenêtre. Elle ne fait AUCUN OCR : elle lit le fichier d'état
(status.json) écrit par le service et l'affiche. Le rafraîchissement s'espace
automatiquement lorsque la fenêtre est masquée.

La fenêtre comporte trois onglets :

- **Progression** : avancement, fichier en cours, derniers fichiers traités ;
- **Dossiers surveillés** : la liste des dossiers que Scribe regarde, avec
  « Ajouter » et « Retirer ». Elle est écrite dans ``dossiers.json``, que le
  service relit de lui-même — ni redémarrage, ni droits d'administrateur ;
- **À voir** : les fichiers que Scribe n'a pas pu traiter, avec la cause en
  clair et la conduite à tenir.

Lancement : python -m scribe.tray
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from . import control, folders, paths
from .status import read_status

try:  # l'icône de la barre des tâches est optionnelle (dégradation gracieuse)
    import pystray
    from PIL import Image, ImageDraw
    _HAS_TRAY = True
except Exception:  # noqa: BLE001
    _HAS_TRAY = False

# Rafraîchissement de l'affichage. Fenêtre visible : une fois par seconde.
# Fenêtre masquée (le cas le plus fréquent — l'app vit dans la barre des
# tâches) : beaucoup plus rarement, il n'y a alors qu'une infobulle à tenir à
# jour. Relire et réanalyser status.json chaque seconde pour une fenêtre que
# personne ne regarde était une dépense pure.
POLL_VISIBLE_MS = 1000
POLL_HIDDEN_MS = 5000

TAB_PROGRESS, TAB_FOLDERS, TAB_PROBLEMS = 0, 1, 2


def _config_watch_dir() -> str | None:
    """Dossier choisi à l'installation (config.toml)."""
    import tomllib

    try:
        cfg = tomllib.loads(paths.default_config_path().read_text(encoding="utf-8"))
        return str(cfg.get("watch_dir", "")).strip() or None
    except Exception:  # noqa: BLE001
        return None


def _watched_folders() -> list[str]:
    """Dossiers surveillés : la liste si elle existe, sinon config.toml."""
    listed = folders.load(paths.data_dir())
    if listed is not None:
        return listed
    initial = _config_watch_dir()
    return [initial] if initial else []


def _log_path() -> Path:
    return paths.data_dir() / "scribe.log"


def _status_path() -> Path:
    return paths.data_dir() / "status.json"


def _open(path: Path | None) -> None:
    if path and path.exists():
        try:
            os.startfile(str(path))  # type: ignore[attr-defined]  # Windows
        except (AttributeError, OSError):
            pass


def _reveal(path: Path) -> None:
    """Ouvre l'Explorateur sur le dossier du fichier, fichier sélectionné."""
    if os.name == "nt" and path.exists():
        try:
            subprocess.Popen(["explorer", f"/select,{path}"])
            return
        except OSError:
            pass
    _open(path.parent)


def _asset_path(name: str) -> Path | None:
    """Localise une ressource (icône) en mode gelé (PyInstaller) ou dev."""
    candidates = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / name)
    candidates.append(paths.app_dir() / "assets" / name)
    candidates.append(paths.app_dir() / name)
    for c in candidates:
        if c.exists():
            return c
    return None


def _make_icon_image():
    """Icône de la barre des tâches : le scribe (assets/icon.png)."""
    p = _asset_path("icon.png")
    if p is not None:
        try:
            return Image.open(str(p))
        except Exception:  # noqa: BLE001
            pass
    # Repli minimal si l'image n'est pas trouvée.
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([10, 6, 46, 58], radius=6, fill=(240, 244, 250, 255),
                        outline=(40, 90, 160, 255), width=2)
    return img


class TrayApp:
    """Fenêtre Tkinter + icône pystray, reliées par une file de commandes."""

    def __init__(self) -> None:
        self._cmds: queue.Queue[str] = queue.Queue()
        self._icon = None
        self._visible = True
        self._last_updated: str | None = None   # horodatage du dernier état affiché
        self._folders_shown: object = None      # dernière liste de dossiers affichée
        self._problems_shown: str | None = None # dernière liste d'échecs affichée
        self._problems: dict[str, dict] = {}    # échecs affichés, par clé
        self._folder_rows: list[str] = []       # chemins, dans l'ordre de la liste
        self._root = tk.Tk()
        self._build_window()

    # -- construction de l'interface -------------------------------------
    def _build_window(self) -> None:
        self._root.title("Scribe")
        self._root.geometry("680x470")
        self._root.minsize(560, 400)
        self._root.protocol("WM_DELETE_WINDOW", self._hide)  # X = masquer

        # Icône de la fenêtre (barre de titre / Alt+Tab).
        icon_png = _asset_path("icon.png")
        if icon_png is not None:
            try:
                self._win_icon = tk.PhotoImage(file=str(icon_png))
                self._root.iconphoto(True, self._win_icon)
            except tk.TclError:
                pass

        header = ttk.Label(self._root, text="Scribe", font=("Segoe UI", 16, "bold"))
        header.pack(anchor="w", padx=12, pady=(8, 2))

        self._tabs = ttk.Notebook(self._root)
        self._tabs.pack(fill="both", expand=True, padx=8, pady=4)
        progress = ttk.Frame(self._tabs)
        folders_tab = ttk.Frame(self._tabs)
        problems = ttk.Frame(self._tabs)
        self._tabs.add(progress, text="Progression")
        self._tabs.add(folders_tab, text="Dossiers surveillés")
        self._tabs.add(problems, text="À voir")
        self._build_progress_tab(progress)
        self._build_folders_tab(folders_tab)
        self._build_problems_tab(problems)

        bottom = ttk.Frame(self._root)
        bottom.pack(fill="x", padx=12, pady=(0, 8))
        self._updated_var = tk.StringVar(value="")
        ttk.Label(bottom, textvariable=self._updated_var,
                  foreground="#888").pack(side="left")
        ttk.Button(bottom, text="Masquer", command=self._hide).pack(side="right")

    def _build_progress_tab(self, tab: ttk.Frame) -> None:
        self._count_var = tk.StringVar(value="Initialisation…")
        ttk.Label(tab, textvariable=self._count_var,
                  font=("Segoe UI", 11)).pack(anchor="w", padx=12, pady=(10, 0))

        self._bar = ttk.Progressbar(tab, mode="determinate")
        self._bar.pack(fill="x", padx=12, pady=8)

        self._current_var = tk.StringVar(value="")
        ttk.Label(tab, textvariable=self._current_var,
                  foreground="#1a5aa0").pack(anchor="w", padx=12)

        self._pending_var = tk.StringVar(value="")
        ttk.Label(tab, textvariable=self._pending_var).pack(anchor="w", padx=12)

        self._online_var = tk.StringVar(value="")
        ttk.Label(tab, textvariable=self._online_var,
                  foreground="#666").pack(anchor="w", padx=12)

        ttk.Label(tab, text="Derniers fichiers examinés :").pack(
            anchor="w", padx=12, pady=(10, 0))
        self._recent = tk.Listbox(tab, height=7)
        self._recent.pack(fill="both", expand=True, padx=12, pady=4)

        btns = ttk.Frame(tab)
        btns.pack(fill="x", padx=12, pady=8)
        self._pause_btn = ttk.Button(btns, text="Mettre en pause",
                                     command=self._toggle_pause)
        self._pause_btn.pack(side="left")
        ttk.Button(btns, text="Ouvrir le journal",
                   command=lambda: _open(_log_path())).pack(side="left", padx=6)

    def _build_folders_tab(self, tab: ttk.Frame) -> None:
        ttk.Label(
            tab, wraplength=590, justify="left",
            text="Scribe ne regarde que les dossiers ci-dessous, sous-dossiers "
                 "compris. Moins il y en a, moins il sollicite le poste. "
                 "Les fichiers OneDrive « en ligne uniquement » sont ignorés "
                 "tant qu'ils ne sont pas téléchargés.",
        ).pack(anchor="w", padx=12, pady=(10, 4))

        self._folder_list = tk.Listbox(tab, height=8, activestyle="none")
        self._folder_list.pack(fill="both", expand=True, padx=12, pady=4)

        btns = ttk.Frame(tab)
        btns.pack(fill="x", padx=12, pady=8)
        ttk.Button(btns, text="Ajouter…", command=self._add_folder).pack(side="left")
        ttk.Button(btns, text="Retirer", command=self._remove_folder).pack(
            side="left", padx=6)
        ttk.Button(btns, text="Ouvrir", command=self._open_folder).pack(side="left")

        self._folders_note = tk.StringVar(value="")
        ttk.Label(tab, textvariable=self._folders_note, foreground="#666",
                  wraplength=590, justify="left").pack(anchor="w", padx=12,
                                                       pady=(0, 8))

    def _build_problems_tab(self, tab: ttk.Frame) -> None:
        self._problems_intro = tk.StringVar(value="")
        ttk.Label(tab, textvariable=self._problems_intro, wraplength=590,
                  justify="left").pack(anchor="w", padx=12, pady=(10, 4))

        table = ttk.Frame(tab)
        table.pack(fill="both", expand=True, padx=12, pady=4)
        self._tree = ttk.Treeview(table, columns=("file", "cause", "at"),
                                  show="headings", height=5, selectmode="browse")
        self._tree.heading("file", text="Fichier")
        self._tree.heading("cause", text="Cause")
        self._tree.heading("at", text="Depuis le")
        self._tree.column("file", width=200, anchor="w")
        self._tree.column("cause", width=270, anchor="w")
        self._tree.column("at", width=130, anchor="w", stretch=False)
        scroll = ttk.Scrollbar(table, orient="vertical", command=self._tree.yview)
        self._tree.configure(yscrollcommand=scroll.set)
        self._tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self._tree.bind("<<TreeviewSelect>>", lambda _e: self._show_problem())

        self._detail = tk.Text(tab, height=6, wrap="word", relief="flat",
                               background=self._root.cget("background"),
                               font=("Segoe UI", 9))
        self._detail.tag_configure("titre", font=("Segoe UI", 9, "bold"))
        self._detail.tag_configure("gris", foreground="#666")
        self._detail.pack(fill="x", padx=12, pady=(2, 0))
        self._detail.configure(state="disabled")

        btns = ttk.Frame(tab)
        btns.pack(fill="x", padx=12, pady=8)
        self._problem_buttons = [
            ttk.Button(btns, text="Réessayer", command=self._retry_problem),
            ttk.Button(btns, text="Ouvrir l'emplacement",
                       command=self._reveal_problem),
            ttk.Button(btns, text="Ne plus signaler",
                       command=self._ignore_problem),
            ttk.Button(btns, text="Copier le détail",
                       command=self._copy_problem),
        ]
        for i, button in enumerate(self._problem_buttons):
            button.pack(side="left", padx=(0 if i == 0 else 6, 0))

    # -- rafraîchissement -------------------------------------------------
    def _refresh(self) -> None:
        # Un seul accès disque pour l'état de pause (il en fallait trois).
        paused = control.is_paused(paths.data_dir())
        st = read_status(_status_path())

        if st:
            done = st.get("done", 0)
            total = st.get("total", 0)
            pending = st.get("pending", 0)
            current = st.get("current_name")
            updated = st.get("updated", "")
            problems = st.get("problems") or []

            if self._icon is not None:
                suffix = " (en pause)" if paused else ""
                if problems:
                    suffix += f" — {len(problems)} à voir"
                self._icon.title = f"Scribe : {done}/{total} examinés{suffix}"

            # Fenêtre masquée : l'infobulle suffit, on ne redessine rien.
            # Rien de neuf depuis le dernier passage : idem.
            if self._visible and updated != self._last_updated:
                self._last_updated = updated
                self._paint(st, done, total, pending, current, updated, paused)
                self._paint_problems(problems)
        elif self._visible:
            self._count_var.set("En attente du service Scribe…")
            self._current_var.set("Le service n'a pas encore publié d'état.")

        if self._visible:
            self._update_pause_button()
            self._paint_folders(st or {})
        # Traiter les commandes venues de l'icône (thread pystray).
        self._drain_commands()
        self._root.after(
            POLL_VISIBLE_MS if self._visible else POLL_HIDDEN_MS, self._refresh
        )

    def _paint(self, st, done, total, pending, current, updated, paused) -> None:
        """Met à jour l'onglet Progression. Fenêtre visible uniquement."""
        ocr = st.get("ocr")
        if ocr is None:
            self._count_var.set(f"{done} sur {total} PDF traités")
        else:
            # On distingue ce qui a été océrisé de ce qui était déjà à jour :
            # sans cela, un simple contrôle gonflait le compteur comme un
            # véritable traitement.
            self._count_var.set(
                f"{done} sur {total} PDF examinés — {ocr} océrisé(s), "
                f"{st.get('skipped', 0)} déjà à jour"
            )
        self._bar["maximum"] = max(total, 1)
        self._bar["value"] = done

        if paused:
            reason = st.get("pause_reason")
            self._current_var.set(
                f"⏸ En pause — {reason} (voir l'onglet « À voir »)" if reason
                else "⏸ En pause — traitement suspendu")
        elif current:
            self._current_var.set(f"En cours : {current}")
        elif pending == 0:
            self._current_var.set("À jour — tous les PDF sont traités ✔")
        else:
            self._current_var.set("En attente…")

        self._pending_var.set(f"Restant en file : {pending}")
        online = st.get("online", 0)
        self._online_var.set(
            f"{online} PDF en ligne uniquement (OneDrive) : ignorés, non téléchargés"
            if online else "")
        self._updated_var.set(f"Mis à jour à {updated}")

        self._recent.delete(0, tk.END)
        for item in st.get("recent", []):
            self._recent.insert(
                tk.END, f"{item.get('at', '')}  {item.get('file', '')}  "
                        f"[{item.get('status', '')}]")

    # -- onglet « Dossiers surveillés » -----------------------------------
    def _paint_folders(self, st: dict) -> None:
        """Affiche la liste, avec ce que le service en dit (présent ou non)."""
        wanted = _watched_folders()
        known = {folders.norm(f.get("path", "")): bool(f.get("ok"))
                 for f in st.get("folders") or []}
        shown = (tuple(wanted), tuple(sorted(known.items())))
        if shown == self._folders_shown:
            return
        self._folders_shown = shown

        selected = self._selected_folder()
        self._folder_rows = wanted
        self._folder_list.delete(0, tk.END)
        for i, folder in enumerate(wanted):
            ok = known.get(folders.norm(folder))
            if ok is None and not known:
                ok = True     # service muet : on n'affiche pas d'alerte infondée
            if ok is None:
                suffix = "    (prise en compte en cours…)"
            elif ok:
                suffix = ""
            else:
                suffix = "    (introuvable — ignoré tant qu'il est absent)"
            self._folder_list.insert(tk.END, f"{folder}{suffix}")
            if ok is False:
                self._folder_list.itemconfig(i, foreground="#b00020")
            if folder == selected:
                self._folder_list.selection_set(i)

        if not wanted:
            self._folders_note.set(
                "Aucun dossier : Scribe ne surveille rien. Cliquez sur « Ajouter… ».")
        else:
            self._folders_note.set(
                "Les changements sont pris en compte en quelques secondes, "
                "sans redémarrage.")

    def _selected_folder(self) -> str | None:
        selection = self._folder_list.curselection()
        if selection and selection[0] < len(self._folder_rows):
            return self._folder_rows[selection[0]]
        return None

    def _save_folders(self, new_list: list[str]) -> None:
        try:
            folders.save(paths.data_dir(), new_list)
        except OSError as exc:
            messagebox.showerror(
                "Scribe",
                "La liste des dossiers n'a pas pu être enregistrée.\n\n"
                f"{exc}\n\nVérifiez les droits d'écriture sur le dossier "
                f"{paths.data_dir()}.",
                parent=self._root)
            return
        self._folders_shown = None      # force le réaffichage immédiat
        self._paint_folders(read_status(_status_path()) or {})

    def _add_folder(self) -> None:
        chosen = filedialog.askdirectory(
            parent=self._root, title="Dossier à surveiller", mustexist=True)
        if not chosen:
            return
        chosen = os.path.normpath(chosen)
        current = _watched_folders()
        verdict, concerned = folders.check_addition(current, chosen)
        if verdict == "couvert":
            messagebox.showinfo(
                "Scribe",
                "Ce dossier est déjà surveillé, par :\n\n"
                f"{concerned[0]}\n\nIl n'y a rien à ajouter.",
                parent=self._root)
            return
        if verdict == "englobe":
            if not messagebox.askyesno(
                "Scribe",
                "Ce dossier contient des dossiers déjà surveillés :\n\n"
                + "\n".join(concerned)
                + "\n\nIls seront remplacés par le nouveau dossier, qui les "
                  "englobe. Continuer ?",
                parent=self._root,
            ):
                return
        self._save_folders(folders.add(current, chosen))

    def _remove_folder(self) -> None:
        folder = self._selected_folder()
        if folder is None:
            messagebox.showinfo("Scribe", "Sélectionnez d'abord un dossier.",
                                parent=self._root)
            return
        if not messagebox.askyesno(
            "Scribe",
            f"Ne plus surveiller ce dossier ?\n\n{folder}\n\n"
            "Aucun fichier ne sera supprimé ni modifié : Scribe cessera "
            "seulement de le regarder.",
            parent=self._root,
        ):
            return
        self._save_folders(folders.remove(_watched_folders(), folder))

    def _open_folder(self) -> None:
        folder = self._selected_folder()
        if folder is None and len(self._folder_rows) == 1:
            folder = self._folder_rows[0]
        if folder is not None:
            _open(Path(folder))

    # -- onglet « À voir » -------------------------------------------------
    def _paint_problems(self, problems: list[dict]) -> None:
        fingerprint = json.dumps(problems, sort_keys=True, ensure_ascii=False)
        if fingerprint == self._problems_shown:
            return
        self._problems_shown = fingerprint

        n = len(problems)
        self._tabs.tab(TAB_PROBLEMS, text=f"À voir ({n})" if n else "À voir")
        self._problems_intro.set(
            "Aucun fichier en échec : tout ce que Scribe a examiné a pu être traité."
            if n == 0 else
            "Scribe n'a pas pu traiter ces fichiers. Sélectionnez-en un pour "
            "voir la cause et ce qu'il convient de faire.")

        selected = self._selected_problem_key()
        self._problems = {p.get("key", p.get("path", "")): p for p in problems}
        self._tree.delete(*self._tree.get_children())
        for key, p in self._problems.items():
            self._tree.insert("", tk.END, iid=key, values=(
                p.get("file", ""), p.get("label", ""), p.get("at", "")))
        if selected in self._problems:
            self._tree.selection_set(selected)
        elif self._problems:
            self._tree.selection_set(next(iter(self._problems)))
        self._show_problem()

    def _selected_problem_key(self) -> str | None:
        selection = self._tree.selection()
        return selection[0] if selection else None

    def _selected_problem(self) -> dict | None:
        key = self._selected_problem_key()
        return self._problems.get(key) if key else None

    def _show_problem(self) -> None:
        """Affiche la cause et la conduite à tenir pour l'échec sélectionné."""
        p = self._selected_problem()
        self._detail.configure(state="normal")
        self._detail.delete("1.0", tk.END)
        if p is not None:
            self._detail.insert(tk.END, p.get("label", ""), "titre")
            if p.get("auto_retry"):
                self._detail.insert(
                    tk.END, "  —  Scribe réessaiera de lui-même.", "gris")
            self._detail.insert(tk.END, "\n" + p.get("solution", "") + "\n")
            self._detail.insert(tk.END, p.get("path", ""), "gris")
            if p.get("detail"):
                self._detail.insert(
                    tk.END, "\nDétail technique : " + p["detail"], "gris")
        self._detail.configure(state="disabled")
        for button in self._problem_buttons:
            button.state(["!disabled"] if p is not None else ["disabled"])

    def _request(self, action: str) -> None:
        p = self._selected_problem()
        if p is None:
            return
        if not control.post_request(paths.data_dir(), action, p["key"]):
            messagebox.showerror(
                "Scribe",
                "La demande n'a pas pu être transmise au service "
                f"(écriture impossible dans {paths.data_dir()}).",
                parent=self._root)

    def _retry_problem(self) -> None:
        self._request(control.ACTION_RETRY)

    def _ignore_problem(self) -> None:
        p = self._selected_problem()
        if p is None:
            return
        if messagebox.askyesno(
            "Scribe",
            f"Ne plus signaler ce fichier ?\n\n{p.get('path', '')}\n\n"
            "Scribe ne le traitera plus et ne l'affichera plus, sauf si le "
            "fichier est modifié. Le fichier lui-même n'est pas touché.",
            parent=self._root,
        ):
            self._request(control.ACTION_IGNORE)

    def _reveal_problem(self) -> None:
        p = self._selected_problem()
        if p is not None:
            _reveal(Path(p.get("path", "")))

    def _copy_problem(self) -> None:
        p = self._selected_problem()
        if p is None:
            return
        text = (f"Fichier : {p.get('path', '')}\n"
                f"Cause : {p.get('label', '')}\n"
                f"Depuis le : {p.get('at', '')} ({p.get('count', 1)} échec(s))\n"
                f"Détail technique : {p.get('detail') or '—'}")
        self._root.clipboard_clear()
        self._root.clipboard_append(text)

    def _drain_commands(self) -> None:
        try:
            while True:
                cmd = self._cmds.get_nowait()
                if cmd == "show":
                    self._show()
                elif cmd == "pause":
                    self._toggle_pause()
                elif cmd == "folders":
                    self._show(TAB_FOLDERS)
                elif cmd == "problems":
                    self._show(TAB_PROBLEMS)
                elif cmd == "log":
                    _open(_log_path())
                elif cmd == "quit":
                    self._quit()
        except queue.Empty:
            pass

    # -- pause / reprise --------------------------------------------------
    def _toggle_pause(self) -> None:
        paused = control.is_paused(paths.data_dir())
        control.set_paused(paths.data_dir(), not paused)
        self._update_pause_button()

    def _update_pause_button(self) -> None:
        paused = control.is_paused(paths.data_dir())
        self._pause_btn.config(text="Reprendre" if paused else "Mettre en pause")

    # -- fenêtre : afficher / masquer / quitter --------------------------
    def _show(self, tab: int | None = None) -> None:
        self._root.deiconify()
        self._root.lift()
        self._root.focus_force()
        self._visible = True
        self._last_updated = None   # force un réaffichage complet
        if tab is not None:
            self._tabs.select(tab)

    def _hide(self) -> None:
        # Masquer dans la barre des tâches si l'icône existe, sinon réduire.
        if self._icon is not None:
            self._root.withdraw()
        else:
            self._root.iconify()
        self._visible = False

    def _quit(self) -> None:
        if self._icon is not None:
            try:
                self._icon.stop()
            except Exception:  # noqa: BLE001
                pass
        self._root.destroy()

    # -- icône de la barre des tâches ------------------------------------
    def _start_tray(self) -> None:
        if not _HAS_TRAY:
            return
        menu = pystray.Menu(
            pystray.MenuItem("Afficher la progression",
                             lambda: self._cmds.put("show"), default=True),
            pystray.MenuItem("Mettre en pause / Reprendre",
                             lambda: self._cmds.put("pause")),
            pystray.MenuItem("Dossiers surveillés…",
                             lambda: self._cmds.put("folders")),
            pystray.MenuItem("Fichiers à voir…",
                             lambda: self._cmds.put("problems")),
            pystray.MenuItem("Ouvrir le journal",
                             lambda: self._cmds.put("log")),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quitter", lambda: self._cmds.put("quit")),
        )
        self._icon = pystray.Icon("scribe", _make_icon_image(), "Scribe", menu)
        threading.Thread(target=self._icon.run, daemon=True).start()

    # -- boucle principale -----------------------------------------------
    def run(self) -> None:
        self._start_tray()
        if not _watched_folders():
            # Rien n'est surveillé (première installation) : Scribe ne ferait
            # rien. On ouvre la fenêtre là où l'on choisit les dossiers, au
            # lieu de démarrer caché dans la barre des tâches.
            self._tabs.select(TAB_FOLDERS)
        elif self._icon is not None:
            self._root.withdraw()  # démarre discrètement dans la barre des tâches
            self._visible = False
        self._root.after(500, self._refresh)
        self._root.mainloop()


def main(argv: list[str] | None = None) -> int:
    paths.configure_engines()  # sans effet ici, mais cohérent
    try:
        TrayApp().run()
    except tk.TclError as exc:
        print(f"Interface indisponible : {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
