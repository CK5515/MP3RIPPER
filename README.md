MP3RIPPER - YouTube to MP3 Converter
====================================

![Background Image of app...being a pixelated windows xp meadow from pinterest](static/background.jpg)


One-command install on Linux and Windows. Adds a Desktop icon and menu
shortcut so you never need to touch a terminal again. Every launch runs
silently in the background, opens your browser automatically, and checks
GitHub for updates.

Install (one command)
---------------------

**Linux** (bash):
```bash
curl -fsSL https://raw.githubusercontent.com/CK5515/MP3RIPPER/master/install.sh | bash
```

**Windows** (Command Prompt):
```cmd
curl -fsSL https://raw.githubusercontent.com/CK5515/MP3RIPPER/master/install.cmd -o "%TEMP%\ytmp3-install.cmd" && "%TEMP%\ytmp3-install.cmd"
```

**Windows** (PowerShell):
```powershell
curl.exe -fsSL https://raw.githubusercontent.com/CK5515/MP3RIPPER/master/install.ps1 -o "$env:TEMP\ytmp3-install.ps1"; & "$env:TEMP\ytmp3-install.ps1"
```

What the installer does:
  + Auto-installs any missing prerequisites: `git`, `python3` (with `venv`),
    `ffmpeg`, and `deno` (`apt`/`dnf`/`pacman`/`zypper` on Linux, `winget`
    on Windows).
  + Installs the app into your user folder (no admin needed for the app itself):
      - Linux: `~/.local/share/youtube-to-mp3-converter`
      - Windows: `%LOCALAPPDATA%\YouTubeToMp3Converter`
  + Optionally installs the PO-token helper (`bgutil-ytdlp-pot-provider`) if
    you answer `y` when prompted, or pass `--with-pot` (Linux) / `-WithPot`
    (Windows).
  + Creates a **YouTube to MP3 Converter** shortcut on your Desktop and in
    your Applications menu / Start Menu.

> To pass flags when piping on Linux, use:
> `curl -fsSL https://raw.githubusercontent.com/CK5515/MP3RIPPER/master/install.sh | bash -s -- --with-pot`

Launch & Auto-Updates
---------------------

  + Double-click the **YouTube to MP3 Converter** icon on your Desktop (or in
    your Applications / Start Menu). No terminal window opens.
  + On every launch it checks `CK5515/MP3RIPPER` (`master`) for
    updates and fast-forward pulls them automatically (reinstalling Python
    packages if `requirements.txt` changed and keeping `yt-dlp` current).
    - Local edits to tracked files are never overwritten; if a pull is skipped
      because of local edits, a notice banner appears in the app.
    - `cookies.txt` is never touched.
    - If you're offline, the update check times out quickly and the app opens
      normally.
  + Clicking the icon while the app is already running simply reopens your
    browser tab.
  + To stop the background server, click the red **×** button in the top-right
    corner of the app window (visible only on the host PC, not on phones).

Using the app
-------------

  + Open the QR code or the `http://192.168.x.x:5000` URL on your phone
    (same Wi-Fi) to use it from your phone too.
  + Paste a YouTube link and tap **Download**.
  + Playlists, albums and channels (`/@name`, `/@name/videos`,
    `/@name/playlists`, ...) are detected automatically. If you paste a
    video that you opened from inside a playlist, a box appears asking if
    you want the whole playlist instead. YouTube "Mix" links (endless
    auto-generated lists) download just the video you opened. Videos are
    downloaded in parallel with a live progress bar, then delivered as one
    ZIP with numbered, tagged MP3s (title / artist / album / track number).
  + Every MP3 gets embedded cover art: the real album cover for Spotify
    albums and songs, otherwise the YouTube thumbnail cropped to a square
    (for YouTube Music songs that's the album art). If a video has no
    artist info, it's taken from "Artist - Title" or the channel name.
  + Private or deleted videos in a playlist are skipped and listed.
  + **Spotify tab:** paste a public Spotify playlist, album or song link.
    Spotify audio itself can't be downloaded (it's DRM-protected), so each
    song is found on YouTube Music (checked against the Spotify song
    length to avoid covers/remixes) and saved with Spotify's title,
    artist, album and track number. Without a Spotify login, only the first
    100 songs of a playlist are available.

Uninstall
---------

**Linux:**
```bash
~/.local/share/youtube-to-mp3-converter/uninstall.sh
```

**Windows (PowerShell):**
```powershell
& "$env:LOCALAPPDATA\YouTubeToMp3Converter\uninstall.ps1"
```

Legacy manual setup
-------------------

If you already cloned the repo manually, `setup.sh` and `run.sh` still work as
thin wrappers around `install.sh --here` and `launcher.py`.

Troubleshooting
---------------

YouTube now requires a JavaScript challenge to be solved for every video,
and sometimes a "PO token" (Proof-of-Origin). This app handles that via
`yt-dlp` + `yt-dlp-ejs` + Deno.

  + **Startup logs:**
      - Linux: `~/.cache/youtube-to-mp3-converter/app.log`
      - Windows: `%LOCALAPPDATA%\YouTubeToMp3Converter-state\app.log`
  + **"Sign in to confirm you're not a bot" or HTTP 403 errors:**
      1. Re-run the installer with `--with-pot` (Linux) / `-WithPot` (Windows),
         and/or
      2. Export your YouTube cookies (e.g. with the "Get cookies.txt LOCALLY"
         browser extension) to a file named `cookies.txt` inside the install
         folder.
  + **Too slow / rate limited:** set `MP3_WORKERS=2` (default 4) when launching
    manually (e.g., `MP3_WORKERS=2 python launcher.py`).

Enjoy!
