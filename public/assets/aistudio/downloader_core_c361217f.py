"""
downloader_core.py - downloads the songs listed in a playlist CSV as MP3.

Files are saved as  "Artist - Title.mp3"  (the format PiFlix reads), into
song_pool/ (or the folder set in PIFLIX_MUSIC_DIR). Needs yt-dlp and ffmpeg.
"""
import os
import ytdlp_common
from concurrent.futures import ThreadPoolExecutor, as_completed

from playlist_core import (
    SONG_POOL_DIR, SongIndex, clean_artist, read_playlist_csv, sanitize_filename,
)

_AUDIO_EXT = (".mp3", ".flac", ".m4a", ".wav", ".aac", ".ogg", ".wma")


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
    artist = ", ".join(a.strip() for a in _value(row, "Artist", "artist_name").split(",")[:2])
    return f"ytsearch5:{artist} {title} official audio".strip()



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
        # Robust format fallback to prevent "Requested format is not available"
        "format": "bestaudio[ext=m4a]/bestaudio/best",
        "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "192"}],
        "outtmpl": outtmpl,
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "retries": 5,
        "socket_timeout": 30,
        "user_agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    }
    
    # Logged-in YouTube cookies (see ytdlp_common.py): needed on cloud servers
    ytdlp_common.apply_cookies(opts)

    src = track_source(row)
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            if src.startswith("ytsearch"):
                info = ydl.extract_info(src, download=False)
                entries = (info or {}).get("entries") or []
                # first search result, same as the original version
                best = next((e for e in entries if e), None)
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
    return "failed", f"{filename} (download finished but no mp3 was written - check ffmpeg)"


def existing_names(pool=SONG_POOL_DIR):
    """Lower-cased names of every MP3 already in the pool (subfolders included)."""
    names = set()
    for _, _, files in os.walk(pool):
        names.update(f.casefold() for f in files)
    return names


def pool_index(pool=SONG_POOL_DIR):
    """SongIndex of every audio file already in the pool, read from 'Artist - Title.ext' names."""
    index = SongIndex()
    for _, _, files in os.walk(pool):
        for f in files:
            stem, ext = os.path.splitext(f)
            if ext.lower() not in _AUDIO_EXT:
                continue
            artist, sep, title = stem.partition(" - ")
            if not sep:
                artist, title = "", stem
            index.add(title, artist)
    return index


def plan_downloads(csv_path, pool=SONG_POOL_DIR):
    """
    Work out what a CSV needs. Returns (unique_rows, to_download, already_have).
    Songs are compared by normalised title + first artist, not by exact file name, so
    'Tum Hi Ho (Official Video)' and 'Tum Hi Ho', or 'A, B' and 'A - Topic', count as one
    song - both inside the CSV and against the files already in the pool.
    """
    have = pool_index(pool)
    seen = SongIndex()
    unique, to_download = [], []
    for row in read_playlist_csv(csv_path):
        title = _value(row, "Title", "track_name", "name")
        artist = _value(row, "Artist", "artist_name")
        if seen.find(title, artist):
            continue
        seen.add(title, artist)
        unique.append(row)
        if not have.find(title, artist):
            to_download.append(row)
    return unique, to_download, len(unique) - len(to_download)


def download_csv(csv_path, workers=4, progress=None, pool=SONG_POOL_DIR):
    """
    Download the songs of a CSV that are not in the pool yet. progress(done, total,
    message) is called from the calling thread each time a song finishes.
    Returns {"downloaded", "skipped", "failed", "failed_files"}; "skipped" counts
    songs that were already in the pool.
    """
    os.makedirs(pool, exist_ok=True)
    unique, rows, already = plan_downloads(csv_path, pool)

    total = len(rows)
    result = {"downloaded": 0, "skipped": already, "failed": 0, "failed_files": []}
    done = 0
    with ThreadPoolExecutor(max_workers=max(1, int(workers))) as executor:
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