"""`python -m platypod lrc [folder]`: add .lrc (and missing embedded lyrics) to songs you already downloaded."""
from __future__ import annotations

import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from mutagen.mp4 import MP4

from . import tags
from .core import Options


def main(argv):
    folder = Path(argv[0]).expanduser() if argv else Options().folder()
    files = sorted(p for p in folder.glob("*.m4a") if not p.with_suffix(".lrc").exists())
    print(f"{len(files)} songs in {folder} without a .lrc file", flush=True)
    lock, n = threading.Lock(), {"lrc": 0, "lyrics": 0, "none": 0, "done": 0}

    def one(p):
        try:
            t = MP4(p)
            g = lambda k: (t.tags.get(k) or [""])[0]
            plain, synced = tags.fetch_lyrics(g("\xa9ART").split(",")[0], g("\xa9nam"), "", t.info.length)
            if synced:
                p.with_suffix(".lrc").write_text(synced, encoding="utf-8")
            if plain and not t.tags.get("\xa9lyr"):
                t.tags["\xa9lyr"] = plain
                t.save()
            with lock:
                n["lrc"] += bool(synced)
                n["lyrics"] += bool(plain)
                n["none"] += not (plain or synced)
        except Exception:
            with lock:
                n["none"] += 1
        with lock:
            n["done"] += 1
            if n["done"] % 100 == 0:
                print(f"  {n['done']}/{len(files)}  ({n['lrc']} .lrc so far)", flush=True)

    with ThreadPoolExecutor(4) as ex:
        list(ex.map(one, files))
    print(f"Done: {n['lrc']} .lrc files written, {n['none']} songs with no lyrics found.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
