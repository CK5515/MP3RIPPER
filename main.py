import shutil

from pytubefix import YouTube

#code with incorrect file format and weird directory handling??

'''def get_mp3():
    url = input("Enter link -> ")
    print("Converting... please wait")
    mp3 = YouTube(url).streams.get_audio_only().download()
    shutil.move(mp3, r"YouTube_To_Mp3_Converter")
    print("Downloaded and saved")


i = 0
while i < 1:
    get_mp3()'''


# OLD CODE BELOW:

"""from moviepy.editor import *
from pytube import YouTube

def get_mp3():
    url = input("Enter link-> ")
    print("Converting")
    mp4 = YouTube(url).streams.get_lowest_resolution().download() # No point to get_highest_resolution() if you are not interested in video
    mp3 = mp4.split(".mp4", 1)[0] + f".mp3" # Format can be changed by replace .mp3 to .wav for example

    video_clip = VideoFileClip(mp4)
    audio_clip = video_clip.audio
    audio_clip.write_audiofile(mp3)

    audio_clip.close()
    video_clip.close()

    os.remove(mp4)  # Remove video file after conversion
    shutil.move(mp3, r"C:\Folder\To\Save\Mp3s")


i = 0 # lines 23 to 25 can be replaced with get_mp3() for one time run
while i < 1:
    get_mp3() """
    
#localhost webapp version

import os
import shutil
import socket
import webbrowser
from io import BytesIO
from pathlib import Path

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
# Download & convert a single video to MP3
# ------------------------------------------------------------
def download_and_convert(url: str, output_dir: Path = None) -> Path:
    if output_dir is None:
        output_dir = TEMP_FOLDER
    yt = YouTube(url)
    audio_stream = yt.streams.get_audio_only()
    if not audio_stream:
        raise RuntimeError("No audio-only stream found.")
    temp_file = audio_stream.download(output_path=str(output_dir))
    base = Path(temp_file).stem
    mp3_path = output_dir / f"{base}.mp3"
    shutil.move(temp_file, mp3_path)
    return mp3_path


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

    // Helper to safely parse JSON or HTML errors from the server
    async function safeFetchJson(url, options) {
      const response = await fetch(url, options);
      const text = await response.text();
      let data;
      try {
        data = JSON.parse(text);
      } catch (e) {
        throw new Error("Server crashed or returned invalid data: " + text.substring(0, 100));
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
          // =======================
          //  PLAYLIST LOGIC
          // =======================
          statusDiv.innerText = '⏳ Fetching playlist videos...';
          
          const pData = await safeFetchJson('/get_playlist', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ url: url })
          });

          const videos = pData.videos;
          
          for (let i = 0; i < videos.length; i++) {
            statusDiv.innerText = `⏳ Converting video ${i+1} of ${videos.length}...\\n(Allow multiple downloads if prompted)`;
            
            try {
              const data = await safeFetchJson('/download', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ url: videos[i] })
              });
              
              if (data.download_url) {
                const a = document.createElement('a');
                a.href = data.download_url;
                a.download = data.filename;
                document.body.appendChild(a);
                a.click();
                a.remove();
              }
            } catch (err) {
              console.error('Failed on video', i+1, err);
            }
            
            await new Promise(r => setTimeout(r, 1000));
          }
          statusDiv.innerText = `✅ Success! Processed ${videos.length} videos.`;

        } else {
          // =======================
          //  SINGLE VIDEO LOGIC
          // =======================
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
        return jsonify({
            'download_url': f'/get_file/{mp3_file.name}',
            'filename': mp3_file.name
        })
    except PytubeFixError as e:
        return jsonify({'error': f'YouTube error: {e}'}), 500
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/get_playlist', methods=['POST'])
def get_playlist_videos():
    data = request.get_json()
    url = data.get('url', '').strip()
    if not url:
        return jsonify({'error': 'No URL provided'}), 400
    try:
        playlist = Playlist(url)
        videos = list(playlist.video_urls)
        if not videos:
            return jsonify({'error': 'No videos found in this playlist.'}), 404
        return jsonify({'videos': videos})
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/get_file/<filename>')
def get_file(filename):
    file_path = TEMP_FOLDER / filename
    if not file_path.exists():
        return "File not found", 404
        
    @after_this_request
    def delete_file(response):
        try:
            file_path.unlink()
        except Exception:
            pass
        return response
        
    return send_file(file_path, as_attachment=True, download_name=filename)

# ------------------------------------------------------------
# Start the server
# ------------------------------------------------------------
if __name__ == '__main__':
    local_ip = get_local_ip()
    full_url = f"http://{local_ip}:5000"

    print("\n" + "="*60)
    print("📱 SCAN THIS QR CODE WITH YOUR PHONE CAMERA")
    print("="*60)
    # ASCII QR in terminal (requires qrcode)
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
