"""Finding fm1-live, building its command line from the settings, and running it."""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path

from .catalog import Firmware
from .config import ROOT, Config, relative_to_root, to_int

IS_WINDOWS = os.name == "nt"
LIVE_EXE = "fm1-live.exe" if IS_WINDOWS else "fm1-live"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if IS_WINDOWS else 0

FLASH_CHIPS = {
    "p25q80": "p25q80 – stock Puya P25Q80",
    "uc25hq80": "uc25hq80 – units sold since autumn 2026",
}


def find_live(emu_dir: Path) -> Path | None:
    """fm1-live in the emulator folder, or in a folder up to four levels below it."""
    emu_dir = Path(emu_dir)
    direct = emu_dir / LIVE_EXE
    if direct.is_file():
        return direct
    if not emu_dir.is_dir():
        return None
    base = len(emu_dir.parts)
    for dirpath, dirnames, filenames in os.walk(emu_dir):
        if len(Path(dirpath).parts) - base >= 4:
            dirnames[:] = []
        dirnames.sort()
        if LIVE_EXE in filenames:
            return Path(dirpath) / LIVE_EXE
    return None


def live_version(exe: Path) -> str | None:
    try:
        r = subprocess.run([str(exe), "--version"], capture_output=True, text=True, timeout=10,
                           creationflags=NO_WINDOW, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    line = (r.stdout or r.stderr or "").strip().splitlines()
    return line[0] if line else None


def live_flags(exe: Path) -> set[str]:
    """The options this fm1-live's --help lists (newer versions add some, e.g. --map, --midi-log)."""
    try:
        r = subprocess.run([str(exe), "--help"], capture_output=True, text=True, timeout=10,
                           creationflags=NO_WINDOW, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return set()
    return set(re.findall(r"(?<![\w-])--[a-z][a-z0-9-]*", (r.stdout or "") + (r.stderr or "")))


def split_args(s: str) -> list[str]:
    s = (s or "").strip()
    if not s:
        return []
    if not IS_WINDOWS:
        return shlex.split(s)
    out = []
    for a in shlex.split(s, posix=False):
        if len(a) >= 2 and a[0] == a[-1] and a[0] in "\"'":
            a = a[1:-1]
        out.append(a)
    return out


def _syx_path(cfg: Config, value: str) -> Path:
    """A bank as stored: absolute, relative to the launcher's folder, or a bare name in syx/."""
    p = Path(os.path.expanduser(value))
    if p.is_absolute():
        return p
    if len(p.parts) > 1 or (ROOT / p).exists():
        return ROOT / p
    return cfg.path_of("syx") / p


def flash_file(cfg: Config, fw: Firmware, chip: str | None = None) -> Path:
    """saves/<firmware>.bin (with the newer flash chip: saves/<firmware>.uc25hq80.bin)."""
    chip = chip or cfg.get("emulation", "flashChip")
    suffix = "" if chip in (None, "", "p25q80") else f".{chip}"
    return cfg.path_of("saves") / f"{fw.flash_name()}{suffix}.bin"


def flash_files(cfg: Config, fw: Firmware) -> list[Path]:
    """fw's saved flash for every flash chip, those that exist."""
    return [p for p in (flash_file(cfg, fw, chip) for chip in FLASH_CHIPS) if p.is_file()]


def midi_channel(cfg: Config, fw: Firmware) -> int | None:
    """--midi-ch for fw: its own setting, else the channel it needs (M-VAVE's: 2), else Settings."""
    return (to_int(cfg.fw(fw.id).get("midiChannel"), 1, 16)
            or fw.own_midi_channel
            or to_int(cfg.get("midi", "channel"), 1, 16))


def build_command(cfg: Config, fw: Firmware, exe: Path | None, fw_file: Path | None,
                  supports: set[str] | None = None):
    """(args, extra environment) for playing fw. Options only newer fm1-live versions have are
    passed only when `supports` (its --help's options) lists them: an older one would not start."""
    supports = supports or set()
    over = cfg.fw(fw.id)
    exe_s = str(exe) if exe else LIVE_EXE
    pkg = fw_file or (cfg.path_of("firmware") / fw.filename)
    args = [exe_s, "--fwsc", str(pkg)]
    env: dict[str, str] = {}

    mhz = to_int(over.get("mhz"), 1, 1000) or to_int(cfg.get("emulation", "mhz"), 1, 1000)
    if mhz:
        args += ["--mhz", str(mhz)]
    syx = over.get("syx")
    if syx:
        args += ["--syx", str(_syx_path(cfg, syx))]

    midi = str(cfg.get("midi", "input") or "all").strip()
    if midi and midi != "all":
        args += ["--midi", midi]
    ch = midi_channel(cfg, fw)
    if ch:
        args += ["--midi-ch", str(ch)]
    profile = str(cfg.get("midi", "map") or "").strip()
    if profile and "--map" in supports:
        args += ["--map", profile]
    if cfg.get("midi", "log") and "--midi-log" in supports:
        args.append("--midi-log")

    save = over.get("saveFlash")
    if save is None:
        save = bool(cfg.get("emulation", "saveFlash"))
    if save:
        args += ["--flash", str(flash_file(cfg, fw))]
    if cfg.get("emulation", "usb"):
        args.append("--usb")

    latency = to_int(cfg.get("audio", "latency"), 1, 5000)
    if latency:
        args += ["--latency", str(latency)]
    buffer = to_int(cfg.get("audio", "buffer"), 1, 1 << 20)
    if buffer:
        args += ["--buffer", str(buffer)]
    if IS_WINDOWS and cfg.get("audio", "exclusive"):
        args.append("--exclusive")

    chip = cfg.get("emulation", "flashChip")
    if chip and chip != "p25q80":
        args += ["--flash-chip", str(chip)]

    rate = str(cfg.get("advanced", "flakyCore1") or "").strip()
    if rate:
        args += ["--flaky-core1", rate]
        seed = to_int(cfg.get("advanced", "seed"), 0)
        if seed is not None:
            args += ["--seed", str(seed)]
    if cfg.get("advanced", "cpu1Survives"):
        args.append("--cpu1-survives")
    if cfg.get("advanced", "strict"):
        env["FM1_STRICT"] = "1"
    if cfg.get("advanced", "lcdTimed"):
        env["FM1_LCD_TIMED"] = "1"
    if cfg.get("advanced", "noJit"):
        env["FM1_NO_JIT"] = "1"

    args += split_args(cfg.get("advanced", "extraArgs") or "")
    args += split_args(over.get("extraArgs") or "")
    return args, env


def show_command(args: list[str], env: dict[str, str]) -> str:
    """The command as a person would type it, with paths inside the launcher's folder shortened."""
    shown = [Path(args[0]).name] + [relative_to_root(Path(a)) if (os.sep in a or "/" in a) and Path(a).is_absolute()
                                    else a for a in args[1:]]
    line = subprocess.list2cmdline(shown) if IS_WINDOWS else shlex.join(shown)
    if env:
        pre = " ".join(f"{k}={v}" for k, v in env.items())
        line = (f"set {pre} && " if IS_WINDOWS else f"{pre} ") + line
    return line


class Runner:
    """One emulator at a time; it is never killed, because it saves --flash when its window closes."""

    def __init__(self, log_path: Path):
        self.log_path = Path(log_path)
        self.proc: subprocess.Popen | None = None
        self.title = ""
        self.started = 0.0

    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def start(self, args: list[str], env: dict[str, str], title: str) -> None:
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        full_env = dict(os.environ)
        full_env.update(env)
        with open(self.log_path, "wb") as log:
            log.write(("$ " + show_command(args, env) + "\n").encode("utf-8", "replace"))
            log.flush()
            self.proc = subprocess.Popen(args, cwd=str(ROOT), env=full_env, stdin=subprocess.DEVNULL,
                                         stdout=log, stderr=subprocess.STDOUT, creationflags=NO_WINDOW,
                                         close_fds=True)
        self.title = title
        self.started = time.monotonic()

    def midi_report(self) -> str:
        """What fm1-live said about the MIDI inputs it connected ("MIDI in: …" lines), in one line."""
        try:
            text = self.log_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
        got = [line[len("MIDI in:"):].strip() for line in text.splitlines() if line.startswith("MIDI in:")]
        return ("MIDI in: " + ", ".join(got)) if got else ""

    def log_tail(self, lines: int = 20) -> str:
        try:
            text = self.log_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
        return "\n".join(text.strip().splitlines()[-lines:])


def open_path(target: str | Path) -> None:
    """Open a folder or file with the system's own program."""
    target = str(target)
    if IS_WINDOWS:
        os.startfile(target)  # noqa: S606 (a local folder the user chose)
    elif sys.platform == "darwin":
        subprocess.Popen(["open", target])
    else:
        subprocess.Popen(["xdg-open", target])
