"""
master_csv.py - merges every playlists/*.csv into one de-duplicated master_playlist.csv.

The master list is what gets downloaded (downloader_core / app.py) and what the metadata
scanner (jiosaavn_scanner.py) looks songs up from. It always keeps the YouTube link of a
song when a playlist has one, so the downloader can fetch the exact video instead of
guessing with a search.
"""
import csv
import glob
import os
import threading
import time

import playlist_core

FIELDNAMES = ['title', 'artist', 'album', 'duration', 'url', 'link']
_write_lock = threading.Lock()


def _first(row, *names):
    for name in names:
        value = row.get(name)
        if value:
            return value
    return ''


def _write_atomic(path, rows):
    """Write the CSV to a temp file and swap it in, so a reader never sees a half-written file."""
    tmp = path + '.tmp'
    with open(tmp, mode='w', encoding='utf-8', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=FIELDNAMES)
        writer.writeheader()
        writer.writerows(rows)
    for attempt in range(6):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:          # Windows: the file is open in another program right now
            time.sleep(0.2)
    with open(path, mode='w', encoding='utf-8', newline='') as f:    # last resort
        writer = csv.DictWriter(f, fieldnames=FIELDNAMES)
        writer.writeheader()
        writer.writerows(rows)
    if os.path.exists(tmp):
        os.remove(tmp)


def generate_master_csv():
    """
    Rebuild master_playlist.csv from playlists/*.csv.
    Returns (total_rows, unique_songs). With no playlists the master list is emptied
    (it used to be left untouched, so songs of a removed playlist kept being downloaded).
    """
    master_path = playlist_core.MASTER_CSV
    playlists_dir = playlist_core.PLAYLISTS_DIR
    os.makedirs(playlists_dir, exist_ok=True)
    os.makedirs(os.path.dirname(os.path.abspath(master_path)), exist_ok=True)

    unique_tracks = {}
    index = playlist_core.SongIndex()
    total_rows = 0

    with _write_lock:
        for file_path in sorted(glob.glob(os.path.join(playlists_dir, '*.csv'))):
            if os.path.abspath(file_path) == os.path.abspath(master_path):
                continue
            try:
                rows = playlist_core.read_playlist_csv(file_path)
            except Exception as e:
                print(f"Error processing {os.path.basename(file_path)}: {e}")
                continue

            for row in rows:
                # Column names differ per source ('Title' / 'title' / 'Track Name' ...)
                normalized = {}
                for k, v in row.items():
                    if k:
                        normalized[str(k).strip().lower()] = str(v).strip() if v is not None else ''

                title = _first(normalized, 'title', 'track name', 'track_name', 'name', 'track')
                if not title:
                    continue
                artist = _first(normalized, 'artist', 'artist_name', 'uploader', 'channel') or 'Unknown Artist'
                album = _first(normalized, 'album', 'album_name', 'playlist') or 'Unknown Album'
                duration = _first(normalized, 'duration') or '210'
                url = _first(normalized, 'url')
                link = _first(normalized, 'link')

                total_rows += 1
                # Same song under a different spelling / playlist source counts as one song
                dedup_key = index.add(title, artist)
                existing = unique_tracks.get(dedup_key)
                if existing is None:
                    unique_tracks[dedup_key] = {
                        'title': title, 'artist': artist, 'album': album,
                        'duration': duration, 'url': url, 'link': link,
                    }
                else:
                    # same song in another playlist: keep the first row but fill in what it lacked
                    if not existing['url'] and url:
                        existing['url'] = url
                    if not existing['link'] and link:
                        existing['link'] = link

        _write_atomic(master_path, list(unique_tracks.values()))

    return total_rows, len(unique_tracks)


if __name__ == '__main__':
    result = generate_master_csv()
    print(f"Master CSV: {result[0]} rows, {result[1]} unique songs.")
