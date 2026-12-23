"""Lyrics lookup, cover art and tag writing (m4a / mp3 / flac)."""
from __future__ import annotations

import json
import re
import subprocess
import urllib.parse
import urllib.request

UA = {"User-Agent": "platypod/1.0 (educational project)"}


def get_json(url, headers=None, data=None, timeout=12, tries=4):
    """GET/POST JSON. Retries rate limits (429), server errors and network blips with a short backoff; 404 fails fast."""
    import time
    import urllib.error
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={**UA, **(headers or {})}, data=data)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code < 500 and e.code != 429 or i == tries - 1:
                raise
        except (urllib.error.URLError, TimeoutError):
            if i == tries - 1:
                raise
        time.sleep(1.5 * (i + 1))


def strip_lrc(s):
    return re.sub(r"^\[[^\]]*\]\s*", "", s, flags=re.M).strip()


def fetch_lyrics(artist, title, album="", duration=0):
    """Look up lyrics on lrclib.net (free). Returns (plain, synced); either may be None.

    A candidate whose length differs by more than 8 s is ignored: its timestamps would drift.
    """
    base = "https://lrclib.net/api/"
    q = {"artist_name": artist, "track_name": title}
    if album:
        q["album_name"] = album
    if duration:
        q["duration"] = int(duration)
    cands = []
    try:
        cands.append(get_json(base + "get?" + urllib.parse.urlencode(q)))
    except Exception:
        pass
    if not any(isinstance(c, dict) and (c.get("plainLyrics") or c.get("syncedLyrics")) for c in cands):
        try:
            res = get_json(base + "search?" + urllib.parse.urlencode({"q": f"{artist} {title}"}))
            if isinstance(res, list):
                cands += res
        except Exception:
            pass
    best = None
    for c in cands:
        if not isinstance(c, dict) or not (c.get("plainLyrics") or c.get("syncedLyrics")):
            continue
        if duration and c.get("duration") and abs(c["duration"] - duration) > 8:
            continue
        if best is None or (c.get("syncedLyrics") and not best.get("syncedLyrics")):
            best = c
    if not best:
        return None, None
    synced = best.get("syncedLyrics") or None
    plain = best.get("plainLyrics") or (strip_lrc(synced) if synced else None)
    return plain, synced


def square_cover(src, dst):
    """Centre-crop an image to a square JPEG (max 1200 px). True on success."""
    r = subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), "-frames:v", "1",
         "-vf", "crop='min(iw,ih)':'min(iw,ih)',scale='min(1200,iw)':-2", "-q:v", "2", str(dst)],
        capture_output=True,
    )
    return r.returncode == 0 and dst.exists()


def write_tags(path, fmt, m, cover=None, lyrics=None):
    """m: dict with title, artist, album, year, url, track_number. cover: JPEG bytes."""
    artist = m["artist"]
    lead = artist.split(",")[0].strip()
    if fmt == "m4a":
        from mutagen.mp4 import MP4, MP4Cover
        t = MP4(path)
        t["\xa9nam"], t["\xa9ART"], t["aART"], t["\xa9alb"] = m["title"], artist, lead, m["album"]
        if m.get("year"):
            t["\xa9day"] = str(m["year"])
        if m.get("url"):
            t["\xa9cmt"] = m["url"]
        if m.get("track_number"):
            t["trkn"] = [(int(m["track_number"]), 0)]
        if cover:
            t["covr"] = [MP4Cover(cover, imageformat=MP4Cover.FORMAT_JPEG)]
        if lyrics:
            t["\xa9lyr"] = lyrics
        t.save()
    elif fmt == "mp3":
        from mutagen.id3 import APIC, COMM, ID3, TALB, TDRC, TIT2, TPE1, TPE2, TRCK, USLT, ID3NoHeaderError
        try:
            t = ID3(path)
        except ID3NoHeaderError:
            t = ID3()
        t.delall("APIC"), t.delall("USLT")
        t.add(TIT2(encoding=3, text=m["title"]))
        t.add(TPE1(encoding=3, text=artist))
        t.add(TPE2(encoding=3, text=lead))
        t.add(TALB(encoding=3, text=m["album"]))
        if m.get("year"):
            t.add(TDRC(encoding=3, text=str(m["year"])))
        if m.get("track_number"):
            t.add(TRCK(encoding=3, text=str(m["track_number"])))
        if m.get("url"):
            t.add(COMM(encoding=3, lang="eng", desc="", text=m["url"]))
        if cover:
            t.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="Cover", data=cover))
        if lyrics:
            t.add(USLT(encoding=3, lang="eng", desc="", text=lyrics))
        t.save(path, v2_version=3)
    elif fmt == "flac":
        from mutagen.flac import FLAC, Picture
        t = FLAC(path)
        t["title"], t["artist"], t["albumartist"], t["album"] = m["title"], artist, lead, m["album"]
        if m.get("year"):
            t["date"] = str(m["year"])
        if m.get("url"):
            t["comment"] = m["url"]
        if lyrics:
            t["lyrics"] = lyrics
        if cover:
            p = Picture()
            p.type, p.mime, p.data = 3, "image/jpeg", cover
            t.clear_pictures()
            t.add_picture(p)
        t.save()
