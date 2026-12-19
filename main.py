import base64
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import uuid
import webbrowser
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from io import BytesIO
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse
from urllib.request import Request, urlopen

import qrcode
import yt_dlp
from flask import Flask, jsonify, render_template_string, request, send_file
from werkzeug.serving import make_server

app = Flask(__name__)

APP_ID = "youtube-to-mp3-converter"
BASE_DIR = Path(__file__).resolve().parent
TEMP_FOLDER = BASE_DIR / "temp_downloads"
TEMP_FOLDER.mkdir(exist_ok=True)
COOKIES_FILE = BASE_DIR / "cookies.txt"          # optional, see README
POT_SERVER_DIR = BASE_DIR / "bgutil-ytdlp-pot-provider" / "server"
SHUTDOWN_TOKEN = secrets.token_urlsafe(16)
SERVER = None
SUBPROCESS_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0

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


class NoMatch(Exception):
    """The video didn't pass the duration check (wrong song)."""


def safe_name(name: str) -> str:
    return yt_dlp.utils.sanitize_filename(name, restricted=False)[:180].strip() or "audio"


def guess_artist_title(info: dict):
    """Artist and title for the tags. YouTube Music uploads have real
    artist/track fields; for ordinary videos, split "Artist - Title" and
    fall back to the channel name."""
    title = info.get("track") or info.get("title") or ""
    artist = ", ".join(info.get("artists") or []) or info.get("artist") or info.get("creator")
    if artist:
        return artist, title
    m = re.match(r"^\s*(.+?)\s+[-\u2013\u2014|]\s+(.+)$", title)
    if m and not info.get("track"):
        artist, title = m.groups()
        # Drop "(Official Video)", "[Lyrics]", "(HD)" ... from the song title
        title = re.sub(r"\s*[\(\[][^\)\]]*\b(official|lyrics?|audio|video|visuali[sz]er|hd|4k|hq)\b[^\)\]]*[\)\]]",
                       "", title, flags=re.I).strip() or title
        return artist.strip(), title
    channel = info.get("uploader") or info.get("channel") or ""
    channel = re.sub(r"(\s*-\s*Topic|VEVO)$", "", channel).strip()
    return channel or None, title


def fetch_cover(url: str, dest: Path):
    """Download a cover image (e.g. Spotify album art); None if it fails."""
    try:
        data = urlopen(Request(url, headers={"User-Agent": BROWSER_UA}), timeout=20).read()
        dest.write_bytes(data)
        return dest
    except Exception as e:
        app.logger.warning(f"Cover download failed ({url}): {e}")
        return None


def encode_mp3(src: Path, dst: Path, meta: dict, cover: Path = None):
    """Encode to MP3 with ID3 tags and, if given, embedded front-cover art
    (centre-cropped to a square, as music players show it)."""
    cmd = [FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-i", str(src)]
    if cover:
        cmd += ["-i", str(cover), "-map", "0:a", "-map", "1:v",
                "-c:v", "mjpeg", "-q:v", "2", "-pix_fmt", "yuvj420p",
                "-vf", "crop='min(iw,ih)':'min(iw,ih)',scale='min(iw,1000)':-2",
                "-disposition:v", "attached_pic",
                "-metadata:s:v", "title=Album cover", "-metadata:s:v", "comment=Cover (front)"]
    else:
        cmd += ["-vn"]
    cmd += ["-map_metadata", "-1", "-c:a", "libmp3lame",
            "-q:a", "2", "-compression_level", "7", "-id3v2_version", "3"]
    for k, v in meta.items():
        if v:
            cmd += ["-metadata", f"{k}={v}"]
    cmd.append(str(dst))
    # Low priority so encodes never starve the download/JS-challenge side
    return subprocess.run(cmd, capture_output=True, text=True,
                          preexec_fn=(lambda: os.nice(10)) if os.name == "posix" else None)


def download_mp3(url: str, output_dir: Path, prefix: str = "",
                 album: str = None, track: int = None, name: str = None,
                 tags: dict = None, expected_duration: float = None,
                 cover_url: str = None) -> Path:
    """Download one video's best audio stream and convert it to a real MP3.

    The yt-dlp part (network + JS challenge) is limited by YTDLP_SLOTS so
    YouTube doesn't rate-limit us; the CPU-heavy MP3 encode runs outside
    that limit so encodes overlap with the next downloads.
    """
    opts = base_ydl_opts()
    opts.update({
        "format": "bestaudio/best",
        "noplaylist": True,
        # Video thumbnail for the cover art (unless a better cover is given)
        "writethumbnail": not cover_url,
        "outtmpl": str(output_dir / f"{prefix}%(title).150B [%(id)s].%(ext)s"),
    })
    if name:
        # Fixed file name (Spotify tracks): escape % so yt-dlp keeps it literal
        opts["outtmpl"] = str(output_dir / safe_name(prefix + name)).replace("%", "%%") + ".%(ext)s"
    if expected_duration:
        # Reject covers/remixes/long videos *before* downloading anything
        tolerance = max(8, expected_duration * 0.07)

        def duration_filter(info, *, incomplete=False):
            d = info.get("duration")
            if d and abs(d - expected_duration) > tolerance:
                return f"duration {d}s != expected {expected_duration:.0f}s"
            return None
        opts["match_filter"] = duration_filter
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
                                      "removed", "copyright", "age-restricted",
                                      "confirm your age")):
                break
            app.logger.warning(f"Attempt {attempt + 1} failed for {url}: {msg}")
            time.sleep(2)
    if info is None:
        raise RuntimeError(clean_error(last_err))
    if not info.get("requested_downloads"):
        raise NoMatch(url)

    src = Path(info["requested_downloads"][0]["filepath"])
    dst = src.with_suffix(".mp3")
    artist, title = guess_artist_title(info)
    meta = {
        "title": title,
        "artist": artist,
        "album": album or info.get("album"),
        "track": str(track) if track else None,
        "date": (info.get("upload_date") or "")[:4] or None,
        "comment": info.get("webpage_url"),
    }
    meta.update({k: v for k, v in (tags or {}).items() if v})

    thumbs = [Path(t["filepath"]) for t in info.get("thumbnails") or [] if t.get("filepath")]
    cover = fetch_cover(cover_url, src.with_suffix(".cover")) if cover_url else None
    cover = cover or next((t for t in thumbs if t.exists()), None)
    result = encode_mp3(src, dst, meta, cover)
    if cover and (result.returncode != 0 or not dst.exists()):
        # A broken image must never cost us the song: retry without art
        app.logger.warning(f"Cover art failed for {url}: {result.stderr.strip()[-200:]}")
        result = encode_mp3(src, dst, meta)
    for f in thumbs + ([cover] if cover else []):
        f.unlink(missing_ok=True)
    if result.returncode != 0 or not dst.exists():
        raise RuntimeError(f"MP3 conversion failed: {result.stderr.strip()[-200:]}")
    src.unlink(missing_ok=True)
    return dst


def clean_error(e) -> str:
    msg = str(e).replace("ERROR: ", "")
    if "Sign in to confirm you" in msg and "age" not in msg:
        msg += (" — YouTube is asking for verification. Put a cookies.txt "
                "next to main.py or set up the PO-token server (see README).")
    return msg[:300]


# YouTube "Mix" / radio lists (list=RD...) are auto-generated and nearly
# endless, so only take the first few songs of one. RDCLAK... lists are
# real YouTube Music playlists, not mixes.
MIX_LIMIT = 50


def list_id(url: str) -> str:
    return (parse_qs(urlparse(url).query).get("list") or [""])[0]


def is_mix(url: str) -> bool:
    lid = list_id(url)
    return lid.startswith("RD") and not lid.startswith("RDCLAK")


def is_youtube_video_link(url: str) -> bool:
    """True for links that point at one specific YouTube video."""
    p = urlparse(url if "://" in url else "https://" + url)
    host = p.netloc.lower()
    if host.endswith("youtu.be"):
        return True
    if "youtube" not in host:
        return False
    return ("v" in parse_qs(p.query)
            or re.match(r"/(shorts|live|embed)/[\w-]+", p.path) is not None)


def flat_extract(url: str) -> dict:
    """Fast flat extraction: only gets IDs/titles, no per-video requests."""
    opts = base_ydl_opts()
    opts.update({"extract_flat": "in_playlist", "skip_download": True})
    if is_mix(url):
        opts["playlistend"] = MIX_LIMIT
    with yt_dlp.YoutubeDL(opts) as ydl:
        return ydl.extract_info(url, download=False)


def is_playlist_info(info: dict) -> bool:
    return info.get("_type") in ("playlist", "multi_video") or info.get("entries") is not None


def playlist_urls(info: dict, depth: int = 0, seen: set = None) -> list:
    """Video URLs of a flat-extracted playlist. Nested lists (e.g. the
    Videos / Shorts / Live tabs of a channel page, or the playlists on a
    /playlists page) are opened one level deep."""
    seen = set() if seen is None else seen
    urls = []
    for entry in info.get("entries") or []:
        if not entry or entry.get("title") in ("[Private video]", "[Deleted video]"):
            continue
        ie = entry.get("ie_key")
        if entry.get("_type") == "playlist" or ie == "YoutubeTab":
            if entry.get("entries") is not None:
                # Already expanded inline by yt-dlp (channel home page tabs)
                urls += playlist_urls(entry, depth, seen)
            elif depth < 1 and entry.get("url"):
                try:
                    urls += playlist_urls(flat_extract(entry["url"]), depth + 1, seen)
                except Exception as e:
                    app.logger.warning(f"Skipping sub-list {entry['url']}: {e}")
            continue
        vid = entry.get("id")
        if ie == "Youtube" and vid:
            url = f"https://www.youtube.com/watch?v={vid}"
        else:
            url = entry.get("url") or entry.get("webpage_url")
            if not url and vid:
                url = f"https://www.youtube.com/watch?v={vid}"
        key = vid or url
        if url and key not in seen:
            seen.add(key)
            urls.append(url)
    return urls


def list_playlist(url: str, info: dict = None):
    info = info or flat_extract(url)
    return info.get("title") or "playlist", playlist_urls(info)



# Load yt-dlp's extractors/plugins once now; doing it lazily from several
# download threads at once makes the plugins register twice (noisy errors).
with yt_dlp.YoutubeDL({"quiet": True}):
    pass


# ------------------------------------------------------------
# Spotify: read the track list, then find each song on YouTube Music
# (Spotify audio itself is DRM-protected and can't be downloaded)
# ------------------------------------------------------------
SPOTIFY_RE = re.compile(
    r"(?:open\.spotify\.com/(?:intl-[\w-]+/)?(?:embed/)?|spotify:)(playlist|album|track)[/:]([A-Za-z0-9]+)")
BROWSER_UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/140.0 Safari/537.36")


def is_spotify(url: str) -> bool:
    return bool(SPOTIFY_RE.search(url))


def spotify_tracks(url: str) -> dict:
    """Read a Spotify playlist/album/track from its public embed page (no login)."""
    m = SPOTIFY_RE.search(url)
    if not m:
        raise RuntimeError("That isn't a Spotify playlist, album or song link.")
    kind, sid = m.groups()
    req = Request(f"https://open.spotify.com/embed/{kind}/{sid}",
                  headers={"User-Agent": BROWSER_UA, "Accept-Language": "en"})
    try:
        html = urlopen(req, timeout=20).read().decode("utf-8", "replace")
        data = re.search(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>',
                         html, re.S).group(1)
        entity = json.loads(data)["props"]["pageProps"]["state"]["data"]["entity"]
    except Exception as e:
        raise RuntimeError("Couldn't read that Spotify link (is it public?).") from e

    def split_artists(text):
        return [a.strip() for a in (text or "").replace("\xa0", " ").split(",") if a.strip()]

    name = entity.get("name") or entity.get("title") or "Spotify"
    # Album art (largest size). Only for albums and single songs: a playlist's
    # cover isn't the songs' art, so those use the YouTube Music thumbnail.
    images = (entity.get("visualIdentity") or {}).get("image") or []
    cover = max(images, key=lambda i: i.get("maxWidth") or 0)["url"] if images else None
    if kind == "track":
        tracks = [{"title": entity.get("title") or name,
                   "artists": [a["name"] for a in entity.get("artists") or []],
                   "duration": (entity.get("duration") or 0) / 1000, "cover": cover}]
    else:
        tracks = [{"title": t.get("title"), "artists": split_artists(t.get("subtitle")),
                   "duration": (t.get("duration") or 0) / 1000,
                   "cover": cover if kind == "album" else None}
                  for t in entity.get("trackList") or [] if t.get("title")]
    return {
        "kind": kind, "name": name, "tracks": tracks,
        "album_artist": ", ".join(split_artists(entity.get("subtitle"))) if kind == "album" else None,
        # The public embed only lists the first 100 tracks of a playlist
        "maybe_truncated": kind == "playlist" and len(tracks) >= 100,
    }


def search_ids(query: str, n: int = 3):
    """Yield video IDs for a search: YouTube Music "Songs" first, and plain
    YouTube only if none of those matched (generator, so it's lazy)."""
    opts = base_ydl_opts()
    opts.update({"extract_flat": True, "skip_download": True, "playlistend": n})
    seen = set()
    for search in (f"https://music.youtube.com/search?q={quote(query)}#songs",
                   f"ytsearch{n}:{query}"):
        try:
            with YTDLP_SLOTS, yt_dlp.YoutubeDL(opts) as ydl:
                res = ydl.extract_info(search, download=False)
        except Exception as e:
            app.logger.warning(f"Search failed ({search}): {e}")
            continue
        for e in res.get("entries") or []:
            if e and e.get("id") and e["id"] not in seen:
                seen.add(e["id"])
                yield e["id"]


def download_spotify_track(t: dict, output_dir: Path, prefix: str, album: str,
                           track_no: int = None, album_artist: str = None) -> Path:
    artists = ", ".join(t["artists"])
    # "(feat. X)" / "- Remastered 2011" style suffixes hurt search more than help
    core_title = re.sub(r"\s*[\(\[](feat|with|ft)\.?[^\)\]]*[\)\]]", "", t["title"], flags=re.I)
    core_title = re.sub(r"\s+-\s+.*(remaster|version|edit|mono|stereo).*$", "", core_title, flags=re.I)
    query = f"{t['artists'][0] if t['artists'] else ''} {core_title}".strip()
    tags = {"title": t["title"], "artist": artists, "album": album,
            "album_artist": album_artist, "track": str(track_no) if track_no else None}
    name = f"{artists} - {t['title']}" if artists else t["title"]
    last_err = None
    for vid in search_ids(query):
        try:
            return download_mp3(f"https://www.youtube.com/watch?v={vid}", output_dir, prefix,
                                name=name, tags=tags, expected_duration=t["duration"] or None,
                                cover_url=t.get("cover"))
        except NoMatch:
            continue
        except Exception as e:          # e.g. age-restricted upload: try the next one
            last_err = e
            app.logger.warning(f"Candidate {vid} for “{name}” failed: {e}")
    reason = f" (last error: {last_err})" if last_err else ""
    raise RuntimeError(f"No matching song found on YouTube for “{name}”{reason}")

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
        "filename": None, "notice": None, "created": time.time(),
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


def run_batch(job, title, tasks, notice=None):
    """Run download tasks in parallel and ZIP the results.

    tasks: list of (index, label, zero-arg callable returning an MP3 Path).
    """
    job_dir = TEMP_FOLDER / job["id"]
    update(job, state="downloading", total=len(tasks), notice=notice,
           message=f"Downloading {len(tasks)} songs...")
    results = []
    with ThreadPoolExecutor(max_workers=ENCODERS) as pool:
        futures = {pool.submit(fn): (i, label) for i, label, fn in tasks}
        for fut in as_completed(futures):
            i, label = futures[fut]
            try:
                results.append(fut.result())
                with JOBS_LOCK:
                    job["done"] += 1
            except Exception as e:
                app.logger.warning(f"Item {i} failed: {e}")
                with JOBS_LOCK:
                    job["failed"].append({"index": i, "url": label, "error": str(e)})

    if not results:
        raise RuntimeError("Every song failed. "
                           + (job["failed"][0]["error"] if job["failed"] else ""))

    update(job, state="zipping", message="Creating ZIP...")
    zip_path = job_dir / f"{safe_name(title) or 'playlist'}.zip"
    # MP3 is already compressed; ZIP_STORED makes zipping near-instant
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_STORED) as zf:
        for p in sorted(results):
            zf.write(p, arcname=p.name)
            p.unlink()
    update(job, state="done", file=str(zip_path), filename=zip_path.name, message="Done")


def run_playlist(job, url, info=None):
    (TEMP_FOLDER / job["id"]).mkdir()
    try:
        update(job, kind="playlist", state="listing", message="Reading playlist...")
        title, urls = list_playlist(url, info)
        if not urls:
            raise RuntimeError("No downloadable videos found in this playlist.")
        job_dir = TEMP_FOLDER / job["id"]
        width = max(2, len(str(len(urls))))
        tasks = [(i, u, (lambda u=u, i=i: download_mp3(u, job_dir, f"{i:0{width}d} - ", title, i)))
                 for i, u in enumerate(urls, 1)]
        run_batch(job, title, tasks)
    except Exception as e:
        app.logger.error(f"Playlist failed: {e}")
        update(job, state="error", message=clean_error(e))


def run_youtube(job, url, want_playlist=False):
    """Work out whether a link is one video or a playlist/channel, then run it.

    - Box ticked: always the whole playlist (e.g. watch?v=X&list=PL...).
    - A link to one specific video: just that video (a Mix is never expanded
      unless asked for).
    - Anything else (playlist, album, channel, channel tab, other sites):
      ask yt-dlp what it is.
    """
    if want_playlist:
        return run_playlist(job, url)
    if is_youtube_video_link(url):
        return run_single(job, url)
    update(job, state="listing", message="Checking link...")
    try:
        info = flat_extract(url)
    except Exception as e:
        # Let the normal single-video path produce the real error message
        app.logger.warning(f"Link probe failed, trying as single video: {e}")
        return run_single(job, url)
    if is_playlist_info(info):
        return run_playlist(job, url, info)
    return run_single(job, url)


def run_spotify(job, url):
    job_dir = TEMP_FOLDER / job["id"]
    job_dir.mkdir()
    try:
        update(job, state="listing", message="Reading Spotify link...")
        sp = spotify_tracks(url)
        tracks = sp["tracks"]
        if not tracks:
            raise RuntimeError("No songs found at that Spotify link.")
        is_album = sp["kind"] == "album"
        album = sp["name"] if sp["kind"] != "track" else None

        if sp["kind"] == "track":
            update(job, state="downloading", total=1, message="Finding song on YouTube...")
            path = download_spotify_track(tracks[0], job_dir, "", album=None)
            update(job, state="done", done=1, file=str(path), filename=path.name, message="Done")
            return

        width = max(2, len(str(len(tracks))))
        tasks = []
        for i, t in enumerate(tracks, 1):
            label = f"{', '.join(t['artists'])} - {t['title']}"
            fn = (lambda t=t, i=i: download_spotify_track(
                t, job_dir, f"{i:0{width}d} - ", album,
                track_no=i if is_album else None, album_artist=sp["album_artist"]))
            tasks.append((i, label, fn))
        notice = ("Spotify only shares the first 100 songs of a playlist without "
                  "logging in, so longer playlists are cut off at 100."
                  if sp["maybe_truncated"] else None)
        run_batch(job, sp["name"], tasks, notice)
    except Exception as e:
        app.logger.error(f"Spotify job failed: {e}")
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
def configure_stdio():
    """Avoid crashes when running headless (e.g., pythonw.exe) or on cp1252."""
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name, None)
        if stream is None:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8", errors="replace"))
        elif hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def get_app_version() -> str:
    try:
        res = subprocess.run(
            ["git", "-C", str(BASE_DIR), "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, timeout=5,
            creationflags=SUBPROCESS_FLAGS,
        )
        if res.returncode == 0 and res.stdout.strip():
            return res.stdout.strip()
    except Exception:
        pass
    return "unknown"


def load_update_notice():
    raw = os.environ.get("MP3_UPDATE_STATUS_JSON", "").strip()
    if not raw:
        return None
    try:
        data = json.loads(raw)
        if isinstance(data, dict) and data.get("message"):
            kind = data.get("kind") if data.get("kind") in ("updated", "warning", "error") else "updated"
            return {"kind": kind, "message": str(data["message"])}
    except Exception:
        pass
    return None


APP_VERSION = get_app_version()
UPDATE_NOTICE = load_update_notice()


def is_local_request() -> bool:
    return request.remote_addr in ("127.0.0.1", "::1", get_local_ip())


def start_pot_server():
    main_ts = POT_SERVER_DIR / "src" / "main.ts"
    modules = POT_SERVER_DIR / "node_modules"
    deno = shutil.which("deno") or str(Path.home() / ".deno" / "bin" / ("deno.exe" if os.name == "nt" else "deno"))
    if not main_ts.exists() or not modules.is_dir() or not Path(deno).exists():
        return None
    try:
        # Command as documented by bgutil-ytdlp-pot-provider for Deno
        proc = subprocess.Popen(
            [deno, "run", "--allow-env", "--allow-net", "--allow-ffi=.",
             "--allow-read=.", "../src/main.ts"],
            cwd=str(modules),
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=SUBPROCESS_FLAGS,
        )
        print("✓ PO-token server started (bgutil, port 4416)")
        return proc
    except Exception as e:
        print(f"Could not start PO-token server: {e}")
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
  <link rel="icon" type="image/png" href="/static/icon.png">
  <link rel="shortcut icon" href="/static/icon.ico">
  <link href="https://fonts.googleapis.com/css2?family=Pixelify+Sans:wght@400;600&display=swap" rel="stylesheet">
  <style>
    :root {
      --ink: #0b2a4a;
      --ink-soft: #2a5078;
      --glass: rgba(235, 245, 255, 0.52);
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
    /* Pixel drop shadow drawn as a separate layer: a CSS `filter` on an
       ancestor would stop backdrop-filter from blurring the page behind. */
    .window { position: relative; max-width: 460px; width: 100%; }
    .window::before {
      content: ""; position: absolute; inset: 0; transform: translate(6px, 6px);
      background: rgba(11, 42, 74, 0.35); clip-path: var(--corners);
    }
    .container {
      position: relative;
      clip-path: var(--corners);
      background:
        linear-gradient(180deg, rgba(255,255,255,0.55) 0, rgba(255,255,255,0.25) 44%, rgba(255,255,255,0.10) 44%, rgba(170,215,250,0.28) 100%),
        var(--glass);
      -webkit-backdrop-filter: blur(16px) saturate(150%) brightness(1.08);
      backdrop-filter: blur(16px) saturate(150%) brightness(1.08);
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
      position: relative;
      display: flex; align-items: center; justify-content: center; gap: 10px;
      margin: 0 -28px 22px; padding: 30px 56px 14px;
      border-bottom: var(--px) solid rgba(255,255,255,0.6);
    }
    .stop-btn {
      position: absolute; right: 16px; top: 22px;
      flex: none; width: 34px; height: 34px; padding: 0;
      font-size: 1.25rem; line-height: 1; color: #fff;
      text-shadow: 1px 1px 0 #7a1212;
      background: linear-gradient(180deg, #ff9d94 0 18%, #e85548 18% 50%, #c62828 50% 80%, #df493d 80% 100%);
      box-shadow: inset 0 0 0 var(--px) #8f1d1d, inset 0 var(--px) 0 var(--px) rgba(255,255,255,0.35);
    }
    .update-banner {
      display: flex; align-items: flex-start; gap: 10px;
      margin-bottom: 16px; padding: 10px 12px; font-size: 0.92rem; line-height: 1.3;
      clip-path: var(--corners-sm);
    }
    .update-banner.updated {
      background: rgba(215, 248, 198, 0.88);
      box-shadow: inset 0 0 0 var(--px) rgba(58, 152, 42, 0.7);
      color: #164810;
    }
    .update-banner.warning, .update-banner.error {
      background: rgba(255, 241, 196, 0.9);
      box-shadow: inset 0 0 0 var(--px) rgba(204, 138, 22, 0.75);
      color: #5c3a00;
    }
    .update-banner span { flex: 1; }
    .banner-close {
      flex: none; width: 24px; height: 24px; padding: 0;
      font-size: 0.95rem; line-height: 1; color: inherit;
      background: rgba(255,255,255,0.55);
      box-shadow: inset 0 0 0 2px rgba(0,0,0,0.18);
    }
    h2 {
      margin: 0; font-weight: 600; font-size: 1.7rem; letter-spacing: 1px; color: #fff;
      text-shadow: 2px 2px 0 #1d5fa8, 4px 4px 0 rgba(11,42,74,0.35);
    }

    .panel {
      clip-path: var(--corners-sm);
      background: rgba(255,255,255,0.55);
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

    /* ---------- source tabs ---------- */
    .tabs { display: flex; gap: 10px; margin-bottom: 14px; }
    .tab {
      flex: 1; padding: 10px; font-size: 1.05rem; color: var(--ink-soft);
      background: linear-gradient(180deg, rgba(255,255,255,0.85) 0 48%, rgba(225,238,250,0.85) 48% 100%);
      box-shadow: inset 0 0 0 var(--px) rgba(127,182,230,0.8);
    }
    .tab.active { color: #fff; text-shadow: 2px 2px 0 rgba(0,0,0,0.25); }
    .tab.active[data-src="youtube"] {
      background: linear-gradient(180deg, #c9ecff 0 12%, #7cc8ff 12% 48%, #2f95ea 48% 76%, #4fb2ff 76% 100%);
      box-shadow: inset 0 0 0 var(--px) #1d6fc0;
    }
    .tab.active[data-src="spotify"] {
      background: linear-gradient(180deg, #d8f8b8 0 12%, #96e06a 12% 48%, #3fae2a 48% 76%, #5cc842 76% 100%);
      box-shadow: inset 0 0 0 var(--px) #2a7d1c;
    }
    .hint { display: none; margin: 0 0 22px; font-size: 1rem; color: var(--ink); text-shadow: 0 1px 0 rgba(255,255,255,0.6); }
    body.spotify .hint { display: block; }
    body.spotify .playlist-check { display: none; }
    body.spotify .download-btn {
      text-shadow: 2px 2px 0 #24701a;
      background: linear-gradient(180deg, #d8f8b8 0 12%, #96e06a 12% 48%, #3fae2a 48% 76%, #5cc842 76% 100%);
      box-shadow: inset 0 0 0 var(--px) #2a7d1c, inset 0 var(--px) 0 var(--px) rgba(255,255,255,0.45);
    }
    .input-group { margin-bottom: 16px; }
    input[type="text"] {
      width: 100%; padding: 14px 16px; font-size: 1.05rem; font-family: inherit; color: var(--ink);
      border: none; outline: none; clip-path: var(--corners-sm);
      background: rgba(255,255,255,0.85);
      box-shadow: inset 0 0 0 var(--px) rgba(70,140,210,0.55), inset var(--px) var(--px) 0 var(--px) rgba(11,42,74,0.12);
    }
    input[type="text"]:focus {
      background: rgba(255,255,255,0.9);
      box-shadow: inset 0 0 0 var(--px) #3aa0f0, inset var(--px) var(--px) 0 var(--px) rgba(58,160,240,0.25);
    }
    input[type="text"]::placeholder { color: #6b8db0; }

    .playlist-check { display: none; align-items: center; gap: 12px; margin-bottom: 22px; cursor: pointer; }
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
    .playlist-check.show { display: flex; }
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
    <div class="titlebar">
      <h2>🎵 Music RIPPER</h2>
      {% if is_local %}
      <button class="stop-btn" id="stopBtn" title="Stop server" aria-label="Stop server" onclick="stopServer()">×</button>
      {% endif %}
    </div>

    {% if update_notice %}
    <div class="update-banner {{ update_notice.kind }}" id="updateBanner">
      <span>{{ update_notice.message }}</span>
      <button class="banner-close" title="Dismiss" aria-label="Dismiss" onclick="dismissNotice()">×</button>
    </div>
    {% endif %}

    <div class="network-info panel">
      <p>Scan to open on your phone</p>
      <div class="qrcode"><img src="data:image/png;base64,{{ qr_image }}" alt="QR Code"></div>
      <small>Or open manually: <code>http://{{ ip_address }}:{{ port }}</code></small>
    </div>

    <div class="tabs">
      <button class="tab active" data-src="youtube" onclick="setTab('youtube')">YouTube</button>
      <button class="tab" data-src="spotify" onclick="setTab('spotify')">Spotify</button>
    </div>

    <div class="input-group">
      <input type="text" id="url" placeholder="Paste YouTube URL here..." autocomplete="off" />
    </div>

    <label class="playlist-check">
      <input type="checkbox" id="isPlaylist">
      <span>This video is part of a playlist. Download the WHOLE playlist as ZIP</span>
    </label>

    <div class="button-group">
      <button class="download-btn" id="dlBtn" onclick="download()">Download</button>
    </div>

    <div class="progress" id="progress"><div id="bar"></div></div>
    <div id="status"></div>
    <div id="getFile"><a id="getFileLink" href="#">Download didn't start? Tap here</a></div>
  </div></div>

  <script>
    const $ = id => document.getElementById(id);

    let source = 'youtube';
    const PLACEHOLDER = {
      youtube: 'Paste YouTube URL here...',
      spotify: 'Paste Spotify URL here...'
    };
    function setTab(src) {
      source = src;
      document.querySelectorAll('.tab').forEach(t => t.classList.toggle('active', t.dataset.src === src));
      document.body.classList.toggle('spotify', src === 'spotify');
      $('url').placeholder = PLACEHOLDER[src];
    }

    $('url').addEventListener('input', () => {
      const u = $('url').value;
      // Switch to the right tab for whatever link was pasted
      if (/spotify\\.com\\/|^spotify:/.test(u)) setTab('spotify');
      else if (/youtube\\.com\\/|youtu\\.be\\//.test(u)) setTab('youtube');
      // Playlists and channels are detected automatically by the server.
      // Only ask when a link points at one video *inside* a playlist
      // (not a Mix: those are auto-generated and nearly endless).
      const list = (u.match(/[?&]list=([\\w-]+)/) || [])[1] || '';
      const isMix = list.startsWith('RD') && !list.startsWith('RDCLAK');
      const ambiguous = list && !isMix && /[?&]v=|youtu\\.be\\/|\\/shorts\\//.test(u);
      $('isPlaylist').closest('.playlist-check').classList.toggle('show', !!ambiguous);
      if (!ambiguous) $('isPlaylist').checked = false;
    });
    $('url').addEventListener('keydown', e => { if (e.key === 'Enter') download(); });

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

    async function dismissNotice() {
      const el = $('updateBanner');
      if (el) el.remove();
      try { await fetch('/dismiss-notice', { method: 'POST', headers: { 'X-Shutdown-Token': {{ shutdown_token|tojson }} } }); }
      catch (_) {}
    }

    async function stopServer() {
      if (!confirm('Stop Music RIPPER? You can reopen it anytime from the desktop icon.')) return;
      const btn = $('stopBtn');
      if (btn) btn.disabled = true;
      try {
        await getJson('/shutdown', {
          method: 'POST',
          headers: { 'X-Shutdown-Token': {{ shutdown_token|tojson }} }
        });
        document.querySelector('.container').innerHTML =
          '<div class="titlebar"><h2>Music RIPPER</h2></div>' +
          '<div class="network-info panel"><p>Server stopped</p>' +
          '<small>You can close this browser tab. Launch again from your desktop icon anytime.</small></div>';
      } catch (err) {
        if (btn) btn.disabled = false;
        $('status').innerText = ` Error: ${err.message}`;
      }
    }

    async function download() {
      const url = $('url').value.trim();
      const isPlaylist = source === 'youtube' && $('isPlaylist').checked;
      if (!url) { alert('Please paste a link first'); return; }

      $('url').value = '';
      $('dlBtn').disabled = true;
      $('getFile').style.display = 'none';
      $('progress').style.display = 'block';
      $('bar').style.width = '0';
      $('status').innerText = ' Starting...';

      try {
        const { job_id } = await getJson('/start', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ url, playlist: isPlaylist, source })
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
          if (job.kind !== 'single' && job.state === 'downloading' && job.total > 1) {
            const f = job.failed.length ? ` (${job.failed.length} failed)` : '';
            const what = job.kind === 'spotify' ? 'songs found & converted' : 'converted';
            $('status').innerText = ` ${job.done} / ${job.total} ${what}${f}`;
          } else {
            $('status').innerText = ' ' + job.message;
          }
        }

        $('bar').style.width = '100%';
        const fileUrl = '/file/' + job_id;
        let msg = `Success!\\nFile: ${job.filename}`;
        if (job.failed.length) {
          const why = job.kind === 'spotify' ? 'song(s) not found on YouTube'
                                             : 'video(s) skipped (private/unavailable)';
          msg += `\\n ${job.failed.length} ${why}:\\n`
               + job.failed.map(f => `#${f.index}: ${f.error}`).join('\\n');
        }
        if (job.notice) msg += `\\n ${job.notice}`;
        $('status').innerText = msg;
        $('getFileLink').href = fileUrl;
        $('getFile').style.display = 'block';
        window.location.href = fileUrl;
      } catch (err) {
        $('status').innerText = ` Error: ${err.message}`;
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
    local_client = is_local_request()
    qr_b64 = generate_qr_base64(f"http://{local_ip}:{PORT}")
    return render_template_string(
        HTML_TEMPLATE,
        ip_address=local_ip,
        qr_image=qr_b64,
        port=PORT,
        is_local=local_client,
        shutdown_token=SHUTDOWN_TOKEN if local_client else "",
        update_notice=UPDATE_NOTICE,
    )


@app.route('/health')
def health():
    return jsonify({'app': APP_ID, 'version': APP_VERSION})


@app.route('/dismiss-notice', methods=['POST'])
def dismiss_notice():
    global UPDATE_NOTICE
    if not is_local_request():
        return jsonify({'error': 'Forbidden'}), 403
    if not secrets.compare_digest(request.headers.get('X-Shutdown-Token', ''), SHUTDOWN_TOKEN):
        return jsonify({'error': 'Forbidden'}), 403
    UPDATE_NOTICE = None
    return jsonify({'ok': True})


@app.route('/shutdown', methods=['POST'])
def shutdown():
    if not is_local_request():
        return jsonify({'error': 'Only the host computer can stop the server'}), 403
    if not secrets.compare_digest(request.headers.get('X-Shutdown-Token', ''), SHUTDOWN_TOKEN):
        return jsonify({'error': 'Invalid shutdown token'}), 403
    if SERVER is not None:
        def _stop():
            time.sleep(0.25)
            SERVER.shutdown()
        threading.Thread(target=_stop, daemon=True).start()
    return jsonify({'ok': True})


@app.route('/start', methods=['POST'])
def start():
    data = request.get_json(silent=True) or {}
    url = (data.get('url') or '').strip()
    if not url:
        return jsonify({'error': 'No URL provided'}), 400
    if is_spotify(url):
        job, target = new_job("spotify"), run_spotify
    elif data.get('source') == 'spotify':
        return jsonify({'error': "That isn't a Spotify playlist, album or song link."}), 400
    else:
        # Single video vs playlist/channel is detected in the background
        job = new_job("single")
        target = lambda job, url: run_youtube(job, url, bool(data.get('playlist')))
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
    configure_stdio()
    # Clear leftovers from a previous run
    shutil.rmtree(TEMP_FOLDER, ignore_errors=True)
    TEMP_FOLDER.mkdir(exist_ok=True)
    threading.Thread(target=janitor, daemon=True).start()
    pot_proc = start_pot_server()

    local_ip = get_local_ip()
    local_url = f"http://127.0.0.1:{PORT}"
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
    print(f"Version: {APP_VERSION}")
    print(f"yt-dlp version: {yt_dlp.version.__version__}")
    print(f"On this PC: {local_url}")
    print(f"On your phone: {full_url}")
    print("Make sure your phone is on the same Wi-Fi network")
    print("Press Ctrl+C (or click the × button in the UI) to stop the server")
    print("=" * 60 + "\n")

    if os.environ.get("MP3_NO_BROWSER") != "1":
        webbrowser.open(local_url)
    SERVER = make_server('0.0.0.0', PORT, app, threaded=True)
    try:
        SERVER.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        SERVER.server_close()
        if pot_proc:
            pot_proc.terminate()
