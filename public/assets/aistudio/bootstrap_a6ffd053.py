"""
bootstrap.py - first-run setup for PiFlix. Called at the very top of app.py, before Flask is imported.

What it does (each step is safe to repeat; a step that is already satisfied costs milliseconds):
  1. Python packages   - installs whatever from requirements.txt is missing (core ones are required,
                         the rest are optional and only warn if they cannot be installed).
  2. ffmpeg / ffprobe  - uses the system one; otherwise installs it with apt/brew, otherwise drops a
                         private copy (imageio-ffmpeg) into ./bin, which is put on PATH.
  3. Folders           - instance, playlists, metadata/posters, bin, ...
  4. config.json       - created with defaults if missing.
  5. Background tasks  - (in a thread, never blocks startup) browsers for the Spotify scrapers
                         and a weekly yt-dlp update, because YouTube breaks old versions often.

Switches (environment variables):
  PIFLIX_AUTO_INSTALL=0   do nothing at all (just report what is missing)
  PIFLIX_SKIP_BROWSERS=1  never download Chromium/Playwright
  PIFLIX_NO_YTDLP_UPDATE=1  never auto-update yt-dlp

Only packages named in requirements.txt (plus imageio-ffmpeg) are ever installed.
Run `python bootstrap.py` on its own to see a report.
"""
import importlib.util
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
BIN_DIR = os.path.join(HERE, "bin")
INSTANCE_DIR = os.path.join(HERE, "instance")
REQ_FILE = os.path.join(HERE, "requirements.txt")
CONFIG_FILE = os.path.join(HERE, "config.json")
STAMP_FILE = os.path.join(INSTANCE_DIR, "bootstrap_state.json")

AUTO = os.environ.get("PIFLIX_AUTO_INSTALL", "1") != "0"
IS_WIN = os.name == "nt"
MACHINE = platform.machine().lower()
IS_ARM32 = MACHINE in ("armv7l", "armv6l", "armv8l")      # Raspberry Pi 3B on 32-bit Raspberry Pi OS

# pip name -> import name (only where they differ)
IMPORT_NAMES = {
    "flask-sqlalchemy": "flask_sqlalchemy",
    "flask-compress": "flask_compress",
    "yt-dlp": "yt_dlp",
    "google-api-python-client": "googleapiclient",
    "pillow": "PIL",
    "pymupdf": "fitz",
    "imageio-ffmpeg": "imageio_ffmpeg",
}
# These must exist for the server to start; everything else is optional.
CORE = {"flask", "flask-sqlalchemy", "werkzeug", "waitress", "tinytag", "requests", "numpy", "flask-compress"}
# Optional packages that are pointless to attempt on a 32-bit ARM Pi (no wheels, long failing builds)
SKIP_ON_ARM32 = {"playwright", "streamlit"}

DEFAULT_CONFIG = {
    "scraper_python": "py -3.13" if IS_WIN else "python3",
    "spotify_client_id": "",
    "spotify_client_secret": "",
    "youtube_api_key": "",
    "tmdb_api_key": "",
}
FOLDERS = ["instance", "bin", "playlists", "song_pool", "lyrics_lrclib", "metadata", os.path.join("metadata", "posters"),
           "books", os.path.join("metadata", "book_covers"),
           "static", "templates"]


def say(msg):
    print(f"[setup] {msg}", flush=True)


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------
def _norm(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def parse_requirements(path=REQ_FILE):
    """[(pip_spec, normalized_name)] from requirements.txt (comments and blanks ignored)."""
    out = []
    if not os.path.isfile(path):
        return out
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.split("#", 1)[0].strip()
            if not line or line.startswith("-"):
                continue
            m = re.match(r"^([A-Za-z0-9_.\-]+)", line)
            if m:
                out.append((line, _norm(m.group(1))))
    return out


def _module_present(pip_name):
    mod = IMPORT_NAMES.get(pip_name, pip_name.replace("-", "_"))
    try:
        return importlib.util.find_spec(mod) is not None
    except (ImportError, ValueError):
        return False


def _run(cmd, timeout=900):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def _pip(args, timeout=900):
    """Run pip with this interpreter; retry with --break-system-packages on Debian/Raspberry Pi OS (PEP 668)."""
    cmd = [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--no-input"] + args
    r = _run(cmd, timeout)
    if r.returncode != 0 and "externally-managed-environment" in (r.stderr or ""):
        r = _run(cmd + ["--break-system-packages"], timeout)
    return r


def _load_state():
    try:
        with open(STAMP_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _save_state(state):
    try:
        os.makedirs(INSTANCE_DIR, exist_ok=True)
        with open(STAMP_FILE, "w", encoding="utf-8") as f:
            json.dump(state, f)
    except OSError:
        pass


# --------------------------------------------------------------------------
# 1. Python packages
# --------------------------------------------------------------------------
def ensure_packages():
    reqs = parse_requirements()
    if not reqs:
        say("requirements.txt not found - skipping package check.")
        return True
    missing = [(spec, n) for spec, n in reqs if not _module_present(n)]
    if IS_ARM32:
        missing = [(s, n) for s, n in missing if n in CORE or n not in SKIP_ON_ARM32]
    if not missing:
        return True
    names = ", ".join(n for _, n in missing)
    if not AUTO:
        say(f"Missing packages: {names}  (auto-install is off: pip install -r requirements.txt)")
        return not any(n in CORE for _, n in missing)

    say(f"Installing missing packages: {names}")
    # core first, in one go (fast); then optional ones one by one so one failure cannot block the rest
    core = [s for s, n in missing if n in CORE]
    if core:
        r = _pip(core)
        if r.returncode != 0:
            say("Core install failed:\n" + (r.stderr or r.stdout)[-1500:])
    for spec, n in missing:
        if n in CORE:
            continue
        r = _pip([spec])
        if r.returncode != 0:
            say(f"  optional package '{n}' could not be installed (feature disabled): "
                + ((r.stderr or "").strip().splitlines() or ["unknown error"])[-1][:200])
    importlib.invalidate_caches()
    still = [n for _, n in missing if n in CORE and not _module_present(n)]
    if still:
        say(f"Still missing required packages: {', '.join(still)}")
        return False
    return True


# --------------------------------------------------------------------------
# 2. ffmpeg / ffprobe
# --------------------------------------------------------------------------
def _add_bin_to_path():
    os.makedirs(BIN_DIR, exist_ok=True)
    parts = os.environ.get("PATH", "").split(os.pathsep)
    if BIN_DIR not in parts:
        os.environ["PATH"] = BIN_DIR + os.pathsep + os.environ.get("PATH", "")


def _can_sudo():
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        return []
    if shutil.which("sudo"):
        try:
            if _run(["sudo", "-n", "true"], 10).returncode == 0:
                return ["sudo", "-n"]
        except Exception:
            pass
    return None


def _install_ffmpeg_system():
    """apt / brew without prompts. Returns True if a command ran successfully."""
    if IS_WIN:
        return False                       # winget changes PATH only for new shells; the ./bin copy is simpler
    if shutil.which("apt-get"):
        prefix = _can_sudo()
        if prefix is None:
            return False
        say("Installing ffmpeg with apt-get ...")
        r = _run(prefix + ["apt-get", "install", "-y", "ffmpeg"], 1200)
        if r.returncode != 0:
            _run(prefix + ["apt-get", "update"], 600)
            r = _run(prefix + ["apt-get", "install", "-y", "ffmpeg"], 1200)
        return r.returncode == 0
    if shutil.which("brew"):
        say("Installing ffmpeg with Homebrew ...")
        return _run(["brew", "install", "ffmpeg"], 1800).returncode == 0
    return False


def _install_ffmpeg_private():
    """Download a static ffmpeg via the imageio-ffmpeg package and expose it as ./bin/ffmpeg."""
    r = _pip(["imageio-ffmpeg"])
    if r.returncode != 0:
        return False
    importlib.invalidate_caches()
    try:
        import imageio_ffmpeg
        src = imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as e:
        say(f"imageio-ffmpeg could not provide a binary: {e}")
        return False
    dest = os.path.join(BIN_DIR, "ffmpeg.exe" if IS_WIN else "ffmpeg")
    try:
        shutil.copy2(src, dest)
        if not IS_WIN:
            os.chmod(dest, os.stat(dest).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    except OSError as e:
        say(f"Could not copy ffmpeg to {dest}: {e}")
        return False
    return True


def ensure_ffmpeg():
    _add_bin_to_path()
    if shutil.which("ffmpeg"):
        return True
    if not AUTO:
        say("ffmpeg not found on PATH (auto-install is off).")
        return False
    say("ffmpeg not found - setting it up (needed for MP3 conversion, AutoMix and loudness).")
    if _install_ffmpeg_system() and shutil.which("ffmpeg"):
        return True
    if _install_ffmpeg_private() and shutil.which("ffmpeg"):
        say(f"ffmpeg installed privately in {BIN_DIR}")
        return True
    hint = ("sudo apt install ffmpeg" if shutil.which("apt-get") else
            "winget install Gyan.FFmpeg" if IS_WIN else "brew install ffmpeg")
    say(f"Could not install ffmpeg automatically. Install it yourself: {hint}")
    return False


# --------------------------------------------------------------------------
# 3 + 4. folders and config
# --------------------------------------------------------------------------
def ensure_folders_and_config():
    for f in FOLDERS:
        try:
            os.makedirs(os.path.join(HERE, f), exist_ok=True)
        except OSError as e:
            say(f"Could not create folder {f}: {e}")
    if not os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                json.dump(DEFAULT_CONFIG, f, indent=2)
            say("Created config.json (add your Spotify / TMDB keys there if you have them).")
        except OSError as e:
            say(f"Could not write config.json: {e}")


# --------------------------------------------------------------------------
# 5. background tasks
# --------------------------------------------------------------------------
def _scraper_python_cmd():
    """The interpreter used for the Playwright scraper (config 'scraper_python'), as an argv list."""
    value = os.environ.get("PIFLIX_SCRAPER_PYTHON")
    if not value:
        try:
            with open(CONFIG_FILE, encoding="utf-8") as f:
                value = json.load(f).get("scraper_python") or ""
        except Exception:
            value = ""
    value = (value or "").strip()
    if value:
        import shlex
        parts = shlex.split(value, posix=not IS_WIN)
        if parts and (shutil.which(parts[0]) or os.path.isfile(parts[0])):
            # confirm it really starts (e.g. 'py -3.13' fails if 3.13 is not installed)
            try:
                if _run(parts + ["-c", "pass"], 20).returncode == 0:
                    return parts
            except Exception:
                pass
    return [sys.executable]


def _ensure_playwright():
    if os.environ.get("PIFLIX_SKIP_BROWSERS") == "1" or IS_ARM32:
        return                                     # Playwright has no Chromium for 32-bit ARM
    py = _scraper_python_cmd()
    state = _load_state()
    key = " ".join(py)
    if state.get("playwright_for") == key:
        return
    probe = _run(py + ["-c", "import playwright"], 30)
    if probe.returncode != 0:
        say(f"Installing playwright for the scraper interpreter ({key}) ...")
        r = _run(py + ["-m", "pip", "install", "--disable-pip-version-check", "playwright"], 900)
        if r.returncode != 0 and "externally-managed-environment" in (r.stderr or ""):
            r = _run(py + ["-m", "pip", "install", "--break-system-packages", "playwright"], 900)
        if r.returncode != 0:
            say("  playwright install failed (Selenium scraper will be used instead).")
            return
    say("Downloading Chromium for the Playwright Spotify scraper (one-time, ~150 MB) ...")
    r = _run(py + ["-m", "playwright", "install", "chromium"], 1800)
    if r.returncode == 0:
        state["playwright_for"] = key
        _save_state(state)
        say("  Chromium ready.")
    else:
        say("  'playwright install chromium' failed: " + ((r.stderr or "").strip().splitlines() or ["?"])[-1][:200])


def _update_ytdlp():
    if os.environ.get("PIFLIX_NO_YTDLP_UPDATE") == "1" or not _module_present("yt-dlp"):
        return
    state = _load_state()
    if time.time() - state.get("ytdlp_checked", 0) < 7 * 86400:
        return
    r = _pip(["-U", "yt-dlp[default]"], 600)
    state["ytdlp_checked"] = time.time()
    _save_state(state)
    say("yt-dlp is up to date." if r.returncode == 0 else "yt-dlp update failed (will retry next week).")


def _background():
    try:
        _update_ytdlp()
        _ensure_playwright()
    except Exception as e:                           # never let setup take the server down
        say(f"background setup error: {e}")


# --------------------------------------------------------------------------
# entry point
# --------------------------------------------------------------------------
def ensure(background=True):
    """Run all steps. Returns True if the server can start (required packages are present)."""
    ensure_folders_and_config()
    ok = ensure_packages()
    ensure_ffmpeg()
    if AUTO and ok and background:
        threading.Thread(target=_background, name="piflix-bootstrap", daemon=True).start()
    if not ok:
        say("Required packages are missing - fix the errors above, then restart.")
    return ok


if __name__ == "__main__":
    good = ensure(background=False)
    if AUTO and good:
        _background()
    print("\nReport:")
    for spec, n in parse_requirements():
        print(f"  {'OK     ' if _module_present(n) else 'MISSING'} {spec}")
    print(f"  {'OK     ' if shutil.which('ffmpeg') else 'MISSING'} ffmpeg")
    sys.exit(0 if good else 1)
