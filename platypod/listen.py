"""Backend for the /listen player: a local library, plus streaming from pasted links."""
import hashlib
import json
import random
import re
import shutil
import threading
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import mutagen
import yt_dlp

from . import sources, tags

AUDIO = {".m4a": "audio/mp4", ".mp3": "audio/mpeg", ".flac": "audio/flac"}
_meta = {}                      # (path, mtime) -> track dict
QUEUE, STREAMS = {}, {}         # key -> sources.Item ; key -> {"url", "headers", "mime"}
_lock = threading.Lock()


def safe_file(folder, name):
    """A real audio file directly inside `folder`: no sub-paths, no other file types."""
    d = Path(folder).expanduser().resolve()
    f = d / Path(name).name
    if f.suffix.lower() not in AUDIO or not f.is_file() or f.parent != d:
        raise FileNotFoundError(name)
    return f


def _track(f):
    key = (str(f), f.stat().st_mtime)
    if key in _meta:
        return _meta[key]
    t = {"name": f.name, "title": f.stem, "artist": "", "album": "", "duration": 0}
    try:
        m = mutagen.File(f, easy=True)
        if m is not None:
            t["duration"] = round(m.info.length or 0, 1)
            for k in ("title", "artist", "album"):
                if m.get(k):
                    t[k] = str(m[k][0])
    except Exception:  # noqa: BLE001  (a damaged file still plays; it just has no tags)
        pass
    if not t["artist"] and " - " in f.stem:
        t["artist"], t["title"] = f.stem.split(" - ", 1)
    _meta[key] = t
    return t


def tracks(folder):
    d = Path(folder).expanduser()
    if not d.is_dir():
        return []
    files = sorted((f for f in d.iterdir() if f.is_file() and f.suffix.lower() in AUDIO and not f.name.startswith(".")), key=lambda f: f.name.lower())
    with ThreadPoolExecutor(8) as ex:
        return list(ex.map(_track, files))


def cover(f):
    """(bytes, mime) of the embedded cover art, or None."""
    m = mutagen.File(f)
    if m is None or m.tags is None:
        return None
    if hasattr(m, "pictures") and m.pictures:  # FLAC
        p = m.pictures[0]
        return p.data, p.mime or "image/jpeg"
    covr = m.tags.get("covr") if hasattr(m.tags, "get") else None
    if covr:  # MP4
        c = covr[0]
        return bytes(c), "image/png" if getattr(c, "imageformat", 13) == 14 else "image/jpeg"
    for k in m.tags.keys():  # MP3 (ID3)
        if k.startswith("APIC"):
            a = m.tags[k]
            return a.data, a.mime or "image/jpeg"
    return None


def lyrics_local(f):
    """{"synced": lrc text or None, "plain": text or None}: the .lrc next to the file wins, else the embedded lyrics."""
    lrc = f.with_suffix(".lrc")
    synced = lrc.read_text(encoding="utf-8", errors="ignore") if lrc.is_file() else None
    plain = None
    try:
        m = mutagen.File(f)
        if m is not None and m.tags is not None:
            if "\xa9lyr" in m.tags:
                plain = str(m.tags["\xa9lyr"][0])
            else:
                plain = next((str(m.tags[k]) if not hasattr(m.tags[k], "text") else str(m.tags[k].text[0]) for k in m.tags.keys() if k.startswith("USLT")), None) \
                    or (str(m.tags["lyrics"][0]) if "lyrics" in m.tags else None)
    except Exception:  # noqa: BLE001
        pass
    return {"synced": synced, "plain": plain}


def lyrics_lookup(artist, title, duration=0):
    plain, synced = tags.fetch_lyrics(artist, title, "", duration)
    return {"synced": synced, "plain": plain}


def _entry(it, e=None):
    return {"key": it.key, "title": it.title, "artist": it.artist, "album": it.album, "duration": it.duration,
            "cover": it.cover_url or (f"https://i.ytimg.com/vi/{it.key.split(':', 1)[1]}/hqdefault.jpg" if it.key.startswith("youtube:") else "")}


def queue(urls):
    out = []
    for u in urls[:6]:
        try:
            pl = sources.resolve(u)
        except Exception as e:  # noqa: BLE001
            out.append({"error": str(e)[:160], "url": u})
            continue
        for it in pl.items[:300]:
            QUEUE[it.key] = it
            out.append(_entry(it))
    return out


def search(q):
    with yt_dlp.YoutubeDL({"extract_flat": True, "quiet": True, "no_warnings": True}) as y:
        res = y.extract_info(f"ytsearch10:{q}", download=False)
    out = []
    for e in res.get("entries") or []:
        if not e or not e.get("id"):
            continue
        it = sources.Item(key=f"youtube:{e['id']}", url=f"https://www.youtube.com/watch?v={e['id']}", title=e.get("title") or "",
                          artist=(e.get("channel") or e.get("uploader") or "").removesuffix(" - Topic"), duration=e.get("duration") or 0)
        QUEUE[it.key] = it
        out.append(_entry(it))
    return out


def stream_info(key):
    """Direct audio address for a queued item (looked up on first play, then remembered for 5 hours)."""
    with _lock:
        s = STREAMS.get(key)
    if s:
        return s
    it = QUEUE.get(key)
    if it is None:
        raise KeyError(key)
    url = sources.match_youtube(it) if it.needs_match else it.url
    opts = {"quiet": True, "no_warnings": True, "format": "bestaudio[ext=m4a]/bestaudio", "noplaylist": True}
    with yt_dlp.YoutubeDL(opts) as y:
        info = y.extract_info(url, download=False)
    s = {"url": info["url"], "headers": info.get("http_headers") or {}, "mime": "audio/mp4" if info.get("ext") == "m4a" else "audio/webm"}
    with _lock:
        STREAMS[key] = s
    return s


def open_stream(key, range_header):
    """Open the upstream audio, passing the browser's Range through so seeking works."""
    s = stream_info(key)
    h = dict(s["headers"])
    h["Range"] = range_header or "bytes=0-"
    req = urllib.request.Request(s["url"], headers=h)
    return urllib.request.urlopen(req, timeout=20), s["mime"]


IMAGE_HOSTS = ("ytimg.com", "scdn.co", "spotifycdn.com")


def fetch_image(url):
    """Cover art for streamed songs, fetched here so the page can draw it (mini player) without cross-site limits. Known image hosts only."""
    p = urllib.parse.urlparse(url)
    if p.scheme != "https" or not (p.hostname or "").endswith(IMAGE_HOSTS):
        raise ValueError("not an allowed image host")
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=10) as r:
        mime = r.headers.get_content_type()
        if not mime.startswith("image/"):
            raise ValueError("not an image")
        return r.read(3_000_000), mime


# ---- offline copies: songs played from links are kept on disk (the newest few) so they play with no connection
CACHE, KEEP = Path.home() / ".platypod" / "cache", 10
FEAT_KEEP, FEAT_TOP_UP = 5, 2                                                          # playlist songs kept / new ones swapped in per refresh once full
_feat_busy, _feat_last = threading.Event(), [0.0]
_caching = set()
_MIME = {".m4a": "audio/mp4", ".webm": "audio/webm"}


def featured_url():
    """The playlist the player keeps a few songs from for offline use. Off unless you set PLATYPOD_FEATURED or put a link in ~/.platypod/featured.txt."""
    import os
    if os.environ.get("PLATYPOD_FEATURED"):
        return os.environ["PLATYPOD_FEATURED"].strip()
    try:
        return (Path.home() / ".platypod" / "featured.txt").read_text().strip()
    except OSError:
        return ""


def _cid(key):
    return hashlib.sha1(key.encode()).hexdigest()[:16]


def cached(key):
    """(audio file, meta) for a finished offline copy, else None. Opening one marks it as recently used."""
    m = CACHE / f"{_cid(key)}.json"
    try:
        meta = json.loads(m.read_text())
        f = CACHE / meta["file"]
        if f.is_file():
            m.touch()
            return f, meta
    except (OSError, ValueError, KeyError):
        pass
    return None


def cache_song(key):
    """Keep a copy of this streamed song in the background. Does nothing if it is already kept or in progress."""
    if key in _caching or key not in QUEUE and not cached(key):
        return
    if cached(key):
        return
    _caching.add(key)
    threading.Thread(target=_cache, args=(key,), daemon=True).start()


def _cache(key, feat=False):
    cid, part = _cid(key), None
    try:
        s, it = stream_info(key), QUEUE[key]
        CACHE.mkdir(parents=True, exist_ok=True)
        ext = ".m4a" if s["mime"] == "audio/mp4" else ".webm"
        f = CACHE / (cid + ext)
        part = f.with_name(f.name + ".part")
        start, total = 0, None
        with open(part, "wb") as o:                      # in 4 MB pieces: whole-file requests get throttled
            while total is None or start < total:
                h = dict(s["headers"]); h["Range"] = f"bytes={start}-{start + (4 << 20) - 1}"
                with urllib.request.urlopen(urllib.request.Request(s["url"], headers=h), timeout=30) as r:
                    cr = r.headers.get("Content-Range", "")
                    total = int(cr.rsplit("/", 1)[1]) if "/" in cr else start + int(r.headers.get("Content-Length") or 0)
                    shutil.copyfileobj(r, o)
                    got = o.tell() - start
                if got <= 0:
                    raise OSError("empty piece")
                start += got
        part.replace(f)
        e = _entry(it)
        try:
            data, _ = fetch_image(e["cover"])
            (CACHE / f"{cid}.jpg").write_bytes(data)
        except Exception:  # noqa: BLE001
            pass
        try:
            ti = re.sub(r"\(.*?\)|\[.*?\]|\s+(ft|feat)\.?\s.*$", "", it.title, flags=re.I).strip()
            ly = lyrics_lookup(it.artist or "", ti, it.duration or 0)
        except Exception:  # noqa: BLE001
            ly = {}
        meta = {"key": key, "title": it.title, "artist": it.artist, "album": it.album, "duration": it.duration, "file": f.name, "lyrics": ly, "feat": feat}
        (CACHE / f"{cid}.json").write_text(json.dumps(meta))
        _prune()
    except Exception:  # noqa: BLE001
        if part is not None:
            part.unlink(missing_ok=True)
    finally:
        _caching.discard(key)


def _prune():
    """Songs you played keep the newest KEEP; songs fetched from the playlist keep the newest FEAT_KEEP."""
    groups = {False: [], True: []}
    for m in sorted(CACHE.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            groups[bool(json.loads(m.read_text()).get("feat"))].append(m)
        except (OSError, ValueError):
            pass
    for feat, limit in ((False, KEEP), (True, FEAT_KEEP)):
        for m in groups[feat][limit:]:
            for x in CACHE.glob(m.stem + ".*"):
                x.unlink(missing_ok=True)


def refresh_featured(force=False):
    """When online: pick a few playlist songs we do not have yet and keep them, so there is music to play offline. Quiet when offline."""
    import time
    if not featured_url() or _feat_busy.is_set() or (not force and time.time() - _feat_last[0] < 300):
        return False
    _feat_busy.set()
    _feat_last[0] = time.time()
    threading.Thread(target=_refresh, daemon=True).start()
    return True


def _refresh():
    try:
        items = [it for it in sources.resolve(featured_url()).items if it.key]
        have = {m["key"] for m in cached_list()}
        fresh = [it for it in items if it.key not in have]
        random.shuffle(fresh)
        have_feat = sum(1 for m in cached_list() if m.get("feat"))
        for it in fresh[:max(FEAT_KEEP - have_feat, FEAT_TOP_UP)]:
            QUEUE[it.key] = it
            _caching.add(it.key)
            _cache(it.key, True)
    except Exception:  # noqa: BLE001
        pass                                              # offline or blocked: keep what we have
    finally:
        _feat_busy.clear()


def cached_list():
    out = []
    for m in sorted(CACHE.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True) if CACHE.is_dir() else []:
        try:
            d = json.loads(m.read_text())
            if (CACHE / d["file"]).is_file():
                out.append({"key": d["key"], "title": d["title"], "artist": d["artist"], "album": d["album"], "duration": d["duration"], "cached": True, "feat": bool(d.get("feat"))})
        except (OSError, ValueError, KeyError):
            pass
    return out


def cache_extra(key, what):
    """Saved cover bytes or lyrics for an offline song."""
    c = cached(key)
    if not c:
        raise FileNotFoundError(key)
    if what == "lyrics":
        return c[1].get("lyrics") or {}
    return (CACHE / f"{_cid(key)}.jpg").read_bytes()
