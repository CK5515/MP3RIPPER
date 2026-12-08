import base64
import os
import shutil
import socket
import subprocess
import threading
import time
import uuid
import webbrowser
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from io import BytesIO
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import qrcode
import yt_dlp
from flask import Flask, jsonify, render_template_string, request, send_file

app = Flask(__name__)

BASE_DIR = Path(__file__).resolve().parent
TEMP_FOLDER = BASE_DIR / "temp_downloads"
TEMP_FOLDER.mkdir(exist_ok=True)
COOKIES_FILE = BASE_DIR / "cookies.txt"          # optional, see README
POT_SERVER_DIR = BASE_DIR / "bgutil-ytdlp-pot-provider" / "server"

PORT = 5000
# How many videos yt-dlp fetches at once. 4 is fast without
# triggering YouTube's rate limiting; raise/lower with MP3_WORKERS=n
WORKERS = max(1, int(os.environ.get("MP3_WORKERS", "4")))
JOB_TTL_SECONDS = 60 * 60                         # finished jobs kept 1 hour
# MP3 encoding is CPU-bound, so run one encode per CPU core
ENCODERS = max(WORKERS, os.cpu_count() or 4)
YTDLP_SLOTS = threading.BoundedSemaphore(WORKERS)
FFMPEG = shutil.which("ffmpeg") or "ffmpeg"


# ------------------------------------------------------------
# Helpers
# ------------------------------------------------------------
def get_local_ip():
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"


def generate_qr_base64(url: str) -> str:
    qr = qrcode.QRCode(box_size=10, border=2)
    qr.add_data(url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    buffered = BytesIO()
    img.save(buffered, format="PNG")
    return base64.b64encode(buffered.getvalue()).decode()


class QuietLogger:
    """Route yt-dlp output into the Flask log instead of spamming stdout."""
    def debug(self, msg):
        if not msg.startswith("[debug] "):
            app.logger.debug(msg)

    def info(self, msg):
        app.logger.debug(msg)

    def warning(self, msg):
        app.logger.warning(msg)

    def error(self, msg):
        app.logger.error(msg)


def base_ydl_opts() -> dict:
    """Options shared by every yt-dlp call.

    YouTube now requires a JavaScript challenge to be solved (the "n"/sig
    tokens) and, for some clients, a PO (Proof-of-Origin) token. yt-dlp
    handles the JS challenge with the yt-dlp-ejs package + a JS runtime
    (Deno preferred). PO tokens are supplied automatically by the
    bgutil-ytdlp-pot-provider plugin when its server is running.
    """
    opts = {
        "logger": QuietLogger(),
        "quiet": True,
        "no_warnings": False,
        "noprogress": True,
        # Any installed runtime works; yt-dlp picks the first available.
        "js_runtimes": {"deno": {}, "node": {}, "bun": {}},
        # If the bundled challenge solver is ever out of date, let yt-dlp
        # fetch the current one from the official yt-dlp GitHub repo.
        "remote_components": ["ejs:github"],
        "retries": 5,
        "fragment_retries": 5,
        "extractor_retries": 3,
        "socket_timeout": 30,
        "concurrent_fragment_downloads": 4,
        "windowsfilenames": True,   # safe names on phones / Windows / ZIPs
    }
    if COOKIES_FILE.exists():
        opts["cookiefile"] = str(COOKIES_FILE)
    return opts


def download_mp3(url: str, output_dir: Path, prefix: str = "",
                 album: str = None, track: int = None) -> Path:
    """Download one video's best audio stream and convert it to a real MP3.

    The yt-dlp part (network + JS challenge) is limited by YTDLP_SLOTS so
    YouTube doesn't rate-limit us; the CPU-heavy MP3 encode runs outside
    that limit so encodes overlap with the next downloads.
    """
    opts = base_ydl_opts()
    opts.update({
        "format": "bestaudio/best",
        "noplaylist": True,
        "outtmpl": str(output_dir / f"{prefix}%(title).150B [%(id)s].%(ext)s"),
    })
    last_err = None
    info = None
    for attempt in range(2):
        try:
            with YTDLP_SLOTS, yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=True)
            break
        except yt_dlp.utils.DownloadError as e:
            last_err = e
            msg = str(e)
            # Permanent errors: don't waste time retrying
            if any(s in msg for s in ("Private video", "unavailable", "members-only",
                                      "removed", "copyright", "age-restricted")):
                break
            app.logger.warning(f"Attempt {attempt + 1} failed for {url}: {msg}")
            time.sleep(2)
    if info is None:
        raise RuntimeError(clean_error(last_err))

    src = Path(info["requested_downloads"][0]["filepath"])
    dst = src.with_suffix(".mp3")
    meta = {
        "title": info.get("track") or info.get("title"),
        "artist": info.get("artist") or info.get("creator")
                  or info.get("uploader") or info.get("channel"),
        "album": album or info.get("album"),
        "track": str(track) if track else None,
        "date": (info.get("upload_date") or "")[:4] or None,
        "comment": info.get("webpage_url"),
    }
    cmd = [FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-i", str(src),
           "-vn", "-map_metadata", "-1", "-c:a", "libmp3lame",
           "-q:a", "2", "-compression_level", "7", "-id3v2_version", "3"]
    for k, v in meta.items():
        if v:
            cmd += ["-metadata", f"{k}={v}"]
    cmd.append(str(dst))
    # Low priority so encodes never starve the download/JS-challenge side
    result = subprocess.run(cmd, capture_output=True, text=True,
                            preexec_fn=(lambda: os.nice(10)) if os.name == "posix" else None)
    if result.returncode != 0 or not dst.exists():
        raise RuntimeError(f"MP3 conversion failed: {result.stderr.strip()[-200:]}")
    src.unlink(missing_ok=True)
    return dst


def clean_error(e) -> str:
    msg = str(e).replace("ERROR: ", "")
    if "Sign in to confirm" in msg:
        msg += (" — YouTube is asking for verification. Put a cookies.txt "
                "next to main.py or set up the PO-token server (see README).")
    return msg[:300]


def list_playlist(url: str):
    """Fast flat extraction: only gets IDs/titles, no per-video requests."""
    opts = base_ydl_opts()
    opts.update({"extract_flat": "in_playlist", "skip_download": True})
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
    title = info.get("title") or "playlist"
    entries = []
    for entry in info.get("entries") or []:
        if not entry:
            continue
        vid = entry.get("id")
        if not vid or entry.get("title") in ("[Private video]", "[Deleted video]"):
            continue
        entries.append(f"https://www.youtube.com/watch?v={vid}")
    return title, entries


# ------------------------------------------------------------
# Background jobs (so long playlists never hit an HTTP timeout)
# ------------------------------------------------------------
JOBS = {}
JOBS_LOCK = threading.Lock()


def new_job(kind):
    job_id = uuid.uuid4().hex[:12]
    job = {
        "id": job_id, "kind": kind, "state": "starting", "total": 0,
        "done": 0, "failed": [], "message": "", "file": None,
        "filename": None, "created": time.time(),
    }
    with JOBS_LOCK:
        JOBS[job_id] = job
    return job


def update(job, **kw):
    if kw.get("state") in ("done", "error"):
        kw["finished"] = time.time()
    with JOBS_LOCK:
        job.update(kw)


def run_single(job, url):
    job_dir = TEMP_FOLDER / job["id"]
    job_dir.mkdir()
    try:
        update(job, state="downloading", total=1, message="Converting...")
        path = download_mp3(url, job_dir)
        update(job, state="done", done=1, file=str(path), filename=path.name,
               message="Done")
    except Exception as e:
        app.logger.error(f"Single download failed: {e}")
        update(job, state="error", message=clean_error(e))


def run_playlist(job, url):
    job_dir = TEMP_FOLDER / job["id"]
    job_dir.mkdir()
    try:
        update(job, state="listing", message="Reading playlist...")
        title, urls = list_playlist(url)
        if not urls:
            raise RuntimeError("No downloadable videos found in this playlist.")
        update(job, state="downloading", total=len(urls),
               message=f"Downloading {len(urls)} videos...")
        width = max(2, len(str(len(urls))))
        results = []
        with ThreadPoolExecutor(max_workers=ENCODERS) as pool:
            futures = {
                pool.submit(download_mp3, u, job_dir, f"{i:0{width}d} - ",
                            title, i): (i, u)
                for i, u in enumerate(urls, 1)
            }
            for fut in as_completed(futures):
                i, u = futures[fut]
                try:
                    results.append(fut.result())
                    with JOBS_LOCK:
                        job["done"] += 1
                except Exception as e:
                    app.logger.warning(f"Video {i} failed: {e}")
                    with JOBS_LOCK:
                        job["failed"].append({"index": i, "url": u, "error": str(e)})

        if not results:
            raise RuntimeError("Every video in the playlist failed. "
                               + (job["failed"][0]["error"] if job["failed"] else ""))

        update(job, state="zipping", message="Creating ZIP...")
        safe_title = yt_dlp.utils.sanitize_filename(title, restricted=False) or "playlist"
        zip_path = job_dir / f"{safe_title}.zip"
        # MP3 is already compressed; ZIP_STORED makes zipping near-instant
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_STORED) as zf:
            for p in sorted(results):
                zf.write(p, arcname=p.name)
                p.unlink()
        update(job, state="done", file=str(zip_path), filename=zip_path.name,
               message="Done")
    except Exception as e:
        app.logger.error(f"Playlist failed: {e}")
        update(job, state="error", message=clean_error(e))


def janitor():
    """Delete finished jobs and their files after JOB_TTL_SECONDS."""
    while True:
        time.sleep(300)
        cutoff = time.time() - JOB_TTL_SECONDS
        with JOBS_LOCK:
            old = [j for j in JOBS.values() if j.get("finished", time.time()) < cutoff]
            for j in old:
                JOBS.pop(j["id"], None)
        for j in old:
            shutil.rmtree(TEMP_FOLDER / j["id"], ignore_errors=True)


# ------------------------------------------------------------
# Optional PO-token server (bgutil). Started automatically if installed.
# ------------------------------------------------------------
def start_pot_server():
    main_ts = POT_SERVER_DIR / "src" / "main.ts"
    modules = POT_SERVER_DIR / "node_modules"
    deno = shutil.which("deno") or str(Path.home() / ".deno" / "bin" / "deno")
    if not main_ts.exists() or not modules.is_dir() or not Path(deno).exists():
        return None
    try:
        # Command as documented by bgutil-ytdlp-pot-provider for Deno
        proc = subprocess.Popen(
            [deno, "run", "--allow-env", "--allow-net", "--allow-ffi=.",
             "--allow-read=.", "../src/main.ts"],
            cwd=str(modules),
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        print("✓ PO-token server started (bgutil, port 4416)")
        return proc
    except Exception as e:
        print(f"⚠️ Could not start PO-token server: {e}")
        return None


# ------------------------------------------------------------
# Flask routes
# ------------------------------------------------------------
HTML_TEMPLATE = """
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>YouTube to MP3</title>
  <link href="https://fonts.googleapis.com/css2?family=Pixelify+Sans:wght@400;600&display=swap" rel="stylesheet">
  <style>
    :root {
      --ink: #0b2a4a;
      --ink-soft: #2a5078;
      --glass: rgba(255, 255, 255, 0.26);
      --glass-strong: rgba(255, 255, 255, 0.55);
      --edge: rgba(255, 255, 255, 0.85);
      --px: 4px;   /* one "pixel" of the pixel-art style */
      /* stepped (pixel) corners, 3 steps */
      --corners: polygon(
        0 calc(var(--px)*3), var(--px) calc(var(--px)*3), var(--px) var(--px), calc(var(--px)*3) var(--px), calc(var(--px)*3) 0,
        calc(100% - var(--px)*3) 0, calc(100% - var(--px)*3) var(--px), calc(100% - var(--px)) var(--px), calc(100% - var(--px)) calc(var(--px)*3), 100% calc(var(--px)*3),
        100% calc(100% - var(--px)*3), calc(100% - var(--px)) calc(100% - var(--px)*3), calc(100% - var(--px)) calc(100% - var(--px)), calc(100% - var(--px)*3) calc(100% - var(--px)), calc(100% - var(--px)*3) 100%,
        calc(var(--px)*3) 100%, calc(var(--px)*3) calc(100% - var(--px)), var(--px) calc(100% - var(--px)), var(--px) calc(100% - var(--px)*3), 0 calc(100% - var(--px)*3));
      --corners-sm: polygon(
        0 var(--px), var(--px) var(--px), var(--px) 0, calc(100% - var(--px)) 0, calc(100% - var(--px)) var(--px), 100% var(--px),
        100% calc(100% - var(--px)), calc(100% - var(--px)) calc(100% - var(--px)), calc(100% - var(--px)) 100%,
        var(--px) 100%, var(--px) calc(100% - var(--px)), 0 calc(100% - var(--px)));
    }
    * { box-sizing: border-box; }
    body {
      font-family: 'Pixelify Sans', 'Courier New', monospace;
      color: var(--ink);
      background: #3b82d6 url('/static/background.jpg') center / cover no-repeat fixed;
      image-rendering: pixelated;
      display: flex; justify-content: center; align-items: center;
      min-height: 100vh; margin: 0; padding: 20px;
      -webkit-font-smoothing: none;
    }

    /* ---------- glass window ---------- */
    .window { filter: drop-shadow(6px 6px 0 rgba(11, 42, 74, 0.35)); max-width: 460px; width: 100%; }
    .container {
      position: relative;
      clip-path: var(--corners);
      background:
        linear-gradient(180deg, rgba(255,255,255,0.50) 0, rgba(255,255,255,0.18) 44%, rgba(255,255,255,0.06) 44%, rgba(160,220,255,0.22) 100%),
        var(--glass);
      -webkit-backdrop-filter: blur(6px) saturate(170%);
      backdrop-filter: blur(6px) saturate(170%);
      box-shadow:
        inset 0 0 0 var(--px) var(--edge),
        inset 0 0 0 calc(var(--px)*2) rgba(120, 190, 240, 0.55),
        inset 0 calc(var(--px)*-3) 0 calc(var(--px)*1) rgba(80, 160, 230, 0.18);
      padding: 0 28px 28px;
    }
    /* pixel "sparkle" highlights on the gloss */
    .container::before {
      content: ""; position: absolute; top: 12px; left: 16px; width: 40px; height: 8px;
      background: rgba(255,255,255,0.9);
      box-shadow: 44px 0 0 rgba(255,255,255,0.6), 56px 0 0 rgba(255,255,255,0.35), 0 8px 0 rgba(255,255,255,0.5);
      pointer-events: none;
    }

    .titlebar {
      display: flex; align-items: center; justify-content: center; gap: 10px;
      margin: 0 -28px 22px; padding: 30px 28px 14px;
      border-bottom: var(--px) solid rgba(255,255,255,0.6);
    }
    h2 {
      margin: 0; font-weight: 600; font-size: 1.7rem; letter-spacing: 1px; color: #fff;
      text-shadow: 2px 2px 0 #1d5fa8, 4px 4px 0 rgba(11,42,74,0.35);
    }

    .panel {
      clip-path: var(--corners-sm);
      background: rgba(255,255,255,0.38);
      box-shadow: inset 0 0 0 var(--px) rgba(255,255,255,0.75), inset var(--px) var(--px) 0 var(--px) rgba(255,255,255,0.35);
    }
    .network-info { padding: 18px; text-align: center; margin-bottom: 22px; }
    .network-info p { margin: 0 0 12px; font-size: 1rem; font-weight: 600; color: var(--ink-soft); }
    .qrcode img {
      width: 144px; height: 144px; margin-bottom: 10px; padding: 6px; background: #fff;
      clip-path: var(--corners-sm); image-rendering: pixelated;
    }
    .network-info small { display: block; color: var(--ink-soft); font-size: 0.95rem; }
    code {
      font-family: inherit; background: rgba(255,255,255,0.7); padding: 2px 6px; color: var(--ink);
      clip-path: var(--corners-sm);
    }

    .input-group { margin-bottom: 16px; }
    input[type="text"] {
      width: 100%; padding: 14px 16px; font-size: 1.05rem; font-family: inherit; color: var(--ink);
      border: none; outline: none; clip-path: var(--corners-sm);
      background: rgba(255,255,255,0.72);
      box-shadow: inset 0 0 0 var(--px) rgba(70,140,210,0.55), inset var(--px) var(--px) 0 var(--px) rgba(11,42,74,0.12);
    }
    input[type="text"]:focus {
      background: rgba(255,255,255,0.9);
      box-shadow: inset 0 0 0 var(--px) #3aa0f0, inset var(--px) var(--px) 0 var(--px) rgba(58,160,240,0.25);
    }
    input[type="text"]::placeholder { color: #6b8db0; }

    .playlist-check { display: flex; align-items: center; gap: 12px; margin-bottom: 22px; cursor: pointer; }
    .playlist-check input[type="checkbox"] {
      appearance: none; -webkit-appearance: none; margin: 0; flex: none;
      width: 22px; height: 22px; cursor: pointer; clip-path: var(--corners-sm);
      background: rgba(255,255,255,0.8);
      box-shadow: inset 0 0 0 var(--px) #3a86d0;
      display: grid; place-items: center;
    }
    .playlist-check input[type="checkbox"]:checked {
      background: linear-gradient(180deg, #b6f07a 0 50%, #5fc53a 50% 100%);
      box-shadow: inset 0 0 0 var(--px) #2f8a1e;
    }
    .playlist-check input[type="checkbox"]:checked::after { content: "✔"; color: #fff; font-size: 14px; text-shadow: 1px 1px 0 #2f8a1e; }
    .playlist-check span { font-size: 1rem; color: var(--ink); user-select: none; text-shadow: 0 1px 0 rgba(255,255,255,0.6); }

    /* ---------- aero pixel buttons ---------- */
    .button-group { display: flex; gap: 12px; }
    button {
      flex: 1; padding: 14px; font-size: 1.1rem; font-weight: 600; font-family: inherit;
      border: none; cursor: pointer; clip-path: var(--corners-sm);
      display: flex; align-items: center; justify-content: center; gap: 8px;
      transition: transform 0.05s steps(1), filter 0.1s steps(2);
    }
    button:hover { filter: brightness(1.08) saturate(1.1); }
    button:active { transform: translateY(2px); }
    button:disabled { filter: grayscale(0.6) opacity(0.7); cursor: wait; }
    .paste-btn {
      color: var(--ink);
      background: linear-gradient(180deg, #ffffff 0 12%, #f1f8ff 12% 48%, #d4e9fb 48% 76%, #e6f3ff 76% 100%);
      box-shadow: inset 0 0 0 var(--px) #7fb6e6;
    }
    .download-btn {
      color: #fff; text-shadow: 2px 2px 0 #1a5e9e;
      background: linear-gradient(180deg, #c9ecff 0 12%, #7cc8ff 12% 48%, #2f95ea 48% 76%, #4fb2ff 76% 100%);
      box-shadow: inset 0 0 0 var(--px) #1d6fc0, inset 0 var(--px) 0 var(--px) rgba(255,255,255,0.45);
    }

    #status {
      margin-top: 18px; font-size: 1rem; color: var(--ink); text-align: center; min-height: 20px;
      white-space: pre-wrap; text-shadow: 0 1px 0 rgba(255,255,255,0.7);
    }
    /* XP-style segmented progress bar */
    .progress {
      height: 22px; margin-top: 18px; padding: 5px; display: none;
      clip-path: var(--corners-sm); background: rgba(255,255,255,0.75);
      box-shadow: inset 0 0 0 var(--px) #6aa5d8;
    }
    .progress > div {
      height: 100%; width: 0; transition: width 0.3s steps(6);
      background: repeating-linear-gradient(90deg,
        transparent 0 2px,
        #5fd13f 2px 10px);
      box-shadow: inset 0 4px 0 rgba(255,255,255,0.45);
    }
    #getFile { display: none; margin-top: 12px; text-align: center; }
    #getFile a { color: #0d5fb8; font-weight: 600; text-shadow: 0 1px 0 rgba(255,255,255,0.8); }
  </style>
</head>
<body>
  <div class="window"><div class="container">
    <div class="titlebar"><h2>🎵 YouTube to MP3</h2></div>

    <div class="network-info panel">
      <p>Scan to open on your phone</p>
      <div class="qrcode"><img src="data:image/png;base64,{{ qr_image }}" alt="QR Code"></div>
      <small>Or open manually: <code>http://{{ ip_address }}:{{ port }}</code></small>
    </div>

    <div class="input-group">
      <input type="text" id="url" placeholder="Paste YouTube URL here..." autocomplete="off" />
    </div>

    <label class="playlist-check">
      <input type="checkbox" id="isPlaylist">
      <span>This is a YouTube PLAYLIST (download all as ZIP)</span>
    </label>

    <div class="button-group">
      <button class="paste-btn" onclick="pasteFromClipboard()">📋 Paste</button>
      <button class="download-btn" id="dlBtn" onclick="download()">⬇️ Download</button>
    </div>

    <div class="progress" id="progress"><div id="bar"></div></div>
    <div id="status"></div>
    <div id="getFile"><a id="getFileLink" href="#">Download didn't start? Tap here</a></div>
  </div></div>

  <script>
    const $ = id => document.getElementById(id);

    // Auto-tick the playlist box when a playlist-only link is pasted
    $('url').addEventListener('input', () => {
      const u = $('url').value;
      if (/[?&]list=/.test(u) && !/[?&]v=|youtu\\.be\\//.test(u)) $('isPlaylist').checked = true;
    });

    async function pasteFromClipboard() {
      try {
        if (!navigator.clipboard || !navigator.clipboard.readText) throw new Error("API missing");
        $('url').value = await navigator.clipboard.readText();
        $('url').dispatchEvent(new Event('input'));
        $('status').innerText = '✓ URL pasted from clipboard';
      } catch (err) {
        $('status').innerText = '❌ Phone browser blocked clipboard access. Please long-press the text box above and select "Paste".';
      }
    }

    async function getJson(url, options) {
      const response = await fetch(url, options);
      const text = await response.text();
      let data;
      try { data = JSON.parse(text); }
      catch (e) { throw new Error("Server error: " + text.substring(0, 100)); }
      if (!response.ok) throw new Error(data.error || 'Request failed');
      return data;
    }

    const sleep = ms => new Promise(r => setTimeout(r, ms));

    async function download() {
      const url = $('url').value.trim();
      const isPlaylist = $('isPlaylist').checked;
      if (!url) { alert('Please enter a YouTube URL'); return; }

      $('url').value = '';
      $('dlBtn').disabled = true;
      $('getFile').style.display = 'none';
      $('progress').style.display = 'block';
      $('bar').style.width = '0';
      $('status').innerText = '⏳ Starting...';

      try {
        const { job_id } = await getJson('/start', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ url, playlist: isPlaylist })
        });

        let job, misses = 0;
        while (true) {
          await sleep(1000);
          try { job = await getJson('/status/' + job_id); misses = 0; }
          catch (e) { if (++misses > 10) throw e; continue; }   // tolerate Wi-Fi blips
          if (job.state === 'error') throw new Error(job.message);
          if (job.total) {
            const pct = Math.round(100 * (job.done + job.failed.length) / job.total);
            $('bar').style.width = pct + '%';
          }
          if (job.state === 'done') break;
          if (job.kind === 'playlist' && job.state === 'downloading') {
            const f = job.failed.length ? ` (${job.failed.length} failed)` : '';
            $('status').innerText = `⏳ ${job.done} / ${job.total} converted${f}`;
          } else {
            $('status').innerText = '⏳ ' + job.message;
          }
        }

        $('bar').style.width = '100%';
        const fileUrl = '/file/' + job_id;
        let msg = `✅ Success!\\nFile: ${job.filename}`;
        if (job.failed.length) {
          msg += `\\n⚠️ ${job.failed.length} video(s) skipped (private/unavailable):\\n`
               + job.failed.map(f => `#${f.index}: ${f.error}`).join('\\n');
        }
        $('status').innerText = msg;
        $('getFileLink').href = fileUrl;
        $('getFile').style.display = 'block';
        window.location.href = fileUrl;
      } catch (err) {
        $('status').innerText = `❌ Error: ${err.message}`;
      } finally {
        $('dlBtn').disabled = false;
      }
    }
  </script>
</body>
</html>
"""


@app.route('/')
def index():
    local_ip = get_local_ip()
    qr_b64 = generate_qr_base64(f"http://{local_ip}:{PORT}")
    return render_template_string(HTML_TEMPLATE, ip_address=local_ip,
                                  qr_image=qr_b64, port=PORT)


@app.route('/start', methods=['POST'])
def start():
    data = request.get_json(silent=True) or {}
    url = (data.get('url') or '').strip()
    if not url:
        return jsonify({'error': 'No URL provided'}), 400
    q = parse_qs(urlparse(url).query)
    # A pure playlist link (no specific video) is always treated as a playlist
    is_playlist = bool(data.get('playlist')) or ("list" in q and "v" not in q
                                                 and "youtu.be" not in url)
    job = new_job("playlist" if is_playlist else "single")
    target = run_playlist if is_playlist else run_single
    threading.Thread(target=target, args=(job, url), daemon=True).start()
    return jsonify({'job_id': job["id"]})


@app.route('/status/<job_id>')
def status(job_id):
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if not job:
            return jsonify({'error': 'Unknown job (server restarted?)'}), 404
        out = {k: v for k, v in job.items() if k != "file"}
        out["failed"] = list(job["failed"])
    return jsonify(out)


@app.route('/file/<job_id>')
def get_file(job_id):
    with JOBS_LOCK:
        job = JOBS.get(job_id)
    if not job or job["state"] != "done" or not job["file"]:
        return "File not found (links expire after 1 hour)", 404
    path = Path(job["file"])
    if not path.exists():
        return "File not found", 404
    mimetype = "application/zip" if path.suffix == ".zip" else "audio/mpeg"
    return send_file(path, as_attachment=True, download_name=path.name,
                     mimetype=mimetype, conditional=True)


# ------------------------------------------------------------
# Start the server
# ------------------------------------------------------------
if __name__ == '__main__':
    # Clear leftovers from a previous run
    shutil.rmtree(TEMP_FOLDER, ignore_errors=True)
    TEMP_FOLDER.mkdir(exist_ok=True)
    threading.Thread(target=janitor, daemon=True).start()
    pot_proc = start_pot_server()

    local_ip = get_local_ip()
    full_url = f"http://{local_ip}:{PORT}"

    print("\n" + "=" * 60)
    print("📱 SCAN THIS QR CODE WITH YOUR PHONE CAMERA")
    print("=" * 60)
    try:
        qr = qrcode.QRCode(box_size=2, border=1)
        qr.add_data(full_url)
        qr.print_ascii(invert=True)
    except Exception:
        print(f"Open this URL on your phone: {full_url}")

    print("\n" + "=" * 60)
    print(f"yt-dlp version: {yt_dlp.version.__version__}")
    print(f"Server also available at: {full_url}")
    print("Make sure your phone is on the same Wi-Fi network")
    print("Press Ctrl+C to stop the server")
    print("=" * 60 + "\n")

    webbrowser.open(full_url)
    try:
        app.run(host='0.0.0.0', port=PORT, debug=False, threaded=True)
    finally:
        if pot_proc:
            pot_proc.terminate()
