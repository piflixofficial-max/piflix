"""
lyrics_core.py - finds lyrics and reads / writes .lrc files. Used by jiosaavn_scanner.py (saves one
lyrics file per song while it collects the other metadata) and by app.py (shows them in the HUD).

Sources, tried by the scanner in this order:
  1. LRCLIB (https://lrclib.net, free, no key)  - time-synced lyrics when it has them, else plain text
  2. JioSaavn lyrics endpoint                    - plain text only (best effort, see fetch_jiosaavn_lyrics)

ONLINE_LOOKUPS is False: the metadata SCAN no longer downloads lyrics from LRCLIB / JioSaavn into metadata/lyrics.
LRCLIB is used again through lyrics_lrclib.py, which saves into its OWN folder (lyrics_lrclib/) - raw drafts that Gemini then checks.
fetch_lrclib() below works regardless of this flag.
Lyrics are made by Gemini (lyrics_pipeline.py) and saved in metadata/lyrics/<Artist - Title>.lrc, recorded in metadata/wiki_data.json
(lyrics_source = GEMINI) so the app finds them by itself. Set it to True to bring the old lookups back.

Files:  <folder>/<Artist - Title>.lrc  (time-synced)   or   <Artist - Title>.txt  (plain)
Network errors are RAISED (so a caller never mistakes 'offline' for 'no lyrics'); 'not found' returns None.
"""

ONLINE_LOOKUPS = False        # True = ask LRCLIB / JioSaavn for lyrics again (the old behaviour)

import html
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request

USER_AGENT = "PiFlix/1.0 (self-hosted media server)"
LRC_STAMP = re.compile(r'\[(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]')


# --------------------------------------------------------------------------
# LRC text <-> lines
# --------------------------------------------------------------------------
def parse_lrc(text):
    """'[01:23.45] some line' -> [{'t': 83.45, 'text': 'some line'}], sorted by time. A line may carry several stamps."""
    out = []
    for raw in (text or '').splitlines():
        stamps = list(LRC_STAMP.finditer(raw))
        if not stamps:
            continue
        words = LRC_STAMP.sub('', raw).strip()
        for m in stamps:
            frac = m.group(3) or '0'
            t = int(m.group(1)) * 60 + int(m.group(2)) + int(frac) / (10 ** len(frac))
            out.append({'t': round(t, 2), 'text': words})
    out.sort(key=lambda x: x['t'])
    return out


def lyrics_result(source, synced_text=None, plain_text=None):
    """Normalise what a source gave us into {'source', 'synced': bool, 'lines': [{'t', 'text'}]} (or None)."""
    if synced_text:
        lines = parse_lrc(synced_text)
        if lines:
            return {'source': source, 'synced': True, 'lines': lines}
    plain = (plain_text or synced_text or '').strip()
    if plain:
        rows = [LRC_STAMP.sub('', l).rstrip() for l in plain.splitlines()]
        return {'source': source, 'synced': False, 'lines': [{'t': None, 'text': l} for l in rows]}
    return None


def to_lrc_text(result, title='', artist='', album=''):
    """The text of an .lrc file (synced) or .txt file (plain) for a result."""
    if result.get('synced'):
        head = [f'[{k}:{v}]' for k, v in (('ti', title), ('ar', artist), ('al', album), ('by', 'PiFlix')) if v]
        body = []
        for l in result['lines']:
            t = float(l['t'])
            body.append(f"[{int(t // 60):02d}:{t % 60:05.2f}]{l['text']}")
        return '\n'.join(head + body) + '\n'
    return '\n'.join(l['text'] for l in result['lines']) + '\n'


def write_lyrics_file(folder, base, result, title='', artist='', album=''):
    """Save a result as <folder>/<base>.lrc or .txt (removing the other one). Returns the path."""
    os.makedirs(folder, exist_ok=True)
    ext = '.lrc' if result.get('synced') else '.txt'
    path = os.path.join(folder, base + ext)
    other = os.path.join(folder, base + ('.txt' if ext == '.lrc' else '.lrc'))
    tmp = path + '.part'
    with open(tmp, 'w', encoding='utf-8') as f:
        f.write(to_lrc_text(result, title, artist, album))
    os.replace(tmp, path)
    if os.path.exists(other):
        try:
            os.remove(other)
        except OSError:
            pass
    return path


def read_lyrics_file(path, source='SAVED_FILE'):
    """Read a .lrc / .txt file into a result dict, or None."""
    for enc in ('utf-8-sig', 'utf-16', 'cp1252'):
        try:
            with open(path, 'r', encoding=enc) as f:
                text = f.read()
            break
        except (UnicodeError, OSError):
            text = None
    if not text:
        return None
    if path.lower().endswith('.lrc'):
        return lyrics_result(source, synced_text=text)
    return lyrics_result(source, plain_text=text)


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------
def _norm(text):
    return ''.join(ch for ch in str(text or '').casefold() if ch.isalnum() or '\u0900' <= ch <= '\u0DFF')


def clean_song_title(title):
    """'Tum Hi Ho (From "Aashiqui 2")' / 'Song - Remastered' -> 'Tum Hi Ho' / 'Song' (better hit rate)."""
    t = re.sub(r'\s*[\(\[].*?[\)\]]', '', title or '')
    t = re.split(r'\s+-\s+(?:from|remaster|live|feat|official)', t, flags=re.I)[0]
    return t.strip() or (title or '').strip()


def split_artists(artist):
    """'Pritam, Shaan' -> ['Pritam, Shaan', 'Pritam', 'Shaan'] (also splits on & ; / feat. ft.)"""
    if not artist or artist.strip().lower() in ('unknown artist', 'unknown'):
        return []
    parts = [p.strip() for p in re.split(r'\s*(?:,|&|;|/|\bfeat\.?|\bft\.?)\s*', artist, flags=re.I) if p.strip()]
    return list(dict.fromkeys([artist.strip()] + parts))


def _same_title(wanted_norms, got):
    g = _norm(got)
    if not g:
        return False
    return any(g == w or (min(len(g), len(w)) >= 4 and (g in w or w in g)) for w in wanted_norms if w)


def _http_json(url, timeout=8):
    req = urllib.request.Request(url, headers={'User-Agent': USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode('utf-8', 'replace'))


def _lrclib_get(path, params):
    try:
        return _http_json('https://lrclib.net/api/' + path + '?' + urllib.parse.urlencode(params))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise


# --------------------------------------------------------------------------
# sources
# --------------------------------------------------------------------------
def fetch_lrclib(title, artist='', album='', duration=None):
    """Lyrics from LRCLIB as a result dict ('instrumental': True for instrumentals), None if not there. Raises on network errors."""
    known_album = album and album.strip().lower() not in ('unknown album', 'unknown')
    dur = int(round(duration)) if duration else None
    titles = [t for t in dict.fromkeys([title, clean_song_title(title)]) if t]
    artists = split_artists(artist)
    wanted = [_norm(t) for t in titles]

    hit = None
    for t in titles:                                           # 1) exact lookup
        for ar in artists:
            p = {'track_name': t, 'artist_name': ar}
            if known_album: p['album_name'] = album
            if dur: p['duration'] = dur
            hit = _lrclib_get('get', p)
            if not hit and len(p) > 2:
                hit = _lrclib_get('get', {'track_name': t, 'artist_name': ar})
            if hit: break
        if hit: break

    if not hit:                                                # 2) fuzzy search
        pool = []
        for t in titles:
            queries = [{'track_name': t, 'artist_name': ar} for ar in artists] + [{'track_name': t}]
            for q in queries:
                pool += _lrclib_get('search', q) or []
                if len(pool) >= 5: break
            if pool: break
        pool = [r for r in pool if (r.get('syncedLyrics') or r.get('plainLyrics') or r.get('instrumental'))
                and _same_title(wanted, r.get('trackName'))]
        if dur:
            pool = [r for r in pool if abs((r.get('duration') or 0) - dur) <= 6]
        if pool:
            anorms = [_norm(a) for a in artists[1:] or artists]
            def key(r):
                an = _norm(r.get('artistName'))
                return (0 if any(a and a in an for a in anorms) else 1,
                        0 if r.get('syncedLyrics') else 1,
                        abs((r.get('duration') or 0) - (dur or 0)))
            pool.sort(key=key)
            hit = pool[0]
    if not hit:
        return None
    res = lyrics_result('LRCLIB', synced_text=hit.get('syncedLyrics'), plain_text=hit.get('plainLyrics'))
    if res:
        return res
    if hit.get('instrumental'):
        return {'source': 'LRCLIB', 'synced': False, 'instrumental': True, 'lines': []}
    return None


def fetch_jiosaavn_lyrics(song_id):
    """Plain-text lyrics from JioSaavn for a song id (best effort: unofficial endpoint, may change). None if it has none."""
    if not song_id:
        return None
    url = ('https://www.jiosaavn.com/api.php?__call=lyrics.getLyrics&lyrics_id=' + urllib.parse.quote(str(song_id)) +
           '&ctx=web6dot0&api_version=4&_format=json&_marker=0')
    data = _http_json(url)
    text = data.get('lyrics') if isinstance(data, dict) else None
    if not text:
        return None
    text = re.sub(r'<br\s*/?>', '\n', str(text), flags=re.I)
    text = html.unescape(re.sub(r'<[^>]+>', '', text))
    return lyrics_result('JIOSAAVN', plain_text=text)
