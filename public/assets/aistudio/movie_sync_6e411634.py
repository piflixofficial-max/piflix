"""
movie_sync.py - download movie posters/overviews and write them into the PiFlix database
(the movie counterpart of metadata_sync.py).

    python movie_sync.py            only movies that have no poster file yet
    python movie_sync.py --force    look every movie up again
    python movie_sync.py --reset-jw remove the WRONG posters/overviews saved by the old JustWatch
                                    scraper (files named jw_*.jpg), then look those movies up again
"""
import os
import sqlite3
import sys

import movie_core

HERE = os.path.dirname(os.path.abspath(__file__))


def find_database():
    candidates = [os.environ.get("PIFLIX_DB") or "",
                  os.path.join(HERE, "instance", "piflix.db"),
                  os.path.join(HERE, "piflix.db")]
    return next((p for p in candidates if p and os.path.exists(p)), None)


def poster_exists(path):
    if not path:
        return False
    if os.path.exists(path):
        return True
    return os.path.exists(os.path.join(movie_core.POSTER_DIR, os.path.basename(str(path).replace("\\", "/"))))


def main():
    db_path = find_database()
    if not db_path:
        print("Error: piflix.db not found. Set PIFLIX_DB to its path.")
        return 1
    force = "--force" in sys.argv[1:]
    reset_jw = "--reset-jw" in sys.argv[1:]

    conn = sqlite3.connect(db_path, timeout=30)
    try:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(media_item)")}
        types = [r[0] for r in conn.execute("SELECT DISTINCT media_type FROM media_item")]
        print(f"Database: {db_path}\nmedia_type values: {types}\ncolumns: {sorted(cols)}\n")

        if reset_jw:
            bad = conn.execute("SELECT id, poster_path FROM media_item WHERE media_type != 'audio' "
                               "AND poster_path LIKE '%jw\\_%' ESCAPE '\\'").fetchall()
            for item_id, p in bad:
                conn.execute("UPDATE media_item SET poster_path=NULL, overview=NULL, meta_tried=0 WHERE id=?",
                             (item_id,))
            conn.commit()
            removed = 0
            if os.path.isdir(movie_core.POSTER_DIR):
                for fn in os.listdir(movie_core.POSTER_DIR):
                    if fn.startswith("jw_"):
                        os.remove(os.path.join(movie_core.POSTER_DIR, fn)); removed += 1
            print(f"Reset {len(bad)} movie(s) with JustWatch posters; deleted {removed} jw_ file(s).\n")

        rows = conn.execute("SELECT id, title, file_path, poster_path FROM media_item "
                            "WHERE media_type != 'audio'").fetchall()
        updated = 0
        for item_id, title, file_path, poster in rows:
            if not force and poster_exists(poster):
                continue
            meta = movie_core.lookup_metadata(file_path or title or "")
            sets, vals = [], []
            if meta.get("poster_path"):
                sets.append("poster_path=?"); vals.append(meta["poster_path"])
            if "overview" in cols and meta.get("overview"):
                sets.append("overview=?"); vals.append(meta["overview"])
            if "year" in cols and meta.get("year"):
                sets.append("year=?"); vals.append(meta["year"])
            if not sets:
                continue
            conn.execute(f"UPDATE media_item SET {', '.join(sets)} WHERE id=?", vals + [item_id])
            conn.commit()
            updated += 1
    except sqlite3.OperationalError as e:
        print(f"Database error: {e}.")
        return 1
    finally:
        conn.close()

    print(f"\nUpdated {updated} of {len(rows)} movie/video items.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
