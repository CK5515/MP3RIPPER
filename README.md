YouTube to MP3 Converter Easy Start
===========================================

**STEP 1 - Install once:**
<hr>

  + Right‑click on "setup.sh" → Properties → Permissions →
    check "Allow executing as program"
  + Double‑click "setup.sh" and choose "Run in Terminal"
  + It installs everything (and offers to install Deno, which YouTube
    downloads now require). You also need ffmpeg: `sudo apt install ffmpeg`
  + Wait until you see "Press Enter to exit" – then press Enter.
<hr>

**STEP 2 - Run the app:**
<hr>

  + Double‑click "run.sh" (also set executable if needed)
  + It auto-updates yt-dlp (YouTube changes often), then a terminal
    window shows two addresses:


On this PC: http://127.0.0.1:5000
       
On your phone: http://192.168.x.x:5000

  + Open that address on your phone's browser (same Wi‑Fi), or scan the QR code.
<hr>

**STEP 3 - Use it:**
<hr>

  + Paste a YouTube link and tap Download.
  + Playlists, albums and channels (`/@name`, `/@name/videos`,
    `/@name/playlists`, ...) are detected automatically. If you paste a
    video that you opened from inside a playlist, a box appears asking if
    you want the whole playlist instead. YouTube "Mix" links (endless
    auto-generated lists) download just the video you opened. Videos are downloaded in parallel
    with a live progress bar, then delivered as one ZIP with numbered,
    tagged MP3s (title / artist / album / track number).  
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
  
<hr>

*To stop the app: close the terminal window.*

*If double-clicking doesn't work for scripts use: "bash setup.sh" in terminal*
<hr>

Troubleshooting
---------------
YouTube now requires a JavaScript challenge to be solved for every video,
and sometimes a "PO token" (Proof-of-Origin). This app handles that via
yt-dlp + yt-dlp-ejs + Deno.

  + "Sign in to confirm you're not a bot" or HTTP 403 errors:
      1. Re-run setup.sh and answer "y" to the PO-token helper, and/or
      2. Export your YouTube cookies (e.g. with the "Get cookies.txt LOCALLY"
         browser extension) to a file named `cookies.txt` next to main.py.     
  + Too slow / rate limited: set how many videos are fetched at once,
    e.g. `MP3_WORKERS=2 ./run.sh` (default 4).

Enjoy!!!
