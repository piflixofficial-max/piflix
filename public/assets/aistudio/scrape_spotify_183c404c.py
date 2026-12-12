"""
scrape_spotify.py - Spotify playlist link -> playlists/<name>.csv  (no API keys)

Usage:  python scrape_spotify.py "https://open.spotify.com/playlist/..."
        python scrape_spotify.py "<url>" --no-filter     (keep every language)

Needs:  pip install playwright   and   playwright install chromium
It reads the public web page, so it can break if Spotify changes its layout.
Prefer the API route (playlist_scanner.py) when you have a Client ID/Secret.

PiFlix itself tries the Selenium scraper in playlist_core.py first and runs this script as the
fallback (see "spotify_scraper" in playlist_core.py). Both produce the same CSV.
"""
import argparse
import asyncio

from playwright.async_api import async_playwright

# the language filter and the title parser live in playlist_core so both scrapers behave the same
from playlist_core import PLAYLISTS_DIR, is_target_language, save_playlist_csv, spotify_title_to_name


async def run_single_scan(playlist_url, pass_number, language_filter=True):
    async with async_playwright() as p:
        print(f"Launching headless browser for pass {pass_number}...")
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context(viewport={"width": 1280, "height": 3000})
        page = await context.new_page()
        # NOT wait_until="networkidle": Spotify keeps connections open, so 'networkidle' never
        # happens and goto() timed out after 30 s before a single track was read.
        await page.goto(playlist_url, wait_until="domcontentloaded", timeout=60000)

        try:
            print("Waiting for tracks to load...")
            await page.wait_for_selector('div[data-testid="tracklist-row"]', timeout=20000)
        except Exception:
            print("Tracks did not load in time. The playlist might be private, or the URL is invalid.")

        try:
            playlist_title = spotify_title_to_name(await page.title())
        except Exception:
            playlist_title = "Spotify_Playlist"

        # A dict keeps tracks in the order they were first seen (= playlist order)
        scraped = {}
        filtered = set()      # tracks skipped by the language filter
        last_count = 0
        no_change = 0
        await page.mouse.move(600, 500)

        while no_change < 10:
            for row in await page.query_selector_all('div[data-testid="tracklist-row"]'):
                try:
                    if await row.query_selector('button[data-testid="add-button"]'):
                        continue  # "recommended" row, not part of the playlist
                    title_elem = await row.query_selector('a[data-testid="internal-track-link"]')
                    if not title_elem:
                        continue
                    title = (await title_elem.inner_text()).strip()
                    if not title:
                        continue  # row is still rendering
                    artists = [await a.inner_text() for a in await row.query_selector_all('a[href*="/artist/"]')]
                    artist_str = ", ".join(artists) if artists else "Unknown Artist"

                    href = await title_elem.get_attribute("href")
                    link = f"https://open.spotify.com{href}" if href else ""
                    key = link or f"{title}-{artist_str}"

                    if language_filter and not (is_target_language(title) and is_target_language(artist_str)):
                        filtered.add(key)
                        continue

                    if key not in scraped:
                        scraped[key] = {"Title": title, "Artist": artist_str, "Link": link, "URL": ""}
                except Exception:
                    continue

            if len(scraped) == last_count:
                no_change += 1
            else:
                no_change = 0
                last_count = len(scraped)
            await page.mouse.wheel(0, 1000)
            await page.wait_for_timeout(1200)

        await browser.close()
        print(f"Pass {pass_number} finished: {len(scraped)} tracks.")
        if filtered:
            print(f"  {len(filtered)} track(s) skipped by the language filter "
                  f"(Hebrew/Arabic/Cyrillic/CJK). Run with --no-filter to keep them.")
        return playlist_title, scraped


async def scrape_playlist(playlist_url, language_filter=True, output_folder=PLAYLISTS_DIR):
    """Two passes; only tracks seen in both are kept, in playlist order."""
    title, pass1 = await run_single_scan(playlist_url, 1, language_filter)
    _, pass2 = await run_single_scan(playlist_url, 2, language_filter)

    verified = [pass1[k] for k in pass1 if k in pass2]   # keeps pass-1 order
    dropped = len(pass1) - len(verified)
    if dropped:
        print(f"{dropped} track(s) were not seen in both passes and were left out.")
    if not verified:
        print("No verified tracks found.")
        return None
    path = save_playlist_csv(title, verified, output_folder, owner_url=playlist_url)
    print(f"Saved {len(verified)} tracks to: {path}")
    print(f"CSV: {path}")          # PiFlix reads this line
    return path


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Scrape a Spotify playlist into a CSV.")
    parser.add_argument("url", nargs="?", help="Spotify playlist URL")
    parser.add_argument("--no-filter", action="store_true", help="keep songs in every language")
    args = parser.parse_args()
    url = args.url or input("Enter Spotify playlist URL: ").strip()
    if url:
        asyncio.run(scrape_playlist(url, language_filter=not args.no_filter))
    else:
        print("Invalid URL.")
