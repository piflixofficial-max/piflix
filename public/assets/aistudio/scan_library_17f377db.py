"""
PiFlix library scanner: walks the movies folder and syncs the media_item table.

    python scan_library.py --dry-run          # preview only, writes nothing
    python scan_library.py                    # insert new files, fill in blanks
    python scan_library.py --refresh-titles   # also overwrite title/year on existing rows
"""
import argparse
import logging
import os
import re
import sqlite3
import sys
from datetime import date
from pathlib import Path

APP_DIR = Path(r"E:\PiFlix\piflix")
DB_PATH = APP_DIR / "instance" / "piflix.db"
MOVIES_DIR = Path(r"E:\Movies & Series")
POSTERS_DIR = APP_DIR / "static" / "posters"   # where downloaded posters live
LIBRARY_ID = 1
VIDEO_EXTENSIONS = {".mp4", ".mkv", ".avi", ".mov", ".m4v"}

log = logging.getLogger("piflix.scan")

PAREN_YEAR_RE = re.compile(r"[(\[]\s*((?:19|20)\d{2})\s*[)\]]")
BARE_YEAR_RE = re.compile(r"(?<!\d)((?:19|20)\d{2})(?!\d)")
BRACKET_RE = re.compile(r"\[[^\]]*\]|\([^)]*\)")
QUALITY_RE = re.compile(
    r"\b(?:480p|576p|720p|1080p|2160p|4k|uhd|blu-?ray|bdrip|brrip|web-?dl|web-?rip"
    r"|hdrip|dvdrip|hdtv|hdr10?|[xh][ .]?26[45]|hevc|avc|10bit|aac|ac3|ddp?\d|dts"
    r"|atmos|truehd|remastered|extended|unrated|repack|imax|yts|yify|rarbg|etrg)\b",
    re.I,
)
TRAILING_LANG_RE = re.compile(
    r"(?:\s+(?:hindi|english|tamil|telugu|dual audio|dual|multi audio|multi|subbed|esubs?))+$",
    re.I,
)
SKIP_RE = re.compile(r"(?<![a-z])(?:sample|trailer)(?![a-z])", re.I)


def parse_series_info(file_path, root):
    """Detect web series episode info from filename or folder hierarchy."""
    filename = file_path.name
    filename_no_ext = file_path.stem

    pattern_std = r'^(.*?)[._\s\-]+[Ss](\d{1,2})[Ee](\d{1,2})|^(.*?)[._\s\-]+(\d{1,2})x(\d{1,2})'
    match = re.search(pattern_std, filename_no_ext)

    if match:
        show_name = match.group(1) or match.group(4)
        season = int(match.group(2) or match.group(5))
        episode = int(match.group(3) or match.group(6))
        clean_show = re.sub(r'[_.]+', ' ', show_name).strip().title()
        return True, clean_show, season, episode

    try:
        rel_path = file_path.relative_to(root)
        parts = rel_path.parts
        if len(parts) >= 2:
            season_match = None
            show_dir = None
            for idx, part in enumerate(parts[:-1]):
                s_m = re.search(r'\b(?:Season|Series|S)\s*(\d{1,2})\b', part, re.I)
                if s_m:
                    season_match = int(s_m.group(1))
                    show_dir = parts[idx - 1] if idx > 0 else parts[0]
                    break

            ep_m = re.search(r'\b(?:Ep|Episode|E)[._\s\-]*(\d{1,2})\b', filename_no_ext, re.I) or re.search(r'^(\d{1,2})\b', filename_no_ext)
            if season_match and ep_m:
                ep_num = int(ep_m.group(1))
                show_name = show_dir or parts[0]
                clean_show = re.sub(r'[_.]+', ' ', show_name).strip().title()
                return True, clean_show, season_match, ep_num
    except Exception:
        pass

    return False, None, None, None


def parse_media_name(raw_name):
    """Return (title, year) for a file or folder name."""
    stem = Path(raw_name).stem if Path(raw_name).suffix.lower() in VIDEO_EXTENSIONS else raw_name
    text = re.sub(r"[._]+", " ", stem)

    masked = BRACKET_RE.sub(lambda m: " " * len(m.group()), text)

    max_year = date.today().year + 1
    year, cut = None, len(text)

    paren = [m for m in PAREN_YEAR_RE.finditer(text) if 1888 <= int(m.group(1)) <= max_year]
    if paren:
        m = paren[-1]
        year, cut = int(m.group(1)), m.start()
    else:
        bare = [m for m in BARE_YEAR_RE.finditer(masked)
                if m.start() > 0 and 1888 <= int(m.group(1)) <= max_year]
        if bare:
            m = bare[-1]
            year, cut = int(m.group(1)), m.start()

    q = QUALITY_RE.search(masked)
    if q and q.start() < cut:
        cut = q.start()

    title = masked[:cut]
    title = TRAILING_LANG_RE.sub("", re.sub(r"\s+", " ", title).strip())
    title = title.strip(" -–—:,")
    return title, year


def parse_with_folder_fallback(file_path, root):
    """Use parent folder name if filename provides insufficient info."""
    title, year = parse_media_name(file_path.name)
    parent = file_path.parent
    if parent != root:
        folder_title, folder_year = parse_media_name(parent.name)
        if folder_title and (not title or (year is None and folder_year is not None)):
            title, year = folder_title, folder_year
    return title or file_path.stem, year


def poster_url(title, year):
    """Return poster path if candidate file exists."""
    slug = re.sub(r"[^a-z0-9]+", "_", title.lower()).strip("_")
    candidates = ([f"{slug}_{year}.jpg"] if year else []) + [f"{slug}.jpg"]
    for name in candidates:
        if (POSTERS_DIR / name).exists():
            return f"/static/posters/{name}"
    return None


def iter_videos(root):
    for p in sorted(root.rglob("*")):
        if p.is_file() and p.suffix.lower() in VIDEO_EXTENSIONS and not SKIP_RE.search(p.stem):
            yield p


def sync(db_path, movies_dir, library_id, dry_run=False, refresh_titles=False):
    if not db_path.exists():
        log.error("Database not found: %s", db_path)
        return 1
    if not movies_dir.is_dir():
        log.error("Movies directory not found: %s", movies_dir)
        return 1

    conn = sqlite3.connect(db_path, timeout=30)
    inserted = updated = unchanged = 0
    seen = set()
    try:
        cur = conn.cursor()
        
        # Ensure series columns exist
        wanted = {
            'is_series': 'BOOLEAN DEFAULT 0',
            'show_title': 'VARCHAR(255)',
            'season_num': 'INTEGER',
            'episode_num': 'INTEGER'
        }
        have = {row[1] for row in cur.execute("PRAGMA table_info(media_item)").fetchall()}
        for col, kind in wanted.items():
            if col not in have:
                cur.execute(f"ALTER TABLE media_item ADD COLUMN {col} {kind}")

        for f in iter_videos(movies_dir):
            path = str(f)
            seen.add(path)
            
            is_series, show_title, season_num, episode_num = parse_series_info(f, movies_dir)
            if is_series:
                title = f"{show_title} S{season_num:02d}E{episode_num:02d}"
                year = None
            else:
                title, year = parse_with_folder_fallback(f, movies_dir)
                
            poster = poster_url(show_title if is_series else title, year)

            row = cur.execute(
                "SELECT id, title, year, poster_path, is_series, show_title FROM media_item WHERE file_path = ?",
                (path,),
            ).fetchone()

            if row is None:
                cur.execute(
                    "INSERT INTO media_item (library_id, title, file_path, year, poster_path, media_type, is_series, show_title, season_num, episode_num) "
                    "VALUES (?, ?, ?, ?, ?, 'video', ?, ?, ?, ?)",
                    (library_id, title, path, year, poster, is_series, show_title, season_num, episode_num),
                )
                inserted += 1
                log.info("NEW %s <- %s", title, f.name)
                continue

            item_id, old_title, old_year, old_poster, old_is_series, old_show_title = row
            if refresh_titles:
                new_title = title
                new_year = year if year is not None else old_year
            else:
                new_title = old_title or title
                new_year = old_year if old_year is not None else year
            new_poster = old_poster or poster

            if (new_title, new_year, new_poster, is_series, show_title) != (old_title, old_year, old_poster, old_is_series, old_show_title):
                cur.execute(
                    "UPDATE media_item SET title = ?, year = ?, poster_path = ?, is_series = ?, show_title = ?, season_num = ?, episode_num = ? WHERE id = ?",
                    (new_title, new_year, new_poster, is_series, show_title, season_num, episode_num, item_id),
                )
                updated += 1
                log.info("UPDATE %s -> %s", old_title, new_title)
            else:
                unchanged += 1

        missing = [
            p for (p,) in cur.execute(
                "SELECT file_path FROM media_item WHERE library_id = ?", (library_id,)
            )
            if p not in seen and not Path(p).exists()
        ]

        if dry_run:
            conn.rollback()
        else:
            conn.commit()
    except Exception:
        conn.rollback()
        log.exception("Scan failed; no changes were saved")
        return 1
    finally:
        conn.close()

    log.info("%sDone: %d new, %d updated, %d unchanged, %d DB rows point to missing files.",
             "[DRY RUN] " if dry_run else "", inserted, updated, unchanged, len(missing))
    for p in missing[:20]:
        log.warning("MISSING %s", p)
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--db", type=Path, default=DB_PATH)
    ap.add_argument("--movies-dir", type=Path, default=MOVIES_DIR)
    ap.add_argument("--library-id", type=int, default=LIBRARY_ID)
    ap.add_argument("--dry-run", action="store_true", help="show what would change, write nothing")
    ap.add_argument("--refresh-titles", action="store_true",
                    help="overwrite title/year of existing rows with cleaned filename values")
    args = ap.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    sys.exit(sync(args.db, args.movies_dir, args.library_id, args.dry_run, args.refresh_titles))


if __name__ == "__main__":
    main()