"""Local settings, kept in config.json next to launcher.pyw (ignored by git)."""

from __future__ import annotations

import copy
import json
import os
import shutil
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG_FILE = ROOT / "config.json"

# None means "the emulator's own default": the flag is not passed at all.
DEFAULTS: dict = {
    "paths": {
        "emulator": "emulator",
        "firmware": "FW",
        "syx": "syx",
        "saves": "saves",
        "cache": "cache",
    },
    "network": {"offline": False},
    "audio": {"latency": None, "buffer": None, "exclusive": False},
    # input: --midi; channel: --midi-ch (rewrites the channel); map, log: --map, --midi-log
    # (newer fm1-live only: passed when its --help lists them)
    "midi": {"input": "all", "channel": None, "map": None, "log": False},
    "emulation": {"mhz": None, "flashChip": "p25q80", "usb": False, "saveFlash": True},
    "advanced": {
        "strict": False,
        "lcdTimed": False,
        "noJit": False,
        "flakyCore1": None,
        "seed": None,
        "cpu1Survives": False,
        "extraArgs": "",
    },
    "appearance": {"fontSize": None},   # None: 12 pt (14 on macOS)
    "launcher": {
        "last": None,
        "favorites": [],
        "showBeta": True,
        "downloadedOnly": False,
        "favoritesOnly": False,
        "kind": "All",
        "sortColumn": "name",
        "sortDescending": False,
    },
    # Per firmware, by id: {"mhz": 160, "syx": "syx/bank.syx", "saveFlash": false, "extraArgs": "..."}
    "firmware": {},
}


def write_json_atomic(path: Path, data) -> None:
    """Write JSON to a temporary file next to `path`, then move it into place."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.write("\n")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in (over or {}).items():
        if key != "firmware" and isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


def to_int(value, lo: int | None = None, hi: int | None = None) -> int | None:
    """An int from a setting, or None when it is blank or not a number in range."""
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        n = int(str(value).strip())
    except ValueError:
        return None
    if (lo is not None and n < lo) or (hi is not None and n > hi):
        return None
    return n


class Config:
    def __init__(self, path: Path = CONFIG_FILE):
        self.path = Path(path)
        self.data = copy.deepcopy(DEFAULTS)
        self.error: str | None = None
        if self.path.exists():
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                if not isinstance(loaded, dict):
                    raise ValueError("not a JSON object")
                self.data = _merge(DEFAULTS, loaded)
            except (OSError, ValueError) as e:
                self.error = f"{self.path.name} could not be read ({e}); using the defaults"
                try:  # keep the broken file instead of overwriting it on the next save
                    shutil.copyfile(self.path, self.path.with_name(self.path.name + ".bak"))
                except OSError:
                    pass

    def get(self, section: str, key: str):
        return self.data.get(section, {}).get(key, DEFAULTS.get(section, {}).get(key))

    def set(self, section: str, key: str, value) -> None:
        self.data.setdefault(section, {})[key] = value

    def path_of(self, key: str) -> Path:
        raw = self.get("paths", key) or DEFAULTS["paths"][key]
        p = Path(os.path.expanduser(str(raw)))
        return p if p.is_absolute() else ROOT / p

    # per firmware
    def fw(self, fid: str) -> dict:
        d = self.data.get("firmware", {}).get(fid)
        return d if isinstance(d, dict) else {}

    def set_fw(self, fid: str, key: str, value) -> None:
        table = self.data.setdefault("firmware", {})
        d = table.setdefault(fid, {})
        if value is None or value == "":
            d.pop(key, None)
        else:
            d[key] = value
        if not d:
            table.pop(fid, None)

    def favorites(self) -> list:
        fav = self.get("launcher", "favorites")
        return fav if isinstance(fav, list) else []

    def toggle_favorite(self, fid: str) -> bool:
        fav = [f for f in self.favorites() if f != fid]
        on = fid not in self.favorites()
        if on:
            fav.append(fid)
        self.set("launcher", "favorites", fav)
        return on

    def save(self) -> None:
        write_json_atomic(self.path, self.data)


def relative_to_root(path: Path) -> str:
    """A path as it is shown and stored: relative to the launcher's folder when inside it."""
    try:
        return Path(path).resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return str(path)
