"""Build the desktop app for the OS you are on:  python build_app.py
macOS -> dist/Platypod.app     Windows -> dist/Platypod/Platypod.exe     Linux -> dist/Platypod/Platypod
Needs: pip install -r requirements.txt pywebview pyinstaller   (ffmpeg is not bundled)
"""
import subprocess
import sys

sep = ";" if sys.platform == "win32" else ":"
icon = ["--icon", "assets/icon.icns"] if sys.platform == "darwin" else []
subprocess.check_call([sys.executable, "-m", "PyInstaller", "--noconfirm", "--windowed", "--name", "Platypod", "--collect-all", "imageio_ffmpeg",
                       *icon, "--add-data", f"platypod/web{sep}platypod/web", "app.py"])
