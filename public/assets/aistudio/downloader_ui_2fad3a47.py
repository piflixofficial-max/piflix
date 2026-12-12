"""
downloader_core.py - downloads the songs listed in a playlist CSV as MP3.

Files are saved as  "Artist - Title.mp3"  (the format PiFlix reads), into
song_pool/ (or the folder set in PIFLIX_MUSIC_DIR). Needs yt-dlp and ffmpeg.
Optimized for Raspberry Pi with lower default concurrency to prevent OOM/CPU spikes.
"""
import os
from concurrent.futures import ThreadPoolExecutor, as_completed

from playlist_core import (
    SONG_POOL_DIR, clean_artist, read_playlist_csv, sanitize_filename,
)


def _value(row, *keys):
    """First non-empty value among the given column names, as text.
    Column names are matched case-insensitively: playlist CSVs use 'Title'/'Artist',
    master_playlist.csv uses 'title'/'artist'."""
    lowered = {str(k).strip().lower(): v for k, v in row.items() if k}
    for key in keys:
        v = lowered.get(key.lower())
        if v is not None and str(v).strip() and str(v).lower() != "nan":
            return str(v).strip()
    return ""


def track_filename(row):
    """'Artist - Title' (without extension) for a CSV row."""
    title = sanitize_filename(_value(row, "Title", "track_name", "name") or "Unknown Title", 90)
    artist = sanitize_filename(clean_artist(_value(row, "Artist", "artist_name")), 60)
    return f"{artist or 'Unknown Artist'} - {title or 'Unknown Title'}"


def track_source(row):
    """A direct YouTube URL if the CSV has one, otherwise a YouTube search."""
    for key in ("URL", "Link"):
        v = _value(row, key)
        if v.startswith("http") and ("youtube.com" in v or "youtu.be" in v):
            return v
    title = _value(row, "Title", "track_name", "name")
    # Spotify lists every artist ("A, B, C"); a long list makes the YouTube search worse
    artist = ", ".join(a.strip() for a in _value(row, "Artist", "artist_name").split(",")[:2])
    return f"ytsearch5:{artist} {title} official audio".strip()



_AVOID_KEYWORDS = (
    "remix", "slowed", "reverb", "lofi", "lo-fi", "8d", "mashup",
    "cover", "nightcore", "bass boosted", "ringtone", "karaoke",
    "instrumental", "unplugged", "reaction", "status",
)


def _pick_official_entry(entries, requested_title):
    """Pick the best official studio audio entry from ytsearch5 results."""
    req_low = (requested_title or "").lower()
    best_entry, best_score = None, -10**9
    for idx, entry in enumerate(entries or []):
        if not entry:
            continue
        t_low = (entry.get("title") or "").lower()
        up_low = (entry.get("uploader") or entry.get("channel") or "").lower()
        desc_low = (entry.get("description") or "").lower()
        dur = entry.get("duration") or 0

        score = -idx * 2
        if up_low.endswith(" - topic"):
            score += 50
        if "provided to youtube by" in desc_low:
            score += 30
        if "official audio" in t_low:
            score += 20
        elif "official" in t_low or "vevo" in up_low:
            score += 10

        for kw in _AVOID_KEYWORDS:
            if kw in t_low and kw not in req_low:
                score -= 100
        if "dj " in t_low and "dj " not in req_low:
            score -= 100
        if " live" in t_low and "live" not in req_low:
            score -= 60
        if dur and (dur < 45 or dur > 600) and "medley" not in req_low and "extended" not in req_low:
            score -= 60

        if score > best_score:
            best_score, best_entry = score, entry
    return best_entry


def _short_error(exc):
    """One readable line from a yt-dlp / ffmpeg exception (colour codes removed)."""
    import re
    text = re.sub(r"\x1b\[[0-9;]*m", "", str(exc)).strip().splitlines()
    return (text[-1] if text else type(exc).__name__)[:220]


def download_song(row, pool=SONG_POOL_DIR):
    """Download one row. Returns (status, filename) with status in downloaded/skipped/failed."""
    import yt_dlp

    base = track_filename(row)
    filename = base + ".mp3"
    filepath = os.path.join(pool, filename)
    if os.path.exists(filepath):
        return "skipped", filename

    # '%' has a special meaning inside yt-dlp output templates, so escape it
    outtmpl = os.path.join(pool, base).replace("%", "%%") + ".%(ext)s"
    opts = {
        "format": "bestaudio/best",
        "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "192"}],
        "outtmpl": outtmpl,
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "retries": 3,
        "socket_timeout": 30,
    }
    src = track_source(row)
    req_title = _value(row, "Title", "track_name", "name")
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            if src.startswith("ytsearch"):
                info = ydl.extract_info(src, download=False)
                entries = (info or {}).get("entries") or []
                best = _pick_official_entry(entries, req_title)
                if not best:
                    return "failed", f"{filename} (YouTube search returned no results)"
                target_url = best.get("webpage_url") or best.get("url")
                ydl.download([target_url])
            else:
                info = ydl.extract_info(src, download=True)
                if not info:
                    return "failed", f"{filename} (nothing found on YouTube)"
    except Exception as e:
        return "failed", f"{filename} ({_short_error(e)})"
    if os.path.exists(filepath):
        return "downloaded", filename
    return "failed", f"{filename} (download finished but no mp3 was written - is ffmpeg installed?)"


def existing_names(pool=SONG_POOL_DIR):
    """Lower-cased names of every MP3 already in the pool (subfolders included)."""
    names = set()
    for _, _, files in os.walk(pool):
        names.update(f.casefold() for f in files)
    return names


def plan_downloads(csv_path, pool=SONG_POOL_DIR):
    """
    Work out what a CSV needs. Returns (unique_rows, to_download, already_have):
    songs repeated inside the CSV are counted once, and songs whose
    'Artist - Title.mp3' is already in the pool are not downloaded again.
    """
    have = existing_names(pool)
    unique, seen = [], set()
    for row in read_playlist_csv(csv_path):
        key = track_filename(row).casefold()
        if key not in seen:
            seen.add(key)
            unique.append(row)
    to_download = [r for r in unique if track_filename(r).casefold() + ".mp3" not in have]
    return unique, to_download, len(unique) - len(to_download)


def download_csv(csv_path, workers=1, progress=None, pool=SONG_POOL_DIR):
    """
    Download the songs of a CSV that are not in the pool yet. progress(done, total,
    message) is called from the calling thread each time a song finishes.
    Returns {"downloaded", "skipped", "failed", "failed_files"}; "skipped" counts
    songs that were already in the pool.
    
    NOTE: `workers` default has been lowered to 1 for Raspberry Pi 3B stability 
    to prevent out-of-memory crashes and 100% CPU lockups during ffmpeg extraction.
    """
    os.makedirs(pool, exist_ok=True)
    unique, rows, already = plan_downloads(csv_path, pool)

    total = len(rows)
    result = {"downloaded": 0, "skipped": already, "failed": 0, "failed_files": []}
    done = 0
    
    # Cap workers to a maximum of 2 on a resource-constrained Pi 3B
    safe_workers = max(1, min(int(workers), 2))
    
    with ThreadPoolExecutor(max_workers=safe_workers) as executor:
        futures = [executor.submit(download_song, row, pool) for row in rows]
        for future in as_completed(futures):
            status, name = future.result()
            result[status] += 1
            if status == "failed":
                result["failed_files"].append(name)
            done += 1
            if progress:
                progress(done, total, f"{status}: {name}")
    return result