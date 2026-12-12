# Automatic Lyrics pipeline

No run/stop buttons and no ad handling.

0. **LRCLIB first** (`lyrics_lrclib.py`): every song gets LRCLIB lyrics downloaded into its own folder `lyrics_lrclib/<song>.lrc` (synced) or `.txt` (plain) -
   NOT metadata/lyrics. A background thread does the whole library a batch at a time; new downloads and songs a listener opens are done at once.
   Until Gemini has finished a song, the player shows this LRCLIB draft (order: Gemini -> lyrics_lrclib -> .lrc next to the song -> embedded tags).
1. New downloads go first, then every other library song without lyrics, `batch_size` at a time.
2. **Gemini** gets the song AND the LRCLIB lyrics: it checks the words against the audio, tightens the timing and adds timestamps to plain `.txt`
   drafts. A wrong or unusable draft is dropped and Gemini writes the lyrics from the audio alone. Without a draft it listens and writes synced lyrics (full-song check), then listens again and proofreads them. Only the checked version is saved
   to `metadata/lyrics/<song>.lrc`. If the check fails, the song is retried later.
3. **Whisper** (stable-ts, running on this machine - nothing is uploaded anywhere) then, right after each Gemini batch and every `auto_hours`:
   - aligns Gemini's lines to the audio (exact `[mm:ss.xx]` times),
   - **fixes the timing**: a line that Whisper puts far from where its neighbours say it belongs is moved back; if too many lines needed that,
     Gemini's timings are kept; every line is shown 0.15 s before it is sung,
   - **checks the lyrics are the full song**: every stretch of 25 s or more without a lyric line (intro, break, end) is cut out and Whisper
     listens to it. If it hears sung words, the song is marked `POSSIBLY MISSING LYRICS at mm:ss-mm:ss` (log, `instance/lyrics_reports.json`,
     and the next Gemini run is told where to listen again),
   - converts non-mp3 songs to mp3 and writes USLT + SYLT tags. The audio is never cut.
4. If Gemini's limit is used up or a login fails, it waits an hour and continues by itself.

Setup (once): a Gemini API key or CLI login on the admin card, plus `pip install stable-ts` and ffmpeg for Whisper (add `faster-whisper` and pick the
"faster" backend on a small server). Old files are backed up in `instance/lyrics_backups`.

Which songs have full lyrics? `python lyrics_pipeline.py --audit` (or "Check all lyrics" on the admin card) lists songs with no lyrics, lyrics
without timestamps, lyrics that stop before the end, and broken timing. `--audit --requeue` sends them through the pipeline again.

Tests: `python test_lyrics_pipeline.py`

## Several Gemini API keys (faster, fewer limit errors)

Add up to **5 API keys** on the admin lyrics card (Gemini box -> "Add a key"). Each is checked with Google, then stored in `./private/gemini_key.json`
(owner-only, never sent back to the browser). Environment alternative: `GEMINI_API_KEYS=key1,key2,...`.

* The Gemini stage then runs **one song per key at the same time** (setting "Songs at the same time", 1-5; lower it if the server gets slow). The log
  lines of each worker start with `[A]`, `[B]`, ...
* A key at its **per-minute limit** rests 75 s while the others carry on with its song; a key at its **daily limit** (or rejected by Google) is given up
  for the run and a spare key (when "songs at the same time" is lower than the number of keys) takes over. Nothing is marked failed because of a limit.
* If every key is used up the songs stay *pending* and the run ends normally; the automatic queue tries again later.
* **Create every key in its own Google project** (AI Studio -> Create API key -> new project). Keys of the same project share one limit and add no speed.
