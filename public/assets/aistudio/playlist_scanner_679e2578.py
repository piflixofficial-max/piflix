"""
playlist_scanner.py - Streamlit page: paste a Spotify/YouTube playlist link,
get playlists/<name>.csv.     Run with:  streamlit run playlist_scanner.py
"""
import streamlit as st

import csv
import io

from playlist_core import CSV_COLUMNS, PLAYLISTS_DIR, get_keys, import_playlist, read_playlist_csv

st.set_page_config(page_title="Playlist to CSV Exporter", page_icon="🎵", layout="centered")
st.title("🎵 Playlist Link Extractor & CSV Exporter")
st.write(f"Paste a Spotify or YouTube playlist link. The CSV is saved in `{PLAYLISTS_DIR}`.")

keys = get_keys()
st.sidebar.header("API Credentials (optional)")
st.sidebar.write("YouTube works without a key. Spotify needs a Client ID and Secret, "
                 "otherwise the browser scraper is used.")
spotify_id = st.sidebar.text_input("Spotify Client ID", value=keys["spotify_client_id"] or "", type="password")
spotify_secret = st.sidebar.text_input("Spotify Client Secret", value=keys["spotify_client_secret"] or "", type="password")
youtube_key = st.sidebar.text_input("YouTube Data API Key (optional)", value=keys["youtube_api_key"] or "", type="password")
allow_scraper = st.sidebar.checkbox("Use browser scraper for Spotify if no keys", value=True)

playlist_url = st.text_input(
    "Playlist URL",
    placeholder="https://open.spotify.com/playlist/... or https://www.youtube.com/playlist?list=...",
)

if st.button("Extract Playlist & Generate CSV", type="primary"):
    if not playlist_url:
        st.error("Please enter a playlist URL.")
    else:
        try:
            with st.spinner("Fetching playlist details and tracks..."):
                result = import_playlist(
                    playlist_url,
                    spotify_id=spotify_id or None,
                    spotify_secret=spotify_secret or None,
                    youtube_key=youtube_key or None,
                    allow_scraper=allow_scraper,
                    log=st.write,
                )
            st.success(f"Saved **{result['name']}** ({result['count']} tracks, via {result['method']}) "
                       f"to `{result['path']}`")
            st.info("master_playlist.csv was updated automatically. "
                    "Run downloader_ui.py to download the new songs.")
            rows = read_playlist_csv(result["path"])
            st.dataframe(rows)
            buf = io.StringIO()
            writer = csv.DictWriter(buf, fieldnames=CSV_COLUMNS, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
            st.download_button(
                label="📥 Download CSV",
                data=buf.getvalue().encode("utf-8-sig"),
                file_name=f"{result['name']}.csv",
                mime="text/csv",
            )
        except Exception as e:
            st.error(f"An error occurred: {e}")
