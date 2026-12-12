#!/usr/bin/env python3
"""
lyrics_lrclib.py - the FIRST source of lyrics: LRCLIB (https://lrclib.net, free, no key).

    lyrics_lrclib/<Artist - Title>.lrc   time-synced lyrics   (or)
    lyrics_lrclib/<Artist - Title>.txt   plain lyrics, no timestamps

This folder is deliberately NOT metadata/lyrics. metadata/lyrics holds only lyrics that Gemini has listened to and checked.
What LRCLIB gave us is a raw draft that

  1. the player shows ONLY until Gemini's checked version exists (app.get_lyrics_for: Gemini first, this folder second), and
  2. lyrics_pipeline.py hands to Gemini together with the song: Gemini checks the words against the audio, tightens the timing,
     adds timestamps to a plain .txt and the result is saved as .lrc in metadata/lyrics.

A song LRCLIB does not know is remembered in instance/lyrics_lrclib_misses.json and asked again after a week. A network error is
never remembered as "not found" (the song is simply tried again on the next pass).

    python lyrics_lrclib.py                 # download for the whole library, a batch at a time (--limit N, default 50)
    python lyrics_lrclib.py --status        # how many songs have a file / were not found / are still to do
"""
import argparse
import json
import os
import sqlite3
import sys
import time

import lyrics_core

HERE = os.path.dirname(os.path.abspath(__file__))
INSTANCE = os.path.join(HERE, 'instance')
LRCLIB_DIR = os.environ.get('PIFLIX_LRCLIB_DIR') or os.path.join(HERE, 'lyrics_lrclib')
MISS_FILE = os.path.join(INSTANCE, 'lyrics_lrclib_misses.json')
MISS_RETRY_SECS = 7 * 24 * 3600            # a song LRCLIB does not know is asked about again after a week
POLITE_DELAY = 0.4                         # seconds between two songs: LRCLIB is a free service


# --------------------------------------------------------------------------
# the folder
# --------------------------------------------------------------------------
def song_base(song_path):
    return os.path.splitext(os.path.basename(song_path or ''))[0]


def file_for(base):
    """Path of the saved LRCLIB lyrics of a song ('Artist - Title', no extension): .lrc preferred, then .txt. None if there is none."""
    if not base:
        return None
    for ext in ('.lrc', '.txt'):
        p = os.path.join(LRCLIB_DIR, base + ext)
        if os.path.isfile(p):
            return p
    return None


def read(base):
    """The saved LRCLIB lyrics as {'source': 'LRCLIB', 'synced', 'lines'} or None. Synced = it has timestamps."""
    p = file_for(base)
    return lyrics_core.read_lyrics_file(p, 'LRCLIB') if p else None


# --------------------------------------------------------------------------
# songs LRCLIB does not know
# --------------------------------------------------------------------------
def _misses():
    try:
        with open(MISS_FILE, encoding='utf-8') as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_misses(data):
    try:
        os.makedirs(os.path.dirname(MISS_FILE), exist_ok=True)
        tmp = MISS_FILE + '.%d.tmp' % os.getpid()
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, MISS_FILE)
    except OSError:
        pass                                   # only costs a repeated lookup later


def _recent_miss(base, misses=None):
    rec = (misses if misses is not None else _misses()).get(base)
    return bool(rec) and time.time() - float(rec.get('t', 0)) < MISS_RETRY_SECS


def recently_missed(base):
    """True when LRCLIB was asked about this song within the last week and did not have it."""
    return _recent_miss(base)


def is_instrumental(base):
    """True when LRCLIB said the song is an instrumental (and no lyrics file exists)."""
    rec = _misses().get(base)
    return bool(rec and rec.get('instrumental')) and not file_for(base)


# --------------------------------------------------------------------------
# download
# --------------------------------------------------------------------------
def fetch_and_save(track):
    """Ask LRCLIB for one song {'title', 'artist', 'album'?, 'duration'?, 'file_path'} and save what it has in LRCLIB_DIR.
    -> 'have' (a file was already there) | 'saved' | 'instrumental' | 'miss' (not found, or asked recently).
    RAISES on network errors, so offline is never mistaken for 'not found'."""
    base = song_base(track.get('file_path'))
    if not base:
        return 'miss'
    if file_for(base):
        return 'have'
    misses = _misses()
    if _recent_miss(base, misses):
        return 'miss'
    res = lyrics_core.fetch_lrclib(track.get('title') or '', track.get('artist') or '', track.get('album') or '', track.get('duration'))
    if res and res.get('lines'):
        lyrics_core.write_lyrics_file(LRCLIB_DIR, base, res, track.get('title') or '', track.get('artist') or '', track.get('album') or '')
        if base in misses:
            misses.pop(base, None)
            _save_misses(misses)
        return 'saved'
    misses[base] = {'t': time.time(), 'instrumental': bool(res and res.get('instrumental'))}
    _save_misses(misses)
    return 'instrumental' if res and res.get('instrumental') else 'miss'


def get_or_fetch(track):
    """The LRCLIB lyrics of a song for the Gemini hand-over: read the folder, ask LRCLIB if the song is not there yet.
    Never raises (offline = None, Gemini then writes the lyrics from the audio alone)."""
    base = song_base(track.get('file_path'))
    res = read(base)
    if res or not base:
        return res
    try:
        fetch_and_save(track)
    except Exception:
        return None
    return read(base)


# --------------------------------------------------------------------------
# the whole library, a batch at a time
# --------------------------------------------------------------------------
def library_tracks(app_db):
    db = sqlite3.connect(app_db, timeout=30)
    try:
        try:
            rows = db.execute("SELECT id, title, artist, album, duration, file_path FROM media_item WHERE media_type='audio' ORDER BY id").fetchall()
        except sqlite3.OperationalError:                       # no album column
            rows = [r[:3] + (None,) + r[3:] for r in
                    db.execute("SELECT id, title, artist, duration, file_path FROM media_item WHERE media_type='audio' ORDER BY id").fetchall()]
    finally:
        db.close()
    return [{'id': r[0], 'title': r[1] or '', 'artist': r[2] or '', 'album': r[3] or '', 'duration': r[4], 'file_path': r[5]}
            for r in rows if r[5] and os.path.isfile(r[5])]


def todo(app_db, skip=None):
    """Songs that still need a lookup: no LRCLIB file, not asked recently, and not skip(track) (the app skips songs Gemini finished)."""
    misses = _misses()
    out = []
    for t in library_tracks(app_db):
        base = song_base(t['file_path'])
        if file_for(base) or _recent_miss(base, misses) or (skip and skip(t)):
            continue
        out.append(t)
    return out


def status(app_db, skip=None):
    tracks = library_tracks(app_db)
    misses = _misses()
    have = sum(1 for t in tracks if file_for(song_base(t['file_path'])))
    return {'total': len(tracks), 'have': have,
            'not_found': sum(1 for t in tracks if not file_for(song_base(t['file_path'])) and _recent_miss(song_base(t['file_path']), misses)),
            'todo': len(todo(app_db, skip))}


def run_pass(app_db, limit=50, skip=None, should_stop=None, log=print):
    """Download for up to `limit` songs. -> {'saved', 'miss', 'instrumental', 'offline': bool}. Stops at the first network error."""
    out = {'saved': 0, 'miss': 0, 'instrumental': 0, 'offline': False}
    for t in todo(app_db, skip)[:max(1, int(limit))]:
        if should_stop and should_stop():
            break
        try:
            kind = fetch_and_save(t)
        except Exception as e:
            log(f'LRCLIB unreachable ({str(e)[:80]}) - trying again later.')
            out['offline'] = True
            break
        if kind in out:
            out[kind] += 1
        if kind == 'saved':
            log(f"LRCLIB lyrics saved: {song_base(t['file_path'])}")
        time.sleep(POLITE_DELAY)
    return out


def main():
    ap = argparse.ArgumentParser(description='Download lyrics from LRCLIB into the lyrics_lrclib folder')
    ap.add_argument('--db', default=os.path.join(INSTANCE, 'piflix.db'))
    ap.add_argument('--limit', type=int, default=50, help='songs in this run')
    ap.add_argument('--status', action='store_true')
    args = ap.parse_args()
    if not os.path.isfile(args.db):
        print('piflix.db not found: ' + args.db)
        return 1
    if args.status:
        print(json.dumps(status(args.db), indent=1))
        return 0
    r = run_pass(args.db, args.limit)
    print(f"{r['saved']} saved, {r['miss']} not found, {r['instrumental']} instrumental" + ('  (stopped: offline)' if r['offline'] else ''))
    return 1 if r['offline'] else 0


if __name__ == '__main__':
    sys.exit(main())
