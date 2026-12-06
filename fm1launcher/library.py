"""The packages in FW/: their sha256 (cached), and what each downloaded one was."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from .catalog import Firmware
from .config import write_json_atomic
from .net import sha256_file


class Library:
    def __init__(self, fw_dir: Path, cache_dir: Path):
        self.fw_dir = Path(fw_dir)
        self.index_path = Path(cache_dir) / "library.json"
        try:
            self.index = json.loads(self.index_path.read_text(encoding="utf-8"))
            if not isinstance(self.index, dict):
                self.index = {}
        except (OSError, ValueError):
            self.index = {}
        self.index.setdefault("files", {})
        self.index.setdefault("origins", {})

    @property
    def origins(self) -> dict:
        return self.index["origins"]

    def scan(self) -> dict:
        """{file name: {"path", "sha256", "size"}} for every .fwsc in FW/."""
        out: dict = {}
        cached = self.index["files"]
        fresh: dict = {}
        changed = False
        if self.fw_dir.is_dir():
            for p in sorted(self.fw_dir.iterdir()):
                if not p.is_file() or p.suffix.lower() != ".fwsc":
                    continue
                try:
                    st = p.stat()
                except OSError:
                    continue
                c = cached.get(p.name)
                if c and c.get("size") == st.st_size and c.get("mtime") == st.st_mtime_ns and c.get("sha256"):
                    sha = c["sha256"]
                else:
                    try:
                        sha = sha256_file(p)
                    except OSError:
                        continue
                    changed = True
                fresh[p.name] = {"size": st.st_size, "mtime": st.st_mtime_ns, "sha256": sha}
                out[p.name] = {"path": p, "sha256": sha, "size": st.st_size}
        if changed or set(fresh) != set(cached):
            self.index["files"] = fresh
            self._save()
        return out

    def adopt(self, entries: list) -> None:
        """Remember every file in FW/ that matches a list's checksum now (downloaded here or not),
        so it is still recognised once the list has moved on to a newer version."""
        new = [fw for fw in entries
               if fw.file and fw.verified and fw.sha256 and fw.source in ("hub", "emu")
               and fw.sha256 not in self.index["origins"]]
        for fw in new:
            self.index["origins"][fw.sha256] = self._origin(fw, "")
        if new:
            self._save()

    def record(self, sha256: str, fw: Firmware, url: str) -> None:
        """Remember what a downloaded file is, so it keeps its name offline or off the list."""
        self.index["origins"][sha256.lower()] = self._origin(fw, url)
        self._save()

    @staticmethod
    def _origin(fw: Firmware, url: str) -> dict:
        return {
            "id": fw.id,
            "name": fw.name,
            "version": fw.version,
            "author": fw.author,
            "kinds": fw.kinds,
            "about": fw.about,
            "license": fw.license,
            "repo_url": fw.repo_url,
            "page_url": fw.page_url,
            "cheat_url": fw.cheat_url,
            "image_url": fw.image_url,
            "source": fw.source,
            "url": url,
            ("downloaded" if url else "seen"): datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }

    def _save(self) -> None:
        try:
            write_json_atomic(self.index_path, self.index)
        except OSError:
            pass
