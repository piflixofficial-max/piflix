import os
import re
import secrets
import hashlib
import mimetypes
import glob
import threading
import time
import shutil
import json
import subprocess
import queue
import random
import socket
import unicodedata
from datetime import datetime, timedelta, timezone
# First-run setup (folders such as metadata/posters, config.json, missing packages, ffmpeg).
# Must run before Flask is imported - see Documentation/rules.md ("Bootstrap Safety").
import bootstrap
if not bootstrap.ensure():
    raise SystemExit(1)

from flask import (
    Flask, render_template, request, redirect, url_for, 
    session, jsonify, Response, send_file, abort, send_from_directory, flash
)
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import generate_password_hash, check_password_hash

import playlist_core
import downloader_core
import master_csv
import movie_core
import books_core
import jiosaavn_scanner
from sqlalchemy import text, select
from sqlalchemy.exc import IntegrityError

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
# One template: templates/index.html renders every page (home, register, admin, player, add_music, add_movie).
# Falls back to the app folder if you keep everything flat.
_TEMPLATE_DIR = os.path.join(BASE_DIR, 'templates')
app = Flask(__name__, template_folder=_TEMPLATE_DIR if os.path.isdir(_TEMPLATE_DIR) else BASE_DIR)
# Set PIFLIX_DEV=1 only while editing templates (auto-reload + no HTML caching). Leave it unset for normal use.
DEV_MODE = os.environ.get('PIFLIX_DEV') == '1'
app.config['TEMPLATES_AUTO_RELOAD'] = DEV_MODE
if not DEV_MODE:
    app.config['SEND_FILE_MAX_AGE_DEFAULT'] = 86400   # static files (tailwind.css) cached 1 day; URL carries ?v=mtime

# Set PIFLIX_BEHIND_PROXY=1 when PiFlix sits behind an HTTPS proxy (tailscale serve, Caddy, nginx). Needed for the
# installable-app (PWA) setup so the real client IP (rate limiting) and https scheme are seen correctly.
if os.environ.get('PIFLIX_BEHIND_PROXY') == '1':
    from werkzeug.middleware.proxy_fix import ProxyFix
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

try:                                   # optional: gzip for HTML/JSON (pip install flask-compress)
    from flask_compress import Compress
    Compress(app)
except ImportError:
    print('flask-compress not installed: responses will not be compressed')


def load_secret_key():
    """Random secret key, created once and kept in instance/secret.key (never hard-coded)."""
    env = os.environ.get('PIFLIX_SECRET_KEY')
    if env:
        return env
    os.makedirs(app.instance_path, exist_ok=True)
    path = os.path.join(app.instance_path, 'secret.key')
    if os.path.exists(path):
        with open(path, encoding='utf-8') as f:
            key = f.read().strip()
        if key:
            return key
    key = secrets.token_hex(32)
    with open(path, 'w', encoding='utf-8') as f:
        f.write(key)
    return key


app.config['SECRET_KEY'] = load_secret_key()
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
# "Keep me signed in": the login cookie lasts this many days and is renewed every time the person uses PiFlix.
app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(days=int(os.environ.get('PIFLIX_SESSION_DAYS', '30') or 30))
# Set PIFLIX_HTTPS=1 once PiFlix is served over HTTPS (reverse proxy / tunnel). The login cookie is then never sent over plain http.
app.config['SESSION_COOKIE_SECURE'] = os.environ.get('PIFLIX_HTTPS') == '1'
# Behind a reverse proxy / tunnel every request would look like it comes from the proxy, so the per-IP login limits
# would lock everybody out together. Set PIFLIX_PROXIES to the number of proxies in front of PiFlix (usually 1) so the
# real client IP is read from X-Forwarded-For. Leave it unset when PiFlix is reached directly: the header can be forged.
if os.environ.get('PIFLIX_PROXIES', '').isdigit() and int(os.environ['PIFLIX_PROXIES']) > 0:
    from werkzeug.middleware.proxy_fix import ProxyFix
    _n_proxies = int(os.environ['PIFLIX_PROXIES'])
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=_n_proxies, x_proto=_n_proxies)
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///piflix.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['SQLALCHEMY_ENGINE_OPTIONS'] = {'connect_args': {'timeout': 30}}

db = SQLAlchemy(app)

# SQLite WAL mode: writers no longer block readers (the stream route reads the DB on every request)
from sqlalchemy import event
with app.app_context():
    @event.listens_for(db.engine, 'connect')
    def _sqlite_pragmas(dbapi_conn, _record):
        c = dbapi_conn.cursor()
        c.execute('PRAGMA journal_mode=WAL')
        c.execute('PRAGMA synchronous=NORMAL')
        c.close()

# Built Tailwind CSS (static/tailwind.css). If the file is missing the page falls back to the Tailwind CDN.
_TAILWIND_FILE = os.path.join(BASE_DIR, 'static', 'tailwind.css')

@app.context_processor
def inject_tailwind():
    try:
        return {'tailwind_built': True, 'tailwind_v': int(os.path.getmtime(_TAILWIND_FILE))}
    except OSError:
        return {'tailwind_built': False, 'tailwind_v': 0}

# Low priority + "is anyone listening" helpers: keep ffmpeg/scans from starving the audio stream
NICE = ['nice', '-n', '19'] if (os.name != 'nt' and shutil.which('nice')) else []
last_stream = 0.0

def someone_listening(window=180):
    return (time.time() - last_stream) < window

# user_id -> {'item_id': int, 'ts': float}. Filled by /api/playback/save, which both players call about every 10 s
# while something is playing, so "seen in the last 45 s" means "playing right now". In memory only (resets on restart).
_now_playing = {}
NOW_PLAYING_WINDOW = 45

# short-lived caches so /api/items does not hit the disk for every item on every request
_CACHE_TTL = 3600   # cleared by repair_library() when files change
_exists_cache = {}
_poster_url_cache = {}

def exists_cached(path):
    if not path:
        return False
    now = time.time()
    hit = _exists_cache.get(path)
    if hit and now - hit[0] < _CACHE_TTL:
        return hit[1]
    val = os.path.exists(path)
    _exists_cache[path] = (now, val)
    return val

_poster_file_cache = {}   # item_id -> (time, file path): poster requests then need no database lookup
_auth_cache = {}          # (user_id, pw stamp) -> time the account was last confirmed approved

def clear_item_caches():
    _exists_cache.clear()
    _poster_url_cache.clear()
    _poster_file_cache.clear()


@app.after_request
def no_cache_html(resp):
    """Always revalidate HTML so template/motion/theme edits show up immediately.
    Streams, posters and API JSON keep their own caching rules."""
    if DEV_MODE and resp.mimetype == 'text/html':
        resp.headers['Cache-Control'] = 'no-cache'
    return resp

@app.after_request
def etag_for_lists(resp):
    """Library lists are asked for again and again (every tab switch). With an ETag the phone gets a tiny 304 reply
    when nothing changed instead of the whole list."""
    try:
        if (request.method == 'GET' and resp.status_code == 200 and resp.mimetype == 'application/json'
                and not resp.direct_passthrough
                and request.path.startswith(('/api/items', '/api/dashboard', '/api/playlists', '/api/smart'))):
            resp.headers['Cache-Control'] = 'private, no-cache'
            resp.add_etag()
            resp.make_conditional(request)
    except Exception:
        pass
    return resp

AUDIO_EXTENSIONS = ('.mp3', '.flac', '.m4a', '.wav', '.aac', '.ogg', '.wma')
VIDEO_EXTENSIONS = ('.mp4', '.mkv', '.avi', '.mov', '.webm')

# --------------------------------------------------------------------------
# Background Transcoder Queue & Thread (Optimized for Raspberry Pi)
# --------------------------------------------------------------------------
transcode_queue = queue.Queue()

def transcoder_loop():
    while True:
        item_id = transcode_queue.get()
        with app.app_context():
            item = db.session.get(MediaItem, item_id)
            if item and os.path.exists(item.file_path):
                out_path = item.file_path.rsplit('.', 1)[0] + "_optimized.mp4"
                try:
                    print(f"[Transcoder] Starting background optimization for: {item.title}")
                    cmd = NICE + [
                        'ffmpeg', '-y', '-i', item.file_path, '-threads', '2',
                        '-c:v', 'libx264', '-preset', 'ultrafast', '-crf', '28',
                        '-c:a', 'aac', '-b:a', '128k',
                        out_path
                    ]
                    subprocess.run(cmd, check=True)
                    item.optimized_path = out_path
                    db.session.commit()
                    print(f"[Transcoder] Finished optimization: {out_path}")
                except Exception as e:
                    print(f"[Transcoder Error] Failed to process {item.file_path}: {e}")
        transcode_queue.task_done()

threading.Thread(target=transcoder_loop, daemon=True).start()
# --------------------------------------------------------------------------


class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    password_hash = db.Column(db.String(200), nullable=False)
    role = db.Column(db.String(20), default='user')
    status = db.Column(db.String(20), default='pending')
    ui_mode = db.Column(db.String(10), nullable=True)          # 'video' | 'audio' | 'books' | 'all' (None = never chose yet)
    enabled_modes = db.Column(db.String(40), nullable=True)    # comma list of the modes this user wants in their switcher

class Library(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    path = db.Column(db.String(300), nullable=False)
    lib_type = db.Column(db.String(20), nullable=False)

class MediaItem(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(200), nullable=False)
    file_path = db.Column(db.String(500), unique=True, nullable=False)
    library_id = db.Column(db.Integer, db.ForeignKey('library.id'), nullable=False)
    media_type = db.Column(db.String(20), nullable=False)
    artist = db.Column(db.String(150), default='Unknown Artist')
    album = db.Column(db.String(150), default='Unknown Album')
    play_count = db.Column(db.Integer, default=0)
    last_played = db.Column(db.DateTime, nullable=True)
    # movie metadata
    year = db.Column(db.Integer, nullable=True)
    overview = db.Column(db.Text, nullable=True)
    poster_path = db.Column(db.String(500), nullable=True)
    tmdb_id = db.Column(db.Integer, nullable=True)
    meta_tried = db.Column(db.Boolean, default=False)
    optimized_path = db.Column(db.String(500), nullable=True)
    # automix metadata
    bpm = db.Column(db.Float, nullable=True)
    musical_key = db.Column(db.String(4), nullable=True)
    intro_end = db.Column(db.Float, nullable=True)
    outro_start = db.Column(db.Float, nullable=True)
    analyzed = db.Column(db.Boolean, default=False)
    duration = db.Column(db.Float, nullable=True)
    # vibe queue: genre tag read from the file (None = not read yet, '' = file has none); language comes from the JioSaavn cache
    genre = db.Column(db.String(200), nullable=True)
    language = db.Column(db.String(40), nullable=True)
    # volume normalization: integrated loudness (LUFS) and peak (dBFS) measured with ffmpeg's EBU R128 filter
    loudness = db.Column(db.Float, nullable=True)
    peak_db = db.Column(db.Float, nullable=True)
    # web series metadata
    is_series = db.Column(db.Boolean, default=False)
    show_title = db.Column(db.String(255), nullable=True)
    season_num = db.Column(db.Integer, nullable=True)
    episode_num = db.Column(db.Integer, nullable=True)

class PlaybackState(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    track_id = db.Column(db.Integer, db.ForeignKey('media_item.id'), nullable=False)
    position_seconds = db.Column(db.Float, default=0.0)
    duration_seconds = db.Column(db.Float, default=0.0)
    watched = db.Column(db.Boolean, default=False)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

class Favorite(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    track_id = db.Column(db.Integer, db.ForeignKey('media_item.id'), nullable=False)

def _utcnow():
    """Naive UTC 'now' (SQLite stores naive datetimes; everything in PiFlix is UTC)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)

class Book(db.Model):
    """A PDF in the books folder. Created/removed by scan_books(); reading progress is per user in BookProgress."""
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(300), nullable=False)
    author = db.Column(db.String(200), default='')
    file_path = db.Column(db.String(500), unique=True, nullable=False)
    pages = db.Column(db.Integer, nullable=True)
    size_bytes = db.Column(db.Integer, default=0)
    cover_path = db.Column(db.String(500), nullable=True)
    added_at = db.Column(db.DateTime, default=datetime.utcnow)

class BookProgress(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    book_id = db.Column(db.Integer, db.ForeignKey('book.id'), nullable=False)
    page = db.Column(db.Integer, default=1)
    pages = db.Column(db.Integer, nullable=True)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    __table_args__ = (db.UniqueConstraint('user_id', 'book_id', name='uq_book_progress'),)

class PasswordReset(db.Model):
    """A 'forgot password' request. pending -> approved (by admin) -> used, or rejected.
    Only a hash of the secret token is stored; the raw token lives in the requesting browser's session."""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    token_hash = db.Column(db.String(64), nullable=False)
    status = db.Column(db.String(20), default='pending')
    created_at = db.Column(db.DateTime, default=_utcnow)
    decided_at = db.Column(db.DateTime)

class PlayEvent(db.Model):
    """One row per real listen, per user. play_count/last_played on MediaItem stay global; smart playlists use this."""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    track_id = db.Column(db.Integer, db.ForeignKey('media_item.id'), nullable=False)
    played_at = db.Column(db.DateTime, nullable=False, default=_utcnow)
    __table_args__ = (db.Index('ix_play_event_user_track', 'user_id', 'track_id'),
                      db.Index('ix_play_event_user_time', 'user_id', 'played_at'))

class DailyMix(db.Model):
    """The Daily Mix is built once per user per day and stored, so it does not reshuffle while you listen or like songs."""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    day = db.Column(db.String(10), nullable=False)          # YYYY-MM-DD in the Pi's local time
    track_ids = db.Column(db.Text, nullable=False)          # JSON list of MediaItem ids, in play order
    __table_args__ = (db.UniqueConstraint('user_id', 'day', name='uq_daily_mix_user_day'),)

class Playlist(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    name = db.Column(db.String(200), nullable=False)
    source_url = db.Column(db.String(500))

class PlaylistItem(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    playlist_id = db.Column(db.Integer, db.ForeignKey('playlist.id'), nullable=False)
    track_id = db.Column(db.Integer, db.ForeignKey('media_item.id'), nullable=False)
    position = db.Column(db.Integer, nullable=False)

def _pw_stamp(user):
    """Fingerprint of the current password: changing the password signs the account out everywhere."""
    return hashlib.sha256((user.password_hash or '').encode('utf-8')).hexdigest()[:16]

# --- Android app login: a signed token the app sends as "Authorization: Bearer <token>" ---------------
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

APP_TOKEN_DAYS = int(os.environ.get('PIFLIX_APP_TOKEN_DAYS', '90') or 90)

def _app_serializer():
    return URLSafeTimedSerializer(app.config['SECRET_KEY'], salt='piflix-app-token')

def make_app_token(user):
    return _app_serializer().dumps({'u': user.id, 'pw': _pw_stamp(user)})

def _bearer_token():
    auth = request.headers.get('Authorization') or ''
    return auth[7:].strip() if auth.lower().startswith('bearer ') else ''

def _bearer_user():
    """The user named by a valid app token, or None. Changing the password signs the app out too."""
    token = _bearer_token()
    if not token:
        return None
    try:
        data = _app_serializer().loads(token, max_age=APP_TOKEN_DAYS * 86400)
    except (BadSignature, SignatureExpired):
        return None
    user = db.session.get(User, data.get('u'))
    if user and data.get('pw') == _pw_stamp(user):
        return user
    return None

def get_current_user():
    uid = session.get('user_id')
    user = db.session.get(User, uid) if uid else None
    if user and session.get('pw') != _pw_stamp(user):
        return None
    return user or _bearer_user()

def approved_user():
    user = get_current_user()
    return user if user and user.status == 'approved' else None


# --------------------------------------------------------------------------
# Modes: each user picks what PiFlix shows (Movies / Music / Ebooks / everything)
# --------------------------------------------------------------------------
PF_MODES = ('video', 'audio', 'books')

def user_modes(user):
    """(enabled modes, current mode) for a user. current mode is None until they pick one for the first time."""
    enabled = list(PF_MODES)      # the "Modes I use" screen is gone, so every mode is available
    mode = user.ui_mode if user and user.ui_mode in PF_MODES + ('all',) else None
    if mode in PF_MODES and mode not in enabled:
        mode = 'all'
    return enabled, mode

@app.context_processor
def inject_modes():
    user = get_current_user()
    if not user or user.status != 'approved':
        return {'pf_enabled': list(PF_MODES), 'pf_mode': 'all', 'pf_first_run': False}
    enabled, mode = user_modes(user)
    return {'pf_enabled': enabled, 'pf_mode': mode or 'all', 'pf_first_run': False}


# --------------------------------------------------------------------------
# Security: CSRF protection + rate limiting
# --------------------------------------------------------------------------
def get_csrf_token():
    token = session.get('_csrf')
    if not token:
        token = secrets.token_urlsafe(32)
        session['_csrf'] = token
    return token

@app.context_processor
def inject_csrf_token():
    return {'csrf_token': get_csrf_token()}

@app.before_request
def csrf_protect():
    """Every POST/PUT/PATCH/DELETE must carry the session's CSRF token: the X-CSRF-Token header (fetch calls; index.html
    adds it automatically) or a csrf_token form / JSON field (HTML forms and navigator.sendBeacon)."""
    if request.method in ('GET', 'HEAD', 'OPTIONS'):
        return None
    if request.path == '/api/app/login' or _bearer_user():
        return None          # the Android app: no cookie session, so there is nothing for CSRF to protect
    sent = request.headers.get('X-CSRF-Token') or request.form.get('csrf_token')
    if not sent:
        body = request.get_json(silent=True)
        if isinstance(body, dict):
            sent = body.get('csrf_token')
    expected = session.get('_csrf')
    if expected and sent and secrets.compare_digest(str(sent).encode('utf-8'), expected.encode('utf-8')):
        return None
    if request.path.startswith('/api/'):
        return jsonify({'success': False, 'error': 'Security check failed - reload the page and try again.'}), 400
    return 'Security check failed (CSRF). Reload the page and try again.', 400


class RateLimiter:
    """Sliding-window counter kept in memory. PiFlix runs as one waitress process, so that is enough;
    the counters start from zero again when PiFlix restarts."""
    def __init__(self):
        self._lock = threading.Lock()
        self._hits = {}

    def _recent(self, key, window, now):
        recent = [t for t in self._hits.get(key, ()) if now - t < window]
        if recent:
            self._hits[key] = recent
        else:
            self._hits.pop(key, None)
        return recent

    def wait_time(self, key, limit, window):
        """Seconds until `key` may try again (0 = allowed now). Records nothing."""
        now = time.time()
        with self._lock:
            recent = self._recent(key, window, now)
            if len(recent) < limit:
                return 0
            return int(window - (now - recent[len(recent) - limit])) + 1

    def hit(self, key, window):
        now = time.time()
        with self._lock:
            self._recent(key, window, now)
            self._hits.setdefault(key, []).append(now)
            if len(self._hits) > 5000:          # memory guard against floods of random usernames
                cutoff = now - 3600
                for k in [k for k, v in self._hits.items() if not v or v[-1] < cutoff]:
                    del self._hits[k]

    def reset(self, key):
        with self._lock:
            self._hits.pop(key, None)

limiter = RateLimiter()
LOGIN_WINDOW = 15 * 60
LOGIN_MAX_PER_USER_IP = 5      # failed logins for one username from one IP address
LOGIN_MAX_PER_IP = 20          # failed logins from one IP address, whatever the username
REGISTER_WINDOW = 60 * 60
REGISTER_MAX_PER_IP = 5        # sign-up attempts per IP per hour
_DUMMY_HASH = generate_password_hash(secrets.token_hex(8))   # lets unknown usernames cost the same time as known ones

def client_ip():
    return request.remote_addr or 'unknown'

def _minutes(seconds):
    return max(1, round(seconds / 60))

@app.route('/')
def index():
    user = get_current_user()
    if not user or user.status != 'approved':
        return render_template('index.html', page='home', current_user=user)
    # /?mode=audio (app-icon shortcuts) switches the user's mode; Ebooks mode lives on its own page
    # every sign-in starts in Everything mode; switching afterwards sticks until the next one
    if not session.get('pf_started'):
        session['pf_started'] = True
        if user.ui_mode != 'all':
            user.ui_mode = 'all'
            db.session.commit()
    enabled, cur = user_modes(user)
    wanted = request.args.get('mode')
    if wanted and (wanted == 'all' or wanted in enabled) and wanted != user.ui_mode:
        user.ui_mode = wanted
        db.session.commit()
        cur = wanted
    if cur == 'books' and not request.args.get('stay'):
        return redirect(url_for('books_page'))
    return render_template('index.html', page='home', current_user=user)


# --------------------------------------------------------------------------
# PWA (installable app): service worker + manifest
# The service worker must be served from the site root so it controls every page.
# These two routes are public (no login) because Chrome fetches them before sign-in.
# --------------------------------------------------------------------------
@app.route('/sw.js')
def pwa_service_worker():
    resp = send_from_directory(app.static_folder, 'sw.js', mimetype='application/javascript')
    resp.headers['Cache-Control'] = 'no-cache'
    resp.headers['Service-Worker-Allowed'] = '/'
    return resp

@app.route('/manifest.webmanifest')
def pwa_manifest():
    resp = send_from_directory(app.static_folder, 'manifest.webmanifest', mimetype='application/manifest+json')
    resp.headers['Cache-Control'] = 'no-cache'
    return resp


# --------------------------------------------------------------------------
# Poster Generation URL Helpers
# --------------------------------------------------------------------------
# Cover thumbnails: the phone asks for /api/poster/<id>?w=360 and gets a small JPEG that the server made once and keeps,
# instead of downloading and shrinking the full-size picture every time. Made one or two at a time so the Pi is not swamped.
THUMB_DIR = os.path.join(app.instance_path, 'thumbs')
THUMB_BUCKETS = (160, 240, 360, 480, 640)       # only these widths exist, so the cache stays small
_thumb_sem = threading.Semaphore(2)

def thumb_for(path, want):
    """Path of a cached JPEG of `path` that is at most `want` px wide (rounded up to a bucket). Falls back to the original
    file when it is already small, Pillow is missing, or anything goes wrong."""
    try:
        from PIL import Image
        w = next((b for b in THUMB_BUCKETS if b >= want), THUMB_BUCKETS[-1])
        st = os.stat(path)
        key = hashlib.sha1(f'{path}|{st.st_mtime_ns}|{st.st_size}|{w}'.encode('utf-8')).hexdigest()
        out = os.path.join(THUMB_DIR, key + '.jpg')
        if os.path.isfile(out):
            return out
        os.makedirs(THUMB_DIR, exist_ok=True)
        with _thumb_sem:
            if os.path.isfile(out):
                return out
            with Image.open(path) as im:
                if im.width <= w:
                    return path
                try:
                    im.draft('RGB', (w, w * 3))          # JPEG: decode at a reduced size (much faster on a Pi)
                except Exception:
                    pass
                im = im.convert('RGB')
                im.thumbnail((w, w * 3), Image.Resampling.LANCZOS)
                tmp = out + '.tmp'
                im.save(tmp, 'JPEG', quality=80, optimize=True, progressive=True)
                os.replace(tmp, out)
        return out
    except Exception:
        return path

def _thumb_width():
    w = request.args.get('w', type=int)
    return w if w and 0 < w <= 2000 else None

@app.route('/api/posters/<filename>')
def serve_poster_direct(filename):
    w = _thumb_width()
    if w:
        full = os.path.join(movie_core.POSTER_DIR, os.path.basename(filename))
        if os.path.isfile(full):
            return send_file(thumb_for(full, w), mimetype='image/jpeg', max_age=7 * 86400)
    return send_from_directory(movie_core.POSTER_DIR, filename)

def generate_poster_url(item):
    now = time.time()
    hit = _poster_url_cache.get(item.id)
    if hit and now - hit[0] < _CACHE_TTL:
        return hit[1]
    url = f'/api/poster/{item.id}' if resolve_poster(item) else None
    _poster_url_cache[item.id] = (now, url)
    return url
# --------------------------------------------------------------------------


@app.route('/api/dashboard/resume')
def dashboard_resume():
    user = approved_user()
    if not user: return jsonify({'has_resume': False})
    state = track = None
    for st in PlaybackState.query.filter_by(user_id=user.id).order_by(PlaybackState.updated_at.desc()).limit(25).all():
        t = db.session.get(MediaItem, st.track_id)
        if not t: continue
        # a finished movie/episode is not "suspended": those show up in Continue Watching instead
        if t.media_type != 'audio' and not _in_progress(st.position_seconds, st.duration_seconds): continue
        state, track = st, t
        break
    if not state: return jsonify({'has_resume': False})
    return jsonify({
        'has_resume': True,
        'media_type': track.media_type,
        'track_id': track.id,
        'title': track.title,
        'artist': track.artist,
        'position': state.position_seconds,
        'duration': state.duration_seconds,
        'poster': generate_poster_url(track)
    })

@app.route('/api/playback/save', methods=['POST'])
def save_playback():
    user = approved_user()
    if not user: return abort(403)
    data = request.get_json(silent=True) or {}
    try:
        track_id = int(data.get('track_id'))
        position = float(data.get('position') or 0)
        duration = float(data.get('duration') or 0)
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'track_id is required'}), 400
    if not db.session.get(MediaItem, track_id):
        return jsonify({'success': False, 'error': 'unknown track'}), 404
    state = PlaybackState.query.filter_by(user_id=user.id, track_id=track_id).first()
    if not state:
        state = PlaybackState(user_id=user.id, track_id=track_id)
        db.session.add(state)
    finished = bool(data.get('finished'))
    if finished:
        _now_playing.pop(user.id, None)
    else:
        _now_playing[user.id] = {'item_id': track_id, 'ts': time.time()}
    state.position_seconds = 0.0 if finished else position
    state.duration_seconds = duration
    if finished or (duration and position >= duration * 0.95):
        state.watched = True
    db.session.commit()
    return jsonify({'success': True})


def _in_progress(pos, dur):
    """Started (10 s+) but not finished (last 5 % / 30 s count as finished)."""
    return bool(pos and dur and pos >= 10 and pos < dur * 0.95 and dur - pos >= 30)


def series_episode_list(show_title):
    return MediaItem.query.filter_by(media_type='video', is_series=True, show_title=show_title)\
        .order_by(db.func.coalesce(MediaItem.season_num, 999).asc(),
                  db.func.coalesce(MediaItem.episode_num, 999).asc(),
                  MediaItem.title.asc()).all()


@app.route('/api/playback/mark', methods=['POST'])
def mark_watched():
    user = approved_user()
    if not user: return abort(403)
    data = request.get_json(silent=True) or {}
    try:
        track_id = int(data.get('track_id'))
    except (TypeError, ValueError):
        return jsonify({'success': False}), 400
    if not db.session.get(MediaItem, track_id):
        return jsonify({'success': False}), 404
    state = PlaybackState.query.filter_by(user_id=user.id, track_id=track_id).first()
    if not state:
        state = PlaybackState(user_id=user.id, track_id=track_id, duration_seconds=0.0)
        db.session.add(state)
    state.watched = bool(data.get('watched'))
    state.position_seconds = 0.0
    db.session.commit()
    return jsonify({'success': True, 'watched': state.watched})


@app.route('/api/playback/mark_season', methods=['POST'])
def mark_season():
    """Mark every episode of one season (or the whole show when season is omitted) watched/unwatched for this user."""
    user = approved_user()
    if not user: return abort(403)
    data = request.get_json(silent=True) or {}
    show = (data.get('show') or '').strip()
    if not show:
        return jsonify({'success': False}), 400
    season = data.get('season')
    try:
        season = int(season) if season not in (None, '') else None
    except (TypeError, ValueError):
        return jsonify({'success': False}), 400
    watched = bool(data.get('watched'))
    episodes = [e for e in series_episode_list(show) if season is None or (e.season_num or 1) == season]
    if not episodes:
        return jsonify({'success': False, 'error': 'No episodes found'}), 404
    ids = [e.id for e in episodes]
    states = {s.track_id: s for s in PlaybackState.query.filter(
        PlaybackState.user_id == user.id, PlaybackState.track_id.in_(ids)).all()}
    for eid in ids:
        st = states.get(eid)
        if not st:
            st = PlaybackState(user_id=user.id, track_id=eid, duration_seconds=0.0)
            db.session.add(st)
        st.watched = watched
        st.position_seconds = 0.0
    db.session.commit()
    return jsonify({'success': True, 'count': len(ids), 'watched': watched})


@app.route('/api/stats')
def listening_stats():
    """Per-user listening stats built from PlayEvent. ?period=month|year|all (default month)."""
    user = approved_user()
    if not user: return abort(403)
    period = request.args.get('period', 'month')
    now = _utcnow()
    since = {'month': now - timedelta(days=30), 'year': now - timedelta(days=365)}.get(period)
    if period not in ('month', 'year', 'all'):
        period = 'month'

    def base(*cols):
        q = db.session.query(*cols).select_from(PlayEvent).join(MediaItem, MediaItem.id == PlayEvent.track_id)\
            .filter(PlayEvent.user_id == user.id, MediaItem.media_type == 'audio')
        return q.filter(PlayEvent.played_at >= since) if since else q

    cnt = db.func.count(PlayEvent.id)
    total = base(cnt).scalar() or 0
    songs = base(MediaItem.id, MediaItem.title, MediaItem.artist, cnt)\
        .group_by(MediaItem.id).order_by(cnt.desc(), MediaItem.title.asc()).limit(10).all()
    artists = base(MediaItem.artist, cnt, db.func.count(MediaItem.id.distinct()))\
        .group_by(MediaItem.artist).order_by(cnt.desc(), MediaItem.artist.asc()).limit(10).all()
    unique = base(db.func.count(PlayEvent.track_id.distinct())).scalar() or 0
    # minutes listened = sum of duration of each play (duration may be unknown for some tracks)
    secs = base(db.func.coalesce(db.func.sum(MediaItem.duration), 0)).scalar() or 0
    return jsonify({
        'period': period,
        'total_plays': total,
        'unique_songs': unique,
        'minutes': int(round(secs / 60)),
        'songs': [{'id': r[0], 'title': r[1], 'artist': r[2], 'plays': r[3]} for r in songs],
        'artists': [{'artist': r[0], 'plays': r[1], 'songs': r[2]} for r in artists],
    })


@app.route('/api/dashboard/continue')
def dashboard_continue():
    """Unfinished movies/episodes, plus the next episode of series whose latest episode was finished."""
    user = approved_user()
    if not user: return jsonify([])
    rows = (db.session.query(PlaybackState, MediaItem)
            .join(MediaItem, MediaItem.id == PlaybackState.track_id)
            .filter(PlaybackState.user_id == user.id, MediaItem.media_type == 'video')
            .order_by(PlaybackState.updated_at.desc()).limit(300).all())
    out, seen = [], set()
    for st, it in rows:
        series = bool(getattr(it, 'is_series', False) and it.show_title)
        key = ('s', it.show_title) if series else ('m', it.id)
        if key in seen: continue
        seen.add(key)
        pos, dur = st.position_seconds or 0, st.duration_seconds or 0
        if _in_progress(pos, dur):
            target, p, d, is_next = it, pos, dur, False
        elif series and (st.watched or (dur and (pos >= dur * 0.95 or dur - pos < 30))):
            eps = series_episode_list(it.show_title)
            ids = [e.id for e in eps]
            if it.id not in ids or ids.index(it.id) + 1 >= len(eps): continue
            target, p, d, is_next = eps[ids.index(it.id) + 1], 0, 0, True
        else:
            continue
        label = ('S%02d E%02d' % (target.season_num or 1, target.episode_num or 0)) if series else ''
        out.append({
            'id': target.id,
            'title': it.show_title if series else target.title,
            'label': label,
            'is_next': is_next,
            'left': int(d - p) if d else 0,
            'pct': round(p / d * 100, 1) if d else 0,
            'poster': generate_poster_url(target) or generate_poster_url(it),
            'is_available': exists_cached(target.file_path),
        })
        if len(out) >= 12: break
    return jsonify(out)


# --------------------------------------------------------------------------
# Web Series File & Directory Parser
# --------------------------------------------------------------------------
def parse_series_info(file_path, lib_root=""):
    filename = os.path.basename(file_path)
    filename_no_ext = os.path.splitext(filename)[0]
    
    # Pattern 1: S01E02, S1E2, 1x02, S01.E02, S01_E02
    match = re.search(r'^(.*?)[._\s\-]+[Ss](\d{1,2})[._\s\-]*[Ee](\d{1,3})|^(.*?)[._\s\-]+(\d{1,2})x(\d{1,3})', filename_no_ext, re.I)
    if match:
        show_name = match.group(1) or match.group(4)
        season = int(match.group(2) or match.group(5))
        episode = int(match.group(3) or match.group(6))
        clean_show = re.sub(r'[_.]+', ' ', show_name).strip().title()
        return {'is_series': True, 'show_title': clean_show, 'season_num': season, 'episode_num': episode}
        
    # Pattern 2: Ep 01, Episode 01, E01 (Defaults Season to 1)
    match_ep = re.search(r'^(.*?)[._\s\-]+(?:Ep|Episode|E)[._\s\-]*(\d{1,3})', filename_no_ext, re.I)
    if match_ep:
        show_name = match_ep.group(1)
        episode = int(match_ep.group(2))
        clean_show = re.sub(r'[_.]+', ' ', show_name).strip().title()
        return {'is_series': True, 'show_title': clean_show, 'season_num': 1, 'episode_num': episode}

    # Pattern 3: Folder inspection fallback (/Show Name/Season 1/01.mkv)
    rel_path = os.path.relpath(file_path, lib_root) if lib_root else file_path
    parts = rel_path.split(os.sep)
    if len(parts) >= 2:
        season_match = 1
        show_dir = None
        for idx, part in enumerate(parts[:-1]):
            s_m = re.search(r'\b(?:Season|Series|S)\s*(\d{1,2})\b', part, re.I)
            if s_m:
                season_match = int(s_m.group(1))
                show_dir = parts[idx - 1] if idx > 0 else parts[0]
                break
        
        ep_m = re.search(r'\b(?:Ep|Episode|E)[._\s\-]*(\d{1,3})\b', filename_no_ext, re.I) or re.search(r'(?:^|[._\s\-])(\d{1,3})(?:[._\s\-]|Path|$)', filename_no_ext)
        if ep_m:
            ep_num = int(ep_m.group(1))
            show_name = show_dir or parts[0]
            clean_show = re.sub(r'[_.]+', ' ', show_name).strip().title()
            return {'is_series': True, 'show_title': clean_show, 'season_num': season_match, 'episode_num': ep_num}

    return {'is_series': False, 'show_title': None, 'season_num': None, 'episode_num': None}


# --------------------------------------------------------------------------
# API Items with Grouping & Episode Routing
# --------------------------------------------------------------------------
@app.route('/api/items')
def api_items():
    user = get_current_user()
    if not user or user.status != 'approved': return abort(403)
    
    tab = request.args.get('tab', 'all')
    sort_by = request.args.get('sort', 'added')
    year_filter = request.args.get('year', type=int)
    search_query = (request.args.get('q') or '').strip()
    limit = request.args.get('limit', type=int)
    if limit is not None:
        limit = max(1, min(limit, 2000))

    query = MediaItem.query

    if tab == 'audio':
        query = query.filter_by(media_type='audio')
    elif tab == 'video':
        query = query.filter_by(media_type='video')
    elif tab == 'favorites':
        fav_ids = [f.track_id for f in Favorite.query.filter_by(user_id=user.id).all()]
        query = query.filter(MediaItem.id.in_(fav_ids)) if fav_ids else query.filter(MediaItem.id == -1)
    elif tab == 'recent':
        query = query.order_by(MediaItem.id.desc())
    elif tab == 'heavy':
        query = query.order_by(MediaItem.play_count.desc())

    if search_query:
        like_q = f"%{search_query}%"
        query = query.filter(
            db.or_(
                MediaItem.title.ilike(like_q),
                MediaItem.artist.ilike(like_q),
                MediaItem.album.ilike(like_q),
                MediaItem.show_title.ilike(like_q)
            )
        )

    if year_filter:
        query = query.filter(MediaItem.year == year_filter)

    if sort_by == 'year':
        query = query.order_by(MediaItem.year.desc().nullslast())
    elif sort_by == 'artist':
        query = query.order_by(MediaItem.artist.asc())
    elif sort_by == 'plays':
        query = query.order_by(MediaItem.play_count.desc())
    elif sort_by == 'title':
        query = query.order_by(MediaItem.title.asc())
    else:
        query = query.order_by(MediaItem.id.desc())

    if limit and tab != 'video':
        items = query.limit(limit).all()
    else:
        items = query.all()

    if tab == 'video':
        result = []
        seen_shows = {}
        series_counts = {}
        for x in items:
            if getattr(x, 'is_series', False) and x.show_title:
                series_counts[x.show_title] = series_counts.get(x.show_title, 0) + 1
        for i in items:
            if limit and len(result) >= limit:
                break
            if getattr(i, 'is_series', False) and i.show_title:
                if i.show_title not in seen_shows:
                    ep_count = series_counts.get(i.show_title, 0)
                    item_dict = {
                        'id': i.id,
                        'title': i.show_title,
                        'media_type': i.media_type,
                        'artist': 'WEB SERIES',
                        'album': i.show_title,
                        'is_available': exists_cached(i.file_path),
                        'year': f"Series • {ep_count} Ep",
                        'overview': i.overview or f"Web series: {i.show_title} ({ep_count} episodes available).",
                        'optimized_path': i.optimized_path,
                        'play_count': i.play_count,
                        'poster': generate_poster_url(i),
                        'is_series': True,
                        'show_title': i.show_title
                    }
                    seen_shows[i.show_title] = item_dict
                    result.append(item_dict)
            else:
                result.append({
                    'id': i.id, 'title': i.title, 'media_type': i.media_type, 'artist': i.artist, 'album': i.album, 
                    'is_available': exists_cached(i.file_path), 'year': i.year, 'overview': i.overview, 
                    'optimized_path': i.optimized_path, 'play_count': i.play_count,
                    'poster': generate_poster_url(i),
                    'is_series': False,
                    'show_title': None
                })
        return jsonify(result)

    return jsonify([{
        'id': i.id, 'title': i.title, 'media_type': i.media_type, 'artist': i.artist, 'album': i.album, 
        'is_available': exists_cached(i.file_path), 'year': i.year, 'overview': i.overview, 
        'optimized_path': i.optimized_path, 'play_count': i.play_count,
        'poster': generate_poster_url(i),
        'loudness': i.loudness, 'peak_db': i.peak_db, 'bpm': i.bpm, 'musical_key': i.musical_key,
        'intro_end': i.intro_end, 'outro_start': i.outro_start, 'analyzed': i.analyzed,
        'duration': i.duration,
        'is_series': getattr(i, 'is_series', False),
        'show_title': getattr(i, 'show_title', None)
    } for i in items])

@app.route('/api/series/<path:show_name>')
def get_series_episodes(show_name):
    user = get_current_user()
    if not user or user.status != 'approved': return abort(403)

    episodes = series_episode_list(show_name)
    ids = [e.id for e in episodes]
    states = {}
    if ids:
        states = {s.track_id: s for s in PlaybackState.query.filter(
            PlaybackState.user_id == user.id, PlaybackState.track_id.in_(ids)).all()}

    up_next = ids[0] if ids and not states else None
    if states:
        latest = max(states.values(), key=lambda s: s.updated_at or datetime.min)
        pos, dur = latest.position_seconds or 0, latest.duration_seconds or 0
        finished = latest.watched or (dur and (pos >= dur * 0.95 or dur - pos < 30))
        if finished:
            k = ids.index(latest.track_id)
            up_next = ids[k + 1] if k + 1 < len(ids) else None
        else:
            up_next = latest.track_id

    result = []
    for e in episodes:
        s = states.get(e.id)
        pos, dur = (s.position_seconds or 0, s.duration_seconds or 0) if s else (0, 0)
        result.append({
            'id': e.id,
            'title': e.title,
            'show_title': e.show_title,
            'season_num': e.season_num or 1,
            'episode_num': e.episode_num or 0,
            'file_path': e.file_path,
            'is_available': exists_cached(e.file_path),
            'poster': generate_poster_url(e),
            'watched': bool(s and s.watched),
            'pct': round(pos / dur * 100, 1) if _in_progress(pos, dur) else 0,
            'is_next': e.id == up_next,
        })
    return jsonify(result)

# --------------------------------------------------------------------------
# Lyrics for the HUD. Order: the lyrics Gemini saved (metadata/lyrics + wiki_data.json) -> the LRCLIB download (lyrics_lrclib/, a raw draft shown only until
# Gemini has checked the song) -> .lrc/.txt next to the audio file -> lyrics embedded in the file -> the lyrics file the
# metadata scan saved (metadata/lyrics/, only while lyrics_core.ONLINE_LOOKUPS) -> otherwise Gemini makes them (/api/lyrics queues the song).
# --------------------------------------------------------------------------
import urllib.error
import lyrics_core
import lyrics_lrclib
from lyrics_core import parse_lrc, lyrics_result as _lyrics_result, LRC_STAMP as _LRC_STAMP

LYRICS_DIR = os.path.join(app.instance_path, 'lyrics')
LYRICS_MISS_RETRY_SECS = 7 * 24 * 3600          # a live "not found" is retried after a week


def _read_text_file(path):
    for enc in ('utf-8-sig', 'utf-16', 'cp1252'):
        try:
            with open(path, 'r', encoding=enc) as f:
                return f.read()
        except (UnicodeError, OSError):
            continue
    return ''


def _lyrics_result(source, synced_text=None, plain_text=None):
    """Normalise whatever a source gave us into {'source', 'synced': bool, 'lines': [...]}."""
    if synced_text:
        lines = parse_lrc(synced_text)
        if lines:
            return {'source': source, 'synced': True, 'lines': lines}
    plain = (plain_text or synced_text or '').strip()
    if plain:
        # a plain text blob may still hold stray [mm:ss] stamps: strip them
        rows = [_LRC_STAMP.sub('', l).rstrip() for l in plain.splitlines()]
        return {'source': source, 'synced': False, 'lines': [{'t': None, 'text': l} for l in rows]}
    return None


def _lyrics_from_store(item):
    """LEGACY: instance/lyrics/<track id>.lrc, where an earlier version saved Gemini's lyrics (new ones go to metadata/lyrics)."""
    p = os.path.join(LYRICS_DIR, f'{item.id}.lrc')
    if os.path.isfile(p):
        return _lyrics_result('GEMINI', synced_text=_read_text_file(p))
    return None


def _lyrics_from_sidecar(path):
    base = os.path.splitext(path)[0]
    for ext in ('.lrc', '.LRC', '.txt', '.TXT'):
        p = base + ext
        if os.path.isfile(p):
            txt = _read_text_file(p)
            res = _lyrics_result('LOCAL_FILE', synced_text=txt if ext.lower() == '.lrc' else None,
                                 plain_text=txt if ext.lower() == '.txt' else None)
            if res:
                return res
    return None


def _sylt_to_lrc(frame):
    """ID3 SYLT (synchronized lyrics, in milliseconds) -> .lrc text; '' when it cannot be converted."""
    try:
        if getattr(frame, 'format', 2) != 2:
            return ''
        rows = [(str(t).strip(), int(ms)) for t, ms in frame.text]
    except Exception:
        return ''
    return '\n'.join('[%02d:%05.2f]%s' % (ms // 60000, (ms % 60000) / 1000.0, t) for t, ms in rows if t)


def _lyrics_from_tags(path):
    """Lyrics embedded in the audio file (ID3 USLT + SYLT, MP4 ©lyr, Vorbis LYRICS). Needs nothing beyond tinytag; uses mutagen if present."""
    text = ''
    try:
        import mutagen
        mf = mutagen.File(path)
        if mf is not None and mf.tags is not None:
            found, sylt = [], ''
            for key in list(mf.tags.keys()):
                k = str(key)
                val = mf.tags[key]
                if k.upper().startswith('SYLT'):
                    sylt = sylt or _sylt_to_lrc(val)          # never show the raw (text, ms) pairs
                elif k.upper().startswith('USLT') or k.lower() in ('\xa9lyr', 'lyrics', 'unsyncedlyrics', 'unsynced lyrics'):
                    val = getattr(val, 'text', val)
                    if isinstance(val, (list, tuple)):
                        val = val[0] if val else ''
                    if val:
                        found.append(str(val))
            if sylt:
                found.append(sylt)
            text = next((t for t in found if _LRC_STAMP.search(t)), found[0] if found else '')
    except Exception:
        pass
    if not text:
        try:
            from tinytag import TinyTag
            tag = TinyTag.get(path)
            extra = (getattr(tag, 'other', None) if hasattr(tag, 'other') else getattr(tag, 'extra', None)) or {}   # tinytag 2.x renamed extra -> other
            for k in ('lyrics', 'unsyncedlyrics', 'unsynced lyrics', 'uslt'):
                v = extra.get(k)
                if isinstance(v, (list, tuple)):
                    v = v[0] if v else ''
                if v:
                    text = str(v)
                    break
        except Exception:
            pass
    if not text:
        return None
    return _lyrics_result('EMBEDDED_TAG', synced_text=text if _LRC_STAMP.search(text) else None, plain_text=text)


def _lyrics_from_scanner(item):
    """Lyrics file saved by the metadata scan for this song (matched by file name, like album art)."""
    base = os.path.splitext(os.path.basename(item.file_path or ''))[0]
    if not base:
        return None
    try:
        return jiosaavn_scanner.lyrics_for_file_base(base)
    except Exception as e:
        print('Saved lyrics not read:', e)
        return None


def get_lyrics_for(item, refresh=False):
    # local sources first and never cached here: a lyrics file that appears later (scan, or a .lrc you drop in) is used at once
    scan = _lyrics_from_scanner(item)                       # metadata/lyrics + wiki_data.json: found by itself, no rescan needed
    local = scan if scan and scan.get('source') == 'GEMINI' else None
    local = local or _lyrics_from_store(item)
    local = local or lyrics_lrclib.read(lyrics_lrclib.song_base(item.file_path))     # LRCLIB draft: used until Gemini's checked version exists
    if not local and item.file_path and os.path.isfile(item.file_path):
        local = _lyrics_from_sidecar(item.file_path) or _lyrics_from_tags(item.file_path)
    if not local and lyrics_core.ONLINE_LOOKUPS:            # the old LRCLIB / JioSaavn files of earlier scans only when the lookups are on again
        local = scan
    if local:
        local.update(found=True, error=False)
        return local
    if not lyrics_core.ONLINE_LOOKUPS:                      # no LRCLIB / JioSaavn: nothing is downloaded, Gemini makes the lyrics
        return {'source': None, 'synced': False, 'lines': [], 'found': False, 'error': False,
                'instrumental': lyrics_lrclib.is_instrumental(lyrics_lrclib.song_base(item.file_path))}

    os.makedirs(LYRICS_DIR, exist_ok=True)
    cache = os.path.join(LYRICS_DIR, f'{item.id}.json')
    if not refresh and os.path.isfile(cache):
        try:
            with open(cache, 'r', encoding='utf-8') as f:
                data = json.load(f)
            if data.get('found') or time.time() - data.get('checked', 0) < LYRICS_MISS_RETRY_SECS:
                data['error'] = False
                return data
        except Exception:
            pass
    res, network_error = None, False
    try:
        res = lyrics_core.fetch_lrclib(item.title or '', item.artist or '', item.album or '', item.duration)
    except Exception as e:
        network_error = True
        print('Lyrics lookup failed:', e)
    data = dict(res) if res else {'source': None, 'synced': False, 'lines': []}
    data['found'] = bool(res)
    data['checked'] = time.time()
    if not network_error:                    # offline / timeout: do not cache the miss, try again next time
        try:
            with open(cache, 'w', encoding='utf-8') as f:
                json.dump(data, f, ensure_ascii=False)
        except OSError as e:
            print('Lyrics cache not written:', e)
    data['error'] = network_error
    return data


@app.route('/api/lyrics/<int:track_id>')
def api_lyrics(track_id):
    if not approved_user(): return abort(403)
    item = db.session.get(MediaItem, track_id)
    if not item or item.media_type != 'audio': return abort(404)
    data = get_lyrics_for(item, refresh=request.args.get('refresh') == '1')
    generating = False
    if not data.get('found') and not data.get('instrumental') and not data.get('error'):
        generating = _lrclib_request(item)                  # no lyrics yet: LRCLIB is asked right now (background thread, the player asks again) ...
        generating = _lp_request_lyrics(track_id) or generating     # ... and Gemini is asked to make them (once per song)
    return jsonify({'id': track_id, 'found': data.get('found', False), 'generating': generating, 'synced': data.get('synced', False),
                    'instrumental': data.get('instrumental', False), 'source': data.get('source'),
                    'lines': data.get('lines', []), 'error': data.get('error', False)})


@app.route('/api/track/play/<int:track_id>', methods=['POST'])
def track_play(track_id):
    user = approved_user()
    if not user: return abort(403)
    item = db.session.get(MediaItem, track_id)
    if not item: return abort(404)
    item.play_count = (item.play_count or 0) + 1
    item.last_played = datetime.now(timezone.utc)
    db.session.commit()
    try:                                   # play history must never break playback
        db.session.add(PlayEvent(user_id=user.id, track_id=track_id))
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        print('Play history not saved:', e)
    return jsonify({'success': True})

@app.route('/api/favorites/check/<int:track_id>')
def check_favorite(track_id):
    user = approved_user()
    if not user: return jsonify({'is_favorite': False})
    fav = Favorite.query.filter_by(user_id=user.id, track_id=track_id).first()
    return jsonify({'is_favorite': fav is not None})

@app.route('/api/favorites/toggle/<int:track_id>', methods=['POST'])
def toggle_favorite(track_id):
    user = approved_user()
    if not user: return abort(403)
    fav = Favorite.query.filter_by(user_id=user.id, track_id=track_id).first()
    if fav:
        db.session.delete(fav)
        is_fav = False
    else:
        db.session.add(Favorite(user_id=user.id, track_id=track_id))
        is_fav = True
    db.session.commit()
    return jsonify({'is_favorite': is_fav})

@app.route('/register', methods=['GET', 'POST'])
def register():
    # Registration stays open: new sign-ups are 'pending' until an admin approves them in /admin.
    # Set PIFLIX_OPEN_REGISTRATION=0 for strict personal mode (closes after the first/admin account).
    if User.query.count() > 0 and os.environ.get('PIFLIX_OPEN_REGISTRATION', '1') == '0':
        if request.method == 'POST':
            return 'Registration is locked (personal node mode).', 403
        flash('Registration is closed for this server.')
        return redirect(url_for('index'))
    if request.method == 'POST':
        reg_key = f'register:{client_ip()}'
        wait = limiter.wait_time(reg_key, REGISTER_MAX_PER_IP, REGISTER_WINDOW)
        if wait:
            return f'Too many sign-up attempts. Try again in {_minutes(wait)} minute(s).', 429
        limiter.hit(reg_key, REGISTER_WINDOW)
        username = (request.form.get('username') or '').strip()
        password = request.form.get('password') or ''
        if not username or not password:
            return 'Username and password are required.', 400
        if User.query.filter_by(username=username).first():
            return 'That username is already taken.', 400
        first = User.query.count() == 0
        user = User(username=username, password_hash=generate_password_hash(password),
                    role='admin' if first else 'user', status='approved' if first else 'pending')
        db.session.add(user); db.session.commit()
        return redirect(url_for('index'))
    return render_template('index.html', page='register')

@app.route('/login', methods=['POST'])
def login():
    ip = client_ip()
    username = (request.form.get('username') or '').strip()
    pair_key = f'login:{ip}:{username.lower()}'
    ip_key = f'login-ip:{ip}'
    wait = max(limiter.wait_time(pair_key, LOGIN_MAX_PER_USER_IP, LOGIN_WINDOW),
               limiter.wait_time(ip_key, LOGIN_MAX_PER_IP, LOGIN_WINDOW))
    if wait:
        flash(f'Too many failed attempts. Try again in {_minutes(wait)} minute(s).')
        return redirect(url_for('index'))
    user = User.query.filter_by(username=username).first()
    password_ok = check_password_hash(user.password_hash if user else _DUMMY_HASH, request.form.get('password') or '')
    session.clear()
    if user and password_ok:
        limiter.reset(pair_key)
        session['user_id'] = user.id
        session['pw'] = _pw_stamp(user)
        session.permanent = bool(request.form.get('remember'))     # ticked: stay signed in after the browser closes
        return redirect(url_for('index'))
    limiter.hit(pair_key, LOGIN_WINDOW)
    limiter.hit(ip_key, LOGIN_WINDOW)
    print(f'[auth] failed login for {username[:40]!r} from {ip}')
    flash('Invalid username or password.')
    return redirect(url_for('index'))

@app.route('/api/app/login', methods=['POST'])
def app_login():
    """JSON {username, password} -> {success, token, username, role}. Same lockout rules as the website login."""
    ip = client_ip()
    body = request.get_json(silent=True) or {}
    username = str(body.get('username') or '').strip()
    pair_key = f'login:{ip}:{username.lower()}'
    ip_key = f'login-ip:{ip}'
    wait = max(limiter.wait_time(pair_key, LOGIN_MAX_PER_USER_IP, LOGIN_WINDOW),
               limiter.wait_time(ip_key, LOGIN_MAX_PER_IP, LOGIN_WINDOW))
    if wait:
        return jsonify({'success': False, 'error': f'Too many failed attempts. Try again in {_minutes(wait)} minute(s).'}), 429
    user = User.query.filter_by(username=username).first()
    password_ok = check_password_hash(user.password_hash if user else _DUMMY_HASH, str(body.get('password') or ''))
    if user and password_ok:
        if user.status != 'approved':
            return jsonify({'success': False, 'error': 'Your account is waiting for admin approval.'}), 403
        limiter.reset(pair_key)
        return jsonify({'success': True, 'token': make_app_token(user), 'username': user.username, 'role': user.role})
    limiter.hit(pair_key, LOGIN_WINDOW)
    limiter.hit(ip_key, LOGIN_WINDOW)
    print(f'[auth] failed app login for {username[:40]!r} from {ip}')
    return jsonify({'success': False, 'error': 'Invalid username or password.'}), 401

@app.route('/api/app/me')
def app_me():
    """Lets the app check that its saved token still works (and that the server is the right one)."""
    user = approved_user()
    if not user:
        return jsonify({'success': False}), 401
    return jsonify({'success': True, 'username': user.username, 'role': user.role, 'app': 'piflix'})

@app.route('/logout', methods=['POST'])
def logout():
    session.clear()
    return redirect(url_for('index'))

# --------------------------------------------------------------------------
# Forgot password: user asks -> admin approves -> the SAME browser sets a new password
# --------------------------------------------------------------------------
RESET_PENDING_TTL = timedelta(days=3)     # an unanswered request disappears after this long
RESET_APPROVED_TTL = timedelta(hours=24)  # after approval the user has this long to pick a new password
RESET_MIN_LEN = 6
RESET_WINDOW = 60 * 60
RESET_MAX_PER_IP = 5                      # reset requests per IP per hour

def _hash_token(token):
    return hashlib.sha256(token.encode('utf-8')).hexdigest()

def _reset_state(req):
    """What the forgot-password page should show for this browser's request."""
    if not req:
        return 'pending'    # unknown username looks exactly like an unanswered request (no account enumeration)
    now = _utcnow()
    if req.status == 'pending':
        return 'pending' if now - req.created_at < RESET_PENDING_TTL else 'expired'
    if req.status == 'approved':
        return 'approved' if now - (req.decided_at or req.created_at) < RESET_APPROVED_TTL else 'expired'
    return req.status       # 'rejected' or 'used'

def _my_reset_request():
    token = session.get('reset_token')
    if not token:
        return None
    return PasswordReset.query.filter_by(token_hash=_hash_token(token)).first()

@app.route('/forgot-password', methods=['GET', 'POST'])
def forgot_password():
    if get_current_user():
        return redirect(url_for('index'))
    if request.method == 'POST':
        key = f'forgot:{client_ip()}'
        wait = limiter.wait_time(key, RESET_MAX_PER_IP, RESET_WINDOW)
        if wait:
            flash(f'Too many requests. Try again in {_minutes(wait)} minute(s).')
            return redirect(url_for('forgot_password'))
        limiter.hit(key, RESET_WINDOW)
        username = (request.form.get('username') or '').strip()
        user = User.query.filter_by(username=username).first() if username else None
        token = secrets.token_urlsafe(32)
        # Admins cannot reset this way (nobody could approve it); unknown / unapproved users get no request.
        if user and user.status == 'approved' and user.role != 'admin':
            PasswordReset.query.filter_by(user_id=user.id, status='pending').delete()
            db.session.add(PasswordReset(user_id=user.id, token_hash=_hash_token(token)))
            db.session.commit()
        session['reset_token'] = token      # set for every username so the response never reveals which exist
        return redirect(url_for('forgot_password'))
    req = _my_reset_request()
    state = _reset_state(req) if session.get('reset_token') else 'form'
    return render_template('index.html', page='forgot', state=state)

@app.route('/forgot-password/set', methods=['POST'])
def forgot_password_set():
    req = _my_reset_request()
    if _reset_state(req) != 'approved':
        flash('This reset link is not valid. Please start again.')
        return redirect(url_for('forgot_password'))
    password = request.form.get('password') or ''
    confirm = request.form.get('confirm') or ''
    if len(password) < RESET_MIN_LEN:
        flash(f'Password must be at least {RESET_MIN_LEN} characters.')
        return redirect(url_for('forgot_password'))
    if password != confirm:
        flash('The two passwords do not match.')
        return redirect(url_for('forgot_password'))
    user = db.session.get(User, req.user_id)
    if not user:
        return redirect(url_for('forgot_password'))
    user.password_hash = generate_password_hash(password)
    req.status = 'used'
    db.session.commit()
    session.clear()
    flash('Password updated. Log in with your new password.')
    return redirect(url_for('index'))

@app.route('/forgot-password/cancel', methods=['POST'])
def forgot_password_cancel():
    session.pop('reset_token', None)
    return redirect(url_for('forgot_password'))

@app.route('/admin/resets/approve/<int:req_id>', methods=['POST'])
def approve_reset(req_id):
    require_admin()
    req = db.session.get(PasswordReset, req_id)
    if req and req.status == 'pending' and _reset_state(req) == 'pending':
        req.status = 'approved'
        req.decided_at = _utcnow()
        db.session.commit()
    return redirect('/admin')

@app.route('/admin/resets/reject/<int:req_id>', methods=['POST'])
def reject_reset(req_id):
    require_admin()
    req = db.session.get(PasswordReset, req_id)
    if req and req.status in ('pending', 'approved'):
        req.status = 'rejected'
        req.decided_at = _utcnow()
        db.session.commit()
    return redirect('/admin')

@app.route('/admin')
def admin_panel():
    user = require_admin()
    libs = Library.query.all()
    for lib in libs:
        lib.exists = _library_online(lib)
    pending_users = User.query.filter_by(status='pending').all()
    approved_users = User.query.filter_by(status='approved').all()
    try:
        du = shutil.disk_usage(BASE_DIR)
        disk_free_gb = round(du.free / (1024 ** 3), 1)
        disk_total_gb = round(du.total / (1024 ** 3), 1)
        disk_pct = round(((du.total - du.free) / du.total) * 100, 1) if du.total else 0
    except Exception:
        disk_free_gb = disk_total_gb = disk_pct = 0
    stats = {
        'disk_free_gb': disk_free_gb,
        'disk_total_gb': disk_total_gb,
        'disk_pct': disk_pct,
        'audio_count': MediaItem.query.filter_by(media_type='audio').count(),
        'video_count': MediaItem.query.filter_by(media_type='video').count(),
        'playlist_count': Playlist.query.count(),
        'total_plays': db.session.query(db.func.coalesce(db.func.sum(MediaItem.play_count), 0)).scalar() or 0,
    }
    cutoff = _utcnow() - RESET_PENDING_TTL
    reset_requests = (db.session.query(PasswordReset, User)
                      .join(User, User.id == PasswordReset.user_id)
                      .filter(PasswordReset.status == 'pending', PasswordReset.created_at > cutoff)
                      .order_by(PasswordReset.created_at.desc()).all())
    return render_template('index.html', page='admin', libraries=libs, pending_users=pending_users, approved_users=approved_users, stats=stats, reset_requests=reset_requests)

@app.route('/admin/users/approve/<int:user_id>', methods=['POST'])
def approve_user_route(user_id):
    require_admin()
    target = db.session.get(User, user_id)
    if target:
        target.status = 'approved'
        db.session.commit()
    return redirect('/admin')

@app.route('/admin/users/remove/<int:user_id>', methods=['POST'])
def remove_user(user_id):
    require_admin()
    target = db.session.get(User, user_id)
    if target and target.role != 'admin':
        PlaybackState.query.filter_by(user_id=target.id).delete()
        Favorite.query.filter_by(user_id=target.id).delete()
        BookProgress.query.filter_by(user_id=target.id).delete()
        PlayEvent.query.filter_by(user_id=target.id).delete()
        PasswordReset.query.filter_by(user_id=target.id).delete()
        DailyMix.query.filter_by(user_id=target.id).delete()
        for pl in Playlist.query.filter_by(user_id=target.id).all():
            PlaylistItem.query.filter_by(playlist_id=pl.id).delete()
            db.session.delete(pl)
        db.session.delete(target)
        db.session.commit()
    return redirect('/admin')

_USERNAME_OK = re.compile(r'^[A-Za-z0-9_.-]{3,32}$')
_PW_ALPHABET = 'abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789'   # no look-alike characters (0/O, 1/l/I)

@app.route('/api/admin/users/create', methods=['POST'])
def admin_create_users():
    """Admin: create approved accounts in bulk. Body {"lines": ["name", "name2:chosenpassword", ...]}.
    A line without ':' gets a random password. Passwords are returned ONCE, in the response."""
    require_admin()
    body = request.get_json(silent=True) or {}
    lines = [str(x).strip() for x in (body.get('lines') or []) if str(x).strip()]
    if not lines:
        return jsonify({'success': False, 'error': 'Enter at least one username.'}), 400
    if len(lines) > 40:
        return jsonify({'success': False, 'error': 'Add at most 40 accounts at a time.'}), 400
    created, skipped, seen = [], [], set()
    for line in lines:
        name, sep, pw = line.partition(':')
        name = name.strip()
        if not _USERNAME_OK.match(name):
            skipped.append({'username': name[:40], 'reason': 'use 3-32 letters, digits, _ . -'}); continue
        if name.lower() in seen or User.query.filter(db.func.lower(User.username) == name.lower()).first():
            skipped.append({'username': name, 'reason': 'name already exists'}); continue
        if sep:
            if len(pw) < RESET_MIN_LEN:
                skipped.append({'username': name, 'reason': f'password needs {RESET_MIN_LEN}+ characters'}); continue
        else:
            pw = ''.join(secrets.choice(_PW_ALPHABET) for _ in range(10))
        db.session.add(User(username=name, password_hash=generate_password_hash(pw), role='user', status='approved'))
        seen.add(name.lower())
        created.append({'username': name, 'password': pw})
    db.session.commit()
    print(f'[admin] created {len(created)} account(s), skipped {len(skipped)}')
    return jsonify({'success': True, 'created': created, 'skipped': skipped})

@app.route('/admin/library/add', methods=['POST'])
def add_library():
    require_admin()
    path = (request.form.get('path') or '').strip()
    lib_type = request.form.get('lib_type')
    if lib_type not in ('audio', 'video'):
        return 'Library type must be audio or video.', 400
    if not os.path.isdir(path):
        return f"Error: Path '{path}' does not exist on disk.", 400
    name = (request.form.get('name') or '').strip() or os.path.basename(path.rstrip('/\\')) or 'Library'
    lib = Library(name=name, path=path, lib_type=lib_type)
    db.session.add(lib)
    db.session.commit()
    scan_library_folder(lib)
    return redirect('/admin')

@app.route('/admin/library/delete/<int:lib_id>', methods=['POST'])
def delete_library(lib_id):
    require_admin()
    lib = db.session.get(Library, lib_id)
    if lib:
        delete_track_references([m.id for m in MediaItem.query.filter_by(library_id=lib.id).all()])
        MediaItem.query.filter_by(library_id=lib.id).delete()
        db.session.delete(lib)
        db.session.commit()
    return redirect('/admin')

def _rebase_path(path, old_root, new_root):
    """/media/pi/OLD/Films/a.mp4 with old_root=/media/pi/OLD, new_root=/mnt/movies -> /mnt/movies/Films/a.mp4.
    Returns None when `path` is not inside old_root."""
    if not path:
        return None
    try:
        rel = os.path.relpath(path, old_root)
    except ValueError:                      # different drives on Windows
        return None
    if rel == '.' or rel == '..' or rel.startswith('..' + os.sep) or os.path.isabs(rel):
        return None
    return os.path.normpath(os.path.join(new_root, rel))

def _apply_relocation(lib, new_root):
    """Point `lib` at `new_root` and rewrite its items' paths (same item ids, so favourites, playlists and watch
    progress survive). Returns (ok, moved_count or error message)."""
    old_root = lib.path
    with scan_lock:
        items = MediaItem.query.filter_by(library_id=lib.id).all()
        moves = {}
        for it in items:
            new_path = _rebase_path(it.file_path, old_root, new_root)
            if new_path:
                moves[it.id] = new_path
        # Rows already scanned at the new location (after re-adding by hand) are fresh duplicates: drop them,
        # the old rows carry the history.
        dupes = []
        wanted = list(moves.values())
        for i in range(0, len(wanted), 500):
            dupes += [m.id for m in MediaItem.query.filter(MediaItem.file_path.in_(wanted[i:i + 500]))
                      if m.id not in moves]
        try:
            if dupes:
                delete_track_references(dupes)
                for i in range(0, len(dupes), 500):
                    MediaItem.query.filter(MediaItem.id.in_(dupes[i:i + 500])).delete(synchronize_session=False)
                db.session.flush()
            for it in items:
                if it.id in moves:
                    it.file_path = moves[it.id]
                    opt = _rebase_path(getattr(it, 'optimized_path', None), old_root, new_root)
                    if opt:
                        it.optimized_path = opt
            lib.path = new_root
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            return False, 'some files clash with existing entries'
    clear_item_caches()
    return True, len(moves)

@app.route('/admin/library/relocate/<int:lib_id>', methods=['POST'])
def relocate_library(lib_id):
    """Manual version: the admin types the new folder."""
    require_admin()
    lib = db.session.get(Library, lib_id)
    new_root = (request.form.get('path') or '').strip()
    if not lib:
        return redirect('/admin')
    if not new_root or not os.path.isdir(new_root):
        flash('That folder does not exist on the server. Check the path and that the drive is mounted.', 'error')
        return redirect('/admin')
    if _norm_path(lib.path) == _norm_path(new_root):
        return redirect('/admin')
    if any(_norm_path(o.path) == _norm_path(new_root) for o in Library.query.filter(Library.id != lib.id).all()):
        flash('Another library already uses that folder. Remove that one first, then relocate this library.', 'error')
        return redirect('/admin')
    ok, info = _apply_relocation(lib, new_root)
    if ok:
        flash(f'Library moved to {new_root} ({info} items kept, nothing re-imported).', 'ok')
    else:
        flash(f'Could not relocate: {info}. Nothing was changed.', 'error')
    return redirect('/admin')

# --------------------------------------------------------------------------
# Auto-heal: a library whose drive came back under another mount path is found and re-pointed by itself
# --------------------------------------------------------------------------
AUTO_RELOCATE = os.environ.get('PIFLIX_AUTO_RELOCATE', '1') != '0'
RELOCATE_SAMPLE = 30          # known files used to recognise the library on another drive
RELOCATE_MIN_MATCH = 0.6      # share of the sample that must exist at the candidate folder

def _library_sample(lib):
    return [p for (p,) in db.session.query(MediaItem.file_path)
            .filter(MediaItem.library_id == lib.id).order_by(db.func.random()).limit(RELOCATE_SAMPLE).all()]

def _library_online(lib):
    """True when the library's files can be reached. A leftover empty mount folder (the old path still exists but
    the drive is mounted somewhere else) counts as offline."""
    if not os.path.exists(lib.path):
        return False
    sample = _library_sample(lib)
    if not sample:
        return True          # nothing imported yet, nothing to compare
    return any(os.path.exists(p) for p in sample)

def _mount_roots():
    """Places where an external drive could be mounted now."""
    roots = []
    if os.name == 'nt':
        roots += [f'{c}:\\' for c in 'DEFGHIJKLMNOPQRSTUVWXYZ' if os.path.exists(f'{c}:\\')]
    else:
        try:
            with open('/proc/mounts', encoding='utf-8', errors='replace') as f:
                for line in f:
                    parts = line.split()
                    if len(parts) > 1 and parts[0].startswith('/dev/'):
                        mp = parts[1].replace('\\040', ' ')
                        if mp not in ('/', '/boot') and not mp.startswith('/boot/'):
                            roots.append(mp)
        except OSError:
            pass
        for base in ('/media', '/mnt', '/run/media'):      # also plain folders, in case /proc/mounts is unavailable
            try:
                for a in os.scandir(base):
                    if a.is_dir():
                        roots.append(a.path)
                        for b in os.scandir(a.path):
                            if b.is_dir() and base != '/mnt':
                                roots.append(b.path)
            except OSError:
                pass
    seen, out = set(), []
    for r in roots:
        n = _norm_path(r)
        if n not in seen:
            seen.add(n); out.append(r)
    return out

def find_moved_library(lib):
    """Look for lib's folder on the other mounted drives. Returns the new root, or None when nothing (or more than one
    equally good place) matches. A match means most of the library's known files exist at the same relative paths."""
    sample = _library_sample(lib)
    rels = []
    for p in sample:
        try:
            rel = os.path.relpath(p, lib.path)
        except ValueError:
            continue
        if not (rel == '.' or rel.startswith('..') or os.path.isabs(rel)):
            rels.append(rel)
    if not rels:
        return None
    tail = [x for x in os.path.normpath(lib.path).replace('\\', '/').split('/') if x and not x.endswith(':')]
    taken = {_norm_path(o.path) for o in Library.query.filter(Library.id != lib.id).all()}
    candidates, seen = [], {_norm_path(lib.path)}
    for mount in _mount_roots():
        for k in range(0, min(len(tail), 4) + 1):      # the mount itself, mount/last, mount/last2/last, ...
            cand = os.path.join(mount, *tail[len(tail) - k:]) if k else mount
            n = _norm_path(cand)
            if n not in seen and n not in taken and os.path.isdir(cand):
                seen.add(n); candidates.append(cand)
    scored = []
    for cand in candidates:
        hit = sum(1 for rel in rels if os.path.exists(os.path.join(cand, rel)))
        if hit / len(rels) >= RELOCATE_MIN_MATCH:
            scored.append((hit, cand))
    if not scored:
        return None
    scored.sort(reverse=True)
    if len(scored) > 1 and scored[0][0] == scored[1][0]:
        print(f'[library] {lib.name!r}: found it in more than one place ({scored[0][1]}, {scored[1][1]}); '
              f'not moving automatically. Use Relocate in the admin panel.')
        return None
    return scored[0][1]

def auto_relocate_libraries():
    """Called from repair_library. Returns how many libraries were re-pointed."""
    if not AUTO_RELOCATE:
        return 0
    moved = 0
    for lib in Library.query.all():
        try:
            if _library_online(lib):
                continue
            new_root = find_moved_library(lib)
            if not new_root:
                continue
            old = lib.path
            ok, info = _apply_relocation(lib, new_root)
            if ok:
                moved += 1
                print(f'[library] {lib.name!r} moved automatically: {old} -> {new_root} ({info} items kept)')
            else:
                print(f'[library] {lib.name!r}: automatic move to {new_root} failed ({info})')
        except Exception as e:
            db.session.rollback()
            print(f'[library] auto-relocate error for {lib.name!r}: {e}')
    return moved

def delete_track_references(track_ids):
    for i in range(0, len(track_ids), 500):
        chunk = track_ids[i:i + 500]
        PlaylistItem.query.filter(PlaylistItem.track_id.in_(chunk)).delete(synchronize_session=False)
        Favorite.query.filter(Favorite.track_id.in_(chunk)).delete(synchronize_session=False)
        PlaybackState.query.filter(PlaybackState.track_id.in_(chunk)).delete(synchronize_session=False)
        PlayEvent.query.filter(PlayEvent.track_id.in_(chunk)).delete(synchronize_session=False)


def parse_artist_title(name):
    if ' - ' in name:
        artist, title = name.split(' - ', 1)
    elif '-' in name:
        artist, title = name.split('-', 1)
    else:
        return "Unknown Artist", name
    artist, title = artist.strip(), title.strip()
    return (artist or "Unknown Artist"), (title or name)

def extract_audio_metadata(file_path, filename_title):
    artist, title = parse_artist_title(filename_title)
    album = "Unknown Album"
    duration = None
    try:
        from tinytag import TinyTag
        tag = TinyTag.get(file_path)
        if tag.title: title = str(tag.title).strip()
        if tag.artist: artist = str(tag.artist).strip()
        if tag.album: album = str(tag.album).strip()
        if tag.duration and float(tag.duration) > 0:
            duration = round(float(tag.duration), 2)
    except Exception:
        pass  
    return artist or "Unknown Artist", title or filename_title, album or "Unknown Album", duration


def read_genre_tag(file_path):
    """Genre written in the audio file's tags ('' when there is none or it cannot be read)."""
    try:
        from tinytag import TinyTag
        g = TinyTag.get(file_path).genre
        g = re.sub(r'\s+', ' ', str(g or '')).strip()
        if re.fullmatch(r'\(?\d{1,3}\)?', g) or g.lower() in ('unknown', 'other', 'misc', 'none', 'n/a'):
            return ''          # raw ID3v1 number or a placeholder, not a real genre
        return g[:200]
    except Exception:
        return ''

scan_lock = threading.RLock()

def _norm_path(p):
    return os.path.normcase(os.path.normpath(p))

def scan_library_folder(lib):
    if not os.path.exists(lib.path): return 0
    with scan_lock:
        known = {_norm_path(p) for (p,) in db.session.query(MediaItem.file_path).all()}
        added = 0
        for root, dirs, files in os.walk(lib.path):
            for file in files:
                ext = os.path.splitext(file)[1].lower()
                if (lib.lib_type == 'audio' and ext in AUDIO_EXTENSIONS) or (lib.lib_type == 'video' and ext in VIDEO_EXTENSIONS):
                    full_path = os.path.join(root, file)
                    if _norm_path(full_path) in known:
                        continue
                    known.add(_norm_path(full_path))
                    title = os.path.splitext(file)[0]
                    artist = "Unknown Artist"
                    album = "Unknown Album"
                    
                    if lib.lib_type == 'audio':
                        artist, title, album, duration = extract_audio_metadata(full_path, title)
                        db.session.add(MediaItem(title=title, file_path=full_path, library_id=lib.id, media_type=lib.lib_type, artist=artist, album=album, duration=duration, genre=read_genre_tag(full_path)))
                    else:
                        s_info = parse_series_info(full_path, lib.path)
                        if s_info['is_series']:
                            item_title = f"{s_info['show_title']} S{s_info['season_num']:02d}E{s_info['episode_num']:02d}"
                            db.session.add(MediaItem(
                                title=item_title, file_path=full_path, library_id=lib.id, media_type='video',
                                is_series=True, show_title=s_info['show_title'],
                                season_num=s_info['season_num'], episode_num=s_info['episode_num']
                            ))
                        else:
                            db.session.add(MediaItem(title=title, file_path=full_path, library_id=lib.id, media_type='video'))
                    added += 1
        db.session.commit()
        return added

def resolve_poster(item):
    if not item:
        return None
        
    p = item.poster_path
    if p and os.path.exists(p) and os.path.getsize(p) > 1000:
        return p
        
    if p:
        filename = re.split(r'[\\/]', p)[-1]
        alt_movie = os.path.join(movie_core.POSTER_DIR, filename)
        if os.path.exists(alt_movie) and os.path.getsize(alt_movie) > 1000:
            return alt_movie
        alt_audio = os.path.join(jiosaavn_scanner.ART_DIR, filename)
        if os.path.exists(alt_audio) and os.path.getsize(alt_audio) > 1000:
            return alt_audio

    try:
        slug_src = f"{item.artist} {item.title}" if item.media_type == 'audio' else f"{item.title} {item.year or ''}"
        slug = re.sub(r'[^a-z0-9]+', '_', slug_src.lower()).strip('_')
        dest = os.path.join(movie_core.POSTER_DIR, f"{slug}.jpg")
        dest_jw = os.path.join(movie_core.POSTER_DIR, f"jw_{slug}.jpg")
        
        if os.path.exists(dest) and os.path.getsize(dest) > 1000:
            item.poster_path = dest
            db.session.commit()
            return dest
        elif os.path.exists(dest_jw) and os.path.getsize(dest_jw) > 1000:
            item.poster_path = dest_jw
            db.session.commit()
            return dest_jw
    except Exception:
        pass

    return None

def repair_library(refresh_tags=False):
    added = removed = fixed = 0
    audio_updated = 0
    with scan_lock:
        auto_relocate_libraries()
        for lib in Library.query.all():
            if not os.path.exists(lib.path):
                continue
            if any(files for _, _, files in os.walk(lib.path)):
                gone = [item for item in MediaItem.query.filter_by(library_id=lib.id).all()
                        if not os.path.exists(item.file_path)]
                if gone:
                    delete_track_references([item.id for item in gone])
                    for item in gone:
                        db.session.delete(item)
                    removed += len(gone)
                db.session.commit()
                added += scan_library_folder(lib)

        for item in MediaItem.query.filter_by(media_type='audio').all():
            if os.path.exists(item.file_path) and (refresh_tags or item.genre is None):
                item.genre = read_genre_tag(item.file_path)       # one-time read; refresh_tags re-reads
            if os.path.exists(item.file_path) and (refresh_tags or not item.duration):
                base_name = os.path.splitext(os.path.basename(item.file_path))[0]
                artist, title, album, duration = extract_audio_metadata(item.file_path, base_name)
                if duration and not item.duration:
                    item.duration = duration
                if refresh_tags and (item.artist != artist or item.album != album or item.title != title):
                    item.artist = artist
                    item.title = title
                    item.album = album
                    audio_updated += 1

        for item in MediaItem.query.filter(MediaItem.media_type == 'video').all():
            if item.file_path and os.path.exists(item.file_path):
                s_info = parse_series_info(item.file_path, "")
                if s_info['is_series']:
                    item.is_series = True
                    item.show_title = s_info['show_title']
                    item.season_num = s_info['season_num']
                    item.episode_num = s_info['episode_num']

            good = resolve_poster(item)
            if good and good != item.poster_path:
                item.poster_path = good
                fixed += 1
            elif not good:
                item.poster_path, item.meta_tried = None, False
                fixed += 1
        db.session.commit()
    clear_item_caches()
    return {'added': added, 'removed': removed, 'posters_fixed': fixed, 'audio_updated': audio_updated}

# --------------------------------------------------------------------------
# Watch party: everyone in a room watches the same video at the same timestamp.
# Rooms live in memory (lost on restart). The host controls playback; guests follow by polling.
# --------------------------------------------------------------------------
party_lock = threading.Lock()
watch_parties = {}          # code -> room dict
PARTY_TTL = 6 * 3600        # idle rooms are dropped after 6 hours
PARTY_MEMBER_TIMEOUT = 25   # a member silent for this long is treated as gone
_PARTY_CHARS = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'


def _prune_parties():
    now = time.time()
    for c in [c for c, r in watch_parties.items() if now - r['updated_at'] > PARTY_TTL]:
        watch_parties.pop(c, None)


def _party_log(room, user, text):
    room['seq'] += 1
    room['chat'].append({'id': room['seq'], 'user': user, 'text': text, 'ts': datetime.now().strftime('%H:%M')})
    del room['chat'][:-60]


def _party_snapshot(room, user_id):
    now = time.time()
    room['members'] = {uid: m for uid, m in room['members'].items() if now - m['seen'] < PARTY_MEMBER_TIMEOUT}
    members = room['members']
    if room['host_id'] not in members and members:       # host vanished: next member takes over
        room['host_id'] = next(iter(members))
        room['host_name'] = members[room['host_id']]['username']
    pos = room['position']
    if room['playing']:
        pos += max(0.0, now - room['state_at']) * room['rate']
    return {
        'code': room['code'], 'item_id': room['item_id'],
        'host_id': room['host_id'], 'host_name': room['host_name'], 'is_host': room['host_id'] == user_id,
        'kind': room.get('kind', 'video'), 'track': room.get('track'),
        'playing': room['playing'], 'position': round(pos, 3), 'rate': room['rate'], 'seq': room['seq'],
        'members': [{'id': uid, 'username': m['username'], 'is_host': uid == room['host_id']} for uid, m in members.items()],
        'chat': room['chat'][-50:],
    }


def _party_room(code):
    return watch_parties.get((code or '').strip().upper())


@app.route('/api/party/create', methods=['POST'])
def party_create():
    user = approved_user()
    if not user: return abort(403)
    data = request.get_json(silent=True) or {}
    try:
        item_id = int(data.get('item_id'))
        position = max(0.0, float(data.get('position') or 0.0))
    except (TypeError, ValueError):
        return jsonify({'error': 'Valid item_id required'}), 400
    item = db.session.get(MediaItem, item_id)
    if not item or item.media_type not in ('video', 'audio'):
        return jsonify({'error': 'Media not found'}), 404
    with party_lock:
        _prune_parties()
        code = ''.join(secrets.choice(_PARTY_CHARS) for _ in range(6))
        now = time.time()
        room = {'code': code, 'item_id': item.id, 'host_id': user.id, 'host_name': user.username,
                'playing': False, 'position': position, 'rate': 1.0, 'state_at': now, 'updated_at': now,
                'seq': 0, 'members': {user.id: {'username': user.username, 'seen': now}}, 'chat': [],
                'kind': item.media_type, 'track': _smart_track_json(item) if item.media_type == 'audio' else None}
        _party_log(room, 'SYS', '%s started Watch Party %s' % (user.username, code))
        watch_parties[code] = room
        return jsonify(_party_snapshot(room, user.id))


@app.route('/api/party/join', methods=['POST'])
def party_join():
    user = approved_user()
    if not user: return abort(403)
    data = request.get_json(silent=True) or {}
    with party_lock:
        room = _party_room(data.get('code'))
        if not room:
            return jsonify({'error': 'Room not found or expired.'}), 404
        now = time.time()
        is_new = user.id not in room['members']
        room['members'][user.id] = {'username': user.username, 'seen': now}
        room['updated_at'] = now
        if is_new:
            _party_log(room, 'SYS', '%s joined the room' % user.username)
        return jsonify(_party_snapshot(room, user.id))


@app.route('/api/party/<code>/state', methods=['GET', 'POST'])
def party_state(code):
    user = approved_user()
    if not user: return abort(403)
    data = request.get_json(silent=True) or {} if request.method == 'POST' else {}
    with party_lock:
        room = _party_room(code)
        if not room:
            return jsonify({'error': 'Room closed'}), 404
        now = time.time()
        if user.id not in room['members']:
            return jsonify({'error': 'Not in this room'}), 403
        room['members'][user.id] = {'username': user.username, 'seen': now}
        if request.method == 'POST':
            room['updated_at'] = now
            if room['host_id'] == user.id:               # only the host steers playback
                try:
                    if data.get('item_id') is not None:
                        new_id = int(data['item_id'])
                        it = db.session.get(MediaItem, new_id)
                        if it and it.media_type == room['kind']:      # a room stays video-only or music-only
                            room['item_id'] = new_id
                            room['track'] = _smart_track_json(it) if it.media_type == 'audio' else None
                    if 'playing' in data:
                        room['playing'] = bool(data['playing'])
                    if data.get('position') is not None:
                        room['position'] = max(0.0, float(data['position']))
                    if data.get('rate'):
                        room['rate'] = max(0.5, min(2.0, float(data['rate'])))
                except (TypeError, ValueError):
                    return jsonify({'error': 'Bad state'}), 400
                room['state_at'] = now
        return jsonify(_party_snapshot(room, user.id))


@app.route('/api/party/<code>/chat', methods=['POST'])
def party_chat(code):
    user = approved_user()
    if not user: return abort(403)
    text_msg = ((request.get_json(silent=True) or {}).get('text') or '').strip()[:300]
    if not text_msg:
        return jsonify({'error': 'Empty message'}), 400
    with party_lock:
        room = _party_room(code)
        if not room or user.id not in room['members']:
            return jsonify({'error': 'Room closed'}), 404
        now = time.time()
        room['members'][user.id]['seen'] = now
        room['updated_at'] = now
        _party_log(room, user.username, text_msg)
        return jsonify(_party_snapshot(room, user.id))


@app.route('/api/party/<code>/leave', methods=['POST'])
def party_leave(code):
    user = approved_user()
    if not user: return abort(403)
    with party_lock:
        room = _party_room(code)
        if room and user.id in room['members']:
            room['members'].pop(user.id, None)
            _party_log(room, 'SYS', '%s left the room' % user.username)
            if not room['members']:
                watch_parties.pop(room['code'], None)
    return jsonify({'success': True})


@app.route('/party/<code>')
def party_link(code):
    """Invite link: /party/ABC123 opens the room's video (or the music player for a music room)."""
    if not approved_user(): return redirect('/')
    with party_lock:
        room = _party_room(code)
        if not room:
            return 'This watch party has ended or the code is wrong.', 404
        if room.get('kind') == 'audio':
            return redirect('/?party=%s' % room['code'])
        return redirect('/watch/%d?party=%s' % (room['item_id'], room['code']))


@app.route('/watch/<int:item_id>')
def watch_video(item_id):
    user = get_current_user()
    if not user or user.status != 'approved': return abort(403)
    item = db.session.get(MediaItem, item_id)
    if not item: return abort(404)
    start_at, next_info = 0, None
    state = PlaybackState.query.filter_by(user_id=user.id, track_id=item.id).first()
    if state and state.position_seconds:
        pos, dur = state.position_seconds or 0, state.duration_seconds or 0
        finished = dur and (pos > dur * 0.95 or dur - pos < 30)
        if pos >= 10 and not finished:
            start_at = pos
    if getattr(item, 'is_series', False) and item.show_title:
        eps = MediaItem.query.filter_by(media_type='video', is_series=True, show_title=item.show_title)\
            .order_by(db.func.coalesce(MediaItem.season_num, 999).asc(),
                      db.func.coalesce(MediaItem.episode_num, 999).asc(),
                      MediaItem.title.asc()).all()
        ids = [e.id for e in eps]
        if item.id in ids and ids.index(item.id) + 1 < len(eps):
            nxt = eps[ids.index(item.id) + 1]
            next_info = {'id': nxt.id, 'title': nxt.title,
                         'label': 'S%02dE%02d' % (nxt.season_num or 1, nxt.episode_num or 0)}
    subs = [{'n': s['n'], 'label': s['label'], 'lang': s['lang']} for s in find_subtitles(item)]
    party_code = re.sub(r'[^A-Za-z0-9]', '', request.args.get('party', ''))[:6].upper()
    return render_template('index.html', page='player', item=item, start_at=start_at, next_info=next_info, subs=subs,
                           party_code=party_code)

SUB_EXTS = ('.srt', '.vtt')
SUB_DIRS = ('subs', 'subtitles', 'sub')
_LANG_NAMES = {'en': 'English', 'hi': 'Hindi', 'ta': 'Tamil', 'te': 'Telugu', 'ml': 'Malayalam', 'kn': 'Kannada',
               'bn': 'Bengali', 'mr': 'Marathi', 'pa': 'Punjabi', 'ur': 'Urdu', 'es': 'Spanish', 'fr': 'French',
               'de': 'German', 'it': 'Italian', 'pt': 'Portuguese', 'ru': 'Russian', 'ar': 'Arabic', 'tr': 'Turkish',
               'ja': 'Japanese', 'ko': 'Korean', 'zh': 'Chinese', 'id': 'Indonesian', 'th': 'Thai', 'vi': 'Vietnamese'}
_LANG_BY_NAME = {v.lower(): k for k, v in _LANG_NAMES.items()}


def find_subtitles(item):
    """Sidecar .srt/.vtt files for a video: same folder (or Subs/ folder), name starting with the video's name."""
    path = item.file_path or ''
    folder, fname = os.path.dirname(path), os.path.basename(path)
    stem = os.path.splitext(fname)[0].casefold()
    if not stem or not os.path.isdir(folder):
        return []
    dirs = [folder]
    try:
        dirs += [os.path.join(folder, d) for d in os.listdir(folder)
                 if d.casefold() in SUB_DIRS and os.path.isdir(os.path.join(folder, d))]
        videos = [f for f in os.listdir(folder) if f.lower().endswith(VIDEO_EXTENSIONS)]
    except OSError:
        return []
    found = []
    for d in dirs:
        try:
            names = sorted(os.listdir(d))
        except OSError:
            continue
        for n in names:
            if n.lower().endswith(SUB_EXTS) and n.casefold().startswith(stem):
                found.append((os.path.join(d, n), n[len(stem):]))
    if not found and len(videos) == 1:        # one video in the folder: any subtitle file there belongs to it
        for d in dirs:
            try:
                found += [(os.path.join(d, n), os.path.splitext(n)[0]) for n in sorted(os.listdir(d)) if n.lower().endswith(SUB_EXTS)]
            except OSError:
                pass
    out, used = [], {}
    for full, rest in found[:12]:
        tokens = [t for t in re.split(r'[._\-\s()\[\]]+', os.path.splitext(rest)[0].lower()) if t]
        lang = next((t for t in tokens if t in _LANG_NAMES), None) or next((_LANG_BY_NAME[t] for t in tokens if t in _LANG_BY_NAME), None)
        label = _LANG_NAMES.get(lang, 'Subtitles')
        used[label] = used.get(label, 0) + 1
        if used[label] > 1:
            label = f'{label} {used[label]}'
        out.append({'n': len(out), 'path': full, 'label': label, 'lang': lang or 'und'})
    return out


def srt_to_vtt(raw):
    for enc in ('utf-8-sig', 'utf-16', 'cp1252', 'latin-1'):
        try:
            text_ = raw.decode(enc); break
        except (UnicodeDecodeError, UnicodeError):
            continue
    text_ = text_.replace('\r\n', '\n').replace('\r', '\n').strip()
    if text_.startswith('WEBVTT'):
        return text_ + '\n'
    text_ = re.sub(r'(\d{1,2}:\d{2}:\d{2}),(\d{1,3})', r'\1.\2', text_)
    text_ = re.sub(r'\{\\an\d\}', '', text_)
    return 'WEBVTT\n\n' + text_ + '\n'


@app.route('/api/subtitles/<int:item_id>/<int:n>.vtt')
def subtitle_file(item_id, n):
    user = get_current_user()
    if not user or user.status != 'approved': return abort(403)
    item = db.session.get(MediaItem, item_id)
    if not item: return abort(404)
    subs = find_subtitles(item)
    if n >= len(subs): return abort(404)
    full = subs[n]['path']
    if os.path.getsize(full) > 3 * 1024 * 1024: return abort(413)
    with open(full, 'rb') as f:
        body = srt_to_vtt(f.read())
    resp = Response(body, mimetype='text/vtt')
    resp.headers['Cache-Control'] = 'private, max-age=3600'
    return resp


@app.route('/api/stream/<int:item_id>')
def stream_media(item_id):
    user = get_current_user()
    if not user or user.status != 'approved': return abort(403)
    item = db.session.get(MediaItem, item_id)
    if not item: return abort(404)
    
    path = item.optimized_path if item.optimized_path and os.path.exists(item.optimized_path) else item.file_path
    if not os.path.exists(path): return "File not found", 404
    
    global last_stream
    last_stream = time.time()
    mime = mimetypes.guess_type(path)[0] or ('audio/mpeg' if item.media_type == 'audio' else 'video/mp4')
    # send_file handles Range requests (seeking) and streams straight from disk
    return send_file(path, mimetype=mime, conditional=True, max_age=3600)

@app.route('/api/optimize/<int:item_id>', methods=['POST'])
def api_optimize(item_id):
    require_member()
    transcode_queue.put(item_id)
    return jsonify({"status": "success", "msg": "Optimization queued in background."})


# --------------------------------------------------------------------------
# Playlist Management Endpoints
# --------------------------------------------------------------------------
@app.route('/api/playlists/create', methods=['POST'])
def create_manual_playlist():
    user = require_member()
    data = request.get_json(silent=True) or {}
    name = (data.get('name') or '').strip()
    if not name:
        return jsonify({'success': False, 'error': 'Playlist name is required'}), 400
    
    pl = Playlist(user_id=user.id, name=name, source_url=None)
    db.session.add(pl)
    db.session.commit()
    return jsonify({'success': True, 'playlist_id': pl.id, 'name': pl.name})

@app.route('/api/playlists/from_queue', methods=['POST'])
def playlist_from_queue():
    """Create a playlist from the player queue in one request (keeps the queue order, skips repeats)."""
    user = require_member()
    data = request.get_json(silent=True) or {}
    name = (data.get('name') or '').strip()[:200]
    if not name:
        return jsonify({'success': False, 'error': 'Playlist name is required'}), 400
    ids, seen = [], set()
    for raw in (data.get('track_ids') or [])[:2000]:
        try:
            tid = int(raw)
        except (TypeError, ValueError):
            continue
        if tid not in seen:
            seen.add(tid)
            ids.append(tid)
    ids = ids[:500]
    if not ids:
        return jsonify({'success': False, 'error': 'The queue is empty'}), 400
    valid = {r[0] for r in db.session.query(MediaItem.id)
             .filter(MediaItem.id.in_(ids), MediaItem.media_type == 'audio').all()}
    ids = [i for i in ids if i in valid]
    if not ids:
        return jsonify({'success': False, 'error': 'No valid tracks in the queue'}), 400
    pl = Playlist(user_id=user.id, name=name, source_url=None)
    db.session.add(pl)
    db.session.flush()
    db.session.add_all([PlaylistItem(playlist_id=pl.id, track_id=tid, position=pos) for pos, tid in enumerate(ids)])
    db.session.commit()
    return jsonify({'success': True, 'playlist_id': pl.id, 'name': pl.name, 'count': len(ids)})


@app.route('/api/playlists/<int:pl_id>/add', methods=['POST'])
def add_to_manual_playlist(pl_id):
    user = require_member()
    pl = db.session.get(Playlist, pl_id)
    if not pl or pl.user_id != user.id:
        return abort(404)
    
    data = request.get_json(silent=True) or {}
    track_id = data.get('track_id')
    if not track_id or not db.session.get(MediaItem, track_id):
        return jsonify({'success': False, 'error': 'Valid track_id is required'}), 400

    max_pos = db.session.query(db.func.max(PlaylistItem.position)).filter_by(playlist_id=pl.id).scalar() or -1
    item = PlaylistItem(playlist_id=pl.id, track_id=track_id, position=max_pos + 1)
    db.session.add(item)
    db.session.commit()
    return jsonify({'success': True})
# --------------------------------------------------------------------------


MASTER_NAME = os.path.basename(playlist_core.MASTER_CSV)
job_lock = threading.Lock()
job = {'running': False, 'kind': '', 'message': 'Idle', 'done': 0, 'total': 0, 'log': [], 'error': None}

def require_admin():
    user = get_current_user()
    if not user or user.role != 'admin' or user.status != 'approved':
        abort(403)
    return user

def job_log(message):
    with job_lock:
        job['message'] = message
        job['log'].append(message)
        del job['log'][:-200]

def start_job(kind, target):
    with job_lock:
        if job['running']:
            return False
        job.update(running=True, kind=kind, message='Starting...', done=0, total=0, log=[], error=None)

    def runner():
        try:
            with app.app_context():
                target()
        except Exception as e:
            with job_lock:
                job['error'] = str(e)
            job_log(f'Error: {e}')
        finally:
            with job_lock:
                job['running'] = False
    threading.Thread(target=runner, daemon=True).start()
    return True

def ensure_music_library_and_scan():
    pool = os.path.abspath(playlist_core.SONG_POOL_DIR)
    os.makedirs(pool, exist_ok=True)
    lib = next((l for l in Library.query.filter_by(lib_type='audio').all()
                if os.path.normcase(os.path.abspath(l.path)) == os.path.normcase(pool)), None)
    if not lib:
        lib = Library(name='Downloaded Music', path=pool, lib_type='audio')
        db.session.add(lib)
        db.session.commit()
    scan_library_folder(lib)

def import_playlist_work(url, uid):
    keys = playlist_core.get_keys()
    result = playlist_core.import_playlist(
        url, keys.get('spotify_client_id'), keys.get('spotify_client_secret'),
        keys.get('youtube_api_key'), allow_scraper=True, log=job_log)
    playlist_core.add_source_owner(url, uid)
    job_log(f"Saved '{result.get('name')}' with {result.get('count')} tracks ({result.get('method')}).")
    res = master_csv.generate_master_csv()
    if res:
        job_log(f'Master CSV updated: {res[1]} unique songs ({res[0] - res[1]} duplicates removed).')
    download_master_and_scan()


def download_master_and_scan():
    def progress(done, total, message):
        with job_lock:
            job['done'], job['total'] = done, total
        job_log(f'[{done}/{total}] {message}')

    def fail(message):
        with job_lock:
            job['error'] = message
        job_log('ERROR: ' + message)

    if not os.path.exists(playlist_core.MASTER_CSV):
        job_log('No master CSV yet. Import a playlist first.')
        return
    unique, to_get, have = downloader_core.plan_downloads(playlist_core.MASTER_CSV)
    job_log(f'{len(unique)} unique songs: {have} already downloaded, {len(to_get)} to download.')
    result = None
    if to_get:
        if not shutil.which('ffmpeg'):
            fail('ffmpeg was not found on PATH. Install ffmpeg.')
        else:
            if not (shutil.which('deno') or shutil.which('node')):
                job_log('WARNING: no JavaScript runtime found.')
            result = downloader_core.download_csv(playlist_core.MASTER_CSV, workers=4, progress=progress)
            for line in result['failed_files'][:15]:
                job_log('  FAILED: ' + line)
            if result['failed'] and not result['downloaded']:
                fail(f"All {result['failed']} downloads failed - see the FAILED lines in the log.")

    job_log('Scanning library for new songs...')
    before_ids = {i for (i,) in db.session.query(MediaItem.id).filter_by(media_type='audio').all()}
    ensure_music_library_and_scan()
    new_ids = sorted({i for (i,) in db.session.query(MediaItem.id).filter_by(media_type='audio').all()} - before_ids)
    try:
        queued = _lp_enqueue_new(new_ids)           # only the songs THIS download added; they start once this job has finished
        if queued:
            job_log(f'{queued} new song(s) queued for lyrics - Gemini is starting now and saves them in metadata/lyrics.')
            _lp_kick()                                  # no waiting for the 30 s timer; the outcome appears in this log
    except Exception as e:
        job_log(f'Lyrics queue skipped: {e}')
    rebuild_all_user_playlists()

    try:
        fetch_audio_metadata()
    except Exception as e:
        job_log(f'Metadata step skipped: {e}')
        
    try:
        analyze_all_audio(log=job_log)
    except Exception as e:
        job_log(f'Audio analysis skipped: {e}')

    if result:
        job_log(f"Finished: {result['downloaded']} downloaded, {result['skipped']} already there, "
                f"{result['failed']} failed.")
    else:
        job_log('Finished: library scanned.')

SYNC_HOURS = float(os.environ.get('PIFLIX_SYNC_HOURS', 4))

# --------------------------------------------------------------------------
# Admin live panel: Pi health + who is playing right now
# --------------------------------------------------------------------------
_throttle_cache = {'ts': 0.0, 'val': None}

def _read_file(path):
    try:
        with open(path, encoding='utf-8') as f:
            return f.read()
    except OSError:
        return None

def _cpu_temp_c():
    raw = _read_file('/sys/class/thermal/thermal_zone0/temp')
    try:
        return round(int(raw.strip()) / 1000.0, 1)
    except (AttributeError, ValueError):
        return None

def _mem_info():
    raw = _read_file('/proc/meminfo')
    if not raw:
        return None
    vals = {}
    for line in raw.splitlines():
        k, _, rest = line.partition(':')
        parts = rest.split()
        if parts and parts[0].isdigit():
            vals[k] = int(parts[0]) * 1024
    total, avail = vals.get('MemTotal'), vals.get('MemAvailable')
    if not total or avail is None:
        return None
    return {'total_mb': round(total / 1048576), 'used_mb': round((total - avail) / 1048576),
            'pct': round((total - avail) / total * 100, 1)}

def _uptime_seconds():
    raw = _read_file('/proc/uptime')
    try:
        return int(float(raw.split()[0]))
    except (AttributeError, ValueError, IndexError):
        return None

def _throttle_state():
    """Raspberry Pi firmware flags via vcgencmd (cached 30 s). None when vcgencmd is not available."""
    now = time.time()
    if now - _throttle_cache['ts'] < 30:
        return _throttle_cache['val']
    val = None
    exe = shutil.which('vcgencmd')
    if exe:
        try:
            out = subprocess.run([exe, 'get_throttled'], capture_output=True, text=True, timeout=3).stdout
            flags = int(out.strip().split('=')[1], 16)
            val = {
                'undervoltage_now': bool(flags & 0x1), 'freq_capped_now': bool(flags & 0x2),
                'throttled_now': bool(flags & 0x4), 'soft_temp_limit_now': bool(flags & 0x8),
                'undervoltage_since_boot': bool(flags & 0x10000), 'throttled_since_boot': bool(flags & 0x40000),
            }
        except Exception:
            val = None
    _throttle_cache.update(ts=now, val=val)
    return val

def _disk_list():
    """Free space for the app folder and for each online library, one row per physical disk."""
    rows, seen = [], set()
    candidates = [('System', BASE_DIR)]
    try:
        for lib in Library.query.all():
            if _library_online(lib):
                candidates.append((lib.name, lib.path))
    except Exception:
        pass
    for name, path in candidates:
        try:
            dev = os.stat(path).st_dev
            if dev in seen:
                continue
            seen.add(dev)
            du = shutil.disk_usage(path)
            rows.append({'name': name, 'free_gb': round(du.free / 1024 ** 3, 1),
                         'total_gb': round(du.total / 1024 ** 3, 1),
                         'pct': round((du.total - du.free) / du.total * 100, 1) if du.total else 0})
        except OSError:
            continue
    return rows

def _dup_norm(text):
    """Lower-case, drop (official video) / [HD] style brackets and 'feat.' tails, keep only letters/digits (any script)."""
    t = (text or '').lower()
    t = re.sub(r'[\(\[][^)\]]*[\)\]]', ' ', t)
    t = re.sub(r'\b(?:feat|ft)\b\.?.*$', ' ', t)
    t = ''.join(ch if unicodedata.category(ch)[0] in 'LMN' else ' ' for ch in t)
    return ' '.join(t.split())

_VERSION_WORDS = re.compile(r'\b(live|remix|acoustic|instrumental|karaoke|cover|reprise|unplugged|lofi|lo fi|slowed|reverb|'
                            r'sped up|mashup|demo|version|edit|extended|radio|unreleased)\b', re.I)
DUP_TRASH_DIR = os.path.join(BASE_DIR, 'duplicates_trash')

def _dup_groups():
    """Groups of audio files that are the same song (same normalised artist + title), with the copy to KEEP chosen.
    Keeper = the complete copy (a conversion that failed leaves a short .mp3 next to the real .m4a), then the one with
    most plays, then .mp3, then the biggest. Groups whose copies look like different versions (live / remix / ...)
    are marked skip and are never touched."""
    items = MediaItem.query.filter_by(media_type='audio').all()
    groups = {}
    for it in items:
        t = _dup_norm(it.title)
        if t:
            groups.setdefault((_dup_norm(it.artist), t), []).append(it)
    out = []
    for members in groups.values():
        if len(members) < 2:
            continue
        infos = []
        for it in members:
            try:
                size = os.path.getsize(it.file_path)
            except OSError:
                size = None
            infos.append({'item': it, 'size': size, 'dur': float(it.duration or 0)})
        present = [i for i in infos if i['size'] is not None]
        versions = {frozenset(w.lower() for w in _VERSION_WORDS.findall(i['item'].title or '')) for i in infos}
        skip = len(present) == 0 or len(versions) > 1
        maxdur = max((i['dur'] for i in present), default=0)
        maxsize = max((i['size'] for i in present), default=0)

        def is_full(i):
            if i['size'] is None:
                return False
            return i['dur'] >= maxdur - 3 if maxdur > 0 else i['size'] >= 0.7 * maxsize

        def rank(i):
            ext = os.path.splitext(i['item'].file_path)[1].lower()
            return (is_full(i), i['item'].play_count or 0, ext == '.mp3', i['size'] or 0)

        keeper = max(infos, key=rank)
        infos.sort(key=lambda i: (i is not keeper, -(i['size'] or 0)))
        out.append({'skip': skip, 'keeper': keeper, 'others': [i for i in infos if i is not keeper], 'files': infos})
    out.sort(key=lambda g: (-len(g['files']), (g['keeper']['item'].artist or '').lower(), (g['keeper']['item'].title or '').lower()))
    return out

@app.route('/api/admin/duplicates')
def admin_duplicates():
    """Lists songs that exist in more than one file and marks which copy would be kept. Changes nothing."""
    require_admin()
    scanned = MediaItem.query.filter_by(media_type='audio').count()
    groups = _dup_groups()
    out, extra_files, wasted, skipped = [], 0, 0, 0
    for g in groups:
        files = []
        for i in g['files']:
            it = i['item']
            files.append({'id': it.id, 'title': it.title, 'artist': it.artist, 'file': os.path.basename(it.file_path),
                          'folder': os.path.dirname(it.file_path),
                          'size_mb': round(i['size'] / 1048576, 1) if i['size'] else None,
                          'duration': round(it.duration) if it.duration else None, 'plays': it.play_count or 0,
                          'keep': i is g['keeper']})
        if g['skip']:
            skipped += 1
        else:
            extra_files += len(g['others'])
            wasted += sum((i['size'] or 0) for i in g['others']) / 1048576
        k = g['keeper']['item']
        out.append({'title': k.title, 'artist': k.artist, 'skip': g['skip'], 'files': files})
    return jsonify({'scanned': scanned, 'groups': len(out), 'extra_files': extra_files, 'skipped_groups': skipped,
                    'wasted_mb': round(wasted, 1), 'items': out[:200]})

def _merge_item_refs(old_id, keep_id):
    """Move everything that points at a duplicate (favorites, playlists, history, daily mixes) to the copy we keep."""
    for f in Favorite.query.filter_by(track_id=old_id).all():
        if Favorite.query.filter_by(user_id=f.user_id, track_id=keep_id).first():
            db.session.delete(f)
        else:
            f.track_id = keep_id
    for pi in PlaylistItem.query.filter_by(track_id=old_id).all():
        if PlaylistItem.query.filter_by(playlist_id=pi.playlist_id, track_id=keep_id).first():
            db.session.delete(pi)
        else:
            pi.track_id = keep_id
    for ps in PlaybackState.query.filter_by(track_id=old_id).all():
        if PlaybackState.query.filter_by(user_id=ps.user_id, track_id=keep_id).first():
            db.session.delete(ps)
        else:
            ps.track_id = keep_id
    PlayEvent.query.filter_by(track_id=old_id).update({'track_id': keep_id})
    for mix in DailyMix.query.all():
        try:
            ids = json.loads(mix.track_ids or '[]')
        except ValueError:
            continue
        if old_id in ids:
            seen, fixed = set(), []
            for x in ids:
                x = keep_id if x == old_id else x
                if x not in seen:
                    seen.add(x); fixed.append(x)
            mix.track_ids = json.dumps(fixed)

@app.route('/api/admin/duplicates/clean', methods=['POST'])
def admin_duplicates_clean():
    """Remove the extra copies marked DELETE by the scan. Files are MOVED to duplicates_trash/ (next to app.py, outside
    the music folder) so a wrong call can be undone; favorites, playlists and play history move to the kept copy."""
    require_admin()
    os.makedirs(DUP_TRASH_DIR, exist_ok=True)
    removed, freed, failed = 0, 0, []
    for g in _dup_groups():
        if g['skip']:
            continue
        keep = g['keeper']['item']
        for info in g['others']:
            it = info['item']
            moved_to = None
            try:
                if info['size'] is not None:
                    moved_to = os.path.join(DUP_TRASH_DIR, f'{it.id}_{os.path.basename(it.file_path)}')
                    shutil.move(it.file_path, moved_to)
                _merge_item_refs(it.id, keep.id)
                keep.play_count = (keep.play_count or 0) + (it.play_count or 0)
                if it.last_played and (not keep.last_played or it.last_played > keep.last_played):
                    keep.last_played = it.last_played
                if not keep.poster_path and it.poster_path:
                    keep.poster_path = it.poster_path
                db.session.delete(it)
                db.session.commit()
                removed += 1
                freed += info['size'] or 0
            except Exception as e:
                db.session.rollback()
                if moved_to and os.path.exists(moved_to) and not os.path.exists(it.file_path):
                    try:
                        shutil.move(moved_to, it.file_path)      # undo: keep file and database in step
                    except OSError:
                        pass
                failed.append(f'{os.path.basename(it.file_path)} ({type(e).__name__})')
                print(f'[duplicates] could not remove {it.file_path}: {e}')
    clear_item_caches()
    return jsonify({'success': True, 'removed': removed, 'freed_mb': round(freed / 1048576, 1),
                    'failed': failed, 'trash': DUP_TRASH_DIR})

# --------------------------------------------------------------------------
# Free permanent public link (Tailscale Funnel: https://your-pc.your-tailnet.ts.net)
# Admin clicks "Generate link" -> we check Tailscale is installed + signed in -> run `tailscale funnel --bg <port>`.
# The address never changes, and Tailscale keeps the funnel on by itself (even after PiFlix restarts).
# --------------------------------------------------------------------------
import atexit
_TS_URL_RE = re.compile(r'https://[A-Za-z0-9.-]+\.ts\.net')
_TS_ACTION_RE = re.compile(r'https://login\.tailscale\.com/[^\s"\']+')
_tunnel = {'proc': None, 'state': 'stopped', 'url': None, 'log': [], 'started': 0.0, 'error': None, 'action_url': None}
_tunnel_lock = threading.Lock()
_ts_cache = {'t': 0.0, 'url': None}


def _local_port():
    return int(os.environ.get('PIFLIX_PORT', 5000))


def _find_tailscale():
    found = shutil.which('tailscale')
    if found:
        return found
    for cand in (r'C:\Program Files\Tailscale\tailscale.exe', r'C:\Program Files (x86)\Tailscale\tailscale.exe',
                 '/usr/bin/tailscale', '/usr/local/bin/tailscale', '/Applications/Tailscale.app/Contents/MacOS/Tailscale'):
        if os.path.exists(cand):
            return cand
    return None


def _ts_kwargs():
    return {'creationflags': 0x08000000} if os.name == 'nt' else {}      # CREATE_NO_WINDOW


def _ts_run(binary, args, timeout=10):
    """Run a tailscale command. Returns (exit code, combined output text)."""
    try:
        r = subprocess.run([binary] + args, capture_output=True, text=True, encoding='utf-8', errors='replace',
                           timeout=timeout, stdin=subprocess.DEVNULL, **_ts_kwargs())
        return r.returncode, ((r.stdout or '') + (r.stderr or '')).strip()
    except subprocess.TimeoutExpired:
        return 124, 'tailscale did not answer in time'
    except OSError as e:
        return 127, str(e)


def _install_hint():
    if os.name == 'nt':
        return ('Install Tailscale from tailscale.com/download (Windows), sign in, then click Generate again. '
                'If it is installed, restart PiFlix so it can find tailscale.exe.')
    return 'Install Tailscale (curl -fsSL https://tailscale.com/install.sh | sh), then run: sudo tailscale up'


def _ts_status(binary):
    """{'ok': bool, 'detail': str, 'dns': 'pc.tailnet.ts.net'} from `tailscale status --json`."""
    rc, out = _ts_run(binary, ['status', '--json'], 8)
    try:
        data = json.loads(out[out.index('{'):])
    except (ValueError, TypeError):
        return {'ok': False, 'detail': out[:200] or 'tailscale status gave no answer', 'dns': ''}
    state = data.get('BackendState') or ''
    dns = ((data.get('Self') or {}).get('DNSName') or '').rstrip('.')
    if state == 'Running':
        return {'ok': True, 'detail': f'Connected as {dns}' if dns else 'Connected', 'dns': dns}
    if state == 'NeedsLogin':
        return {'ok': False, 'detail': 'Tailscale is not signed in. Open the Tailscale tray icon and log in.', 'dns': dns}
    if state == 'Stopped':
        return {'ok': False, 'detail': 'Tailscale is turned off. Click the Tailscale tray icon and connect.', 'dns': dns}
    return {'ok': False, 'detail': f'Tailscale state: {state or "unknown"}', 'dns': dns}


def _ts_current_url(binary, max_age=4.0):
    """The public address if a funnel to PiFlix's port is on right now (cached for a few seconds), else None."""
    now = time.time()
    if now - _ts_cache['t'] < max_age:
        return _ts_cache['url']
    rc, out = _ts_run(binary, ['funnel', 'status'], 8)
    url = None
    m = _TS_URL_RE.search(out)
    if rc == 0 and m and 'funnel on' in out.lower() and f':{_local_port()}' in out:
        url = m.group(0)
    _ts_cache.update(t=now, url=url)
    return url


def _tunnel_checks():
    """Everything the funnel needs. Returns (checks, ready)."""
    checks = []
    binary = _find_tailscale()
    if binary:
        rc, out = _ts_run(binary, ['version'], 6)
        bin_ok, bin_detail = rc == 0, (out.splitlines()[0] if rc == 0 and out else out[:200])
    else:
        bin_ok, bin_detail = False, _install_hint()
    checks.append({'id': 'tailscale', 'label': 'Tailscale installed and working', 'ok': bin_ok, 'detail': bin_detail})

    if bin_ok:
        st = _ts_status(binary)
        signed_ok, signed_detail = st['ok'], st['detail']
    else:
        signed_ok, signed_detail = False, 'Install Tailscale first'
    checks.append({'id': 'signed_in', 'label': 'Tailscale signed in and connected', 'ok': signed_ok, 'detail': signed_detail})

    port = _local_port()
    try:
        with socket.create_connection(('127.0.0.1', port), timeout=2):
            pass
        app_ok, app_detail = True, f'PiFlix is listening on port {port}'
    except OSError:
        app_ok, app_detail = False, f'Nothing is listening on 127.0.0.1:{port} (set PIFLIX_PORT if you changed the port)'
    checks.append({'id': 'app', 'label': 'PiFlix server running', 'ok': app_ok, 'detail': app_detail})

    with _tunnel_lock:
        busy = _tunnel['state'] in ('starting', 'running')
    already = busy or bool(bin_ok and _ts_current_url(binary))
    checks.append({'id': 'free', 'label': 'No link already active', 'ok': not already,
                   'detail': 'A link is already active' if already else 'OK'})
    return checks, all(c['ok'] for c in checks)


def _tunnel_reader(proc):
    """Reads the output of `tailscale funnel --bg`: the public address, or a one-time approval link."""
    try:
        for line in proc.stdout:
            line = line.rstrip()
            if not line:
                continue
            with _tunnel_lock:
                _tunnel['log'].append(line)
                del _tunnel['log'][:-40]
                if _tunnel['proc'] is not proc:
                    continue
                act = _TS_ACTION_RE.search(line)
                if act:
                    _tunnel['action_url'] = act.group(0).rstrip('.,)')
                    _tunnel['error'] = ('Tailscale needs a one-time approval (turn on HTTPS / Funnel). Open the link below, '
                                        'approve it, then wait here: this page updates by itself.')
                m = _TS_URL_RE.search(line)
                if m and 'login.tailscale.com' not in line and not _tunnel['url']:
                    _tunnel['url'] = m.group(0)
    except Exception:
        pass
    finally:
        try:
            proc.wait(timeout=5)
        except Exception:
            pass


def _tunnel_kill_proc(proc):
    if proc and proc.poll() is None:
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass


def _tunnel_snapshot():
    binary = _find_tailscale()
    with _tunnel_lock:
        proc = _tunnel['proc']
        if _tunnel['state'] == 'starting':
            if proc is not None and proc.poll() is not None:                 # the funnel command has finished
                if proc.returncode == 0 and _tunnel['url']:
                    _tunnel.update(state='running', error=None, action_url=None)
                    _ts_cache['t'] = 0.0
                else:
                    last = next((l for l in reversed(_tunnel['log']) if 'login.tailscale.com' not in l), '')
                    _tunnel.update(state='error', error=_tunnel['error'] or last or 'tailscale funnel failed')
            elif time.time() - _tunnel['started'] > (300 if _tunnel['action_url'] else 45):
                _tunnel_kill_proc(proc)
                _tunnel.update(state='error', error=_tunnel['error'] or 'Timed out waiting for Tailscale.')
        state = _tunnel['state']
    if state != 'starting' and binary:
        live = _ts_current_url(binary)                    # also finds a funnel that was started before PiFlix restarted
        with _tunnel_lock:
            if live and _tunnel['state'] != 'starting':
                _tunnel.update(state='running', url=live, error=None, action_url=None)
            elif not live and _tunnel['state'] == 'running':
                _tunnel.update(state='stopped', url=None)
    with _tunnel_lock:
        return {'state': _tunnel['state'], 'url': _tunnel['url'], 'error': _tunnel['error'],
                'action_url': _tunnel['action_url'], 'log': list(_tunnel['log'][-8:])}


@app.route('/api/admin/tunnel/status')
def admin_tunnel_status():
    require_admin()
    checks, ready = _tunnel_checks()
    snap = _tunnel_snapshot()
    snap.update(checks=checks, ready=ready)
    return jsonify(snap)


@app.route('/api/admin/tunnel/start', methods=['POST'])
def admin_tunnel_start():
    require_admin()
    checks, ready = _tunnel_checks()
    if not ready:
        return jsonify({'error': 'Something needed for the link is missing.', 'checks': checks, 'ready': False}), 400
    binary = _find_tailscale()
    cmd = [binary, 'funnel', '--bg', '--yes', str(_local_port())]
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, text=True,
                                encoding='utf-8', errors='replace', bufsize=1, **_ts_kwargs())
    except OSError as e:
        return jsonify({'error': f'Could not start tailscale: {e}', 'checks': checks, 'ready': False}), 500
    with _tunnel_lock:
        _tunnel.update(proc=proc, state='starting', url=None, log=[], started=time.time(), error=None, action_url=None)
    _ts_cache['t'] = 0.0
    threading.Thread(target=_tunnel_reader, args=(proc,), daemon=True).start()
    return jsonify({'started': True})


@app.route('/api/admin/tunnel/stop', methods=['POST'])
def admin_tunnel_stop():
    require_admin()
    binary = _find_tailscale()
    with _tunnel_lock:
        _tunnel_kill_proc(_tunnel['proc'])
        _tunnel.update(proc=None, state='stopped', url=None, error=None, action_url=None)
    if binary:
        _ts_run(binary, ['funnel', 'reset'], 10)          # turn the public address off
    _ts_cache['t'] = 0.0
    return jsonify({'stopped': True})


@app.route('/api/admin/live')
def admin_live():
    require_admin()
    try:
        load = [round(x, 2) for x in os.getloadavg()]
    except (AttributeError, OSError):
        load = None
    now = time.time()
    for uid in [u for u, v in _now_playing.items() if now - v['ts'] > 600]:   # forget stale entries
        _now_playing.pop(uid, None)
    active = [(uid, v) for uid, v in _now_playing.items() if now - v['ts'] <= NOW_PLAYING_WINDOW]
    watching = []
    if active:
        users = {u.id: u for u in User.query.filter(User.id.in_([a[0] for a in active])).all()}
        items = {i.id: i for i in MediaItem.query.filter(MediaItem.id.in_([a[1]['item_id'] for a in active])).all()}
        for uid, v in active:
            u, it = users.get(uid), items.get(v['item_id'])
            if not u or not it:
                continue
            title = it.title
            if it.media_type == 'video' and it.is_series:
                title = f"{it.show_title} S{(it.season_num or 1):02d}E{(it.episode_num or 0):02d}"
            watching.append({'user': u.username, 'kind': 'listening' if it.media_type == 'audio' else 'watching',
                             'title': title, 'artist': it.artist if it.media_type == 'audio' else None,
                             'ago': int(now - v['ts'])})
    return jsonify({
        'cpu_temp_c': _cpu_temp_c(),
        'throttle': _throttle_state(),
        'load': load,
        'cores': os.cpu_count() or 1,
        'memory': _mem_info(),
        'uptime_s': _uptime_seconds(),
        'disks': _disk_list(),
        'active': sorted(watching, key=lambda w: w['user'].lower()),
    })


# --------------------------------------------------------------------------
# Power usage: estimated electricity used by this server (admin page, Power_Usage card)
# A Raspberry Pi has no power meter, so the CPU load is turned into watts with a simple model:
#     watts at the wall = (idle_w + (max_w - idle_w) * cpu% + extra_w) / psu_eff
# The energy is added up in 15-minute buckets (table power_bucket) and written to the database every 5 minutes
# (not every 30 s) so the SD card is not worn out. Defaults are for a Raspberry Pi 3B (about 1.4 W idle, 3.7 W busy).
# A plug-in energy meter is the only way to get an exact number: enter what it shows in the card's settings.
# --------------------------------------------------------------------------
class PowerBucket(db.Model):
    """Energy used in one 15-minute slice. bucket = start of the slice (epoch seconds)."""
    bucket = db.Column(db.Integer, primary_key=True)
    wh = db.Column(db.Float, nullable=False, default=0.0)
    seconds = db.Column(db.Float, nullable=False, default=0.0)
    cpu_seconds = db.Column(db.Float, nullable=False, default=0.0)

class PowerSetting(db.Model):
    key = db.Column(db.String(30), primary_key=True)
    value = db.Column(db.Float, nullable=False)

POWER_SAMPLE_SECONDS = 30
POWER_FLUSH_SECONDS = 300
POWER_BUCKET_SECONDS = 900          # 15 minutes: lines up with local midnight in India (UTC+5:30)
POWER_KEEP_DAYS = 400
POWER_DEFAULTS = {
    'idle_w': 2.7,          # Raspberry Pi 4B bare-board idle, DC watts (about 2.2 with Bluetooth/LEDs switched off)
    'max_w': 6.4,           # Pi 4B with all cores at 100%, DC watts (typically 6.4-7.5)
    'extra_w': 1.5,         # USB flash drive (0.5-1 W) + small 5V fan / LCD (0.5-1 W)
    'psu_eff': 0.82,        # a 5V/3A USB-C wall adapter turns about 80-85% of the mains power into output
    'rate': 11.0,           # rupees per unit (kWh): a realistic MSEDCL Pune household average (total amount / units on YOUR bill)
    'usual_bill': 1500.0,   # usual monthly household bill without the Pi
}
POWER_LIMITS = {'idle_w': (0.0, 50.0), 'max_w': (0.0, 100.0), 'extra_w': (0.0, 200.0),
                'psu_eff': (0.30, 1.0), 'rate': (0.0, 100.0), 'usual_bill': (0.0, 1000000.0)}
_power = {'buf': {}, 'last_t': None, 'last_flush': time.time(), 'now_w': None, 'now_cpu': None,
          'prev_stat': None, 'started': False, 'settings': None}
_power_lock = threading.RLock()

def _power_settings():
    with _power_lock:
        if _power['settings'] is None:
            s = dict(POWER_DEFAULTS)
            try:
                for row in PowerSetting.query.all():
                    if row.key in s:
                        s[row.key] = float(row.value)
            except Exception:
                db.session.rollback()
                return s            # table not ready yet: use the defaults and try again next time
            _power['settings'] = s
        return dict(_power['settings'])

def _power_cpu_percent():
    """CPU use 0-100 since the last call, or None when it cannot be read (psutil is used if installed)."""
    try:
        import psutil
        return float(psutil.cpu_percent(interval=None))
    except ImportError:
        pass
    raw = _read_file('/proc/stat')
    try:
        vals = [int(x) for x in raw.splitlines()[0].split()[1:]]
    except (AttributeError, ValueError, IndexError):
        return None
    idle, total = vals[3] + (vals[4] if len(vals) > 4 else 0), sum(vals)
    prev, _power['prev_stat'] = _power['prev_stat'], (idle, total)
    if not prev or total - prev[1] <= 0:
        return None
    return max(0.0, min(100.0, 100.0 * (1.0 - (idle - prev[0]) / (total - prev[1]))))

def _power_flush():
    with _power_lock:
        _power['last_flush'] = time.time()
        rows = [{'b': b, 'w': v[0], 's': v[1], 'c': v[2]} for b, v in _power['buf'].items()]
        if not rows:
            return
        try:
            db.session.execute(text(
                'INSERT INTO power_bucket (bucket, wh, seconds, cpu_seconds) VALUES (:b, :w, :s, :c) '
                'ON CONFLICT(bucket) DO UPDATE SET wh = wh + excluded.wh, seconds = seconds + excluded.seconds, '
                'cpu_seconds = cpu_seconds + excluded.cpu_seconds'), rows)
            db.session.execute(text('DELETE FROM power_bucket WHERE bucket < :old'),
                               {'old': time.time() - POWER_KEEP_DAYS * 86400})
            db.session.commit()
            _power['buf'].clear()
        except Exception:
            db.session.rollback()   # keep the buffer and try again at the next flush

def _power_sample():
    """One reading (needs an app context for the settings / the flush)."""
    cpu = _power_cpu_percent()
    now = time.time()
    s = _power_settings()
    with _power_lock:
        if cpu is None:
            _power.update(now_cpu=None, now_w=None, last_t=now)
            return
        dc = s['idle_w'] + (s['max_w'] - s['idle_w']) * cpu / 100.0 + s['extra_w']
        w = dc / max(0.3, s['psu_eff'])
        _power.update(now_cpu=cpu, now_w=w)
        last = _power['last_t']
        if last is not None:
            dt = min(now - last, POWER_SAMPLE_SECONDS * 3)      # a gap while PiFlix was stopped is not counted
            if dt > 0:
                e = _power['buf'].setdefault(int(now // POWER_BUCKET_SECONDS) * POWER_BUCKET_SECONDS, [0.0, 0.0, 0.0])
                e[0] += w * dt / 3600.0
                e[1] += dt
                e[2] += cpu * dt
        _power['last_t'] = now
    if now - _power['last_flush'] >= POWER_FLUSH_SECONDS:
        _power_flush()

def _power_start():
    """Start the 30-second sampler once (called at startup and again on the first admin request)."""
    with _power_lock:
        if _power['started']:
            return
        _power['started'] = True
    _power_cpu_percent()            # the first reading is meaningless; this primes it

    def loop():
        while True:
            time.sleep(POWER_SAMPLE_SECONDS)
            try:
                with app.app_context():
                    _power_sample()
            except Exception:
                pass

    def save_on_exit():
        try:
            with app.app_context():
                _power_flush()
        except Exception:
            pass

    threading.Thread(target=loop, name='power-meter', daemon=True).start()
    import atexit
    atexit.register(save_on_exit)

def _power_summary():
    import calendar
    _power_flush()
    s = _power_settings()
    today = datetime.now().date()                       # the Pi's local date (India time)
    dim = calendar.monthrange(today.year, today.month)[1]
    first_needed = min(today.replace(day=1), today - timedelta(days=13))
    since = time.mktime(first_needed.timetuple())
    per_day = {}                                        # date -> [Wh, seconds tracked]
    for r in PowerBucket.query.filter(PowerBucket.bucket >= since).all():
        e = per_day.setdefault(datetime.fromtimestamp(r.bucket).date(), [0.0, 0.0])
        e[0] += r.wh
        e[1] += r.seconds
    first = db.session.query(db.func.min(PowerBucket.bucket)).scalar()

    def kwh(d):
        return per_day.get(d, [0.0, 0.0])[0] / 1000.0

    days = []
    for i in range(13, -1, -1):
        d = today - timedelta(days=i)
        days.append({'date': d.isoformat(), 'kwh': round(kwh(d), 4), 'hours': round(per_day.get(d, [0, 0])[1] / 3600.0, 1)})
    today_kwh = kwh(today)
    today_secs = per_day.get(today, [0.0, 0.0])[1]
    month_kwh = sum(v[0] for d, v in per_day.items() if (d.year, d.month) == (today.year, today.month)) / 1000.0
    # average day = the last (up to 7) complete days with data; before that, extrapolate from today
    full = [kwh(today - timedelta(days=i)) for i in range(1, 8) if per_day.get(today - timedelta(days=i), [0, 0])[1] > 0]
    if full:
        avg_daily = sum(full) / len(full)
    elif today_secs > 600:
        avg_daily = today_kwh / (today_secs / 3600.0) * 24.0
    else:
        avg_daily = 0.0
    projected_kwh = month_kwh + max(avg_daily - today_kwh, 0.0) + avg_daily * (dim - today.day)
    rate, usual = s['rate'], s['usual_bill']
    return {
        'now_w': None if _power['now_w'] is None else round(_power['now_w'], 2),
        'now_cpu': None if _power['now_cpu'] is None else round(_power['now_cpu'], 1),
        'cpu_ok': _power['now_cpu'] is not None,
        'avg_w_today': round(today_kwh * 1000.0 / (today_secs / 3600.0), 2) if today_secs > 60 else None,
        'today_kwh': round(today_kwh, 3), 'today_cost': round(today_kwh * rate, 2),
        'month_kwh': round(month_kwh, 3), 'month_cost': round(month_kwh * rate, 2),
        'avg_daily_kwh': round(avg_daily, 3),
        'projected_kwh': round(projected_kwh, 3), 'projected_cost': round(projected_kwh * rate, 2),
        'vs_bill_pct': round(projected_kwh * rate / usual * 100.0, 2) if usual > 0 else None,
        'tracking_since': datetime.fromtimestamp(first).date().isoformat() if first else None,
        'days': days, 'settings': s,
    }

@app.route('/api/admin/power')
def admin_power():
    require_admin()
    _power_start()
    resp = jsonify(_power_summary())
    resp.headers['Cache-Control'] = 'no-store'
    return resp

@app.route('/api/admin/power/settings', methods=['POST'])
def admin_power_settings():
    require_admin()
    data = request.get_json(silent=True) or {}
    s = dict(POWER_DEFAULTS) if data.get('reset') else _power_settings()
    for key, (lo, hi) in POWER_LIMITS.items():
        if data.get('reset'):
            break
        if key not in data:
            continue
        try:
            v = float(data[key])
        except (TypeError, ValueError):
            continue
        if v == v:                                      # not NaN
            s[key] = max(lo, min(hi, v))
    if s['max_w'] < s['idle_w']:
        s['max_w'] = s['idle_w']
    for k, v in s.items():
        db.session.merge(PowerSetting(key=k, value=v))
    db.session.commit()
    with _power_lock:
        _power['settings'] = s
    return admin_power()


# ---------------------------------------------------------------------------
# Lyrics pipeline (fully automatic): one worker process
#   Gemini (python lyrics_pipeline.py --stage gemini) listens to each song, writes + checks the lyrics and saves the .lrc in metadata/lyrics
#   (+ wiki_data.json): listeners see the lyrics at once. New downloads first, then the rest of the library, a batch at a time.
# ---------------------------------------------------------------------------
import sys as _sys
LP_SCRIPT = os.path.join(BASE_DIR, 'lyrics_pipeline.py')
lp_lock = threading.Lock()
lp_stages = {name: {'proc': None, 'running': False, 'log': [], 'done': 0, 'total': 0, 'started': None,
                    'finished': None, 'exit': None, 'auto': False} for name in ('gemini',)}
_lp_counts_cache = {'t': 0, 'v': None}

def _lyrics_pipeline():
    import lyrics_pipeline
    return lyrics_pipeline

def _lp_app_db():
    with app.app_context():
        return os.path.abspath(db.engine.url.database)

# LRCLIB downloads (lyrics_lrclib.py): the first, fast source. Files go to lyrics_lrclib/, NOT metadata/lyrics; the player shows them until Gemini's
# checked version exists, and lyrics_pipeline.py hands them to Gemini together with the song.
_lrclib_wake = threading.Event()
_lrclib_inflight = set()
_lrclib_status_cache = {'t': 0, 'v': None}
LRCLIB_BATCH = 40           # songs per pass of the background download

def _lrclib_track(item):
    return {'title': item.title or '', 'artist': item.artist or '', 'album': item.album or '', 'duration': item.duration, 'file_path': item.file_path}

def _lrclib_request(item):
    """A listener opened a song without lyrics: ask LRCLIB for just this song in the background. -> True while that is running."""
    base = lyrics_lrclib.song_base(item.file_path)
    if not base or lyrics_lrclib.file_for(base) or lyrics_lrclib.recently_missed(base):
        return False
    with lp_lock:
        if item.id in _lrclib_inflight:
            return True
        _lrclib_inflight.add(item.id)
    track = _lrclib_track(item)
    def work():
        try:
            lyrics_lrclib.fetch_and_save(track)
        except Exception as e:
            print('LRCLIB lookup failed:', e)
        finally:
            with lp_lock:
                _lrclib_inflight.discard(track_id)
    track_id = item.id
    threading.Thread(target=work, daemon=True, name='lrclib-one').start()
    return True

def _lrclib_step():
    """One pass over the library: LRCLIB lyrics for songs that have none yet and that Gemini has not finished. -> lyrics_lrclib.run_pass result."""
    P = _lyrics_pipeline()
    conn = P._state()
    try:
        return lyrics_lrclib.run_pass(_lp_app_db(), LRCLIB_BATCH, skip=lambda t: P._classify(conn, t) == 'completed', log=lambda m: None)
    finally:
        conn.close()

def _lrclib_loop():
    time.sleep(20)
    while True:
        wait = 300                                       # nothing to do: look again in 5 minutes (or at once when new songs arrive)
        try:
            r = _lrclib_step()
            if r['offline']:
                wait = 900
            elif r['saved'] or r['miss'] or r['instrumental']:
                wait = 15                                # a backlog: the next batch follows right away
        except Exception as e:
            print('LRCLIB download pass:', e)
        _lrclib_wake.wait(wait)
        _lrclib_wake.clear()

LP_QUEUE_FILE = os.path.join(app.instance_path, 'lyrics_auto_queue.json')      # ids of songs a download just added, waiting for Gemini
lp_auto = {'retry_after': 0.0, 'attempts': 0, 'message': '', 'backlog_after': 0.0, 'pending_before': 0}
LP_WATCH_MAX = 50           # songs the background scan finds at once: up to this many are queued for lyrics; more is treated as a library import

def _lp_queue_read():
    try:
        with open(LP_QUEUE_FILE, encoding='utf-8') as f:
            return [int(i) for i in json.load(f)]
    except (OSError, ValueError, TypeError):
        return []

def _lp_queue_write(ids):
    os.makedirs(os.path.dirname(LP_QUEUE_FILE), exist_ok=True)
    tmp = LP_QUEUE_FILE + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(sorted(set(int(i) for i in ids)), f)
    os.replace(tmp, LP_QUEUE_FILE)

def _lp_enqueue_new(ids):
    """Called by the download job with the ids of the songs it just added: they go first, before the rest of the library."""
    ids = [int(i) for i in ids or []]
    if not ids:
        return 0
    with lp_lock:
        _lp_queue_write(set(_lp_queue_read()) | set(ids))
        lp_auto.update(retry_after=0.0, attempts=0, message='')
    _lrclib_wake.set()                              # new songs: LRCLIB lyrics for all of them now, they do not wait for Gemini's turn
    return len(ids)

def _lp_snapshot():
    with lp_lock:
        out = {}
        for name, st in lp_stages.items():
            out[name] = {k: (list(st['log'][-80:]) if k == 'log' else st[k]) for k in
                         ('running', 'log', 'done', 'total', 'started', 'finished', 'exit', 'auto')}
        return out

def _lp_after_exit(name, rc, chain_ids):
    """Runs when the worker process has ended (its status still says 'running')."""
    P = _lyrics_pipeline()
    if name == 'gemini':
        if chain_ids is None:                   # a library batch: no progress (limit used up, login trouble) -> wait an hour
            if rc != 0 or P.counts(_lp_app_db())['pending_gemini'] >= lp_auto['pending_before']:
                lp_auto['backlog_after'] = time.time() + 3600
    if name == 'gemini' and chain_ids is not None:
        if rc == 0:
            with lp_lock:
                _lp_queue_write(set(_lp_queue_read()) - set(chain_ids))
                lp_auto.update(attempts=0, message='')
        elif rc == 2:                                       # not logged in / CLI missing: wait for the login, never give up the songs
            with lp_lock:
                lp_auto.update(retry_after=time.time() + 3600, message='Waiting for the Gemini login (CLI login or API key) - fix it in the Gemini box on this card and press Check login; the queue then continues.')
        else:
            with lp_lock:
                lp_auto['attempts'] += 1
                if lp_auto['attempts'] >= 3:
                    _lp_queue_write(set(_lp_queue_read()) - set(chain_ids))
                    lp_auto.update(attempts=0, message='Gave up on the new songs after 3 tries - they are retried automatically later; see the log on the lyrics card.')
                else:
                    lp_auto['retry_after'] = time.time() + 3600
                    lp_auto['message'] = 'The lyrics run did not finish (login or Gemini trouble) - trying again in an hour.'

def _lp_reader(name, proc, chain_ids):
    for line in proc.stdout:
        line = line.rstrip()
        m = re.match(r'PROGRESS (\d+)/(\d+)$', line)
        with lp_lock:
            st = lp_stages[name]
            if m:
                st['done'], st['total'] = int(m.group(1)), int(m.group(2))
            elif line:
                st['log'].append(time.strftime('%H:%M:%S ') + line)
                del st['log'][:-300]
    rc = proc.wait()
    try:
        _lp_after_exit(name, rc, chain_ids)
    except Exception as e:
        print('Lyrics pipeline hand-over error:', e)
    with lp_lock:
        st = lp_stages[name]
        st.update(running=False, proc=None, exit=rc, finished=time.time())
        st['log'].append(time.strftime('%H:%M:%S ') + ('Finished.' if rc == 0 else f'Ended with code {rc} - see the messages above.'))
    _lp_counts_cache['t'] = 0

def _lp_start(name, limit=None, auto=False, ids=None, after=None):
    """Start the worker as its own process. -> (ok, error)."""
    app_db = _lp_app_db()
    with lp_lock:
        if lp_stages[name]['running']:
            return False, 'This stage is already running.'
        lp_stages[name].update(running=True, log=[], done=0, total=0, started=time.time(), finished=None, exit=None, auto=auto)
    cmd = [_sys.executable, '-u', LP_SCRIPT, '--stage', name, '--db', app_db]
    if ids:
        cmd += ['--ids', ','.join(str(int(i)) for i in ids)]
    elif limit:
        cmd += ['--limit', str(int(limit))]
    try:
        proc = subprocess.Popen(cmd, cwd=BASE_DIR, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                text=True, encoding='utf-8', errors='replace', bufsize=1)
    except OSError as e:
        with lp_lock:
            lp_stages[name]['running'] = False
        return False, f'Could not start the worker: {e}'
    with lp_lock:
        lp_stages[name]['proc'] = proc
        if auto:
            note = (f'Automatic run for {len(ids)} new song(s).' if ids else 'Automatic run.')
            lp_stages[name]['log'].append(time.strftime('%H:%M:%S ') + note)
    threading.Thread(target=_lp_reader, args=(name, proc, list(ids) if ids else None), daemon=True, name='lp-' + name).start()
    return True, ''

def _lp_chain_step():
    """One look for work: newly added songs first, then every other library song without checked lyrics, a batch at a time.
    Whatever stops it is written to lp_auto['message'] (shown on the admin card). -> True if it started."""
    queue = _lp_queue_read()
    if time.time() < lp_auto['retry_after']:
        return False
    with lp_lock:
        if lp_stages['gemini']['running']:                      # one run at a time
            return False
    P = _lyrics_pipeline()
    pending = 0
    if not queue:
        if time.time() < lp_auto['backlog_after']:
            return False
        pending = P.counts(_lp_app_db())['pending_gemini']
        if not pending:
            return False
    g = P.gemini_status(live=False)
    if not (g['installed'] and g['logged_in']):
        g = P.gemini_status(live=True)                          # a failed check can be hours old (offline for a moment, a limit): look again
    if not (g['installed'] and g['logged_in']):
        with lp_lock:
            lp_auto.update(retry_after=time.time() + 3600, message='Waiting for Gemini: ' + (g.get('message') or 'not logged in')
                           + ' Fix it in the Gemini box on the lyrics card and press Check login - the queue then continues.')
        return False
    if queue:
        ok, err = _lp_start('gemini', ids=queue, auto=True)
    else:
        lp_auto['pending_before'] = pending
        ok, err = _lp_start('gemini', limit=P.load_settings()['batch_size'], auto=True)
    if not ok and err and 'already running' not in err:
        with lp_lock:
            lp_auto['message'] = err
    return ok

def _lp_kick():
    """Look at the lyrics queue NOW (not after the 30 s timer) and say in the job log what happened."""
    def work():
        try:
            started = _lp_chain_step()
            job_log('Lyrics: ' + ('Gemini started on the new songs.' if started else
                                  (lp_auto['message'] or 'Gemini is busy with other songs - these follow right after.')))
        except Exception as e:
            job_log(f'Lyrics: could not start the lyrics run: {e}')
    threading.Thread(target=work, daemon=True, name='lp-kick').start()

def _lp_request_lyrics(track_id):
    """A listener opened a song that has no lyrics: Gemini is started for just this song, once. -> True while the song is
    queued or being made (the player then asks again a little later), False when nothing can be done (switched off, no Gemini login,
    already tried recently)."""
    try:
        P = _lyrics_pipeline()
        if int(track_id) in set(_lp_queue_read()):
            return True
        if P.track_status(_lp_app_db(), track_id) != 'pending':      # staged / done / failed recently: do not ask Gemini again
            return False
        g = P.gemini_status(live=False)
        if not (g['installed'] and g['logged_in']):
            return False
        if not _lp_enqueue_new([track_id]):
            return False
        threading.Thread(target=_lp_chain_step, daemon=True, name='lp-kick').start()
        return True
    except Exception as e:
        print('Lyrics request:', e)
        return False

def _lp_chain_loop():
    time.sleep(45)
    while True:
        try:
            _lp_chain_step()
        except Exception as e:
            print('Lyrics pipeline queue:', e)
        time.sleep(30)

@app.route('/api/admin/lyrics-pipeline')
def admin_lyrics_pipeline():
    require_admin()
    P = _lyrics_pipeline()
    st = P.status_all(_lp_app_db(), live=False)
    if time.time() - _lp_counts_cache['t'] < 10 and _lp_counts_cache['v']:
        st['counts'] = _lp_counts_cache['v']
    else:
        _lp_counts_cache.update(t=time.time(), v=st['counts'])
    st['stages'] = _lp_snapshot()
    if time.time() - _lrclib_status_cache['t'] > 60 or not _lrclib_status_cache['v']:
        try:
            conn = P._state()
            try:
                _lrclib_status_cache.update(t=time.time(), v=lyrics_lrclib.status(_lp_app_db(), skip=lambda t: P._classify(conn, t) == 'completed'))
            finally:
                conn.close()
        except Exception as e:
            print('LRCLIB status:', e)
    st['lrclib'] = _lrclib_status_cache['v'] or {}
    st['auto'] = {'queued': len(_lp_queue_read()), 'message': lp_auto['message'],
                  'retry_in': max(0, int(lp_auto['retry_after'] - time.time()))}
    return jsonify(st)

@app.route('/api/admin/lyrics-pipeline/stages')
def admin_lyrics_pipeline_stages():
    require_admin()
    return jsonify(_lp_snapshot())

@app.route('/api/admin/lyrics-pipeline/check', methods=['POST'])
def admin_lyrics_pipeline_check():
    """Really test the Gemini login (a one-word question). Takes a few seconds."""
    require_admin()
    P = _lyrics_pipeline()
    what = (request.get_json(silent=True) or {}).get('what')
    if what == 'gemini':
        g = P.gemini_status(live=True)
        if g.get('logged_in'):
            with lp_lock:
                lp_auto.update(retry_after=0.0, attempts=0, message='', backlog_after=0.0)      # login fixed: queued downloads may continue right away
        return jsonify({'gemini': g})
    abort(400)

@app.route('/api/admin/lyrics-pipeline/audit', methods=['GET', 'POST'])
def admin_lyrics_pipeline_audit():
    """GET: which songs have full, synced lyrics (counts + the problem songs, worst first). Reads files only - no Gemini.
    POST {"requeue": true} (optionally "ids": [...]) sends the problem songs through the pipeline again; their current lyrics stay live meanwhile."""
    require_admin()
    P = _lyrics_pipeline()
    if request.method == 'POST':
        body = request.get_json(silent=True) or {}
        if not body.get('requeue'):
            abort(400)
        try:
            queued = P.requeue(_lp_app_db(), body.get('ids'))
        except (TypeError, ValueError):
            return jsonify({'success': False, 'error': 'ids must be a list of song ids.'}), 400
        with lp_lock:
            lp_auto.update(retry_after=0.0, attempts=0, message='', backlog_after=0.0)
        _lp_counts_cache['t'] = 0
        return jsonify({'success': True, 'queued': queued})
    report = P.audit_library(_lp_app_db())
    problems = [r for r in report['songs'] if r['status'] in P.PROBLEMS]
    return jsonify({'summary': report['summary'], 'problems': problems[:200], 'more': max(0, len(problems) - 200)})

@app.route('/api/admin/lyrics-pipeline/gemini-key', methods=['POST'])
def admin_lyrics_pipeline_gemini_key():
    """Add a Gemini API key ({"key": ...}; up to 5, each checked with Google first; stored in ./private/gemini_key.json, owner-only), remove one
    ({"remove": "...ab12", the hint the card shows}) or remove all ({"clear": true}). A key is never sent back to the browser. With keys PiFlix talks to
    Gemini directly instead of using the CLI login, and works on one song per key at the same time."""
    require_admin()
    P = _lyrics_pipeline()
    body = request.get_json(silent=True) or {}
    try:
        if body.get('clear'):
            return jsonify({'success': True, 'gemini': P.clear_gemini_key()})
        if body.get('remove'):
            return jsonify({'success': True, 'gemini': P.remove_gemini_key(body.get('remove'))})
        result = P.save_gemini_key(body.get('key'))
        with lp_lock:
            lp_auto.update(retry_after=0.0, attempts=0, message='', backlog_after=0.0)      # queued downloads may continue right away
        return jsonify({'success': True, 'gemini': result})
    except ValueError as e:
        return jsonify({'success': False, 'error': str(e)}), 400
    except OSError as e:
        return jsonify({'success': False, 'error': f'Could not save the key: {e.strerror or e}'}), 500

@app.route('/api/admin/lyrics-pipeline/settings', methods=['POST'])
def admin_lyrics_pipeline_settings():
    require_admin()
    try:
        return jsonify({'success': True, 'settings': _lyrics_pipeline().save_settings(request.get_json(silent=True) or {})})
    except ValueError as e:
        return jsonify({'success': False, 'error': str(e)}), 400

@app.route('/api/admin/status')
def admin_status():
    require_admin()
    sources = []
    for src in playlist_core.get_sources():
        sources.append({
            'url': src['url'], 'name': src.get('name', src['url']),
            'platform': src.get('platform', ''), 'rows': src.get('count', 0),
            'last_sync': src.get('last_sync'), 'error': src.get('error'),
        })
    master = None
    if os.path.exists(playlist_core.MASTER_CSV):
        unique, to_get, have = downloader_core.plan_downloads(playlist_core.MASTER_CSV)
        master = {'songs': len(unique), 'have': have, 'missing': len(to_get)}
    with job_lock:
        snapshot = dict(job, log=list(job['log'][-30:]))
    keys = playlist_core.get_keys()
    last_all = playlist_core.get_last_sync_all()
    snapshot['sources'] = sources
    snapshot['master'] = master
    snapshot['sync_hours'] = SYNC_HOURS
    snapshot['next_sync'] = (last_all + SYNC_HOURS * 3600) if (last_all and sources) else None
    snapshot['spotify_api'] = bool(keys['spotify_client_id'] and keys['spotify_client_secret'])
    return jsonify(snapshot)

def sync_all_work():
    keys = playlist_core.get_keys()
    try:
        ok, failed = playlist_core.sync_sources(
            keys.get('spotify_client_id'), keys.get('spotify_client_secret'), keys.get('youtube_api_key'),
            allow_scraper=True, log=job_log)
        job_log(f'Sync done: {ok} updated, {failed} failed.')
        res = master_csv.generate_master_csv()
        if res:
            job_log(f'Master CSV updated: {res[1]} unique songs.')
        download_master_and_scan()
    finally:
        playlist_core.set_last_sync_all()

@app.route('/api/admin/cookies')
def admin_cookies_status():
    """YouTube cookies: is a file saved, how many cookies, when the login expires. Never returns cookie values."""
    require_admin()
    import ytdlp_common
    st = ytdlp_common.cookie_status()
    st['https'] = request.is_secure or request.headers.get('X-Forwarded-Proto', '') == 'https'
    return jsonify(st)

@app.route('/api/admin/cookies', methods=['POST'])
def admin_cookies_save():
    """Body {"text": "<contents of cookies.txt>"}. Validated, trimmed to YouTube/Google cookies, saved with mode 600."""
    require_admin()
    import ytdlp_common
    text = (request.get_json(silent=True) or {}).get('text') or ''
    try:
        summary = ytdlp_common.save_cookies(text)
    except ValueError as e:
        return jsonify({'success': False, 'error': str(e)}), 400
    except OSError as e:
        return jsonify({'success': False, 'error': f'Could not write the cookies file: {e.strerror or e}'}), 500
    return jsonify({'success': True, **summary})

@app.route('/api/admin/cookies/test', methods=['POST'])
def admin_cookies_test():
    require_admin()
    import ytdlp_common
    ok, message = ytdlp_common.test_cookies()
    return jsonify({'success': ok, 'message': message})

@app.route('/api/admin/cookies/delete', methods=['POST'])
def admin_cookies_delete():
    require_admin()
    import ytdlp_common
    return jsonify({'success': True, 'removed': ytdlp_common.delete_cookies()})

@app.route('/api/admin/sync', methods=['POST'])
def admin_sync():
    require_admin()
    return jsonify({'started': start_job('sync', sync_all_work)})

@app.route('/api/admin/source/remove', methods=['POST'])
def admin_source_remove():
    require_admin()
    url = ((request.get_json(silent=True) or {}).get('url') or '').strip()
    def work():
        playlist_core.remove_source(url)
        for pl in Playlist.query.filter_by(source_url=playlist_core.canonical_url(url)).all():
            PlaylistItem.query.filter_by(playlist_id=pl.id).delete()
            db.session.delete(pl)
        db.session.commit()
        master_csv.generate_master_csv()
        job_log('Playlist removed. Songs already downloaded were kept.')
    return jsonify({'started': start_job('remove', work)})

def scheduler_loop():
    time.sleep(30)
    while True:
        try:
            due = time.time() - playlist_core.get_last_sync_all() >= SYNC_HOURS * 3600
            if due and playlist_core.get_sources():
                start_job('sync', sync_all_work)  
        except Exception as e:
            print('Scheduler error:', e)
        time.sleep(60)

@app.route('/api/admin/import', methods=['POST'])
def admin_import():
    uid = require_admin().id
    url = ((request.get_json(silent=True) or {}).get('url') or '').strip()
    if not url: return jsonify({'error': 'Please enter a playlist URL.'}), 400
    return jsonify({'started': start_job('import', lambda: import_playlist_work(url, uid))})

@app.route('/api/admin/download', methods=['POST'])
def admin_download():
    require_admin()
    def work():
        master_csv.generate_master_csv()
        download_master_and_scan()
    return jsonify({'started': start_job('download', work)})

@app.route('/api/admin/master', methods=['POST'])
def admin_master():
    require_admin()
    def work():
        res = master_csv.generate_master_csv()
        job_log(f'Master CSV built: {res[1]} unique songs ({res[0] - res[1]} duplicates removed).'
                if res and res[1] else 'No playlists to merge yet.')
    return jsonify({'started': start_job('master', work)})

@app.route('/api/admin/rescan', methods=['POST'])
def admin_rescan():
    require_admin()
    def work():
        r = repair_library(refresh_tags=True)
        job_log(f"Rescan: {r['added']} added, {r['removed']} removed, "
                f"{r['audio_updated']} audio tags updated, {r['posters_fixed']} posters fixed.")
        rebuild_all_user_playlists()
        enrich_video_metadata()
        fetch_audio_metadata()
        analyze_all_audio(job_log)
    return jsonify({'started': start_job('rescan', work)})

# --------------------------------------------------------------------------
# AutoMix: Smart Transition Analysis (ffmpeg Silence Detection)
# --------------------------------------------------------------------------
_CAMELOT_MAJOR = ['8B', '3B', '10B', '5B', '12B', '7B', '2B', '9B', '4B', '11B', '6B', '1B']
_CAMELOT_MINOR = ['5A', '12A', '7A', '2A', '9A', '4A', '11A', '6A', '1A', '8A', '3A', '10A']
_KK_MAJOR = [6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88]
_KK_MINOR = [6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17]

def _estimate_bpm_and_key(file_path, duration):
    """Lightweight BPM and Camelot key estimator using ffmpeg PCM + numpy (if available) or pure Python."""
    try:
        import numpy as np
    except ImportError:
        return None, None
    try:
        sr = 11025
        start_sec = max(0.0, (duration * 0.5) - 20.0) if duration > 45 else 0.0
        r = subprocess.run(
            NICE + ['ffmpeg', '-hide_banner', '-nostats', '-ss', str(round(start_sec, 2)), '-t', '40',
                    '-i', file_path, '-vn', '-ac', '1', '-ar', str(sr), '-f', 's16le', '-'],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=45
        )
        if r.returncode != 0 or len(r.stdout) < sr * 4:
            return None, None
        samples = np.frombuffer(r.stdout, dtype=np.int16).astype(np.float32) / 32768.0
        # 1) BPM via onset energy autocorrelation
        hop = 256
        n_frames = len(samples) // hop
        if n_frames > 64:
            frames = samples[:n_frames * hop].reshape(n_frames, hop)
            energy = np.sqrt(np.mean(frames * frames, axis=1))
            onset = np.maximum(0.0, np.diff(energy))
            onset -= np.mean(onset)
            if np.std(onset) > 1e-6:
                ac = np.correlate(onset, onset, mode='full')[len(onset) - 1:]
                fps = sr / hop
                min_lag = max(1, int(fps * 60.0 / 175.0))
                max_lag = min(len(ac) - 1, int(fps * 60.0 / 68.0))
                if max_lag > min_lag:
                    best_lag = min_lag + int(np.argmax(ac[min_lag:max_lag]))
                    bpm = round(60.0 * fps / best_lag, 1)
                else:
                    bpm = None
            else:
                bpm = None
        else:
            bpm = None

        # 2) Musical Key via pitch-class chroma profile correlation
        win = 4096
        n_win = min(60, len(samples) // win)
        chroma = np.zeros(12, dtype=np.float64)
        if n_win > 0:
            freqs = np.fft.rfftfreq(win, 1.0 / sr)
            valid = (freqs >= 65.0) & (freqs <= 2000.0)
            v_freqs = freqs[valid]
            midi = np.round(69.0 + 12.0 * np.log2(v_freqs / 440.0)).astype(int) % 12
            hann = np.hanning(win)
            for idx in range(n_win):
                seg = samples[idx * win:(idx + 1) * win] * hann
                mag = np.abs(np.fft.rfft(seg))[valid]
                np.add.at(chroma, midi, mag)
        best_corr, best_key = -2.0, '8A'
        if np.std(chroma) > 1e-6:
            maj_p = np.array(_KK_MAJOR, dtype=np.float64)
            min_p = np.array(_KK_MINOR, dtype=np.float64)
            for root in range(12):
                rolled = np.roll(chroma, -root)
                cmaj = np.corrcoef(rolled, maj_p)[0, 1]
                cmin = np.corrcoef(rolled, min_p)[0, 1]
                if cmaj > best_corr:
                    best_corr, best_key = cmaj, _CAMELOT_MAJOR[root]
                if cmin > best_corr:
                    best_corr, best_key = cmin, _CAMELOT_MINOR[root]
        return bpm, best_key
    except Exception:
        return None, None

def analyze_audio_track(item, log=None):
    """Detect intro_end, outro_start, duration, BPM, and Camelot key for AutoMix."""
    if not log: log = print
    if not os.path.exists(item.file_path): return False
    try:
        p = subprocess.run(
            NICE + ['ffprobe', '-v', 'error', '-show_entries', 'format=duration',
             '-of', 'default=nw=1:nk=1', item.file_path],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            encoding='utf-8', errors='replace', timeout=30)
        try:
            duration = float(p.stdout.strip())
        except ValueError:
            log(f"Analysis skipped (could not read duration): {item.title}")
            return False

        item.duration = round(duration, 2)

        # Leading silence -> intro_end (first 18s)
        intro_end = 0.0
        r_in = subprocess.run(
            NICE + ['ffmpeg', '-hide_banner', '-nostats', '-threads', '1', '-vn', '-t', '18',
             '-i', item.file_path,
             '-af', 'silencedetect=noise=-45dB:d=0.4', '-f', 'null', '-'],
            stderr=subprocess.PIPE, encoding='utf-8', errors='replace', timeout=60)
        if r_in.returncode == 0:
            in_starts = [float(x) for x in re.findall(r'silence_start: (-?\d+(?:\.\d+)?)', r_in.stderr)]
            in_ends = [float(x) for x in re.findall(r'silence_end: (-?\d+(?:\.\d+)?)', r_in.stderr)]
            if in_starts and in_starts[0] <= 0.5 and in_ends:
                intro_end = min(15.0, max(0.0, in_ends[0]))

        # Trailing silence -> outro_start (last 30s)
        tail = 30.0
        r = subprocess.run(
            NICE + ['ffmpeg', '-hide_banner', '-nostats', '-threads', '1', '-vn', '-sseof', f'-{tail}',
             '-i', item.file_path,
             '-af', 'silencedetect=noise=-45dB:d=0.5', '-f', 'null', '-'],
            stderr=subprocess.PIPE, encoding='utf-8', errors='replace', timeout=120)
        if r.returncode != 0:
            log(f"ffmpeg failed for {item.title}")
            return False

        offset = max(0.0, duration - tail)
        starts = [float(x) + offset for x in re.findall(r'silence_start: (-?\d+(?:\.\d+)?)', r.stderr)]
        ends   = [float(x) + offset for x in re.findall(r'silence_end: (-?\d+(?:\.\d+)?)', r.stderr)]

        outro_start = duration
        if starts:
            last = starts[-1]
            reaches_end = len(ends) < len(starts) or ends[-1] >= duration - 0.5
            if reaches_end and duration - last < 20:
                outro_start = max(0.0, last)

        bpm, musical_key = _estimate_bpm_and_key(item.file_path, duration)
        if bpm:
            item.bpm = bpm
        if musical_key:
            item.musical_key = musical_key
        item.intro_end = round(intro_end, 2)
        item.outro_start = round(outro_start, 2)
        item.analyzed = True
        db.session.commit()
        return True
    except Exception as e:
        log(f"Analysis failed for {item.title}: {e}")
        return False

# --------------------------------------------------------------------------
# Volume normalization: measure how loud each song is so the player can level them out
# --------------------------------------------------------------------------
_loud_lock = threading.Lock()      # one ffmpeg measurement at a time (Raspberry Pi friendly)
_loud_failed = {}                  # track id -> when the last measurement failed (not retried for an hour)

def measure_loudness(item, log=None):
    """Store the integrated loudness (LUFS) and peak (dBFS) of one audio file. Returns True if the track has a value."""
    log = log or (lambda m: None)
    with _loud_lock:
        db.session.refresh(item)                       # another thread may have measured it while we waited
        if item.loudness is not None:
            return True
        if not os.path.exists(item.file_path):
            return False
        try:
            r = subprocess.run(
                NICE + ['ffmpeg', '-hide_banner', '-nostats', '-threads', '1', '-vn', '-i', item.file_path,
                        '-af', 'ebur128=peak=true:framelog=verbose', '-f', 'null', '-'],
                stderr=subprocess.PIPE, encoding='utf-8', errors='replace', timeout=240)
            tail = r.stderr.rsplit('Summary:', 1)[-1]
            m_i = re.search(r'\bI:\s*(-?\d+(?:\.\d+)?)\s*LUFS', tail)
            m_p = re.search(r'Peak:\s*(-?\d+(?:\.\d+)?)\s*dBFS', tail)
            if r.returncode != 0 or not m_i:
                raise RuntimeError('no loudness in ffmpeg output')
            lufs = float(m_i.group(1))
            item.loudness = -14.0 if lufs < -50 else round(lufs, 1)     # a silent track: leave its volume alone
            item.peak_db = round(float(m_p.group(1)), 1) if m_p else None
            db.session.commit()
            _loud_failed.pop(item.id, None)
            return True
        except Exception as e:
            db.session.rollback()
            _loud_failed[item.id] = time.time()
            log(f"Loudness measurement failed for {item.title}: {e}")
            return False

def measure_all_loudness(log=None, polite=False):
    log = log or job_log
    pending = [i for i in MediaItem.query.filter_by(media_type='audio').filter(MediaItem.loudness.is_(None)).order_by(MediaItem.id).all()
               if time.time() - _loud_failed.get(i.id, 0) > 3600]
    if not pending:
        return
    log(f"Measuring volume levels for {len(pending)} audio tracks...")
    done = 0
    for item in pending:
        if polite and someone_listening():
            log("Someone is listening - volume analysis paused, will continue later.")
            break
        if measure_loudness(item, log):
            done += 1
        time.sleep(1.0 if polite else 0.2)
    log(f"Volume analysis finished for {done} tracks.")

@app.route('/api/loudness/<int:item_id>', methods=['POST'])
def api_loudness(item_id):
    """Measure one track right now (used by the player for songs the background scan has not reached yet)."""
    if not approved_user(): return abort(403)
    item = db.session.get(MediaItem, item_id)
    if not item or item.media_type != 'audio':
        return jsonify({'error': 'Track not found'}), 404
    if item.loudness is None and time.time() - _loud_failed.get(item.id, 0) > 3600:
        measure_loudness(item)
    return jsonify({'loudness': item.loudness, 'peak_db': item.peak_db})

def analyze_all_audio(log=None, force=False, polite=False):
    log = log or job_log
    if force:
        MediaItem.query.filter_by(media_type='audio').update({'analyzed': False, 'loudness': None, 'peak_db': None})
        db.session.commit()
    items = MediaItem.query.filter_by(media_type='audio', analyzed=False).all()
    if not items:
        log("No pending audio tracks to analyze.")
        measure_all_loudness(log, polite=polite)
        return
    log(f"Starting smart transition analysis for {len(items)} audio tracks...")
    analyzed_count = 0
    for item in items:
        if polite and someone_listening():
            log("Someone is listening - analysis paused, will continue later.")
            break
        if analyze_audio_track(item, log):
            analyzed_count += 1
        time.sleep(0.2 if not polite else 1.0)
    log(f"Finished. Analyzed {analyzed_count} tracks for transition points.")
    measure_all_loudness(log, polite=polite)

@app.route('/api/admin/analyze', methods=['POST'])
def admin_analyze():
    require_admin()
    force = request.args.get('force') == '1'
    return jsonify({'started': start_job('analyze', lambda: analyze_all_audio(job_log, force=force))})

@app.route('/api/music/analyze', methods=['POST'])
def analyze_music():
    require_member()
    data = request.get_json(silent=True) or {}
    track_id = data.get('track_id')
    if not track_id:
        return jsonify({"error": "No track ID provided"}), 400
    item = db.session.get(MediaItem, track_id)
    if not item or item.media_type != 'audio':
        return jsonify({"error": "Track not found"}), 404

    if not item.analyzed and os.path.exists(item.file_path):
        analyze_audio_track(item, log=lambda m: None)

    duration = item.duration or 180.0
    return jsonify({
        "track_id": track_id,
        "bpm": item.bpm,
        "musical_key": item.musical_key,
        "intro_end": item.intro_end if item.intro_end is not None else 0.0,
        "outro_start": item.outro_start if item.outro_start is not None else max(0.0, duration - 8.0),
        "duration": duration,
        "analyzed": item.analyzed
    })

def _camelot_compatible(k1, k2):
    if not k1 or not k2:
        return True
    try:
        n1, m1 = int(k1[:-1]), k1[-1].upper()
        n2, m2 = int(k2[:-1]), k2[-1].upper()
        if k1 == k2:
            return True
        if n1 == n2 and m1 != m2:
            return True
        if m1 == m2 and ((n1 % 12) + 1 == n2 or (n2 % 12) + 1 == n1):
            return True
    except Exception:
        return True
    return False

_GENRE_SYNONYMS = {
    'hip hop': 'hip-hop', 'hiphop': 'hip-hop', 'rap': 'hip-hop', 'hip-hop/rap': 'hip-hop',
    'rnb': 'r&b', 'rhythm and blues': 'r&b', 'rnb/soul': 'r&b',
    'electronica': 'electronic', 'edm': 'electronic', 'electro': 'electronic',
    'filmi': 'bollywood', 'hindi film': 'bollywood', 'indian film': 'bollywood', 'bollywood music': 'bollywood',
    'indie pop': 'indie', 'indie rock': 'indie', 'alternative': 'alternative rock',
    'lofi': 'lo-fi', 'lo fi': 'lo-fi',
}


def _genre_tokens(raw):
    """'Pop; Hip-Hop/Rap' -> {'pop', 'hip-hop'}  (lower-cased, split on ; / , |, common spellings merged)."""
    g = (raw or '').lower()
    g = re.sub(r"r\s*(?:&|and|'n'|n)\s*b\b", 'rnb', g)
    out = set()
    for part in re.split(r'[;/,|]', g):
        part = re.sub(r'\s+', ' ', part).strip()
        if part and part not in ('unknown', 'other', 'misc'):
            out.add(_GENRE_SYNONYMS.get(part, part))
    return out


def _vibe_penalty(a, b):
    """How different two tracks feel (0 = same vibe). Genre tag first, then language, then artist/album."""
    ga, gb = _genre_tokens(getattr(a, 'genre', None)), _genre_tokens(getattr(b, 'genre', None))
    if ga and gb:
        pen = 20.0 * (1.0 - len(ga & gb) / len(ga | gb))      # 0 identical genres ... 20 nothing in common
    else:
        pen = 10.0                                             # genre unknown on one side: neutral
    la, lb = (getattr(a, 'language', None) or '').lower(), (getattr(b, 'language', None) or '').lower()
    if la and lb and la != lb:
        pen += 8.0                                             # Hindi vs English etc. rarely feels the same
    if a.artist and a.artist == b.artist and a.artist != 'Unknown Artist':
        pen -= 6.0
    if a.album and a.album == b.album and a.album != 'Unknown Album':
        pen -= 2.0
    return pen


def _fold_bpm_diff(a, b):
    """BPM distance that treats half/double time as close (used by AutoMix only)."""
    return min(abs(a - b), abs(a * 2 - b), abs(a - b * 2))


def _mix_order(seed, pool, limit, vibe=False):
    """Greedy chain: always pick the unused track closest to the previous one.
    vibe=False -> AutoMix scoring (BPM + key + album penalty), unchanged.
    vibe=True  -> genre / language / artist similarity (_vibe_penalty), lightly anchored to the
                  seed so a long chain does not drift away; random jitter rotates equal matches."""
    import random
    ordered = [seed]
    cur = seed
    used = {seed.id}
    while len(ordered) < limit and len(used) <= len(pool):
        best, best_score = None, 1e9
        for cand in pool:
            if cand.id in used:
                continue
            if not vibe:
                both_bpm = bool(cand.bpm and cur.bpm)
                bpm_diff = abs((cand.bpm or 120.0) - (cur.bpm or 120.0)) if both_bpm else 8.0
                key_pen = 0.0 if _camelot_compatible(cur.musical_key, cand.musical_key) else 18.0
                album_pen = 6.0 if (cand.album and cur.album and cand.album == cur.album) else 0.0
                score = bpm_diff + key_pen + album_pen
            else:
                score = _vibe_penalty(cur, cand) + 0.5 * _vibe_penalty(seed, cand) + random.random() * 3.0
                if len(ordered) >= 2 and cand.artist and cand.artist == ordered[-1].artist == ordered[-2].artist:
                    score += 15.0                             # no long runs of one artist
            if score < best_score:
                best, best_score = cand, score
        if not best:
            break
        ordered.append(best)
        used.add(best.id)
        cur = best
    return ordered


@app.route('/api/mix/seed/<int:track_id>')
def api_mix_seed(track_id):
    require_member()
    seed = db.session.get(MediaItem, track_id)
    if not seed or seed.media_type != 'audio':
        abort(404)
    limit = max(5, min(request.args.get('n', 25, type=int), 60))
    vibe = request.args.get('mode') == 'vibe'
    exclude = set()
    for part in (request.args.get('exclude') or '').split(',')[:400]:   # ids already in the player's queue
        part = part.strip()
        if part.isdigit():
            exclude.add(int(part))
    pool = [m for m in MediaItem.query.filter_by(media_type='audio').all()
            if m.id != seed.id and m.id not in exclude and exists_cached(m.file_path)]
    ordered = _mix_order(seed, pool, limit, vibe=vibe)
    return jsonify([{
        'id': i.id, 'title': i.title, 'media_type': i.media_type, 'artist': i.artist,
        'album': i.album, 'is_available': True, 'poster': generate_poster_url(i),
        'loudness': i.loudness, 'peak_db': i.peak_db, 'bpm': i.bpm, 'musical_key': i.musical_key, 'intro_end': i.intro_end,
        'outro_start': i.outro_start, 'analyzed': i.analyzed, 'duration': i.duration
    } for i in ordered])

@app.route('/api/admin/fetch_audio_meta', methods=['POST'])
def admin_fetch_audio_meta():
    require_admin()
    def work():
        fetch_audio_metadata(retry_not_found=True)
    return jsonify({'started': start_job('audio_meta', work)})

@app.route('/api/library/refresh', methods=['POST'])
def library_refresh():
    require_member()
    return jsonify(repair_library())

@app.route('/api/sync-metadata', methods=['POST'])
def manual_metadata_sync():
    require_member()
    updated_count = apply_audio_metadata_from_cache(log=print)
    return jsonify({"status": "success", "updated_tracks": updated_count})

def require_member():
    user = approved_user()
    if not user: abort(403)
    return user

@app.route('/api/me/mode', methods=['POST'])
def set_my_mode():
    """Save the user's current mode and/or the list of modes they use. Body: {"mode": "audio"} and/or {"enabled": ["audio", "books"]}."""
    user = require_member()
    data = request.get_json(silent=True) or {}
    if 'enabled' in data:
        raw = data.get('enabled')
        if not isinstance(raw, list):
            return jsonify({'success': False, 'error': 'enabled must be a list'}), 400
        enabled = [m for m in PF_MODES if m in raw]
        if not enabled:
            return jsonify({'success': False, 'error': 'Pick at least one mode.'}), 400
        user.enabled_modes = ','.join(enabled)
    enabled, _ = user_modes(user)
    if 'mode' in data:
        m = data.get('mode')
        if m != 'all' and m not in enabled:
            return jsonify({'success': False, 'error': 'That mode is not enabled for you.'}), 400
        user.ui_mode = m
    elif user.ui_mode in PF_MODES and user.ui_mode not in enabled:
        user.ui_mode = 'all'
    db.session.commit()
    return jsonify({'success': True, 'mode': user.ui_mode, 'enabled': enabled})

@app.route('/add')
def add_music_page():
    user = get_current_user()
    if not user: return redirect(url_for('index'))
    require_admin()
    return render_template('index.html', page='add_music', current_user=user)

@app.route('/api/music/status')
def music_status():
    user = require_member()
    sources = [{'name': s.get('name', s['url']), 'platform': s.get('platform', ''),
                'rows': s.get('count', 0)}
               for s in playlist_core.get_sources() if user.id in s.get('owners', [])]
    master = None
    if os.path.exists(playlist_core.MASTER_CSV):
        unique, to_get, have = downloader_core.plan_downloads(playlist_core.MASTER_CSV)
        master = {'songs': len(unique), 'have': have, 'missing': len(to_get)}
    with job_lock:
        snap = dict(job, log=list(job['log'][-30:]))
    snap['sources'] = sources
    snap['master'] = master
    return jsonify(snap)

@app.route('/api/music/import', methods=['POST'])
def music_import():
    user = require_member()
    uid = user.id
    url = ((request.get_json(silent=True) or {}).get('url') or '').strip()
    if not url: return jsonify({'error': 'Please enter a playlist URL.'}), 400
    return jsonify({'started': start_job('import', lambda: import_playlist_work(url, uid))})

@app.route('/api/music/download', methods=['POST'])
def music_download():
    require_admin()
    def work():
        master_csv.generate_master_csv()
        download_master_and_scan()
    return jsonify({'started': start_job('download', work)})

playlist_lock = threading.Lock()

def audio_files_by_name():
    return {os.path.basename(m.file_path).casefold(): m.id
            for m in MediaItem.query.filter_by(media_type='audio').all()}

def build_user_playlist(user_id, name, csv_path, source_url, by_file=None):
    rows = playlist_core.read_playlist_csv(csv_path)
    if by_file is None:
        by_file = audio_files_by_name()
    key = playlist_core.canonical_url(source_url)
    pl = Playlist.query.filter_by(user_id=user_id, source_url=key).first()
    if not pl:
        pl = Playlist(user_id=user_id, name=name, source_url=key)
        db.session.add(pl)
        db.session.flush()
    pl.name = name
    PlaylistItem.query.filter_by(playlist_id=pl.id).delete()
    seen, pos = set(), 0
    for row in rows:
        fname = downloader_core.track_filename(row).casefold() + '.mp3'
        tid = by_file.get(fname)
        if tid and tid not in seen:
            seen.add(tid)
            db.session.add(PlaylistItem(playlist_id=pl.id, track_id=tid, position=pos))
            pos += 1
    db.session.commit()
    return pl


def rebuild_all_user_playlists():
    with playlist_lock:
        by_file = audio_files_by_name()
        for src in playlist_core.get_sources():
            csv_path = playlist_core.source_csv_path(src)
            if not csv_path:
                continue
            for uid in src.get('owners', []):
                if db.session.get(User, uid):
                    build_user_playlist(uid, src.get('name', 'Playlist'), csv_path, src['url'], by_file)

@app.route('/api/playlists')
def api_playlists():
    user = require_member()
    pls = Playlist.query.filter_by(user_id=user.id).order_by(Playlist.name).all()
    out = []
    for p in pls:
        rows = (db.session.query(MediaItem)
                .join(PlaylistItem, PlaylistItem.track_id == MediaItem.id)
                .filter(PlaylistItem.playlist_id == p.id)
                .order_by(PlaylistItem.position).all())
        posters = []
        for t in rows:
            u = generate_poster_url(t)
            if u and u not in posters:
                posters.append(u)
            if len(posters) >= 4:
                break
        out.append({'id': p.id, 'name': p.name, 'count': len(rows), 'posters': posters})
    return jsonify(out)

@app.route('/api/playlists/<int:pl_id>')
def api_playlist_tracks(pl_id):
    user = require_member()
    pl = db.session.get(Playlist, pl_id)
    if not pl or pl.user_id != user.id:
        abort(404)
    rows = (db.session.query(MediaItem)
            .join(PlaylistItem, PlaylistItem.track_id == MediaItem.id)
            .filter(PlaylistItem.playlist_id == pl.id)
            .order_by(PlaylistItem.position).all())
    return jsonify({'id': pl.id, 'name': pl.name, 'tracks': [
        {'id': t.id, 'title': t.title, 'media_type': t.media_type, 'artist': t.artist,
         'album': t.album, 'is_available': exists_cached(t.file_path),
         'poster': generate_poster_url(t), 'duration': t.duration,
         'loudness': t.loudness, 'peak_db': t.peak_db, 'bpm': t.bpm, 'musical_key': t.musical_key, 'outro_start': t.outro_start, 'analyzed': t.analyzed
        } for t in rows]})

@app.route('/api/playlists/<int:pl_id>/remove', methods=['POST'])
def api_playlist_remove_track(pl_id):
    user = require_member()
    pl = db.session.get(Playlist, pl_id)
    if not pl or pl.user_id != user.id:
        abort(404)
    data = request.get_json(silent=True) or {}
    track_id = data.get('track_id')
    if not track_id:
        return jsonify({'success': False, 'error': 'track_id required'}), 400
    PlaylistItem.query.filter_by(playlist_id=pl.id, track_id=track_id).delete()
    rem = PlaylistItem.query.filter_by(playlist_id=pl.id).order_by(PlaylistItem.position).all()
    for idx, item in enumerate(rem):
        item.position = idx
    db.session.commit()
    return jsonify({'success': True})

@app.route('/api/playlists/<int:pl_id>/delete', methods=['POST'])
def api_playlist_delete(pl_id):
    user = require_member()
    pl = db.session.get(Playlist, pl_id)
    if not pl or pl.user_id != user.id:
        abort(404)
    url = pl.source_url
    PlaylistItem.query.filter_by(playlist_id=pl.id).delete()
    db.session.delete(pl)
    db.session.commit()
    if url:
        left = playlist_core.remove_source_owner(url, user.id)
        if left == 0:
            playlist_core.remove_source(url)
            master_csv.generate_master_csv()
    return jsonify({'success': True})

# --------------------------------------------------------------------------
# Smart playlists: built on demand from each user's own play history (PlayEvent)
# --------------------------------------------------------------------------
SMART_LIMIT = 500              # most rows a smart playlist returns
MOST_PLAYED_SIZE = 50
DAILY_MIX_SIZE = 40
DAILY_MIX_FAMILIAR = 0.6       # share of the mix taken from favourites / songs you play often
REDISCOVER_AFTER_DAYS = 30     # a song counts as "not heard lately" after this long


def _month_start_utc():
    """First moment of the current month in the Pi's local timezone, as a naive UTC datetime."""
    local = datetime.now().astimezone().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return local.astimezone(timezone.utc).replace(tzinfo=None)


def _smart_never_played(user, limit):
    heard = select(PlayEvent.track_id).where(PlayEvent.user_id == user.id)
    q = MediaItem.query.filter(MediaItem.media_type == 'audio', ~MediaItem.id.in_(heard))
    total = q.count()
    rows = q.order_by(MediaItem.artist, MediaItem.album, MediaItem.title).limit(limit).all()
    return [(m, None) for m in rows], total


def _smart_most_played_month(user, limit):
    plays = db.func.count(PlayEvent.id)
    rows = (db.session.query(MediaItem, plays)
            .join(PlayEvent, PlayEvent.track_id == MediaItem.id)
            .filter(PlayEvent.user_id == user.id, PlayEvent.played_at >= _month_start_utc(),
                    MediaItem.media_type == 'audio')
            .group_by(MediaItem.id)
            .order_by(plays.desc(), db.func.max(PlayEvent.played_at).desc())
            .limit(MOST_PLAYED_SIZE).all())
    return [(m, n) for m, n in rows[:limit]], len(rows)


def _pick_daily_mix(rng, library, plays, last, liked, cutoff, is_available):
    """Pure selection logic (no database), so it can be tested on its own.
    library: {track_id: (artist_lowercase, file_path)}; plays: {track_id: count}; last: {track_id: last played};
    liked: set of favourite ids. Returns track ids in play order: ~60% songs you know (favourites, weighted by plays)
    + ~40% songs you have not heard lately, shuffled, with the same artist kept apart where possible."""
    ids = sorted(library)                                    # sorted, so the seeded shuffles are repeatable
    familiar = [i for i in ids if i in liked or plays.get(i, 0) >= 2]
    familiar_set = set(familiar)
    fresh = [i for i in ids if i not in familiar_set and (i not in last or last[i] < cutoff)]
    fresh_set = set(fresh)
    rest = [i for i in ids if i not in familiar_set and i not in fresh_set]
    familiar.sort(key=lambda i: rng.random() ** (1.0 / (1 + plays.get(i, 0) + (3 if i in liked else 0))), reverse=True)
    rng.shuffle(fresh)
    rng.shuffle(rest)

    picked, seen = [], set()
    def take(pool, n):
        got = 0
        for i in pool:
            if got >= n:
                break
            if i in seen or not is_available(library[i][1]):
                continue
            seen.add(i); picked.append(i); got += 1

    want_familiar = round(DAILY_MIX_SIZE * DAILY_MIX_FAMILIAR)
    take(familiar, want_familiar)
    take(fresh, DAILY_MIX_SIZE - want_familiar)
    take(familiar, DAILY_MIX_SIZE - len(picked))             # top up whichever side came up short
    take(fresh, DAILY_MIX_SIZE - len(picked))
    take(rest, DAILY_MIX_SIZE - len(picked))

    rng.shuffle(picked)
    def artist_of(i):
        a = library[i][0]
        return None if a in ('', 'unknown artist') else a
    ordered, left = [], picked[:]
    while left:
        prev = artist_of(ordered[-1]) if ordered else None
        nxt = next((i for i in left if artist_of(i) is None or artist_of(i) != prev), left[0])
        ordered.append(nxt)
        left.remove(nxt)
    return ordered


def _build_daily_mix(user, day):
    rng = random.Random(f'piflix-mix-{user.id}-{day}')       # same user + same day -> same mix
    library = {i: ((artist or '').strip().lower(), path) for i, artist, path in
               db.session.query(MediaItem.id, MediaItem.artist, MediaItem.file_path)
               .filter(MediaItem.media_type == 'audio')}
    if not library:
        return []
    plays, last = {}, {}
    for tid, n, latest in (db.session.query(PlayEvent.track_id, db.func.count(PlayEvent.id), db.func.max(PlayEvent.played_at))
                           .filter(PlayEvent.user_id == user.id).group_by(PlayEvent.track_id)):
        plays[tid], last[tid] = n, latest
    liked = {f.track_id for f in Favorite.query.filter_by(user_id=user.id)}
    cutoff = _utcnow() - timedelta(days=REDISCOVER_AFTER_DAYS)
    return _pick_daily_mix(rng, library, plays, last, liked, cutoff, exists_cached)


def _smart_daily_mix(user, limit):
    day = datetime.now().date().isoformat()
    row = DailyMix.query.filter_by(user_id=user.id, day=day).first()
    if row:
        ids = json.loads(row.track_ids)
    else:
        ids = _build_daily_mix(user, day)
        if ids:                                              # an empty library is not stored, so tomorrow's mix is not blank
            db.session.add(DailyMix(user_id=user.id, day=day, track_ids=json.dumps(ids)))
            DailyMix.query.filter(DailyMix.user_id == user.id, DailyMix.day < day).delete(synchronize_session=False)
            try:
                db.session.commit()
            except IntegrityError:                           # two requests built it at once: keep the first
                db.session.rollback()
                row = DailyMix.query.filter_by(user_id=user.id, day=day).first()
                if row:
                    ids = json.loads(row.track_ids)
    by_id = {m.id: m for m in MediaItem.query.filter(MediaItem.id.in_(ids)).all()} if ids else {}
    items = [by_id[i] for i in ids if i in by_id]            # songs removed since this morning are skipped
    return [(m, None) for m in items[:limit]], len(items)


# slug -> (name, description, builder). Add a new smart playlist by adding one line here and one builder above.
SMART_PLAYLISTS = {
    'daily-mix': (lambda: 'Daily Mix',
                  'New every day: songs you love plus ones you have not heard lately',
                  _smart_daily_mix),
    'never-played': (lambda: 'Never Played',
                     'Songs you have not played yet',
                     _smart_never_played),
    'most-played-month': (lambda: f"Most Played in {datetime.now().strftime('%B')}",
                          'Your top tracks since the 1st of the month',
                          _smart_most_played_month),
}


def _smart_track_json(m, plays=None):
    d = {'id': m.id, 'title': m.title, 'media_type': m.media_type, 'artist': m.artist,
         'album': m.album, 'is_available': exists_cached(m.file_path),
         'poster': generate_poster_url(m), 'duration': m.duration,
         'loudness': m.loudness, 'peak_db': m.peak_db, 'bpm': m.bpm, 'musical_key': m.musical_key, 'outro_start': m.outro_start, 'analyzed': m.analyzed}
    if plays is not None:
        d['plays'] = plays
    return d


@app.route('/api/smart')
def api_smart_list():
    user = require_member()
    out = []
    for slug, (name, desc, build) in SMART_PLAYLISTS.items():
        rows, total = build(user, 12)
        posters = []
        for m, _ in rows:
            u = generate_poster_url(m)
            if u and u not in posters:
                posters.append(u)
            if len(posters) >= 4:
                break
        out.append({'slug': slug, 'name': name(), 'description': desc, 'count': total,
                    'posters': posters, 'poster': posters[0] if posters else None})
    return jsonify(out)


@app.route('/api/smart/<slug>')
def api_smart_tracks(slug):
    user = require_member()
    entry = SMART_PLAYLISTS.get(slug)
    if not entry:
        abort(404)
    name, desc, build = entry
    rows, total = build(user, SMART_LIMIT)
    return jsonify({'slug': slug, 'name': name(), 'description': desc, 'total': total,
                    'tracks': [_smart_track_json(m, n) for m, n in rows]})


def ensure_columns():
    wanted = {'year': 'INTEGER', 'overview': 'TEXT', 'poster_path': 'VARCHAR(500)',
              'tmdb_id': 'INTEGER', 'meta_tried': 'BOOLEAN DEFAULT 0',
              'optimized_path': 'VARCHAR(500)',
              'bpm': 'FLOAT', 'musical_key': 'VARCHAR(4)',
              'intro_end': 'FLOAT', 'outro_start': 'FLOAT',
              'analyzed': 'BOOLEAN DEFAULT 0',
              'is_series': 'BOOLEAN DEFAULT 0',
              'show_title': 'VARCHAR(255)',
              'season_num': 'INTEGER',
              'episode_num': 'INTEGER',
              'duration': 'FLOAT',
              'loudness': 'FLOAT', 'peak_db': 'FLOAT',
              'genre': 'VARCHAR(200)', 'language': 'VARCHAR(40)'}
    with db.engine.begin() as con:
        have = {row[1] for row in con.execute(text('PRAGMA table_info(media_item)'))}
        for col, kind in wanted.items():
            if col not in have:
                con.execute(text(f'ALTER TABLE media_item ADD COLUMN {col} {kind}'))
        have_ps = {row[1] for row in con.execute(text('PRAGMA table_info(playback_state)'))}
        ps_wanted = {'watched': 'BOOLEAN DEFAULT 0', 'duration_seconds': 'FLOAT DEFAULT 0'}
        if have_ps:
            for col, kind in ps_wanted.items():
                if col not in have_ps:
                    con.execute(text(f'ALTER TABLE playback_state ADD COLUMN {col} {kind}'))
        # per-user modes (Movies / Music / Ebooks)
        have_u = {row[1] for row in con.execute(text('PRAGMA table_info("user")'))}
        if have_u:
            for col, kind in {'ui_mode': 'VARCHAR(10)', 'enabled_modes': 'VARCHAR(40)'}.items():
                if col not in have_u:
                    con.execute(text(f'ALTER TABLE "user" ADD COLUMN {col} {kind}'))

_meta_retry_at = {}                  
META_RETRY_SECONDS = 6 * 3600        

def enrich_video_metadata(log=None, force=False):
    log = log or job_log
    key = movie_core.get_tmdb_key()
    if force:
        _meta_retry_at.clear()
    now = time.time()
    items = [i for i in MediaItem.query.filter_by(media_type='video').all()
             if (not i.meta_tried or not resolve_poster(i)) and _meta_retry_at.get(i.id, 0) <= now]
    if not items:
        return
    log(f"Looking up {len(items)} video(s) on {'TMDB + JustWatch' if key else 'JustWatch (no TMDB key set)'}...")
    for item in items:
        try:
            meta = movie_core.lookup_metadata(os.path.basename(item.file_path), key, log=log)
        except Exception as e:
            log(f'Metadata lookup failed for {item.title}: {e}')
            _meta_retry_at[item.id] = time.time() + META_RETRY_SECONDS
            continue
        time.sleep(1)
        if meta and (meta.get('poster_path') or meta.get('overview')):
            item.title = meta['title'] or item.title
            item.year = meta['year'] or item.year
            item.overview = meta['overview'] or item.overview
            item.tmdb_id = meta['tmdb_id'] or item.tmdb_id
            item.poster_path = meta['poster_path'] or item.poster_path
            item.meta_tried = True
            _meta_retry_at.pop(item.id, None)
        else:
            _meta_retry_at[item.id] = time.time() + META_RETRY_SECONDS
            log(f'No poster/overview found for {item.title}; will try again later.')
        db.session.commit()

def fill_languages_from_cache():
    """Copies only the language from the JioSaavn cache for tracks that have none yet (title/artist/album untouched)."""
    cache = jiosaavn_scanner.load_cache()
    if not cache:
        return 0
    index = jiosaavn_scanner.build_match_index(cache)
    n = 0
    for item in MediaItem.query.filter(MediaItem.media_type == 'audio', MediaItem.language.is_(None)).all():
        match = jiosaavn_scanner.match_track(index, os.path.splitext(os.path.basename(item.file_path))[0])
        lang = str((match or {}).get('language') or '').strip()
        item.language = '' if (not lang or lang.lower() == 'unknown') else lang
        n += 1 if item.language else 0
    db.session.commit()
    return n


@app.route('/api/music/genre-stats')
def genre_stats():
    require_member()
    rows = MediaItem.query.filter_by(media_type='audio').with_entities(MediaItem.genre, MediaItem.language).all()
    genres = {}
    for g, _ in rows:
        for t in _genre_tokens(g):
            genres[t] = genres.get(t, 0) + 1
    return jsonify({'tracks': len(rows),
                    'with_genre': sum(1 for g, _ in rows if g),
                    'with_language': sum(1 for _, l in rows if l),
                    'top_genres': sorted(genres.items(), key=lambda kv: -kv[1])[:15]})


def _scanner_progress(done, total):
    with job_lock:
        job['done'], job['total'] = done, total

def apply_audio_metadata_from_cache(log=None):
    log = log or job_log
    cache = jiosaavn_scanner.load_cache()
    if not cache:
        log(f"No metadata cache found at {jiosaavn_scanner.WIKI_JSON}.")
        return 0
    index = jiosaavn_scanner.build_match_index(cache)
    updated = 0
    for item in MediaItem.query.filter_by(media_type='audio').all():
        base_name = os.path.splitext(os.path.basename(item.file_path))[0]
        match = jiosaavn_scanner.match_track(index, base_name)
        if not match:
            continue
        changed = False
        for field in ('title', 'artist', 'album'):
            value = match.get(field)
            if value and not (field == 'album' and value == 'Unknown Album') and getattr(item, field) != value:
                setattr(item, field, value)
                changed = True
        lang = str(match.get('language') or '').strip()
        if lang and lang.lower() != 'unknown' and item.language != lang:
            item.language = lang
            changed = True
        art = jiosaavn_scanner.resolve_art(match.get('local_art'))
        if art and item.poster_path != art:
            item.poster_path = art
            changed = True
        if changed:
            updated += 1
    db.session.commit()
    log(f"Applied JioSaavn metadata to {updated} audio tracks.")
    return updated

def fetch_audio_metadata(log=None, retry_not_found=False):
    log = log or job_log
    log("Starting JioSaavn metadata scan for audio tracks...")
    try:
        jiosaavn_scanner.run_scanner(log=log, retry_not_found=retry_not_found, progress=_scanner_progress)
    except Exception as e:
        log(f"Scanner error: {e}")
    return apply_audio_metadata_from_cache(log)

enrich_audio_metadata = fetch_audio_metadata

@app.route('/add-movie')
def add_movie_page():
    require_admin()
    return render_template('index.html', page='add_movie', current_user=get_current_user())

@app.route('/api/movies/local/list')
def movies_local_list():
    require_admin()
    libs = Library.query.filter_by(lib_type='video').all()
    out = []
    for l in libs:
        out.append({'id': l.id, 'name': l.name, 'path': l.path, 'exists': os.path.isdir(l.path),
                    'count': MediaItem.query.filter_by(library_id=l.id).count()})
    return jsonify({'folders': out})

@app.route('/api/movies/local/add', methods=['POST'])
def movies_local_add():
    require_admin()
    path = ((request.get_json(silent=True) or {}).get('path') or '').strip().strip('"').strip("'")
    if not path:
        return jsonify({'error': 'Type or paste a folder path first.'}), 400
    path = os.path.abspath(os.path.expanduser(path))
    if not os.path.isdir(path):
        return jsonify({'error': f"Folder not found on this computer: {path}"}), 400

    def work():
        job_log(f'Adding folder {path} ...')
        lib = next((l for l in Library.query.filter_by(lib_type='video').all()
                    if os.path.normcase(os.path.abspath(l.path)) == os.path.normcase(path)), None)
        if not lib:
            lib = Library(name=os.path.basename(path.rstrip('/\\')) or path, path=path, lib_type='video')
            db.session.add(lib)
            db.session.commit()
        added = scan_library_folder(lib)
        job_log(f'Found {added} new video file(s). Fetching posters...')
        enrich_video_metadata()
        job_log('Finished. Open "Movies & Series" to watch.')
    return jsonify({'started': start_job('local', work)})

@app.route('/api/movies/local/remove', methods=['POST'])
def movies_local_remove():
    require_admin()
    lib_id = (request.get_json(silent=True) or {}).get('id')
    lib = db.session.get(Library, lib_id) if lib_id else None
    if not lib or lib.lib_type != 'video':
        return jsonify({'error': 'Folder not found.'}), 404
    delete_track_references([m.id for m in MediaItem.query.filter_by(library_id=lib.id).all()])
    MediaItem.query.filter_by(library_id=lib.id).delete()
    db.session.delete(lib)
    db.session.commit()
    return jsonify({'success': True})

@app.route('/api/movies/metadata', methods=['POST'])
def movies_metadata():
    require_admin()
    return jsonify({'started': start_job('metadata', lambda: enrich_video_metadata(force=True))})

@app.route('/api/movies/status')
def movies_status():
    require_member()
    with job_lock:
        snap = dict(job, log=list(job['log'][-30:]))
    snap['tmdb_configured'] = bool(movie_core.get_tmdb_key())
    return jsonify(snap)

def _poster_request_allowed():
    """Same check as approved_user(), but remembered for 60 s so a page that asks for hundreds of
    thumbnails at once does not run hundreds of database queries (and fail when the disk is slow)."""
    uid, pw = session.get('user_id'), session.get('pw')
    if not uid:
        token = _bearer_token()
        if not token:
            return False
        uid, pw = 'app', token
    key, now = (uid, pw), time.time()
    if now - _auth_cache.get(key, 0) < 60:
        return True
    if approved_user():
        _auth_cache[key] = now
        return True
    return False

@app.route('/api/poster/<int:item_id>')
def poster(item_id):
    try:
        if not _poster_request_allowed():
            abort(403)
        hit = _poster_file_cache.get(item_id)
        if hit and time.time() - hit[0] < _CACHE_TTL and os.path.exists(hit[1]):
            path = hit[1]
        else:
            item = db.session.get(MediaItem, item_id)
            path = resolve_poster(item) if item else None
            if path:
                _poster_file_cache[item_id] = (time.time(), path)
    except Exception as e:
        if getattr(e, 'code', None):          # abort(403) etc.
            raise
        db.session.rollback()                  # e.g. SQLite "disk I/O error" / "database is locked"
        return Response('Poster temporarily unavailable', status=503, headers={'Retry-After': '2'})
    if not path:
        abort(404)
    w = _thumb_width()
    if w:
        path = thumb_for(path, w)
    return send_file(path, mimetype='image/jpeg', max_age=7 * 86400)

SCAN_SECONDS = float(os.environ.get('PIFLIX_SCAN_SECONDS', 900))

def library_watch_loop():
    last_enrich = 0.0
    time.sleep(15)
    while True:
        try:
            if not job['running'] and not someone_listening():
                with app.app_context():
                    audio_before = {i for (i,) in db.session.query(MediaItem.id).filter_by(media_type='audio').all()}
                    r = repair_library()
                    if r['added']:
                        try:                                    # songs that appeared outside a download job (an interrupted job, a copied file)
                            fresh_ids = sorted({i for (i,) in db.session.query(MediaItem.id).filter_by(media_type='audio').all()} - audio_before)
                            if 0 < len(fresh_ids) <= LP_WATCH_MAX and _lp_enqueue_new(fresh_ids):
                                _lp_kick()
                        except Exception as e:
                            print('Lyrics queue (watcher):', e)
                    if r['added'] or r['removed']:
                        rebuild_all_user_playlists()
                    if r['added']:
                        apply_audio_metadata_from_cache(log=lambda message: None)
                    if time.time() - last_enrich > 1800:
                        last_enrich = time.time()
                        enrich_video_metadata(log=lambda message: None)
                        analyze_all_audio(log=lambda message: None, polite=True)
        except Exception as e:
            print('Library watcher error:', e)
        time.sleep(SCAN_SECONDS)


# --------------------------------------------------------------------------
# PDF Books: the /books page, a JSON API, and the PDF/cover files. Helpers live in books_core.py.
# --------------------------------------------------------------------------
_books_scan_lock = threading.Lock()
_books_last_scan = 0.0
BOOKS_SCAN_BATCH = 20          # new PDFs processed per call, so a huge folder never blocks one request

def _add_book(path):
    """Create the Book row (+ cover) for one PDF. Returns the Book or None."""
    info = books_core.read_info(path)
    title = info['title'] or books_core.clean_title(path)
    try:
        size = os.path.getsize(path)
    except OSError:
        return None
    book = Book(title=title, author=info['author'], file_path=path, pages=info['pages'], size_bytes=size)
    db.session.add(book)
    try:
        db.session.flush()
    except IntegrityError:
        db.session.rollback()
        return None
    book.cover_path = books_core.make_cover(path, books_core.cover_path_for(book.id), title)
    db.session.commit()
    return book

def scan_books(force=False):
    """Sync the Book table with the books folder. Returns True while more new PDFs are still waiting."""
    global _books_last_scan
    if not force and time.time() - _books_last_scan < 45:
        return False
    if not _books_scan_lock.acquire(blocking=False):
        return False
    pending = False
    try:
        known = {books_core.norm_path(b.file_path): b for b in Book.query.all()}
        on_disk = {books_core.norm_path(p): p for p in books_core.list_pdfs()}
        if os.path.isdir(books_core.BOOKS_DIR):       # never wipe the list because a drive is unmounted
            for key, book in known.items():
                if key not in on_disk and not os.path.exists(book.file_path):
                    _remove_book_rows(book)
        new = [p for key, p in on_disk.items() if key not in known]
        for path in new[:BOOKS_SCAN_BATCH]:
            _add_book(path)
        pending = len(new) > BOOKS_SCAN_BATCH
        if not pending:
            _books_last_scan = time.time()
    except Exception as e:
        db.session.rollback()
        print('Book scan error:', e)
    finally:
        _books_scan_lock.release()
    return pending

def _remove_book_rows(book):
    BookProgress.query.filter_by(book_id=book.id).delete()
    cover = book.cover_path or books_core.cover_path_for(book.id)
    if cover and os.path.isfile(cover):
        try:
            os.remove(cover)
        except OSError:
            pass
    db.session.delete(book)
    db.session.commit()

@app.route('/books')
def books_page():
    user = get_current_user()
    if not user: return redirect(url_for('index'))
    if user.status != 'approved': abort(403)
    return render_template('index.html', page='books', current_user=user)

@app.route('/api/books')
def books_list():
    user = require_member()
    pending = scan_books()
    progress = {p.book_id: p for p in BookProgress.query.filter_by(user_id=user.id).all()}
    out = []
    for b in Book.query.all():
        pr = progress.get(b.id)
        has_cover = bool(b.cover_path and os.path.isfile(b.cover_path))
        out.append({
            'id': b.id, 'title': b.title, 'author': b.author or '', 'pages': b.pages or (pr.pages if pr else None),
            'size': b.size_bytes or 0,
            'added': b.added_at.isoformat() if b.added_at else None,
            'page': pr.page if pr else 0,
            'last_read': pr.updated_at.isoformat() if pr and pr.updated_at else None,
            'cover': f'/api/books/{b.id}/cover?v={int(os.path.getmtime(b.cover_path))}' if has_cover else None,
        })
    return jsonify({'books': out, 'pending': pending, 'admin': user.role == 'admin'})

def _book_or_404(book_id):
    book = db.session.get(Book, book_id)
    if not book:
        abort(404)
    return book

@app.route('/api/books/<int:book_id>/file')
def book_file(book_id):
    if not _poster_request_allowed():          # cached 60 s: pdf.js sends many range requests per book
        abort(403)
    book = _book_or_404(book_id)
    if not os.path.isfile(book.file_path):
        abort(404)
    resp = send_file(book.file_path, mimetype='application/pdf', conditional=True, max_age=3600,
                     download_name=os.path.basename(book.file_path))
    resp.headers['Cache-Control'] = 'private, max-age=3600'
    return resp

@app.route('/api/books/<int:book_id>/cover')
def book_cover(book_id):
    if not _poster_request_allowed():
        abort(403)
    book = _book_or_404(book_id)
    if not (book.cover_path and os.path.isfile(book.cover_path)):
        abort(404)
    resp = send_file(book.cover_path, mimetype='image/jpeg', max_age=7 * 86400)
    resp.headers['Cache-Control'] = 'private, max-age=604800'
    return resp

@app.route('/api/books/<int:book_id>/progress', methods=['POST'])
def book_progress(book_id):
    user = require_member()
    book = _book_or_404(book_id)
    data = request.get_json(silent=True) or {}
    try:
        page = max(1, int(data.get('page', 1)))
        pages = int(data['pages']) if data.get('pages') else None
    except (TypeError, ValueError):
        return jsonify({'error': 'Bad page number.'}), 400
    if pages is not None:
        pages = max(1, min(pages, 100000))
        page = min(page, pages)
        if not book.pages:
            book.pages = pages
    pr = BookProgress.query.filter_by(user_id=user.id, book_id=book.id).first()
    if not pr:
        pr = BookProgress(user_id=user.id, book_id=book.id)
        db.session.add(pr)
    pr.page, pr.pages, pr.updated_at = page, pages or pr.pages, datetime.utcnow()
    try:
        db.session.commit()
    except IntegrityError:               # two tabs saved at once: the other one won, that is fine
        db.session.rollback()
    return jsonify({'success': True})

@app.route('/api/books/upload', methods=['POST'])
def books_upload():
    require_member()
    if (request.content_length or 0) > 1024 * 1024 * 1024:
        return jsonify({'error': 'Upload too large (1 GB per request).'}), 413
    added, skipped = [], []
    for f in request.files.getlist('files'):
        name = f.filename or 'book.pdf'
        if not name.lower().endswith('.pdf'):
            skipped.append({'name': name, 'reason': 'Not a PDF file.'})
            continue
        head = f.stream.read(5)
        f.stream.seek(0)
        if not books_core.is_pdf_header(head):
            skipped.append({'name': name, 'reason': 'File is not a valid PDF.'})
            continue
        os.makedirs(books_core.BOOKS_DIR, exist_ok=True)
        dest = os.path.join(books_core.BOOKS_DIR, books_core.safe_upload_name(name))
        part = dest + '.part'
        try:
            f.save(part)
            if os.path.getsize(part) > books_core.MAX_UPLOAD_BYTES:
                os.remove(part)
                skipped.append({'name': name, 'reason': 'Larger than 300 MB.'})
                continue
            os.replace(part, dest)
        except OSError as e:
            if os.path.exists(part):
                try:
                    os.remove(part)
                except OSError:
                    pass
            skipped.append({'name': name, 'reason': f'Could not save: {e.strerror or e}'})
            continue
        book = _add_book(dest)
        if book:
            added.append(book.title)
        else:
            skipped.append({'name': name, 'reason': 'Could not add it to the library.'})
    return jsonify({'success': bool(added), 'added': added, 'skipped': skipped})

@app.route('/api/books/<int:book_id>/delete', methods=['POST'])
def book_delete(book_id):
    require_admin()
    book = _book_or_404(book_id)
    path = book.file_path
    _remove_book_rows(book)
    try:
        inside = os.path.commonpath([books_core.norm_path(path), books_core.norm_path(books_core.BOOKS_DIR)]) == books_core.norm_path(books_core.BOOKS_DIR)
    except ValueError:                            # different drives on Windows
        inside = False
    if inside and os.path.isfile(path):          # only ever delete files inside the books folder
        try:
            os.remove(path)
        except OSError:
            pass
    return jsonify({'success': True})

@app.route('/api/books/rescan', methods=['POST'])
def books_rescan():
    require_member()
    return jsonify({'pending': scan_books(force=True)})


def _get_lan_ip():
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(('8.8.8.8', 80))
            return s.getsockname()[0]
    except Exception:
        return None


if __name__ == '__main__':
    with app.app_context():
        db.create_all()
        ensure_columns()
        moved = playlist_core.migrate_legacy_sources()
        if moved:
            print(f'Moved {moved} playlist(s) from sources.json to playlist_sources.json')
        print('Database in use:', db.engine.url.database)      
        r = repair_library()
        try:
            fill_languages_from_cache()
        except Exception as e:
            print('Language fill skipped:', e)
        print(f"Library check: {r['added']} added, {r['removed']} removed, {r.get('audio_updated', 0)} audio tags updated")
        try:
            n_vid = MediaItem.query.filter_by(media_type='video').count()
            n_lib = Library.query.filter_by(lib_type='video').count()
            try:
                import PIL                      # noqa: F401
                pil = 'yes'
            except ImportError:
                pil = 'NO - run: pip install Pillow'
            print(f"Movies: {n_vid} video file(s) in {n_lib} movie folder(s) | TMDB key: "
                  f"{'set' if movie_core.get_tmdb_key() else 'NOT set (add tmdb_api_key to config.json or TMDB_API_KEY)'} | "
                  f"Pillow: {pil} | posters folder: {movie_core.POSTER_DIR}")
        except Exception as e:
            print('Movie check skipped:', e)
    threading.Thread(target=scheduler_loop, daemon=True).start()
    threading.Thread(target=library_watch_loop, daemon=True).start()
    _power_start()                      # Power_Usage card: samples the CPU load every 30 s
    threading.Thread(target=_lp_chain_loop, name='lp-chain', daemon=True).start() # new downloads -> Gemini lyrics
    threading.Thread(target=_lrclib_loop, name='lrclib-loop', daemon=True).start()  # every song -> LRCLIB lyrics in lyrics_lrclib/

    port = int(os.environ.get('PIFLIX_PORT', 5000))
    lan_ip = _get_lan_ip()
    urls = [f'http://127.0.0.1:{port}', f'http://localhost:{port}']
    if lan_ip and lan_ip != '127.0.0.1':
        urls.append(f'http://{lan_ip}:{port}')

    try:
        from waitress import serve      # pip install waitress
    except ImportError:
        print('waitress not installed: using the Flask dev server (slower). Run: pip install waitress')
        for u in urls:
            print(f'  -> {u}')
        app.run(host='0.0.0.0', port=port, threaded=True)
    else:
        print('PiFlix running (waitress):')
        for u in urls:
            print(f'  -> {u}')
        serve(app, host='0.0.0.0', port=port, threads=int(os.environ.get('PIFLIX_THREADS', 12)))