"""Turn a link into a list of Items.

* YouTube and YouTube Music: handled by yt-dlp.
* Spotify: audio is DRM-protected, so only the track list (title, artist,
  album, cover) is read, and each track is matched to the same song on YouTube and downloaded
  from there.
Everything else is rejected.
"""
from __future__ import annotations

import base64
import os
import re
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

import yt_dlp

from .tags import get_json


@dataclass
class Item:
    key: str
    url: str = ""
    title: str = ""
    artist: str = ""
    album: str = ""
    year: str | None = None
    duration: float = 0
    cover_url: str = ""
    needs_match: bool = False  # Spotify: find the song on YouTube first


@dataclass
class Playlist:
    title: str
    items: list = field(default_factory=list)


SPOTIFY = re.compile(r"(?:open\.spotify\.com/(?:intl-[a-z]+/)?|spotify:)(playlist|album|track)[/:]([A-Za-z0-9]+)")
YOUTUBE = re.compile(r"^https?://([\w-]+\.)*(youtube\.com|youtu\.be)/", re.I)


def expand(url):
    """Follow Spotify short links (spotify.link)."""
    if re.search(r"://(spotify\.link|spoti\.fi)/", url):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            return urllib.request.urlopen(req, timeout=12).geturl()
        except Exception:
            pass
    return url


def resolve(url, cookies_from_browser=""):
    url = expand(url.strip())
    if m := SPOTIFY.search(url):
        return spotify(m.group(1), m.group(2))
    if not YOUTUBE.match(url):
        raise ValueError("Only YouTube, YouTube Music and Spotify links are supported.")
    return generic(url, cookies_from_browser)


# ---------------------------------------------------------------- yt-dlp sites
def _flatten(entries):
    for e in entries or []:
        if not e:
            continue
        if e.get("entries"):
            yield from _flatten(e["entries"])
        else:
            yield e


def generic(url, cookies_from_browser=""):
    opts = {"extract_flat": "in_playlist", "quiet": True, "no_warnings": True, "noprogress": True}
    if cookies_from_browser:
        opts["cookiesfrombrowser"] = (cookies_from_browser,)
    with yt_dlp.YoutubeDL(opts) as y:
        info = y.extract_info(url, download=False)
    top = (info.get("extractor_key") or "generic").lower()
    entries = list(_flatten(info.get("entries"))) if info.get("entries") else [info]
    items = []
    for e in entries:
        if not e.get("id"):
            continue
        ie = (e.get("ie_key") or e.get("extractor_key") or top).lower()
        if ie.startswith("youtube"):
            ie = "youtube"
        u = e.get("url") or e.get("webpage_url") or ""
        if ie == "youtube" and not u.startswith("http"):
            u = f"https://www.youtube.com/watch?v={e['id']}"
        items.append(Item(key=f"{ie}:{e['id']}", url=u, title=e.get("title") or ""))
    return Playlist(info.get("title") or "Playlist", items)


# ---------------------------------------------------------------- Spotify
def _artists_text(s):
    return re.sub(r"\s+", " ", (s or "").replace("\xa0", " ")).strip()


def _best_image(sources):
    sources = [s for s in (sources or []) if s.get("url")]
    return max(sources, key=lambda s: s.get("width") or 0)["url"] if sources else ""


def spotify(kind, sid):
    tok = _spotify_token()
    return _spotify_api(kind, sid, tok) if tok else _spotify_embed(kind, sid)


def _spotify_embed(kind, sid):
    """No API key needed, but Spotify's embed page lists at most ~100 tracks."""
    import json
    req = urllib.request.Request(f"https://open.spotify.com/embed/{kind}/{sid}", headers={"User-Agent": "Mozilla/5.0"})
    html = urllib.request.urlopen(req, timeout=15).read().decode("utf-8", "ignore")
    m = re.search(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', html, re.S)
    if not m:
        raise ValueError("Could not read this Spotify link (is the playlist public?)")
    ent = json.loads(m.group(1))["props"]["pageProps"]["state"]["data"]["entity"]
    cover = _best_image((ent.get("coverArt") or {}).get("sources"))
    rd = ent.get("releaseDate")
    year = (rd.get("isoString") if isinstance(rd, dict) else rd or "")[:4] or None
    tracks = ent.get("trackList")
    if tracks is None:  # single track
        artists = _artists_text(ent.get("subtitle")) or ", ".join(a["name"] for a in ent.get("artists", []))
        tracks = [{"uri": ent.get("uri", f"spotify:track:{sid}"), "title": ent.get("title") or ent.get("name"),
                   "subtitle": artists, "duration": ent.get("duration", 0)}]
    items = []
    for t in tracks:
        tid = (t.get("uri") or "").split(":")[-1]
        if not tid or not t.get("title"):
            continue
        items.append(Item(key=f"spotify:{tid}", title=t["title"], artist=_artists_text(t.get("subtitle")),
                          album=ent.get("name", "") if kind == "album" else "", year=year if kind != "playlist" else None,
                          duration=(t.get("duration") or 0) / 1000, cover_url=cover if kind != "playlist" else "",
                          needs_match=True))
    return Playlist(ent.get("name") or ent.get("title") or "Spotify", items)


def _spotify_token():
    cid, sec = os.environ.get("SPOTIFY_CLIENT_ID"), os.environ.get("SPOTIFY_CLIENT_SECRET")
    if not (cid and sec):
        return None
    auth = base64.b64encode(f"{cid}:{sec}".encode()).decode()
    d = get_json("https://accounts.spotify.com/api/token", data=b"grant_type=client_credentials",
                 headers={"Authorization": f"Basic {auth}", "Content-Type": "application/x-www-form-urlencoded"})
    return d["access_token"]


def _spotify_api(kind, sid, tok):
    """Full track lists. Needs a free Spotify developer app: SPOTIFY_CLIENT_ID / SPOTIFY_CLIENT_SECRET."""
    hdr = {"Authorization": f"Bearer {tok}"}

    def item(t, album=None):
        a = t.get("album") or album or {}
        return Item(key=f"spotify:{t['id']}", title=t["name"], artist=", ".join(x["name"] for x in t["artists"]),
                    album=a.get("name", ""), year=(a.get("release_date") or "")[:4] or None,
                    duration=(t.get("duration_ms") or 0) / 1000, cover_url=_best_image(a.get("images")), needs_match=True)

    if kind == "track":
        t = get_json(f"https://api.spotify.com/v1/tracks/{sid}", headers=hdr)
        return Playlist(t["name"], [item(t)])
    if kind == "album":
        a = get_json(f"https://api.spotify.com/v1/albums/{sid}", headers=hdr)
        page, items = a["tracks"], []
        while page:
            items += [item(t, a) for t in page["items"] if t.get("id")]
            page = get_json(page["next"], headers=hdr) if page.get("next") else None
        return Playlist(a["name"], items)
    p = get_json(f"https://api.spotify.com/v1/playlists/{sid}?fields=name", headers=hdr)
    url, items = f"https://api.spotify.com/v1/playlists/{sid}/tracks?limit=100", []
    while url:
        page = get_json(url, headers=hdr)
        items += [item(i["track"]) for i in page["items"] if i.get("track") and i["track"].get("id")]
        url = page.get("next")
    return Playlist(p["name"], items)


# ---------------------------------------------------------------- matching
BAD = re.compile(r"\b(live|cover|remix|karaoke|instrumental|sped up|slowed|reverb|nightcore|8d)\b", re.I)


def match_youtube(it, cookies_from_browser=""):
    """Find the best YouTube video for a Spotify track: similar length, 'Topic' channel, no remix/live."""
    opts = {"extract_flat": True, "quiet": True, "no_warnings": True}
    if cookies_from_browser:
        opts["cookiesfrombrowser"] = (cookies_from_browser,)
    with yt_dlp.YoutubeDL(opts) as y:
        res = y.extract_info(f"ytsearch6:{it.artist} - {it.title}", download=False)
    want = set(re.findall(r"\w+", it.title.lower()))
    best, best_score = None, -99
    for e in res.get("entries") or []:
        if not e or not e.get("id"):
            continue
        s, title = 0, (e.get("title") or "")
        chan = e.get("channel") or e.get("uploader") or ""
        if it.duration and e.get("duration"):
            d = abs(e["duration"] - it.duration)
            s += 3 if d <= 4 else 1 if d <= 8 else -3 if d > 20 else 0
        if chan.endswith("- Topic"):
            s += 2
        if it.artist.split(",")[0].lower() in (title + " " + chan).lower():
            s += 1
        if BAD.search(title) and not BAD.search(it.title):
            s -= 2
        s += len(want & set(re.findall(r"\w+", title.lower()))) / max(len(want), 1)
        if s > best_score:
            best, best_score = e, s
    if not best:
        raise RuntimeError("no YouTube match found")
    return f"https://www.youtube.com/watch?v={best['id']}"
