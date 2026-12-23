"""Graphical front end: a small local web app (stdlib only), shown in a native window when
`pywebview` is installed, otherwise in your browser. With --lan it can also be opened from a phone
on the same Wi-Fi.

Security: every API call needs a random token (printed in the URL), the Host header must match, and
the server only listens on this computer unless --lan is given. That stops other websites from
driving it.
"""
from __future__ import annotations

import json
import os
import platform
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import core, engine, listen, sources, tools, transfer
from .archive import Archive
from .cli import DISCLAIMER
from .core import Options

WEB = Path(__file__).parent / "web"


class Job:
    def __init__(self):
        self.lock = threading.Lock()
        self.cancel = threading.Event()
        self.thread = None
        self.reset()

    def reset(self):
        self.state, self.events = "idle", []
        self.total = self.done = self.ok = self.skipped = self.failed = 0
        self.active, self.summary = {}, None
        self.out, self.saved = None, []

    def running(self):
        return self.thread is not None and self.thread.is_alive()

    def start(self, urls, o):
        with self.lock:
            if self.running():
                raise RuntimeError("a download is already running")
            self.reset()
            self.cancel = threading.Event()
            self.state = "running"
            self.out = Path(o.folder())
            self.thread = threading.Thread(target=self._run, args=(urls, o), daemon=True)
            self.thread.start()

    def _run(self, urls, o):
        try:
            core.run(urls, o, self.on_event, self.cancel)
            self.state = "stopped" if self.cancel.is_set() else "finished"
        except Exception as e:  # noqa: BLE001
            self.on_event({"type": "error", "url": "", "msg": str(e)})
            self.state = "error"

    def on_event(self, ev):
        with self.lock:
            t = ev["type"]
            if t == "plan":
                self.total += ev["total"]
                self.skipped += ev["skipped"]
            elif t == "begin":
                self.active[ev["key"]] = ev["name"]
            elif t == "item":
                self.done += 1
                self.active.pop(ev["key"], None)
                if ev["status"] == "ok":
                    self.ok += 1
                    self.saved.append(ev["name"])
                elif ev["status"] in ("dup", "cancelled"):
                    self.skipped += 1
                else:
                    self.failed += 1
            elif t == "done":
                self.summary = ev
            if t != "begin":
                self.events.append(ev)
                del self.events[:-1500]

    def status(self, since=0):
        with self.lock:
            return {"state": self.state, "total": self.total, "done": self.done, "ok": self.ok,
                    "skipped": self.skipped, "failed": self.failed, "active": list(self.active.values())[:12],
                    "summary": self.summary, "next": len(self.events), "events": self.events[since:]}


def options_from(d):
    o = Options()
    o.kind = "video" if d.get("kind") == "video" else "audio"
    o.audio_fmt = d.get("audio_fmt") if d.get("audio_fmt") in core.AUDIO_FORMATS else "m4a"
    o.video_fmt = d.get("video_fmt") if d.get("video_fmt") in core.VIDEO_FORMATS else "mp4"
    o.quality = int(d.get("quality") or 0)
    o.out_dir = str(d.get("out_dir") or "").strip()
    o.jobs = max(1, min(16, int(d.get("jobs") or 6)))
    o.mode = "all" if d.get("mode") == "all" else "new"
    o.lrc = bool(d.get("lrc", True))
    o.limit = max(0, int(d.get("limit") or 0))
    c = str(d.get("cookies_from_browser") or "")
    o.cookies_from_browser = c if c in ("", "safari", "chrome", "firefox", "edge", "brave") else ""
    return o


def reveal(path):
    path = str(Path(path).expanduser())
    Path(path).mkdir(parents=True, exist_ok=True)
    sysname = platform.system()
    if sysname == "Darwin":
        subprocess.Popen(["open", path])
    elif sysname == "Windows":
        os.startfile(path)  # type: ignore[attr-defined]
    else:
        subprocess.Popen(["xdg-open", path])


LINKS = re.compile(r"https?://(?:[\w-]+\.)*(?:youtube\.com|youtu\.be|spotify\.com|spotify\.link)/[^\s\"'<>]+|spotify:(?:playlist|album|track):\w+", re.I)


def clipboard_links():
    """YouTube / Spotify links currently on the clipboard. Only links are returned, never other clipboard text."""
    sysname = platform.system()
    cmd = (["pbpaste"] if sysname == "Darwin" else
           ["powershell", "-NoProfile", "-Command", "Get-Clipboard -Raw"] if sysname == "Windows" else
           ["xclip", "-selection", "clipboard", "-o"])
    try:
        text = subprocess.run(cmd, capture_output=True, text=True, timeout=3).stdout[:200_000]
    except (OSError, subprocess.SubprocessError):
        return []
    return list(dict.fromkeys(LINKS.findall(text)))[:500]


def pick_folder(start=""):
    """Open the OS folder chooser on this computer; returns the chosen path or None if cancelled."""
    sysname = platform.system()
    start = str(Path(start).expanduser())
    if sysname == "Darwin":
        loc = ' default location POSIX file "%s"' % start.replace("\\", "\\\\").replace('"', '\\"') if Path(start).is_dir() else ""
        cmd = ["osascript", "-e", f'POSIX path of (choose folder with prompt "Save to folder"{loc})']
    elif sysname == "Windows":
        cmd = ["powershell", "-NoProfile", "-Command", "Add-Type -AssemblyName System.Windows.Forms; "
               "$d = New-Object System.Windows.Forms.FolderBrowserDialog; if ($d.ShowDialog() -eq 'OK') { $d.SelectedPath }"]
    else:
        cmd = ["zenity", "--file-selection", "--directory"]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True).stdout.strip()
    except FileNotFoundError:
        raise RuntimeError("no folder chooser on this system: type the path instead")
    return (out.rstrip("/") or "/") if out else None


xfer = transfer.Transfer()
MEDIA = {".m4a", ".mp3", ".flac", ".mp4", ".mkv", ".webm"}


def library(folder):
    """How much is already in the folder: song count and size."""
    p = Path(folder).expanduser() if folder else None
    if not p or not p.is_dir():
        return {"count": 0, "bytes": 0}
    files = [f for f in p.iterdir() if f.is_file() and f.suffix.lower() in MEDIA and not f.name.startswith(".")]
    return {"count": len(files), "bytes": sum(f.stat().st_size for f in files)}


def preview(body):
    """For each link: how many tracks, and how many the log says are already saved."""
    o = options_from(body.get("options", {}))
    arch = Archive(o.folder()) if o.folder().is_dir() else None
    res = []
    for url in [u for u in body.get("urls", []) if isinstance(u, str)][:6]:
        try:
            pl = sources.resolve(url, o.cookies_from_browser)
            items = pl.items[: o.limit] if o.limit else pl.items
            keys = list(dict.fromkeys(i.key for i in items))
            have = sum(1 for k in keys if arch and arch.has(k)) if o.mode == "new" else 0
            res.append({"url": url, "title": pl.title, "total": len(keys), "have": have})
        except Exception as e:  # noqa: BLE001
            res.append({"url": url, "error": str(e)[:160]})
    return {"links": res}


def reveal_file(name):
    """Show one saved file in Finder / Explorer. Only names saved by the last run are accepted."""
    job = JOB[0]
    if name not in job.saved or not job.out:
        return {"error": "Unknown file"}
    f = job.out / name
    sysname = platform.system()
    if sysname == "Darwin":
        subprocess.Popen(["open", "-R", str(f)])
    elif sysname == "Windows":
        subprocess.Popen(["explorer", "/select,", str(f)])
    else:
        subprocess.Popen(["xdg-open", str(job.out)])
    return {"ok": True}


def start_transfer(body):
    """Files are the ones saved by the last run, or everything in the chosen folder. Never a path from the browser."""
    job = JOB[0]
    if body.get("scope") == "last" and job.saved and job.out:
        files = [job.out / n for n in job.saved]
        files += [f.with_suffix(".lrc") for f in files if f.with_suffix(".lrc").exists()]
    else:
        folder = Path(body.get("folder") or ".").expanduser()
        files = transfer.media_files(folder, transfer.ANDROID_EXT) if folder.is_dir() else []
    files = [f for f in files if f.exists()]
    if not files:
        return {"error": "No files to send yet. Download something first."}
    xfer.start("apple" if body.get("target") == "apple" else "android", files, body.get("device") or "")
    return {"ok": True, "count": len(files)}


JOB = [None]


def make_handler(job, token, lan, port):
    JOB[0] = job
    html = (WEB / "index.html").read_text(encoding="utf-8")
    listen_html = (WEB / "listen.html").read_text(encoding="utf-8")

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def host_ok(self):
            if lan:
                return True
            return (self.headers.get("Host") or "") in (f"127.0.0.1:{port}", f"localhost:{port}")

        def send(self, code, body, ctype="application/json", cookie=None):
            data = body if isinstance(body, bytes) else body.encode()
            self.send_response(code)
            if cookie:
                self.send_header("Set-Cookie", cookie)
            self.send_header("Content-Type", ctype + "; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(data)

        def authed(self):
            # <audio> and <img> cannot send headers, so GET media addresses carry the token in the query
            tok = self.headers.get("X-Token") or parse_qs(urlparse(self.path).query).get("t", [""])[0]
            return self.host_ok() and secrets.compare_digest(tok, token)

        def file_response(self, f, ctype):
            size = f.stat().st_size
            start, end = 0, size - 1
            m = re.match(r"bytes=(\d*)-(\d*)", self.headers.get("Range", ""))
            if m and (m.group(1) or m.group(2)):
                if m.group(1):
                    start = int(m.group(1))
                    end = min(int(m.group(2)), size - 1) if m.group(2) else end
                else:
                    start = max(0, size - int(m.group(2)))
            if start > end or start >= size:
                self.send_response(416); self.send_header("Content-Range", f"bytes */{size}"); self.end_headers(); return
            self.send_response(206 if m else 200)
            self.send_header("Content-Type", ctype); self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(end - start + 1))
            if m:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.end_headers()
            try:
                with open(f, "rb") as fh:
                    fh.seek(start)
                    left = end - start + 1
                    while left > 0:
                        chunk = fh.read(min(65536, left))
                        if not chunk:
                            break
                        self.wfile.write(chunk); left -= len(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def stream_response(self, key):
            c = listen.cached(key)
            if c:
                return self.file_response(c[0], listen._MIME.get(c[0].suffix, "audio/mp4"))
            try:
                up, mime = listen.open_stream(key, self.headers.get("Range"))
            except Exception as e:  # noqa: BLE001
                return self.send(502, json.dumps({"error": str(e)[:200]}))
            self.send_response(up.status)
            self.send_header("Content-Type", mime); self.send_header("Accept-Ranges", "bytes")
            for h in ("Content-Length", "Content-Range"):
                if up.headers.get(h):
                    self.send_header(h, up.headers[h])
            self.end_headers()
            try:
                while chunk := up.read(65536):
                    self.wfile.write(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass
            finally:
                up.close()

        def do_GET(self):
            u = urlparse(self.path)
            if not self.host_ok():
                return self.send(403, "bad host", "text/plain")
            if u.path.startswith("/fonts/") or re.fullmatch(r"/logo(-\w+)?\.png", u.path):
                f = WEB / "fonts" / Path(u.path).name if u.path.startswith("/fonts/") else WEB / Path(u.path).name
                if f.suffix in (".woff2", ".png") and f.is_file():
                    data = f.read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", "font/woff2" if f.suffix == ".woff2" else "image/png")
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header("Cache-Control", "max-age=86400")
                    self.end_headers()
                    return self.wfile.write(data)
                return self.send(404, "not found", "text/plain")
            if u.path in ("/", "/listen"):
                page = html if u.path == "/" else listen_html
                # On this computer the page carries its own token (the Host check and X-Frame-Options stop other sites reading or framing it).
                # On the network (--lan) the token comes in the link once; that device is then remembered with a cookie, so the plain address works afterwards.
                # The cookie only opens these two pages. Every API call and media address still needs the token itself.
                if not lan:
                    return self.send(200, page.replace("__TOKEN__", token), "text/html")
                ck = re.search(r"(?:^|;\s*)pt=([^;]+)", self.headers.get("Cookie", ""))
                tq = parse_qs(u.query).get("t", [""])[0]
                if secrets.compare_digest(tq, token) or (ck and secrets.compare_digest(ck.group(1), token)):
                    return self.send(200, page.replace("__TOKEN__", token), "text/html",
                                     cookie=f"pt={token}; Max-Age=31536000; Path=/; HttpOnly; SameSite=Strict")
                return self.send(200, "<!doctype html><meta name=viewport content='width=device-width'><title>Platypod</title>"
                                 "<body style='font:18px system-ui;margin:2rem'><h1>Platypod</h1>"
                                 "<p>This device is not set up yet. On the computer running Platypod, scan the QR code (or open the link it printed) with this device once. After that this plain address works.</p>", "text/html")
            if not self.authed():
                return self.send(403, '{"error":"forbidden"}')
            if u.path == "/api/status":
                since = int(parse_qs(u.query).get("since", ["0"])[0] or 0)
                return self.send(200, json.dumps(job.status(since)))
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            try:
                if u.path == "/media":
                    f = listen.safe_file(q.get("folder", ""), q.get("name", ""))
                    return self.file_response(f, listen.AUDIO[f.suffix.lower()])
                if u.path == "/stream":
                    return self.stream_response(q.get("key", ""))
                if u.path == "/api/cover":
                    c = listen.cover(listen.safe_file(q.get("folder", ""), q.get("name", "")))
                    if not c:
                        return self.send(404, "", "text/plain")
                    self.send_response(200); self.send_header("Content-Type", c[1]); self.send_header("Content-Length", str(len(c[0])))
                    self.send_header("Cache-Control", "max-age=3600"); self.end_headers()
                    return self.wfile.write(c[0])
                if u.path == "/api/listen/cached":
                    return self.send(200, json.dumps({"items": listen.cached_list(), "busy": listen._feat_busy.is_set() or bool(listen._caching), "featured": bool(listen.featured_url())}))
                if u.path == "/api/listen/cachelyrics":
                    return self.send(200, json.dumps(listen.cache_extra(q.get("key", ""), "lyrics")))
                if u.path == "/api/listen/cachecover":
                    data = listen.cache_extra(q.get("key", ""), "cover")
                    self.send_response(200); self.send_header("Content-Type", "image/jpeg"); self.send_header("Content-Length", str(len(data)))
                    self.send_header("Cache-Control", "max-age=3600"); self.end_headers()
                    return self.wfile.write(data)
                if u.path == "/api/listen/img":
                    data, mime = listen.fetch_image(q.get("url", ""))
                    self.send_response(200); self.send_header("Content-Type", mime); self.send_header("Content-Length", str(len(data)))
                    self.send_header("Cache-Control", "max-age=86400"); self.end_headers()
                    return self.wfile.write(data)
                if u.path == "/api/tracks":
                    return self.send(200, json.dumps({"tracks": listen.tracks(q.get("folder", ""))}))
                if u.path == "/api/lyrics":
                    return self.send(200, json.dumps(listen.lyrics_local(listen.safe_file(q.get("folder", ""), q.get("name", "")))))
                if u.path == "/api/listen/lyrics":
                    return self.send(200, json.dumps(listen.lyrics_lookup(q.get("artist", ""), q.get("title", ""), float(q.get("duration") or 0))))
                if u.path == "/api/listen/search":
                    return self.send(200, json.dumps({"items": listen.search(q.get("q", "")[:120])}))
            except FileNotFoundError:
                return self.send(404, '{"error":"not found"}')
            except Exception as e:  # noqa: BLE001
                return self.send(400, json.dumps({"error": str(e)[:200]}))
            if u.path == "/api/engine":
                return self.send(200, json.dumps({"version": engine.current(), "latest": engine.latest()}))
            if u.path == "/api/library":
                return self.send(200, json.dumps(library(parse_qs(u.query).get("folder", [""])[0])))
            if u.path == "/api/transfer/targets":
                return self.send(200, json.dumps(transfer.targets()))
            if u.path == "/api/transfer/status":
                return self.send(200, json.dumps(xfer.status()))
            if u.path == "/api/clipboard":  # never expose the host's clipboard to other devices on the network
                return self.send(200, json.dumps({"links": [] if lan else clipboard_links()}))
            if u.path == "/api/defaults":
                return self.send(200, json.dumps({"audio": str(Options(kind="audio").folder()),
                                                  "video": str(Options(kind="video").folder()),
                                                  "disclaimer": DISCLAIMER, "ffmpeg": bool(tools.ffmpeg_path())}))
            self.send(404, "{}")

        def do_POST(self):
            if not self.authed():
                return self.send(403, '{"error":"forbidden"}')
            try:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                if self.path == "/api/start":
                    urls = [l.strip() for l in body.get("urls", []) if l.strip()]
                    if not urls:
                        return self.send(400, '{"error":"add at least one link"}')
                    job.start(urls, options_from(body.get("options", {})))
                    return self.send(200, '{"ok":true}')
                if self.path == "/api/transfer":
                    return self.send(200, json.dumps(start_transfer(body)))
                if self.path == "/api/listen/refresh":
                    return self.send(200, json.dumps({"started": listen.refresh_featured(bool(body.get("force")))}))
                if self.path == "/api/listen/cache":
                    listen.cache_song(str(body.get("key", "")))
                    return self.send(200, '{"ok":true}')
                if self.path == "/api/listen/queue":
                    return self.send(200, json.dumps({"items": listen.queue([x for x in body.get("urls", []) if isinstance(x, str)])}))
                if self.path == "/api/engine/update":
                    return self.send(200, json.dumps({"version": engine.update(), "restart": True}))
                if self.path == "/api/preview":
                    return self.send(200, json.dumps(preview(body)))
                if self.path == "/api/reveal-file":
                    return self.send(200, json.dumps(reveal_file(body.get("name") or "")))
                if self.path == "/api/transfer/setup-android":
                    return self.send(200, json.dumps({"adb": bool(tools.install_adb())}))
                if self.path == "/api/transfer/cancel":
                    xfer.cancel.set()
                    return self.send(200, '{"ok":true}')
                if self.path == "/api/cancel":
                    job.cancel.set()
                    return self.send(200, '{"ok":true}')
                if self.path == "/api/pick-folder":
                    return self.send(200, json.dumps({"path": pick_folder(body.get("path") or "")}))
                if self.path == "/api/reveal":
                    reveal(body.get("path") or ".")
                    return self.send(200, '{"ok":true}')
            except Exception as e:  # noqa: BLE001
                return self.send(400, json.dumps({"error": str(e)}))
            self.send(404, "{}")

    return H


def lan_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def main(argv):
    import argparse
    p = argparse.ArgumentParser(prog="platypod gui")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--lan", action="store_true", help="also reachable from your phone on the same Wi-Fi (trusted networks only)")
    p.add_argument("--no-open", action="store_true", help="do not open a window / browser")
    a = p.parse_args(argv)
    token, job = secrets.token_urlsafe(24), Job()
    if a.lan:   # a fixed link on the network, so a bookmark or home-screen icon on the phone keeps working after a restart
        tf = Path.home() / ".platypod" / "lan-token"
        try:
            token = tf.read_text().strip() or token
        except OSError:
            pass
        if token != (tf.read_text().strip() if tf.exists() else ""):
            tf.parent.mkdir(parents=True, exist_ok=True)
            tf.write_text(token)
            tf.chmod(0o600)
    server = ThreadingHTTPServer(("0.0.0.0" if a.lan else "127.0.0.1", a.port), None)
    server.RequestHandlerClass = make_handler(job, token, a.lan, server.server_address[1])
    port = server.server_address[1]
    url = f"http://127.0.0.1:{port}/?t={token}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print(f"platypod GUI running.\n  This computer: http://127.0.0.1:{port}/")
    if a.lan:
        print(f"  Phone (same Wi-Fi): http://{lan_ip()}:{port}/?t={token}\n  Anyone with that link can control downloads on this computer.")
    print("Press Ctrl+C here to quit.")
    if not a.no_open:
        try:
            import webview  # pip install pywebview  -> real native window
            webview.create_window("Platypod", url, width=980, height=860)
            webview.start()
            return 0
        except ImportError:
            webbrowser.open(url)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        job.cancel.set()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
