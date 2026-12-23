"""Download engine shared by the terminal and GUI front ends."""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import sys
import threading
import time
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path

import yt_dlp

from . import sources, tags, tools
from .archive import Archive, migrate_legacy

# Packaged app: save in the home folder, not inside the app bundle. Finder-launched apps also lack Homebrew on PATH.
FROZEN = getattr(sys, "frozen", False)
ROOT = Path.home() / "Platypod" if FROZEN else Path(__file__).resolve().parent.parent
os.environ["PATH"] += os.pathsep + "/opt/homebrew/bin" + os.pathsep + "/usr/local/bin"
AUDIO_FORMATS = ("m4a", "mp3", "flac")
VIDEO_FORMATS = ("mp4", "mkv", "webm")
NOISE = re.compile(r"\s*[\(\[]\s*(official|lyric|lyrics|audio|video|music video|hd|hq|4k|visuali[sz]er)[^\)\]]*[\)\]]", re.I)
PERMANENT = re.compile(
    r"unavailable|private video|sign in|not available|removed|terminated|copyright|confirm your age|members-only|"
    r"no youtube match|blocked", re.I)


class Cancelled(Exception):
    pass


@dataclass
class Options:
    kind: str = "audio"            # audio | video
    audio_fmt: str = "m4a"         # m4a | mp3 | flac
    video_fmt: str = "mp4"         # mp4 | mkv | webm
    quality: int = 0               # video height cap (2160/1440/1080/720/480/360); 0 = best
    out_dir: str = ""              # default: ./music or ./videos
    jobs: int = 6                  # parallel downloads
    mode: str = "new"              # new = skip what the log says is done | all = download everything again
    lrc: bool = True               # also save synced lyrics as .lrc next to each song
    limit: int = 0                 # only the first N tracks of each link (0 = all)
    cookies_from_browser: str = ""  # safari | chrome | firefox | edge | brave: private playlists, age checks, Premium audio
    sub_langs: str = "en,en-orig"  # video subtitle languages (comma list; "all" for every language)
    auto_subs: bool = True         # also take YouTube's auto-generated captions when no real ones exist

    def folder(self):
        return Path(self.out_dir).expanduser() if self.out_dir else ROOT / ("music" if self.kind == "audio" else "videos")


def safe(name):
    return re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name).strip(" .")[:150] or "untitled"


def check_ffmpeg():
    if not tools.ffmpeg_path():
        raise RuntimeError("ffmpeg could not be set up. Run: pip install imageio-ffmpeg  (or install ffmpeg yourself)")


# ------------------------------------------------------------------ yt-dlp helpers
class _Quiet:
    def debug(self, m): pass
    def info(self, m): pass
    def warning(self, m): pass
    def error(self, m): pass


def base_opts(o, tmp, cancel):
    def hook(_d):
        if cancel is not None and cancel.is_set():
            raise Cancelled()
    opts = {"logger": _Quiet(), "quiet": True, "noprogress": True, "no_warnings": True, "noplaylist": True, "retries": 8,
            "fragment_retries": 8, "concurrent_fragment_downloads": 8, "progress_hooks": [hook],
            "outtmpl": str(tmp / "%(id)s.%(ext)s")}
    if o.cookies_from_browser:
        opts["cookiesfrombrowser"] = (o.cookies_from_browser,)
    return opts


def with_retries(tmp, attempts, run):
    """Run `run(fmt)` for each format in `attempts` until one works; back off on transient errors (HTTP 403 etc.)."""
    last = None
    for i, fmt in enumerate(attempts):
        try:
            return run(fmt)
        except Cancelled:
            raise
        except yt_dlp.utils.DownloadError as e:
            last = e
            if PERMANENT.search(str(e)) or i == len(attempts) - 1:
                raise
            shutil.rmtree(tmp, ignore_errors=True)
            tmp.mkdir(parents=True, exist_ok=True)
            time.sleep(2 * (i + 1))
    raise last


def fetch_audio(url, tmp, o, cancel):
    # Always the best stream YouTube offers. Re-encodes (when needed) use the top bitrate: MP3 320, AAC 256.
    pp = [{"key": "FFmpegExtractAudio", "preferredcodec": o.audio_fmt, "preferredquality": "320" if o.audio_fmt == "mp3" else "256"}]
    # m4a: keep YouTube's own AAC only when it is high quality (Premium, 192+ kbps); otherwise take the best stream (Opus) and encode it.
    first = "bestaudio[ext=m4a][abr>=192]/bestaudio/best" if o.audio_fmt == "m4a" else "bestaudio/best"
    retry = "bestaudio[ext=m4a]/bestaudio/best" if o.audio_fmt == "m4a" else first

    def run(fmt):
        opts = {**base_opts(o, tmp, cancel), "format": fmt, "writethumbnail": True, "postprocessors": pp}
        with yt_dlp.YoutubeDL(opts) as y:
            return y.extract_info(url, download=True)
    return with_retries(tmp, [first, retry, "bestaudio/best"], run)


def video_format(o):
    h = f"[height<={o.quality}]" if o.quality else ""
    if o.video_fmt == "mp4":  # H.264 + AAC plays everywhere, incl. iPhone, when available
        return f"bv*{h}[vcodec^=avc1]+ba[ext=m4a]/bv*{h}[ext=mp4]+ba[ext=m4a]/bv*{h}+ba/b{h}"
    if o.video_fmt == "webm":
        return f"bv*{h}[ext=webm]+ba[ext=webm]/bv*{h}+ba/b{h}"
    return f"bv*{h}+ba/b{h}"


def fetch_video(url, tmp, o, cancel):
    pp = []
    if o.video_fmt != "webm":
        pp.append({"key": "FFmpegThumbnailsConvertor", "format": "jpg", "when": "before_dl"})
    pp += [{"key": "FFmpegEmbedSubtitle"}, {"key": "FFmpegMetadata", "add_metadata": True}]
    if o.video_fmt != "webm":
        pp.append({"key": "EmbedThumbnail"})

    subs = {"on": True}

    def run(fmt):
        opts = {**base_opts(o, tmp, cancel), "format": fmt, "merge_output_format": o.video_fmt,
                "writethumbnail": o.video_fmt != "webm", "writesubtitles": subs["on"],
                "writeautomaticsub": subs["on"] and o.auto_subs,
                "subtitleslangs": [s.strip() for s in o.sub_langs.split(",") if s.strip()],
                "subtitlesformat": "vtt/srt/best", "postprocessors": pp}
        try:
            with yt_dlp.YoutubeDL(opts) as y:
                return y.extract_info(url, download=True)
        except yt_dlp.utils.DownloadError as e:
            if subs["on"] and "subtitle" in str(e).lower():  # e.g. HTTP 429 on captions: keep the video, drop subs
                subs["on"] = False
                shutil.rmtree(tmp, ignore_errors=True)
                tmp.mkdir(parents=True, exist_ok=True)
                return run(fmt)
            raise
    f = video_format(o)
    return with_retries(tmp, [f, f, "bv*+ba/b"], run)


# ------------------------------------------------------------------ metadata
def meta_from(info, it):
    title = info.get("track") or NOISE.sub("", info.get("title") or "").strip()
    artists = info.get("artists")
    artist = ", ".join(artists) if artists else (
        info.get("artist") or re.sub(r"\s*-\s*Topic$", "", info.get("channel") or info.get("uploader") or "Unknown"))
    if not info.get("track") and " - " in title:
        left, right = [s.strip() for s in title.split(" - ", 1)]
        if artists or info.get("artist") or left.lower() in artist.lower() or artist.lower() in left.lower():
            if left.lower() in artist.lower() or artist.lower() in left.lower():
                title = right  # "Artist - Title" upload: drop the repeated artist
        else:
            artist, title = left, right
    album = info.get("album") or ""
    year = info.get("release_year") or (info.get("upload_date") or "")[:4] or None
    if it.needs_match and it.title:  # Spotify knows best
        title, artist = it.title, it.artist or artist
        album, year = it.album or album, it.year or year
    return {"title": title, "artist": artist, "album": album or title, "real_album": album,
            "year": year, "url": info.get("webpage_url") or "", "track_number": info.get("track_number")}


def download_cover(url, dst):
    try:
        req = urllib.request.Request(url, headers=tags.UA)
        dst.write_bytes(urllib.request.urlopen(req, timeout=15).read())
        return True
    except Exception:
        return False


# ------------------------------------------------------------------ one track
def process(it, o, out, tmp_root, cancel, lock, begin):
    """Download one item. Returns (status, name, extras): status is ok | dup."""
    begin(it.key, it.title or it.url or it.key)
    url = it.url or sources.match_youtube(it, o.cookies_from_browser)
    tmp = tmp_root / hashlib.md5(it.key.encode()).hexdigest()[:12]
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True, exist_ok=True)
    try:
        return (process_audio if o.kind == "audio" else process_video)(it, url, o, out, tmp, cancel, lock)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def process_audio(it, url, o, out, tmp, cancel, lock):
    info = fetch_audio(url, tmp, o, cancel)
    audio = tmp / f"{info['id']}.{o.audio_fmt}"
    if not audio.exists():
        raise RuntimeError(f"no .{o.audio_fmt} produced")
    m = meta_from(info, it)
    extras, cover = [], None
    cover_src = tmp / "cover_src.jpg"
    if it.cover_url and download_cover(it.cover_url, cover_src):
        src = cover_src
    else:
        src = next((p for p in tmp.iterdir() if p.suffix.lower() in {".jpg", ".jpeg", ".webp", ".png"}), None)
    if src and tags.square_cover(src, tmp / "cover.jpg"):
        cover = (tmp / "cover.jpg").read_bytes()
        extras.append("cover")
    plain, synced = tags.fetch_lyrics(m["artist"], m["title"], m["real_album"], it.duration or info.get("duration") or 0)
    if plain:
        extras.append("lyrics")
    tags.write_tags(audio, o.audio_fmt, m, cover, plain)
    lead = m["artist"].split(",")[0].strip()
    final = out / f"{safe(lead)} - {safe(m['title'])}.{o.audio_fmt}"
    with lock:
        if final.exists() and o.mode == "new":
            return "dup", final.name, ["same song already in folder"]
        audio.replace(final)
    if o.lrc and synced:
        final.with_suffix(".lrc").write_text(synced, encoding="utf-8")
        extras.append("lrc")
    return "ok", final.name, extras


def process_video(it, url, o, out, tmp, cancel, lock):
    info = fetch_video(url, tmp, o, cancel)
    vid = tmp / f"{info['id']}.{o.video_fmt}"
    if not vid.exists():
        raise RuntimeError(f"no .{o.video_fmt} produced")
    extras = [f"{info.get('height') or '?'}p"]
    if info.get("requested_subtitles"):
        extras.append("subs")
    base = safe(it.title or info.get("title") or info["id"])
    with lock:
        final = out / f"{base}.{o.video_fmt}"
        if final.exists() and o.mode == "new":
            final = out / f"{base} [{info['id']}].{o.video_fmt}"
        vid.replace(final)
    return "ok", final.name, extras


# ------------------------------------------------------------------ run
def run(urls, o, emit=lambda ev: None, cancel=None):
    """Download every link in `urls`. `emit(event_dict)` reports progress; set `cancel` (threading.Event) to stop.

    Events: resolving, plan, begin, item (status ok|dup|skip|fail), error, done.
    """
    check_ffmpeg()
    out = o.folder()
    out.mkdir(parents=True, exist_ok=True)
    tmp_root = out / ".tmp"
    arch = Archive(out)
    if o.kind == "audio":
        n = migrate_legacy(out, arch)
        if n:
            emit({"type": "info", "msg": f"imported {n} already-downloaded tracks into the log"})
    lock, elock, stats = threading.Lock(), threading.Lock(), Counter()

    def safe_emit(ev):
        with elock:
            emit(ev)

    for url in urls:
        if cancel is not None and cancel.is_set():
            break
        safe_emit({"type": "resolving", "url": url})
        try:
            pl = sources.resolve(url, o.cookies_from_browser)
        except Exception as e:
            stats["fail"] += 1
            safe_emit({"type": "error", "url": url, "msg": str(e)[:300]})
            continue
        items = pl.items[: o.limit] if o.limit else pl.items
        todo, seen, skipped = [], set(), 0
        for it in items:
            if it.key in seen:
                continue
            seen.add(it.key)
            if o.mode == "new" and arch.has(it.key):
                skipped += 1
            else:
                todo.append(it)
        stats["skip"] += skipped
        safe_emit({"type": "plan", "title": pl.title, "total": len(todo), "skipped": skipped, "listed": len(items)})
        if not todo:
            continue
        with ThreadPoolExecutor(max_workers=max(1, o.jobs)) as ex:
            futs = {}
            for it in todo:
                futs[ex.submit(process, it, o, out, tmp_root, cancel, lock,
                               lambda key, name: safe_emit({"type": "begin", "key": key, "name": name}))] = it
            for i, fut in enumerate(as_completed(futs), 1):
                it = futs[fut]
                try:
                    status, name, extras = fut.result()
                    arch.record(it.key, "ok", file=name, kind=o.kind, source=url, note="; ".join(extras))
                    stats["ok" if status == "ok" else "skip"] += 1
                    safe_emit({"type": "item", "key": it.key, "n": i, "of": len(todo), "status": status, "name": name,
                               "info": ", ".join(extras)})
                except Cancelled:
                    stats["cancelled"] += 1
                    safe_emit({"type": "item", "key": it.key, "n": i, "of": len(todo), "status": "cancelled", "name": it.title or it.key, "info": ""})
                except Exception as e:
                    msg = re.sub(r"^ERROR: (\[[^\]]+\] [^:]+: )?", "", str(e)).strip()[:160]
                    arch.record(it.key, "failed", reason=msg, source=url, kind=o.kind)
                    stats["fail"] += 1
                    safe_emit({"type": "item", "key": it.key, "n": i, "of": len(todo), "status": "fail",
                               "name": it.title or it.key, "info": msg})
    shutil.rmtree(tmp_root, ignore_errors=True)
    safe_emit({"type": "done", "ok": stats["ok"], "skipped": stats["skip"], "failed": stats["fail"],
               "cancelled": stats["cancelled"], "folder": str(out), "log": str(arch.path)})
    return stats
