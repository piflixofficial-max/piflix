"""
playlist_core.py - shared playlist-import logic for PiFlix.

Used by: playlist_scanner.py (Streamlit), app.py (PiFlix admin page),
         master_csv.py, downloader_core.py, jiosaavn_scanner.py, scrape_spotify.py.

Folders (all next to this file unless you override them):
    playlists/         one CSV per imported playlist
    song_pool/         downloaded MP3s, named "Artist - Title.mp3"
                       (set the PIFLIX_MUSIC_DIR environment variable to use
                        another folder, e.g. your existing  E:\\Music )

Optional keys: environment variables SPOTIPY_CLIENT_ID, SPOTIPY_CLIENT_SECRET,
YOUTUBE_API_KEY, or a config.json next to this file:
    {"spotify_client_id": "...", "spotify_client_secret": "...", "youtube_api_key": "...",
     "scraper_python": "py -3.13",            # Python used for the Playwright scraper
     "spotify_scraper": "auto",               # auto | selenium | playwright
     "spotify_language_filter": true,         # skip Hebrew/Arabic/Cyrillic/CJK songs
     "chrome_binary": "/usr/bin/chromium",    # Selenium: browser (optional)
     "chromedriver_path": "/usr/bin/chromedriver"}   # Selenium: driver (optional)
YouTube works WITHOUT any key (it uses yt-dlp).

Spotify without API keys: the Selenium (headless Chrome) scraper is tried first, then the
Playwright scraper (scrape_spotify.py). Either way the result is a normal playlists/<name>.csv
that is registered in playlist_sources.json, so it is re-synced, shown in /admin and turned
into a user playlist exactly like an API import.
"""
import csv
import json
import os
import re
import shlex
import subprocess
import sys
import threading
import time

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PLAYLISTS_DIR = os.path.join(BASE_DIR, "playlists")
SONG_POOL_DIR = os.environ.get("PIFLIX_MUSIC_DIR") or os.path.join(BASE_DIR, "song_pool")
MASTER_CSV = os.path.join(BASE_DIR, "master_playlist.csv")

# Every playlist CSV uses these columns, whatever the source.
CSV_COLUMNS = ["Title", "Artist", "Link", "URL", "Index", "Duration"]

_BAD_FILENAME_CHARS = re.compile(r'[\\/*?:"<>|\x00-\x1f]')

# Hebrew, Arabic, Cyrillic, Japanese kana and CJK ideographs
_FORBIDDEN_SCRIPTS = re.compile("[\u0590-\u05FF\u0600-\u06FF\u0400-\u04FF\u4E00-\u9FFF\u3040-\u30FF]")


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------
def sanitize_filename(name, max_len=100):
    """Make text safe to use in a Windows/Linux file name."""
    name = _BAD_FILENAME_CHARS.sub("", str(name))
    name = re.sub(r"\s+", " ", name).strip(" .")
    return name[:max_len].strip(" .")


def clean_artist(artist):
    """YouTube auto-channels are called 'Artist - Topic'; drop the suffix."""
    artist = re.sub(r"\s*-\s*Topic\s*$", "", str(artist or ""), flags=re.I).strip()
    return artist or "Unknown Artist"


# --------------------------------------------------------------------------
# "Is this the same song?" - used by master_csv (merge playlists) and downloader_core (skip files)
# --------------------------------------------------------------------------
import unicodedata

_BRACKETS = re.compile(r"[\(\[\{][^)\]\}]*[\)\]\}]")
_FEAT_TAIL = re.compile(r"\b(?:feat|ft|featuring)\b\.?.*$")
_DASH_TAIL = re.compile(r"\s-\s*(?:from|remaster|re-master|live|version|reprise|lofi|lo-fi)\b.*$")
_VIDEO_TAIL = re.compile(
    r"\b(?:official\s+)?(?:music\s+|lyric(?:al)?\s+|full\s+|video\s+|audio\s+)*(?:video|audio|song|lyrics?)(?:\s+song)?\s*$")
_ARTIST_SPLIT = re.compile(r"\s*(?:,|&|;|/|\bfeat\.?\b|\bft\.?\b|\bx\b|\band\b)\s*")


def _norm_text(text):
    t = unicodedata.normalize("NFKC", str(text or "")).casefold()
    t = _BRACKETS.sub(" ", t)
    t = _DASH_TAIL.sub(" ", t)
    t = _FEAT_TAIL.sub(" ", t)
    t = "".join(ch if unicodedata.category(ch)[0] in "LMN" else " " for ch in t)
    t = " ".join(t.split())
    prev = None
    while prev != t:                       # "tum hi ho full video song" -> "tum hi ho"
        prev = t
        t = _VIDEO_TAIL.sub("", t).strip()
    return t


def song_key(title, artist):
    """(normalised title, normalised FIRST artist). Brackets, 'feat.', 'official video', '- Topic',
    punctuation, case and extra co-artists are ignored; '' for the artist means unknown."""
    t = _norm_text(title) or str(title or "").casefold().strip()
    first = _ARTIST_SPLIT.split(re.sub(r"\s*-\s*Topic\s*$", "", str(artist or ""), flags=re.I))[0]
    a = _norm_text(first)
    if a in ("unknown artist", "unknown", "various artists"):
        a = ""
    return t, a


class SongIndex:
    """Set of songs with fuzzy lookup. A song whose artist is unknown matches any artist
    with the same normalised title (YouTube rows often have no usable artist)."""

    def __init__(self):
        self._by_title = {}

    def find(self, title, artist):
        t, a = song_key(title, artist)
        for ea in self._by_title.get(t, ()):
            if ea == a or not ea or not a:
                return (t, ea)
        return None

    def add(self, title, artist):
        """Add a song. Returns the key it is stored under (an existing key if it was already there)."""
        hit = self.find(title, artist)
        if hit:
            return hit
        t, a = song_key(title, artist)
        self._by_title.setdefault(t, []).append(a)
        return (t, a)


def format_duration(seconds):
    if not seconds:
        return "N/A"
    mins, secs = divmod(int(seconds), 60)
    return f"{mins}:{secs:02d}"


def is_target_language(text):
    """Blacklist filter used by both Spotify scrapers: rejects Hebrew, Arabic, Russian, CJK."""
    return bool(text) and _FORBIDDEN_SCRIPTS.search(text) is None


def spotify_title_to_name(raw_title, default="Spotify_Playlist"):
    """'My Mix - playlist by someone | Spotify'  ->  'My Mix'."""
    name = (raw_title or "").split("- playlist by")[0].split("|")[0].strip()
    name = sanitize_filename(name)
    return default if (not name or name.lower() == "spotify") else name


def _load_config():
    path = os.path.join(BASE_DIR, "config.json")
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8-sig") as f:   # utf-8-sig: Notepad may add a BOM
                return json.load(f)
        except (OSError, ValueError):
            pass
    return {}


def language_filter_enabled():
    return bool(_load_config().get("spotify_language_filter", True))


def get_scraper_command():
    """
    The Python used to run scrape_spotify.py, as a list. Set it with the environment
    variable PIFLIX_SCRAPER_PYTHON or "scraper_python" in config.json (for example
    "py -3.13"). Default: the Python that runs PiFlix itself.
    """
    value = os.environ.get("PIFLIX_SCRAPER_PYTHON") or _load_config().get("scraper_python") or ""
    value = str(value).strip()
    if not value:
        return [sys.executable]
    parts = shlex.split(value, posix=False)            # posix=False keeps Windows backslashes
    return [p.strip('"') for p in parts]


def get_keys():
    """API keys from environment variables, falling back to config.json."""
    cfg = _load_config()
    return {
        "spotify_client_id": os.environ.get("SPOTIPY_CLIENT_ID") or cfg.get("spotify_client_id"),
        "spotify_client_secret": os.environ.get("SPOTIPY_CLIENT_SECRET") or cfg.get("spotify_client_secret"),
        "youtube_api_key": os.environ.get("YOUTUBE_API_KEY") or cfg.get("youtube_api_key"),
    }


def is_spotify_url(url):
    return "spotify.com" in url or url.startswith("spotify:")


def is_youtube_url(url):
    return "youtube.com" in url or "youtu.be" in url


def _csv_owned_by_other(path, key):
    """True if another tracked playlist already uses this CSV file."""
    for src in get_sources():
        if src.get("url") != key:
            other = source_csv_path(src)
            if other and os.path.abspath(other) == os.path.abspath(path):
                return True
    return False


def _csv_basename(name, folder, owner_url):
    """
    File name (no extension) for a playlist CSV. Two different playlists can have the same
    title ("My Playlist #1"); without this the second import silently overwrote the first
    one's CSV and deleting one of them deleted the other's songs.
    """
    safe = sanitize_filename(name) or "playlist"
    key = canonical_url(owner_url) if owner_url else ""
    candidate = os.path.join(folder, safe + ".csv")
    if key and os.path.exists(candidate) and _csv_owned_by_other(candidate, key):
        safe = f"{safe} [{re.sub(r'[^A-Za-z0-9]', '', key)[-6:]}]"
    return safe


def save_playlist_csv(name, tracks, folder=PLAYLISTS_DIR, owner_url=None):
    """Write tracks to <folder>/<name>.csv and return the path."""
    os.makedirs(folder, exist_ok=True)
    safe = _csv_basename(name, folder, owner_url)
    path = os.path.join(folder, f"{safe}.csv")
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_COLUMNS, extrasaction="ignore")
        writer.writeheader()
        for i, t in enumerate(tracks, start=1):
            row = {c: t.get(c, "") for c in CSV_COLUMNS}
            row["Index"] = row["Index"] or i
            writer.writerow(row)
    if os.path.abspath(folder) == os.path.abspath(PLAYLISTS_DIR):
        _refresh_master()
    return path


def _refresh_master():
    """Rebuild master_playlist.csv after a playlist CSV is saved or removed (never fatal)."""
    try:
        import master_csv
        master_csv.generate_master_csv()
    except Exception as e:
        print(f"Could not update master CSV: {e}")


def read_playlist_csv(path):
    """Read a playlist CSV into a list of dicts (handles BOM / old encodings)."""
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            with open(path, encoding=encoding, newline="") as f:
                return list(csv.DictReader(f))
        except UnicodeDecodeError:
            continue
    return []


# --------------------------------------------------------------------------
# YouTube
# --------------------------------------------------------------------------
def extract_youtube_playlist_id(url):
    m = re.search(r"[?&]list=([A-Za-z0-9_-]+)", url)
    if not m:
        raise ValueError("Invalid YouTube playlist URL (it must contain ?list=...).")
    return m.group(1)


def _youtube_via_ytdlp(url):
    """No API key needed."""
    import yt_dlp
    playlist_id = extract_youtube_playlist_id(url)
    opts = {"extract_flat": "in_playlist", "quiet": True, "no_warnings": True, "skip_download": True}
    import ytdlp_common
    ytdlp_common.apply_cookies(opts)
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(f"https://www.youtube.com/playlist?list={playlist_id}", download=False)
    if not info or "entries" not in info:
        raise ValueError("Could not read playlist items (is the playlist private?).")

    tracks = []
    for entry in info["entries"]:
        if not entry:
            continue
        title = entry.get("title") or ""
        if title in ("[Private video]", "[Deleted video]", ""):
            continue
        video_id = entry.get("id")
        link = f"https://www.youtube.com/watch?v={video_id}" if video_id else (entry.get("url") or "")
        artist = clean_artist(entry.get("uploader") or entry.get("channel") or info.get("uploader"))
        tracks.append({
            "Title": title, "Artist": artist, "Link": link, "URL": link,
            "Duration": format_duration(entry.get("duration")),
        })
    return info.get("title") or "YouTube Playlist", tracks


def _youtube_via_api(url, api_key):
    try:
        from googleapiclient.discovery import build
    except ImportError:
        raise ImportError("Please install google-api-python-client: pip install google-api-python-client")
    playlist_id = extract_youtube_playlist_id(url)
    youtube = build("youtube", "v3", developerKey=api_key)
    resp = youtube.playlists().list(part="snippet", id=playlist_id).execute()
    if not resp.get("items"):
        raise ValueError("YouTube playlist not found or is private.")
    name = resp["items"][0]["snippet"]["title"]

    tracks, token = [], None
    while True:
        resp = youtube.playlistItems().list(
            part="snippet", playlistId=playlist_id, maxResults=50, pageToken=token
        ).execute()
        for item in resp.get("items", []):
            sn = item["snippet"]
            if sn["title"] in ("Private video", "Deleted video"):
                continue
            link = f"https://www.youtube.com/watch?v={sn['resourceId']['videoId']}"
            tracks.append({
                "Title": sn["title"],
                "Artist": clean_artist(sn.get("videoOwnerChannelTitle")),
                "Link": link, "URL": link, "Duration": "N/A",
            })
        token = resp.get("nextPageToken")
        if not token:
            break
    return name, tracks


def get_youtube_playlist_data(url, api_key=None):
    """(playlist_name, tracks). Uses the API if a key is given, otherwise yt-dlp."""
    return _youtube_via_api(url, api_key) if api_key else _youtube_via_ytdlp(url)


# --------------------------------------------------------------------------
# Spotify
# --------------------------------------------------------------------------
def extract_spotify_playlist_id(url):
    m = re.search(r"(?:playlist/|playlist:)([A-Za-z0-9]+)", url)
    if not m:
        raise ValueError("Invalid Spotify playlist URL.")
    return m.group(1)


def get_spotify_playlist_data(url, client_id, client_secret):
    """Spotify Web API (needs a free client id + secret). Playlist must be public."""
    try:
        import spotipy
        from spotipy.oauth2 import SpotifyClientCredentials
    except ImportError:
        raise ImportError("Please install spotipy: pip install spotipy")
    playlist_id = extract_spotify_playlist_id(url)
    sp = spotipy.Spotify(
        auth_manager=SpotifyClientCredentials(client_id=client_id, client_secret=client_secret),
        requests_timeout=20, retries=3,
    )
    name = sp.playlist(playlist_id, fields="name")["name"]

    tracks = []
    results = sp.playlist_items(playlist_id, additional_types=("track",), limit=100)
    while results:
        for item in results.get("items", []):
            # Spotify has used both "track" and "item" for this key
            track = item.get("track") or item.get("item")
            if not track or track.get("type", "track") != "track":
                continue
            artists = ", ".join(a["name"] for a in track.get("artists", []) if a.get("name"))
            link = (track.get("external_urls") or {}).get("spotify", "")
            tracks.append({
                "Title": track.get("name", ""),
                "Artist": artists or "Unknown Artist",
                "Link": link, "URL": "",
                "Duration": format_duration((track.get("duration_ms") or 0) / 1000),
            })
        results = sp.next(results) if results.get("next") else None
    return name, tracks


def scrape_spotify_via_browser(url, log=print):
    """Run scrape_spotify.py (Playwright) in its own process; return the CSV path."""
    script = os.path.join(BASE_DIR, "scrape_spotify.py")
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    python = get_scraper_command()
    extra = [] if language_filter_enabled() else ["--no-filter"]
    log("Starting the Spotify browser scraper (Playwright, this takes a few minutes)...")
    log("Scraper Python: " + " ".join(python))
    try:
        proc = subprocess.run(
            python + [script, url] + extra, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=1800, env=env, cwd=BASE_DIR,
        )
    except FileNotFoundError:
        raise RuntimeError(
            f"Could not start the scraper Python ({' '.join(python)}). "
            'Check "scraper_python" in config.json, e.g. "py -3.13".')
    except subprocess.TimeoutExpired:
        raise RuntimeError("The Spotify scraper took longer than 30 minutes and was stopped.")

    # show what the scraper said (how many tracks each pass saw, how many were filtered)
    for line in proc.stdout.splitlines():
        if line.strip() and not line.startswith("CSV: "):
            log("  scraper: " + line.strip())
    for line in reversed(proc.stdout.splitlines()):
        if line.startswith("CSV: "):
            return line[5:].strip()

    out = (proc.stdout + proc.stderr).strip()
    if "greenlet" in out or "No module named 'playwright'" in out:
        raise RuntimeError(
            "The scraper Python cannot run Playwright. Use a normal Python 3.13 (not 3.14t): "
            'set "scraper_python": "py -3.13" in config.json, then run '
            "py -3.13 -m pip install playwright  and  py -3.13 -m playwright install chromium.")
    raise RuntimeError(f"Spotify scraper produced no playlist. {out[-600:]}")


# One JavaScript call returns every track row that is currently in the page. Spotify only keeps
# the rows near the viewport in the DOM, so this has to be called again after every scroll.
_SPOTIFY_ROWS_JS = """
return Array.from(document.querySelectorAll('div[data-testid="tracklist-row"]')).map(function (row) {
    var link = row.querySelector('a[data-testid="internal-track-link"]');
    if (!link) { return null; }
    return {
        title: (link.innerText || '').trim(),
        href: link.getAttribute('href') || '',
        artists: Array.from(row.querySelectorAll('a[href*="/artist/"]'))
                      .map(function (a) { return (a.innerText || '').trim(); })
                      .filter(function (t) { return t; }),
        recommended: !!row.querySelector('button[data-testid="add-button"]')
    };
}).filter(function (r) { return r; });
"""
_SPOTIFY_SCROLL_JS = """
var rows = document.querySelectorAll('div[data-testid="tracklist-row"]');
if (rows.length) { rows[rows.length - 1].scrollIntoView({block: 'end'}); }
"""


def scrape_spotify_selenium(url, log=print, language_filter=None):
    """
    Headless Chrome (Selenium) scraper for a public Spotify playlist; no API key needed.
    Returns (playlist_name, tracks). Needs:  pip install selenium  and Chrome/Chromium.
    Optional config.json keys: "chrome_binary", "chromedriver_path" (e.g. on a Raspberry Pi).
    """
    try:
        from selenium import webdriver
        from selenium.webdriver.chrome.options import Options
        from selenium.webdriver.chrome.service import Service
        from selenium.webdriver.common.by import By
        from selenium.webdriver.support import expected_conditions as EC
        from selenium.webdriver.support.ui import WebDriverWait
    except ImportError:
        raise ImportError("Selenium is not installed. Run: pip install selenium")

    cfg = _load_config()
    if language_filter is None:
        language_filter = language_filter_enabled()

    options = Options()
    options.add_argument("--headless=new")
    options.add_argument("--disable-gpu")
    options.add_argument("--window-size=1920,3000")
    options.add_argument("--no-sandbox")                   # low-RAM / Linux / Raspberry Pi
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--lang=en-US")
    options.add_argument("user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                         "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
    options.page_load_strategy = "eager"                   # Spotify never becomes 'idle'
    binary = os.environ.get("PIFLIX_CHROME_BINARY") or cfg.get("chrome_binary")
    if binary:
        options.binary_location = binary
    driver_path = os.environ.get("PIFLIX_CHROMEDRIVER") or cfg.get("chromedriver_path")

    log("Spotify (Selenium): starting headless Chrome...")
    try:
        if driver_path:
            driver = webdriver.Chrome(options=options, service=Service(driver_path))
        else:
            driver = webdriver.Chrome(options=options)
    except Exception as e:
        raise RuntimeError(f"Could not start Chrome/ChromeDriver: {e}")

    scraped, filtered = {}, set()
    name = "Spotify_Playlist"
    try:
        log(f"Spotify (Selenium): opening {url}")
        driver.get(url)
        try:
            WebDriverWait(driver, 25).until(
                EC.presence_of_element_located((By.CSS_SELECTOR, 'div[data-testid="tracklist-row"]')))
        except Exception:
            raise RuntimeError("The track list did not load (private playlist, bad link, or Spotify "
                               "changed its page layout).")
        name = spotify_title_to_name(driver.title)

        idle = rounds = 0
        while idle < 6 and rounds < 800:
            rounds += 1
            before = len(scraped)
            for row in driver.execute_script(_SPOTIFY_ROWS_JS) or []:
                if row.get("recommended") or not row.get("title"):
                    continue                    # "recommended songs" rows / rows still rendering
                artist = ", ".join(row.get("artists") or []) or "Unknown Artist"
                href = row.get("href") or ""
                link = f"https://open.spotify.com{href}" if href.startswith("/") else href
                key = link or f"{row['title']}-{artist}"
                if language_filter and not (is_target_language(row["title"]) and is_target_language(artist)):
                    filtered.add(key)
                    continue
                if key not in scraped:          # dict keeps the order tracks were first seen
                    scraped[key] = {"Title": row["title"], "Artist": artist, "Link": link, "URL": ""}
            driver.execute_script(_SPOTIFY_SCROLL_JS)
            time.sleep(1.0)
            idle = idle + 1 if len(scraped) == before else 0
            if rounds % 10 == 0:
                log(f"Spotify (Selenium): {len(scraped)} tracks so far...")
    finally:
        try:
            driver.quit()
        except Exception:
            pass

    if filtered:
        log(f"Spotify (Selenium): {len(filtered)} track(s) skipped by the language filter "
            '(set "spotify_language_filter": false in config.json to keep them).')
    log(f"Spotify (Selenium): {len(scraped)} tracks found in '{name}'.")
    return name, list(scraped.values())


def _scraper_order():
    pref = str(os.environ.get("PIFLIX_SPOTIFY_SCRAPER") or _load_config().get("spotify_scraper") or "auto").lower()
    if pref == "selenium":
        return ["selenium"]
    if pref == "playwright":
        return ["playwright"]
    return ["selenium", "playwright"]


def _import_spotify_scraped(url, log):
    """Spotify without API keys. Returns (name, csv_path, count, method)."""
    errors = []
    for engine in _scraper_order():
        try:
            if engine == "selenium":
                name, tracks = scrape_spotify_selenium(url, log)
                if not tracks:
                    raise RuntimeError("no tracks found")
                path = save_playlist_csv(name, tracks, owner_url=url)
                return name, path, len(tracks), "Spotify browser scraper (Selenium)"
            path = scrape_spotify_via_browser(url, log)
            name = os.path.splitext(os.path.basename(path))[0]
            return name, path, len(read_playlist_csv(path)), "Spotify browser scraper (Playwright)"
        except Exception as e:
            errors.append(f"{engine}: {e}")
            log(f"Spotify {engine} scraper failed: {e}")
    raise RuntimeError("Could not read the Spotify playlist. " + " | ".join(errors))


# --------------------------------------------------------------------------
# Tracked playlists ("sources"): remembered so they can be re-synced every few hours
# --------------------------------------------------------------------------
SOURCES_FILE = os.path.join(BASE_DIR, "playlist_sources.json")
LEGACY_SOURCES_FILE = os.path.join(BASE_DIR, "sources.json")   # written by the old headless import
_sources_lock = threading.RLock()


def canonical_url(url):
    """One stable link per playlist (drops ?si=... and other tracking bits)."""
    url = (url or "").strip()
    try:
        if is_spotify_url(url):
            return f"https://open.spotify.com/playlist/{extract_spotify_playlist_id(url)}"
        if is_youtube_url(url):
            return f"https://www.youtube.com/playlist?list={extract_youtube_playlist_id(url)}"
    except ValueError:
        pass
    return url


def _load_data():
    try:
        with open(SOURCES_FILE, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            data.setdefault("sources", [])
            data.setdefault("last_sync_all", 0)
            return data
    except (OSError, ValueError):
        pass
    return {"sources": [], "last_sync_all": 0}


def _save_data(data):
    tmp = SOURCES_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, SOURCES_FILE)


def get_sources():
    with _sources_lock:
        return _load_data()["sources"]


def get_last_sync_all():
    with _sources_lock:
        return _load_data()["last_sync_all"]


def set_last_sync_all(ts=None):
    with _sources_lock:
        data = _load_data()
        data["last_sync_all"] = ts if ts is not None else time.time()
        _save_data(data)


def _inside(path, folder):
    """True if path is inside folder (False on different drives / bad paths)."""
    try:
        return os.path.commonpath([os.path.abspath(path), os.path.abspath(folder)]) == os.path.abspath(folder)
    except ValueError:
        return False


def source_csv_path(src):
    """
    The CSV of a tracked playlist in THIS install's playlists/ folder ('' if missing).
    playlist_sources.json stores absolute paths; if the project folder was copied
    (e.g. 'D:\\piflix - Copy' -> 'D:\\piflix'), the stored path still points at the OLD
    folder, so fall back to the same file name in the current playlists/ folder.
    """
    stored = src.get("csv") or ""
    if not stored:
        return ""
    if _inside(stored, PLAYLISTS_DIR) and os.path.exists(stored):
        return stored
    local = os.path.join(PLAYLISTS_DIR, re.split(r"[\\/]", stored)[-1])
    return local if os.path.exists(local) else ""


def _remove_file(path):
    try:
        os.remove(path)
        return True
    except OSError as e:
        print(f"Could not delete {path}: {e}")
        return False


def register_source(url, name, path, count):
    """Remember a playlist (or refresh its entry after a successful sync)."""
    key = canonical_url(url)
    now = time.time()
    removed_old = False
    with _sources_lock:
        data = _load_data()
        entry = next((s for s in data["sources"] if s["url"] == key), None)
        if entry is None:
            entry = {"url": key, "added": now}
            data["sources"].append(entry)
        old_path = source_csv_path(entry)      # only ever a file inside OUR playlists/ folder
        if old_path and os.path.abspath(old_path) != os.path.abspath(path):
            removed_old = _remove_file(old_path)   # playlist was renamed on Spotify/YouTube
        entry.update(name=name, csv=path, count=count, last_sync=now, error=None,
                     platform="spotify" if is_spotify_url(key) else "youtube")
        if not data["last_sync_all"]:
            data["last_sync_all"] = now    # start the 4-hour clock with the first playlist
        _save_data(data)
    if removed_old:
        _refresh_master()      # the old CSV is gone: songs only it had must leave the master list


def add_source_owner(url, user_id):
    """Record that this user wants this playlist."""
    key = canonical_url(url)
    with _sources_lock:
        data = _load_data()
        for s in data["sources"]:
            if s["url"] == key:
                owners = s.setdefault("owners", [])
                if user_id not in owners:
                    owners.append(user_id)
        _save_data(data)


def remove_source_owner(url, user_id):
    """Returns how many owners are left, or None if the source has no owner list."""
    key = canonical_url(url)
    with _sources_lock:
        data = _load_data()
        for s in data["sources"]:
            if s["url"] == key and "owners" in s:
                if user_id in s["owners"]:
                    s["owners"].remove(user_id)
                _save_data(data)
                return len(s["owners"])
    return None


def mark_source_error(url, message):
    with _sources_lock:
        data = _load_data()
        for s in data["sources"]:
            if s["url"] == canonical_url(url):
                s["error"] = message[:300]
        _save_data(data)


def remove_source(url):
    """Stop tracking a playlist and delete its CSV (downloaded MP3s are kept)."""
    key = canonical_url(url)
    with _sources_lock:
        data = _load_data()
        keep, removed = [], None
        for s in data["sources"]:
            if s["url"] == key:
                removed = s
            else:
                keep.append(s)
        data["sources"] = keep
        _save_data(data)
    old = source_csv_path(removed) if removed else ""
    if old:
        _remove_file(old)
    _refresh_master()          # without this the removed playlist's songs stayed in the master list
    return removed is not None


def migrate_legacy_sources():
    """
    One-time fix: the old headless Spotify import wrote its playlists to sources.json, a file
    nothing else read, so those playlists never appeared in /admin, were never turned into user
    playlists and could not be removed. Move them into playlist_sources.json.
    Returns how many playlists were moved.
    """
    if not os.path.exists(LEGACY_SOURCES_FILE):
        return 0
    try:
        with open(LEGACY_SOURCES_FILE, encoding="utf-8") as f:
            legacy = json.load(f)
    except (OSError, ValueError):
        return 0
    if isinstance(legacy, dict):
        legacy = legacy.get("sources", [])
    if not isinstance(legacy, list):
        return 0

    moved = 0
    with _sources_lock:
        data = _load_data()
        by_url = {s["url"]: s for s in data["sources"]}
        for old in legacy:
            if not isinstance(old, dict) or not old.get("url"):
                continue
            key = canonical_url(old["url"])
            owners = [o for o in (old.get("owners") or [])]
            if key in by_url:                                   # already known: just merge owners
                known = by_url[key].setdefault("owners", [])
                known.extend(o for o in owners if o not in known)
                continue
            csv_name = "".join(c if c.isalnum() else "_" for c in key) + ".csv"
            csv_path = os.path.join(PLAYLISTS_DIR, csv_name)
            entry = {
                "url": key, "added": old.get("added") or time.time(),
                "name": old.get("name") or "Spotify playlist",
                "csv": csv_path if os.path.exists(csv_path) else "",
                "count": old.get("count", 0), "last_sync": old.get("last_sync"),
                "error": old.get("error"), "platform": "spotify", "owners": owners,
            }
            data["sources"].append(entry)
            by_url[key] = entry
            moved += 1
        if moved and not data["last_sync_all"]:
            data["last_sync_all"] = time.time()
        _save_data(data)
    try:
        os.replace(LEGACY_SOURCES_FILE, LEGACY_SOURCES_FILE + ".migrated")
    except OSError:
        pass
    return moved


def sync_sources(spotify_id=None, spotify_secret=None, youtube_key=None, allow_scraper=True, log=print):
    """
    Re-read every tracked playlist so songs added (or removed) on Spotify/YouTube show up.
    A playlist that fails (private, deleted, offline) keeps its old CSV and is retried next time.
    Returns (ok_count, failed_count).
    """
    ok = failed = 0
    for src in get_sources():
        log(f"Syncing '{src.get('name', src['url'])}'...")
        try:
            import_playlist(src["url"], spotify_id, spotify_secret, youtube_key, allow_scraper, log)
            ok += 1
        except Exception as e:
            failed += 1
            mark_source_error(src["url"], str(e))
            log(f"Could not sync '{src.get('name', src['url'])}': {e}")
    return ok, failed


# --------------------------------------------------------------------------
# One entry point for everything
# --------------------------------------------------------------------------
def import_playlist(url, spotify_id=None, spotify_secret=None, youtube_key=None,
                    allow_scraper=True, log=print):
    """
    Turn a YouTube or Spotify playlist link into playlists/<name>.csv and remember it
    for the periodic re-sync. Returns {"name", "path", "count", "method"}.
    """
    url = (url or "").strip()
    if not url:
        raise ValueError("Please enter a playlist URL.")

    if is_youtube_url(url):
        method = "YouTube API" if youtube_key else "yt-dlp"
        log(f"Reading YouTube playlist ({method})...")
        name, tracks = get_youtube_playlist_data(url, youtube_key)
        if not tracks:
            raise ValueError("The playlist is empty or could not be read.")
        path = save_playlist_csv(name, tracks, owner_url=url)
        count = len(tracks)

    elif is_spotify_url(url):
        done = False
        if spotify_id and spotify_secret:
            try:
                log("Reading Spotify playlist (API)...")
                name, tracks = get_spotify_playlist_data(url, spotify_id, spotify_secret)
                if not tracks:
                    raise ValueError("The playlist is empty or could not be read.")
                path = save_playlist_csv(name, tracks, owner_url=url)
                count, method, done = len(tracks), "Spotify API", True
            except Exception as e:
                if not allow_scraper:
                    raise
                log(f"Spotify API failed ({e}). Trying the browser scraper instead...")
        if not done:
            if not allow_scraper:
                raise ValueError("Spotify needs a Client ID and Secret (or enable the browser scraper).")
            name, path, count, method = _import_spotify_scraped(url, log)
    else:
        raise ValueError("Unrecognised link. Use a Spotify or YouTube playlist URL.")

    register_source(url, name, path, count)
    return {"name": name, "path": path, "count": count, "method": method}
