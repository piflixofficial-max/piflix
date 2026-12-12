"""
youtube_playlist_scraper.py - YouTube playlist link -> playlists/<name>.csv

Usage:  python youtube_playlist_scraper.py "https://www.youtube.com/playlist?list=..."
No API key needed (uses yt-dlp).
"""
import sys

from playlist_core import PLAYLISTS_DIR, get_youtube_playlist_data, save_playlist_csv


def export_playlist(playlist_url, output_folder=PLAYLISTS_DIR):
    """Save the playlist as a CSV and return its path (None on failure)."""
    print("Fetching playlist data from YouTube...")
    try:
        name, tracks = get_youtube_playlist_data(playlist_url)
    except Exception as e:
        print(f"[ERROR] {e}")
        return None
    if not tracks:
        print("[ERROR] No videos found in this playlist.")
        return None
    path = save_playlist_csv(name, tracks, output_folder)
    print(f"Exported {len(tracks)} videos to: {path}")
    return path


if __name__ == "__main__":
    url = sys.argv[1] if len(sys.argv) > 1 else input("Enter YouTube Playlist URL: ").strip()
    if url:
        export_playlist(url)
    else:
        print("Invalid URL.")
