"""The firmware lists: The Firmware Hub's catalog, completed by the fm1-emu project's list.

Rules this module keeps (https://thefirmwarehub.com/kb/#catalog):
- catalog.json is read at most once a day, with a User-Agent that names this app;
- packages are downloaded from each maker's own release, never from the Hub;
- a package is only used as a Hub firmware when its sha256 matches the list;
- a firmware marked "chip": "old" is not offered for the newer UC25HQ80 flash chip;
- what drops out of the list is no longer offered.
"""

from __future__ import annotations

import json
import posixpath
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote, urlparse

from . import net
from .config import write_json_atomic

HUB_HOME = "https://thefirmwarehub.com"
HUB_HOST = "thefirmwarehub.com"
HUB_CATALOG_URL = "https://thefirmwarehub.com/catalog.json"
HUB_RULES_URL = "https://thefirmwarehub.com/kb/#catalog"
HUB_FIRMWARE_URL = "https://thefirmwarehub.com/firmware/{}/"     # a firmware's page, by the Hub's id
HUB_ATTRIBUTION = "Firmware list: The Firmware Hub – thefirmwarehub.com"
CC_BY_NAME = "CC BY 4.0"
CC_BY_URL = "https://creativecommons.org/licenses/by/4.0/"
LIST_CHANGES = ("Changes: merged with the fm1-emu project's list (minimum clocks, emulator notes, "
                "a few firmwares the Hub does not list) and limited to FM-1 packages.")

EMU_REPO_URL = "https://github.com/joakimeriksson/fm1-emu"
EMU_RELEASES_URL = EMU_REPO_URL + "/releases"
EMU_LIST_URL = "https://raw.githubusercontent.com/joakimeriksson/fm1-emu/master/web/firmwares.json"

FM1_DEVICE = "m-vave-fm-1"
# M-VAVE's own firmware listens on MIDI channel 2 (fm1-live's notes on --midi-ch)
STOCK_IDS = {"mvave", "mvave-v15"}
STOCK_MIDI_CHANNEL = 2
# a firmware's picture: the image its maker names in fmhub.json (the one the Hub's card shows),
# from the maker's own repository; it belongs to the maker
PICTURE_EXTS = (".png", ".gif", ".jpg", ".jpeg", ".webp")
REFRESH_EVERY = timedelta(hours=24)       # the Hub: "at most once a day"
RETRY_AFTER_FAILURE = timedelta(hours=1)

SOURCES = {
    "hub": {"file": "hub-catalog.json", "url": HUB_CATALOG_URL, "title": "The Firmware Hub"},
    "emu": {"file": "emu-firmwares.json", "url": EMU_LIST_URL, "title": "fm1-emu list"},
}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _parse_time(s) -> datetime | None:
    if not s:
        return None
    try:
        t = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def local_time(t: datetime | None) -> str:
    return t.astimezone().strftime("%Y-%m-%d %H:%M") if t else "never"


# --------------------------------------------------------------------------- cached lists

class Lists:
    """The downloaded lists in cache/, and when each was last read."""

    def __init__(self, cache_dir: Path):
        self.dir = Path(cache_dir)
        self.meta_path = self.dir / "lists.json"
        try:
            self.meta = json.loads(self.meta_path.read_text(encoding="utf-8"))
            if not isinstance(self.meta, dict):
                self.meta = {}
        except (OSError, ValueError):
            self.meta = {}
        self._data: dict = {}

    def _m(self, src: str) -> dict:
        m = self.meta.get(src)
        if not isinstance(m, dict):
            m = self.meta[src] = {}
        return m

    def path(self, src: str) -> Path:
        return self.dir / SOURCES[src]["file"]

    def load(self, src: str) -> dict | None:
        if src not in self._data:
            try:
                d = json.loads(self.path(src).read_text(encoding="utf-8"))
                self._data[src] = d if isinstance(d, dict) and isinstance(d.get("firmwares"), list) else None
            except (OSError, ValueError):
                self._data[src] = None
        return self._data[src]

    def fetched(self, src: str) -> datetime | None:
        return _parse_time(self._m(src).get("fetched"))

    def error(self, src: str) -> str | None:
        return self._m(src).get("error")

    def next_allowed(self, src: str) -> datetime:
        times = []
        f = self.fetched(src)
        if f:
            times.append(f + REFRESH_EVERY)
        a = _parse_time(self._m(src).get("attempt"))
        if a and self._m(src).get("error"):
            times.append(a + RETRY_AFTER_FAILURE)
        return max(times) if times else datetime.min.replace(tzinfo=timezone.utc)

    def due(self, src: str, now: datetime | None = None) -> bool:
        return (now or utcnow()) >= self.next_allowed(src)

    def store(self, src: str, body: bytes, fetched: datetime, etag: str | None = None) -> None:
        d = json.loads(body.decode("utf-8"))
        if not isinstance(d, dict) or not isinstance(d.get("firmwares"), list):
            raise net.NetError(f"{SOURCES[src]['url']}: not a firmware list")
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self.path(src).with_suffix(".tmp")
        tmp.write_bytes(body)
        tmp.replace(self.path(src))
        self._data[src] = d
        m = self._m(src)
        m.update({"fetched": fetched.isoformat(), "attempt": fetched.isoformat(), "error": None})
        if etag:
            m["etag"] = etag
        if src == "hub" and d.get("updated"):
            m["updated"] = d["updated"]
        self._save_meta()

    def refresh(self, src: str, now: datetime | None = None) -> str:
        """Read one list if it is due; returns a line for the status bar."""
        now = now or utcnow()
        title = SOURCES[src]["title"]
        if not self.due(src, now):
            return f"{title}: up to date (next check after {local_time(self.next_allowed(src))})"
        m = self._m(src)
        m["attempt"] = now.isoformat()
        etag = m.get("etag") if self.path(src).exists() else None
        try:
            status, body, headers = net.get(SOURCES[src]["url"], accept="application/json", etag=etag)
        except net.NetError as e:
            m["error"] = str(e)
            self._save_meta()
            raise
        if status == 304:
            m.update({"fetched": now.isoformat(), "error": None})
            self._save_meta()
            return f"{title}: unchanged"
        try:
            self.store(src, body, now, headers.get("ETag"))
        except (ValueError, net.NetError) as e:
            m["error"] = str(e)
            self._save_meta()
            raise net.NetError(f"{title}: {e}") from e
        return f"{title}: updated"

    def refresh_due(self) -> tuple[list[str], list[str]]:
        done, failed = [], []
        for src in SOURCES:
            if not self.due(src):
                continue
            try:
                done.append(self.refresh(src))
            except net.NetError as e:
                failed.append(str(e))
        return done, failed

    def _save_meta(self) -> None:
        write_json_atomic(self.meta_path, self.meta)


# --------------------------------------------------------------------------- firmware entries

@dataclass
class Firmware:
    id: str
    name: str
    version: str = ""
    author: str = ""
    kinds: list = field(default_factory=list)
    about: str = ""
    license: str = ""
    repo_url: str = ""          # the maker's repository (named and linked for every firmware)
    page_url: str = ""          # the maker's release page or site
    cheat_url: str = ""         # the maker's cheat sheet
    hub_url: str = ""           # the firmware's page on The Firmware Hub
    image_url: str = ""         # the maker's picture, in the maker's repository
    beta: bool = False
    chip: str = ""              # "new", "old" or "any" (the Hub's flash-chip check)
    sha256: str = ""
    size: int | None = None
    filename: str = ""          # the package's file name in FW/
    date: str = ""              # the version's release date
    added: str = ""             # when The Firmware Hub listed it
    installs: int | None = None     # the Hub's statistics (None: the list has none)
    installs7: int | None = None    # installs in the last 7 days
    stars: int | None = None        # the maker's repository's GitHub stars
    min_mhz: int | None = None
    source: str = "hub"         # "hub", "emu" (the fm1-emu list only) or "local"
    fetch: dict | None = None   # how to download it from the maker; None: only by hand
    byo: bool = False           # bring your own copy (M-VAVE's current firmware)
    emu_problem: str = ""
    notes: list = field(default_factory=list)
    # set by attach_local / apply_chip
    file: Path | None = None
    verified: bool = False
    older_file: Path | None = None
    origin_id: str = ""         # a local file: the listed firmware it is a version of
    newer_id: str = ""          # a local file: the listed firmware whose newer version can replace it
    blocked: str = ""

    @property
    def title(self) -> str:
        return f"{self.name} {self.version}".strip()

    @property
    def downloadable(self) -> bool:
        return self.fetch is not None

    @property
    def own_midi_channel(self) -> int | None:
        """The channel this firmware needs (M-VAVE's own listens on 2), or None for any."""
        return STOCK_MIDI_CHANNEL if (self.id in STOCK_IDS or self.origin_id in STOCK_IDS) else None

    def flash_name(self) -> str:
        """One flash file per firmware, whatever its version, so presets survive updates."""
        if self.source == "local":
            base = self.origin_id or Path(self.filename).stem
        else:
            base = self.id
        return re.sub(r"[^A-Za-z0-9._+-]", "_", base)


def package_base(filename: str) -> str:
    """A package name without its version: "felucca-1.8.4.fwsc" -> "felucca" ("" if unsure)."""
    stem = Path(filename).stem.lower()
    m = re.match(r"^(.+?)[-_]v?\d", stem)
    base = m.group(1) if m else ""
    return base if len(base) >= 3 else ""


def _host(url: str) -> str:
    try:
        return (urlparse(url).hostname or "").lower()
    except ValueError:
        return ""


def _is_hub(url: str) -> bool:
    h = _host(url)
    return h == HUB_HOST or h.endswith("." + HUB_HOST)


def _basename(url: str) -> str:
    return posixpath.basename(urlparse(url).path)


def safe_filename(name: str) -> str:
    """A package file name we are willing to write into FW/."""
    name = posixpath.basename(str(name).replace("\\", "/"))
    if not name.lower().endswith(".fwsc") or name.startswith(".") or name in (".fwsc",):
        return ""
    if re.search(r'[<>:"|?*\x00-\x1f]', name):
        return ""
    return name


def _gh_repo(url: str) -> str | None:
    m = re.match(r"https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)", url or "")
    return f"{m.group(1)}/{m.group(2)}" if m else None


def _blob_to_raw(url: str) -> str:
    m = re.match(r"(https://github\.com/[^/]+/[^/]+)/blob/(.+)", url or "")
    return f"{m.group(1)}/raw/{m.group(2)}" if m else ""


def _count(v) -> int | None:
    if v is None or isinstance(v, bool):
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _kinds(k) -> list:
    if isinstance(k, list):
        return [str(x) for x in k if x]
    return [str(k)] if k else []


def _repo_url(h: dict) -> str:
    repo = h.get("repo") or ""
    if repo.startswith("http"):
        return repo
    if repo.count("/") == 1:
        return f"https://github.com/{repo}"
    return h.get("site") or ""


def maker_picture_url(repo: str | None, path) -> str:
    """The picture fmhub.json names, in the maker's GitHub repository (its default branch)."""
    if not repo or repo.startswith("http") or repo.count("/") != 1 or not isinstance(path, str):
        return ""
    while path.startswith("./"):
        path = path[2:]
    if not path or "://" in path or path.startswith("/") or ".." in path.split("/"):
        return ""
    if posixpath.splitext(path)[1].lower() not in PICTURE_EXTS:
        return ""
    return f"https://raw.githubusercontent.com/{repo}/HEAD/{quote(path)}"


def _web_link(url) -> str:
    return url if isinstance(url, str) and url.startswith(("https://", "http://")) else ""


def _hub_entry(h: dict) -> Firmware | None:
    if FM1_DEVICE not in (h.get("devices") or [FM1_DEVICE]):
        return None
    pkg = h.get("pkg") or ""
    filename = safe_filename(_basename(pkg)) if pkg else ""
    if not filename or not h.get("id"):
        return None
    release = h.get("release") or ""
    repo_url = _repo_url(h)
    rel_repo = _gh_repo(release) or _gh_repo(repo_url)
    if pkg.startswith("https://") and not _is_hub(pkg):
        fetch = {"type": "url", "url": pkg}                    # the maker's own address
    elif h.get("asset") and rel_repo:
        fetch = {"type": "asset", "repo": rel_repo, "asset": str(h["asset"]).split()[0], "tag": h.get("tag")}
    elif h.get("tag") and _gh_repo(release):
        fetch = {"type": "tag", "repo": rel_repo, "tag": h["tag"], "pattern": h.get("assetPkg")}
    else:
        fetch = None                                           # only from the maker's page
    try:
        size = int(h["size"]) if h.get("size") is not None else None
    except (TypeError, ValueError):
        size = None
    data = (h.get("fmhub") or {}).get("data") or {}
    return Firmware(
        id=str(h["id"]),
        name=h.get("name") or h["id"],
        version=str(h.get("version") or ""),
        author=h.get("author") or "",
        kinds=_kinds(h.get("kind")),
        about=h.get("what") or "",
        license=h.get("lic") or "",
        repo_url=repo_url,
        page_url=release or h.get("site") or repo_url,
        hub_url=HUB_FIRMWARE_URL.format(quote(str(h["id"]), safe="")),
        cheat_url=_web_link(h.get("cheat") or data.get("cheat")),
        image_url=maker_picture_url(h.get("repo"), data.get("image")),
        beta=bool(h.get("beta")),
        chip=h.get("chip") or "",
        sha256=(h.get("sha256") or "").lower(),
        size=size,
        filename=filename,
        date=h.get("date") or "",
        added=h.get("added") or "",
        installs=_count(h.get("installs")),
        installs7=_count(h.get("installs7")),
        stars=_count(h.get("stars")),
        source="hub",
        fetch=fetch,
    )


def _emu_only_entry(e: dict, hub: dict | None) -> Firmware | None:
    """A firmware the fm1-emu list has and the Hub does not."""
    pkg = e.get("package") or ""
    base = dict(
        id=str(e["id"]),
        name=e.get("name") or e["id"],
        version=str(e.get("version") or ""),
        author=e.get("author") or "",
        about=e.get("about") or "",
        license=e.get("license") or "",
        repo_url=e.get("repo") or "",
        page_url=e.get("repo") or "",
        min_mhz=e.get("minMhz"),
        source="emu",
    )
    if e.get("byo"):
        # M-VAVE's current firmware: M-VAVE hosts it; the user downloads it from M-VAVE.
        name = safe_filename(_basename(e.get("download") or "")) or "FM-1.fwsc"
        return Firmware(**base, filename=name, byo=True,
                        notes=[f"Bring your own copy: download {name} from M-VAVE and put it into FW."])
    if not pkg.lower().endswith(".fwsc"):
        return None                                            # an installer page only
    filename = safe_filename(_basename(pkg))
    if not filename:
        return None
    if _is_hub(pkg):
        stock = (hub or {}).get("stock") or {}
        raw = _blob_to_raw(stock.get("source") or "")
        if stock.get("pkg") and _basename(stock["pkg"]) == filename and raw:
            # M-VAVE's V15, from M-VAVE's own repository (fm1_open), with the Hub's checksum.
            return Firmware(**base, filename=filename, sha256=(stock.get("sha256") or "").lower(),
                            size=stock.get("size"), fetch={"type": "url", "url": raw})
        return None
    if pkg.startswith("https://"):
        return Firmware(**base, filename=filename, fetch={"type": "url", "url": pkg},
                        notes=["The list has no checksum for this package."])
    return None


def build(hub: dict | None, emu: dict | None) -> list[Firmware]:
    entries: list[Firmware] = []
    seen: set[str] = set()
    emu_by_hub = {}
    skipped = {}
    if emu:
        emu_by_hub = {f["hub"]: f for f in emu.get("firmwares", []) if isinstance(f, dict) and f.get("hub")}
        skipped = emu.get("skipped") or {}
    if hub:
        for h in hub.get("firmwares", []):
            if not isinstance(h, dict):
                continue
            fw = _hub_entry(h)
            if not fw or fw.id in seen:
                continue
            e = emu_by_hub.get(fw.id)
            if e:
                fw.min_mhz = e.get("minMhz")
                prefix = (e.get("minMhzPackage") or "").lower()
                if fw.min_mhz and prefix and not fw.sha256.startswith(prefix):
                    fw.notes.append("The minimum clock was measured on another version.")
            elif fw.id in skipped:
                fw.emu_problem = str(skipped[fw.id])
            elif emu:
                fw.notes.append("Not yet run by the fm1-emu project.")
            if fw.fetch is None:
                fw.notes.append("Download it from the maker's page into FW.")
            entries.append(fw)
            seen.add(fw.id)
    if emu:
        for e in emu.get("firmwares", []):
            if not isinstance(e, dict) or not e.get("id"):
                continue
            if e["id"] in seen or (e.get("hub") and e["hub"] in seen):
                continue
            if e.get("hub"):
                # listed on the Hub once, but not now (or the Hub list is not loaded): not offered
                continue
            fw = _emu_only_entry(e, hub)
            if fw and fw.id not in seen:
                entries.append(fw)
                seen.add(fw.id)
    return entries


def attach_local(entries: list[Firmware], files: dict, origins: dict, have_lists: bool = True) -> list[Firmware]:
    """Match FW/'s files to the entries; return the files that match none as local entries.

    files: {file name: {"path": Path, "sha256": str, "size": int}}
    origins: {sha256: what the launcher recorded about that file (downloaded, or seen in a list)}

    A local file is an older version of a listed firmware when the launcher once saw its sha256
    as that firmware's package, or, failing that, when its file name is that firmware's package
    name with another version. Such a file gets newer_id when the newest version is not in FW yet.
    """
    by_sha = {fw.sha256: fw for fw in entries if fw.sha256}
    by_id = {fw.id: fw for fw in entries}
    by_name: dict = {}
    by_base: dict = {}
    for fw in entries:
        by_name.setdefault(fw.filename.lower(), fw)
        if fw.source == "hub":
            base = package_base(fw.filename)
            if base:
                by_base.setdefault(base, []).append(fw)

    # first the exact matches, so every listed firmware knows whether its newest version is here
    rest = []
    for name in sorted(files, key=str.lower):
        info = files[name]
        fw = by_sha.get(info["sha256"])
        if fw and fw.file is None:
            fw.file, fw.verified = info["path"], True
            continue
        fw = by_name.get(name.lower())
        if fw and not fw.sha256 and fw.file is None:
            fw.file = info["path"]                 # no checksum in any list: matched by name
            continue
        rest.append(name)

    local: list[Firmware] = []
    for name in rest:
        info = files[name]
        sha = info["sha256"]
        origin = origins.get(sha) or {}
        le = Firmware(
            id=f"local:{name}",
            name=origin.get("name") or Path(name).stem,
            version=str(origin.get("version") or ""),
            author=origin.get("author") or "",
            kinds=list(origin.get("kinds") or []),
            about=origin.get("about") or "",
            license=origin.get("license") or "",
            repo_url=origin.get("repo_url") or "",
            page_url=origin.get("page_url") or "",
            cheat_url=origin.get("cheat_url") or "",
            image_url=origin.get("image_url") or "",
            sha256=sha,
            size=info.get("size"),
            filename=name,
            source="local",
            file=info["path"],
        )
        same = by_sha.get(sha)
        known = by_id.get(origin.get("id") or "")
        named = by_name.get(name.lower())
        guesses = [] if (origin or same or named) else (by_base.get(package_base(name)) or [])
        guess = guesses[0] if len(guesses) == 1 else None
        listed = same or known or guess
        if listed is not None and listed.source == "hub":
            le.hub_url = listed.hub_url             # a version of a firmware the Hub still lists
        if same:
            le.notes.append(f"The same file as {same.title} ({same.filename}).")
        elif known or guess:
            newer = known or guess
            le.origin_id = newer.id
            how = "An older version" if known else "Probably an older version (by its file name)"
            if not le.version and guess:
                le.name, le.author, le.repo_url, le.page_url = newer.name, newer.author, newer.repo_url, newer.page_url
            if newer.file is None:
                le.newer_id = newer.id
                newer.older_file = newer.older_file or info["path"]
                le.notes.append(f"{how} of {newer.name}: {newer.version} is available.")
            else:
                le.notes.append(f"{how} of {newer.name}; the newest ({newer.version}) is in FW too.")
        elif origin.get("source") == "hub":
            le.origin_id = origin.get("id") or ""
            le.notes.append("No longer on The Firmware Hub's list.")
        elif named:
            le.notes.append(f"The same file name as {named.title}, but its sha256 does not match the list.")
        elif origin:
            le.origin_id = origin.get("id") or ""
            le.notes.append("No longer in the lists.")
        elif not have_lists:
            le.notes.append("No firmware list has been read yet: shown by its file name.")
        else:
            le.notes.append("A local file that is not in the lists.")
        local.append(le)
    return local


def apply_chip(entries: list[Firmware], flash_chip: str) -> None:
    for fw in entries:
        fw.blocked = ""
        if flash_chip == "uc25hq80" and fw.chip == "old":
            fw.blocked = ("Built for the stock Puya flash only: The Firmware Hub says not to use it "
                          "with the newer UC25HQ80 chip (Settings → Flash chip).")


def direct_url(fw: Firmware) -> str:
    """The package's likely address in its maker's GitHub release, without asking GitHub's API
    (whose limit is 60 requests an hour): the release's tag and the package's file name.
    The download is checked against the list as always; if it is not there, resolve_download asks."""
    f = fw.fetch or {}
    if f.get("type") in ("asset", "tag") and f.get("repo") and f.get("tag") and fw.filename:
        return (f"https://github.com/{f['repo']}/releases/download/"
                f"{quote(str(f['tag']), safe='')}/{quote(fw.filename, safe='')}")
    return ""


def resolve_download(fw: Firmware) -> str:
    """The address of fw's package in its maker's release."""
    f = fw.fetch or {}
    kind = f.get("type")
    if kind == "url":
        return f["url"]
    gh = "application/vnd.github+json"
    if kind == "asset":
        d = net.get_json(f"https://api.github.com/repos/{f['repo']}/releases/assets/{quote(f['asset'])}",
                         accept=gh)
        name = d.get("name") or ""
        if not name.lower().endswith(".fwsc") or not d.get("browser_download_url"):
            raise net.NetError(f"The release file is {name or 'unnamed'}, not a .fwsc package: "
                               "download it from the maker's page.")
        return d["browser_download_url"]
    if kind == "tag":
        d = net.get_json(f"https://api.github.com/repos/{f['repo']}/releases/tags/{quote(f['tag'], safe='')}",
                         accept=gh)
        assets = [a for a in d.get("assets", []) if str(a.get("name", "")).lower().endswith(".fwsc")]
        if fw.size:
            sized = [a for a in assets if a.get("size") == fw.size]
            assets = sized or assets
        if len(assets) > 1 and f.get("pattern"):
            try:
                rx = re.compile(f["pattern"])
                assets = [a for a in assets if rx.fullmatch(a["name"])] or assets
            except re.error:
                pass
        if len(assets) != 1 or not assets[0].get("browser_download_url"):
            raise net.NetError("The maker's release has no single matching .fwsc file: "
                               "download it from the maker's page.")
        return assets[0]["browser_download_url"]
    raise net.NetError("This firmware is not published as a direct download.")
