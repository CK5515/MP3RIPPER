#!/usr/bin/env python3
"""Headless, auto-updating launcher for YouTube to MP3 Converter (Music RIPPER)."""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

APP_ID = "youtube-to-mp3-converter"
APP_NAME = "YouTube to MP3 Converter"
PORT = 5000
APP_URL = f"http://127.0.0.1:{PORT}"
HEALTH_URL = f"{APP_URL}/health"
BASE_DIR = Path(__file__).resolve().parent
MAIN_SCRIPT = BASE_DIR / "main.py"
REQ_FILE = BASE_DIR / "requirements.txt"
ICON_PNG = BASE_DIR / "static" / "icon.png"
IS_WINDOWS = os.name == "nt"
SUBPROCESS_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0) if IS_WINDOWS else 0
NEW_GROUP_FLAG = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) if IS_WINDOWS else 0


def get_state_dir() -> Path:
    if IS_WINDOWS:
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        state = base / "YouTubeToMp3Converter-state"
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
        state = base / APP_ID
    state.mkdir(parents=True, exist_ok=True)
    return state


STATE_DIR = get_state_dir()
LOG_FILE = STATE_DIR / "app.log"
LOCK_FILE = STATE_DIR / "launcher.lock"


def log(msg: str) -> None:
    timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{timestamp}] {msg}\n"
    try:
        if LOG_FILE.exists() and LOG_FILE.stat().st_size > 1_000_000:
            prev = STATE_DIR / "app.log.old"
            if prev.exists():
                prev.unlink()
            LOG_FILE.rename(prev)
        with LOG_FILE.open("a", encoding="utf-8", errors="replace") as fh:
            fh.write(line)
    except Exception:
        pass


def notify(title: str, message: str, error: bool = False) -> None:
    log(f"NOTIFY ({'error' if error else 'info'}): {title} - {message}")
    if IS_WINDOWS:
        try:
            flags = 0x10 if error else 0x40
            ctypes.windll.user32.MessageBoxW(0, message, title, flags)
            return
        except Exception:
            pass
    else:
        if shutil.which("notify-send"):
            cmd = ["notify-send", title, message]
            if ICON_PNG.exists():
                cmd[1:1] = ["--icon", str(ICON_PNG)]
            if error:
                cmd[1:1] = ["--urgency", "critical"]
            try:
                subprocess.run(cmd, timeout=5, stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                if not error:
                    return
            except Exception:
                pass
        if error and shutil.which("zenity"):
            try:
                subprocess.Popen(
                    ["zenity", "--error", f"--title={title}", f"--text={message}"],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, start_new_session=True,
                )
            except Exception:
                pass


def augment_path() -> None:
    home = Path.home()
    extra = [home / ".deno" / "bin", home / ".local" / "bin"]
    if IS_WINDOWS:
        local_app = Path(os.environ.get("LOCALAPPDATA") or home / "AppData" / "Local")
        extra.extend([
            local_app / "Microsoft" / "WinGet" / "Links",
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Git" / "cmd",
        ])
        winget_pkgs = local_app / "Microsoft" / "WinGet" / "Packages"
        if winget_pkgs.is_dir():
            for match in winget_pkgs.glob("Gyan.FFmpeg*/ffmpeg-*/bin"):
                extra.append(match)
    current = os.environ.get("PATH", "").split(os.pathsep)
    additions = [str(p) for p in extra if p.is_dir() and str(p) not in current]
    if additions:
        os.environ["PATH"] = os.pathsep.join(additions + current)


def check_health(timeout: float = 0.8) -> str:
    """Return 'running', 'port_busy', or 'stopped'."""
    try:
        with urllib.request.urlopen(HEALTH_URL, timeout=timeout) as resp:
            if resp.status == 200:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
                if data.get("app") == APP_ID:
                    return "running"
            return "port_busy"
    except urllib.error.HTTPError:
        return "port_busy"
    except Exception:
        pass

    # Verify whether anything else is bound to the port (non-HTTP)
    try:
        with socket.create_connection(("127.0.0.1", PORT), timeout=0.35):
            return "port_busy"
    except OSError:
        return "stopped"


def file_sha256(path: Path) -> str:
    if not path.exists():
        return ""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run_cmd(args: list[str], timeout: int, cwd: Path | None = None,
            env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        args,
        cwd=str(cwd or BASE_DIR),
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        creationflags=SUBPROCESS_FLAGS,
    )


def git_cmd(args: list[str], timeout: int = 15) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GCM_INTERACTIVE"] = "never"
    return run_cmd(["git", "-C", str(BASE_DIR), *args], timeout=timeout, env=env)


def acquire_lock():
    fh = LOCK_FILE.open("a+", encoding="utf-8")
    try:
        if IS_WINDOWS:
            import msvcrt
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return fh
    except OSError:
        fh.close()
        return None


def release_lock(fh) -> None:
    if fh is None:
        return
    try:
        if IS_WINDOWS:
            import msvcrt
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    except Exception:
        pass
    try:
        fh.close()
    except Exception:
        pass


def pip_install(packages: list[str], timeout: int) -> bool:
    cmd = [sys.executable, "-m", "pip", "install", "-U", "-q",
           "--disable-pip-version-check", *packages]
    try:
        res = run_cmd(cmd, timeout=timeout)
        if res.returncode != 0:
            log(f"pip failed ({res.returncode}): {res.stderr.strip()[:400]}")
            return False
        return True
    except Exception as exc:
        log(f"pip exception: {exc}")
        return False


def auto_update() -> tuple[dict | None, bool]:
    """Return (update_notice_dict_or_None, should_reexec_launcher)."""
    if os.environ.get("MP3_SKIP_UPDATE") == "1":
        raw = os.environ.get("MP3_UPDATE_STATUS_JSON", "").strip()
        if raw:
            try:
                return json.loads(raw), False
            except Exception:
                pass
        return None, False

    if not (BASE_DIR / ".git").exists() or not shutil.which("git"):
        return None, False

    try:
        fetch = git_cmd(["fetch", "--quiet", "origin", "master"], timeout=15)
        if fetch.returncode != 0:
            log(f"git fetch skipped/failed: {fetch.stderr.strip()[:300]}")
            return None, False
    except Exception as exc:
        log(f"git fetch failed (offline?): {exc}")
        return None, False

    notice = None
    reexec = False
    reqs_updated = False

    try:
        local_res = git_cmd(["rev-parse", "HEAD"], timeout=5)
        remote_res = git_cmd(["rev-parse", "origin/master"], timeout=5)
        local_sha = local_res.stdout.strip()
        remote_sha = remote_res.stdout.strip()

        if local_res.returncode == 0 and remote_res.returncode == 0 and local_sha != remote_sha:
            diff_wt = git_cmd(["diff", "--quiet"], timeout=5)
            diff_idx = git_cmd(["diff", "--cached", "--quiet"], timeout=5)
            ff_ok = git_cmd(["merge-base", "--is-ancestor", "HEAD", "origin/master"], timeout=5)

            if diff_wt.returncode != 0 or diff_idx.returncode != 0 or ff_ok.returncode != 0:
                log("Update available, skipped due to local tracked edits or diverged branch.")
                notice = {
                    "kind": "warning",
                    "message": "Update available on GitHub, but skipped because local files were modified. Running current version.",
                }
            else:
                old_req = file_sha256(REQ_FILE)
                old_launcher = file_sha256(Path(__file__).resolve())
                merge = git_cmd(["merge", "--ff-only", "--quiet", "origin/master"], timeout=15)
                if merge.returncode == 0:
                    info = git_cmd(["log", "-1", "--pretty=%h: %s"], timeout=5)
                    summary = info.stdout.strip() or remote_sha[:7]
                    log(f"Updated repo to {summary}")
                    notice = {
                        "kind": "updated",
                        "message": f"Updated to latest version ({summary})",
                    }
                    if file_sha256(REQ_FILE) != old_req and REQ_FILE.exists():
                        log("requirements.txt changed; updating Python packages...")
                        reqs_updated = pip_install(["-r", str(REQ_FILE)], timeout=120)
                    if file_sha256(Path(__file__).resolve()) != old_launcher:
                        reexec = True
                else:
                    log(f"git merge failed: {merge.stderr.strip()[:300]}")
                    notice = {
                        "kind": "warning",
                        "message": "Update detected, but automatic pull failed. Running current version.",
                    }
    except Exception as exc:
        log(f"Update check error: {exc}")

    # Keep yt-dlp current (YouTube changes often) since we confirmed network is reachable
    if not reqs_updated and not reexec:
        pip_install(["yt-dlp[default]"], timeout=30)

    return notice, reexec


def tail_log(lines: int = 8) -> str:
    try:
        content = LOG_FILE.read_text(encoding="utf-8", errors="replace").splitlines()
        return "\n".join(ln for ln in content[-lines:] if ln.strip())
    except Exception:
        return ""


def start_server(notice: dict | None, open_browser: bool) -> int:
    env = os.environ.copy()
    env["MP3_NO_BROWSER"] = "1"
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    if notice:
        env["MP3_UPDATE_STATUS_JSON"] = json.dumps(notice)
    else:
        env.pop("MP3_UPDATE_STATUS_JSON", None)

    log_fh = LOG_FILE.open("a", encoding="utf-8", errors="replace")
    popen_kwargs: dict = {
        "cwd": str(BASE_DIR),
        "env": env,
        "stdin": subprocess.DEVNULL,
        "stdout": log_fh,
        "stderr": log_fh,
    }
    if IS_WINDOWS:
        popen_kwargs["creationflags"] = SUBPROCESS_FLAGS | NEW_GROUP_FLAG
    else:
        popen_kwargs["start_new_session"] = True

    try:
        proc = subprocess.Popen([sys.executable, str(MAIN_SCRIPT)], **popen_kwargs)
    except Exception as exc:
        log_fh.close()
        notify(APP_NAME, f"Failed to start server: {exc}", error=True)
        return 1
    log_fh.close()

    deadline = time.monotonic() + 20.0
    while time.monotonic() < deadline:
        if check_health(timeout=0.5) == "running":
            log(f"Server started (pid={proc.pid})")
            if open_browser:
                webbrowser.open(APP_URL)
            return 0
        if proc.poll() is not None:
            snippet = tail_log(8)
            detail = f"\n\n{snippet}" if snippet else f"\n\nLog: {LOG_FILE}"
            notify(APP_NAME, f"Server exited unexpectedly (code {proc.returncode}).{detail}", error=True)
            return 1
        time.sleep(0.25)

    notify(APP_NAME, f"Server is taking too long to start. Check log:\n{LOG_FILE}", error=True)
    return 1


def main() -> int:
    parser = argparse.ArgumentParser(description=f"Launch {APP_NAME}")
    parser.add_argument("--no-browser", action="store_true",
                        help="Start the server without opening a browser tab")
    args = parser.parse_args()

    augment_path()
    open_browser = not args.no_browser

    state = check_health()
    if state == "running":
        log("Already running; reopening browser.")
        if open_browser:
            webbrowser.open(APP_URL)
        return 0
    if state == "port_busy":
        notify(APP_NAME,
               f"Port {PORT} is already in use by another program.\nClose that program and try again.",
               error=True)
        return 1

    lock_fh = acquire_lock()
    if lock_fh is None:
        log("Another launcher instance is already starting; waiting...")
        deadline = time.monotonic() + 30.0
        while time.monotonic() < deadline:
            if check_health(timeout=0.5) == "running":
                if open_browser:
                    webbrowser.open(APP_URL)
                return 0
            time.sleep(0.3)
        return 0

    try:
        # Re-check after acquiring lock
        state = check_health()
        if state == "running":
            if open_browser:
                webbrowser.open(APP_URL)
            return 0
        if state == "port_busy":
            notify(APP_NAME, f"Port {PORT} is already in use by another program.", error=True)
            return 1

        notice, reexec = auto_update()
        if reexec:
            log("launcher.py updated; re-executing...")
            env = os.environ.copy()
            env["MP3_SKIP_UPDATE"] = "1"
            if notice:
                env["MP3_UPDATE_STATUS_JSON"] = json.dumps(notice)
            release_lock(lock_fh)
            lock_fh = None
            cmd = [sys.executable, str(Path(__file__).resolve())]
            if args.no_browser:
                cmd.append("--no-browser")
            return subprocess.run(cmd, env=env, creationflags=SUBPROCESS_FLAGS).returncode

        return start_server(notice, open_browser=open_browser)
    finally:
        release_lock(lock_fh)


if __name__ == "__main__":
    raise SystemExit(main())
