"""Helper programs, found or fetched so nobody has to install anything by hand.

ffmpeg: a copy is bundled through the imageio-ffmpeg package (used when none is installed).
adb (Android USB transfer): optional. One click in the app downloads Google's platform-tools (~12 MB) into ~/.platypod.
"""
import io
import os
import platform
import shutil
import stat
import urllib.request
import zipfile
from pathlib import Path

HOME = Path.home() / ".platypod"
BIN = HOME / "bin"
SYS = platform.system()
PLATFORM_TOOLS = {"Darwin": "darwin", "Windows": "windows", "Linux": "linux"}


def ffmpeg_path():
    """Path of a working ffmpeg, preferring one already installed. None if there is none at all."""
    found = shutil.which("ffmpeg")
    if found:
        return found
    exe = "ffmpeg.exe" if SYS == "Windows" else "ffmpeg"
    link = BIN / exe
    if link.exists():
        os.environ["PATH"] = str(BIN) + os.pathsep + os.environ["PATH"]
        return str(link)
    try:
        import imageio_ffmpeg
        src = Path(imageio_ffmpeg.get_ffmpeg_exe())
    except Exception:  # noqa: BLE001  (package missing or no binary for this platform)
        return None
    BIN.mkdir(parents=True, exist_ok=True)
    try:
        link.symlink_to(src)  # yt-dlp looks for a file literally called "ffmpeg"
    except OSError:
        shutil.copy2(src, link)
    os.environ["PATH"] = str(BIN) + os.pathsep + os.environ["PATH"]
    return str(link)


def adb_local():
    p = HOME / "platform-tools" / ("adb.exe" if SYS == "Windows" else "adb")
    return str(p) if p.exists() else None


def install_adb(url=None):
    """Download Google's platform-tools and unpack them. `url` only exists so tests can point at a local file."""
    name = PLATFORM_TOOLS.get(SYS)
    if not name:
        raise RuntimeError("Android transfer is not supported on this system")
    url = url or f"https://dl.google.com/android/repository/platform-tools-latest-{name}.zip"
    with urllib.request.urlopen(url, timeout=60) as r:
        data = r.read()
    HOME.mkdir(parents=True, exist_ok=True)
    tmp = HOME / "platform-tools.new"
    shutil.rmtree(tmp, ignore_errors=True)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for m in z.namelist():  # refuse anything that would unpack outside the folder
            if m.startswith(("/", "\\")) or ".." in Path(m).parts:
                raise RuntimeError("Unexpected file in the download")
        z.extractall(tmp)
    src = tmp / "platform-tools"
    if not (src / ("adb.exe" if SYS == "Windows" else "adb")).exists():
        raise RuntimeError("The download did not contain adb")
    dest = HOME / "platform-tools"
    shutil.rmtree(dest, ignore_errors=True)
    shutil.move(str(src), str(dest))
    shutil.rmtree(tmp, ignore_errors=True)
    for f in dest.iterdir():
        if f.is_file() and f.suffix == "":
            f.chmod(f.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return adb_local()
