"""
movie_core.py - TMDB/JustWatch/IMDb fallback scrapers for PiFlix.
Includes local fallback text-poster generation.
"""
import json
import os
import re
import ssl
import urllib.error
import urllib.parse
import urllib.request
import textwrap

from playlist_core import BASE_DIR, _load_config

MOVIE_DIR = os.environ.get("PIFLIX_MOVIE_DIR") or os.path.join(BASE_DIR, "movies")
METADATA_DIR = os.path.join(BASE_DIR, "metadata")
POSTER_DIR = os.path.join(METADATA_DIR, "posters")
VIDEO_EXTENSIONS = (".mkv", ".mp4", ".avi", ".mov", ".webm")

try:                                   # poster folder must exist even if bootstrap was skipped
    os.makedirs(POSTER_DIR, exist_ok=True)
except OSError:
    pass


# --------------------------------------------------------------------------
# File Name & Title Cleaning
# --------------------------------------------------------------------------
_QUALITY_TAGS = re.compile(
    r"\b(144p|240p|360p|480p|720p|1080p|2160p|4k|bluray|brrip|bdrip|webrip|web-dl|webdl|hdrip|dvdrip|hdtv|x264|x265|h264|h265|hevc|hindi|completed|web|series|dual|audio|esubs|multi|sub|hdtc|camrip)\b",
    re.I)
_TITLE_YEAR = re.compile(r"^(?P<title>.+)[\s._(\[-]+(?P<year>(?:19|20)\d{2})(?:[\s._)\]-]|$)")


def parse_movie_filename(filename):
    name = os.path.splitext(os.path.basename(filename))[0]
    name = re.sub(r'[_.]+', ' ', name)
    name = re.sub(r'\[.*?\]', ' ', name)
    name_no_parens = re.sub(r'\(.*?\)', ' ', name)
    
    m = _TITLE_YEAR.search(name_no_parens)
    if m:
        title, year = m.group("title"), int(m.group("year"))
    else:
        title, year = name_no_parens, None
        py = re.search(r'\((?:19|20)\d{2}\)', name)
        if py:
            year = int(py.group(0).strip("()"))
    return title, year


_CUT_PHRASES = re.compile(
    r"\b(full\s+(?:hindi\s+|south\s+|new\s+)?movies?|hindi\s+(?:dubbed|movie)|south\s+(?:indian\s+)?movie|"
    r"(?:new|latest)\s+(?:hindi\s+)?movie|official\s+(?:trailer|movie))\b.*", re.I)

_LANGS = {"hindi": "hi", "tamil": "ta", "telugu": "te", "malayalam": "ml", "kannada": "kn",
          "punjabi": "pa", "bengali": "bn", "marathi": "mr", "english": "en"}


def detect_language(filename):
    name = re.sub(r"[_.]+", " ", os.path.basename(filename)).lower()
    if "dubbed" in name:
        return None
    for word, code in _LANGS.items():
        if re.search(rf"\b{word}\b", name):
            return code
    return None


def clean_movie_title(title):
    title = re.sub(r"[_.]+", " ", title)
    title = _CUT_PHRASES.sub("", title)
    cleaned = _QUALITY_TAGS.split(title)[0]
    cleaned = cleaned.replace('.', ' ').replace('_', ' ')
    cleaned = re.sub(r'\bS\d{2}\b', '', cleaned, flags=re.I)
    cleaned = re.sub(r'\bEp\.\d{2}-\d{2}\b', '', cleaned, flags=re.I)
    cleaned = re.sub(r'\bS\d{2}E\d{2}\b', '', cleaned, flags=re.I)
    cleaned = re.sub(r'(?i)\b(Full Movie|Hindi Dubbed|HDTC)\b.*', '', cleaned)
    cleaned = re.sub(r'\(.*?\)', '', cleaned)
    cleaned = re.sub(r'\[.*?\]', '', cleaned)
    cleaned = re.sub(r'[^a-zA-Z0-9\s\:\-]', '', cleaned)
    cleaned = re.sub(r'\s+', ' ', cleaned).strip(" -")
    return cleaned


# --------------------------------------------------------------------------
# Fallback Text Poster Generator
# --------------------------------------------------------------------------
def _generate_fallback_poster(title, dest_path, log=print):
    """Generates a text-based fallback poster using Pillow."""
    try:
        from PIL import Image, ImageDraw, ImageFont
        
        width, height = 500, 750
        # Dark surface background
        img = Image.new('RGB', (width, height), color=(12, 12, 12))
        draw = ImageDraw.Draw(img)
        
        # Red Border (Netflix Red)
        draw.rectangle([0, 0, width-1, height-1], outline=(229, 9, 20), width=8)
        
        # Attempt to load fonts (Windows defaults, fallback to generic)
        try:
            font_title = ImageFont.truetype("arialbd.ttf", 52)
            font_sub = ImageFont.truetype("arial.ttf", 22)
        except IOError:
            font_title = ImageFont.load_default()
            font_sub = font_title
            
        # Wrap title text nicely
        wrapped_title = textwrap.fill(title, width=14)
        
        # Calculate center position for title
        try:
            bbox = draw.multiline_textbbox((0, 0), wrapped_title, font=font_title, align="center")
            text_w = bbox[2] - bbox[0]
            text_h = bbox[3] - bbox[1]
        except AttributeError:
            # Fallback for old PIL versions
            text_w, text_h = draw.textsize(wrapped_title, font=font_title)
            
        x = (width - text_w) / 2
        y = (height - text_h) / 2 - 30
        
        # Draw Title
        draw.multiline_text((x, y), wrapped_title, fill=(240, 240, 240), font=font_title, align="center")
        
        # Draw PiFlix Badge at the bottom
        badge = "PIFLIX LOCAL CACHE"
        try:
            b_bbox = draw.textbbox((0, 0), badge, font=font_sub)
            bw = b_bbox[2] - b_bbox[0]
        except AttributeError:
            bw, _ = draw.textsize(badge, font=font_sub)
            
        draw.text(((width - bw) / 2, height - 60), badge, fill=(229, 9, 20), font=font_sub)
        
        os.makedirs(POSTER_DIR, exist_ok=True)
        img.save(dest_path)
        return dest_path
        
    except ImportError:
        log("    [!] Pillow (PIL) is not installed. Cannot generate text poster. Run: pip install Pillow")
        return ""
    except Exception as e:
        log(f"    [!] Failed to generate text poster: {e}")
        return ""


# --------------------------------------------------------------------------
# Scraper Configurations & Helpers
# --------------------------------------------------------------------------
_BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
               "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")

def _slugify(text):
    return re.sub(r'[^a-z0-9]+', '_', text.lower()).strip('_')

def _get_ssl_context():
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx

def get_tmdb_key():
    env_key = os.environ.get("TMDB_API_KEY")
    if env_key:
        return env_key
    try:
        config = _load_config()
        return config.get("tmdb_api_key", "")
    except Exception:
        return ""

def _fetch(url, headers=None, timeout=12):
    hdrs = {"User-Agent": _BROWSER_UA, "Accept-Language": "en-IN,en-US;q=0.9,en;q=0.8"}
    hdrs.update(headers or {})
    req = urllib.request.Request(url, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()
    except ssl.SSLError:
        with urllib.request.urlopen(req, timeout=timeout, context=_get_ssl_context()) as resp:
            return resp.read()
    except urllib.error.URLError as e:
        if isinstance(getattr(e, "reason", None), ssl.SSLError):
            with urllib.request.urlopen(req, timeout=timeout, context=_get_ssl_context()) as resp:
                return resp.read()
        raise

def _save_poster(url, dest, log=print):
    if os.path.exists(dest) and os.path.getsize(dest) > 1000:
        return dest
    try:
        os.makedirs(POSTER_DIR, exist_ok=True)
        data = _fetch(url, {"Referer": "https://www.justwatch.com/"}, timeout=15)
        if len(data) < 1000:
            raise OSError(f"image too small ({len(data)} bytes)")
        tmp = dest + ".part"
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, dest)
        return dest
    except Exception as e:
        log(f"    poster download failed: {e}")
        return ""


# --------------------------------------------------------------------------
# TMDB / IMDb / JustWatch Lookups
# --------------------------------------------------------------------------
def _tmdb_metadata(title, year, key, log=print, lang=None, strict=False):
    want = _slugify(title)

    def names(r):
        return {_slugify(r.get("title") or r.get("name") or ""),
                _slugify(r.get("original_title") or r.get("original_name") or "")}

    def score(r):
        d = (r.get("release_date") or r.get("first_air_date") or "")[:4]
        return ((10 if want in names(r) else 0) + (5 if lang and r.get("original_language") == lang else 0)
                + (3 if year and d == str(year) else 0) + min(r.get("popularity") or 0, 100) / 100)

    for kind, ykey in (("movie", "year"), ("tv", "first_air_date_year")):
        params = {"api_key": key, "query": title, "include_adult": "false"}
        if year:
            params[ykey] = year
        url = f"https://api.themoviedb.org/3/search/{kind}?" + urllib.parse.urlencode(params)
        try:
            data = json.loads(_fetch(url).decode("utf-8", "replace"))
        except Exception as e:
            log(f"    TMDB {kind} search failed: {e}")
            continue
        results = [r for r in data.get("results", []) if r.get("poster_path")]
        if strict:                                  
            results = [r for r in results if want in names(r)]
        if not results:
            continue
        r = max(results, key=score)
        date = r.get("release_date") or r.get("first_air_date") or ""
        poster = _save_poster("https://image.tmdb.org/t/p/w500" + r["poster_path"],
                              os.path.join(POSTER_DIR, f"tmdb_{kind}_{r['id']}.jpg"), log)
        return {"title": r.get("title") or r.get("name") or title,
                "year": int(date[:4]) if date[:4].isdigit() else year,
                "overview": r.get("overview") or "", "tmdb_id": r["id"], "poster_path": poster}
    return None


def _imdb_metadata(title, year, cast_text, log=print):
    q = re.sub(r"[^a-z0-9 ]", "", title.lower()).strip().replace(" ", "_")
    if not q:
        return None
    try:
        raw = _fetch(f"https://v2.sg.media-imdb.com/suggestion/{q[0]}/{urllib.parse.quote(q)}.json")
        data = json.loads(raw.decode("utf-8", "replace"))
    except Exception as e:
        log(f"    IMDb search failed: {e}")
        return None
    want = _slugify(title)
    best, best_score = None, None
    for r in data.get("d", []):
        if r.get("qid") not in ("movie", "tvMovie", "tvSeries", "tvMiniSeries", "video"):
            continue
        if _slugify(r.get("l") or "") != want:       
            continue
        if not (r.get("i") or {}).get("imageUrl"):
            continue
        cast = [c.strip().lower() for c in (r.get("s") or "").split(",") if c.strip()]
        sc = (3 if year and r.get("y") == year else 0) + 5 * sum(1 for c in cast if c in cast_text) \
            - (r.get("rank") or 10 ** 6) / 10 ** 7
        if best_score is None or sc > best_score:
            best, best_score = r, sc
    if not best:
        return None
    img = re.sub(r"\._V1_.*\.jpg$", "._V1_UX500.jpg", best["i"]["imageUrl"])
    poster = _save_poster(img, os.path.join(POSTER_DIR, f"imdb_{best['id']}.jpg"), log)
    if not poster:
        return None
    return {"title": best.get("l") or title, "year": best.get("y") or year, "overview": "",
            "tmdb_id": None, "poster_path": poster}


def _justwatch_full_metadata(title, year, log=print):
    want = _slugify(title)
    if not want:
        return None
    result = {"title": title, "year": year, "overview": "", "tmdb_id": None, "poster_path": ""}
    try:
        dashed = want.replace("_", "-")
        q = urllib.parse.quote(f"{title} {year}" if year else title)
        search_html = _fetch(f"https://www.justwatch.com/in/search?q={q}").decode("utf-8", "ignore")
        links = re.findall(r'href="(/[a-z]{2}/(?:movie|tv-show)/([^"/?#]+))"', search_html)
        match = next((href for href, slug in links if slug == dashed or slug.startswith(dashed + "-")), None)
        movie_url = "https://www.justwatch.com" + (match or f"/in/movie/{dashed}")
        html_ = _fetch(movie_url).decode("utf-8", "ignore")

        t = re.search(r'<meta[^>]+property="og:title"[^>]+content="([^"]+)"', html_)
        got = re.sub(r"\s\(\d{4}\).*$", "", t.group(1).replace("&amp;", "&")).strip() if t else ""
        if _slugify(got) != want:
            log(f"    JustWatch page is '{got or '?'}', not '{title}' - rejected")
            return None
        result["title"] = got

        d = re.search(r'<meta[^>]+property="og:description"[^>]+content="([^"]+)"', html_)
        if d:
            desc = d.group(1).replace("&quot;", '"').replace("&amp;", "&")
            result["overview"] = desc.split(" - watch online")[0].split(" - streaming")[0].strip()
        p = re.search(r'<meta[^>]+property="og:image"[^>]+content="([^"]+)"', html_)
        if p:
            result["poster_path"] = _save_poster(re.sub(r'/s\d+/', '/s718/', p.group(1)),
                                                 os.path.join(POSTER_DIR, f"jw_{want}.jpg"), log)
    except Exception as e:
        log(f"    JustWatch failed: {e}")
        return None
    return result if (result["overview"] or result["poster_path"]) else None


# --------------------------------------------------------------------------
# Core Metadata Pipeline Controller
# --------------------------------------------------------------------------
def lookup_metadata(filename, key=None, log=print):
    key = key or get_tmdb_key()
    raw_title, year = parse_movie_filename(filename)
    clean_title = clean_movie_title(raw_title)
    lang = detect_language(filename)
    cast_text = re.sub(r"[_.\-]+", " ", os.path.basename(filename)).lower()
    log(f"Looking up '{clean_title}' ({year or 'no year'}) from {os.path.basename(filename)}")
    if not key:
        log("  (no TMDB key: set TMDB_API_KEY or tmdb_api_key in the config; using IMDb/JustWatch only)")

    words = clean_title.split()
    min_words = 1 if len(words) < 2 else 2           
    result = None
    
    for length in range(len(words), min_words - 1, -1):
        search_title = " ".join(words[:length])
        strict = length < len(words)
        log(f"  trying '{search_title}'")
        if key:
            result = _tmdb_metadata(search_title, year, key, log, lang, strict)
        if not result:
            result = _imdb_metadata(search_title, year, cast_text, log)
        if not result:
            result = _justwatch_full_metadata(search_title, year, log)
        if result:
            break

    if not result:
        log("  -> nothing found online")
        result = {"title": clean_title, "year": year, "overview": "Local media file. No online synopsis available.", "tmdb_id": None, "poster_path": ""}
    else:
        log(f"  -> found '{result['title']}', poster: {result['poster_path'] or 'NONE'}")
        
    # --- GENERATE FALLBACK POSTER IF NONE FOUND ---
    if not result.get("poster_path"):
        log("  -> Generating local fallback text poster...")
        slug = _slugify(result['title'] or clean_title)
        fallback_path = os.path.join(POSTER_DIR, f"fallback_{slug}.jpg")
        
        saved_path = _generate_fallback_poster(result['title'] or clean_title, fallback_path, log)
        if saved_path:
            result["poster_path"] = saved_path
            log(f"  -> Saved fallback poster: {saved_path}")

    return result


if __name__ == "__main__":
    import sys
    name = sys.argv[1] if len(sys.argv) > 1 else "The.Matrix.1999.[YTS.MX].1080p.mkv"
    print(json.dumps(lookup_metadata(name), indent=2))