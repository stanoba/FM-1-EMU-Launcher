"""Entry point: the window, or a few command-line actions."""

from __future__ import annotations

import argparse
import sys

from . import APP_NAME, __version__, catalog, net
from .config import Config


def _print(*a) -> None:
    if sys.stdout is None:  # pythonw has no console
        return
    try:
        print(*a)
    except UnicodeEncodeError:
        print(*(str(x).encode("ascii", "replace").decode() for x in a))


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="launcher.pyw",
        description=f"{APP_NAME} {__version__}. Without arguments it opens the window.",
        epilog=f"{catalog.HUB_ATTRIBUTION} ({catalog.CC_BY_NAME}, {catalog.CC_BY_URL}). {catalog.LIST_CHANGES}",
    )
    p.add_argument("firmware", nargs="?", help="play this firmware (its id, file name or name) without the window")
    p.add_argument("--list", action="store_true", help="list the downloaded firmwares (with --all: every one)")
    p.add_argument("--all", action="store_true", help="with --list: also the ones not downloaded")
    p.add_argument("--refresh", action="store_true", help="read the lists that are due (at most once a day)")
    p.add_argument("--update", action="store_true",
                   help="replace older versions in FW with the listed ones (old files go to FW/old)")
    p.add_argument("--offline", action="store_true", help="do not connect to the internet this time")
    p.add_argument("--version", action="version", version=f"{APP_NAME} {__version__}")
    a = p.parse_args(argv)

    cfg = Config()
    if a.offline:
        cfg.set("network", "offline", True)

    if not (a.firmware or a.list or a.refresh or a.update):
        from .gui import run
        return run(cfg)

    from .core import Launcher
    app = Launcher(cfg)
    if cfg.error:
        _print(cfg.error)

    if a.refresh:
        if app.offline:
            _print("Offline mode is on: nothing read.")
        else:
            done, failed = app.refresh_lists()
            for line in done + failed:
                _print(line)
            if not done and not failed:
                for src in catalog.SOURCES:
                    _print(f"{catalog.SOURCES[src]['title']}: up to date "
                           f"(next check after {catalog.local_time(app.lists.next_allowed(src))})")
            app.reload()

    if a.update:
        auto, manual = app.updates()
        if app.runner.running():
            _print("The emulator is running: close it first.")
            return 1
        for new, olds in auto:
            names = ", ".join(o.filename for o in olds)
            if app.offline:
                _print(f"Update available: {names} -> {new.title} (offline mode: not downloaded)")
                continue
            try:
                app.update(new, olds)
                _print(f"Updated: {names} -> {new.filename} (old files in FW/old)")
            except (net.NetError, OSError, PermissionError) as e:
                _print(f"Not updated: {names} -> {new.title}: {e}")
        for new, olds in manual:
            _print(f"Update by hand: {new.title} from {new.page_url or new.repo_url}")
        if not auto and not manual:
            _print("Everything in FW is up to date with the lists.")
        app.reload()

    if a.list:
        rows = [fw for fw in app.entries if a.all or fw.file]
        for fw in sorted(rows, key=lambda f: f.name.lower()):
            state = "ok " if fw.file else ("get" if fw.downloadable else "web")
            _print(f"{state}  {fw.id:<28} {fw.title[:40]:<40} {fw.file.name if fw.file else ''}")
        _print(f"{len(rows)} firmwares. {catalog.HUB_ATTRIBUTION} ({catalog.CC_BY_NAME}).")

    if a.firmware:
        fw = app.find(a.firmware)
        if fw is None:
            _print(f"No firmware called {a.firmware!r}; see --list --all.")
            return 2
        if fw.blocked:
            _print(fw.blocked)
            return 2
        if fw.file is None:
            if not fw.downloadable:
                _print(f"{fw.title} is not a direct download: get it from {fw.page_url or fw.repo_url} into FW.")
                return 2
            if not fw.sha256:
                _print(f"The list has no checksum for {fw.title}: download it in the window, which asks first.")
                return 2
            _print(f"Downloading {fw.title} from its maker's release...")
            try:
                app.download(fw)
            except (net.NetError, OSError, PermissionError) as e:
                _print(f"Download failed: {e}")
                return 1
            app.reload()
            fw = app.find(fw.id)
        if fw.emu_problem:
            _print(f"Note: {fw.emu_problem}")
        try:
            app.play(fw)
        except (OSError, PermissionError) as e:
            _print(f"Cannot start it: {e}")
            return 1
        _print(f"Playing {fw.title}. The flash is saved when the emulator's window is closed.")
    return 0
