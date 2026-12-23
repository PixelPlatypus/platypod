"""Keeps the downloader (yt-dlp) current. YouTube changes often and old versions stop working.

An update is unpacked into ~/.platypod/lib, which platypod/__init__.py puts first on the path at the next start.
The wheel comes from PyPI and its SHA-256 is checked against the one PyPI publishes.
"""
import hashlib
import io
import json
import shutil
import time
import urllib.request
import zipfile
from pathlib import Path

LIB = Path.home() / ".platypod" / "lib"
_cache = {"at": 0, "latest": None}


def current():
    import yt_dlp.version
    return yt_dlp.version.__version__


def _pypi():
    with urllib.request.urlopen("https://pypi.org/pypi/yt-dlp/json", timeout=10) as r:
        return json.load(r)


def latest():
    """Newest released version, or None when offline. Cached for six hours."""
    if time.time() - _cache["at"] > 21600:
        try:
            _cache.update(at=time.time(), latest=_pypi()["info"]["version"])
        except (OSError, ValueError, KeyError):
            _cache.update(at=time.time() - 21000, latest=None)  # try again in a few minutes
    return _cache["latest"]


def update():
    meta = _pypi()
    wheel = next((u for u in meta["urls"] if u["packagetype"] == "bdist_wheel"), None)
    if not wheel:
        raise RuntimeError("No downloadable update found")
    with urllib.request.urlopen(wheel["url"], timeout=120) as r:
        data = r.read()
    if hashlib.sha256(data).hexdigest() != wheel["digests"]["sha256"]:
        raise RuntimeError("The download did not match its checksum, so it was not installed")
    tmp = LIB.parent / "lib.new"
    shutil.rmtree(tmp, ignore_errors=True)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for m in z.namelist():
            if m.startswith(("/", "\\")) or ".." in Path(m).parts:
                raise RuntimeError("Unexpected file in the download")
        z.extractall(tmp)
    if not (tmp / "yt_dlp").is_dir():
        raise RuntimeError("The download did not contain yt-dlp")
    shutil.rmtree(LIB, ignore_errors=True)
    shutil.move(str(tmp), str(LIB))
    _cache.update(at=time.time(), latest=meta["info"]["version"])
    return meta["info"]["version"]
