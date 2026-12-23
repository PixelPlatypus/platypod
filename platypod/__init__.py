"""platypod: download playlists (YouTube, YouTube Music, Spotify) as tagged
audio or video. For educational purposes only."""
__version__ = "1.0.0"

# a downloader update (see engine.py) wins over the copy that shipped with the app
import sys as _sys
from pathlib import Path as _Path
_lib = _Path.home() / ".platypod" / "lib"
if (_lib / "yt_dlp").is_dir():
    _sys.path.insert(0, str(_lib))
