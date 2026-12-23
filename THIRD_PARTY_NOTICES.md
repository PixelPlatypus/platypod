# Third-party notices

The MIT License of this project covers its own code only.

| Component | Used for | License |
|---|---|---|
| [yt-dlp](https://github.com/yt-dlp/yt-dlp) | downloading (installed by pip) | Unlicense |
| [mutagen](https://github.com/quodlibet/mutagen) | tagging (installed by pip) | GPL-2.0-or-later |
| [imageio-ffmpeg](https://github.com/imageio/imageio-ffmpeg) | provides ffmpeg (installed by pip) | BSD-2-Clause; the ffmpeg binary it ships is GPL |
| [Bricolage Grotesque](https://github.com/ateliertriay/bricolage) | the font in `platypod/web/fonts/` | [SIL Open Font License 1.1](platypod/web/fonts/OFL.txt), Copyright 2022 The Bricolage Grotesque Project Authors |

**Packaged apps.** An app built with `build_app.py` contains mutagen and ffmpeg, which are GPL. If you share such a build,
you must follow the GPL for it, including offering the corresponding source code. Sharing this source repository does not
bundle them.
