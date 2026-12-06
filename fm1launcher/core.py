"""What the window and the command line share: the lists, FW/, downloads and the emulator."""

from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import urlparse

from . import catalog, net
from .catalog import Firmware, Lists
from .config import Config
from .emulator import Runner, build_command, find_live, flash_files, live_flags, live_version
from .library import Library


def picture_files(package: Path) -> list[Path]:
    """The pictures next to a package with its name (felucca-1.8.4.fwsc: felucca-1.8.4.png)."""
    return [p for p in (Path(package).with_suffix(ext) for ext in catalog.PICTURE_EXTS) if p.is_file()]


class Launcher:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.entries: list[Firmware] = []
        self.by_id: dict[str, Firmware] = {}
        self.runner = Runner(cfg.path_of("cache") / "last-run.log")
        self._exe_cache: tuple | None = None
        self.reload()

    # ------------------------------------------------------------------ state
    @property
    def offline(self) -> bool:
        return bool(self.cfg.get("network", "offline"))

    def reload(self) -> None:
        """Rebuild the list from the cached lists and FW/ (no network)."""
        self.lists = Lists(self.cfg.path_of("cache"))
        self.library = Library(self.cfg.path_of("firmware"), self.cfg.path_of("cache"))
        hub = self.lists.load("hub")
        entries = catalog.build(hub, self.lists.load("emu"))
        local = catalog.attach_local(entries, self.library.scan(), self.library.origins, have_lists=hub is not None)
        self.library.adopt(entries)
        entries += local
        catalog.apply_chip(entries, self.cfg.get("emulation", "flashChip"))
        self.entries = entries
        self.by_id = {fw.id: fw for fw in entries}

    def refresh_lists(self) -> tuple[list[str], list[str]]:
        """Read the lists that are due (at most once a day). Call from a worker thread."""
        if self.offline:
            return [], []
        return Lists(self.cfg.path_of("cache")).refresh_due()

    def any_due(self) -> bool:
        return any(self.lists.due(src) for src in catalog.SOURCES)

    def find(self, key: str) -> Firmware | None:
        if key in self.by_id:
            return self.by_id[key]
        k = key.lower()
        for fw in self.entries:
            if fw.filename.lower() == k or fw.name.lower() == k:
                return fw
        return None

    # ------------------------------------------------------------------ emulator
    def exe(self) -> Path | None:
        emu_dir = self.cfg.path_of("emulator")
        if self._exe_cache and self._exe_cache[0] == emu_dir and (self._exe_cache[1] is None or self._exe_cache[1].exists()):
            return self._exe_cache[1]
        exe = find_live(emu_dir)
        self._exe_cache = (emu_dir, exe, live_version(exe) if exe else None,
                           live_flags(exe) if exe else set())
        return exe

    def exe_version(self) -> str | None:
        self.exe()
        return self._exe_cache[2] if self._exe_cache else None

    def live_flags(self) -> set[str]:
        """The options the emulator's --help lists."""
        self.exe()
        return self._exe_cache[3] if self._exe_cache else set()

    def forget_exe(self) -> None:
        self._exe_cache = None

    def command(self, fw: Firmware):
        return build_command(self.cfg, fw, self.exe(), fw.file, self.live_flags())

    def play(self, fw: Firmware) -> None:
        """Start fw; the caller has checked that it is downloaded, allowed and nothing runs."""
        exe = self.exe()
        if exe is None:
            raise FileNotFoundError("fm1-live was not found in the emulator folder.")
        if fw.file is None:
            raise FileNotFoundError(f"{fw.filename} is not in the firmware folder.")
        if fw.source == "hub" and not fw.verified:
            raise PermissionError("The package's sha256 does not match the list.")
        if fw.blocked:
            raise PermissionError(fw.blocked)
        args, env = self.command(fw)
        if any(a == "--flash" for a in args):
            self.cfg.path_of("saves").mkdir(parents=True, exist_ok=True)
        self.runner.start(args, env, fw.title)
        self.cfg.set("launcher", "last", fw.id)
        self.cfg.save()

    # ------------------------------------------------------------------ downloads
    def download_target(self, fw: Firmware) -> Path:
        name = catalog.safe_filename(fw.filename)
        if not name:
            raise net.NetError("The package has no usable file name.")
        target = self.cfg.path_of("firmware") / name
        if target.exists():
            raise FileExistsError(f"FW/{name} already exists, but it is not this firmware's package "
                                  "(its sha256 differs). Move or rename it first.")
        return target

    def download(self, fw: Firmware, progress=None) -> Path:
        """Download fw from its maker's release into FW/, checked against the list. Worker thread."""
        if self.offline:
            raise net.NetError("Offline mode is on (Settings → Network).")
        if fw.blocked:
            raise PermissionError(fw.blocked)
        if not fw.downloadable:
            raise net.NetError("This firmware is not published as a direct download.")
        library = self.library          # reload() may replace it meanwhile
        target = self.download_target(fw)
        target.parent.mkdir(parents=True, exist_ok=True)
        url = catalog.direct_url(fw)
        try:
            if not url:
                raise net.NetError("no direct address", status=404)
            sha = net.download(url, target, sha256=fw.sha256 or None, size=fw.size, progress=progress)
        except net.NetError as e:
            if e.status != 404 and not e.mismatch:
                raise
            url = catalog.resolve_download(fw)      # the release names it differently: ask GitHub
            sha = net.download(url, target, sha256=fw.sha256 or None, size=fw.size, progress=progress)
        library.record(sha, fw, url)
        try:
            self.fetch_picture(fw, target)          # a nice-to-have: never fails the download
        except (net.NetError, OSError):
            pass
        return target

    # ------------------------------------------------------------------ pictures
    def picture_of(self, fw: Firmware) -> Path | None:
        """The picture saved next to fw's package: the same name, a picture's extension. It may be
        there without the package (Delete keeps it)."""
        package = fw.file or (self.cfg.path_of("firmware") / fw.filename if fw.filename else None)
        if package is None:
            return None
        return next((p for p in picture_files(package)), None)

    # ------------------------------------------------------------------ deleting
    def delete_plan(self, fw: Firmware) -> tuple[list[Path], list[Path], str]:
        """(files to delete, files kept, a note) for deleting fw: its package and its saved flash
        (presets, samples); never its picture, and not a flash another version in FW still uses."""
        if fw.file is None:
            return [], [], ""
        delete = [fw.file]
        keep = picture_files(fw.file)
        saves = flash_files(self.cfg, fw)
        sharing = [e for e in self.entries
                   if e is not fw and e.file is not None and e.flash_name() == fw.flash_name()]
        note = ""
        if saves and sharing:
            keep += saves
            note = f"Its saved flash stays: {sharing[0].title} ({sharing[0].file.name}) uses it too."
        else:
            delete += saves
        return delete, keep, note

    def delete(self, fw: Firmware) -> list[Path]:
        """Delete fw's package and its saved flash, as delete_plan lists them."""
        if self.runner.running():
            raise PermissionError("The emulator is running: close its window first.")
        delete, _keep, _note = self.delete_plan(fw)
        done = []
        for p in delete:
            p.unlink()
            done.append(p)
        return done

    def fetch_picture(self, fw: Firmware, fw_file: Path | None = None) -> Path | None:
        """Download fw's picture from its maker's repository next to its package. Worker thread."""
        fw_file = fw_file or fw.file
        if self.offline or not fw.image_url or fw_file is None:
            return None
        have = next((p for p in picture_files(fw_file)), None)
        if have:
            return have
        ext = Path(urlparse(fw.image_url).path).suffix.lower()
        target = fw_file.with_suffix(".jpg" if ext == ".jpeg" else ext)
        net.download(fw.image_url, target)
        if not net.is_picture(target):
            target.unlink(missing_ok=True)
            raise net.NetError("The maker's picture is not an image file.")
        return target

    # ------------------------------------------------------------------ updates
    def olds_for(self, new: Firmware) -> list[Firmware]:
        """The local files that are older versions of new."""
        return [fw for fw in self.entries if fw.source == "local" and fw.newer_id == new.id]

    def update_target(self, fw: Firmware) -> tuple[Firmware | None, list[Firmware]]:
        """For the selected entry: (the version to download, the older files it replaces)."""
        if fw.newer_id:
            new = self.by_id.get(fw.newer_id)
            return (new, self.olds_for(new)) if new else (None, [])
        if fw.file is None:
            return fw, self.olds_for(fw)
        return None, []

    def updates(self):
        """([(new, olds)] that can be updated here, [(new, olds)] the user must download by hand)."""
        groups: dict[str, list[Firmware]] = {}
        for fw in self.entries:
            if fw.source == "local" and fw.newer_id in self.by_id:
                groups.setdefault(fw.newer_id, []).append(fw)
        auto, manual = [], []
        for nid, olds in groups.items():
            new = self.by_id[nid]
            if new.blocked or new.file is not None:
                continue
            (auto if new.downloadable and new.sha256 else manual).append((new, olds))
        return auto, manual

    def update(self, new: Firmware, olds: list[Firmware], progress=None) -> Path:
        """Download new (checked as any download), then move the older files to FW/old/. Worker thread."""
        old_dir = self.cfg.path_of("firmware") / "old"
        moved: list[tuple[Path, Path]] = []

        def move_away(path: Path) -> None:
            old_dir.mkdir(parents=True, exist_ok=True)
            for p in [path] + picture_files(path):      # its picture goes with it
                dest = old_dir / p.name
                n = 2
                while dest.exists():
                    dest = old_dir / f"{p.stem} ({n}){p.suffix}"
                    n += 1
                os.replace(p, dest)
                moved.append((dest, p))

        # an older file with the new package's own name has to make room first
        for o in olds:
            if o.file and o.file.name.lower() == new.filename.lower():
                move_away(o.file)
        try:
            target = self.download(new, progress)
        except BaseException:
            for dest, orig in moved:
                os.replace(dest, orig)
            raise
        for o in olds:
            if o.file and o.file.exists():
                try:
                    move_away(o.file)
                except OSError:
                    pass    # still in use: it stays in FW, listed as an older version
        return target
