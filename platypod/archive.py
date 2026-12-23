"""Download log. One JSON object per line in <folder>/download-log.jsonl.

A track whose key (e.g. "youtube:dQw4w9WgXcQ" or "spotify:<id>") has an "ok" line is never
downloaded again in "new only" mode. Failures are logged too, but retried next run.
"""
from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path


class Archive:
    def __init__(self, folder):
        self.dir = Path(folder)
        self.path = self.dir / "download-log.jsonl"
        self.lock = threading.Lock()
        self.done = {}
        if self.path.exists():
            for line in self.path.read_text(encoding="utf-8", errors="ignore").splitlines():
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if r.get("status") == "ok":
                    self.done[r["key"]] = r

    def has(self, key):
        return key in self.done

    def record(self, key, status, **info):
        r = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "key": key, "status": status, **info}
        with self.lock:
            self.dir.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
            if status == "ok":
                self.done[key] = r


def migrate_legacy(folder, arch):
    """First run in a folder: import ids from the old .archive.txt and from tags of existing .m4a files."""
    if arch.path.exists():
        return 0
    folder = Path(folder)
    found = {}
    old = folder / ".archive.txt"
    if old.exists():
        for vid in old.read_text().split():
            found[vid] = ""
    try:
        from mutagen.mp4 import MP4
        for f in folder.glob("*.m4a"):
            try:
                for c in MP4(f).tags.get("\xa9cmt", []):
                    m = re.search(r"v=([\w-]{11})", c)
                    if m:
                        found[m.group(1)] = f.name
            except Exception:
                pass
    except ImportError:
        pass
    for vid, name in found.items():
        arch.record(f"youtube:{vid}", "ok", file=name, note="imported from existing files")
    return len(found)
