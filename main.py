import os
import shutil
import socket
import threading
import time
import webbrowser
import zipfile
import subprocess
import uuid
from io import BytesIO
from pathlib import Path
from urllib.parse import quote

import base64
import qrcode
from flask import Flask, render_template_string, request, send_file, after_this_request, jsonify
from pytubefix import YouTube, Playlist
from pytubefix.exceptions import PytubeFixError

app = Flask(__name__)

TEMP_FOLDER = Path("temp_downloads")
TEMP_FOLDER.mkdir(exist_ok=True)

# ------------------------------------------------------------
# Helper: get real LAN IP
# ------------------------------------------------------------
def get_local_ip():
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
        return ip
    except Exception:
        return "127.0.0.1"

# ------------------------------------------------------------
# QR code generation (for the web page)
# ------------------------------------------------------------
def generate_qr_base64(url: str) -> str:
    qr = qrcode.QRCode(box_size=10, border=2)
    qr.add_data(url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    buffered = BytesIO()
    img.save(buffered, format="PNG")
    return base64.b64encode(buffered.getvalue()).decode()

# ------------------------------------------------------------
# Download & convert a single video to MP3 with fallback
# ------------------------------------------------------------
def download_and_convert(url: str, output_dir: Path = None, retries: int = 3) -> Path:
    if output_dir is None:
        output_dir = TEMP_FOLDER

    # First, try with pytubefix (with retries)
    for attempt in range(1, retries + 1):
        try:
            app.logger.info(f"Download attempt {attempt} with pytubefix for {url}")
            yt = YouTube(url)
            audio_stream = yt.streams.get_audio_only()
            if not audio_stream:
                raise RuntimeError("No audio-only stream found.")
            temp_file = audio_stream.download(output_path=str(output_dir))
            base = Path(temp_file).stem
            mp3_path = output_dir / f"{base}.mp3"
            shutil.move(temp_file, mp3_path)
            app.logger.info(f"Success with pytubefix: {mp3_path}")
            return mp3_path
        except (BrokenPipeError, subprocess.SubprocessError, Exception) as e:
            app.logger.warning(f"pytubefix attempt {attempt} failed: {e}")
            time.sleep(2)

    # If all pytubefix attempts fail, use yt-dlp as fallback
    app.logger.info(f"Falling back to yt-dlp for {url}")
    try:
        # Use a unique output template to avoid name collisions
        output_template = str(output_dir / "%(title)s.%(ext)s")
        cmd = [
            "yt-dlp",
            "--extract-audio",
            "--audio-format", "mp3",
            "--audio-quality", "0",
            "--js-runtimes", "deno",          # explicitly use Deno
            "--output", output_template,
            url
        ]
        app.logger.info(f"Running: {' '.join(cmd)}")
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        if result.returncode != 0:
            raise RuntimeError(f"yt-dlp failed: {result.stderr}")
        # Find the most recently created MP3 file
        mp3_files = list(output_dir.glob("*.mp3"))
        if not mp3_files:
            raise RuntimeError("No MP3 file created by yt-dlp")
        mp3_path = max(mp3_files, key=lambda p: p.stat().st_mtime)
        app.logger.info(f"Success with yt-dlp: {mp3_path}")
        return mp3_path
    except Exception as e:
        app.logger.error(f"yt-dlp fallback also failed: {e}")
        raise RuntimeError(f"All download methods failed for {url}") from e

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
      display: flex;
      justify-content: center;
      align-items: center;
      min-height: 100vh;
      margin: 0;
      padding: 20px;
      box-sizing: border-box;
    }

    .container {
      background: var(--card-bg);
      max-width: 440px;
      width: 100%;
      padding: 32px;
      border-radius: 16px;
      box-shadow: 0 10px 25px -5px rgba(0, 0, 0, 0.05), 0 8px 10px -6px rgba(0, 0, 0, 0.01);
    }

    h2 { 
      text-align: center; 
      margin: 0 0 24px 0; 
      font-weight: 600;
      font-size: 1.5rem;
      letter-spacing: -0.025em;
    }

    .network-info {
      background: var(--bg-color);
      border-radius: var(--radius);
      padding: 20px;
      text-align: center;
      margin-bottom: 24px;
      border: 1px solid var(--border);
    }

    .network-info p {
      margin: 0 0 12px 0;
      font-size: 0.875rem;
      font-weight: 500;
      color: var(--text-muted);
    }

    .qrcode img { 
      width: 140px; 
      height: 140px; 
      border-radius: 8px;
      margin-bottom: 12px;
    }

    .network-info small {
      display: block;
      color: var(--text-muted);
      font-size: 0.8rem;
    }

    code {
      background: #e2e8f0;
      padding: 4px 6px;
      border-radius: 4px;
      font-family: monospace;
      color: var(--text-main);
    }

    .input-group {
      margin-bottom: 16px;
    }

    input[type="text"] { 
      width: 100%; 
      padding: 14px 16px; 
      font-size: 0.95rem; 
      border: 1px solid var(--border);
      border-radius: var(--radius);
      box-sizing: border-box;
      transition: all 0.2s ease;
      font-family: inherit;
      color: var(--text-main);
    }

    input[type="text"]:focus {
      outline: none;
      border-color: var(--accent);
      box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.1);
    }
    
    input[type="text"]::placeholder {
      color: #94a3b8;
    }

    .playlist-check { 
      display: flex; 
      align-items: center; 
      gap: 10px; 
      margin-bottom: 24px;
      cursor: pointer;
    }

    .playlist-check input[type="checkbox"] {
      width: 18px;
      height: 18px;
      accent-color: var(--accent);
      cursor: pointer;
    }

    .playlist-check label { 
      font-size: 0.875rem; 
      color: var(--text-muted);
      cursor: pointer;
      user-select: none;
    }

    .button-group { 
      display: flex; 
      gap: 12px; 
    }

    button { 
      flex: 1; 
      padding: 14px; 
      font-size: 0.95rem; 
      font-weight: 500;
      border: none; 
      border-radius: var(--radius);
      cursor: pointer; 
      transition: all 0.2s ease;
      font-family: inherit;
      display: flex;
      align-items: center;
      justify-content: center;
      gap: 8px;
    }

    .paste-btn { 
      background: var(--bg-color); 
      color: var(--text-main);
      border: 1px solid var(--border);
    }

    .paste-btn:hover { 
      background: #e2e8f0; 
    }

    .download-btn { 
      background: var(--accent); 
      color: white; 
    }

    .download-btn:hover { 
      background: var(--accent-hover); 
    }

    #status { 
      margin-top: 20px; 
      font-size: 0.875rem;
      color: var(--text-muted);
      text-align: center;
      min-height: 20px;
      white-space: pre-wrap;
    }
  </style>
</head>
<body>

  <div class="container">
    <h2>🎵 YouTube to MP3</h2>

    <div class="network-info">
      <p>Scan to open on your phone</p>
      <div class="qrcode">
        <img src="data:image/png;base64,{{ qr_image }}" alt="QR Code">
      </div>
      <small>Or open manually: <code>http://{{ ip_address }}:5000</code></small>
    </div>

    <div class="input-group">
      <input type="text" id="url" placeholder="Paste YouTube URL here..." autocomplete="off" />
    </div>

    <label class="playlist-check">
      <input type="checkbox" id="isPlaylist">
      <span>This is a YouTube PLAYLIST</span>
    </label>

    <div class="button-group">
      <button class="paste-btn" onclick="pasteFromClipboard()">📋 Paste</button>
      <button class="download-btn" onclick="download()">⬇️ Download</button>
    </div>

    <div id="status"></div>
  </div>

  <script>
    async function pasteFromClipboard() {
      try {
        if (!navigator.clipboard || !navigator.clipboard.readText) {
          throw new Error("API missing");
        }
        const text = await navigator.clipboard.readText();
        document.getElementById('url').value = text;
        document.getElementById('status').innerText = '✓ URL pasted from clipboard';
      } catch (err) {
        document.getElementById('status').innerText = '❌ Phone browser blocked clipboard access. Please long-press the text box above and select "Paste".';
      }
    }

    async function safeFetchJson(url, options) {
      const response = await fetch(url, options);
      const text = await response.text();
      let data;
      try {
        data = JSON.parse(text);
      } catch (e) {
        throw new Error("Server error: " + text.substring(0, 100));
      }
      if (!response.ok) {
        throw new Error(data.error || 'Request failed');
      }
      return data;
    }

    async function download() {
      const urlInput = document.getElementById('url');
      const url = urlInput.value.trim();
      const isPlaylist = document.getElementById('isPlaylist').checked;
      
      if (!url) {
        alert('Please enter a YouTube URL');
        return;
      }

      const statusDiv = document.getElementById('status');
      urlInput.value = '';  // clear URL after starting

      try {
        if (isPlaylist) {
          // PLAYLIST: download all as a single ZIP
          statusDiv.innerText = '⏳ Processing playlist... (this may take a while)';
          const data = await safeFetchJson('/download_playlist', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ url: url })
          });
          if (data.download_url) {
            window.location.href = data.download_url;
          }
          statusDiv.innerText = '✅ Playlist ZIP ready!';
        } else {
          // SINGLE VIDEO
          statusDiv.innerText = '⏳ Converting... please wait';
          const data = await safeFetchJson('/download', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ url: url })
          });
          if (data.download_url) {
            window.location.href = data.download_url;
          }
          const fileName = data.filename ? `\\nFile: ${data.filename}` : '';
          statusDiv.innerText = `✅ Success! ${fileName}`;
        }
      } catch (err) {
        statusDiv.innerText = `❌ Error: ${err.message}`;
      }
    }
  </script>
</body>
</html>
"""

@app.route('/')
def index():
    local_ip = get_local_ip()
    full_url = f"http://{local_ip}:5000"
    qr_b64 = generate_qr_base64(full_url)
    return render_template_string(HTML_TEMPLATE, ip_address=local_ip, qr_image=qr_b64)

@app.route('/download', methods=['POST'])
def download_single():
    data = request.get_json()
    url = data.get('url', '').strip()
    if not url:
        return jsonify({'error': 'No URL provided'}), 400
    try:
        mp3_file = download_and_convert(url)
        # URL‑encode the filename to handle ?, &, #, etc.
        encoded_name = quote(mp3_file.name)
        return jsonify({
            'download_url': f'/get_file/{encoded_name}',
            'filename': mp3_file.name
        })
    except PytubeFixError as e:
        app.logger.error(f"YouTube error: {e}")
        return jsonify({'error': f'YouTube error: {e}'}), 500
    except Exception as e:
        app.logger.error(f"Download error: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/download_playlist', methods=['POST'])
def download_playlist():
    data = request.get_json()
    playlist_url = data.get('url', '').strip()
    if not playlist_url:
        return jsonify({'error': 'No URL provided'}), 400

    try:
        playlist = Playlist(playlist_url)
        video_urls = list(playlist.video_urls)
        if not video_urls:
            return jsonify({'error': 'No videos found in this playlist.'}), 404

        # Create a ZIP in memory
        zip_buffer = BytesIO()
        with zipfile.ZipFile(zip_buffer, 'w') as zip_file:
            for idx, vurl in enumerate(video_urls, 1):
                app.logger.info(f"Processing video {idx}/{len(video_urls)}: {vurl}")
                try:
                    mp3_path = download_and_convert(vurl)
                    arcname = f"{idx:02d}_{mp3_path.name}"
                    zip_file.write(mp3_path, arcname=arcname)
                    mp3_path.unlink()  # remove temp file immediately
                except Exception as e:
                    app.logger.warning(f"Failed on video {idx}: {e}")
                    # Continue with next video
        zip_buffer.seek(0)

        # Send the ZIP file
        return send_file(
            zip_buffer,
            as_attachment=True,
            download_name='playlist_mp3s.zip',
            mimetype='application/zip'
        )
    except Exception as e:
        app.logger.error(f"Playlist error: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/get_file/<filename>')
def get_file(filename):
    file_path = TEMP_FOLDER / filename
    if not file_path.exists():
        return "File not found", 404

    # Schedule deletion after 60 seconds to allow retries
    def delete_later():
        time.sleep(60)
        try:
            file_path.unlink(missing_ok=True)
            app.logger.info(f"Deleted {file_path}")
        except Exception as e:
            app.logger.warning(f"Could not delete {file_path}: {e}")

    threading.Thread(target=delete_later, daemon=True).start()

    try:
        return send_file(
            file_path,
            as_attachment=True,
            download_name=filename,
            conditional=True   # supports range requests, helps with resuming
        )
    except BrokenPipeError:
        # Client disconnected – the file will be cleaned up later
        app.logger.info(f"Client disconnected while sending {filename}")
        return "", 204
    except Exception as e:
        app.logger.error(f"Error sending {filename}: {e}")
        return "Error serving file", 500

# ------------------------------------------------------------
# Start the server
# ------------------------------------------------------------
if __name__ == '__main__':
    local_ip = get_local_ip()
    full_url = f"http://{local_ip}:5000"

    print("\n" + "="*60)
    print("📱 SCAN THIS QR CODE WITH YOUR PHONE CAMERA")
    print("="*60)
    try:
        qr = qrcode.QRCode(box_size=2, border=1)
        qr.add_data(full_url)
        qr.print_ascii(invert=True)
    except:
        print(f"Open this URL on your phone: {full_url}")

    print("\n" + "="*60)
    print(f"Server also available at: {full_url}")
    print("Make sure your phone is on the same Wi-Fi network")
    print("Press Ctrl+C to stop the server")
    print("="*60 + "\n")

    webbrowser.open(full_url)
    app.run(host='0.0.0.0', port=5000, debug=False)
