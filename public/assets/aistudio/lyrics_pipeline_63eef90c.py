#!/usr/bin/env python3
"""
lyrics_pipeline.py - lyrics for every song, written by Gemini.

    python lyrics_pipeline.py --stage gemini      # Gemini listens to each song, writes the lyrics, listens again and checks them
    python lyrics_pipeline.py --audit             # which songs have full, synced lyrics - and which do not (fast, no Gemini needed)
    python lyrics_pipeline.py --status            # JSON: login, queue counts

For each song: Gemini writes synced lyrics (they must cover the FULL song), then listens again and tightens the timing. Only the checked
version is saved: metadata/lyrics/<song>.lrc + metadata/wiki_data.json - the app picks it up by itself and listeners see the lyrics at once.
The song's old .lrc/.txt files next to the audio are backed up in instance/lyrics_backups and removed. The audio and piflix.db are never
changed, so playback is never interrupted.

EVERY audio track in media_item goes through it - also when a .lrc, .txt, tag or cached lyric already exists - because existing lyrics are
sometimes simply wrong. A song that fails 3 times is skipped until it is requeued (--audit --requeue).

Needs:  Gemini CLI  (npm install -g @google/gemini-cli, then run `gemini` once and log in)  OR a Gemini API key
        ffmpeg + ffprobe
"""
import argparse
import base64
import collections
import json
import os
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import threading
import time

import lyrics_lrclib

HERE = os.path.dirname(os.path.abspath(__file__))
INSTANCE = os.path.join(HERE, 'instance')
STAGING = os.path.join(INSTANCE, 'lyrics_staging')          # scratch folder: the small copy of the song Gemini listens to (never inside a music folder)
OLD_STAGING = os.path.join(INSTANCE, 'kaggle_staging')      # leftovers of the earlier two-stage versions: cleaned up
BACKUP_DIR = os.path.join(INSTANCE, 'lyrics_backups')
STATE_DB = os.path.join(INSTANCE, 'lyrics_pipeline.db')
DONE = ('done', 'staged', 'pending_kaggle')                  # 'staged' / 'pending_kaggle' = songs of the earlier versions: their Gemini lyrics are already live = done
SETTINGS_FILE = os.path.join(INSTANCE, 'lyrics_pipeline.json')
STATUS_CACHE = os.path.join(INSTANCE, 'lyrics_pipeline_status.json')
LYRICS_CACHE_DIRS = (os.path.join(INSTANCE, 'lyrics'), os.path.join(HERE, 'metadata', 'lyrics'))
LYRICS_STORE = LYRICS_CACHE_DIRS[0]                         # instance/lyrics: only leftovers of earlier versions live here now (<id>.lrc / <id>.json)

DEFAULT_MODEL = 'gemini-2.5-flash-lite'
FALLBACK_MODELS = ('gemini-3.5-flash-lite',)                # used automatically when Google no longer serves the chosen model
RETRY_AFTER = 12 * 3600                                     # a failed track is tried again after this many seconds ...
MAX_TRIES = 3                                               # ... but after this many failures it is SKIPPED until you redo it (--audit --requeue)
MAX_FAILS_IN_A_ROW = 10                                     # only if this many songs in a row fail the whole run stops (the model / key is broken)
STATUS_FRESH = 6 * 3600                                     # how long a "logged in" check is trusted by the admin page
MIN_LRC_LINES = 6
MIN_COVERAGE = 0.60                                         # Gemini's last lyric line must be at least this far into the song
MIN_LINES_PER_MINUTE = 2                                    # ... and it must have written at least this many lines per minute

STOP = {'flag': False}


_tl = threading.local()                                        # per worker thread: its Gemini key and its log tag


def say(*parts):
    """Print one log line. Never raises: on Windows the console encoding (cp1252) cannot show Hindi / Punjabi lyrics, and a crash while
    printing used to make a perfectly good song look 'skipped'."""
    tag = getattr(_tl, 'tag', '')
    if tag:
        parts = (tag,) + parts
    try:
        print(*parts, flush=True)
    except UnicodeEncodeError:
        text = ' '.join(str(x) for x in parts)
        print(text.encode('ascii', 'backslashreplace').decode('ascii'), flush=True)


def _on_signal(signum, frame):
    STOP['flag'] = True
    say('Stop requested - finishing the current track ...')


def stopped():
    return STOP['flag']


# --------------------------------------------------------------------------
# settings (no secrets here: the Gemini key lives in ./private)
# --------------------------------------------------------------------------
DEFAULT_SETTINGS = {'gemini_model': DEFAULT_MODEL, 'batch_size': 20, 'gemini_path': '', 'parallel': 5}


def load_settings():
    s = dict(DEFAULT_SETTINGS)
    try:
        with open(SETTINGS_FILE, encoding='utf-8') as f:
            s.update({k: v for k, v in json.load(f).items() if k in DEFAULT_SETTINGS})
    except (OSError, ValueError):
        pass
    return s


def save_settings(updates):
    s = load_settings()
    if 'gemini_model' in updates:
        m = str(updates['gemini_model'] or '').strip() or DEFAULT_MODEL
        if not re.fullmatch(r'[A-Za-z0-9._-]{3,60}', m):
            raise ValueError('That Gemini model name does not look right.')
        s['gemini_model'] = m
    if 'gemini_path' in updates:
        gp = str(updates['gemini_path'] or '').strip().strip('"')
        if gp and not os.path.isfile(gp):
            raise ValueError('That file does not exist. Enter the full path of the gemini program (on Windows usually '
                             'C:\\Users\\<you>\\AppData\\Roaming\\npm\\gemini.cmd), or leave the box empty.')
        s['gemini_path'] = gp
    for key, lo, hi, label in (('batch_size', 1, 50, 'Songs per run'), ('parallel', 1, 5, 'Songs at the same time')):
        if key in updates:
            try:
                s[key] = max(lo, min(hi, int(updates[key])))
            except (TypeError, ValueError):
                raise ValueError(f'{label} must be a number from {lo} to {hi}.')
    os.makedirs(INSTANCE, exist_ok=True)
    tmp = SETTINGS_FILE + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(s, f, indent=1)
    os.replace(tmp, SETTINGS_FILE)
    return s


# --------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------
def run(cmd, timeout=None, cwd=None, env=None):
    """-> (returncode, stdout, stderr). Never raises for a failing command; a missing program gives returncode 127."""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=cwd, env=env,
                           stdin=subprocess.DEVNULL, encoding='utf-8', errors='replace')
        return r.returncode, r.stdout or '', r.stderr or ''
    except FileNotFoundError:
        return 127, '', f'{cmd[0]}: command not found'
    except subprocess.TimeoutExpired:
        return 124, '', f'{os.path.basename(str(cmd[0]))}: timed out after {timeout}s'


def probe_duration(path):
    rc, out, _ = run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', path], timeout=60)
    try:
        return round(float(out.strip()), 2)
    except ValueError:
        return 0.0


def make_proxy(src, dst):
    """Small mono 16 kHz mp3 copy - all Gemini needs to listen to the song."""
    rc, _, err = run(['ffmpeg', '-y', '-loglevel', 'error', '-i', src, '-vn', '-ac', '1', '-ar', '16000', '-b:a', '48k', dst],
                     timeout=600)
    if rc != 0 or not os.path.isfile(dst):
        raise RuntimeError('ffmpeg could not read this file: ' + err.strip()[-200:])


# --------------------------------------------------------------------------
# state (what is done / failed) - separate from piflix.db so the pipeline never writes to the app's database
# --------------------------------------------------------------------------
def _state():
    os.makedirs(INSTANCE, exist_ok=True)
    conn = sqlite3.connect(STATE_DB, timeout=30)
    conn.execute('CREATE TABLE IF NOT EXISTS jobs (track_id INTEGER PRIMARY KEY, path TEXT, status TEXT, note TEXT, '
                 'size INTEGER, mtime REAL, updated REAL)')
    try:
        conn.execute('ALTER TABLE jobs ADD COLUMN tries INTEGER DEFAULT 0')       # older databases: how often this song failed
        conn.commit()
    except sqlite3.OperationalError:
        pass
    return conn


def _set_state(conn, track_id, path, status, note=''):
    try:
        st = os.stat(path)
        size, mtime = st.st_size, st.st_mtime
    except OSError:
        size = mtime = 0
    tries = 0
    if status == 'failed':                                                         # every failure counts; success / staging starts over
        row = conn.execute('SELECT tries FROM jobs WHERE track_id=?', (track_id,)).fetchone()
        tries = int((row[0] if row else 0) or 0) + 1
    conn.execute('INSERT OR REPLACE INTO jobs (track_id, path, status, note, size, mtime, updated, tries) VALUES (?,?,?,?,?,?,?,?)',
                 (track_id, path, status, (note or '')[:300], size, mtime, time.time(), tries))
    conn.commit()
    return tries


def audio_tracks(app_db):
    """Every audio track of the library whose file exists. No lyric filtering at all: each one goes through the pipeline."""
    db = sqlite3.connect(app_db, timeout=30)
    try:
        rows = db.execute("SELECT id, title, artist, file_path FROM media_item WHERE media_type='audio' ORDER BY id").fetchall()
    finally:
        db.close()
    return [{'id': r[0], 'title': r[1] or '', 'artist': r[2] or '', 'file_path': r[3]}
            for r in rows if r[3] and os.path.isfile(r[3])]


def _classify(conn, track):
    """'completed' | 'failed' | 'skipped' | 'pending'"""
    row = conn.execute('SELECT status, size, mtime, updated, tries FROM jobs WHERE track_id=?', (track['id'],)).fetchone()
    if not row:
        return 'pending'
    status, size, mtime, updated, tries = row
    try:
        st = os.stat(track['file_path'])
    except OSError:
        return 'pending'
    if status in DONE and size == st.st_size and abs(mtime - st.st_mtime) < 1:
        return 'completed'
    if status == 'failed' and (tries or 0) >= MAX_TRIES:
        return 'skipped'                                                           # failed too often: left alone until it is requeued
    if status == 'failed' and time.time() - (updated or 0) < RETRY_AFTER:
        return 'failed'
    return 'pending'


def track_status(app_db, track_id):
    """'completed' | 'failed' | 'skipped' | 'pending' for ONE song (None if it is not an audio file that exists)."""
    db = sqlite3.connect(app_db, timeout=30)
    try:
        r = db.execute("SELECT id, title, artist, file_path FROM media_item WHERE id=? AND media_type='audio'", (int(track_id),)).fetchone()
    finally:
        db.close()
    if not r or not r[3] or not os.path.isfile(r[3]):
        return None
    conn = _state()
    try:
        return _classify(conn, {'id': r[0], 'title': r[1] or '', 'artist': r[2] or '', 'file_path': r[3]})
    finally:
        conn.close()


def counts(app_db):
    out = {'pending_gemini': 0, 'completed': 0, 'failed': 0, 'skipped': 0, 'total': 0}
    try:
        conn, tracks = _state(), audio_tracks(app_db)
    except Exception:
        return out
    for t in tracks:
        out['total'] += 1
        kind = _classify(conn, t)
        out['pending_gemini' if kind == 'pending' else kind] += 1
        if kind == 'skipped':
            out['failed'] += 1                                                     # the admin card shows skipped songs under "Failed"
    conn.close()
    return out


# --------------------------------------------------------------------------
# logins
# --------------------------------------------------------------------------
INSTALL_GEMINI = 'Install Node.js, then run:  npm install -g @google/gemini-cli'
LOGIN_GEMINI = ('Open a terminal on this machine, run:  gemini   then choose "Login with Google" and finish the sign-in '
                '(or set the GEMINI_API_KEY environment variable to a key from Google AI Studio). Then press "Check login".')


def _cache_get(name):
    try:
        with open(STATUS_CACHE, encoding='utf-8') as f:
            d = json.load(f).get(name)
        if d and time.time() - d.get('checked', 0) < STATUS_FRESH:
            return d
    except (OSError, ValueError):
        pass
    return None


def _cache_put(name, data):
    try:
        try:
            with open(STATUS_CACHE, encoding='utf-8') as f:
                allc = json.load(f)
        except (OSError, ValueError):
            allc = {}
        allc[name] = {**data, 'checked': time.time()}
        os.makedirs(INSTANCE, exist_ok=True)
        with open(STATUS_CACHE, 'w', encoding='utf-8') as f:
            json.dump(allc, f)
    except OSError:
        pass


class GeminiError(Exception):
    def __init__(self, kind, message):
        super().__init__(message)
        self.kind = kind                    # 'auth' | 'quota' | 'model' | 'audio' | 'other'
        self.daily = False                  # quota only: True when it is the DAILY limit (waiting a minute will not help)


def _clean_cli_text(text):
    """Drop the harmless notices the CLI prints on a good run ("Loaded cached credentials." must not look like a login problem)."""
    keep = []
    for line in str(text).splitlines():
        low = line.lower()
        if ('loaded cached credentials' in low or low.startswith('(node:') or 'punycode' in low or '--trace-deprecation' in low
                or '256-color support' in low):
            continue
        keep.append(line)
    return '\n'.join(keep).strip()


_B64_RUN = re.compile(r'[A-Za-z0-9+/=_-]{200,}')
LAST_ERROR_FILE = os.path.join(INSTANCE, 'gemini_last_error.txt')


def _strip_blobs(text):
    """Replace long base64-looking runs (e.g. proxy.mp3 echoed back by the CLI) so the real error stays readable."""
    return _B64_RUN.sub(lambda m: f'<{len(m.group(0))} chars of binary data removed>', str(text))


def _short_error(text, head=120, tail=120):
    """Cleaned, blob-free summary of CLI output: the start and the end (the real error can be at either)."""
    t = _strip_blobs(_clean_cli_text(text)).strip()
    if len(t) <= head + tail + 5:
        return t
    return t[:head].rstrip() + ' [...] ' + t[-tail:].lstrip()


NO_AUDIO_VIA_CLI = ('The Gemini CLI read proxy.mp3 as plain text instead of listening to it, so it cannot do this job. '
                    'Save a Gemini API key (Google AI Studio, starts with AIza or AQ.) on the admin page: Stage 1 then sends the audio directly. '
                    'Full CLI output: instance/gemini_last_error.txt')


def _save_cli_failure(model, rc, out, err):
    """Keep the full raw output of the last failed CLI call (the track folder is deleted on failure). Best effort, one file."""
    try:
        os.makedirs(INSTANCE, exist_ok=True)
        with open(LAST_ERROR_FILE, 'w', encoding='utf-8', errors='replace') as f:
            f.write(f'model: {model}\nexit code: {rc}\n\n--- stdout ---\n{_redact(out)}\n\n--- stderr ---\n{_redact(err)}\n')
    except Exception:
        pass


_AUTH_RE = (r'(not (logged|signed) ?in|please (log ?in|sign ?in|set an auth)|log ?in required|authentication (is )?required|'
            r'unauthenticated|(invalid|missing|expired|revoked) (api )?(key|token|credentials?)|api key (not valid|is missing|not found)|'
            r'permission_denied|\b401\b|\b403\b|failed to (log ?in|authenticate)|no auth|re-?authenticat|oauth.{0,30}(expired|invalid|revoked)|'
            r'set an auth method|login with google)')


def classify_gemini_error(text):
    t = _clean_cli_text(text).lower()
    if re.search(r'\b(429|quota|rate.?limit|resource.?exhausted|too many requests)\b', t):
        return 'quota'
    if re.search(r'(not.?found|no longer|deprecat|retired|is not supported|unknown model|invalid model|404)', t) and 'model' in t:
        return 'model'
    if re.search(_AUTH_RE, t):
        return 'auth'
    return 'other'


_gemini_flags = {'json': True}

# ---- Gemini API key (an alternative to the CLI login: PiFlix then talks to Gemini directly, no CLI needed) ----
KEY_FILE = os.path.join(HERE, 'private', 'gemini_key.json')          # owner-only file; ./private/ is not part of the git repo
GEMINI_REST = 'https://generativelanguage.googleapis.com/v1beta/models/{model}'
USER_KEY_FILE = os.path.join(os.path.expanduser('~'), '.piflix', 'gemini_key.json')   # second copy OUTSIDE the project folder: survives re-extracting / replacing PiFlix


MAX_KEYS = 5


def _clean_keys(items):
    out = []
    for k in items or []:
        k = str(k or '').strip()
        if k and k not in out:
            out.append(k)
    return out[:MAX_KEYS]


def _saved_keys():
    """The keys saved from the admin page, in order (./private first, then the copy in the user's home). An older file holds just {"key": ...}."""
    for path in (KEY_FILE, USER_KEY_FILE):
        try:
            with open(path, encoding='utf-8') as f:
                d = json.load(f)
            keys = _clean_keys(d.get('keys') if isinstance(d.get('keys'), list) else [d.get('key')])
            if keys:
                return keys
        except (OSError, ValueError, AttributeError):
            pass
    return []


def _gemini_keys():
    """Every Gemini API key PiFlix may use, at most MAX_KEYS: the saved ones, else GEMINI_API_KEYS (comma separated) / GEMINI_API_KEY /
    GOOGLE_API_KEY from the environment, else []."""
    saved = _saved_keys()
    if saved:
        return saved
    env = os.environ.get('GEMINI_API_KEYS') or os.environ.get('GEMINI_API_KEY') or os.environ.get('GOOGLE_API_KEY') or ''
    return _clean_keys(re.split(r'[,;\s]+', env))


def _gemini_key():
    """The key a call uses: the worker thread's own key while a parallel run is going, else the first saved / environment key, else ''."""
    k = getattr(_tl, 'key', None)
    if k:
        return k
    keys = _gemini_keys()
    return keys[0] if keys else ''


def _write_keys_file(path, keys):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        json.dump({'key': keys[0], 'keys': keys}, f)               # 'key' = the first one, so an older PiFlix still reads the file
    os.replace(tmp, path)


def _write_key_file(path, key):
    _write_keys_file(path, [key])


def _store_keys(keys):
    keys = _clean_keys(keys)
    if not keys:
        for path in (KEY_FILE, USER_KEY_FILE):
            try:
                os.remove(path)
            except OSError:
                pass
        return
    _write_keys_file(KEY_FILE, keys)
    try:
        _write_keys_file(USER_KEY_FILE, keys)                      # best effort: the project copy above is enough to work
    except OSError:
        pass


def _redact(text):
    text = str(text)
    for k in set(_gemini_keys()) | {getattr(_tl, 'key', '') or ''}:
        if k and len(k) >= 8:
            text = text.replace(k, '***')
    return text


def _hint(k):
    return ('...' + k[-4:]) if len(k) >= 8 else ''


def _cache_drop(name):
    try:
        with open(STATUS_CACHE, encoding='utf-8') as f:
            allc = json.load(f)
        allc.pop(name, None)
        with open(STATUS_CACHE, 'w', encoding='utf-8') as f:
            json.dump(allc, f)
    except (OSError, ValueError):
        pass


def _daily_limit(body):
    """A 429 about the DAILY quota (Google names it ...PerDay...): waiting a minute does not help, the key is done for today."""
    low = str(body).lower().replace('_', '').replace(' ', '')
    return 'perday' in low or 'requestsperday' in low


def _rest_kind(status, body):
    low = str(body).lower()
    if status in (401, 403) or 'api key not valid' in low or 'api_key_invalid' in low or (status == 400 and 'api key' in low):
        return 'auth'
    if status == 404:
        return 'model'
    if status == 429:
        return 'quota'
    return 'other'


def _gemini_rest(key, model, prompt=None, proxy_path=None, timeout=420):
    """-> (http status, body text). Without a prompt: ask for the model's details (a cheap test of key + model name).
    With a prompt: generateContent with the song attached as inline audio. Status 0 = could not reach Google."""
    import requests
    url, headers = GEMINI_REST.format(model=model), {'x-goog-api-key': key}
    try:
        if prompt is None:
            r = requests.get(url, headers=headers, timeout=30)
            return r.status_code, r.text
        with open(proxy_path, 'rb') as f:
            audio = base64.b64encode(f.read()).decode('ascii')
        gen = {'responseMimeType': 'application/json', 'maxOutputTokens': 65536}
        if not model.startswith('gemini-3'):
            gen['temperature'] = 0.1                                       # the 3.x models want their default temperature
        payload = {'contents': [{'parts': [{'inlineData': {'mimeType': 'audio/mp3', 'data': audio}}, {'text': prompt}]}],
                   'generationConfig': gen}
        for attempt in range(3):
            r = requests.post(url + ':generateContent', json=payload, headers=headers, timeout=timeout)
            if r.status_code == 429 and _daily_limit(r.text):
                return r.status_code, r.text                               # no point retrying: the daily limit
            if r.status_code in (429, 500, 503) and attempt < 2:
                time.sleep(8 * (attempt + 1))
                continue
            return r.status_code, r.text
    except Exception as e:
        return 0, _redact(e)


def save_gemini_key(key):
    """ADD a Gemini API key (up to MAX_KEYS). Google checks it first; only a working key is saved (./private/gemini_key.json, mode 600).
    A key that is already saved is just checked again. -> gemini_status(live=True)"""
    key = str(key or '').strip()
    if not re.fullmatch(r'[A-Za-z0-9_.\-]{20,200}', key):
        raise ValueError('That does not look like a Gemini API key (one long word, starting with AIza or AQ.). '
                         'Create one at https://aistudio.google.com/apikey')
    keys = _saved_keys() or _gemini_keys()
    if key not in keys and len(keys) >= MAX_KEYS:
        raise ValueError(f'{MAX_KEYS} keys are saved already - remove one first.')
    model = load_settings()['gemini_model']
    for candidate in (model,) + tuple(m for m in FALLBACK_MODELS if m != model):
        status, body = _gemini_rest(key, candidate)
        if status == 200:
            if candidate != model:
                save_settings({'gemini_model': candidate})
            break
        kind = _rest_kind(status, body)
        if kind == 'quota':
            break                                                          # the key itself is fine, the limit is just used up
        if kind == 'model':
            continue
        if kind == 'auth':
            raise ValueError('Google rejected this key. Copy it again from https://aistudio.google.com/apikey (the whole key, no spaces).')
        raise ValueError('Could not check the key with Google: ' + (body.strip()[-160:] or 'no answer') + ' - is this PC online?')
    else:
        raise ValueError(f'The key was accepted, but Google does not serve the model {model} any more. Change the model name and try again.')
    if key not in keys:
        keys = keys + [key]
    _store_keys(keys)
    _cache_drop('gemini')
    return gemini_status(live=True)


def remove_gemini_key(hint):
    """Remove one saved key, named by the hint the admin card shows ('...ab12'). -> gemini_status(live=False)"""
    keys = _saved_keys()
    hit = [k for k in keys if _hint(k) == str(hint or '').strip()]
    if not hit:
        raise ValueError('That key is not saved (any more).')
    keys.remove(hit[0])
    _store_keys(keys)
    if not keys:
        _cache_drop('gemini')                                          # no API keys left: an old API result must not pass for a CLI login
    return gemini_status(live=False)


def clear_gemini_key():
    _store_keys([])
    _cache_drop('gemini')
    return gemini_status(live=False)


def _probe_key(key, model):
    """One cheap check of one key. -> (state, model_that_works, detail); state: ok | quota | rejected | offline | error | nomodel"""
    for candidate in (model,) + tuple(m for m in FALLBACK_MODELS if m != model):
        status, body = _gemini_rest(key, candidate)
        if status == 200:
            return 'ok', candidate, ''
        kind = _rest_kind(status, body)
        detail = _redact(f'HTTP {status}\n{body.strip()[-400:]}')
        if kind == 'model':
            continue
        if kind == 'quota':
            return 'quota', candidate, detail
        if kind == 'auth':
            return 'rejected', candidate, detail
        return ('offline' if status == 0 else 'error'), candidate, detail
    return 'nomodel', model, ''


def _gemini_status_api(keys, model, live):
    hints = [_hint(k) for k in keys]
    n = len(keys)
    info = {'installed': True, 'logged_in': True, 'verified': False, 'backend': 'api', 'model': model, 'message': '',
            'instructions': '', 'exe': 'Gemini API (' + (f'key {hints[0]}' if n == 1 else f'{n} keys: ' + ', '.join(hints)) + ')',
            'detail': '', 'key_hint': ', '.join(hints), 'keys': [{'hint': h, 'state': 'untested'} for h in hints], 'max_keys': MAX_KEYS}
    if not live:
        cached = _cache_get('gemini')
        if cached and cached.get('backend') == 'api' and cached.get('model') == model and cached.get('key_hint') == info['key_hint']:
            return {**info, **{k: v for k, v in cached.items() if k not in ('checked', 'exe')}}
        if cached and cached.get('backend') == 'api' and cached.get('model') == model:      # the key list changed: keep what we know about the others
            known = {e.get('hint'): e.get('state') for e in cached.get('keys') or []}
            for entry in info['keys']:
                entry['state'] = known.get(entry['hint'], 'untested')
        info['message'] = ('API key found. Press "Check login" to test it.' if n == 1 else f'{n} API keys found. Press "Check login" to test them.')
        return info
    results = [_probe_key(k, model) for k in keys]
    for entry, (state, used, _d) in zip(info['keys'], results):
        entry['state'] = state
    states = [r[0] for r in results]
    good = [r for r in results if r[0] in ('ok', 'quota')]
    first_ok = next((r for r in results if r[0] == 'ok'), None)
    if first_ok and first_ok[1] != model:
        save_settings({'gemini_model': first_ok[1]})
        info['model'] = first_ok[1]
    if n == 1:                                                              # one key: the messages stay as they always were
        state, used, detail = results[0]
        info['detail'] = detail
        if state == 'ok':
            info.update(verified=True, model=used, message=f'The Gemini API key works with {used}.' + (f' ({model} is no longer available, switched.)' if used != model else ''))
        elif state == 'quota':
            info.update(verified=True, message='The key works, but the Gemini limit is used up for now. Try again later.')
        elif state == 'rejected':
            info.update(logged_in=False, message='Google rejected this API key (see the details below).',
                        instructions='Create a new key at https://aistudio.google.com/apikey and paste it in the box.')
        elif state == 'offline':
            info.update(logged_in=False, message='Could not reach Google (see the details below). Is this PC online?')
        elif state == 'nomodel':
            info.update(logged_in=False, message=f'Google does not serve {model} (or its replacement) any more. Pick another model name.')
        else:
            info.update(logged_in=False, message='Google answered with an unexpected error (see the details below).')
    else:
        ok_n, quota_n, bad_n = states.count('ok'), states.count('quota'), states.count('rejected')
        info['detail'] = _redact('\n\n'.join(f'key {h}: {st}\n{d}' for h, (st, _u, d) in zip(hints, results) if d))[:1200]
        if good:
            parts = [f'{ok_n} of {n} keys ready' + (f' (up to {min(ok_n, MAX_KEYS)} songs at once)' if ok_n > 1 else '')]
            if quota_n:
                parts.append(f'{quota_n} at its limit for now (tried again on the next run)')
            if bad_n:
                parts.append(f'{bad_n} rejected by Google - remove it')
            info.update(verified=True, message=', '.join(parts) + '.')
        elif bad_n == n:
            info.update(logged_in=False, message='Google rejected all the API keys (see the details below).',
                        instructions='Create new keys at https://aistudio.google.com/apikey and add them.')
        elif 'offline' in states:
            info.update(logged_in=False, message='Could not reach Google (see the details below). Is this PC online?')
        else:
            info.update(logged_in=False, message='None of the API keys could be used (see the details below).')
    _cache_put('gemini', info)
    return info


def gemini_exe():
    """Where the Gemini CLI is: the path saved on the admin page, else the PATH. On Windows the real program is the npm shim gemini.cmd."""
    custom = str(load_settings().get('gemini_path') or '').strip().strip('"')
    if custom:
        return custom if os.path.isfile(custom) else None
    if os.name == 'nt':
        for name in ('gemini.cmd', 'gemini.exe', 'gemini.bat'):
            found = shutil.which(name)
            if found:
                return found
    return shutil.which('gemini')


def _npm_shim_target(shim):
    """Windows: the npm shim (gemini.cmd / gemini.ps1) only starts node on the CLI's own script - find that script."""
    try:
        with open(shim, encoding='utf-8', errors='replace') as f:
            text = f.read()
    except OSError:
        return None
    base = os.path.dirname(os.path.abspath(shim))
    for pat in (r'%dp0%[\\/]+(node_modules[^"%\r\n]*?\.m?js)', r'\$basedir[\\/]+(node_modules[^"\r\n]*?\.m?js)'):
        m = re.search(pat, text)
        if m:
            target = os.path.normpath(os.path.join(base, *re.split(r'[\\/]+', m.group(1))))
            if os.path.isfile(target):
                return target
    return None


def gemini_command(windows=None):
    """argv prefix that starts the Gemini CLI, or None when it is not installed. On Windows the shim is bypassed (cmd.exe mangles the long,
    multi-line prompt) by starting node on the CLI's script directly; if that cannot be worked out, the shim itself is used."""
    exe = gemini_exe()
    if not exe:
        return None
    windows = (os.name == 'nt') if windows is None else windows
    if windows and exe.lower().endswith(('.cmd', '.bat', '.ps1')):
        js = _npm_shim_target(exe)
        node = shutil.which('node') or shutil.which('node.exe')
        if not node and os.path.isfile(os.path.join(os.path.dirname(exe), 'node.exe')):
            node = os.path.join(os.path.dirname(exe), 'node.exe')
        if js and node:
            return [node, js]
    return [exe]


def _gemini_exec(prompt, model, cwd, timeout=300):
    base = gemini_command()
    if not base:
        return 127, '', 'gemini: command not found'
    cmd = base + ['-m', model, '-p', prompt] + (['--output-format', 'json'] if _gemini_flags['json'] else [])
    rc, out, err = run(cmd, timeout=timeout, cwd=cwd)
    if rc != 0 and _gemini_flags['json'] and re.search(r'unknown (argument|option)|unrecognized', (out + err).lower()):
        _gemini_flags['json'] = False
        rc, out, err = run(base + ['-m', model, '-p', prompt], timeout=timeout, cwd=cwd)
    return rc, out, err


def gemini_status(model=None, live=False):
    """
    installed / logged in. live=False never starts the CLI: it reports the last live check (or "found, not tested yet").
    live=True really asks Gemini a one-word question with the chosen model - THAT is the login test. We never decide "not logged in"
    from the presence of a credentials file: the CLI keeps its login in different places (file, Windows Credential Manager, API key ...).
    """
    model = model or load_settings()['gemini_model']
    keys = _gemini_keys()
    if keys:                                                             # API keys beat the CLI: no CLI, no Windows shell trouble
        return _gemini_status_api(keys, model, live)
    info = {'installed': False, 'logged_in': False, 'verified': False, 'backend': 'cli', 'model': model, 'message': '', 'instructions': '',
            'exe': '', 'detail': '', 'key_hint': '', 'home': os.path.expanduser('~')}
    base = gemini_command()
    if not base:
        custom = str(load_settings().get('gemini_path') or '').strip()
        info.update(message=(f'The Gemini CLI was not found at {custom}.' if custom else 'The Gemini CLI was not found on this machine.'),
                    instructions=INSTALL_GEMINI + ('' if custom else '\n(If it is installed but not found: enter its full path in the box below.)')
                    + '\nOr skip the CLI: paste a Gemini API key in the box below (free at https://aistudio.google.com/apikey).')
        return info
    info.update(installed=True, exe=' '.join(base))
    if not live:
        cached = _cache_get('gemini')
        if cached and cached.get('model') == model:
            return {**info, **{k: v for k, v in cached.items() if k not in ('checked', 'exe')}}
        info.update(logged_in=True, message='Gemini CLI found. Press "Check login" to test the login.')
        return info
    for candidate in (model,) + tuple(m for m in FALLBACK_MODELS if m != model):
        rc, out, err = _gemini_exec('Reply with the single word OK.', candidate, cwd=INSTANCE if os.path.isdir(INSTANCE) else HERE, timeout=180)
        text = _clean_cli_text(out + '\n' + err)
        kind = classify_gemini_error(text) if rc != 0 or not out.strip() else 'ok'
        if rc == 0 and kind != 'auth':
            info.update(logged_in=True, verified=True, model=candidate,
                        message=f'Gemini CLI works with {candidate}.' + (f' ({model} is no longer available, switched.)' if candidate != model else ''))
            if candidate != model:
                save_settings({'gemini_model': candidate})
            break
        info['detail'] = f"command: {' '.join(base)} -m {candidate} -p ...\nexit code: {rc}\n{_strip_blobs(text)[-500:] or '(no output)'}"
        if kind == 'model':
            continue                                                     # try the next model
        if kind == 'quota':
            info.update(logged_in=True, verified=True, message='Logged in, but the Gemini limit is used up for now. Try again later.')
        elif kind == 'auth':
            info.update(message='The Gemini CLI says it is not logged in (see the details below).',
                        instructions=LOGIN_GEMINI + '\nIf it works in your own PowerShell but not here, the program runs as a different user or '
                        'folder (see "home folder" below) - the simplest fix is to paste a Gemini API key in the box below.')
        elif rc == 124:
            info.update(message='The Gemini CLI did not answer in 3 minutes (the first start can be slow). Press "Check login" again.')
        else:
            info.update(message='The Gemini CLI could not be used (see the details below).')
        break
    else:
        info.update(message=f'Google does not serve {model} (or its replacement) any more. Pick another model name.')
    _cache_put('gemini', info)
    return info


def check_gemini_report(model=None):
    """For `--check-gemini`: everything about how PiFlix starts the Gemini CLI and what it answers (paste this when asking for help)."""
    st = load_settings()
    base = gemini_command()
    say('operating system : ' + sys.platform)
    say('home folder      : ' + os.path.expanduser('~'))
    ks = _gemini_keys()
    say('API key(s)       : ' + (f'{len(ks)} saved/set (' + ', '.join(_hint(k) for k in ks) + ') - PiFlix talks to Gemini directly, the CLI is not used' if ks else 'none'))
    say('saved CLI path   : ' + (st.get('gemini_path') or '(none - using PATH)'))
    say('found program    : ' + (gemini_exe() or 'NOT FOUND'))
    say('started as       : ' + (' '.join(base) if base else 'NOT FOUND'))
    for env in ('GEMINI_API_KEY', 'GEMINI_API_KEYS', 'GOOGLE_API_KEY', 'GOOGLE_GENAI_USE_VERTEXAI', 'GOOGLE_CLOUD_PROJECT'):
        say(f'{env:<22}: ' + ('set' if os.environ.get(env) else 'not set'))
    gdir = os.path.join(os.path.expanduser('~'), '.gemini')
    say('~/.gemini folder : ' + (', '.join(sorted(os.listdir(gdir))[:12]) if os.path.isdir(gdir) else 'does not exist'))
    g = gemini_status(model or st['gemini_model'], live=True)
    say('result           : ' + ('LOGGED IN' if g['logged_in'] else 'NOT LOGGED IN') + ' - ' + g['message'])
    if g.get('detail'):
        say('--- what the CLI answered ---')
        say(g['detail'])
    return 0 if g['logged_in'] else 2


def status_all(app_db, live=False):
    s = load_settings()
    return {'gemini': gemini_status(s['gemini_model'], live=live), 'counts': counts(app_db), 'settings': s}


# --------------------------------------------------------------------------
# Gemini: write the lyrics, check them, save them
# --------------------------------------------------------------------------
GEMINI_PROMPT = """You are an audio lyrics transcriber. Listen carefully to the entire attached audio file (`proxy.mp3`) from start to finish.

Return ONLY valid JSON (no markdown fences, no extra commentary).

Your job in this first pass is to WRITE THE LYRICS: a complete, accurate `.lrc` file for the song (`lrc`):
- Transcribe the lyrics in the song's original language and script (do not translate).
- Get the words right above all: every verse and every repeated chorus, one sung line per `.lrc` line, in order.
- Format every sung line with a `[mm:ss.xx]` timestamp at roughly the moment the line starts. The timing is refined in a second pass, so do not
  spend effort on perfect timestamps - but keep them increasing and spread over the whole song.
- Leave out anything that is not part of the song's lyrics.
- Do not copy or assume lyrics from the filename - transcribe strictly what is sung in the audio.

Return this exact JSON structure:
{
  "lrc": "[00:15.20]Line one...\\n[00:19.80]Line two..."
}

@proxy.mp3"""

VERIFY_PROMPT = """SECOND PASS: TIGHTEN THE TIMING. Below are the lyrics of the attached audio file, already transcribed. The words are done: keep them exactly
as they are, in the same language and script, and the same lines. Only change a word if it is clearly misheard, and only add or remove a line
if a sung line is missing or a line is not sung at all.

Your job is to make every timestamp exact. Listen to the whole file again from start to finish and, for each line, set the timestamp to the
moment its FIRST WORD starts being sung (not the start of the instrumental before it, not the end of the previous line):
- Use `[mm:ss.xx]` with two decimals, accurate to about 0.2 seconds.
- Timestamps must strictly increase. Each repeated chorus or verse gets its own real timestamps - never copy the times of an earlier one.
- Leave the real gaps where the music plays without singing; do not squeeze lines together or spread them evenly.
Return the COMPLETE lyrics with the corrected timestamps, not only the changes.

Lyrics:
%s

Return ONLY valid JSON: {"lrc": "[mm:ss.xx]line\\n..."}

@proxy.mp3"""

MIN_VERIFIED_FRACTION = 0.85                                # a "corrected" version much shorter than the draft means lines were lost

REFINE_PROMPT = """CHECK AND TIME LYRICS. Attached is a song (`proxy.mp3`). Below are lyrics for it that came from an online lyrics database (LRCLIB).
__KIND__ They may have wrong words, miss lines or whole repeated choruses, contain lines that are not sung, or (rarely) belong to another
song or version. Listen to the whole file from start to finish and return the final, verified `.lrc`:
- Keep the language and script of the lyrics (do not translate) and keep the lines as given, one sung line per `.lrc` line.
- Fix a word only where it is clearly different from what is sung. Add sung lines that are missing (every repeated chorus and verse must be there)
  and remove lines that are not sung. Remove anything that is not a lyric (section labels like [Chorus], credits, notes).
- Every line gets a `[mm:ss.xx]` timestamp (two decimals, accurate to about 0.2 seconds) at the moment its FIRST WORD starts being sung - not the
  start of the instrumental before it and not the end of the previous line. Timestamps must strictly increase. Each repeated chorus or verse gets
  its own real timestamps. Leave the real gaps where the music plays without singing.
- If the lyrics are clearly NOT this song, ignore them and transcribe what is sung instead.
__LENGTH__Return the COMPLETE lyrics, not only the changes.

Lyrics from the database:
__LYRICS__

Return ONLY valid JSON (no markdown fences, no commentary): {"lrc": "[mm:ss.xx]line\\n..."}

@proxy.mp3"""
KIND_SYNCED = 'They already have timestamps, but those belong to some other recording and may be shifted or wrong - treat them only as a rough guide.'
KIND_PLAIN = 'They are plain text WITHOUT timestamps: you add every timestamp.'


def fmt_time(sec):
    sec = max(0, int(round(float(sec))))
    return f'{sec // 60}:{sec % 60:02d}'


def build_prompt(duration=None, previous_last=None):
    """The prompt above, plus the song's length (so Gemini knows how far the lyrics must reach) and, on a retry, where its first answer stopped."""
    notes = ''
    if duration:
        notes += (f'The audio file is {fmt_time(duration)} long. Write the lyrics of the WHOLE song, from the first sung line to the '
                  'last sung line near the end of the file, including every repeated chorus and verse. Never stop early or summarise.\n\n')
    if previous_last is not None:
        notes += (f'IMPORTANT: your previous answer stopped at {fmt_time(previous_last)}, which is not the end of the song. '
                  'Return the lyrics for the ENTIRE song this time.\n\n')
    marker = 'Return this exact JSON structure:'
    return GEMINI_PROMPT.replace(marker, notes + marker, 1)


def check_lrc_coverage(lines, duration):
    """Is this the lyrics of the FULL song? -> (ok, message, stats). Judged by Gemini's own timestamps: enough lines, none past the end,
    and the last line reaching at least 60% into the song."""
    ts = [float(l['t']) for l in lines]
    usable = float(duration or 0)
    stats = {'lines': len(lines), 'first': round(min(ts), 2) if ts else 0, 'last': round(max(ts), 2) if ts else 0,
             'duration': duration, 'coverage': round(max(ts) / usable, 2) if ts and usable else None}
    if not duration:
        return True, '', stats                                          # length unknown: cannot judge
    need = max(MIN_LRC_LINES, int(duration / 60 * MIN_LINES_PER_MINUTE))
    if len(lines) < need:
        return False, f'only {len(lines)} lyric lines for a {fmt_time(duration)} song (at least {need} expected)', stats
    if stats['last'] > duration + 5:
        return False, f"the timestamps run past the end of the song ({fmt_time(stats['last'])} of {fmt_time(duration)})", stats
    if stats['last'] < MIN_COVERAGE * usable:
        return False, (f"the lyrics stop at {fmt_time(stats['last'])} of a {fmt_time(usable)} song "
                       f"({int(100 * stats['last'] / usable)}%) - not the full song"), stats
    return True, '', stats


def parse_gemini_answer(text):
    """The CLI prints {"response": "..."} with --output-format json; the model's own answer is JSON inside it."""
    text = str(text).strip()
    try:
        outer = json.loads(text)
        if isinstance(outer, dict) and isinstance(outer.get('response'), str):
            text = outer['response'].strip()
        elif isinstance(outer, dict) and 'lrc' in outer:
            return outer
        elif isinstance(outer, dict) and outer.get('error'):
            raise ValueError('Gemini CLI error: ' + str(outer['error'])[:200])
    except ValueError:
        pass
    text = re.sub(r'^```(?:json)?\s*|\s*```$', '', text)
    try:
        return json.loads(text)
    except ValueError:
        a, b = text.find('{'), text.rfind('}')
        if a >= 0 and b > a:
            return json.loads(text[a:b + 1])
    raise ValueError('no JSON in the Gemini answer')


def _gemini_ask_api(key, track_dir, model, prompt):
    """One direct API call with the song attached (used when an API key is saved). -> (data dict, model used)"""
    prompt = prompt.replace('@proxy.mp3', '').rstrip()
    last = None
    for m in [model] + [x for x in FALLBACK_MODELS if x != model]:
        status, body = _gemini_rest(key, m, prompt, os.path.join(track_dir, 'proxy.mp3'))
        if status == 200:
            try:
                parts = json.loads(body)['candidates'][0]['content']['parts']
                text = ''.join(str(p.get('text', '')) for p in parts)
            except (ValueError, KeyError, IndexError, TypeError):
                err = GeminiError('other', 'Gemini returned no answer for this song (it may have been blocked).')
                err.raw = ''
                raise err
            try:
                return parse_gemini_answer(text), m
            except ValueError as e:
                err = GeminiError('other', f'{e}: {text.strip()[-160:]}')
                err.raw = text                                           # kept so a cut-off answer can still be measured
                raise err
        kind = _rest_kind(status, body)
        last = GeminiError(kind, _redact(f'Gemini API answered {status}: {str(body).strip()[-200:]}'))
        last.daily = kind == 'quota' and _daily_limit(body)
        if kind != 'model':
            raise last
    raise last


def _gemini_ask(track_dir, model, prompt):
    """One call (direct API when a key is saved, else the CLI), with the automatic fallback when Google no longer serves the model.
    -> (data dict, model used)"""
    key = _gemini_key()
    if key:
        return _gemini_ask_api(key, track_dir, model, prompt)
    models = [model] + [m for m in FALLBACK_MODELS if m != model]
    last = None
    for m in models:
        rc, out, err = _gemini_exec(prompt, m, cwd=track_dir, timeout=420)
        if rc == 0:
            try:
                return parse_gemini_answer(out), m
            except ValueError as e:
                err_ = GeminiError('other', f'{e}: {_strip_blobs(out).strip()[-160:]}')
                err_.raw = out                                          # kept so a cut-off answer can still be measured
                raise err_
        _save_cli_failure(m, rc, out, err)
        if _B64_RUN.search(out + err):
            raise GeminiError('audio', NO_AUDIO_VIA_CLI)                # the CLI read proxy.mp3 as text: no retry or other model helps
        kind = classify_gemini_error(_strip_blobs(out + err))
        last = GeminiError(kind, _redact(_short_error(out + '\n' + err)) or f'gemini exited with code {rc}')
        if kind != 'model':
            raise last
    raise last


def _salvage_lines(raw):
    """A cut-off JSON answer still contains the first lyric lines: read them so we can say how far Gemini got."""
    import lyrics_core
    text = str(raw).replace('\\n', '\n')
    return [l for l in lyrics_core.parse_lrc(text) if str(l.get('text', '')).strip()]


def _lyric_lines(data):
    import lyrics_core
    return [l for l in lyrics_core.parse_lrc(str(data.get('lrc') or '')) if str(l.get('text', '')).strip()]


def gemini_analyze(track_dir, model, duration=None):
    """
    Two checks, both inside track_dir (so @proxy.mp3 is inside the CLI's workspace):
      1. Gemini writes the lyrics. They must be the FULL song (check_lrc_coverage), else it is asked once more and told where it stopped.
      2. Gemini listens again and tightens the timing of those lyrics (gemini_verify; it may also fix clearly misheard words). Only the second-pass version is returned.
    -> (lrc_lines, model_used, stats). Raises GeminiError (with .lines / .stats when the lyrics were incomplete).
    """
    previous_last, failure = None, None
    for attempt in (1, 2):
        try:
            data, model = _gemini_ask(track_dir, model, build_prompt(duration, previous_last))
            lines = _lyric_lines(data)
            if len(lines) < MIN_LRC_LINES:
                raise GeminiError('other', 'Gemini heard fewer than %d lyric lines' % MIN_LRC_LINES)
            ok, message, stats = check_lrc_coverage(lines, duration)
            if ok:
                say('  first pass: %d lines - now tightening the timing ...' % len(lines))
                return gemini_verify(track_dir, model, duration, lines)
            failure = GeminiError('other', message)
            failure.lines, failure.stats = lines, stats
            previous_last = stats['last']
        except GeminiError as e:
            if e.kind != 'other' or getattr(e, 'verify', False):
                raise                                                  # login lost / limit used up / second pass failed
            failure = e
            partial = _salvage_lines(getattr(e, 'raw', ''))
            if partial:
                previous_last = max(float(l['t']) for l in partial)
        if attempt == 1:
            say('  the answer was not the full song (' + str(failure)[:120] + ') - asking Gemini once more ...')
    raise failure


def gemini_verify(track_dir, model, duration, draft):
    """The second pass (tighten the timing). -> (lines, model, stats). Unverified lyrics are never accepted: after 2 unusable answers it raises."""
    text = '\n'.join('[%02d:%05.2f]%s' % (int(l['t'] // 60), l['t'] % 60, l['text']) for l in draft)
    why = ''
    for _attempt in (1, 2):
        try:
            data, model = _gemini_ask(track_dir, model, VERIFY_PROMPT % text)
        except GeminiError as e:
            if e.kind != 'other':
                raise
            why = str(e)
            continue
        lines = _lyric_lines(data)
        ok, why, stats = check_lrc_coverage(lines, duration)
        if len(lines) < max(MIN_LRC_LINES, MIN_VERIFIED_FRACTION * len(draft)):
            ok, why = False, 'the checked version has %d lines, the draft had %d' % (len(lines), len(draft))
        if ok:
            return lines, model, stats
    failure = GeminiError('other', 'the second pass failed: ' + why)
    failure.verify, failure.lines = True, draft
    failure.stats = check_lrc_coverage(draft, duration)[2]
    raise failure


def draft_text(draft):
    """The LRCLIB lyrics as text for the prompt: [mm:ss.xx] lines when they have timestamps, else plain lines (blank lines dropped)."""
    rows = [l for l in draft.get('lines', []) if str(l.get('text', '')).strip()]
    if draft.get('synced'):
        return '\n'.join('[%02d:%05.2f]%s' % (int(l['t'] // 60), l['t'] % 60, l['text'].strip()) for l in rows), len(rows)
    return '\n'.join(l['text'].strip() for l in rows), len(rows)


def build_refine_prompt(draft, duration=None):
    text, _n = draft_text(draft)
    length = ''
    if duration:
        length = (f'The audio file is {fmt_time(duration)} long: the lyrics must cover the WHOLE song up to the last sung line near the end of '
                  'the file. Never stop early or summarise.\n')
    return (REFINE_PROMPT.replace('__KIND__', KIND_SYNCED if draft.get('synced') else KIND_PLAIN)
            .replace('__LENGTH__', length).replace('__LYRICS__', text))


def gemini_refine(track_dir, model, duration, draft):
    """LRCLIB lyrics + the song go to Gemini: it checks the words against the audio, tightens the timing, and adds timestamps to plain
    (.txt) lyrics. -> (lines, model, stats). Raises GeminiError('other') after 2 unusable answers - the caller then lets Gemini write the
    lyrics from the audio alone. Login / limit errors pass through."""
    _text, n = draft_text(draft)
    prompt = build_refine_prompt(draft, duration)
    why = ''
    for _attempt in (1, 2):
        try:
            data, model = _gemini_ask(track_dir, model, prompt)
        except GeminiError as e:
            if e.kind != 'other':
                raise
            why = str(e)
            continue
        lines = _lyric_lines(data)
        ok, why, stats = check_lrc_coverage(lines, duration)
        if len(lines) < max(MIN_LRC_LINES, MIN_VERIFIED_FRACTION * n):
            ok, why = False, 'the checked version has %d lines, the LRCLIB draft had %d' % (len(lines), n)
        if ok:
            return lines, model, stats
    raise GeminiError('other', 'checking the LRCLIB lyrics failed: ' + why)


def lyrics_for_track(track_dir, model, duration, track):
    """Best route for one song. LRCLIB lyrics (downloaded earlier, or asked for now) -> Gemini checks + times them. No LRCLIB lyrics, or Gemini
    cannot use them -> Gemini writes them from the audio (gemini_analyze). -> (lines, model, stats, how)."""
    draft = lyrics_lrclib.get_or_fetch(dict(track, duration=duration))
    if draft and draft.get('lines'):
        kind = 'synced' if draft.get('synced') else 'plain, no timestamps'
        say(f"  LRCLIB lyrics found ({kind}) - Gemini is checking them against the song ...")
        try:
            lines, model, stats = gemini_refine(track_dir, model, duration, draft)
            return lines, model, stats, 'LRCLIB lyrics checked'
        except GeminiError as e:
            if e.kind != 'other':
                raise                                           # login lost / limit used up
            say('  could not use the LRCLIB lyrics (' + str(e)[:140] + ') - Gemini writes them from the audio instead ...')
    lines, model, stats = gemini_analyze(track_dir, model, duration)
    return lines, model, stats, 'written from the audio'


GEMINI_TAG = '[by:PiFlix-Gemini]'                           # marks the .lrc that this pipeline wrote


def lyrics_path(track_id):
    """Legacy location (an earlier version): instance/lyrics/<track id>.lrc. New lyrics go to metadata/lyrics - see save_track_lyrics()."""
    return os.path.join(LYRICS_STORE, f'{int(track_id)}.lrc')


def _scanner():
    import jiosaavn_scanner                                    # owns metadata/lyrics and metadata/wiki_data.json
    return jiosaavn_scanner


def _song_base(song_path):
    return os.path.splitext(os.path.basename(song_path))[0]


def _backup_scan_lyrics(track_id, base):
    """An older lyrics file in metadata/lyrics (e.g. from LRCLIB) is copied to instance/lyrics_backups/<id>/ before Gemini's replaces it
    (an earlier backup is never overwritten; Gemini's own files are not backed up)."""
    sc = _scanner()
    for ext in ('.lrc', '.txt'):
        p = os.path.join(sc.LYRICS_DIR, base + ext)
        if not os.path.isfile(p):
            continue
        try:
            with open(p, encoding='utf-8-sig', errors='replace') as f:
                if GEMINI_TAG in f.read():
                    continue
            bdir = os.path.join(BACKUP_DIR, str(track_id))
            os.makedirs(bdir, exist_ok=True)
            dest = os.path.join(bdir, 'metadata-' + base + ext)
            if not os.path.exists(dest):
                shutil.copy2(p, dest)
        except OSError:
            pass


def save_track_lyrics(track_id, song_path, text):
    """THE place where lyrics go: metadata/lyrics/<song name>.lrc + the entry in metadata/wiki_data.json (the app picks them up by itself).
    The song's old .lrc / .txt next to the audio are backed up and removed; leftovers of earlier versions (instance/lyrics/<id>.lrc and the
    old LRCLIB cache) are deleted. Returns the .lrc path."""
    base = _song_base(song_path)
    _backup_scan_lyrics(track_id, base)
    path = _scanner().save_gemini_lyrics(base, text)
    retire_old_lyric_files(track_id, song_path)
    for old in (lyrics_path(track_id), os.path.join(LYRICS_STORE, f'{int(track_id)}.json')):
        try:
            os.remove(old)
        except OSError:
            pass
    return path


def retire_old_lyric_files(track_id, song_path):
    """The song's OLD .lrc / .txt files next to the audio are copied to instance/lyrics_backups/<id>/ (an earlier backup is never
    overwritten) and then deleted, so the new lyrics in metadata/lyrics are the only ones. A file written by an earlier Stage 1
    (it carries GEMINI_TAG) is deleted without a backup. Returns how many files were removed."""
    removed = 0
    bdir = os.path.join(BACKUP_DIR, str(track_id))
    for p in _sidecars(song_path):
        try:
            with open(p, encoding='utf-8-sig', errors='replace') as f:
                ours = GEMINI_TAG in f.read()
            if not ours:
                os.makedirs(bdir, exist_ok=True)
                dest = os.path.join(bdir, os.path.basename(p))
                if not os.path.exists(dest):
                    shutil.copy2(p, dest)
            os.remove(p)
            removed += 1
        except OSError:
            pass
    return removed


def publish_gemini_lyrics(track, lrc_text):
    """Save Gemini's lyrics into metadata/lyrics/<song>.lrc and record them in metadata/wiki_data.json (the app reads them from there), so
    listeners see them at once. -> 'published' | 'failed: <why>'. Never raises, never touches the audio."""
    try:
        text = lrc_text.replace('[by:PiFlix]', GEMINI_TAG, 1) if '[by:PiFlix]' in lrc_text else GEMINI_TAG + '\n' + lrc_text
        save_track_lyrics(track['id'], track['file_path'], text)
        return 'published'
    except Exception as e:                                      # e.g. a read-only metadata folder
        return 'failed: ' + str(e)[:120]


def _clean_scratch():
    """Leftovers of the earlier two-stage versions (staged songs, upload / result folders) are not needed any more."""
    for d in (STAGING, OLD_STAGING):
        shutil.rmtree(d, ignore_errors=True)


def _skip_note(tries):
    if tries >= MAX_TRIES:
        return f'  -> failed {tries} times: this song is SKIPPED from now on (redo it with:  python lyrics_pipeline.py --audit --requeue --ids <id>)'
    return f'  -> skipped for now (try {tries} of {MAX_TRIES}); the next songs continue'


PARALLEL_COOLDOWN = 75              # seconds a key rests after a per-minute limit (429) while the other keys carry on
RATE_LIMITS_BEFORE_DEAD = 4         # a key that is rate-limited this many times in a row without a success is given up for this run
MAX_REQUEUES = 8                    # one song bounced back this often (every key was busy) counts as a failed try instead
_publish_lock = threading.Lock()    # publishing edits metadata/wiki_data.json: one song at a time


def _plan_keys(g, st):
    """Which API keys this run uses, and how many songs go at the same time. -> (working keys, workers, spare keys).
    No API keys (the CLI login, or a test) -> ([], 1, [])."""
    keys = _gemini_keys() if g.get('backend') == 'api' else []
    if not keys:
        return [], 1, []
    states = [e.get('state') for e in (g.get('keys') or [])]
    usable = keys
    if len(states) == len(keys):
        usable = [k for k, state in zip(keys, states) if state in ('ok', 'quota')]
        for k, state in zip(keys, states):
            if state == 'rejected':
                say(f'  key {_hint(k)} was rejected by Google - not used this run (remove it on the lyrics card).')
    usable = usable or keys[:1]
    workers = max(1, min(len(usable), int(st.get('parallel') or 1), MAX_KEYS))
    return usable, workers, usable[workers:]


def run_gemini_stage(app_db, limit=None, ids=None):
    """Stage 1. ids = only these track ids (the songs a download just added). Returns an exit code: 0 fine (also 'nothing to do'),
    2 needs setup/login, 1 other trouble.
    With several API keys saved, one worker per key (up to 5, setting 'Songs at the same time') takes songs from a shared list, each with
    its own key: it is faster, and a key that runs into its limit rests or retires while the others carry on with its song."""
    _clean_scratch()
    import lyrics_core
    st = load_settings()
    g = gemini_status(st['gemini_model'], live=True)                   # login check BEFORE doing anything
    if not g['installed'] or not g['logged_in']:
        say('Cannot start: ' + g['message'])
        say(g['instructions'])
        return 2
    model = g['model']
    conn = _state()
    wanted = {int(i) for i in ids} if ids else None
    # with an explicit id list (songs a download just added) failed ones are retried too: the app paces those retries itself
    kinds = ('pending',) if wanted is None else ('pending', 'failed')
    todo = [t for t in audio_tracks(app_db) if _classify(conn, t) in kinds and (wanted is None or t['id'] in wanted)]
    if limit and wanted is None:
        todo = todo[:int(limit)]
    conn.close()
    if not todo:
        say('Nothing to do: every track already has its lyrics (or is skipped).')
        return 0
    usable, workers, spare = _plan_keys(g, st)
    multi_key = len(usable) > 1
    say(f'{len(todo)} track(s), model {model}, via ' + ('the Gemini API (saved key' + (f's, {len(usable)} usable' if len(usable) > 1 else '') + ')'
                                                         if g.get('backend') == 'api' else 'the Gemini CLI')
        + (f' - {workers} songs at the same time' if workers > 1 else '') + '.')
    os.makedirs(STAGING, exist_ok=True)
    total = len(todo)
    number = {t['id']: n for n, t in enumerate(todo, 1)}
    run = {'q': collections.deque(todo), 'finished': 0, 'fails': 0, 'rc': None, 'abort': False, 'dead_quota': 0, 'dead_auth': 0, 'spare': list(spare)}
    lock = threading.Lock()

    def progress():
        with lock:
            run['finished'] += 1
            n = run['finished']
        print(f'PROGRESS {n}/{total}', flush=True)                      # the app reads this line: never tagged

    def one_song(conn, t, model_w):
        """-> (outcome, model, error): 'done' | 'failed' (saved as failed) | 'gemini' (a GeminiError for the worker to judge)."""
        d = os.path.join(STAGING, str(t['id']))
        try:
            shutil.rmtree(d, ignore_errors=True)
            os.makedirs(d)
            make_proxy(t['file_path'], os.path.join(d, 'proxy.mp3'))
            duration = probe_duration(t['file_path'])
            lines, model_w, cov, how = lyrics_for_track(d, model_w, duration, t)
            lrc_text = lyrics_core.to_lrc_text({'synced': True, 'lines': lines}, t['title'], t['artist'])
            with _publish_lock:
                published = publish_gemini_lyrics(t, lrc_text)
            if published != 'published':                               # Gemini's lyrics could not be saved: the song is not done
                raise RuntimeError('could not save the lyrics in metadata/lyrics (' + published[8:] + ')')
            shutil.rmtree(d, ignore_errors=True)
            _set_state(conn, t['id'], t['file_path'], 'done')
            say(f"  done ({how}): {len(lines)} lyric lines up to {fmt_time(cov['last'])} of {fmt_time(duration)} - saved in metadata/lyrics, live now.")
            return 'done', model_w, None
        except GeminiError as e:
            shutil.rmtree(d, ignore_errors=True)
            return 'gemini', model_w, e
        except Exception as e:
            shutil.rmtree(d, ignore_errors=True)
            tries = _set_state(conn, t['id'], t['file_path'], 'failed', str(e))
            say('  skipped: ' + str(e)[:200])
            say(_skip_note(tries))
            return 'failed', model_w, e

    def stop_all(rc):
        with lock:
            run['abort'] = True
            if run['rc'] is None:
                run['rc'] = rc

    def rest(seconds):
        end = time.time() + seconds
        while time.time() < end and not stopped() and not run['abort']:
            time.sleep(1)

    def worker(idx, key):
        wconn = _state()                                               # every thread has its own database connection
        _tl.tag = f'[{chr(65 + idx)}]' if workers > 1 else ''
        if key:
            _tl.key = key
            if workers > 1:
                say(f'uses key {_hint(key)}')
        model_w, rate_hits = model, 0
        try:
            while not stopped():
                with lock:
                    if run['abort'] or not run['q']:
                        break
                    t = run['q'].popleft()
                say(f"[{number[t['id']]}/{total}] {t['artist']} - {t['title']}")
                outcome, model_w, e = one_song(wconn, t, model_w)
                if outcome == 'done':
                    with lock:
                        run['fails'] = 0
                    rate_hits = 0
                    progress()
                    continue
                if outcome == 'failed':
                    progress()
                    continue
                if e.kind == 'audio':
                    say('  ' + str(e))
                    stop_all(2)
                    break
                if e.kind in ('auth', 'quota'):
                    if not multi_key:                                  # one key: the old behaviour - stop, what is done is kept
                        if e.kind == 'auth':
                            say('  Gemini login was lost. ' + LOGIN_GEMINI)
                            stop_all(2)
                        else:
                            say('  The Gemini limit is used up for now. Run it again later - what is done is kept.')
                            stop_all(0)
                        break
                    with lock:                                          # several keys: the song goes back to the list for another key
                        t['_rq'] = t.get('_rq', 0) + 1
                        too_often = t['_rq'] > MAX_REQUEUES
                        if not too_often:
                            run['q'].appendleft(t)
                    if too_often:
                        tries = _set_state(wconn, t['id'], t['file_path'], 'failed', 'every key kept running into its limit')
                        say(_skip_note(tries))
                        progress()
                    if e.kind == 'quota' and not e.daily and rate_hits + 1 < RATE_LIMITS_BEFORE_DEAD:
                        rate_hits += 1
                        say(f'  key {_hint(key)} is at its per-minute limit - resting {PARALLEL_COOLDOWN}s; the song goes to another key.')
                        rest(PARALLEL_COOLDOWN)
                        continue
                    with lock:
                        run['dead_quota' if e.kind == 'quota' else 'dead_auth'] += 1
                        new = run['spare'].pop(0) if run['spare'] else None
                    say(f"  key {_hint(key)} is " + ('used up for today' if e.kind == 'quota' else 'rejected by Google') + ' - '
                        + (f'switching to the spare key {_hint(new)}.' if new else 'this worker stops, the other keys carry on.'))
                    if new:
                        key, rate_hits = new, 0
                        _tl.key = new
                        continue
                    break
                tries = _set_state(wconn, t['id'], t['file_path'], 'failed', str(e))   # 'other' / 'model': this song failed
                say('  Gemini failed for this track: ' + str(e)[:200])
                say(_skip_note(tries))
                with lock:
                    run['fails'] += 1
                    too_many = run['fails'] >= MAX_FAILS_IN_A_ROW
                progress()
                if too_many:
                    say(f'Stopping: Gemini failed {MAX_FAILS_IN_A_ROW} songs in a row. Check the messages above (can the Gemini CLI read audio files? Is the model strong enough to write whole songs - try gemini-2.5-flash or gemini-3.5-flash in the model box).')
                    stop_all(1)
                    break
        finally:
            wconn.close()

    pool = usable[:workers] or [None]
    if len(pool) == 1:
        try:
            worker(0, pool[0])                                         # one worker: right here, as it always was
        finally:
            _tl.key, _tl.tag = None, ''
    else:
        threads = [threading.Thread(target=worker, args=(i, k), daemon=True, name=f'gemini-{i}') for i, k in enumerate(pool)]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
    if run['rc'] is None and run['q'] and not stopped():              # songs are left because every key is used up or rejected
        if run['dead_auth'] and not run['dead_quota']:
            say('Gemini login was lost for every key. ' + LOGIN_GEMINI)
            run['rc'] = 2
        else:
            say('The Gemini limit is used up for now (on every key). Run it again later - what is done is kept.')
            run['rc'] = 0
        return run['rc']
    if run['rc'] is not None:
        return run['rc']
    say('Finished.')
    return 0


def try_song(path, model=None):
    """Test Gemini on ONE file (nothing in the library or piflix.db is touched): prints what came back and whether it is the full song.
    The lyrics are written to instance/gemini_test/<name>.lrc (or .partial.lrc when incomplete)."""
    import lyrics_core
    st = load_settings()
    g = gemini_status(model or st['gemini_model'], live=True)
    if not g['installed'] or not g['logged_in']:
        say('Cannot test: ' + g['message'])
        say(g['instructions'])
        return 2
    if not os.path.isfile(path):
        say('File not found: ' + path)
        return 1
    stem = os.path.splitext(os.path.basename(path))[0]
    d = os.path.join(INSTANCE, 'gemini_test', re.sub(r'[^\w.-]+', '_', stem)[:60])
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(d)
    out_dir = os.path.dirname(d)
    make_proxy(path, os.path.join(d, 'proxy.mp3'))
    duration = probe_duration(path)
    say(f'Asking Gemini ({g["model"]}) to listen to {os.path.basename(path)} ({fmt_time(duration)}) ...')
    try:
        lines, used, stats = gemini_analyze(d, g['model'], duration)
        complete = True
    except GeminiError as e:
        lines, stats, complete = getattr(e, 'lines', None), getattr(e, 'stats', None), False
        say('Gemini answer is NOT usable: ' + str(e))
        if not lines:
            return 1
    dest = os.path.join(out_dir, re.sub(r'[^\w.-]+', '_', stem)[:60] + ('.lrc' if complete else '.partial.lrc'))
    with open(dest, 'w', encoding='utf-8') as f:
        f.write(lyrics_core.to_lrc_text({'synced': True, 'lines': lines}, stem, ''))
    say(f"lines: {stats['lines']}   first: {fmt_time(stats['first'])}   last: {fmt_time(stats['last'])}   song length: {fmt_time(duration)}   "
        f"coverage: {int(100 * (stats['coverage'] or 0))}%   -> " + ('FULL SONG' if complete else 'INCOMPLETE'))
    say('first lines:')
    for l in lines[:6]:
        say(f"   [{fmt_time(l['t'])}] {l['text']}")
    say('last lines:')
    for l in lines[-4:]:
        say(f"   [{fmt_time(l['t'])}] {l['text']}")
    say('saved: ' + dest)
    return 0 if complete else 1


# --------------------------------------------------------------------------
# the song's old lyric files next to the audio
# --------------------------------------------------------------------------
def _sidecars(path):
    """Existing lyric sidecars of a song: any file in its folder with the same stem and .lrc/.txt in any letter case."""
    folder, stem = os.path.dirname(path), os.path.splitext(os.path.basename(path))[0]
    out = []
    try:
        names = os.listdir(folder)
    except OSError:
        return out
    for name in names:
        base, ext = os.path.splitext(name)
        if base == stem and ext.lower() in ('.lrc', '.txt'):
            out.append(os.path.join(folder, name))
    return out


# --------------------------------------------------------------------------
# AUDIT: which songs have full, synced lyrics?  Pure file checks (no Gemini needed): takes seconds for a whole library.
# --------------------------------------------------------------------------
PROBLEMS = ('missing', 'plain', 'partial', 'bad_timing')       # statuses that --requeue sends through the pipeline again


def _audit_rows(app_db):
    db = sqlite3.connect(app_db, timeout=30)
    try:
        try:
            rows = db.execute("SELECT id, title, artist, file_path, duration, language FROM media_item WHERE media_type='audio' ORDER BY id").fetchall()
        except sqlite3.OperationalError:                       # no language column
            rows = [r + (None,) for r in db.execute("SELECT id, title, artist, file_path, duration FROM media_item WHERE media_type='audio' ORDER BY id").fetchall()]
    finally:
        db.close()
    return [{'id': r[0], 'title': r[1] or '', 'artist': r[2] or '', 'file_path': r[3], 'duration': r[4], 'language': r[5] or ''}
            for r in rows if r[3] and os.path.isfile(r[3])]


def _saved_lyrics(track):
    """The lyrics PiFlix would show for this song: metadata/lyrics first (where the pipeline saves them), then .lrc/.txt next to the audio."""
    import lyrics_core
    try:
        res = _scanner().lyrics_for_file_base(_song_base(track['file_path']))
    except Exception:
        res = None
    if res:
        return res
    res = lyrics_lrclib.read(_song_base(track['file_path']))          # lyrics_lrclib/: shown until Gemini's checked version exists
    if res:
        return res
    for p in _sidecars(track['file_path']):
        res = lyrics_core.read_lyrics_file(p)
        if res:
            return res
    return None


def audit_track(track, state):
    """-> {'status', 'reasons', 'lines', 'first', 'last', 'duration', 'coverage', 'pipeline'}.
    status: missing | plain (no timestamps) | partial (probably not the whole song) | bad_timing | instrumental | unchecked (looks fine, but
    Gemini has not written it yet) | ok (written and checked by Gemini)."""
    dur = float(track.get('duration') or 0)
    row = {'id': track['id'], 'title': track['title'], 'artist': track['artist'], 'status': 'ok', 'reasons': [], 'lines': 0, 'first': None,
           'last': None, 'duration': dur or None, 'coverage': None, 'pipeline': _classify(state, track)}
    if str(track.get('language') or '').lower() == 'instrumental':
        row['status'] = 'instrumental'
        return row
    res = _saved_lyrics(track)
    lines = [l for l in (res or {}).get('lines', []) if str(l.get('text', '')).strip()]
    if res and res.get('instrumental'):
        row['status'] = 'instrumental'
        return row
    row['lines'] = len(lines)
    if not lines:
        row.update(status='missing', reasons=['no lyrics saved for this song'])
        return row
    if not res.get('synced'):
        row.update(status='plain', reasons=['lyrics have no timestamps (plain text), so they cannot scroll in time'])
        return row
    ts = [float(l['t']) for l in lines if l.get('t') is not None]
    row.update(first=round(min(ts), 1), last=round(max(ts), 1))
    partial, timing = [], []
    if dur:
        row['coverage'] = round(max(ts) / dur, 2)
        need = max(MIN_LRC_LINES, int(dur / 60 * MIN_LINES_PER_MINUTE))
        if len(lines) < need:
            partial.append(f'only {len(lines)} lines for a {fmt_time(dur)} song (at least {need} expected)')
        if max(ts) < MIN_COVERAGE * dur:
            partial.append(f'the lyrics stop at {fmt_time(max(ts))} of {fmt_time(dur)} ({int(100 * max(ts) / dur)}%)')
        if max(ts) > dur + 5:
            timing.append(f'timestamps run past the end of the song ({fmt_time(max(ts))} of {fmt_time(dur)})')
        if min(ts) > 0.4 * dur:
            timing.append(f'the first line starts at {fmt_time(min(ts))}, far into the song')
    elif len(lines) < MIN_LRC_LINES:
        partial.append(f'only {len(lines)} lines')
    stuck = sum(1 for i in range(1, len(ts)) if ts[i] - ts[i - 1] < 0.05)
    if len(ts) > 3 and stuck / len(ts) > 0.3:
        timing.append('many lines share the same timestamp (the timing collapsed)')
    if partial:
        row.update(status='partial', reasons=partial + timing)
    elif timing:
        row.update(status='bad_timing', reasons=timing)
    elif row['pipeline'] != 'completed':
        row.update(status='unchecked', reasons=['looks complete, but Gemini has not (re)written it yet'])
    return row


def audit_library(app_db):
    """-> {'summary': {status: count, 'total': n}, 'songs': [audit_track rows, problems first]}"""
    conn = _state()
    try:
        songs = [audit_track(t, conn) for t in _audit_rows(app_db)]
    finally:
        conn.close()
    summary = {'total': len(songs), 'ok': 0, 'unchecked': 0, 'partial': 0, 'bad_timing': 0, 'plain': 0, 'missing': 0, 'instrumental': 0}
    for r in songs:
        summary[r['status']] += 1
    order = {k: i for i, k in enumerate(('missing', 'partial', 'bad_timing', 'plain', 'unchecked', 'ok', 'instrumental'))}
    songs.sort(key=lambda r: (order[r['status']], r['id']))
    return {'summary': summary, 'songs': songs}


def requeue(app_db, ids=None):
    """Send songs with missing / plain / partial / badly timed lyrics through the pipeline again (their current lyrics stay live until the
    new ones are ready). ids = only these; default = every problem song. -> number of songs queued."""
    wanted = {int(i) for i in ids} if ids else None
    rows = [r for r in audit_library(app_db)['songs'] if r['status'] in PROBLEMS and (wanted is None or r['id'] in wanted)]
    conn = _state()
    try:
        for r in rows:
            conn.execute('DELETE FROM jobs WHERE track_id=?', (r['id'],))
        conn.commit()
    finally:
        conn.close()
    return len(rows)


def print_audit(report, show_all=False, limit=40):
    s = report['summary']
    say(f"{s['total']} songs:  {s['ok']} ok (checked)   {s['unchecked']} look complete (not written by Gemini yet)   {s['partial']} PARTIAL   "
        f"{s['bad_timing']} bad timing   {s['plain']} not synced   {s['missing']} MISSING   {s['instrumental']} instrumental")
    for status, title in (('missing', 'NO LYRICS'), ('partial', 'PROBABLY NOT THE FULL SONG'), ('bad_timing', 'BAD TIMING'),
                          ('plain', 'LYRICS WITHOUT TIMESTAMPS')):
        rows = [r for r in report['songs'] if r['status'] == status]
        if not rows:
            continue
        say(f'\n{title} ({len(rows)}):')
        for r in rows if show_all else rows[:limit]:
            say(f"  #{r['id']}  {r['artist']} - {r['title']}   [{r['lines']} lines]")
            for why in r['reasons']:
                say('       - ' + why)
        if not show_all and len(rows) > limit:
            say(f'  ... and {len(rows) - limit} more (use --all)')
    if any(s[k] for k in PROBLEMS):
        say('\nTo redo these songs:  python lyrics_pipeline.py --audit --requeue   (the app then rewrites them by itself).')


# --------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description='Lyrics pipeline for PiFlix (Gemini listens to each song and writes the lyrics)')
    ap.add_argument('--stage', choices=('gemini',), help='write the lyrics (the only stage)')
    ap.add_argument('--try-song', metavar='AUDIO_FILE', help='test Gemini on ONE file and show whether the lyrics cover the full song')
    ap.add_argument('--model', help='with --try-song / --check-gemini: model to test')
    ap.add_argument('--check-gemini', action='store_true', help='show how PiFlix starts the Gemini CLI and whether it is logged in')
    ap.add_argument('--limit', type=int, help='tracks in this run')
    ap.add_argument('--ids', help='only these track ids, comma separated (the songs a download just added)')
    ap.add_argument('--db', default=os.path.join(INSTANCE, 'piflix.db'), help='path of piflix.db')
    ap.add_argument('--status', action='store_true', help='print logins and queue counts as JSON')
    ap.add_argument('--live', action='store_true', help='with --status: really test the logins')
    ap.add_argument('--audit', action='store_true', help='list which songs have full synced lyrics and which are missing / partial / badly timed')
    ap.add_argument('--all', action='store_true', help='with --audit: list every problem song (default: the first 40 of each kind)')
    ap.add_argument('--json', action='store_true', help='with --audit: print the report as JSON')
    ap.add_argument('--requeue', action='store_true', help='with --audit: send the problem songs (or --ids) through the pipeline again')
    args = ap.parse_args()
    for stream in (sys.stdout, sys.stderr):                    # UTF-8 output, so the app's log shows lyrics in any script
        try:
            stream.reconfigure(encoding='utf-8', errors='replace')
        except (AttributeError, ValueError):
            pass
    signal.signal(signal.SIGINT, _on_signal)
    try:
        signal.signal(signal.SIGTERM, _on_signal)
    except (ValueError, AttributeError):
        pass
    if args.status:
        print(json.dumps(status_all(args.db, live=args.live), indent=1))
        return 0
    if args.check_gemini:
        return check_gemini_report(args.model)
    if args.try_song:
        return try_song(args.try_song, args.model)
    if not os.path.isfile(args.db):
        say('piflix.db not found: ' + args.db)
        return 1
    ids = [int(x) for x in re.findall(r'\d+', args.ids)] if args.ids else None
    if args.audit:
        report = audit_library(args.db)
        if args.json:
            print(json.dumps(report, indent=1))
        else:
            print_audit(report, show_all=args.all)
        if args.requeue:
            say(f'\n{requeue(args.db, ids)} song(s) queued again.')
        return 0
    if args.stage == 'gemini':
        return run_gemini_stage(args.db, args.limit, ids)
    ap.print_help()
    return 1


if __name__ == '__main__':
    sys.exit(main())
