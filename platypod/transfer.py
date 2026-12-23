"""Send finished files to a device.

- Apple Music: macOS adds them to the Music app (AppleScript). Windows adds them to iTunes (COM).
  From there an iPhone gets them over the cable (Finder / Apple Devices / iTunes sync) or over Wi-Fi with Sync Library.
- Android: USB, through adb (needs USB debugging on). Files land in Music/Platypod or Movies/Platypod.
Nothing here accepts a path from the browser: files come from the last run or from the chosen download folder.
"""
import json
import os
import platform
import re
import shlex
import shutil
import subprocess
import tempfile
import threading
import time

from . import tools
from pathlib import Path

SYS = platform.system()
APPLE_EXT = {".m4a", ".mp3", ".mp4"}   # the Music app cannot import FLAC, MKV or WebM
ANDROID_EXT = {".m4a", ".mp3", ".flac", ".mp4", ".mkv", ".webm", ".lrc"}
ITUNES = [r"C:\Program Files\iTunes\iTunes.exe", r"C:\Program Files (x86)\iTunes\iTunes.exe"]


def adb_path():
    found = shutil.which("adb") or tools.adb_local()
    if found:
        return found
    for p in (Path.home() / "Library/Android/sdk/platform-tools/adb", Path.home() / "Android/Sdk/platform-tools/adb",
              Path(os.environ.get("LOCALAPPDATA", "x")) / "Android/Sdk/platform-tools/adb.exe"):
        if p.exists():
            return str(p)
    return None


def android_devices():
    adb = adb_path()
    if not adb:
        return [], "Android transfer needs a small USB tool from Google."
    try:
        out = subprocess.run([adb, "devices", "-l"], capture_output=True, text=True, timeout=15).stdout
    except (OSError, subprocess.SubprocessError):
        return [], "adb did not respond"
    devs, note = [], ""
    for line in out.splitlines()[1:]:
        parts = line.split()
        if len(parts) < 2:
            continue
        if parts[1] == "device":
            model = next((x[6:] for x in parts if x.startswith("model:")), parts[0])
            devs.append({"id": parts[0], "name": model.replace("_", " ")})
        elif parts[1] == "unauthorized":
            note = "Unlock your phone and tap Allow on the USB debugging prompt."
    return devs, note


def apple_available():
    if SYS == "Darwin":
        return Path("/System/Applications/Music.app").exists()
    if SYS == "Windows":
        return any(Path(p).exists() for p in ITUNES)
    return False


_names = {"at": 0, "map": {}}


def device_names():
    """UDID (no dashes) -> the name you gave the device. Only paired devices are listed; cached for a minute."""
    if time.time() - _names["at"] < 60:
        return _names["map"]
    m = {}
    try:
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "d.json"
            subprocess.run(["xcrun", "devicectl", "list", "devices", "--json-output", str(out), "-q"], capture_output=True, timeout=25)
            for x in json.loads(out.read_text())["result"]["devices"]:
                hw = x.get("hardwareProperties", {})
                m[hw.get("udid", "").replace("-", "")] = f'{x["deviceProperties"]["name"]} ({hw.get("marketingName", "iPhone")})'
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        pass
    _names.update(at=time.time(), map=m)
    return m


def iphones():
    """iPhones / iPads plugged in right now, as [{"id", "name"}]. They must be unlocked and trusted to show up."""
    try:
        if SYS == "Darwin":
            out = subprocess.run(["ioreg", "-p", "IOUSB", "-l", "-w0", "-r", "-c", "IOUSBHostDevice"], capture_output=True, text=True, timeout=15).stdout
            found = []
            for blk in out.split("+-o ")[1:]:
                prod = re.search(r'"USB Product Name" = "(iPhone|iPad)[^"]*"', blk)
                ser = re.search(r'"USB Serial Number" = "([^"]+)"', blk)
                if prod:
                    sid = ser.group(1) if ser else prod.group(1)
                    found.append((prod.group(1), sid))
            names = device_names() if found else {}
            return [{"id": sid, "name": names.get(sid) or f"{kind} ending {sid[-4:]}"} for kind, sid in found]
        if SYS == "Windows":
            ps = "Get-PnpDevice -PresentOnly | Where-Object { $_.FriendlyName -match 'iPhone|iPad|Apple Mobile Device' } | ForEach-Object { $_.FriendlyName }"
            out = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True, timeout=20).stdout
            return [{"id": n, "name": n} for n in sorted({l.strip() for l in out.splitlines() if l.strip()})]
    except (OSError, subprocess.SubprocessError):
        pass
    return []


def targets():
    devs, note = android_devices()
    phones = iphones() if apple_available() else []
    return {"system": SYS, "apple": apple_available(), "iphones": phones, "adb": bool(adb_path()),
            "android": {"devices": devs, "note": note or ("" if devs else "No Android phone found. Plug it in and turn on USB debugging.")}}


def media_files(folder, ext):
    return sorted(p for p in Path(folder).expanduser().iterdir() if p.is_file() and p.suffix.lower() in ext and not p.name.startswith("."))


PLAYLIST = os.environ.get("PLATYPOD_PLAYLIST", "Moody Music")   # the Apple Music playlist the files are put in; "" = library only
MAC_SCRIPT = ('on run argv\n set pl to item 1 of argv\n tell application "Music"\n'
              ' if pl is not "" and not (exists user playlist pl) then make new user playlist with properties {name:pl}\n'
              ' repeat with i from 2 to count of argv\n set f to POSIX file (item i of argv) as alias\n'
              ' if pl is "" then\n add f\n else\n add f to user playlist pl\n end if\n end repeat\n end tell\nend run')
WIN_SCRIPT = ('$it = New-Object -ComObject iTunes.Application; '
              'Get-Content -LiteralPath $args[0] -Encoding UTF8 | ForEach-Object { if ($_) { [void]$it.LibraryPlaylist.AddFile($_) } }')


SENT = Path.home() / ".platypod" / "sent.json"   # what Apple Music already got, so a retry never adds duplicates


def sent_load():
    try:
        return set(json.loads(SENT.read_text()))
    except (OSError, ValueError):
        return set()


def sent_add(key):
    s = sent_load(); s.add(key)
    SENT.parent.mkdir(parents=True, exist_ok=True)
    SENT.write_text(json.dumps(sorted(s)))


class Transfer:
    """One transfer at a time: state (running / waiting / done / error) + done/total + message.
    If the phone is unplugged half way it waits, then carries on with the first file that is not fully there."""
    WAIT = 1800  # seconds to wait for a reconnect

    def __init__(self):
        self.lock = threading.Lock()
        self.cancel = threading.Event()
        self.state, self.done, self.total, self.msg = "idle", 0, 0, ""

    def status(self):
        with self.lock:
            return {"state": self.state, "done": self.done, "total": self.total, "msg": self.msg}

    def start(self, target, files, device=""):
        with self.lock:
            if self.state in ("running", "waiting"):
                raise RuntimeError("a transfer is already running")
            self.cancel = threading.Event()
            self.state, self.done, self.total, self.msg = "running", 0, len(files), "Starting…"
        threading.Thread(target=self._run, args=(target, files, device), daemon=True).start()

    def _set(self, **kw):
        with self.lock:
            for k, v in kw.items():
                setattr(self, k, v)

    def _run(self, target, files, device):
        try:
            msg = self.apple(files) if target == "apple" else self.android(files, device)
            self._set(state="done", msg=msg)
        except Exception as e:  # noqa: BLE001
            self._set(state="error", msg=str(e)[:300])

    def wait_for(self, present, what):
        """Block until present() is true. The progress made so far stays in done/total."""
        waited = 0
        while not present():
            if self.cancel.is_set():
                raise RuntimeError("Stopped. Run it again to carry on where it left off.")
            if waited >= self.WAIT:
                raise RuntimeError(f"{what} did not come back. Run it again to carry on where it left off.")
            self._set(state="waiting", msg=f"{what} was disconnected. Plug it back in and the transfer carries on ({self.done} of {self.total} already sent).")
            time.sleep(2); waited += 2
        self._set(state="running", msg="Carrying on…")

    def apple(self, files):
        files = [f for f in files if f.suffix.lower() in APPLE_EXT]
        if not files:
            raise RuntimeError("Apple Music takes M4A, MP3 and MP4. There is nothing like that to send.")
        key = lambda f: f"{f}:{f.stat().st_size}"
        todo = [f for f in files if key(f) not in sent_load()]
        self._set(total=len(files), done=len(files) - len(todo))
        for i in range(0, len(todo), 20):
            batch = todo[i:i + 20]
            self.add_to_library(batch)
            for f in batch:
                sent_add(key(f))
            self._set(done=len(files) - len(todo) + i + len(batch), msg=f"Added {Path(batch[-1]).name}")
        return f"Added {len(files)} file{'s' * (len(files) != 1)} to Apple Music. Sync your iPhone to copy them across."

    def add_to_library(self, batch):
        if SYS == "Darwin":
            r = subprocess.run(["osascript", "-e", MAC_SCRIPT, PLAYLIST, *map(str, batch)], capture_output=True, text=True, timeout=600)
            if r.returncode:
                raise RuntimeError(r.stderr.strip() or "Music did not accept the files (allow Platypod to control Music in System Settings > Privacy > Automation)")
        elif SYS == "Windows":
            with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as f:
                f.write("\n".join(map(str, batch)))
            try:
                r = subprocess.run(["powershell", "-NoProfile", "-Command", WIN_SCRIPT, f.name], capture_output=True, text=True, timeout=900)
            finally:
                os.unlink(f.name)
            if r.returncode:
                raise RuntimeError(r.stderr.strip()[:200] or "iTunes did not accept the files")
        else:
            raise RuntimeError("Apple Music is not available on this system")

    def android(self, files, device):
        adb = adb_path()
        devs, note = android_devices()
        if not adb or not devs:
            raise RuntimeError(note or "No Android phone found")
        dev = device if device in {d["id"] for d in devs} else devs[0]["id"]
        name = next(d["name"] for d in devs if d["id"] == dev)
        files = [f for f in files if f.suffix.lower() in ANDROID_EXT]
        if not files:
            raise RuntimeError("Nothing to send")
        self._set(total=len(files), done=0)
        base = [adb, "-s", dev]
        here = lambda: any(d["id"] == dev for d in android_devices()[0])

        def remote_size(path):
            r = subprocess.run([*base, "shell", "stat", "-c", "%s", shlex.quote(path)], capture_output=True, text=True, timeout=30)
            return int(r.stdout.strip()) if r.returncode == 0 and r.stdout.strip().isdigit() else None

        for i, f in enumerate(files):
            video = f.suffix.lower() in {".mp4", ".mkv", ".webm"}
            dest = f"/sdcard/{'Movies' if video else 'Music'}/Platypod/"
            while True:  # retry this file until it is fully on the phone
                self.wait_for(here, name)
                try:
                    if remote_size(dest + f.name) == f.stat().st_size:
                        break  # already complete (from before the disconnect, or an earlier run)
                    self._set(msg=f"Sending {f.name}")
                    subprocess.run([*base, "shell", "mkdir", "-p", shlex.quote(dest)], capture_output=True, timeout=30)
                    r = subprocess.run([*base, "push", str(f), dest + f.name], capture_output=True, text=True, timeout=1200)
                except subprocess.TimeoutExpired:
                    continue
                if r.returncode and here():
                    raise RuntimeError((r.stderr or r.stdout).strip()[:200] or "adb push failed")
                if r.returncode == 0 and remote_size(dest + f.name) == f.stat().st_size:
                    break
            if f.suffix.lower() != ".lrc":  # so the Music app on the phone sees it without a reboot
                subprocess.run([*base, "shell", "am", "broadcast", "-a", "android.intent.action.MEDIA_SCANNER_SCAN_FILE",
                                "-d", shlex.quote("file://" + dest + f.name)], capture_output=True, timeout=30)
            self._set(done=i + 1)
        return f"Sent {len(files)} file{'s' * (len(files) != 1)} to your phone (Music/Platypod). Open any music app to play them."
