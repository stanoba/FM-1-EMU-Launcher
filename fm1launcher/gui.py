"""The window: a Play page (pick, download, update and start firmwares) and a Settings page."""

from __future__ import annotations

import math
import os
import queue
import sys
import threading
import time
import tkinter as tk
import webbrowser
from tkinter import filedialog, messagebox, ttk
from tkinter import font as tkfont

from . import APP_NAME, PROJECT_URL, __version__, catalog, midi
from .catalog import Firmware, local_time
from .config import Config, relative_to_root, to_int
from .core import Launcher
from .emulator import FLASH_CHIPS, IS_WINDOWS, open_path, show_command

IS_MAC = sys.platform == "darwin"
LINK = "#0b5cad"
HINT = "#666666"
WARN = "#9a5b00"

DEFAULT_FONT_SIZE = 14 if IS_MAC else 12
FONT_MIN, FONT_MAX = 8, 24
NAMED_FONTS = ("TkDefaultFont", "TkTextFont", "TkHeadingFont", "TkMenuFont", "TkCaptionFont",
               "TkSmallCaptionFont", "TkIconFont", "TkTooltipFont", "TkFixedFont")

LEGEND = ("✓ downloaded   ↑ update available   ↓ download from the maker's release   "
          "↗ from the maker's page   ⛔ not for this flash chip   ⚠ known problem in the emulator   "
          "·   Installs, 7 days, Stars: The Firmware Hub's statistics")

# id, heading, width in average characters, anchor, stretches
COLUMNS = (
    ("fav", "★", 3, "center", False),
    ("state", "", 3, "center", False),
    ("name", "Name", 20, "w", False),
    ("version", "Version", 10, "w", False),
    ("author", "Author", 13, "w", False),
    ("kind", "Type", 8, "w", False),
    ("installs", "Installs", 8, "e", False),
    ("week", "7 days", 7, "e", False),
    ("stars", "Stars", 6, "e", False),
    ("updated", "Updated", 10, "center", False),
    ("mhz", "Min MHz", 8, "center", False),
    ("notes", "Notes", 22, "w", True),
)
COLUMN_IDS = {c[0] for c in COLUMNS} | {"added"}
DESCENDING_FIRST = {"installs", "week", "stars", "updated", "added"}
SORTS = {
    "Name": ("name", False),
    "Most installed": ("installs", True),
    "Trending (7 days)": ("week", True),
    "GitHub stars": ("stars", True),
    "Recently updated": ("updated", True),
    "Recently added": ("added", True),
}
BY_COLUMN = "By column"
FLASH_CHOICES = {"Default": None, "Keep": True, "Don't keep": False}


def state_icon(fw: Firmware) -> str:
    if fw.blocked:
        return "⛔"
    if fw.newer_id:
        return "↑"
    if fw.file:
        return "✓"
    if fw.downloadable:
        return "↓"
    return "↗"


def first_note(fw: Firmware) -> str:
    if fw.blocked:
        return "Not for the UC25HQ80 flash chip"
    if fw.emu_problem:
        return "⚠ " + fw.emu_problem
    return fw.notes[0] if fw.notes else ""


def count(n) -> str:
    return f"{n:,}" if n is not None else ""


def sort_value(fw: Firmware, col: str, favs: set):
    """The value a column sorts by; None sorts last whichever the direction."""
    hub = fw.source == "hub"
    if col == "fav":
        return 0 if fw.id in favs else 1
    if col == "state":
        return "↑✓↓↗⛔".find(state_icon(fw))
    if col == "name":
        return fw.name.lower()
    if col == "version":
        return fw.version.lower() or None
    if col == "author":
        return fw.author.lower() or None
    if col == "kind":
        return ", ".join(fw.kinds) or None
    if col == "installs":       # the Hub lists no count for a firmware nobody installed yet
        return fw.installs if fw.installs is not None else (0 if hub else None)
    if col == "week":
        return fw.installs7 if fw.installs7 is not None else (0 if hub else None)
    if col == "stars":
        return fw.stars
    if col == "updated":
        return fw.date or None
    if col == "added":
        return fw.added or None
    if col == "mhz":
        return fw.min_mhz
    if col == "notes":
        return first_note(fw).lower() or None
    return None


def run(cfg: Config) -> int:
    if IS_WINDOWS:
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (AttributeError, OSError):
            pass
    root = tk.Tk()
    App(root, cfg)
    root.mainloop()
    return 0


class ScrollFrame(ttk.Frame):
    """A frame whose content scrolls vertically (the Settings page)."""

    def __init__(self, parent, background: str):
        super().__init__(parent)
        self.canvas = tk.Canvas(self, highlightthickness=0, borderwidth=0, background=background)
        self.vsb = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.inner = ttk.Frame(self.canvas, padding=8)
        self._win = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.canvas.configure(yscrollcommand=self.vsb.set)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.vsb.grid(row=0, column=1, sticky="ns")
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)
        self.inner.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self._win, width=e.width))

    def scroll(self, steps: int) -> None:
        if self.inner.winfo_reqheight() > self.canvas.winfo_height():
            self.canvas.yview_scroll(steps, "units")


class App:
    def __init__(self, root: tk.Tk, cfg: Config):
        self.root = root
        self.cfg = cfg
        self.core = Launcher(cfg)
        self.q: queue.Queue = queue.Queue()
        self.busy: str | None = None
        self.stop = threading.Event()
        self.selected: Firmware | None = None
        self.rows: dict[str, Firmware] = {}
        col = cfg.get("launcher", "sortColumn")
        self.sort_col = col if col in COLUMN_IDS else "name"
        self.sort_desc = bool(cfg.get("launcher", "sortDescending"))
        self._filling = False
        self._save_job = None
        self._was_running = False
        self._wrapped: list[tuple[ttk.Label, int]] = []
        self._pic_img = None            # the shown picture (kept, or Tk forgets it)
        self._pic_path = None
        self._pic_tried: set[str] = set()

        root.title(APP_NAME)
        self._style()
        self.font_size = to_int(cfg.get("appearance", "fontSize"), FONT_MIN, FONT_MAX) or DEFAULT_FONT_SIZE
        self._apply_fonts()
        self._vint = (root.register(lambda s: s == "" or s.isdigit()), "%P")
        self._vnum = (root.register(lambda s: s == "" or s.replace(".", "", 1).isdigit()), "%P")

        self._build_statusbar()             # packed first, so it always keeps its place at the bottom
        nb = ttk.Notebook(root)
        nb.pack(fill="both", expand=True, padx=8, pady=(8, 0))
        self.play_tab = ttk.Frame(nb, padding=8)
        bg = ttk.Style(root).lookup("TFrame", "background") or root.cget("background")
        self.settings_scroll = ScrollFrame(nb, bg)
        nb.add(self.play_tab, text="   Play   ")
        nb.add(self.settings_scroll, text="   Settings   ")
        self._build_play()
        self._build_settings()
        self._apply_fonts()
        self._initial_geometry()

        self._fw_sig = self.fw_signature()      # what FW/ held when the list was built
        self.fill_list(select=cfg.get("launcher", "last"))
        self.update_status()
        if cfg.error:
            messagebox.showwarning(APP_NAME, cfg.error)
        self._bind_keys()
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.after(150, self.poll)
        root.after(500, lambda: self.refresh_lists(auto=True))

    # ================================================================== look
    def _style(self) -> None:
        s = ttk.Style(self.root)
        base = tkfont.nametofont("TkDefaultFont")
        self.f_title = base.copy()
        self.f_bold = base.copy()
        self.f_link = base.copy()
        s.configure("Title.TLabel", font=self.f_title)
        s.configure("Bold.TLabel", font=self.f_bold)
        s.configure("Hint.TLabel", foreground=HINT)
        s.configure("Warn.TLabel", foreground=WARN)
        s.configure("Link.TLabel", foreground=LINK, font=self.f_link)
        s.configure("Play.TButton", font=self.f_bold, padding=(14, 4))
        self.root.option_add("*TCombobox*Listbox.font", "TkDefaultFont")

    def _apply_fonts(self) -> None:
        size = self.font_size
        for name in NAMED_FONTS:
            try:
                tkfont.nametofont(name).configure(size=size)
            except tk.TclError:
                pass
        base = tkfont.nametofont("TkDefaultFont")
        family = base.cget("family")
        self.f_title.configure(family=family, size=size + 5, weight="bold")
        self.f_bold.configure(family=family, size=size, weight="bold")
        self.f_link.configure(family=family, size=size, underline=True)
        self.char_w = max(1, base.measure("0"))
        self.line_h = max(1, base.metrics("linespace"))
        ttk.Style(self.root).configure("Treeview", rowheight=int(self.line_h * 1.5))
        if hasattr(self, "tree"):
            for cid, _head, chars, anchor, stretch in COLUMNS:
                self.tree.column(cid, width=(chars + 1) * self.char_w, minwidth=3 * self.char_w,
                                 stretch=stretch, anchor=anchor)
        for lbl, chars in self._wrapped:
            lbl.configure(wraplength=chars * self.char_w)

    def set_font_size(self, size: int) -> None:
        size = max(FONT_MIN, min(FONT_MAX, int(size)))
        if size == self.font_size:
            return
        self.font_size = size
        self.cfg.set("appearance", "fontSize", size)
        self.schedule_save()
        self._apply_fonts()
        if hasattr(self, "v_font") and self.v_font.get() != str(size):
            self.v_font.set(str(size))

    def _initial_geometry(self) -> None:
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        w = min(sw - 60, self.char_w * 132 + 80)
        h = min(sh - 100, self.line_h * 44)
        self.root.geometry(f"{w}x{h}")
        self.root.minsize(min(w, self.char_w * 90), min(h, self.line_h * 26))

    def _bind_keys(self) -> None:
        r = self.root
        mod = "Command" if IS_MAC else "Control"
        r.bind_all(f"<{mod}-Key-f>", lambda e: self.e_search.focus_set())
        r.bind_all("<Key-F5>", lambda e: self.refresh_local())
        r.bind("<FocusIn>", lambda e: self.refresh_local(only_if_changed=True), add="+")
        for key in ("plus", "equal", "KP_Add"):
            r.bind_all(f"<{mod}-Key-{key}>", lambda e: self.set_font_size(self.font_size + 1))
        for key in ("minus", "KP_Subtract"):
            r.bind_all(f"<{mod}-Key-{key}>", lambda e: self.set_font_size(self.font_size - 1))
        r.bind_all(f"<{mod}-Key-0>", lambda e: self.set_font_size(DEFAULT_FONT_SIZE))
        # the wheel scrolls the Settings page, and never changes a value it passes over
        for cls in ("TCombobox", "TSpinbox"):
            for ev in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
                r.unbind_class(cls, ev)
        for ev in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            r.bind_all(ev, self._on_wheel, add="+")

    def _on_wheel(self, e) -> None:
        w = self.root.winfo_containing(e.x_root, e.y_root)
        if w is None or not str(w).startswith(str(self.settings_scroll)):
            return
        if getattr(e, "num", None) == 4:
            steps = -1
        elif getattr(e, "num", None) == 5:
            steps = 1
        elif IS_MAC:
            steps = -e.delta
        else:
            steps = -int(e.delta / 120) or (-1 if e.delta > 0 else 1)
        self.settings_scroll.scroll(steps)

    def link(self, parent, text: str, url: str = "", **kw) -> ttk.Label:
        lbl = ttk.Label(parent, text=text, style="Link.TLabel", cursor="hand2", **kw)
        lbl.url = url
        lbl.bind("<Button-1>", lambda e: lbl.url and webbrowser.open(lbl.url))
        return lbl

    def hint(self, parent, text: str, chars: int) -> ttk.Label:
        """A grey note that wraps at about `chars` characters, whatever the text size."""
        lbl = ttk.Label(parent, text=text, style="Hint.TLabel", justify="left")
        self._wrapped.append((lbl, chars))
        return lbl

    # ================================================================== status bar
    def _build_statusbar(self) -> None:
        bar = ttk.Frame(self.root, padding=(10, 4, 10, 6))
        bar.pack(side="bottom", fill="x")
        right = ttk.Frame(bar)
        right.pack(side="right")
        self.link(right, catalog.HUB_ATTRIBUTION, catalog.HUB_HOME).pack(side="left")
        ttk.Label(right, text=" · ", style="Hint.TLabel").pack(side="left")
        self.link(right, catalog.CC_BY_NAME, catalog.CC_BY_URL).pack(side="left")
        self.status = ttk.Label(bar, text="")
        self.status.pack(side="left")
        self.progress = ttk.Progressbar(bar, length=160, mode="determinate")
        self.b_stop = ttk.Button(bar, text="Stop", command=self.stop.set)

    def set_status(self, text: str) -> None:
        self.status.configure(text=text)

    def update_status(self) -> None:
        if self.busy:
            return
        if self.core.runner.running():
            report = self.core.runner.midi_report()      # what fm1-live connected ("MIDI in: …")
            if not report and str(self.cfg.get("midi", "input") or "all").strip() == "none":
                report = "MIDI off"
            tail = f" · {report}" if report else ""
            self.set_status(f"Playing {self.core.runner.title}{tail} · close the emulator's window to save its flash")
            return
        lists = self.core.lists
        text = f"{sum(1 for fw in self.core.entries if fw.file)} in FW"
        auto, manual = self.core.updates()
        if auto or manual:
            text += f" · {len(auto) + len(manual)} update{'s' if len(auto) + len(manual) > 1 else ''} available"
        if lists.load("hub") is None:
            where = "offline mode" if self.core.offline else "not read yet"
            self.set_status(f"No firmware list ({where}): only the files in FW are shown · {text}")
        elif self.core.offline:
            self.set_status(f"Offline mode · lists from {local_time(lists.fetched('hub'))} · {text}")
        elif lists.error("hub"):
            self.set_status(f"No connection · using the lists from {local_time(lists.fetched('hub'))} · {text}")
        else:
            self.set_status(f"Lists from {local_time(lists.fetched('hub'))} · {text}")

    # ================================================================== Play page
    def _build_play(self) -> None:
        t = self.play_tab
        cfg = self.cfg
        bar = ttk.Frame(t)
        bar.pack(fill="x")
        ttk.Label(bar, text="Search").pack(side="left")
        self.v_search = tk.StringVar()
        self.e_search = ttk.Entry(bar, textvariable=self.v_search, width=24)
        self.e_search.pack(side="left", padx=(6, 16))
        ttk.Label(bar, text="Type").pack(side="left")
        self.v_kind = tk.StringVar(value=cfg.get("launcher", "kind") or "All")
        self.cb_kind = ttk.Combobox(bar, textvariable=self.v_kind, state="readonly", width=10)
        self.cb_kind.pack(side="left", padx=(6, 16))
        ttk.Label(bar, text="Sort").pack(side="left")
        self.v_sort = tk.StringVar(value=self._sort_name())
        ttk.Combobox(bar, textvariable=self.v_sort, values=list(SORTS), state="readonly",
                     width=17).pack(side="left", padx=(6, 0))
        self.lbl_count = ttk.Label(bar, style="Hint.TLabel")
        self.lbl_count.pack(side="right")

        bar2 = ttk.Frame(t)
        bar2.pack(fill="x", pady=(6, 0))
        self.v_dl_only = tk.BooleanVar(value=bool(cfg.get("launcher", "downloadedOnly")))
        self.v_beta = tk.BooleanVar(value=bool(cfg.get("launcher", "showBeta")))
        self.v_fav_only = tk.BooleanVar(value=bool(cfg.get("launcher", "favoritesOnly")))
        for text, var in (("Downloaded only", self.v_dl_only), ("Show beta", self.v_beta),
                          ("Favorites only", self.v_fav_only)):
            ttk.Checkbutton(bar2, text=text, variable=var).pack(side="left", padx=(0, 14))
        self.b_update_all = ttk.Button(bar2, text="Update all", command=self.on_update_all)
        self.b_update_all.pack(side="right")
        self.b_download_shown = ttk.Button(bar2, text="Download shown", command=self.on_download_shown)
        self.b_download_shown.pack(side="right", padx=(0, 8))
        self.b_refresh = ttk.Button(bar2, text="↻ Refresh", command=self.refresh_local)
        self.b_refresh.pack(side="right", padx=(0, 8))
        for v in (self.v_search, self.v_kind, self.v_dl_only, self.v_beta, self.v_fav_only):
            v.trace_add("write", lambda *_: self.on_filter())
        self.v_sort.trace_add("write", lambda *_: self.on_sort_choice())

        pane = ttk.PanedWindow(t, orient="vertical")
        pane.pack(fill="both", expand=True, pady=(8, 0))

        lf = ttk.Frame(pane)
        self.tree = ttk.Treeview(lf, columns=[c[0] for c in COLUMNS], show="headings", selectmode="browse")
        for cid, _head, _chars, _anchor, _stretch in COLUMNS:
            self.tree.heading(cid, command=lambda c=cid: self.sort_by(c))
        self.tree.tag_configure("blocked", foreground="#999999")
        self.tree.tag_configure("problem", foreground=WARN)
        self.tree.tag_configure("local", foreground="#2f5f2f")
        sb = ttk.Scrollbar(lf, orient="vertical", command=self.tree.yview)
        sbx = ttk.Scrollbar(lf, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=sb.set, xscrollcommand=sbx.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        sb.grid(row=0, column=1, sticky="ns")
        sbx.grid(row=1, column=0, sticky="ew")
        self.lbl_legend = ttk.Label(lf, text=LEGEND, style="Hint.TLabel", justify="left")
        self.lbl_legend.grid(row=2, column=0, columnspan=2, sticky="w", pady=(4, 0))
        lf.bind("<Configure>", lambda e: self.lbl_legend.configure(wraplength=max(200, e.width - 10)))
        lf.rowconfigure(0, weight=1)
        lf.columnconfigure(0, weight=1)
        self.tree.bind("<<TreeviewSelect>>", self.on_select)
        self.tree.bind("<Double-1>", lambda e: self.tree.identify_row(e.y) and self.on_play())
        self.tree.bind("<Return>", lambda e: self.on_play())
        self.tree.bind("<Delete>", lambda e: self.on_delete())
        pane.add(lf, weight=1)          # the list takes the spare height; the details keep theirs
        self._update_headings()

        d = ttk.Frame(pane, padding=(0, 10, 0, 0))
        pane.add(d, weight=0)
        d.columnconfigure(0, weight=1)
        top = ttk.Frame(d)
        top.grid(row=0, column=0, sticky="ew")
        self.lbl_title = ttk.Label(top, text="", style="Title.TLabel")
        self.lbl_title.pack(side="left")
        self.b_fav = ttk.Button(top, text="☆ Favorite", command=self.on_favorite)
        self.b_fav.pack(side="right")
        self.lbl_meta = ttk.Label(d, text="", style="Hint.TLabel")
        self.lbl_meta.grid(row=1, column=0, sticky="w", pady=(2, 0))
        links = ttk.Frame(d)
        links.grid(row=2, column=0, sticky="w", pady=(2, 4))
        self.l_repo = self.link(links, "Repository")
        self.l_page = self.link(links, "Release page")
        self.l_hub = self.link(links, "Firmware Hub page")
        self.l_cheat = self.link(links, "Cheat sheet")
        self.l_folder = self.link(links, "Show in folder")
        self.l_folder.bind("<Button-1>", lambda e: self.selected and self.selected.file
                           and open_path(self.selected.file.parent))
        self.l_pic = self.link(links, "Picture")
        self.l_pic.bind("<Button-1>", lambda e: self._pic_path and open_path(self._pic_path))
        # the maker's picture, saved next to the package; a click opens it in the system's viewer
        self.pic = ttk.Label(d, cursor="hand2")
        self.pic.grid(row=0, column=1, rowspan=5, sticky="ne", padx=(16, 0))
        self.pic.bind("<Button-1>", lambda e: self._pic_path and open_path(self._pic_path))
        self.pic.grid_remove()
        self.t_about = tk.Text(d, height=3, wrap="word", relief="flat", borderwidth=0,
                               background=self.root.cget("background"), font="TkDefaultFont")
        self.t_about.grid(row=3, column=0, sticky="nsew")
        d.rowconfigure(3, weight=1)
        self.lbl_notes = ttk.Label(d, text="", style="Warn.TLabel", justify="left")
        self.lbl_notes.grid(row=4, column=0, sticky="w", pady=(4, 0))
        d.bind("<Configure>", lambda e: self.lbl_notes.configure(wraplength=max(
            300, e.width - 40 - (self.pic.winfo_width() if self._pic_img else 0))))

        per = ttk.LabelFrame(d, text="This firmware", padding=(8, 4))
        per.grid(row=5, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        ttk.Label(per, text="CPU clock").grid(row=0, column=0, sticky="w", pady=2)
        self.v_fw_mhz = tk.StringVar()
        ttk.Entry(per, textvariable=self.v_fw_mhz, width=6, validate="key",
                  validatecommand=self._vint).grid(row=0, column=1, sticky="w", padx=(6, 4))
        self.lbl_fw_mhz = ttk.Label(per, text="MHz", style="Hint.TLabel")
        self.lbl_fw_mhz.grid(row=0, column=2, sticky="w", padx=(0, 20))
        ttk.Label(per, text="DX7 bank").grid(row=0, column=3, sticky="w")
        self.v_fw_syx = tk.StringVar()
        ttk.Entry(per, textvariable=self.v_fw_syx).grid(row=0, column=4, sticky="ew", padx=(6, 4))
        ttk.Button(per, text="…", width=3, command=self.on_pick_syx).grid(row=0, column=5)
        ttk.Label(per, text="Flash").grid(row=1, column=0, sticky="w", pady=2)
        self.v_fw_flash = tk.StringVar(value="Default")
        ttk.Combobox(per, textvariable=self.v_fw_flash, values=list(FLASH_CHOICES), state="readonly",
                     width=10).grid(row=1, column=1, sticky="w", padx=(6, 12))
        ch = ttk.Frame(per)
        ch.grid(row=1, column=2, sticky="w", padx=(0, 20))
        ttk.Label(ch, text="MIDI channel").pack(side="left")
        self.v_fw_ch = tk.StringVar()
        ttk.Entry(ch, textvariable=self.v_fw_ch, width=3, validate="key",
                  validatecommand=self._vint).pack(side="left", padx=(6, 4))
        self.lbl_fw_ch = ttk.Label(ch, text="", style="Hint.TLabel")
        self.lbl_fw_ch.pack(side="left")
        self.v_fw_ch.trace_add("write", lambda *_: self.on_fw_setting("midiChannel", self.v_fw_ch.get() or None))
        ttk.Label(per, text="Extra arguments").grid(row=1, column=3, sticky="w")
        self.v_fw_extra = tk.StringVar()
        ttk.Entry(per, textvariable=self.v_fw_extra).grid(row=1, column=4, columnspan=2, sticky="ew", padx=(6, 0))
        per.columnconfigure(4, weight=1)
        self.v_fw_mhz.trace_add("write", lambda *_: self.on_fw_setting("mhz", self.v_fw_mhz.get() or None))
        self.v_fw_syx.trace_add("write", lambda *_: self.on_fw_setting("syx", self.v_fw_syx.get().strip() or None))
        self.v_fw_flash.trace_add("write", lambda *_: self.on_fw_setting("saveFlash", FLASH_CHOICES.get(self.v_fw_flash.get())))
        self.v_fw_extra.trace_add("write", lambda *_: self.on_fw_setting("extraArgs", self.v_fw_extra.get().strip() or None))

        cmd = ttk.Frame(d)
        cmd.grid(row=6, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        ttk.Label(cmd, text="Command", style="Hint.TLabel").pack(side="left")
        self.v_cmd = tk.StringVar()
        ttk.Entry(cmd, textvariable=self.v_cmd, state="readonly").pack(side="left", fill="x", expand=True, padx=(6, 0))

        acts = ttk.Frame(d)
        acts.grid(row=7, column=0, columnspan=2, sticky="e", pady=(10, 0))
        self.b_delete = ttk.Button(acts, text="Delete…", command=self.on_delete)
        self.b_delete.pack(side="left", padx=(0, 24))
        self.b_download = ttk.Button(acts, text="Download", command=self.on_download)
        self.b_download.pack(side="left", padx=(0, 8))
        self.b_play = ttk.Button(acts, text="▶  Play", style="Play.TButton", command=self.on_play)
        self.b_play.pack(side="left")

    # ------------------------------------------------------------------ list
    def fw_signature(self) -> tuple:
        """What FW/ holds now (names, sizes, times): cheap to read, to notice files added by hand."""
        try:
            with os.scandir(self.cfg.path_of("firmware")) as it:
                return tuple(sorted((e.name, e.stat().st_size, e.stat().st_mtime_ns) for e in it
                                    if e.is_file() and e.name.lower().endswith(".fwsc")))
        except OSError:
            return ()

    def reload(self) -> None:
        """Rebuild the entries from the cached lists and FW/ (no network)."""
        self.core.reload()
        self._fw_sig = self.fw_signature()

    def refresh_local(self, only_if_changed: bool = False) -> None:
        """Look at FW/ again (a firmware saved there by hand, one deleted); no network."""
        if self.busy:
            return
        if only_if_changed and self.fw_signature() == getattr(self, "_fw_sig", None):
            return
        before = sum(1 for fw in self.core.entries if fw.file)
        keep = self.selected.id if self.selected else None
        self.reload()
        self.fill_list(select=keep)
        self.update_status()
        after = sum(1 for fw in self.core.entries if fw.file)
        change = after - before
        news = f"{change} new" if change > 0 else f"{-change} fewer" if change < 0 else "no change"
        self.set_status(self.status.cget("text") + f" · FW rescanned ({news})")

    def _sort_name(self) -> str:
        for name, (col, desc) in SORTS.items():
            if col == self.sort_col and desc == self.sort_desc:
                return name
        return BY_COLUMN

    def _update_headings(self) -> None:
        for cid, head, _chars, _anchor, _stretch in COLUMNS:
            arrow = (" ▼" if self.sort_desc else " ▲") if cid == self.sort_col else ""
            self.tree.heading(cid, text=head + arrow)

    def visible(self) -> list[Firmware]:
        words = self.v_search.get().lower().split()
        kind = self.v_kind.get()
        favs = set(self.cfg.favorites())
        out = []
        for fw in self.core.entries:
            if self.v_dl_only.get() and not fw.file:
                continue
            if not self.v_beta.get() and fw.beta and not fw.file:
                continue
            if self.v_fav_only.get() and fw.id not in favs:
                continue
            if kind and kind != "All" and kind not in fw.kinds:
                continue
            if words:
                hay = " ".join((fw.id, fw.name, fw.author, fw.about, " ".join(fw.kinds), fw.filename)).lower()
                if not all(w in hay for w in words):
                    continue
            out.append(fw)
        out.sort(key=lambda f: f.name.lower())
        have = [f for f in out if sort_value(f, self.sort_col, favs) is not None]
        missing = [f for f in out if sort_value(f, self.sort_col, favs) is None]
        have.sort(key=lambda f: sort_value(f, self.sort_col, favs), reverse=self.sort_desc)
        out = have + missing
        if self.sort_col == "name":
            out.sort(key=lambda f: f.id not in favs)      # sorted by name, favourites come first
        return out

    def fill_list(self, select: str | None = None) -> None:
        kinds = sorted({k for fw in self.core.entries for k in fw.kinds})
        self.cb_kind.configure(values=["All"] + kinds)
        if self.v_kind.get() not in ["All"] + kinds:
            self.v_kind.set("All")
        keep = select or (self.selected.id if self.selected else None)
        favs = set(self.cfg.favorites())
        self.tree.delete(*self.tree.get_children())
        self.rows = {}
        target = None
        rows = self.visible()
        for i, fw in enumerate(rows):
            iid = str(i)
            self.rows[iid] = fw
            tags = ("blocked",) if fw.blocked else ("problem",) if fw.emu_problem else ("local",) if fw.source == "local" else ()
            self.tree.insert("", "end", iid=iid, tags=tags, values=(
                "★" if fw.id in favs else "", state_icon(fw), fw.name, fw.version, fw.author,
                ", ".join(fw.kinds), count(fw.installs), count(fw.installs7), count(fw.stars),
                fw.date, fw.min_mhz or "", first_note(fw)))
            if fw.id == keep:
                target = iid
        self.lbl_count.configure(text=f"{len(rows)} shown")
        if target is None and rows:
            target = "0"
        if target is not None:
            self.tree.selection_set(target)
            self.tree.focus(target)
            self.tree.see(target)
        # now, not on the <<TreeviewSelect>> that Tk delivers later: until then self.selected would
        # still be the entry from before the list was rebuilt (e.g. "not downloaded" after a download)
        self.show_details(self.rows[target] if target is not None else None)
        self.update_bulk_buttons()

    def on_filter(self) -> None:
        self.cfg.set("launcher", "kind", self.v_kind.get())
        self.cfg.set("launcher", "downloadedOnly", self.v_dl_only.get())
        self.cfg.set("launcher", "showBeta", self.v_beta.get())
        self.cfg.set("launcher", "favoritesOnly", self.v_fav_only.get())
        self.schedule_save()
        self.fill_list()

    def _set_sort(self, col: str, desc: bool) -> None:
        self.sort_col, self.sort_desc = col, desc
        self.cfg.set("launcher", "sortColumn", col)
        self.cfg.set("launcher", "sortDescending", desc)
        self.schedule_save()
        self._update_headings()
        name = self._sort_name()
        if self.v_sort.get() != name:
            self._filling = True
            self.v_sort.set(name)
            self._filling = False
        self.fill_list()

    def on_sort_choice(self) -> None:
        if self._filling or self.v_sort.get() not in SORTS:
            return
        self._set_sort(*SORTS[self.v_sort.get()])

    def sort_by(self, col: str) -> None:
        desc = (not self.sort_desc) if self.sort_col == col else (col in DESCENDING_FIRST)
        self._set_sort(col, desc)

    def on_select(self, _e=None) -> None:
        sel = self.tree.selection()
        self.show_details(self.rows.get(sel[0]) if sel else None)

    # ------------------------------------------------------------------ details
    def show_details(self, fw: Firmware | None) -> None:
        self.selected = fw
        self._filling = True
        try:
            self.t_about.configure(state="normal")
            self.t_about.delete("1.0", "end")
            for w in (self.l_repo, self.l_page, self.l_hub, self.l_cheat, self.l_folder, self.l_pic):
                w.pack_forget()
            if fw is None:
                self.lbl_title.configure(text="")
                self.lbl_meta.configure(text="")
                self.lbl_notes.configure(text="")
                for v in (self.v_fw_mhz, self.v_fw_syx, self.v_fw_extra, self.v_fw_ch, self.v_cmd):
                    v.set("")
                self.lbl_fw_ch.configure(text="")
                self.v_fw_flash.set("Default")
                return
            self.lbl_title.configure(text=fw.title)
            meta = []
            if fw.author:
                meta.append(f"by {fw.author}")
            if fw.license:
                meta.append(fw.license)
            if fw.kinds:
                meta.append(", ".join(fw.kinds))
            if fw.beta:
                meta.append("beta")
            if fw.date:
                meta.append(fw.date)
            if fw.installs is not None or fw.stars is not None:
                meta.append(f"{count(fw.installs or 0)} installs ({count(fw.installs7 or 0)} this week), "
                            f"{count(fw.stars or 0)} stars")
            meta.append(fw.file.name if fw.file else f"{fw.filename} (not downloaded)")
            self.lbl_meta.configure(text="  ·  ".join(meta))
            self.l_repo.url = fw.repo_url
            self.l_page.url = fw.page_url if fw.page_url != fw.repo_url else ""
            if self.l_repo.url:
                self.l_repo.pack(side="left", padx=(0, 14))
            if self.l_page.url:
                self.l_page.pack(side="left", padx=(0, 14))
            self.l_hub.url = fw.hub_url
            if fw.hub_url:
                self.l_hub.pack(side="left", padx=(0, 14))
            self.l_cheat.url = fw.cheat_url
            if fw.cheat_url:
                self.l_cheat.pack(side="left", padx=(0, 14))
            if fw.file:
                self.l_folder.pack(side="left", padx=(0, 14))
            self.t_about.insert("1.0", fw.about or "")
            notes = []
            if fw.blocked:
                notes.append(fw.blocked)
            if fw.emu_problem:
                notes.append(f"Known problem in the emulator (fm1-emu project): {fw.emu_problem}")
            if fw.older_file:
                notes.append(f"An older version is in FW: {fw.older_file.name}.")
            notes += fw.notes
            self.lbl_notes.configure(text="\n".join(notes))
            over = self.cfg.fw(fw.id)
            self.v_fw_mhz.set(str(over.get("mhz") or ""))
            self.lbl_fw_mhz.configure(text=f"MHz (min. {fw.min_mhz})" if fw.min_mhz else "MHz")
            self.v_fw_syx.set(over.get("syx") or "")
            flash = over.get("saveFlash")
            self.v_fw_flash.set("Default" if flash is None else "Keep" if flash else "Don't keep")
            self.v_fw_extra.set(over.get("extraArgs") or "")
            self.v_fw_ch.set(str(over.get("midiChannel") or ""))
            own = fw.own_midi_channel
            self.lbl_fw_ch.configure(text=f"(blank: {own})" if own else "")
        finally:
            self.t_about.configure(state="disabled")
            self._filling = False
            self.show_picture(fw)
            self.update_command()
            self.update_buttons()

    # ------------------------------------------------------------------ the maker's picture
    def show_picture(self, fw: Firmware | None) -> None:
        """The picture next to fw's package, or (once per run) fetch it from the maker's repository."""
        path = self.core.picture_of(fw) if fw else None
        self._pic_path = path
        img = self.load_picture(path) if path else None
        self._pic_img = img
        if img is not None:
            self.pic.configure(image=img)
            self.pic.grid()
        else:
            self.pic.configure(image="")
            self.pic.grid_remove()
        if path:
            self.l_pic.pack(side="left", padx=(0, 14))      # also opens a picture this window cannot show
        if (fw is not None and fw.file and path is None and fw.image_url and not self.core.offline
                and fw.id not in self._pic_tried):
            self._pic_tried.add(fw.id)

            def fetch(fw=fw):
                try:
                    got = self.core.fetch_picture(fw)
                except Exception:   # a picture is a nice-to-have: nothing to report
                    got = None
                self.q.put(("picture", fw.id, got))

            threading.Thread(target=fetch, daemon=True).start()

    def load_picture(self, path):
        """A PhotoImage that fits the details' corner. PNG and GIF need nothing else; JPEG and WebP
        need Pillow, if it is installed (it is optional)."""
        box_w, box_h = 30 * self.char_w, 8 * self.line_h
        try:
            from PIL import Image, ImageTk
        except ImportError:
            Image = None
        if Image is not None:
            try:
                with Image.open(path) as im:
                    im.thumbnail((box_w, box_h))
                    return ImageTk.PhotoImage(im.copy(), master=self.root)
            except Exception:   # not a picture Pillow can read
                return None
        if path.suffix.lower() not in (".png", ".gif"):
            return None
        try:
            img = tk.PhotoImage(master=self.root, file=str(path))
        except tk.TclError:
            return None
        step = max(1, math.ceil(max(img.width() / box_w, img.height() / box_h)))
        return img.subsample(step) if step > 1 else img

    def update_command(self) -> None:
        fw = self.selected
        if fw is None:
            self.v_cmd.set("")
            return
        args, env = self.core.command(fw)
        self.v_cmd.set(show_command(args, env))

    def update_buttons(self) -> None:
        fw = self.selected
        running = self.core.runner.running()
        self.update_bulk_buttons()
        if fw is None:
            for b in (self.b_play, self.b_download, self.b_fav, self.b_delete):
                b.state(["disabled"])
            return
        can_delete = fw.file is not None and not running and not self.busy
        self.b_delete.state(["!disabled"] if can_delete else ["disabled"])
        self.b_fav.state(["!disabled"])
        self.b_fav.configure(text=("★ Favorite" if fw.id in self.cfg.favorites() else "☆ Favorite"))
        new, olds = self.core.update_target(fw)
        if new is None:
            self.b_download.configure(text="Downloaded")
            self.b_download.state(["disabled"])
        elif not new.downloadable:
            self.b_download.configure(text="Open maker's page…")
            self.b_download.state(["!disabled"] if (new.page_url or new.repo_url) else ["disabled"])
        else:
            self.b_download.configure(text=f"Update to {new.version}" if olds else "Download")
            off = new.blocked or self.core.offline or self.busy or (olds and running)
            self.b_download.state(["disabled"] if off else ["!disabled"])
        self.b_play.configure(text="Running…" if running else "▶  Play")
        can_play = not running and not fw.blocked and not self.busy and (
            fw.file is not None or (fw.downloadable and not self.core.offline))
        self.b_play.state(["!disabled"] if can_play else ["disabled"])

    def shown_to_download(self) -> tuple[list[Firmware], int]:
        """The firmwares in the list that can be downloaded here; and how many must be got by hand."""
        todo, by_hand = [], 0
        for fw in self.rows.values():
            if fw.file is not None or fw.source == "local" or fw.blocked:
                continue
            if fw.downloadable and fw.sha256:
                todo.append(fw)
            else:
                by_hand += 1
        return todo, by_hand

    def update_bulk_buttons(self) -> None:
        if not hasattr(self, "b_update_all"):
            return
        idle = not self.busy and not self.core.offline
        auto, manual = self.core.updates()
        n = len(auto) + len(manual)
        self.b_update_all.configure(text=f"Update all ({n})" if n else "Update all")
        self.b_update_all.state(["!disabled"] if (n and idle and not self.core.runner.running()) else ["disabled"])
        todo, _ = self.shown_to_download()
        self.b_download_shown.configure(text=f"Download shown ({len(todo)})" if todo else "Download shown")
        self.b_download_shown.state(["!disabled"] if (todo and idle) else ["disabled"])

    def on_fw_setting(self, key: str, value) -> None:
        if self._filling or self.selected is None:
            return
        if key == "mhz" and value is not None:
            value = int(value) if str(value).isdigit() and int(value) > 0 else None
        if key == "midiChannel" and value is not None:
            value = int(value) if str(value).isdigit() and 1 <= int(value) <= 16 else None
        self.cfg.set_fw(self.selected.id, key, value)
        self.schedule_save()
        self.update_command()

    def on_pick_syx(self) -> None:
        if self.selected is None:
            return
        start = self.cfg.path_of("syx")
        path = filedialog.askopenfilename(parent=self.root, title="DX7 bank",
                                          initialdir=str(start) if start.is_dir() else None,
                                          filetypes=[("DX7 bank", "*.syx"), ("All files", "*.*")])
        if path:
            self.v_fw_syx.set(relative_to_root(path))

    def on_delete(self) -> None:
        """Delete the selected firmware's package and its saved flash; its picture stays."""
        fw = self.current()
        if fw is None or fw.file is None or self.busy:
            return
        if self.core.runner.running():
            messagebox.showinfo("The emulator is running", "Close the emulator's window first, then delete.")
            return
        delete, keep, note = self.core.delete_plan(fw)
        lines = []
        for p in delete:
            what = "  (its saved presets and samples)" if p.suffix == ".bin" else ""
            lines.append(f"    {relative_to_root(p)}{what}")
        text = f"Delete {fw.title}?\n\nThese files are deleted, for good:\n" + "\n".join(lines)
        if keep:
            text += "\n\nKept:\n" + "\n".join(f"    {relative_to_root(p)}" for p in keep)
        if note:
            text += f"\n\n{note}"
        if not messagebox.askyesno("Delete firmware", text, icon="warning", default="no"):
            return
        try:
            done = self.core.delete(fw)
        except (OSError, PermissionError) as e:
            messagebox.showerror("Cannot delete", str(e))
            done = None
        keep_id = fw.id if fw.source != "local" else None    # a listed firmware stays in the list
        self.reload()
        self.fill_list(select=keep_id)
        self.update_status()
        if done is not None:
            kept = " Its picture is kept." if any(p.suffix != ".bin" for p in keep) else ""
            self.set_status(f"Deleted {fw.title} ({len(done)} file{'s' if len(done) != 1 else ''}).{kept}")

    def on_favorite(self) -> None:
        if self.selected is None:
            return
        self.cfg.toggle_favorite(self.selected.id)
        self.schedule_save()
        self.fill_list(select=self.selected.id)

    # ------------------------------------------------------------------ actions
    def current(self, fw: Firmware | None = None) -> Firmware | None:
        """fw (or the selection) as the list knows it now: never an entry from before a reload."""
        fw = fw or self.selected
        return self.core.by_id.get(fw.id, fw) if fw else None

    def on_play(self, fw: Firmware | None = None) -> None:
        fw = self.current(fw)
        if fw is None or self.busy:
            return
        if self.core.runner.running():
            messagebox.showinfo("The emulator is running",
                                f"{self.core.runner.title} is still running. Close its window first: the emulator "
                                "saves the firmware's flash (presets, samples) when its window closes.")
            return
        if fw.blocked:
            messagebox.showwarning("Not for this flash chip", fw.blocked)
            return
        if self.core.exe() is None:
            if messagebox.askyesno("Emulator not found",
                                   "fm1-live was not found in the emulator folder (Settings → Paths).\n\n"
                                   "Open the fm1-emu releases page to download it for your system?"):
                webbrowser.open(catalog.EMU_RELEASES_URL)
            return
        if fw.file is None:
            self.on_download(fw, then_play=True)
            return
        if fw.emu_problem and not messagebox.askokcancel(
                "Known problem", f"The fm1-emu project notes for {fw.name}:\n\n{fw.emu_problem}\n\nPlay it anyway?"):
            return
        try:
            self.core.play(fw)
        except (OSError, PermissionError) as e:
            messagebox.showerror("Cannot start the emulator", str(e))
            return
        self._was_running = True
        self.update_status()
        self.update_buttons()

    def _open_maker_page(self, fw: Firmware) -> None:
        url = fw.page_url or fw.repo_url
        if fw.byo:
            text = (f"{fw.name} is M-VAVE's own and is not downloaded by this launcher. Download "
                    f"{fw.filename} from M-VAVE and put it into the FW folder.\n\nOpen the instructions?")
        else:
            text = (f"{fw.title} is not published as a direct download.\n\nOpen the maker's page? Save the "
                    ".fwsc file into the FW folder; the launcher recognises it by its sha256.")
        if url and messagebox.askyesno("Download from the maker's page", text):
            webbrowser.open(url)

    def on_download(self, fw: Firmware | None = None, then_play: bool = False) -> None:
        """Download the selected firmware, or update the older version it is or has."""
        fw = self.current(fw)
        if fw is None or self.busy:
            return
        new, olds = self.core.update_target(fw)
        if new is None:
            return
        if new.blocked:
            messagebox.showwarning("Not for this flash chip", new.blocked)
            return
        if not new.downloadable:
            self._open_maker_page(new)
            return
        if self.core.offline:
            messagebox.showinfo("Offline mode", "Offline mode is on (Settings → Network).")
            return
        if olds and self.core.runner.running():
            messagebox.showinfo("The emulator is running", "Close the emulator's window first, then update.")
            return
        if not new.sha256 and not messagebox.askyesno(
                "No checksum", f"The list has no sha256 for {new.title}, so the file cannot be checked.\n\n"
                               f"Download it from\n{(new.fetch or {}).get('url', '')}?"):
            return
        if not olds:
            try:
                self.core.download_target(new)
            except (FileExistsError, OSError) as e:
                messagebox.showerror("Cannot download", str(e))
                return
        nid = new.id
        if olds:
            text = f"Updating {olds[0].filename} to {new.title}…"
            work = lambda progress: self.core.update(new, olds, progress=progress)  # noqa: E731
        else:
            text = f"Downloading {new.title} from its maker's release…"
            work = lambda progress: self.core.download(new, progress=progress)  # noqa: E731
        self.start_job(text, work, lambda ok, res: self.after_download(nid, ok, res, then_play), determinate=True)

    def after_download(self, fid: str, ok: bool, res, then_play: bool) -> None:
        self.reload()
        if not ok:
            self.fill_list()
            self.update_status()
            messagebox.showerror("Download failed", str(res))
            return
        self.fill_list(select=fid)
        fw = self.core.by_id.get(fid)
        self.update_status()
        if fw and fw.file:
            self.set_status(f"Downloaded {fw.title} ({fw.file.name}), sha256 checked.")
            if then_play:
                self.on_play(fw)

    def on_update_all(self) -> None:
        if self.busy:
            return
        if self.core.runner.running():
            messagebox.showinfo("The emulator is running", "Close the emulator's window first, then update.")
            return
        auto, manual = self.core.updates()
        lines = [f"{', '.join(o.filename for o in olds)}  →  {new.title}" for new, olds in auto]
        hand = [f"{new.title}: {new.page_url or new.repo_url}" for new, _olds in manual]
        if not auto:
            if hand:
                messagebox.showinfo("Update by hand", "These newer versions are only on their makers' pages:\n\n"
                                    + "\n".join(hand))
            return
        text = "Download these newer versions from their makers' releases?\n\n" + "\n".join(lines)
        text += "\n\nThe old files are moved to FW/old; each firmware keeps its saved flash."
        if hand:
            text += "\n\nOnly on the makers' pages (by hand):\n" + "\n".join(hand)
        if not messagebox.askokcancel("Update all", text):
            return

        def work(progress):
            done, failed = [], []
            for i, (new, olds) in enumerate(auto, 1):
                if self.stop.is_set():
                    break
                self.q.put(("status", f"Updating {i} of {len(auto)}: {new.title}…"))
                try:
                    self.core.update(new, olds, progress=progress)
                    done.append(new.title)
                except Exception as e:  # reported at the end
                    failed.append(f"{new.title}: {e}")
            return done, failed

        self.start_job("Updating…", work, lambda ok, res: self.after_batch("Update all", ok, res),
                       determinate=True, stoppable=True)

    def on_download_shown(self) -> None:
        if self.busy or self.core.offline:
            return
        todo, by_hand = self.shown_to_download()
        if not todo:
            return
        mb = sum(fw.size or 0 for fw in todo) / (1024 * 1024)
        what = "the firmware" if len(todo) == 1 else f"the {len(todo)} firmwares"
        text = (f"Download {what} shown in the list and not in FW yet (about {max(mb, 1):.0f} MB) "
                "from the makers' releases? Each file is checked against the list's sha256.")
        if by_hand:
            text += f"\n\n{by_hand} more are only on their makers' pages, or have no checksum: download those one by one."
        if len(todo) > 50:
            text += ("\n\nThat is a lot: where a release names its file differently, GitHub allows 60 "
                     "look-ups an hour, so some may have to wait for another run.")
        if not messagebox.askokcancel("Download shown", text):
            return

        def work(progress):
            done, failed = [], []
            for i, fw in enumerate(todo, 1):
                if self.stop.is_set():
                    break
                self.q.put(("status", f"Downloading {i} of {len(todo)}: {fw.title}…"))
                try:
                    self.core.download(fw, progress=progress)
                    done.append(fw.title)
                except Exception as e:  # reported at the end
                    failed.append(f"{fw.title}: {e}")
            return done, failed

        self.start_job("Downloading…", work, lambda ok, res: self.after_batch("Download shown", ok, res),
                       determinate=True, stoppable=True)

    def after_batch(self, title: str, ok: bool, res) -> None:
        self.reload()
        self.fill_list()
        self.update_status()
        if not ok:
            messagebox.showerror(title, str(res))
            return
        done, failed = res
        text = f"{len(done)} done."
        if self.stop.is_set():
            text += " Stopped before the end."
        if failed:
            text += f"\n\nNot done ({len(failed)}):\n" + "\n".join(failed[:15])
            if len(failed) > 15:
                text += f"\n… and {len(failed) - 15} more."
        (messagebox.showwarning if failed else messagebox.showinfo)(title, text)

    # ------------------------------------------------------------------ background work
    def start_job(self, text: str, work, done, determinate: bool = False, stoppable: bool = False) -> None:
        self.busy = text
        self.stop.clear()
        self.set_status(text)
        self.progress.configure(mode="determinate" if determinate else "indeterminate", value=0)
        self.progress.pack(side="left", padx=10)
        if stoppable:
            self.b_stop.pack(side="left")
        if not determinate:
            self.progress.start(12)
        self.update_buttons()

        def progress(n, total):
            self.q.put(("progress", n, total))

        def worker():
            try:
                res = work(progress)
                self.q.put(("done", done, True, res))
            except Exception as e:  # reported in the window
                self.q.put(("done", done, False, e))

        threading.Thread(target=worker, daemon=True).start()

    def poll(self) -> None:
        try:
            while True:
                msg = self.q.get_nowait()
                if msg[0] == "progress":
                    _, n, total = msg
                    if total:
                        self.progress.configure(maximum=total, value=min(n, total))
                elif msg[0] == "picture":
                    if self.selected is not None and self.selected.id == msg[1]:
                        self.show_picture(self.selected)
                elif msg[0] == "status":
                    self.busy = msg[1]
                    self.set_status(msg[1])
                elif msg[0] == "done":
                    _, done, ok, res = msg
                    self.busy = None
                    self.progress.stop()
                    self.progress.pack_forget()
                    self.b_stop.pack_forget()
                    done(ok, res)
                    self.update_buttons()
        except queue.Empty:
            pass
        running = self.core.runner.running()
        if running and not self.busy and time.monotonic() - self.core.runner.started < 10:
            self.update_status()      # fm1-live reports its MIDI inputs in its first moments
        if self._was_running and not running:
            proc = self.core.runner.proc
            rc = proc.returncode if proc else None
            self.update_status()
            self.update_buttons()
            if rc not in (0, None):
                messagebox.showwarning("The emulator stopped",
                                       f"fm1-live ended with code {rc}. Its last lines "
                                       f"({relative_to_root(self.core.runner.log_path)}):\n\n{self.core.runner.log_tail()}")
            else:
                self.set_status(f"{self.core.runner.title}: emulator closed.")
        self._was_running = running
        self.root.after(200, self.poll)

    def refresh_lists(self, auto: bool = False) -> None:
        if self.core.offline:
            if not auto:
                messagebox.showinfo("Offline mode", "Offline mode is on: the lists are not read.")
            return
        if not self.core.any_due():
            if not auto:
                messagebox.showinfo("The lists are up to date",
                                    "The Firmware Hub asks apps to read its list at most once a day.\n\n"
                                    f"Next read after {local_time(self.core.lists.next_allowed('hub'))}.")
            return
        if self.busy:
            return
        self.start_job("Reading the firmware lists…", lambda _p: self.core.refresh_lists(), self.after_refresh)

    def after_refresh(self, ok: bool, res) -> None:
        keep = self.selected.id if self.selected else None
        self.reload()
        self.fill_list(select=keep)
        self.update_status()
        self.update_network_labels()
        if ok and res[0] and not res[1]:
            self.set_status(self.status.cget("text") + " · lists updated")

    # ================================================================== Settings page
    def _build_settings(self) -> None:
        t = self.settings_scroll.inner
        left = ttk.Frame(t)
        right = ttk.Frame(t)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        right.grid(row=0, column=1, sticky="nsew", padx=(8, 0))
        t.columnconfigure(0, weight=1, uniform="c")
        t.columnconfigure(1, weight=1, uniform="c")

        # Paths
        f = self._frame(left, "Paths")
        self.v_emu_dir = self._path_row(f, 0, "Emulator folder", "emulator")
        self.lbl_emu = self.hint(f, "", 40)
        self.lbl_emu.grid(row=1, column=1, columnspan=2, sticky="w")
        self.l_get_emu = self.link(f, "Get fm1-emu for your system", catalog.EMU_RELEASES_URL)
        self.l_get_emu.grid(row=2, column=1, columnspan=2, sticky="w")
        self.v_fw_dir = self._path_row(f, 3, "Firmware folder", "firmware")
        open_fw = self.link(f, "Open the firmware folder")
        open_fw.grid(row=4, column=1, sticky="w")
        open_fw.bind("<Button-1>", lambda e: self._open_dir("firmware"))
        self.update_emu_label()

        # Network
        f = self._frame(left, "Network")
        self.v_offline = tk.BooleanVar(value=bool(self.cfg.get("network", "offline")))
        ttk.Checkbutton(f, text="Offline mode: never connect to the internet", variable=self.v_offline,
                        command=self.on_offline).grid(row=0, column=0, columnspan=3, sticky="w")
        self.lbl_hub = self.hint(f, "", 48)
        self.lbl_hub.grid(row=1, column=0, columnspan=3, sticky="w", pady=(4, 0))
        self.lbl_emu_list = self.hint(f, "", 48)
        self.lbl_emu_list.grid(row=2, column=0, columnspan=3, sticky="w")
        ttk.Button(f, text="Refresh lists", command=self.refresh_lists).grid(row=3, column=0, sticky="w", pady=(6, 0))
        self.hint(f, "The Firmware Hub asks apps to read its list at most once a day.", 32).grid(
            row=3, column=1, columnspan=2, sticky="w", padx=8, pady=(6, 0))
        self.update_network_labels()

        # Audio
        f = self._frame(left, "Audio")
        self._int_row(f, 0, "Latency (ms)", "audio", "latency", "blank: 12 on Windows, 50 elsewhere")
        self._int_row(f, 1, "Buffer (frames)", "audio", "buffer", "blank: the audio device's own")
        cb = self._check(f, 2, "Exclusive output (WASAPI, lowest latency)", "audio", "exclusive")
        if not IS_WINDOWS:
            cb.state(["disabled"])
            self.hint(f, "Windows only", 20).grid(row=2, column=2, sticky="w")

        # MIDI
        f = self._frame(left, "MIDI")
        ttk.Label(f, text="Input").grid(row=0, column=0, sticky="w", pady=2)
        v_in = tk.StringVar(value=self.cfg.get("midi", "input") or "all")
        self.cb_midi_in = ttk.Combobox(f, textvariable=v_in, width=22)
        self.cb_midi_in.grid(row=0, column=1, sticky="ew")
        ttk.Button(f, text="Refresh", command=self.refresh_midi_inputs).grid(row=0, column=2, sticky="w", padx=(6, 0))
        v_in.trace_add("write", lambda *_: self._set("midi", "input", v_in.get().strip() or "all"))
        self.lbl_midi_in = self.hint(f, "", 46)
        self.lbl_midi_in.grid(row=1, column=1, columnspan=2, sticky="w")
        self._int_row(f, 2, "Send to channel", "midi", "channel")
        self.hint(f, "Every note and controller goes to this channel; blank: as the keyboard sends it. "
                     "M-VAVE's own firmware listens on channel 2 and always gets it, unless the firmware's "
                     "own MIDI channel (Play page) says otherwise.", 52).grid(row=3, column=0, columnspan=3, sticky="w")
        self._check(f, 4, "USB cable (--usb)", "emulation", "usb")
        self.hint(f, "The firmware's USB-MIDI port shows up on this computer as \"<its name> (emu)\", for "
                     "editors, DAWs and install tools. macOS and Linux only: on Windows no device appears.", 50).grid(
            row=5, column=0, columnspan=3, sticky="w", padx=(22, 0))
        ttk.Label(f, text="Controller profile").grid(row=6, column=0, sticky="w", pady=(8, 2))
        v_map = tk.StringVar(value=self.cfg.get("midi", "map") or "")
        self.cb_map = ttk.Combobox(f, textvariable=v_map, values=["auto", "none", "generic", "akai-mpk-mini-3"], width=22)
        self.cb_map.grid(row=6, column=1, sticky="ew", pady=(8, 2))
        self.b_map = ttk.Button(f, text="…", width=3, command=lambda: self.on_pick_map(v_map))
        self.b_map.grid(row=6, column=2, sticky="w", padx=(6, 0), pady=(8, 2))
        v_map.trace_add("write", lambda *_: self._set("midi", "map", v_map.get().strip() or None))
        self.cb_midi_log = self._check(f, 7, "Log every MIDI message (--midi-log, into cache/last-run.log)", "midi", "log")
        self.lbl_map = self.hint(f, "", 52)
        self.lbl_map.grid(row=8, column=0, columnspan=3, sticky="w")
        f.columnconfigure(1, weight=1)
        self.refresh_midi_inputs()
        self.update_midi_support()

        # Appearance
        f = self._frame(right, "Appearance")
        ttk.Label(f, text="Text size").grid(row=0, column=0, sticky="w", pady=2)
        self.v_font = tk.StringVar(value=str(self.font_size))
        ttk.Spinbox(f, from_=FONT_MIN, to=FONT_MAX, textvariable=self.v_font, width=4, validate="key",
                    validatecommand=self._vint).grid(row=0, column=1, sticky="w", padx=(8, 0))
        mod = "Cmd" if IS_MAC else "Ctrl"
        self.hint(f, f"points; {mod} + and {mod} − change it anywhere, {mod} 0 resets it", 34).grid(
            row=0, column=2, sticky="w", padx=8)
        self.v_font.trace_add("write", lambda *_: self.v_font.get().isdigit()
                              and FONT_MIN <= int(self.v_font.get()) <= FONT_MAX
                              and self.set_font_size(int(self.v_font.get())))

        # Emulation
        f = self._frame(right, "Emulation")
        self._int_row(f, 0, "CPU clock (MHz)", "emulation", "mhz", "blank: 240; lower it if it stutters")
        ttk.Label(f, text="Flash chip").grid(row=1, column=0, sticky="w", pady=2)
        chip = self.cfg.get("emulation", "flashChip") or "p25q80"
        v_chip = tk.StringVar(value=FLASH_CHIPS.get(chip, FLASH_CHIPS["p25q80"]))
        ttk.Combobox(f, textvariable=v_chip, values=list(FLASH_CHIPS.values()), state="readonly",
                     width=34).grid(row=1, column=1, columnspan=2, sticky="w")
        v_chip.trace_add("write", lambda *_: self._set("emulation", "flashChip", next(
            k for k, label in FLASH_CHIPS.items() if label == v_chip.get())))
        self._check(f, 2, "Keep each firmware's flash (presets, samples) in saves/", "emulation", "saveFlash")

        # Advanced
        f = self._frame(right, "Advanced")
        self._check(f, 0, "Strict: as an FM-1 is (FM1_STRICT; slower, no JIT)", "advanced", "strict")
        self._check(f, 1, "LCD transfers take their time (FM1_LCD_TIMED)", "advanced", "lcdTimed")
        self._check(f, 2, "Interpreter only (FM1_NO_JIT)", "advanced", "noJit")
        self._check(f, 3, "A fault on core 1 stops it alone (--cpu1-survives)", "advanced", "cpu1Survives")
        ttk.Label(f, text="Flaky core 1 rate").grid(row=4, column=0, sticky="w", pady=2)
        v_rate = tk.StringVar(value=str(self.cfg.get("advanced", "flakyCore1") or ""))
        rate_box = ttk.Frame(f)
        rate_box.grid(row=4, column=1, columnspan=2, sticky="w")
        ttk.Entry(rate_box, textvariable=v_rate, width=8, validate="key", validatecommand=self._vnum).pack(side="left")
        ttk.Label(rate_box, text="  seed").pack(side="left")
        seed = self.cfg.get("advanced", "seed")
        v_seed = tk.StringVar(value="" if seed is None else str(seed))
        ttk.Entry(rate_box, textvariable=v_seed, width=8, validate="key", validatecommand=self._vint).pack(side="left", padx=(4, 0))
        v_rate.trace_add("write", lambda *_: self._set("advanced", "flakyCore1", v_rate.get() or None))
        v_seed.trace_add("write", lambda *_: self._set("advanced", "seed", int(v_seed.get()) if v_seed.get() else None))
        ttk.Label(f, text="Extra arguments").grid(row=5, column=0, sticky="w", pady=2)
        v_extra = tk.StringVar(value=self.cfg.get("advanced", "extraArgs") or "")
        ttk.Entry(f, textvariable=v_extra).grid(row=5, column=1, columnspan=2, sticky="ew")
        v_extra.trace_add("write", lambda *_: self._set("advanced", "extraArgs", v_extra.get()))
        f.columnconfigure(2, weight=1)

        # About
        f = self._frame(right, "About")
        self.link(f, f"{APP_NAME} {__version__}", PROJECT_URL).grid(row=0, column=0, sticky="w")
        self.link(f, catalog.HUB_ATTRIBUTION, catalog.HUB_HOME).grid(row=1, column=0, sticky="w", pady=(6, 0))
        row = ttk.Frame(f)
        row.grid(row=2, column=0, sticky="w")
        ttk.Label(row, text="Licensed", style="Hint.TLabel").pack(side="left")
        self.link(row, catalog.CC_BY_NAME, catalog.CC_BY_URL).pack(side="left", padx=4)
        ttk.Label(row, text="·", style="Hint.TLabel").pack(side="left")
        self.link(row, "the Hub's rules for apps", catalog.HUB_RULES_URL).pack(side="left", padx=4)
        about = (catalog.LIST_CHANGES + "\n"
                 "Firmware descriptions belong to their makers. Every firmware belongs to its authors, under its "
                 "own licence: see each firmware's repository.\n"
                 "Packages are downloaded only from each maker's own release and checked against the list's sha256.")
        self.hint(f, about, 52).grid(row=3, column=0, sticky="w")
        row = ttk.Frame(f)
        row.grid(row=4, column=0, sticky="w", pady=(6, 0))
        ttk.Label(row, text="Emulator:").pack(side="left")
        self.link(row, "fm1-emu by Joakim Eriksson", catalog.EMU_REPO_URL).pack(side="left", padx=4)
        ttk.Label(row, text="(MIT licence)", style="Hint.TLabel").pack(side="left")
        row = ttk.Frame(f)
        row.grid(row=5, column=0, sticky="w")
        ttk.Label(row, text="Launcher:", style="Hint.TLabel").pack(side="left")
        self.link(row, "MIT licence", PROJECT_URL + "/blob/main/LICENSE").pack(side="left", padx=4)

    def _frame(self, parent, title: str) -> ttk.LabelFrame:
        f = ttk.LabelFrame(parent, text=title, padding=(10, 6))
        f.pack(fill="x", pady=(0, 10))
        return f

    def _set(self, section: str, key: str, value) -> None:
        self.cfg.set(section, key, value)
        self.schedule_save()
        if (section, key) == ("emulation", "flashChip"):
            catalog.apply_chip(self.core.entries, value)
            self.fill_list()
        self.update_command()

    def _int_row(self, f, row: int, label: str, section: str, key: str, hint: str = "") -> None:
        ttk.Label(f, text=label).grid(row=row, column=0, sticky="w", pady=2)
        cur = self.cfg.get(section, key)
        v = tk.StringVar(value="" if cur is None else str(cur))
        ttk.Entry(f, textvariable=v, width=8, validate="key", validatecommand=self._vint).grid(row=row, column=1, sticky="w")
        if hint:
            self.hint(f, hint, 30).grid(row=row, column=2, sticky="w", padx=8)
        v.trace_add("write", lambda *_: self._set(section, key, int(v.get()) if v.get() else None))

    def _check(self, f, row: int, text: str, section: str, key: str) -> ttk.Checkbutton:
        v = tk.BooleanVar(value=bool(self.cfg.get(section, key)))
        cb = ttk.Checkbutton(f, text=text, variable=v, command=lambda: self._set(section, key, v.get()))
        cb.grid(row=row, column=0, columnspan=3, sticky="w", pady=1)
        return cb

    def _path_row(self, f, row: int, label: str, key: str) -> tk.StringVar:
        ttk.Label(f, text=label).grid(row=row, column=0, sticky="w", pady=2)
        v = tk.StringVar(value=self.cfg.get("paths", key))
        e = ttk.Entry(f, textvariable=v, width=24)
        e.grid(row=row, column=1, sticky="ew", padx=(8, 0))
        ttk.Button(f, text="Browse…", command=lambda: self._browse(key, v)).grid(row=row, column=2, padx=(6, 0))
        e.bind("<FocusOut>", lambda _e: self._apply_path(key, v))
        e.bind("<Return>", lambda _e: self._apply_path(key, v))
        f.columnconfigure(1, weight=1)
        return v

    def _browse(self, key: str, v: tk.StringVar) -> None:
        start = self.cfg.path_of(key)
        path = filedialog.askdirectory(parent=self.root, initialdir=str(start) if start.is_dir() else None)
        if path:
            v.set(relative_to_root(path))
            self._apply_path(key, v)

    def _apply_path(self, key: str, v: tk.StringVar) -> None:
        value = v.get().strip()
        if not value or value == self.cfg.get("paths", key):
            return
        self.cfg.set("paths", key, value)
        self.cfg.save()
        self.core.forget_exe()
        self.reload()
        self.fill_list()
        self.update_emu_label()
        self.update_status()

    def _open_dir(self, key: str) -> None:
        p = self.cfg.path_of(key)
        p.mkdir(parents=True, exist_ok=True)
        open_path(p)

    def refresh_midi_inputs(self) -> None:
        names = midi.list_inputs()
        self.cb_midi_in.configure(values=["all", "none"] + (names or []))
        if names is None:
            text = "This system's MIDI inputs cannot be listed here: type part of a name."
        elif not names:
            text = "No MIDI inputs found. Connect one, then press Refresh."
        else:
            text = "Found: " + ", ".join(names) + "."
        self.lbl_midi_in.configure(text=text + " fm1-live uses every input whose name contains what is here.")

    def update_midi_support(self) -> None:
        """Controller profiles and the MIDI log only where this fm1-live has them."""
        if not hasattr(self, "cb_map"):
            return
        flags = self.core.live_flags()
        has_map, has_log = "--map" in flags, "--midi-log" in flags
        self.cb_map.state(["!disabled"] if has_map else ["disabled"])
        self.b_map.state(["!disabled"] if has_map else ["disabled"])
        self.cb_midi_log.state(["!disabled"] if has_log else ["disabled"])
        if has_map:
            text = ("A controller's knobs, buttons and pads as the FM-1's panel: auto picks a profile for "
                    "the controller, none passes everything to the MIDI IN jack; or a profile's name, or a "
                    ".json file. Blank: the emulator's default.")
        else:
            version = self.core.exe_version() or "this fm1-live"
            text = (f"Controller profiles (--map: a controller's knobs and pads as the FM-1's panel) and "
                    f"--midi-log come with a newer fm1-emu; {version} does not have them.")
        self.lbl_map.configure(text=text)

    def on_pick_map(self, v: tk.StringVar) -> None:
        path = filedialog.askopenfilename(parent=self.root, title="Controller profile",
                                          filetypes=[("Controller profile", "*.json"), ("All files", "*.*")])
        if path:
            v.set(relative_to_root(path))

    def update_emu_label(self) -> None:
        exe = self.core.exe()
        if exe:
            self.lbl_emu.configure(text=f"{self.core.exe_version() or exe.name}  ({relative_to_root(exe)})")
            self.l_get_emu.grid_remove()
        else:
            self.lbl_emu.configure(text="fm1-live was not found in this folder.")
            self.l_get_emu.grid()
        self.update_midi_support()

    def update_network_labels(self) -> None:
        L = self.core.lists
        hub_upd = L.meta.get("hub", {}).get("updated")
        self.lbl_hub.configure(text=(
            f"The Firmware Hub: read {local_time(L.fetched('hub'))}"
            + (f" (its list of {hub_upd})" if hub_upd else "")
            + f"\nNext read after {local_time(L.next_allowed('hub')) if L.fetched('hub') else 'now'}"))
        self.lbl_emu_list.configure(text=f"fm1-emu list: read {local_time(L.fetched('emu'))}")

    def on_offline(self) -> None:
        on = self.v_offline.get()
        self.cfg.set("network", "offline", on)
        self.cfg.save()
        if on:
            self.v_dl_only.set(True)
        self.update_status()
        self.update_buttons()
        if not on:
            self.refresh_lists(auto=True)

    # ================================================================== saving, closing
    def schedule_save(self) -> None:
        if self._save_job:
            self.root.after_cancel(self._save_job)
        self._save_job = self.root.after(600, self._save_now)

    def _save_now(self) -> None:
        self._save_job = None
        try:
            self.cfg.save()
        except OSError as e:
            self.set_status(f"Settings not saved: {e}")

    def on_close(self) -> None:
        if self.busy and not messagebox.askokcancel(APP_NAME, f"{self.busy}\n\nQuit anyway?"):
            return
        self.stop.set()
        if self._save_job:
            self.root.after_cancel(self._save_job)
        self._save_now()
        self.root.destroy()   # a running emulator keeps running: it saves its flash when its window closes
