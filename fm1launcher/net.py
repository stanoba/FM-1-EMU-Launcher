"""HTTP with the launcher's User-Agent: JSON lists and verified package downloads."""

from __future__ import annotations

import hashlib
import json
import os
import urllib.error
import urllib.request
from pathlib import Path

from . import USER_AGENT

# An FM-1 package is under 1 MiB (the flash is 8 Mbit); anything far larger is not one.
MAX_PACKAGE_BYTES = 8 * 1024 * 1024


class NetError(Exception):
    def __init__(self, message: str, status: int | None = None, mismatch: bool = False):
        super().__init__(message)
        self.status = status        # the HTTP status, when the server answered with an error
        self.mismatch = mismatch    # the file came, but its size or sha256 is not the list's


def _request(url: str, accept: str | None = None, etag: str | None = None) -> urllib.request.Request:
    headers = {"User-Agent": USER_AGENT}
    if accept:
        headers["Accept"] = accept
    if etag:
        headers["If-None-Match"] = etag
    return urllib.request.Request(url, headers=headers)


def _explain(url: str, e: Exception) -> NetError:
    if isinstance(e, urllib.error.HTTPError):
        if e.code in (403, 429) and "api.github.com" in url:
            return NetError("GitHub's limit for requests without an account is reached "
                            "(60 an hour). Try again later, or use the project page.", status=e.code)
        return NetError(f"{url}: HTTP {e.code} {e.reason}", status=e.code)
    reason = getattr(e, "reason", None) or e
    return NetError(f"{url}: {reason}")


def get(url: str, accept: str | None = None, etag: str | None = None, timeout: float = 15):
    """(status, body, headers); body is None for 304 Not Modified."""
    try:
        with urllib.request.urlopen(_request(url, accept, etag), timeout=timeout) as r:
            return r.status, r.read(), r.headers
    except urllib.error.HTTPError as e:
        if e.code == 304:
            return 304, None, e.headers
        raise _explain(url, e) from e
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise _explain(url, e) from e


def get_json(url: str, accept: str | None = None, timeout: float = 15):
    _, body, _ = get(url, accept=accept, timeout=timeout)
    try:
        return json.loads(body.decode("utf-8"))
    except (ValueError, AttributeError) as e:
        raise NetError(f"{url}: not JSON ({e})") from e


def is_picture(path: Path) -> bool:
    """PNG, JPEG, GIF or WebP, by the file's first bytes (not an error page saved as .png)."""
    try:
        with open(path, "rb") as f:
            head = f.read(12)
    except OSError:
        return False
    return (head.startswith(b"\x89PNG") or head.startswith(b"\xff\xd8") or head[:4] == b"GIF8"
            or (head[:4] == b"RIFF" and head[8:12] == b"WEBP"))


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def download(url: str, dest: Path, sha256: str | None = None, size: int | None = None,
             progress=None, timeout: float = 30) -> str:
    """Download to dest (through dest.part), check size and sha256, return the sha256.

    Nothing is left at dest unless every check passed.
    """
    dest = Path(dest)
    part = dest.with_name(dest.name + ".part")
    h = hashlib.sha256()
    n = 0
    try:
        with urllib.request.urlopen(_request(url, accept="application/octet-stream"),
                                    timeout=timeout) as r, open(part, "wb") as f:
            total = int(r.headers.get("Content-Length") or 0) or size or 0
            while True:
                chunk = r.read(1 << 16)
                if not chunk:
                    break
                n += len(chunk)
                if n > MAX_PACKAGE_BYTES:
                    raise NetError("The file is far larger than an FM-1 firmware; download stopped.",
                                   mismatch=True)
                h.update(chunk)
                f.write(chunk)
                if progress:
                    progress(n, total)
        if size is not None and n != size:
            raise NetError(f"The download is {n} bytes; the list says {size}. File discarded.", mismatch=True)
        digest = h.hexdigest()
        if sha256 and digest.lower() != sha256.lower():
            raise NetError("The download's sha256 does not match the list. File discarded.", mismatch=True)
        os.replace(part, dest)
        return digest
    except urllib.error.HTTPError as e:
        raise _explain(url, e) from e
    except (urllib.error.URLError, ValueError) as e:
        raise _explain(url, e) from e
    finally:
        if part.exists():
            try:
                part.unlink()
            except OSError:
                pass
