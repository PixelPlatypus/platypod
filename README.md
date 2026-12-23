# Platypod

**Your playlists, offline and beautifully tagged.**

![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)
![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue.svg)
![Platforms: macOS | Windows | Linux](https://img.shields.io/badge/platforms-macOS%20%7C%20Windows%20%7C%20Linux-lightgrey.svg)

Platypod turns YouTube, YouTube Music and Spotify playlists into a tidy library of tagged audio (or video) files, with a
terminal wizard, a local web app, packaged desktop apps and a built-in vinyl player. It downloads in parallel and keeps a
log, so it never downloads the same song twice.

> **For educational purposes only.** Only download content you own or have permission to copy. You are responsible for
> following copyright law and the terms of each service. The authors accept no liability for misuse.

## Contents

- [Features](#features)
- [Getting started](#getting-started)
- [Usage](#usage)
- [What you get](#what-you-get)
- [Configuration](#configuration)
- [Project layout](#project-layout)
- [Status and known limits](#status-and-known-limits)
- [Troubleshooting](#troubleshooting)
- [Contributing](#contributing)
- [Artwork](#artwork)
- [License](#license)

## Features

- **Audio and video.** M4A (AAC), MP3 or FLAC; MP4, MKV or WebM up to 4K.
- **Tagged files.** Embedded square cover art, title, artist, album, year and lyrics. Optional time-synced `.lrc` files.
- **Never twice.** A per-folder log skips what you already have, even if you rename the file.
- **Fast.** Parallel tracks and fragments, no re-encoding when YouTube already serves AAC.
- **Three ways to use it.** Terminal wizard, local web app, packaged desktop app.
- **Send to your device.** Apple Music / iTunes (iPhone sync) or Android over USB.
- **Vinyl player.** Plays your library or streams pasted links on a turntable, with lyrics that follow the song.
- **Zero setup.** ffmpeg is bundled; `adb` is fetched on one click; the downloader can update itself.

## Getting started

**Easiest:** use a packaged app (double-click it, nothing to install). See [Desktop apps](#desktop-apps).

**From source** you need Python 3.9 or newer. ffmpeg comes with the install.

| | macOS | Windows |
|---|---|---|
| Web app | double-click `start-gui.command` | double-click `start-gui.bat` |
| Terminal | double-click `start-terminal.command` | double-click `start-terminal.bat` |

The launchers create a `.venv` and install the dependencies on first run. Or do it by hand:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m platypod          # terminal wizard
.venv/bin/python -m platypod gui      # web app
```

On Windows use `.venv\Scripts\python` in place of `.venv/bin/python`.

### Supported links

| Service | How it works |
|---|---|
| YouTube, YouTube Music | Directly: playlists, albums and single tracks. |
| Spotify (playlist, album, track) | Spotify audio is DRM-protected and cannot be downloaded. Platypod reads the track list, finds each song on YouTube and downloads that. Without an API key Spotify exposes about 100 tracks per playlist; for full playlists set `SPOTIFY_CLIENT_ID` and `SPOTIFY_CLIENT_SECRET` (free at developer.spotify.com; this path is untested). |

Any other link is rejected on purpose. The YouTube match is chosen by song length, "Topic" channel and title, so it is
usually the studio version, but not always.

## Usage

### Terminal

Run with no arguments and it asks for your links (or `@links.txt` to read them from a file), audio or video, the format,
whether to include `.lrc` files, only new tracks or everything again, the folder, how many tracks and how many to run in
parallel. Or in one line:

```bash
.venv/bin/python -m platypod "<link>" "<link2>"                 # audio, m4a, only new
.venv/bin/python -m platypod "<link>" -f mp3 --no-lrc           # mp3 (320 kbps), no .lrc files
.venv/bin/python -m platypod "<link>" --video -f mp4 -q 1080    # video, up to 1080p
.venv/bin/python -m platypod "<link>" --all -j 10 -n 50         # redo everything, 10 at a time, first 50
.venv/bin/python -m platypod lrc [folder]                       # add .lrc files to songs you already have
```

| Option | Meaning |
|---|---|
| `-f`, `--format` | Audio: `m4a`, `mp3`, `flac`. Video: `mp4`, `mkv`, `webm`. |
| `-q`, `--quality` | Maximum video height, for example `1080`. |
| `-o`, `--out` | Output folder (default `./music` or `./videos`). |
| `-j`, `--jobs` | Parallel downloads (default 6). |
| `-n`, `--limit` | Only the first N tracks of each link. |
| `--all` | Download everything again instead of only new items. |
| `--no-lrc` | Do not save `.lrc` synced-lyrics files. |
| `--video` | Download video instead of audio. |
| `--cookies-from-browser` | `safari`, `chrome` or `firefox`, for private or age-restricted items your account can open. |
| `--sub-langs` | Subtitle languages, for example `en,ne`, or `all`. |

### Web app

`python -m platypod gui` starts a small app on your computer and opens it in a window (a native window if you
`pip install pywebview`, otherwise your browser). It has the same options as the terminal, a progress bar, a live log,
Stop and "Open folder".

- Paste links anywhere on the page, or drop links or a `.txt` file onto it. A preview says how many songs are new.
- Progress shows in the tab title with the time left, and a chime plays when done (it can be switched off).
- Themes: Auto, Light, Dark, Fedora, Midnight. A short tour runs on first launch.
- If downloads start failing, update the downloader under *More options > Downloader engine*, then restart.

**Phone:** there is no native iPhone or Android app (iOS does not allow this kind of tool). Instead run
`python -m platypod gui --lan` on your computer and open the printed link on your phone, on the same Wi-Fi. The files
stay on the computer. A device that has opened the link once is remembered, so the plain address works on it afterwards;
delete `~/.platypod/lan-token` and restart to forget all devices. Only use `--lan` on networks you trust: anyone with the printed link can control downloads.

### Player

The **Player** (button at the top of the web app, or `/listen`) is a turntable for your library and for pasted links:

- Plays your downloaded songs, or streams YouTube, YouTube Music and Spotify links without saving them.
- The cover art sits on the record. Search, shuffle, next and previous, space to pause, and a mini player window
  (Chrome and Edge) with controls and an up-next list.
- Lyrics follow the song, several lines at a time. **Auto** works out the timing, **Match** lets you scroll to the
  line being sung and press Enter, and **Hide** closes them. Timed lyrics come from [lrclib.net](https://lrclib.net) when
  a song has no `.lrc` file.
- The tonearm behaves like a real one: the music plays only while the needle is on the record, you can drag the arm,
  and you can scratch the record by hand. Optional vinyl crackle, with its own level.
- Songs played from links are kept on disk (the newest 10, in `~/.platypod/cache`) so they play offline.
- Optional: keep a few songs from a playlist of your choice for offline listening. It is off until you set one (see
  [Configuration](#configuration)). While online the player tops it up; while offline it plays what it has.

### Send to your device

Step 4 in the web app sends the files on after a download.

- **Apple Music / iPhone.** On a Mac the files are added to the Music app; on Windows, to iTunes (it must be installed).
  Then plug in the iPhone and sync (Finder on Mac, iTunes or the Apple Devices app on Windows), or turn on Sync Library
  for Wi-Fi. Apple does not let other apps write to an iPhone directly, so this is the supported route. FLAC, MKV and
  WebM are not accepted by Apple Music; use M4A or MP3.
  Adding to Apple Music works without an iPhone plugged in, and with "Send automatically" ticked it happens when each download finishes. Syncing the iPhone itself is done by Apple: turn on Wi-Fi sync in Finder (or iTunes) and it updates by itself.
- **Android.** Plug in the phone and turn on USB debugging; Platypod can fetch `adb` for you on one click. Files go to
  `Music/Platypod` (videos to `Movies/Platypod`).
- **Linux.** The app and terminal work, and Android transfer works. There is no Apple Music import on Linux.

### Desktop apps

For a native window with the same interface:

```bash
pip install pywebview pyinstaller
python build_app.py
```

This builds the app for the system you are on: `dist/Platypod.app` on macOS, `dist/Platypod/Platypod.exe` on Windows,
`dist/Platypod/Platypod` on Linux (Linux needs GTK and WebKit for the native window, otherwise it opens your browser).
`.github/workflows/build.yml` builds all three on GitHub when you run it by hand (Actions tab), and uploads the results as artifacts. ffmpeg is bundled, so there
is nothing to install. Packaged apps save to `~/Platypod/`. The apps are unsigned: macOS asks you to right-click and
choose Open the first time, and Windows SmartScreen shows a warning.

## What you get

**Audio** (default folder `music/`), named `Artist - Title.m4a`:

- M4A (AAC) is what iPhones and Apple Music use natively. When YouTube already serves AAC nothing is re-encoded, which
  makes it the fastest option. YouTube's AAC is about 128 kbps; Premium accounts get higher with
  `--cookies-from-browser`. MP3 (128 to 320 kbps) and FLAC are also available; FLAC cannot add quality beyond the source.
- Always embedded: square cover art, title, artist, album, year and lyrics (from lrclib.net).
- Optional `.lrc` files with time-synced lyrics next to each song. Apple Music cannot display synced lyrics for your own
  files (it shows the embedded lyrics as static text); `.lrc` works in players such as Doppler, Longplay, VLC, foobar2000,
  Plexamp or Swinsian.

**Video** (default folder `videos/`): MP4, MKV or WebM from 360p to 4K. MP4 prefers H.264 and AAC so it plays on iPhones;
above 1080p YouTube often has only VP9 or AV1, which iPhones may not play. Cover art and soft subtitles are embedded;
captions that YouTube rate-limits are skipped rather than failing the video.

**The log.** Every folder gets `download-log.jsonl`: one line per attempt with time, id, status (`ok` or `failed`), file and
reason. In "only new" mode (the default) anything with an `ok` line is skipped. "Everything again" ignores the log and
overwrites. Failed items are retried on the next run; removed or private videos will keep failing. The same song uploaded
under two different videos is detected by `Artist - Title`.

## Configuration

| Setting | Purpose |
|---|---|
| `SPOTIFY_CLIENT_ID`, `SPOTIFY_CLIENT_SECRET` | Environment variables that lift Spotify's 100-track limit per playlist. |
| `PLATYPOD_FEATURED` | Environment variable: a playlist link for the player to keep a few songs from for offline use. |
| `~/.platypod/featured.txt` | The same, as a file containing the link. Leave both unset to switch the feature off. |
| `~/.platypod/cache/` | Offline copies of songs played from links. Delete the files to clear it. |
| `~/.platypod/lib/` | A downloader update installed from the app; it takes priority over the bundled copy. |

## Project layout

```text
platypod/
  cli.py         terminal wizard and command-line options
  core.py        download pipeline (yt-dlp, ffmpeg, tagging)
  sources.py     turns YouTube, YouTube Music and Spotify links into track lists
  tags.py        cover art, tags and lyrics (mutagen, lrclib)
  archive.py     the download log
  backfill.py    adds .lrc files to existing songs
  tools.py       ffmpeg and adb setup
  engine.py      in-app downloader update
  transfer.py    send to Apple Music and Android
  gui.py         local web server
  listen.py      backend for the player: library, streaming, offline copies
  web/           the web app and player (HTML, CSS and JavaScript, no build step)
app.py           native window entry point
build_app.py     PyInstaller build
.github/         CI that builds the desktop apps
```

## Status and known limits

- Developed and tested on macOS. The Windows and Linux apps are only set up in CI and have not been run, iTunes import on
  Windows and Android transfer have not been tried on real devices, and Spotify full-playlist access is untested.
- The Apple Music import asks for macOS Automation permission the first time.
- Streaming and downloads depend on YouTube; when it changes, update the downloader (see Troubleshooting).
- Some videos in a playlist can be unavailable (removed, private or blocked in your region) and cannot be downloaded.

## Troubleshooting

- **ffmpeg could not be set up:** run `pip install imageio-ffmpeg`, or install ffmpeg yourself.
- **Many `HTTP 403`:** lower `-j`, or run again. Platypod backs off and retries with another format on its own.
- **"Video unavailable", private or age-restricted:** the video is removed or restricted. For private or age-gated ones your
  account can open, add `--cookies-from-browser safari` (or `chrome`, `firefox`).
- **Downloads suddenly fail:** update the downloader in the app (*More options > Downloader engine*), or run
  `.venv/bin/pip install -U yt-dlp`.

## Contributing

Issues and pull requests are welcome. Keep changes small and focused, run the app locally
(`python -m platypod gui`) to check what you changed, and describe what you tested and what you could not. There is no
automated test suite yet.

## Legal

- **Use it only for content you may copy:** your own uploads, public-domain or Creative Commons works, or content you have
  permission for. Downloading from YouTube is against YouTube's Terms of Service unless YouTube or the rights holder
  allows it, and copying copyrighted music without permission is illegal in many countries. That is your responsibility.
- **No content is included.** This repository contains no music, video, lyrics or cover art from any service. Lyrics are
  fetched at run time from lrclib.net and belong to their writers and publishers.
- **No DRM circumvention.** Spotify is only read for track names; its audio is never downloaded.
- **Not affiliated.** YouTube, Spotify, Apple Music, iTunes, iPhone and Android are trademarks of their owners. This
  project is not affiliated with or endorsed by any of them.
- **No warranty.** The software is provided "as is"; see [LICENSE](LICENSE).

Rights holders with a concern can open an issue, and the material will be removed.

## Artwork

The mascot images in `assets/` and `platypod/web/` (`logo*.png`, `logo-source.jpg`, the app icons) depict Perry the
Platypus, a character owned by Disney. This is unofficial fan art, not affiliated with or endorsed by Disney, and it is
**not** covered by this project's license: you get no right to reuse it. It will be removed on the rights holder's
request. If you fork or release this project, replace these files with your own artwork (same file names).

## License

The code is released under the [MIT License](LICENSE). The artwork described above is excluded from it. Third-party
components keep their own licenses; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## Acknowledgements

- [yt-dlp](https://github.com/yt-dlp/yt-dlp) for downloading.
- [mutagen](https://github.com/quodlibet/mutagen) for tagging.
- [FFmpeg](https://ffmpeg.org), through [imageio-ffmpeg](https://github.com/imageio/imageio-ffmpeg), for audio and video.
- [lrclib.net](https://lrclib.net) for lyrics.
- [Bricolage Grotesque](https://github.com/ateliertriay/bricolage), Copyright 2022 The Bricolage Grotesque Project Authors,
  under the [SIL Open Font License 1.1](platypod/web/fonts/OFL.txt).
- Perry the Platypus is a character from Disney's *Phineas and Ferb*. All rights belong to Disney; the images here are
  unofficial, AI-modified fan art.

Licenses of all third-party components are listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
