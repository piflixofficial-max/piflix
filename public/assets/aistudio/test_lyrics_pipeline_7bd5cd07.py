"""
test_lyrics_pipeline.py - tests of the Gemini lyrics pipeline WITHOUT Gemini or the internet (Gemini is a scripted stand-in; ffmpeg and the
lyrics saving are real, in a temporary "library").
    python test_lyrics_pipeline.py
"""
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile

SRC = os.path.dirname(os.path.abspath(__file__))
ROOT = tempfile.mkdtemp(prefix='lp_test_')
APP, LIB = (os.path.join(ROOT, d) for d in ('app', 'music'))
os.makedirs(APP)
os.makedirs(LIB)
for f in ('lyrics_pipeline.py', 'lyrics_lrclib.py', 'lyrics_core.py', 'jiosaavn_scanner.py', 'downloader_core.py', 'playlist_core.py', 'ytdlp_common.py'):
    shutil.copy(os.path.join(SRC, f), APP)
sys.path.insert(0, APP)
os.chdir(APP)
os.environ['HOME'] = ROOT

import lyrics_core            # noqa: E402
import lyrics_lrclib as L     # noqa: E402
import lyrics_pipeline as P   # noqa: E402

RESULTS = {'fail': 0, 'n': 0}


def ok(label, cond, extra=''):
    RESULTS['n'] += 1
    if not cond:
        RESULTS['fail'] += 1
    print(('PASS  ' if cond else 'FAIL  ') + label + ('' if cond else '   ' + str(extra)))


# ---------------------------------------------------------------- a library + a scripted Gemini
def make_song(name, seconds=100, ext='.mp3'):
    path = os.path.join(LIB, name + ext)
    subprocess.run(['ffmpeg', '-y', '-loglevel', 'error', '-f', 'lavfi', '-i', f'sine=frequency=440:duration={seconds}', path], check=True)
    return path


DB = os.path.join(P.INSTANCE, 'piflix.db')
os.makedirs(P.INSTANCE, exist_ok=True)
con = sqlite3.connect(DB)
con.execute('CREATE TABLE media_item (id INTEGER PRIMARY KEY, title TEXT, artist TEXT, file_path TEXT, media_type TEXT, duration REAL, language TEXT)')
con.commit()


def add_track(tid, title, artist, path, duration=100, language=''):
    con.execute("INSERT INTO media_item (id,title,artist,file_path,media_type,duration,language) VALUES (?,?,?,?, 'audio', ?, ?)",
                (tid, title, artist, path, duration, language))
    con.commit()


def lrc(times, prefix='line'):
    return '\n'.join('[%02d:%05.2f]%s %d yeh dil' % (int(t // 60), t % 60, prefix, i) for i, t in enumerate(times))


FULL = [3 + 7 * i for i in range(14)]               # 3 s ... 94 s of a 100 s song
SHORT = [3, 6, 9, 12, 15, 18, 21, 24]               # stops at 24 s: not the full song
SCRIPT, PROMPTS = [], []


def fake_ask(track_dir, model, prompt):
    PROMPTS.append(prompt)
    item = SCRIPT.pop(0)
    if isinstance(item, Exception):
        raise item
    return {'lrc': item}, model


P._gemini_ask = fake_ask
P.gemini_status = lambda model=None, live=False: {'installed': True, 'logged_in': True, 'model': 'test-model', 'backend': 'api'}


def sha(path):
    return hashlib.sha256(open(path, 'rb').read()).hexdigest()


def saved(name):
    return lyrics_core.read_lyrics_file(os.path.join(P._scanner().LYRICS_DIR, name + '.lrc'))


# ---------------------------------------------------------------- the happy path
song1 = make_song('Artist - Song One')
add_track(1, 'T1', 'A', song1)
open(os.path.join(LIB, 'Artist - Song One.lrc'), 'w', encoding='utf-8').write('[00:01.00]old wrong lyrics')     # an old sidecar
before = sha(song1)
SCRIPT[:] = [lrc(FULL), lrc(FULL)]                  # first pass, second (timing) pass
rc = P.run_gemini_stage(DB)
ok('the run exits with 0', rc == 0, rc)
res = saved('Artist - Song One')
ok('the lyrics are saved in metadata/lyrics with all lines and timestamps', res and res['synced'] and len(res['lines']) == 14, res and len(res['lines']))
ok('the song is completed', P.track_status(DB, 1) == 'completed', P.track_status(DB, 1))
ok('the audio file was not changed', sha(song1) == before)
ok('the old .lrc next to the song is backed up and removed', not os.path.exists(os.path.join(LIB, 'Artist - Song One.lrc'))
   and os.path.isdir(os.path.join(P.BACKUP_DIR, '1')))
ok('the scratch copy of the song is deleted', not os.path.isdir(os.path.join(P.STAGING, '1')))
ok('nothing is left to do', P.counts(DB)['pending_gemini'] == 0 and P.counts(DB)['completed'] == 1, P.counts(DB))
ok('a second run has nothing to do', P.run_gemini_stage(DB) == 0 and not SCRIPT)

# ---------------------------------------------------------------- an incomplete first answer is asked again, with the place it stopped
song2 = make_song('Artist - Song Two')
add_track(2, 'T2', 'A', song2)
PROMPTS.clear()
SCRIPT[:] = [lrc(SHORT), lrc(FULL), lrc(FULL)]      # first answer stops at 24 s -> retry -> full -> timing pass
P.run_gemini_stage(DB)
ok('a first answer that stops early is asked again', len(PROMPTS) == 3, len(PROMPTS))
ok('... and Gemini is told where it stopped', '0:24' in PROMPTS[1] or '00:24' in PROMPTS[1] or '24' in PROMPTS[1], PROMPTS[1][:200])
ok('... and the complete version is what is saved', len(saved('Artist - Song Two')['lines']) == 14)

# ---------------------------------------------------------------- failing songs are skipped, the others continue
songA = make_song('Artist - Always Fails')
songB = make_song('Artist - Fine')
add_track(3, 'T3', 'A', songA)
add_track(4, 'T4', 'A', songB)
SCRIPT[:] = [P.GeminiError('other', 'bad answer'), P.GeminiError('other', 'bad answer'),     # song 3: both attempts fail
             lrc(FULL), lrc(FULL)]                                                              # song 4 works
rc = P.run_gemini_stage(DB)
ok('a failing song does not stop the run: the next song is done', rc == 0 and P.track_status(DB, 4) == 'completed', (rc, P.track_status(DB, 4)))
ok('the failing song is marked failed (try 1)', P.track_status(DB, 3) == 'failed')
c = P._state()
P._set_state(c, 3, songA, 'failed', 'x')
P._set_state(c, 3, songA, 'failed', 'x')
ok('after 3 failures the song is SKIPPED', P.track_status(DB, 3) == 'skipped', P.track_status(DB, 3))
cnt = P.counts(DB)
ok('a skipped song is not queued but shows under failed', cnt['skipped'] == 1 and cnt['failed'] >= 1 and cnt['pending_gemini'] == 0, cnt)
asked = len(PROMPTS)
ok('a skipped song is not picked up again (not even by id) and Gemini is not asked', P.run_gemini_stage(DB, ids=[3]) == 0 and len(PROMPTS) == asked)
n = P.requeue(DB, [3])
ok('--requeue gives a skipped song a fresh start', n == 1 and P.track_status(DB, 3) == 'pending', (n, P.track_status(DB, 3)))
P._set_state(c, 3, songA, 'failed', 'x')
P._set_state(c, 3, songA, 'done')
P._set_state(c, 3, songA, 'failed', 'x')
ok('a success in between resets the count', P.track_status(DB, 3) == 'failed')
c.close()
# ---------------------------------------------------------------- login / limit trouble
song5 = make_song('Artist - Limit')
add_track(5, 'T5', 'A', song5)
SCRIPT[:] = [P.GeminiError('quota', 'limit')]
ok('a used-up Gemini limit ends the run quietly (exit 0), the song stays pending', P.run_gemini_stage(DB) == 0 and P.track_status(DB, 5) == 'pending')
SCRIPT[:] = [P.GeminiError('auth', 'login')]
ok('a lost login ends the run with exit 2', P.run_gemini_stage(DB) == 2 and P.track_status(DB, 5) == 'pending')

# lyrics that cannot be saved: the song is NOT marked done
real_publish = P.publish_gemini_lyrics
P.publish_gemini_lyrics = lambda track, text: 'failed: read-only folder'
SCRIPT[:] = [lrc(FULL), lrc(FULL)]
P.run_gemini_stage(DB)
ok('lyrics that could not be saved: the song is not marked done', P.track_status(DB, 5) == 'failed', P.track_status(DB, 5))
P.publish_gemini_lyrics = real_publish

# ---------------------------------------------------------------- songs of the earlier two-stage versions
song6 = make_song('Artist - Old Staged')
add_track(6, 'T6', 'A', song6)
os.makedirs(os.path.join(P.OLD_STAGING, '6'), exist_ok=True)
c = P._state()
P._set_state(c, 6, song6, 'pending_kaggle')
song7 = make_song('Artist - Old Staged 2')
add_track(7, 'T7', 'A', song7)
P._set_state(c, 7, song7, 'staged')
c.close()
ok('"staged" / "pending_kaggle" songs already have Gemini lyrics live = completed', P.track_status(DB, 6) == 'completed' and P.track_status(DB, 7) == 'completed')
SCRIPT[:] = [P.GeminiError('quota', 'limit')]
P.run_gemini_stage(DB, limit=1)
ok('leftover staging folders of the old versions are cleaned up', not os.path.exists(P.OLD_STAGING))

# ---------------------------------------------------------------- printing never crashes a song (Windows cp1252 console + Punjabi text)
r = subprocess.run([sys.executable, '-c', "import lyrics_pipeline as P; P.say('answer: \u0a15\u0a30\u0a28 \u0a14\u0a1c\u0a32\u0a3e'); print('survived')"],
                   env=dict(os.environ, PYTHONIOENCODING='cp1252'), capture_output=True, text=True, cwd=APP)
ok('say() survives a cp1252 console and Punjabi text', 'survived' in r.stdout and r.returncode == 0, r.stderr[-200:])

# ---------------------------------------------------------------- audit
LYR = P._scanner().LYRICS_DIR


def lyrics_for(tid, name, ts_, synced=True):
    add_track(tid, f'T{tid}', 'A', make_song(name))
    if ts_ is None:
        return
    P._scanner().save_gemini_lyrics(name, lrc(ts_) if synced else '\n'.join(f'plain line {i}' for i in range(12)))


lyrics_for(10, 'AuditMissing', None)
lyrics_for(11, 'AuditPartial', SHORT)
lyrics_for(12, 'AuditCollapsed', [10.0] * 6 + [60.0] * 8)
lyrics_for(13, 'AuditPlain', None)
open(os.path.join(LIB, 'AuditPlain.txt'), 'w').write('\n'.join(f'plain line {i}' for i in range(12)))
lyrics_for(14, 'AuditGood', FULL)
add_track(15, 'T15', 'A', make_song('AuditInstrumental'), language='Instrumental')
report = P.audit_library(DB)
by = {r['id']: r['status'] for r in report['songs']}
ok('audit: no lyrics = missing', by[10] == 'missing', by)
ok('audit: lyrics that stop at 24% = partial', by[11] == 'partial', by)
ok('audit: collapsed timestamps = bad_timing', by[12] == 'bad_timing', by)
ok('audit: untimed lyrics = plain', by[13] == 'plain', by)
ok('audit: good lyrics Gemini has not written yet = unchecked', by[14] == 'unchecked', by)
ok('audit: instrumental songs are left out', by[15] == 'instrumental', by)
ok('audit: a song Gemini wrote and checked is ok', by[1] == 'ok' and by[2] == 'ok', by)
ok('audit lists problems first', report['songs'][0]['status'] in P.PROBLEMS)
q = P.requeue(DB, [10, 11, 14])
ok('requeue: only problem songs (missing, partial) - not the unchecked one', q == 2, q)
ok('requeue: they are pending again', P.track_status(DB, 11) == 'pending' and P.track_status(DB, 14) == 'pending')

# ---------------------------------------------------------------- settings / Whisper is gone
s = P.save_settings({'batch_size': 5, 'whisper_model': 'large-v3'})
ok('batch size is saved, old Whisper settings are ignored', s['batch_size'] == 5 and 'whisper_model' not in s, s)
ok('an out-of-range batch size is clamped', P.save_settings({'batch_size': 0})['batch_size'] == 1)
try:
    P.save_settings({'batch_size': 'many'})
    ok('a non-numeric batch size is rejected', False)
except ValueError:
    ok('a non-numeric batch size is rejected', True)
ok('Whisper / Kaggle / Stage 2 are gone', not hasattr(P, 'run_whisper_stage') and not hasattr(P, 'whisper_status')
   and not os.path.exists(os.path.join(SRC, 'whisper_align.py')))
ok('status_all has Gemini + counts only', set(P.status_all(DB)) == {'gemini', 'counts', 'settings'})

old = sqlite3.connect(P.STATE_DB)
old.execute('DROP TABLE jobs')
old.execute('CREATE TABLE jobs (track_id INTEGER PRIMARY KEY, path TEXT, status TEXT, note TEXT, size INTEGER, mtime REAL, updated REAL)')
old.commit(); old.close()
c = P._state()
ok('an old state database is upgraded by itself', P._set_state(c, 3, songA, 'failed', 'x') == 1)
c.close()


# ---------------------------------------------------------------- LRCLIB: separate folder, Gemini checks the draft, draft shown until then
L.POLITE_DELAY = 0
FETCH = {'res': None, 'calls': 0, 'raise': False}


def fake_lrclib(title, artist='', album='', duration=None):
    FETCH['calls'] += 1
    if FETCH['raise']:
        raise OSError('offline')
    return FETCH['res']


lyrics_core.fetch_lrclib = fake_lrclib
PLAIN = {'source': 'LRCLIB', 'synced': False, 'lines': [{'t': None, 'text': 'plain draft line %d' % i} for i in range(12)]}
SYNCED = {'source': 'LRCLIB', 'synced': True, 'lines': [{'t': 3.0 + 7 * i, 't_': 0, 'text': 'synced draft line %d' % i} for i in range(14)]}

ok('the LRCLIB folder is not metadata/lyrics', os.path.abspath(L.LRCLIB_DIR) != os.path.abspath(P._scanner().LYRICS_DIR))
sA = make_song('Artist - Lrclib Plain')
add_track(20, 'Lrclib Plain', 'A', sA)
FETCH.update(res=PLAIN, raise_=False)
ok('LRCLIB plain lyrics are saved as .txt in lyrics_lrclib', L.fetch_and_save({'title': 'x', 'artist': 'a', 'file_path': sA}) == 'saved'
   and os.path.isfile(os.path.join(L.LRCLIB_DIR, 'Artist - Lrclib Plain.txt')))
ok('... and nothing is written to metadata/lyrics', not os.path.exists(os.path.join(P._scanner().LYRICS_DIR, 'Artist - Lrclib Plain.txt')))
calls = FETCH['calls']
ok('a song that has a file is not asked again', L.fetch_and_save({'title': 'x', 'file_path': sA}) == 'have' and FETCH['calls'] == calls)
ok('the draft is readable (plain, source LRCLIB)', L.read('Artist - Lrclib Plain')['source'] == 'LRCLIB' and not L.read('Artist - Lrclib Plain')['synced'])

# plain draft -> Gemini gets the song + the lyrics, adds timestamps, result is the .lrc in metadata/lyrics
PROMPTS.clear()
SCRIPT[:] = [lrc(FULL)]
rc = P.run_gemini_stage(DB, ids=[20])
res = saved('Artist - Lrclib Plain')
ok('plain LRCLIB lyrics: ONE Gemini call carries the draft and asks for timestamps', len(PROMPTS) == 1 and 'plain draft line 3' in PROMPTS[0]
   and 'WITHOUT timestamps' in PROMPTS[0], PROMPTS[:1])
ok('... the result is a synced .lrc in metadata/lyrics', rc == 0 and res and res['synced'] and P.track_status(DB, 20) == 'completed')
ok('... the LRCLIB file stays in its own folder', os.path.isfile(os.path.join(L.LRCLIB_DIR, 'Artist - Lrclib Plain.txt')))

# synced draft
sB = make_song('Artist - Lrclib Synced')
add_track(21, 'Lrclib Synced', 'A', sB)
FETCH.update(res=SYNCED)
PROMPTS.clear()
SCRIPT[:] = [lrc(FULL)]
P.run_gemini_stage(DB, ids=[21])
ok('synced LRCLIB lyrics: the draft with its stamps goes to Gemini', len(PROMPTS) == 1 and '[00:03.00]synced draft line 0' in PROMPTS[0] and 'rough guide' in PROMPTS[0])
ok('... and the song is completed', P.track_status(DB, 21) == 'completed')
ok('a synced draft is stored as .lrc', os.path.isfile(os.path.join(L.LRCLIB_DIR, 'Artist - Lrclib Synced.lrc')))

# a draft Gemini cannot use (wrong song -> far fewer lines): it falls back to writing from the audio (2 refine tries + first pass + timing pass)
sC = make_song('Artist - Lrclib Wrong')
add_track(22, 'Lrclib Wrong', 'A', sC)
FETCH.update(res=PLAIN)
PROMPTS.clear()
SCRIPT[:] = [lrc(SHORT), lrc(SHORT), lrc(FULL), lrc(FULL)]
P.run_gemini_stage(DB, ids=[22])
ok('an unusable LRCLIB draft: Gemini falls back to the audio and the song still completes', P.track_status(DB, 22) == 'completed'
   and len(saved('Artist - Lrclib Wrong')['lines']) == 14, (P.track_status(DB, 22), len(PROMPTS)))

# not found -> remembered; offline -> NOT remembered
sD = make_song('Artist - Lrclib Miss')
FETCH.update(res=None)
tD = {'title': 'x', 'artist': 'a', 'file_path': sD}
ok('LRCLIB does not know the song: miss', L.fetch_and_save(tD) == 'miss')
calls = FETCH['calls']
ok('... and it is not asked again for a week', L.fetch_and_save(tD) == 'miss' and FETCH['calls'] == calls)
sE = make_song('Artist - Lrclib Offline')
FETCH['raise'] = True
try:
    L.fetch_and_save({'title': 'x', 'artist': 'a', 'file_path': sE})
    ok('offline raises (never mistaken for not found)', False)
except OSError:
    ok('offline raises (never mistaken for not found)', not L.recently_missed('Artist - Lrclib Offline'))
ok('get_or_fetch never raises when offline', L.get_or_fetch({'title': 'x', 'file_path': sE}) is None)
FETCH['raise'] = False
FETCH.update(res={'source': 'LRCLIB', 'synced': False, 'instrumental': True, 'lines': []})
sF = make_song('Artist - Lrclib Instr')
ok('an instrumental answer is remembered as instrumental', L.fetch_and_save({'title': 'x', 'file_path': sF}) == 'instrumental' and L.is_instrumental('Artist - Lrclib Instr'))

# background pass: only songs without a file, not asked recently, not finished by Gemini
FETCH.update(res=PLAIN, raise_=False)
for tid, nm in ((30, 'Artist - Pass A'), (31, 'Artist - Pass B')):
    add_track(tid, nm, 'A', make_song(nm))
cs = P._state()
P._set_state(cs, 1, song1, 'done')
r = L.run_pass(DB, 50, skip=lambda t: P._classify(cs, t) == 'completed', log=lambda m: None)
ok('run_pass downloads for the songs that need it and skips Gemini-finished ones', os.path.isfile(os.path.join(L.LRCLIB_DIR, 'Artist - Pass A.txt'))
   and not os.path.exists(os.path.join(L.LRCLIB_DIR, 'Artist - Song One.txt')), r)
FETCH['raise'] = True
add_track(32, 'Artist - Pass C', 'A', make_song('Artist - Pass C'))
ok('run_pass stops quietly when offline', L.run_pass(DB, 50, log=lambda m: None)['offline'])
FETCH['raise'] = False

# audit sees the LRCLIB draft (plain -> a problem to requeue; it is what the player shows)
rows = {r['id']: r for r in P.audit_library(DB)['songs']}
ok('audit: a song with only an LRCLIB .txt is "plain" (needs Gemini)', rows[30]['status'] == 'plain', rows.get(30))

# ---------------------------------------------------------------- several API keys: stored, checked, and used in parallel
import threading as _th
import time
KEYS = ['AIzaKEYONE' + 'a' * 20, 'AIzaKEYTWO' + 'b' * 20, 'AIzaKEYTHREE' + 'c' * 18, 'AIzaKEYFOUR' + 'd' * 19, 'AIzaKEYFIVE' + 'e' * 19]
_orig = {n: getattr(P, n) for n in ('KEY_FILE', 'USER_KEY_FILE', '_gemini_rest', '_gemini_ask', 'gemini_status', 'PARALLEL_COOLDOWN')}
P.KEY_FILE = os.path.join(P.INSTANCE, 'k1', 'gemini_key.json')                  # never the real ~/.piflix
P.USER_KEY_FILE = os.path.join(P.INSTANCE, 'k2', 'gemini_key.json')
for _v in ('GEMINI_API_KEY', 'GEMINI_API_KEYS', 'GOOGLE_API_KEY'):
    os.environ.pop(_v, None)

ok('no key saved: no keys', P._gemini_keys() == [] and P._gemini_key() == '')
P._write_key_file(P.KEY_FILE, KEYS[0])                                         # the OLD one-key file
ok('an old single-key file still works', P._gemini_keys() == [KEYS[0]] and P._gemini_key() == KEYS[0])
P._store_keys(KEYS)
d = json.load(open(P.KEY_FILE))
ok('five keys are saved, the first also as "key" (older PiFlix can read the file)', P._gemini_keys() == KEYS and d['key'] == KEYS[0] and d['keys'] == KEYS)
ok('the key file is owner-only', os.name == 'nt' or oct(os.stat(P.KEY_FILE).st_mode)[-3:] == '600')
ok('more than 5 keys: only the first 5', len(P._clean_keys(KEYS + ['AIzaSIXTH' + 'f' * 20])) == 5)
ok('duplicates are dropped', P._clean_keys([KEYS[0], KEYS[0], KEYS[1]]) == KEYS[:2])
ok('a saved key never shows in an error text', '***' in P._redact('boom ' + KEYS[2]) and KEYS[2] not in P._redact('boom ' + KEYS[2]))
P._store_keys([])
os.environ['GEMINI_API_KEYS'] = KEYS[0] + ', ' + KEYS[1] + ';' + KEYS[2]
ok('GEMINI_API_KEYS (comma separated) gives several keys', P._gemini_keys() == KEYS[:3])
os.environ.pop('GEMINI_API_KEYS')

# add / remove with a fake Google
GOOGLE = {'answer': (200, '{}')}
P._gemini_rest = lambda key, model, prompt=None, proxy_path=None, timeout=420: GOOGLE['answer']
P.gemini_status = lambda model=None, live=False: {'installed': True, 'logged_in': True, 'model': 'test-model', 'backend': 'api'}
P.save_gemini_key(KEYS[0])
P.save_gemini_key(KEYS[1])
P.save_gemini_key(KEYS[1])
ok('keys are ADDED (and a repeat is not doubled)', P._gemini_keys() == KEYS[:2], P._gemini_keys())
for k in KEYS[2:]:
    P.save_gemini_key(k)
try:
    P.save_gemini_key('AIzaSIXTH' + 'f' * 20)
    ok('a 6th key is refused', False)
except ValueError as e:
    ok('a 6th key is refused', 'remove one first' in str(e) and len(P._gemini_keys()) == 5, e)
GOOGLE['answer'] = (400, '{"error":{"message":"API key not valid"}}')
try:
    P.remove_gemini_key(P._hint(KEYS[4]))
    P.save_gemini_key('AIzaBADKEYBADKEY' + 'x' * 10)
    ok('a key Google rejects is not saved', False)
except ValueError:
    ok('a key Google rejects is not saved', len(P._gemini_keys()) == 4)
ok('a key is removed by its hint', KEYS[4] not in P._gemini_keys() and KEYS[3] in P._gemini_keys())
try:
    P.remove_gemini_key('...zzzz')
    ok('removing an unknown hint is an error', False)
except ValueError:
    ok('removing an unknown hint is an error', True)
try:
    P.save_gemini_key('short')
    ok('a malformed key is refused', False)
except ValueError:
    ok('a malformed key is refused', True)

# the status of several keys
BYKEY = {KEYS[0]: (200, '{}'), KEYS[1]: (429, '{"error":{"status":"RESOURCE_EXHAUSTED"}}'), KEYS[2]: (400, 'API key not valid'), KEYS[3]: (200, '{}')}
P._gemini_rest = lambda key, model, prompt=None, proxy_path=None, timeout=420: BYKEY[key]
info = P._gemini_status_api(KEYS[:4], 'test-model', True)
ok('status: one state per key', [e['state'] for e in info['keys']] == ['ok', 'quota', 'rejected', 'ok'], info['keys'])
ok('status: the message counts the working keys and says what is wrong with the others',
   '2 of 4 keys ready (up to 2 songs at once)' in info['message'] and '1 at its limit' in info['message'] and '1 rejected' in info['message'], info['message'])
ok('status: no secret key in what the admin page receives', not any(k in json.dumps(info) for k in KEYS))
BYKEY = {k: (400, 'API key not valid') for k in KEYS[:2]}
P.save_settings({'gemini_model': 'test-model'})
P._store_keys(KEYS[:4])
BYKEY = {KEYS[0]: (200, '{}'), KEYS[1]: (429, '{}'), KEYS[2]: (400, 'API key not valid'), KEYS[3]: (200, '{}')}
P._gemini_status_api(KEYS[:4], 'test-model', True)
P.remove_gemini_key(P._hint(KEYS[1]))
after = P._gemini_status_api(P._gemini_keys(), 'test-model', False)
ok('removing a key keeps what is known about the others', [e['state'] for e in after['keys']] == ['ok', 'rejected', 'ok'], after['keys'])
BYKEY = {k: (400, 'API key not valid') for k in KEYS[:2]}
ok('status: all keys rejected -> not logged in', not P._gemini_status_api(KEYS[:2], 'test-model', True)['logged_in'])
BYKEY = {KEYS[0]: (200, '{}')}
ok('one key: the message is the one it always was', P._gemini_status_api(KEYS[:1], 'test-model', True)['message'] == 'The Gemini API key works with test-model.')
ok('a per-day 429 is recognised', P._daily_limit('{"quotaId":"GenerateRequestsPerDayPerProjectPerModel-FreeTier"}') and not P._daily_limit('{"quotaId":"GenerateRequestsPerMinutePerProjectPerModel"}'))
ok('the setting "songs at the same time" is clamped to 1..5', P.save_settings({'parallel': 99})['parallel'] == 5 and P.save_settings({'parallel': 0})['parallel'] == 1
   and P.save_settings({'parallel': 5})['parallel'] == 5)

# ---- the parallel run
FETCH.update(res=None)
FETCH['raise'] = False
P._store_keys(KEYS[:3])
P.PARALLEL_COOLDOWN = 0.05
LOCK = _th.Lock()
LIVE = {'now': 0, 'max': 0, 'calls': [], 'rules': {}}


def par_ask(track_dir, model, prompt):
    key = P._gemini_key()                                                      # the worker's own key
    with LOCK:
        LIVE['now'] += 1
        LIVE['max'] = max(LIVE['max'], LIVE['now'])
        LIVE['calls'].append(key)
    try:
        time.sleep(0.25)                                                       # long enough for the workers to overlap
        rule = LIVE['rules'].get(key)
        if rule:
            raise rule()
        return {'lrc': lrc(FULL)}, model
    finally:
        with LOCK:
            LIVE['now'] -= 1


def three_keys(states=('ok', 'ok', 'ok'), keys=None):
    keys = keys or KEYS[:3]
    return lambda model=None, live=False: {'installed': True, 'logged_in': True, 'model': 'test-model', 'backend': 'api',
                                           'keys': [{'hint': P._hint(k), 'state': s} for k, s in zip(keys, states)]}


def add_songs(first, n):
    ids = list(range(first, first + n))
    for i in ids:
        add_track(i, 'PT%d' % i, 'A', make_song('Artist - Par %d' % i))
    return ids


def reset_live(rules=None):
    LIVE.update(now=0, max=0, calls=[], rules=rules or {})


P._gemini_ask = par_ask
P.gemini_status = three_keys()
P.save_settings({'parallel': 5})
ids = add_songs(100, 6)
reset_live()
rc = P.run_gemini_stage(DB, ids=ids)
ok('3 keys: every song is completed', rc == 0 and all(P.track_status(DB, i) == 'completed' for i in ids), [P.track_status(DB, i) for i in ids])
ok('3 keys: songs ran at the same time (3 workers)', LIVE['max'] == 3, LIVE['max'])
ok('3 keys: every key did work', set(LIVE['calls']) == set(KEYS[:3]), set(LIVE['calls']))
ok('3 keys: the lyrics of every song are saved', all(saved('Artist - Par %d' % i) for i in ids))

# 'songs at the same time' = 2 with 3 keys: 2 workers, the third key is the spare
P.save_settings({'parallel': 2})
ids = add_songs(110, 4)
reset_live()
P.run_gemini_stage(DB, ids=ids)
ok('setting 2: at most 2 songs at once', LIVE['max'] == 2 and all(P.track_status(DB, i) == 'completed' for i in ids), LIVE['max'])
ok('setting 2: the spare key is not used while the others work', KEYS[2] not in LIVE['calls'], set(LIVE['calls']))
P.save_settings({'parallel': 5})

# a key that keeps hitting its per-minute limit retires; the others finish ITS songs too - nothing is failed
ids = add_songs(120, 6)
failed_before = P.counts(DB)['failed']                                          # song 3 ("Always Fails") from the earlier tests is already in there
reset_live({KEYS[1]: lambda: P.GeminiError('quota', 'per minute')})
rc = P.run_gemini_stage(DB, ids=ids)
ok('a rate-limited key: all songs still complete on the other keys', rc == 0 and all(P.track_status(DB, i) == 'completed' for i in ids),
   [P.track_status(DB, i) for i in ids])
ok('a rate-limited key: no song was marked failed because of it', P.counts(DB)['failed'] == failed_before and P.track_status(DB, 3) == 'failed', P.counts(DB))

# a key whose DAILY limit is used up is given up at once
def daily():
    e = P.GeminiError('quota', 'per day')
    e.daily = True
    return e


ids = add_songs(130, 6)
reset_live({KEYS[0]: daily})
rc = P.run_gemini_stage(DB, ids=ids)
ok('a daily-limited key: the others finish everything', rc == 0 and all(P.track_status(DB, i) == 'completed' for i in ids))
ok('a daily-limited key is asked only once', LIVE['calls'].count(KEYS[0]) == 1, LIVE['calls'].count(KEYS[0]))

# a key Google rejects mid-run
ids = add_songs(140, 4)
reset_live({KEYS[2]: lambda: P.GeminiError('auth', 'rejected')})
rc = P.run_gemini_stage(DB, ids=ids)
ok('a rejected key: the other keys finish the songs, exit 0', rc == 0 and all(P.track_status(DB, i) == 'completed' for i in ids), rc)

# every key used up: the songs stay PENDING (not failed), exit 0
ids = add_songs(150, 4)
reset_live({k: daily for k in KEYS[:3]})
rc = P.run_gemini_stage(DB, ids=ids)
ok('every key used up: exit 0, the songs wait for later (pending - not completed, not failed)',
   rc == 0 and all(P.track_status(DB, i) == 'pending' for i in ids), (rc, [P.track_status(DB, i) for i in ids]))

# every key rejected: needs attention (exit 2)
ids = add_songs(160, 3)
reset_live({k: (lambda: P.GeminiError('auth', 'rejected')) for k in KEYS[:3]})
ok('every key rejected: exit 2', P.run_gemini_stage(DB, ids=ids) == 2)

# the spare key takes over when a worker's key dies (setting 1 = one worker)
P.save_settings({'parallel': 1})
ids = add_songs(170, 3)
reset_live({KEYS[0]: daily})
rc = P.run_gemini_stage(DB, ids=ids)
ok('one worker + spare keys: a dead key is replaced and every song completes', rc == 0 and all(P.track_status(DB, i) == 'completed' for i in ids)
   and LIVE['max'] == 1 and KEYS[1] in LIVE['calls'], (rc, LIVE['max'], set(LIVE['calls'])))
P.save_settings({'parallel': 5})

# a key Google rejects when the run starts is left out
P.gemini_status = three_keys(('ok', 'rejected', 'ok'))
ids = add_songs(180, 4)
reset_live()
P.run_gemini_stage(DB, ids=ids)
ok('a key rejected at the start is not used', KEYS[1] not in LIVE['calls'] and LIVE['max'] == 2 and all(P.track_status(DB, i) == 'completed' for i in ids), LIVE['max'])

# the progress lines the app reads stay plain
import io, contextlib
P.gemini_status = three_keys()
ids = add_songs(190, 3)
reset_live()
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    P.run_gemini_stage(DB, ids=ids)
lines = buf.getvalue().splitlines()
ok('PROGRESS lines are untagged and count up to the total', [l for l in lines if l.startswith('PROGRESS')][-1] == 'PROGRESS 3/3', [l for l in lines if 'PROGRESS' in l])
ok('log lines of parallel workers carry [A] [B] [C]', any(l.startswith('[A]') for l in lines) and any(l.startswith('[B]') for l in lines))

# put everything back for whatever runs after this
for n, v in _orig.items():
    setattr(P, n, v)
P._tl.key = None

print(f"\n{RESULTS['n'] - RESULTS['fail']}/{RESULTS['n']} passed")
shutil.rmtree(ROOT, ignore_errors=True)
sys.exit(1 if RESULTS['fail'] else 0)
