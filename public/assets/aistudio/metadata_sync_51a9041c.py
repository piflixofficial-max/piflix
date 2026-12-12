"""
metadata_sync.py - apply downloaded song metadata (metadata/wiki_data.json) to the PiFlix
database without starting the web server.
"""
import os
import sqlite3
import sys

import jiosaavn_scanner

HERE = os.path.dirname(os.path.abspath(__file__))

def find_database():
    candidates = [os.environ.get("PIFLIX_DB") or "",
                  os.path.join(HERE, "instance", "piflix.db"),
                  os.path.join(HERE, "piflix.db")]
    return next((p for p in candidates if p and os.path.exists(p)), None)

def main():
    db_path = find_database()
    if not db_path:
        print("Error: piflix.db not found. Set PIFLIX_DB to its path.")
        return 1

    if "--fetch" in sys.argv[1:]:
        jiosaavn_scanner.run_scanner()

    cache = jiosaavn_scanner.load_cache()
    if not cache:
        print(f"No metadata in {jiosaavn_scanner.WIKI_JSON}. Run with --fetch.")
        return 1
    index = jiosaavn_scanner.build_match_index(cache)

    print(f"Database: {db_path}")
    print(f"Metadata: {jiosaavn_scanner.WIKI_JSON} ({len(cache)} entries)\n")

    conn = sqlite3.connect(db_path, timeout=30)
    updated = 0
    try:
        rows = conn.execute("SELECT id, title, artist, album, file_path, poster_path "
                            "FROM media_item WHERE media_type='audio'").fetchall()
        for track_id, title, artist, album, file_path, poster in rows:
            base = os.path.splitext(os.path.basename(file_path))[0]
            data = jiosaavn_scanner.match_track(index, base)
            if not data:
                continue
            new_title = data.get("title") or title
            new_artist = data.get("artist") or artist
            new_album = data.get("album") or album
            new_poster = jiosaavn_scanner.resolve_art(data.get("local_art")) or poster
            if (new_title, new_artist, new_album, new_poster) != (title, artist, album, poster):
                conn.execute("UPDATE media_item SET title=?, artist=?, album=?, poster_path=? WHERE id=?",
                             (new_title, new_artist, new_album, new_poster, track_id))
                updated += 1
        conn.commit()
    except sqlite3.OperationalError as e:
        print(f"Database error: {e}.")
        return 1
    finally:
        conn.close()

    print(f"Updated metadata and album art for {updated} of {len(rows)} audio tracks.")
    return 0

if __name__ == "__main__":
    sys.exit(main())