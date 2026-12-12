"""
piflix_kaggle_align.py - runs ON KAGGLE (a private notebook that  lyrics_pipeline.py --stage kaggle  pushes). You normally never run it yourself.

Input  (the private dataset <you>/piflix-lyrics-staging, flat files):
    <id>__original.<ext>   the song           <id>__staged.lrc   Gemini's lyrics      <id>__job.json   title, artist
Output (/kaggle/working/out):
    out/<id>/final.mp3     out/<id>/final.lrc     out/results.json   (a track that could not be done only appears in results.json)

Per song:
  1. a song that is not an mp3 is converted to mp3.
  2. the lyric lines (timestamps stripped) are force-aligned with stable-ts + Whisper -> exact [mm:ss.xx] times.
     If alignment fails the track falls back to Gemini's own timestamps, and result.json says so.
  3. the timed lyrics are written INTO the mp3 tags: USLT (the .lrc text) and SYLT (synchronized frames), old ones removed first.
"""
import glob
import json
import os
import shutil
import subprocess
import sys
import traceback

TEST = bool(os.environ.get('PIFLIX_KERNEL_TEST'))
IN_DIR = os.environ.get('PIFLIX_KAGGLE_INPUT', '/kaggle/input')
WORK_DIR = os.environ.get('PIFLIX_KAGGLE_OUT', '/kaggle/working')
OUT_DIR = os.path.join(WORK_DIR, 'out')


def _setup():
    """Install what is missing, find the dataset and import PiFlix's own helper modules that were shipped inside it."""
    if not TEST:
        subprocess.run([sys.executable, '-m', 'pip', 'install', '-q', 'stable-ts', 'openai-whisper', 'mutagen'], check=False)
        if not shutil.which('ffmpeg'):
            subprocess.run('apt-get install -y -qq ffmpeg', shell=True, check=False)
    hits = glob.glob(os.path.join(IN_DIR, '**', '*__job.json'), recursive=True)
    if not hits:
        raise SystemExit('no staged tracks found in ' + IN_DIR)
    folder = os.path.dirname(hits[0])
    sys.path.insert(0, folder)
    return folder


def load_model():
    import stable_whisper
    try:
        import torch
        gpu = bool(torch.cuda.is_available())
    except ImportError:
        gpu = False
    name = os.environ.get('PIFLIX_KAGGLE_MODEL') or ('large-v3' if gpu else 'small')
    print(f'Whisper model {name} on {"GPU" if gpu else "CPU"}', flush=True)
    return stable_whisper.load_model(name, device='cuda' if gpu else 'cpu')


def _ffmpeg(cmd):
    r = subprocess.run(['ffmpeg', '-y', '-loglevel', 'error'] + cmd, capture_output=True, text=True, stdin=subprocess.DEVNULL)
    return r.returncode == 0 and os.path.isfile(cmd[-1]) and os.path.getsize(cmd[-1]) > 1000


def to_mp3(src, dst):
    """Convert to a high-quality mp3, keeping the cover art when possible."""
    return (_ffmpeg(['-i', src, '-map', '0:a', '-map', '0:v?', '-c:a', 'libmp3lame', '-q:a', '2', '-c:v', 'copy',
                     '-map_metadata', '0', '-id3v2_version', '3', dst])
            or _ffmpeg(['-i', src, '-vn', '-c:a', 'libmp3lame', '-q:a', '2', '-map_metadata', '0', '-id3v2_version', '3', dst]))


def write_tags(path, lrc_text, lines):
    """Hard-code the lyrics into the mp3: remove old USLT/SYLT, then write USLT (the .lrc text) and SYLT (ms timestamps)."""
    from mutagen.id3 import ID3, ID3NoHeaderError, SYLT, USLT
    try:
        tags = ID3(path)
    except ID3NoHeaderError:
        tags = ID3()
    tags.delall('USLT')
    tags.delall('SYLT')
    tags.add(USLT(encoding=3, lang='XXX', desc='', text=lrc_text))
    tags.add(SYLT(encoding=3, lang='XXX', format=2, type=1, desc='',
                  text=[(l['text'], int(round(l['t'] * 1000))) for l in lines]))
    tags.save(path, v2_version=3)


def align_lines(model, clean, texts, lang, duration):
    """Forced alignment on the clean audio -> (lines, score). Raises ValueError with the reason when it does not look right."""
    import lyrics_sync
    import lyrics_pipeline as P
    aligned = model.align(clean, '\n'.join(texts), language=lang, original_split=True)
    starts = lyrics_sync.monotonic(lyrics_sync.starts_from_result(aligned, texts)[0])
    bad = lyrics_sync.validate_starts(starts, duration)
    if bad:
        raise ValueError(bad)
    probs = [getattr(w, 'probability', None) for w in aligned.all_words()]
    probs = [p for p in probs if p is not None]
    score = sum(probs) / len(probs) if probs else None
    if score is not None and score < P.MIN_SCORE:
        raise ValueError(f'Whisper is not sure these words are sung (score {score:.2f})')
    if starts and duration and starts[-1] < 0.45 * duration:
        raise ValueError(f'aligned lyrics end at {int(100 * starts[-1] / duration)}% of the song')
    return [{'t': t, 'text': x} for x, t in zip(texts, starts)], score


def process(job, folder, model, work):
    import lyrics_core
    import lyrics_pipeline as P
    import lyrics_sync
    tid = job['track_id']
    ext = job.get('original_ext') or '.mp3'
    src = os.path.join(folder, f'{tid}__original{ext}')
    with open(os.path.join(folder, f'{tid}__staged.lrc'), encoding='utf-8') as f:
        staged = [l for l in lyrics_core.parse_lrc(f.read()) if l['text'].strip()]
    texts = [l['text'] for l in staged]
    duration = float(job.get('duration') or 0) or P.probe_duration(src)
    result = {'track_id': tid, 'ok': False, 'converted': ext != '.mp3', 'aligned': False,
              'new_duration': duration, 'score': None, 'note': ''}
    notes = []
    clean = src
    if ext != '.mp3':
        clean = os.path.join(work, 'clean.mp3')
        if not to_mp3(src, clean):
            result['note'] = 'ffmpeg could not convert this track; left unchanged'
            return result
    new_duration = P.probe_duration(clean) or duration
    lang = P.guess_language(' '.join(texts))
    if lang == 'en':                                    # Latin script can be many languages: let Whisper listen
        try:
            lang = model.transcribe(clean).language or lang
        except Exception as e:
            print('    language detection failed:', e, flush=True)
    try:
        lines, score = align_lines(model, clean, texts, lang, new_duration)
        result.update(aligned=True, score=round(score, 3) if score is not None else None)
    except Exception as e:                                             # alignment failed: Gemini's own timings
        bad = lyrics_sync.validate_starts([l['t'] for l in staged], new_duration)
        if bad:
            result['note'] = f'alignment failed ({str(e)[:80]}) and Gemini timings are not usable either ({bad}); left unchanged'
            return result
        lines = staged
        notes.append(f'WARNING: alignment failed ({str(e)[:80]}); used Gemini timings')
    lrc_text = lyrics_core.to_lrc_text({'synced': True, 'lines': lines}, job.get('title', ''), job.get('artist', ''))
    out = os.path.join(OUT_DIR, str(tid))
    os.makedirs(out, exist_ok=True)
    final = os.path.join(out, 'final.mp3')
    shutil.copyfile(clean, final)
    write_tags(final, lrc_text, lines)
    with open(os.path.join(out, 'final.lrc'), 'w', encoding='utf-8') as f:
        f.write(lrc_text)
    result.update(ok=True, new_duration=new_duration, note='; '.join(notes) or 'aligned')
    return result


def _save_results(results):
    os.makedirs(OUT_DIR, exist_ok=True)
    with open(os.path.join(OUT_DIR, 'results.json'), 'w', encoding='utf-8') as f:
        json.dump({'results': results}, f)


def main():
    folder = _setup()
    jobs = []
    for jp in sorted(glob.glob(os.path.join(folder, '*__job.json'))):
        with open(jp, encoding='utf-8') as f:
            jobs.append(json.load(f))
    os.makedirs(OUT_DIR, exist_ok=True)
    model = load_model()
    results = []
    for i, job in enumerate(jobs, 1):
        print(f"[{i}/{len(jobs)}] {job.get('artist')} - {job.get('title')}", flush=True)
        work = os.path.join(WORK_DIR, f"_work_{job['track_id']}")
        os.makedirs(work, exist_ok=True)
        try:
            res = process(job, folder, model, work)
        except Exception as e:                                         # one bad track never stops the batch
            traceback.print_exc()
            res = {'track_id': job['track_id'], 'ok': False, 'new_duration': None, 'note': 'error: ' + str(e)[:200]}
        finally:
            shutil.rmtree(work, ignore_errors=True)
        results.append(res)
        _save_results(results)                                         # saved after every track, so a crash loses nothing
        print('   ', res.get('note'), flush=True)
    print('all tracks processed', flush=True)


if not os.environ.get('PIFLIX_KERNEL_NO_RUN'):
    main()
