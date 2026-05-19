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
from pathlib import Path
import qrcode
from io import BytesIO
import base64

from flask import Flask, render_template_string, request, send_file, after_this_request
from pytubefix import YouTube
from pytubefix.exceptions import PytubeFixError

app = Flask(__name__)

TEMP_FOLDER = Path("temp_downloads")
TEMP_FOLDER.mkdir(exist_ok=True)

HTML_TEMPLATE = """
<!DOCTYPE html>
<html>
<head>
    <title>YouTube to MP3</title>
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <style>
        body { font-family: sans-serif; max-width: 500px; margin: 50px auto; padding: 20px; }
        input, button { width: 100%; padding: 12px; margin: 8px 0; font-size: 16px; }
        button { background: #4CAF50; color: white; border: none; cursor: pointer; }
        #status { margin-top: 20px; white-space: pre-wrap; background: #f4f4f4; padding: 10px; }
        .info { background: #e3f2fd; padding: 12px; border-radius: 8px; margin-bottom: 20px; font-size: 14px; word-break: break-all; }
        .qrcode { text-align: center; margin: 20px 0; }
        .qrcode img { max-width: 200px; height: auto; border: 1px solid #ccc; padding: 10px; background: white; }
    </style>
</head>
<body>
    <h2>🎵 YouTube to MP3</h2>
    <div class="info">
        <strong>📱 Scan this QR code with your phone camera:</strong>
    </div>
    <div class="qrcode">
        <img src="data:image/png;base64,{{ qr_image }}" alt="QR Code">
    </div>
    <div class="info">
        <small>Or manually open: <code>http://{{ ip_address }}:5000</code></small>
    </div>
    <p>Enter YouTube URL and click Download. The MP3 file will be saved to <strong>this device</strong>.</p>
    <input type="text" id="url" placeholder="https://youtube.com/watch?v=..." />
    <button onclick="download()">Download</button>
    <div id="status">Ready</div>

    <script>
        async function download() {
            const url = document.getElementById('url').value;
            if (!url) return alert('Enter a URL');
            const statusDiv = document.getElementById('status');
            statusDiv.innerText = '⏳ Converting... please wait (may take a while)';
            try {
                const response = await fetch('/download', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ url: url })
                });
                const data = await response.json();
                if (response.ok) {
                    window.location.href = data.download_url;
                    statusDiv.innerText = `✅ Download started! File: ${data.filename}`;
                } else {
                    statusDiv.innerText = `❌ Error: ${data.error}`;
                }
            } catch (err) {
                statusDiv.innerText = `❌ Network error: ${err.message}`;
            }
        }
    </script>
</body>
</html>
"""

def generate_qr_base64(url: str) -> str:
    """Generate QR code as base64 string for embedding in HTML."""
    qr = qrcode.QRCode(box_size=10, border=2)
    qr.add_data(url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    buffered = BytesIO()
    img.save(buffered, format="PNG")
    return base64.b64encode(buffered.getvalue()).decode()

def print_terminal_qr(url: str):
    """Print QR code to terminal using ASCII blocks (requires qrcode terminal)."""
    try:
        import subprocess
        # Use qrencode if available (better terminal output)
        subprocess.run(['qrencode', '-t', 'ANSI256', url], check=False)
    except FileNotFoundError:
        # Fallback: simple text QR using qrcode module's console output
        qr = qrcode.QRCode(box_size=2, border=1)
        qr.add_data(url)
        qr.print_ascii(invert=True)

def download_and_convert(url: str) -> Path:
    yt = YouTube(url)
    audio_stream = yt.streams.get_audio_only()
    if not audio_stream:
        raise RuntimeError("No audio-only stream found.")
    
    temp_file = audio_stream.download(output_path=str(TEMP_FOLDER))
    base = Path(temp_file).stem
    mp3_path = TEMP_FOLDER / f"{base}.mp3"
    shutil.move(temp_file, mp3_path)
    return mp3_path

@app.route('/')
def index():
    hostname = socket.gethostname()
    local_ip = socket.gethostbyname(hostname)
    full_url = f"http://{local_ip}:5000"
    qr_b64 = generate_qr_base64(full_url)
    return render_template_string(HTML_TEMPLATE, ip_address=local_ip, qr_image=qr_b64)

@app.route('/download', methods=['POST'])
def download():
    data = request.get_json()
    url = data.get('url', '').strip()
    if not url:
        return {'error': 'No URL provided'}, 400
    
    try:
        mp3_file = download_and_convert(url)
        return {
            'download_url': f'/get_file/{mp3_file.name}',
            'filename': mp3_file.name
        }
    except PytubeFixError as e:
        return {'error': f'YouTube error: {e}'}, 500
    except Exception as e:
        return {'error': str(e)}, 500

@app.route('/get_file/<filename>')
def get_file(filename):
    file_path = TEMP_FOLDER / filename
    if not file_path.exists():
        return "File not found", 404
    
    @after_this_request
    def delete_file(response):
        try:
            os.remove(file_path)
        except Exception:
            pass
        return response
    
    return send_file(file_path, as_attachment=True, download_name=filename)

if __name__ == '__main__':
    hostname = socket.gethostname()
    local_ip = socket.gethostbyname(hostname)
    full_url = f"http://{local_ip}:5000"
    
    print("\n" + "="*60)
    print("📱 SCAN THIS QR CODE WITH YOUR PHONE CAMERA")
    print("="*60)
    # Try to print a nice QR code in terminal
    try:
        qr = qrcode.QRCode(box_size=2, border=1)
        qr.add_data(full_url)
        qr.print_ascii(invert=True)
    except:
        print(f"Open this URL on your phone: {full_url}")
    
    print("\n" + "="*60)
    print(f"Server also available at: {full_url}")
    print("Press Ctrl+C to stop the server")
    print("="*60 + "\n")
    
    webbrowser.open(full_url)
    app.run(host='0.0.0.0', port=5000, debug=False)
