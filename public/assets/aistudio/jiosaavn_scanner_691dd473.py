"""
jiosaavn_scanner.py - fetches metadata, high-res album art and LYRICS from the JioSaavn API / LRCLIB for every
song in master_playlist.csv, and matches the results back to the songs on disk.

Cache file:  metadata/wiki_data.json  (the name is kept from the first version of PiFlix)
Album art:   metadata/album_art/<Artist - Title>.jpg
Lyrics:      metadata/lyrics/<Artist - Title>.lrc  (time-synced)  or  .txt  (plain)   - see lyrics_core.py

Each cache entry is stored under the key "Artist - Title" (as written in the master CSV) and
also remembers 'file_base': the exact "Artist - Title" name the downloader gives the MP3.
That is what app.py / metadata_sync.py match library files against (match_track()).

What changed compared with the first version:
  * master_playlist.csv has LOWER-case headers (title, artist). The scanner read "Title" and
    "Artist", got empty strings for every row and skipped the whole library.
  * 'Not found' answers are remembered for a week instead of being searched again on every scan;
    network errors are NOT remembered as 'not found'.
  * The best of 5 search results is taken (checked against the title) instead of blindly the first.
  * Progress goes through log() so it appears in the /admin job log.
"""
import contextlib
import difflib
import html
import json
import os
import re
import threading
import time
import urllib.parse
import urllib.request

import lyrics_core
from downloader_core import track_filename
from playlist_core import BASE_DIR, MASTER_CSV, read_playlist_csv, sanitize_filename

METADATA_DIR = os.path.join(BASE_DIR, "metadata")
ART_DIR = os.path.join(METADATA_DIR, "album_art")
LYRICS_DIR = os.path.join(METADATA_DIR, "lyrics")
WIKI_JSON = os.path.join(METADATA_DIR, "wiki_data.json")

RETRY_NOT_FOUND_SECONDS = 7 * 86400      # search a 'not found' song again after a week
RETRY_LYRICS_SECONDS = 7 * 86400         # look for lyrics of a song again after a week if none were found
RETRY_ART_SECONDS = 86400                # ... and retry a failed image download after a day
_USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
               "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")

_cache_lock = threading.Lock()
_scan_lock = threading.Lock()

# --------------------------------------------------------------------------
# Cleaning YouTube-style titles into a search query
# --------------------------------------------------------------------------
_LEADING_LABELS = [
    'geet mp3', 'zee music company', 't-series', 't series', 'sony music india', 'sony music',
    'yrf', 'saregama', 'dharma productions', 'desi melodies', 'dm - desi melodies', 'speed records',
    'humble music', 'juke dock', 'gaane filmi', 'musical planet', 'nv production official',
    'sun tv', 'mass appeal india', 'armoon flip', 'harshita singh', 'vdj deb', 'sush & yohan music',
    'invertog', 'sunix thakor', 'harzero - bb music', 'saahel', 'sick bass', 'loststoriesmusic',
    'dj samz', 'ansick', 'dj shadow dubai', 'bees skull', 'djchetasofficial', 'ekshatek',
    'abhishek raut', 'dj ilham', 'jaz scape', 'v.c. beats', 'xclbr music',
    'shrylox', 'tanzeel khan', 'work space', 'the socio boy', 'netflix india', 'universal music india',
]
_CHANNEL_WORDS = ['music', 'records', 'official', 't-series', 'zee', 'vevo', 'yt', 'studio', 'films',
                  'company', 'entertainment', 'planet', 'audio']
_JUNK_WORDS = [
    'full video', 'full song', 'official video', 'official music video',
    'lyrical video', 'music video', 'lyrical', 'video song', 'audio',
    'remix', 'mashup', 'official', 'video', 'song', 'hd', '4k',
    'title track', 'bass boosted', 'slowed', 'reverb', 'cover', 'unplugged',
    'visualiser', 'lyrics', 'status', 'audio song',
]
_JUNK_RE = re.compile(r'\b(?:' + '|'.join(re.escape(w) for w in sorted(_JUNK_WORDS, key=len, reverse=True)) + r')\b',
                      re.IGNORECASE)
_BAD_ARTIST_LABELS = [
    't-series', 't series', 'zee music', 'sony music', 'speed records',
    'geet mp3', 'desi melodies', 'humble music', 'yrf', 'saregama', 'juke dock', 'dharma',
    'sush & yohan music', 'sunix thakor', 'dj samz', 'saahel', 'dhruvan moorthy', 'farooq', 'mr.nishad 17',
    'unknown artist',
]
# Keep letters, digits and spaces of ANY script. \u0900-\u0DFF covers Devanagari, Bengali, Gurmukhi
# (Punjabi), Gujarati, Tamil, Telugu, Kannada, Malayalam; their vowel signs are not matched by \w.
_STRIP_SYMBOLS = re.compile(r'[^\w\s\u0900-\u0DFF]')


def clean_parts(raw_title, raw_artist):
    """Returns (title_clean, artist_clean): YouTube channel prefixes, labels and SEO junk removed."""
    t = str(raw_title)

    # 1. Leading channel / label prefix before a separator (- or :)
    t_lower = t.lower()
    for label in _LEADING_LABELS:
        if t_lower.startswith(label):
            t = re.sub(r'^(?:' + re.escape(label) + r')\s*[\-\:\u2013\|\s]+\s*', '', t, flags=re.IGNORECASE)
            break

    # "Uploader / Channel - Song Title"
    if ' - ' in t:
        first, rest = t.split(' - ', 1)
        if any(word in first.lower() for word in _CHANNEL_WORDS):
            t = rest

    # 2. Text inside brackets
    t = re.sub(r'\(.*?\)|\[.*?\]|\{.*?\}', ' ', t)
    # 3. Everything after a pipe or ft. / feat.
    t = re.split(r'\||\bft\.|\bfeat\.', t, flags=re.IGNORECASE)[0]
    # 4. YouTube junk words
    t = _JUNK_RE.sub(' ', t)
    # 5. Symbols
    title_clean = ' '.join(_STRIP_SYMBOLS.sub(' ', t).split())

    # 6. Artist: drop channel names / labels that ruin the search
    a = str(raw_artist).lower()
    if any(label in a for label in _BAD_ARTIST_LABELS):
        artist_clean = ""
    else:
        a = re.split(r',|&| x | feat | ft ', a)[0]
        artist_clean = ' '.join(_STRIP_SYMBOLS.sub(' ', a).split())
    return title_clean, artist_clean


def clean_search_query(raw_title, raw_artist):
    title_clean, artist_clean = clean_parts(raw_title, raw_artist)
    return ' '.join(f"{title_clean} {artist_clean}".split())


def _norm(text):
    """Lower-case letters/digits of any script only: 'Tum Hi Ho (Full)' -> 'tumhihofull'."""
    return ''.join(ch for ch in str(text or '').casefold() if ch.isalnum() or '\u0900' <= ch <= '\u0DFF')


# --------------------------------------------------------------------------
# JioSaavn API
# --------------------------------------------------------------------------
def _http_json(url, timeout=12):
    req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode('utf-8', 'replace'))


def _best_result(results, title_clean, artist_clean):
    """Pick the search result that really is this song (not just whatever came first)."""
    if not results:
        return None
    if not title_clean:
        return None                       # only an artist name to go on: too risky
    if not title_clean.isascii():
        return results[0]                 # Hindi/Punjabi query: JioSaavn titles are romanised, cannot compare
    want = _norm(title_clean)
    want_artist = _norm(artist_clean)
    best, best_score = None, 0.0
    for r in results:
        got = _norm(html.unescape(str(r.get('title') or r.get('song') or '')))
        if not got or not want:
            continue
        if got == want:
            score = 1.0
        elif min(len(got), len(want)) >= 4 and (got in want or want in got):
            score = 0.9
        else:
            score = difflib.SequenceMatcher(None, want, got).ratio()
        if want_artist and want_artist in _norm(html.unescape(str(r.get('primary_artists') or ''))):
            score += 0.1
        if score > best_score:
            best, best_score = r, score
    return best if best_score >= 0.5 else None


def get_jiosaavn_metadata(title, artist):
    """
    Search the unofficial JioSaavn API. Returns a metadata dict, or None when the song is not
    there. Network / API errors are raised (so they are not mistaken for 'not found').
    """
    title_clean, artist_clean = clean_parts(title, artist)
    query = ' '.join(f"{title_clean} {artist_clean}".split())
    if not query:
        return None

    url = ("https://www.jiosaavn.com/api.php?__call=search.getResults"
           f"&q={urllib.parse.quote(query)}&n=5&p=1&_format=json&_marker=0&ctx=web6dot0")
    data = _http_json(url)
    results = data.get('results') if isinstance(data, dict) else None
    track = _best_result(results or [], title_clean, artist_clean)
    if not track:
        return None

    art_url = track.get('image', '') or ''
    if art_url:
        art_url = art_url.replace('150x150', '500x500')
    return {
        "title": html.unescape(track.get('title') or title),
        "artist": html.unescape(track.get('primary_artists') or artist),
        "album": html.unescape(track.get('album') or 'Unknown Album'),
        "released": track.get('year', ''),
        "art_url": art_url,
        "language": track.get('language', 'Unknown'),
        "jiosaavn_id": str(track.get('id') or ''),
        "has_lyrics": str(track.get('has_lyrics', '')).lower() == 'true',
    }


# --------------------------------------------------------------------------
# Album art + cache file
# --------------------------------------------------------------------------
def ensure_art(track_key, art_url, log=print):
    """
    Make sure the album art file exists on disk.
    Returns the local file path if it exists (already there or just downloaded), else None.
    """
    if not art_url:
        return None
    os.makedirs(ART_DIR, exist_ok=True)
    art_path = os.path.join(ART_DIR, sanitize_filename(track_key) + ".jpg")
    if os.path.exists(art_path) and os.path.getsize(art_path) > 0:
        return art_path

    part = art_path + ".part"
    try:
        req = urllib.request.Request(art_url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=15) as resp, open(part, "wb") as out:
            out.write(resp.read())
        if os.path.getsize(part) == 0:
            raise OSError("empty image")
        os.replace(part, art_path)
        return art_path
    except Exception as e:
        log(f"  -> Art download failed: {e}")
        if os.path.exists(part):
            try:
                os.remove(part)
            except OSError:
                pass
        return None


def resolve_art(path):
    """An existing album-art file for a stored path (also finds it if the project folder moved)."""
    if not path:
        return None
    if os.path.exists(path):
        return path
    alt = os.path.join(ART_DIR, re.split(r'[\\/]', str(path))[-1])
    return alt if os.path.exists(alt) else None


def load_cache():
    with _cache_lock:
        if os.path.exists(WIKI_JSON):
            try:
                with open(WIKI_JSON, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    return data
            except (OSError, ValueError):
                pass
    return {}


@contextlib.contextmanager
def _file_lock(timeout=15):
    """Lock for wiki_data.json that works ACROSS processes: the app's scanner and the lyrics pipeline (a separate process) both write it."""
    os.makedirs(METADATA_DIR, exist_ok=True)
    lock, t0, fd = WIKI_JSON + ".lock", time.time(), None
    while True:
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except FileExistsError:
            try:
                if time.time() - os.path.getmtime(lock) > 60:       # left behind by a crashed process
                    os.remove(lock)
                    continue
            except OSError:
                pass
            if time.time() - t0 > timeout:                          # never block for good: go on without the lock
                break
            time.sleep(0.05)
    try:
        yield
    finally:
        if fd is not None:
            os.close(fd)
            try:
                os.remove(lock)
            except OSError:
                pass


def _write_cache(cache):
    with _cache_lock:
        os.makedirs(METADATA_DIR, exist_ok=True)
        tmp = WIKI_JSON + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cache, f, indent=2, ensure_ascii=False)
        os.replace(tmp, WIKI_JSON)          # never leaves a half-written cache behind


def _merge_gemini_lyrics(cache):
    """Lyrics that Gemini saved (from the lyrics pipeline process) while this scan was running must survive when the scan saves."""
    try:
        with open(WIKI_JSON, "r", encoding="utf-8") as f:
            disk = json.load(f)
    except (OSError, ValueError):
        return
    if not isinstance(disk, dict):
        return
    for key, d in disk.items():
        if not isinstance(d, dict) or d.get("lyrics_source") != "GEMINI":
            continue
        cur = cache.get(key)
        if cur is None:
            if d.get("lyrics_only"):
                cache[key] = d
        elif isinstance(cur, dict) and (cur.get("lyrics_source") != "GEMINI" or d.get("lyrics_tried_at", 0) > cur.get("lyrics_tried_at", 0)):
            for k in ("lyrics_file", "lyrics_synced", "lyrics_source", "lyrics_tried_at"):
                if k in d:
                    cur[k] = d[k]
            cur.pop("lyrics_instrumental", None)


def save_cache(cache):
    with _file_lock():
        _merge_gemini_lyrics(cache)
        _write_cache(cache)


# --------------------------------------------------------------------------
# Lyrics: one .lrc / .txt file per song, saved next to the other metadata
# --------------------------------------------------------------------------
def resolve_lyrics(path):
    """An existing lyrics file for a stored path (also finds it if the project folder moved)."""
    if not path:
        return None
    if os.path.exists(path):
        return path
    alt = os.path.join(LYRICS_DIR, re.split(r'[\\/]', str(path))[-1])
    return alt if os.path.exists(alt) else None


def ensure_lyrics(entry, csv_title, csv_artist, log=print):
    """
    Make sure a cache entry has its lyrics file. Searches by the clean JioSaavn title/artist/album first,
    then by the names in the master CSV. Returns 'have' (nothing to do), 'saved', 'none' (not found: remembered
    for a week), or 'error' (network problem: NOT remembered, tried again next scan).
    """
    if not lyrics_core.ONLINE_LOOKUPS:                  # lyrics are made by Gemini now (lyrics_pipeline.py): no LRCLIB / JioSaavn lookups
        return "have"
    if resolve_lyrics(entry.get("lyrics_file")) or entry.get("lyrics_instrumental"):
        return "have"
    if time.time() - entry.get("lyrics_tried_at", 0) < RETRY_LYRICS_SECONDS:
        return "have"
    base = sanitize_filename(entry.get("file_base") or f"{csv_artist} - {csv_title}")
    title, artist, album = entry.get("title") or csv_title, entry.get("artist") or csv_artist, entry.get("album") or ""
    res = None
    try:
        res = lyrics_core.fetch_lrclib(title, artist, album)
        if not res and (title, artist) != (csv_title, csv_artist):
            c_title, c_artist = clean_parts(csv_title, csv_artist)
            if c_title:
                res = lyrics_core.fetch_lrclib(c_title, c_artist)
        if not res and entry.get("has_lyrics") and entry.get("jiosaavn_id"):
            res = lyrics_core.fetch_jiosaavn_lyrics(entry["jiosaavn_id"])
    except Exception as e:
        log(f"  -> lyrics lookup failed: {e}")
        return "error"
    entry["lyrics_tried_at"] = time.time()
    if not res:
        return "none"
    if res.get("instrumental"):
        entry["lyrics_instrumental"] = True
        return "saved"
    try:
        entry["lyrics_file"] = lyrics_core.write_lyrics_file(LYRICS_DIR, base, res, title, artist, album)
    except OSError as e:
        log(f"  -> lyrics file not written: {e}")
        return "error"
    entry["lyrics_synced"] = bool(res.get("synced"))
    entry["lyrics_source"] = res.get("source")
    return "saved"


_lyr_index = {"mtime": None, "index": None}


def lyrics_for_file_base(base_name):
    """Saved lyrics result ({'source','synced','lines'}) for a library file name ('Artist - Title', no extension), or None.
    Read from metadata/wiki_data.json (lyrics_file / lyrics_source) - rebuilt automatically whenever that file changes."""
    try:
        stt = os.stat(WIKI_JSON)
    except OSError:
        return None
    stamp = (stt.st_mtime, stt.st_size)
    if _lyr_index["mtime"] != stamp:                        # rebuild only when a scan or Gemini wrote a new cache
        _lyr_index["mtime"], _lyr_index["index"] = stamp, build_match_index(load_cache(), lyrics=True)
    entry = match_track(_lyr_index["index"], base_name)
    if not entry:
        return None
    if entry.get("lyrics_source") == "GEMINI" and _norm(entry.get("file_base")) != _norm(base_name):
        return None                                         # Gemini lyrics belong to ONE song: never taken from a loosely similar name
    path = resolve_lyrics(entry.get("lyrics_file"))
    return lyrics_core.read_lyrics_file(path, entry.get("lyrics_source") or "SAVED_FILE") if path else None


def save_gemini_lyrics(base, lrc_text):
    """Lyrics made by Gemini (lyrics_pipeline.py): saved as metadata/lyrics/<base>.lrc and recorded in metadata/wiki_data.json
    (lyrics_file / lyrics_source = GEMINI), so lyrics_for_file_base() - and with it the player - finds them by itself.
    base = the library file's name without extension ('Artist - Title'). A song the JioSaavn scan never matched gets a small
    'lyrics_only' entry (it is ignored by the metadata matching). Returns the path of the .lrc file."""
    base = str(base or "").strip()
    if not base:
        raise ValueError("no song name to save the lyrics under")
    os.makedirs(LYRICS_DIR, exist_ok=True)
    path = os.path.join(LYRICS_DIR, base + ".lrc")
    tmp = path + ".part"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(lrc_text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    try:
        os.remove(os.path.join(LYRICS_DIR, base + ".txt"))  # the plain-text version of the same song is replaced
    except OSError:
        pass
    with _file_lock():
        cache = load_cache()
        entry = build_match_index(cache)["exact"].get(_norm(base))      # exact name only: never another song's entry
        if entry is None:
            key = "lyrics::" + base
            entry = cache.get(key)
            if not isinstance(entry, dict):
                entry = cache[key] = {"file_base": base, "lyrics_only": True}
        entry.update(lyrics_file=path, lyrics_synced=True, lyrics_source="GEMINI", lyrics_tried_at=time.time())
        entry.pop("lyrics_instrumental", None)
        _write_cache(cache)
    return path


# --------------------------------------------------------------------------
# Matching cache entries to files / database rows
# --------------------------------------------------------------------------
def build_match_index(cache, lyrics=False):
    """Index of the usable (non-error) cache entries, for match_track(). lyrics=True: the entries that carry a lyrics file instead
    (also a 'not found' or lyrics-only one), Gemini's first."""
    exact, loose = {}, []
    items = list(cache.items())
    if lyrics:
        items = sorted(((k, d) for k, d in items if isinstance(d, dict) and d.get("lyrics_file")),
                       key=lambda kv: kv[1].get("lyrics_source") != "GEMINI")
    for key, data in items:
        if not isinstance(data, dict):
            continue
        if not lyrics and ("error" in data or data.get("lyrics_only")):
            continue
        for name in (data.get("file_base"), key):
            n = _norm(name)
            if n:
                exact.setdefault(n, data)
                loose.append((n, data))
    return {"exact": exact, "loose": loose}


def match_track(index, base_name):
    """
    Cache entry for a library file name ('Artist - Title', no extension), or None.
    1. same name ignoring case/punctuation (this is how every downloaded song matches);
    2. one name contains the other (long names the downloader cut off at 90 characters), but
       only when the shorter one has 12+ letters. The old code accepted ANY substring, and an
       empty name (a file name with no Latin/Devanagari letters) matched the first cache entry.
    """
    wanted = _norm(base_name)
    if not wanted:
        return None
    hit = index["exact"].get(wanted)
    if hit:
        return hit
    best, best_len = None, 0
    for name, data in index["loose"]:
        short = min(len(name), len(wanted))
        if short >= 12 and short > best_len and (name in wanted or wanted in name):
            best, best_len = data, short
    return best


# --------------------------------------------------------------------------
# The scan
# --------------------------------------------------------------------------
def _pick(row, *names):
    lowered = {str(k).strip().lower(): v for k, v in row.items() if k}
    for name in names:
        v = lowered.get(name)
        if v is not None and str(v).strip():
            return str(v).strip()
    return ""

def youtube_thumb_url(url):
    m = re.search(r'(?:v=|youtu\.be/)([\w-]{11})', url or '')
    return f"https://i.ytimg.com/vi/{m.group(1)}/hqdefault.jpg" if m else None

def run_scanner(log=print, retry_not_found=False, progress=None):
    """
    Look up every song of master_playlist.csv that is not in the cache yet.
    log(message) gets the progress lines; progress(done, total) is optional.
    Returns {"matched", "not_found", "skipped", "errors"}.
    """
    stats = {"matched": 0, "not_found": 0, "skipped": 0, "errors": 0, "lyrics": 0}
    if not os.path.exists(MASTER_CSV):
        log("No master_playlist.csv found. Import a playlist first.")
        return stats
    if not _scan_lock.acquire(blocking=False):
        log("A metadata scan is already running.")
        return stats

    try:
        os.makedirs(ART_DIR, exist_ok=True)
        cache = load_cache()
        todo, seen = [], set()
        for row in read_playlist_csv(MASTER_CSV):
            title = _pick(row, "title", "track_name", "name")
            artist = _pick(row, "artist", "artist_name")
            url = _pick(row, "url")
            if not title:
                continue
            key = f"{artist} - {title}"
            if key in seen:
                continue
            seen.add(key)
            todo.append((key, title, artist, track_filename({"Title": title, "Artist": artist}), url))

        total = len(todo)
        log(f"Scanning {total} tracks via JioSaavn API...")
        unsaved, failures = 0, 0
        lyr_fail = 0                    # lyrics lookups failing in a row: stop trying them this scan

        def add_lyrics(entry, title, artist, i):
            """Lyrics step for one cache entry. Returns True when the entry changed (cache needs saving)."""
            nonlocal lyr_fail
            if lyr_fail >= 3:
                return False
            before = (entry.get('lyrics_file'), entry.get('lyrics_tried_at'))
            state = ensure_lyrics(entry, title, artist, log)
            if state == 'error':
                lyr_fail += 1
                if lyr_fail >= 3:
                    log('Lyrics lookups keep failing (offline?). Skipping lyrics for the rest of this scan.')
                return False
            if state == 'have':
                return False
            lyr_fail = 0
            if state == 'saved':
                stats['lyrics'] += 1
                log(f"[{i}/{total}] Lyrics saved ({'synced' if entry.get('lyrics_synced') else 'plain'}): {entry.get('file_base')}")
            time.sleep(0.4)
            return (entry.get('lyrics_file'), entry.get('lyrics_tried_at')) != before
        try:
            for i, (key, title, artist, base, url) in enumerate(todo, start=1):
                if progress:
                    progress(i, total)
                cached = cache.get(key)

                # ---- already looked up successfully ----
                if isinstance(cached, dict) and "error" not in cached:
                    changed = False
                    if cached.get("file_base") != base:          # also fills in older cache entries
                        cached["file_base"] = base
                        changed = True
                    has_art = cached.get("local_art") and os.path.exists(cached["local_art"])
                    if not has_art and cached.get("art_url") \
                            and time.time() - cached.get("art_failed_at", 0) > RETRY_ART_SECONDS:
                        local = ensure_art(key, cached["art_url"], log)
                        if local:
                            cached["local_art"] = local
                            cached.pop("art_failed_at", None)
                            log(f"[{i}/{total}] Art saved: {key}")
                        else:
                            cached["art_failed_at"] = time.time()
                        changed = True
                    changed = add_lyrics(cached, title, artist, i) or changed
                    unsaved += changed
                    stats["skipped"] += 1
                    if unsaved >= 25:
                        save_cache(cache)
                        unsaved = 0
                    continue

                # ---- 'not found' recently: do not hammer the API ----
                if isinstance(cached, dict) and not retry_not_found \
                        and time.time() - cached.get("tried_at", 0) < RETRY_NOT_FOUND_SECONDS:
                    stats["skipped"] += 1
                    continue

                # ---- new song (or 'not found' long ago) ----
                log(f"[{i}/{total}] Cleaning & Searching: {key}")
                try:
                    meta = get_jiosaavn_metadata(title, artist)
                except Exception as e:
                    failures += 1
                    stats["errors"] += 1
                    log(f"  -> request failed: {e}")
                    if failures >= 5:
                        log("Five requests failed in a row (offline, or JioSaavn is blocking us). "
                            "Stopping; the next scan continues from here.")
                        break
                    time.sleep(1.5)
                    continue
                failures = 0

                if meta:
                    meta["file_base"] = base
                    local = ensure_art(key, meta.get("art_url"), log)
                    if local:
                        meta["local_art"] = local
                    cache[key] = meta
                    stats["matched"] += 1
                    add_lyrics(meta, title, artist, i)
                    log(f"  -> MATCHED: {meta.get('album')} | {meta.get('language')} ({meta.get('released')})")
                else:
                    thumb = youtube_thumb_url(url)
                    local = ensure_art(key, thumb, log) if thumb else None
                    if local:
                        cache[key] = {"album": "Unknown Album", "art_url": thumb,
                                      "local_art": local, "file_base": base,
                                      "source": "youtube-thumbnail"}
                        stats["matched"] += 1
                        log("  -> No JioSaavn match, using YouTube thumbnail")
                        add_lyrics(cache[key], title, artist, i)
                    else:
                        cache[key] = {"error": "Not found in JioSaavn Database",
                                      "tried_at": time.time(), "file_base": base}
                        stats["not_found"] += 1
                        log("  -> Not found.")
                unsaved += 1
                if unsaved >= 10:
                    save_cache(cache)
                    unsaved = 0
                time.sleep(0.5)
        finally:
            save_cache(cache)

        log(f"Metadata scan finished: {stats['matched']} matched, {stats['not_found']} not found, "
            f"{stats['skipped']} already done, {stats['errors']} errors, {stats['lyrics']} lyrics files saved.")
        return stats
    finally:
        _scan_lock.release()


if __name__ == "__main__":
    run_scanner()