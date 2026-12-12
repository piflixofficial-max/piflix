"""
Shared yt-dlp settings for PiFlix (cookies, JS runtime hints).

Cookies: YouTube often blocks downloads from cloud/datacenter IPs ("Sign in to confirm
you're not a bot"). Giving yt-dlp a Netscape-format cookies.txt from a logged-in browser fixes it.

Where the file is looked for (first hit wins):
  1. PIFLIX_COOKIES=/path/to/cookies.txt, else ./private/youtube_cookies.txt (what the admin page writes)
  2. ./cookies.txt next to this file (old manual location)

The file is COPIED to a private temp file first, because yt-dlp rewrites the cookie file it
is given (refreshed tokens). That keeps your original untouched and works on read-only mounts.
"""
import os
import shutil
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_cached = {"src": None, "mtime": None, "tmp": None}

_LOGIN_NAMES = {"SID", "SAPISID", "__Secure-1PSID", "__Secure-3PSID", "__Secure-1PAPISID", "__Secure-3PAPISID", "LOGIN_INFO"}
_KEEP_DOMAINS = ("youtube.com", "google.com")      # every other site's cookies are dropped on upload
MAX_COOKIE_BYTES = 300_000


def managed_path():
    """Where the admin page saves the cookies: PIFLIX_COOKIES if set, else ./private/youtube_cookies.txt."""
    env = os.environ.get("PIFLIX_COOKIES", "").strip()
    return env or os.path.join(_HERE, "private", "youtube_cookies.txt")


def cookie_source():
    for p in (managed_path(), os.path.join(_HERE, "cookies.txt")):   # cookies.txt = old manual location
        if p and os.path.isfile(p):
            return p
    return None


def cookie_file():
    """Path of a writable working copy of the cookies file, or None if there is none."""
    src = cookie_source()
    if not src:
        return None
    mtime = os.path.getmtime(src)
    if (_cached["src"] == src and _cached["mtime"] == mtime
            and _cached["tmp"] and os.path.exists(_cached["tmp"])):
        return _cached["tmp"]
    if _cached["tmp"] and os.path.exists(_cached["tmp"]):
        try:
            os.remove(_cached["tmp"])
        except OSError:
            pass
    fd, tmp = tempfile.mkstemp(prefix="piflix_cookies_", suffix=".txt")
    os.close(fd)
    shutil.copyfile(src, tmp)
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    _cached.update(src=src, mtime=mtime, tmp=tmp)
    return tmp


def apply_cookies(opts):
    """Add the cookie file to a yt-dlp options dict (no-op when no cookies are configured)."""
    cf = cookie_file()
    if cf:
        opts["cookiefile"] = cf
    return opts


# --------------------------------------------------------------------------
# Admin page support: validate / save / describe / test. Cookie VALUES are never returned.
# --------------------------------------------------------------------------
def parse_cookies(text):
    """
    Check pasted/uploaded cookies.txt text. Returns (clean_text, summary) or raises ValueError.
    Keeps only youtube.com / google.com cookies and repairs lines whose tabs turned into spaces.
    """
    import time
    if not text or not text.strip():
        raise ValueError("Nothing to save - paste the cookies or choose the cookies.txt file.")
    if len(text.encode("utf-8", "ignore")) > MAX_COOKIE_BYTES:
        raise ValueError("That file is too large to be a cookies.txt.")
    kept, names, seen = [], set(), set()
    youtube = google = 0
    soonest = None
    now = time.time()
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = raw.strip()
        if not line or (line.startswith("#") and not line.startswith("#HttpOnly_")):
            continue
        parts = line.split("\t")
        if len(parts) != 7:                                    # tabs lost in copy/paste -> split on spaces
            parts = line.split(None, 6)
        if len(parts) != 7:
            continue
        domain, subdomains, path, secure, expires, name, value = parts
        host = domain.replace("#HttpOnly_", "").lstrip(".").lower()
        if not host.endswith(_KEEP_DOMAINS):
            continue
        key = (domain, path, name)
        if key in seen:
            continue
        seen.add(key)
        kept.append("\t".join((domain, subdomains.upper(), path, secure.upper(), expires, name, value)))
        names.add(name)
        if host.endswith("youtube.com"):
            youtube += 1
        else:
            google += 1
        if name in _LOGIN_NAMES:
            try:
                exp = int(float(expires))
            except ValueError:
                exp = 0
            if exp > 0 and (soonest is None or exp < soonest):
                soonest = exp
    if not kept:
        raise ValueError("No YouTube/Google cookies found. Export cookies.txt (Netscape format) while signed in to youtube.com.")
    logged_in = bool(names & _LOGIN_NAMES)
    clean = "# Netscape HTTP Cookie File\n" + "\n".join(kept) + "\n"
    return clean, {
        "total": len(kept), "youtube": youtube, "google": google, "logged_in": logged_in,
        "login_expires": soonest, "login_expired": bool(soonest and soonest < now),
    }


def save_cookies(text):
    """Validate and write the cookies file (mode 600, atomic). Returns the summary."""
    clean, summary = parse_cookies(text)
    dest = managed_path()
    os.makedirs(os.path.dirname(os.path.abspath(dest)), exist_ok=True)
    tmp = dest + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
        f.write(clean)
    os.replace(tmp, dest)
    try:
        os.chmod(dest, 0o600)
    except OSError:
        pass
    return summary


def delete_cookies():
    removed = False
    for p in (managed_path(), os.path.join(_HERE, "cookies.txt")):
        if os.path.isfile(p):
            os.remove(p)
            removed = True
    return removed


def cookie_status():
    """What is configured, without exposing any cookie value."""
    src = cookie_source()
    if not src:
        return {"configured": False}
    try:
        with open(src, encoding="utf-8", errors="replace") as f:
            _, summary = parse_cookies(f.read())
    except (OSError, ValueError):
        summary = {}
    summary.update(configured=True, saved_at=os.path.getmtime(src),
                   legacy=(os.path.basename(src) == "cookies.txt" and src != managed_path()))
    return summary


def test_cookies():
    """Ask YouTube for a public video's formats with the saved cookies. Returns (ok, message)."""
    import re
    try:
        import yt_dlp
    except ImportError:
        return False, "yt-dlp is not installed."
    opts = {"quiet": True, "no_warnings": True, "skip_download": True, "noplaylist": True,
            "socket_timeout": 20, "retries": 1}
    apply_cookies(opts)
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info("https://www.youtube.com/watch?v=jNQXAC9IVRw", download=False)
        if info and info.get("formats"):
            return True, f"YouTube answered with {len(info['formats'])} formats - downloads should work."
        return False, "YouTube answered but gave no downloadable formats."
    except Exception as e:
        text = re.sub(r"\x1b\[[0-9;]*m", "", str(e)).strip().splitlines()
        return False, (text[-1] if text else type(e).__name__)[:300]
