"""Terminal front end: interactive wizard, or flags for scripting."""
from __future__ import annotations

import argparse
import sys
import threading
import time
from pathlib import Path

from . import core
from .core import Options

DISCLAIMER = ("For educational purposes only. Only download content you own or have permission to copy, "
              "and respect copyright law and each service's terms.")
QUALITIES = [("best available", 0), ("2160p (4K)", 2160), ("1440p", 1440), ("1080p", 1080), ("720p", 720),
             ("480p", 480), ("360p", 360)]


def ask(prompt, default=""):
    s = input(f"{prompt}{f' [{default}]' if default != '' else ''}: ").strip()
    return s or default


def choose(prompt, options, default=1):
    """options: list of labels. Returns the 0-based index."""
    print(f"\n{prompt}")
    for i, label in enumerate(options, 1):
        print(f"  {i}) {label}{'   (default)' if i == default else ''}")
    while True:
        s = input("> ").strip()
        if not s:
            return default - 1
        if s.isdigit() and 1 <= int(s) <= len(options):
            return int(s) - 1
        print("  Please type one of the numbers above.")


def yes(prompt, default=True):
    s = input(f"{prompt} [{'Y/n' if default else 'y/N'}]: ").strip().lower()
    return default if not s else s.startswith("y")


def read_links():
    print("\nPaste playlist / album / track links (YouTube, YouTube Music, Spotify).")
    print("One per line, an empty line to finish. You can also give a text file as @links.txt")
    links = []
    while True:
        s = input("link> ").strip()
        if not s:
            if links:
                return links
            continue
        if s.startswith("@"):
            links += [l.strip() for l in Path(s[1:]).expanduser().read_text().splitlines() if l.strip() and not l.startswith("#")]
        else:
            links.append(s)


def wizard():
    print("=" * 64)
    print(" Platypod  -  your playlists, offline and beautifully tagged")
    print("=" * 64)
    print(DISCLAIMER)
    links = read_links()
    o = Options()
    o.kind = ["audio", "video"][choose("What do you want?", ["Audio  (music files with cover art, tags and lyrics)",
                                                              "Video  (with cover and subtitles)"])]
    if o.kind == "audio":
        i = choose("Audio format?", ["m4a  (AAC: made for iPhone / Apple Music)",
                                     "mp3  (works everywhere)", "flac (lossless container; source is still YouTube's quality)"])
        o.audio_fmt = core.AUDIO_FORMATS[i]
        print("\nAudio is always saved at the best quality YouTube has (MP3 320 kbps, M4A 256 kbps).")
        o.lrc = yes("\nAlso save time-synced lyrics as .lrc files? (lyrics, cover and tags are always embedded)", True)
    else:
        o.video_fmt = core.VIDEO_FORMATS[choose("Video format?", ["mp4  (plays on iPhone / everything)", "mkv  (any codec)", "webm"])]
        o.quality = QUALITIES[choose("Quality (maximum height)?", [q for q, _ in QUALITIES], 4)][1]
    done_word = "downloaded" if o.kind == "audio" else "saved"
    o.mode = ["new", "all"][choose(f"Some of these may already be {done_word}. What now?",
                                     ["Only download new ones (uses the log, never repeats)", "Download everything again"])]
    o.out_dir = ask("\nOutput folder", str(o.folder()))
    n = ask("How many tracks per link? (number, or Enter for all)", "")
    o.limit = int(n) if n.isdigit() else 0
    o.jobs = int(ask("Parallel downloads (more = faster, too many can get throttled)", "6") or 6)
    o.cookies_from_browser = ask("Browser to borrow login cookies from for private/age-gated items (safari/chrome/firefox, Enter = none)", "")
    return links, o


def make_emitter(quiet=False):
    state = {"stats": {}}

    def emit(ev):
        t = ev["type"]
        if t == "resolving":
            print(f"\nReading {ev['url']} ...", flush=True)
        elif t == "info":
            print(f"  {ev['msg']}")
        elif t == "plan":
            print(f"  {ev['title']}: {ev['listed']} tracks, {ev['skipped']} already done, {ev['total']} to download", flush=True)
        elif t == "item":
            icon = {"ok": "✓", "dup": "=", "fail": "✗"}.get(ev["status"], "?")
            print(f"  [{ev['n']}/{ev['of']}] {icon} {ev['name']}  ({ev['info']})" if ev["info"] else f"  [{ev['n']}/{ev['of']}] {icon} {ev['name']}", flush=True)
        elif t == "error":
            print(f"  ✗ {ev['url']}: {ev['msg']}")
        elif t == "done":
            print(f"\nDone: {ev['ok']} downloaded, {ev['skipped']} skipped, {ev['failed']} failed"
                  f"\nFolder: {ev['folder']}\nLog:    {ev['log']}")
            if ev["failed"]:
                print("Failed items are logged; run again to retry them (permanently removed videos will keep failing).")
    return emit


def offer_transfer(o, since):
    """If a phone is plugged in, offer to send what was just saved."""
    from . import transfer
    t = transfer.targets()
    files = [f for f in transfer.media_files(o.folder(), transfer.ANDROID_EXT) if f.stat().st_mtime >= since]
    options = ([("apple", "Apple Music (" + ", ".join(p["name"] for p in t["iphones"]) + ")", "")] if t["iphones"] else []) + [("android", d["name"], d["id"]) for d in t["android"]["devices"]]
    if not files or not options or not sys.stdin.isatty():
        return
    for target, name, dev in options:
        if not yes(f"\nSend {len(files)} new file(s) to {name}?", True):
            continue
        x = transfer.Transfer()
        x.start(target, files, dev)
        last = None
        while x.status()["state"] in ("running", "waiting"):
            s = x.status()
            line = f"  {s['done']}/{s['total']} {s['msg']}"
            if line != last:
                print(line); last = line
            time.sleep(1)
        print(" ", x.status()["msg"])


def main(argv):
    p = argparse.ArgumentParser(prog="platypod", description=f"Playlist downloader. {DISCLAIMER}")
    p.add_argument("links", nargs="*", help="links; with none, an interactive wizard starts")
    p.add_argument("--video", action="store_true", help="download video instead of audio")
    p.add_argument("-f", "--format", help="audio: m4a|mp3|flac   video: mp4|mkv|webm")
    p.add_argument("-q", "--quality", type=int, default=0, help="video max height, e.g. 1080 (default best)")
    p.add_argument("-o", "--out", default="", help="output folder (default ./music or ./videos)")
    p.add_argument("-j", "--jobs", type=int, default=6, help="parallel downloads (default 6)")
    p.add_argument("-n", "--limit", type=int, default=0, help="first N tracks of each link")
    p.add_argument("--all", action="store_true", help="download everything again instead of only new items")
    p.add_argument("--no-lrc", action="store_true", help="do not save .lrc synced-lyrics files")
    p.add_argument("--cookies-from-browser", default="", metavar="BROWSER")
    p.add_argument("--sub-langs", default="en,en-orig", help="comma list, or all")
    a = p.parse_args(argv)

    try:
        core.check_ffmpeg()
        if a.links:
            links = a.links
            o = Options(kind="video" if a.video else "audio", quality=a.quality, out_dir=a.out,
                        jobs=a.jobs, mode="all" if a.all else "new", lrc=not a.no_lrc, limit=a.limit,
                        cookies_from_browser=a.cookies_from_browser, sub_langs=a.sub_langs)
            if a.format:
                if a.video:
                    o.video_fmt = a.format
                else:
                    o.audio_fmt = a.format
            if o.audio_fmt not in core.AUDIO_FORMATS or o.video_fmt not in core.VIDEO_FORMATS:
                p.error("unsupported --format")
            print(DISCLAIMER)
        else:
            links, o = wizard()
        cancel = threading.Event()
        t0 = time.time()
        try:
            core.run(links, o, make_emitter(), cancel)
            offer_transfer(o, t0)
        except KeyboardInterrupt:
            cancel.set()
            print("\nStopped. Run again to continue: finished tracks are in the log and will be skipped.")
            return 130
    except (RuntimeError, ValueError) as e:
        print(f"Error: {e}")
        return 1
    except (EOFError, KeyboardInterrupt):
        print()
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
