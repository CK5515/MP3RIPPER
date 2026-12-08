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
  <link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600&display=swap" rel="stylesheet">
  <style>
    :root {
      --bg-color: #f8fafc;
      --card-bg: #ffffff;
      --text-main: #0f172a;
      --text-muted: #64748b;
      --border: #e2e8f0;
      --accent: #2563eb;
      --accent-hover: #1d4ed8;
      --radius: 12px;
    }
    body {
      font-family: 'Inter', sans-serif;
      background-color: var(--bg-color);
      color: var(--text-main);
      display: flex; justify-content: center; align-items: center;
      min-height: 100vh; margin: 0; padding: 20px; box-sizing: border-box;
    }
    .container {
      background: var(--card-bg); max-width: 440px; width: 100%;
      padding: 32px; border-radius: 16px;
      box-shadow: 0 10px 25px -5px rgba(0,0,0,0.05), 0 8px 10px -6px rgba(0,0,0,0.01);
    }
    h2 { text-align: center; margin: 0 0 24px 0; font-weight: 600; font-size: 1.5rem; letter-spacing: -0.025em; }
    .network-info {
      background: var(--bg-color); border-radius: var(--radius); padding: 20px;
      text-align: center; margin-bottom: 24px; border: 1px solid var(--border);
    }
    .network-info p { margin: 0 0 12px 0; font-size: 0.875rem; font-weight: 500; color: var(--text-muted); }
    .qrcode img { width: 140px; height: 140px; border-radius: 8px; margin-bottom: 12px; }
    .network-info small { display: block; color: var(--text-muted); font-size: 0.8rem; }
    code { background: #e2e8f0; padding: 4px 6px; border-radius: 4px; font-family: monospace; color: var(--text-main); }
    .input-group { margin-bottom: 16px; }
    input[type="text"] {
      width: 100%; padding: 14px 16px; font-size: 0.95rem; border: 1px solid var(--border);
      border-radius: var(--radius); box-sizing: border-box; transition: all 0.2s ease;
      font-family: inherit; color: var(--text-main);
    }
    input[type="text"]:focus { outline: none; border-color: var(--accent); box-shadow: 0 0 0 3px rgba(37,99,235,0.1); }
    input[type="text"]::placeholder { color: #94a3b8; }
    .playlist-check { display: flex; align-items: center; gap: 10px; margin-bottom: 24px; cursor: pointer; }
    .playlist-check input[type="checkbox"] { width: 18px; height: 18px; accent-color: var(--accent); cursor: pointer; }
    .playlist-check span { font-size: 0.875rem; color: var(--text-muted); user-select: none; }
    .button-group { display: flex; gap: 12px; }
    button {
      flex: 1; padding: 14px; font-size: 0.95rem; font-weight: 500; border: none;
      border-radius: var(--radius); cursor: pointer; transition: all 0.2s ease; font-family: inherit;
      display: flex; align-items: center; justify-content: center; gap: 8px;
    }
    button:disabled { opacity: 0.6; cursor: wait; }
    .paste-btn { background: var(--bg-color); color: var(--text-main); border: 1px solid var(--border); }
    .paste-btn:hover { background: #e2e8f0; }
    .download-btn { background: var(--accent); color: white; }
    .download-btn:hover { background: var(--accent-hover); }
    #status { margin-top: 20px; font-size: 0.875rem; color: var(--text-muted); text-align: center; min-height: 20px; white-space: pre-wrap; }
    .progress { height: 8px; background: var(--border); border-radius: 4px; overflow: hidden; margin-top: 16px; display: none; }
    .progress > div { height: 100%; width: 0; background: var(--accent); transition: width 0.3s ease; }
    #getFile { display: none; margin-top: 12px; text-align: center; }
    #getFile a { color: var(--accent); font-weight: 500; }
  </style>
</head>
<body>
  <div class="container">
    <h2>🎵 YouTube to MP3</h2>

    <div class="network-info">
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
  </div>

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
