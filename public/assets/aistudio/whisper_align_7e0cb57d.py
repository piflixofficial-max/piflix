"""
whisper_align.py - Stage 2 of the lyrics pipeline, running Whisper (stable-ts) on THIS machine. No Kaggle, no uploads.

For every song that Stage 1 (Gemini) staged it:
  1. converts a song that is not an mp3 to mp3 (ffmpeg; the original is backed up when it is replaced),
  2. force-aligns Gemini's lyric lines with Whisper -> a start time for every line,
  3. FIXES THE TIMING: Gemini's own timestamps are rough but never wildly wrong, so any line Whisper places far away from where its
     neighbours say it should be (a held note, an instrumental break, a repeated chorus matched to the wrong place) is moved back;
     if too many lines needed that, the alignment is not trusted and Gemini's timings are kept,
  4. CHECKS THE LYRICS ARE THE FULL SONG: every long stretch without a lyric line (the intro, a break, the end) is cut out and Whisper
     listens to it. If it hears sung words there, the song is flagged "possibly missing lyrics at mm:ss - mm:ss",
  5. writes the timed lyrics INTO the mp3 tags (USLT = the .lrc text, SYLT = synchronized frames).

Output goes to  <work>/out/<id>/final.mp3, final.lrc  and  <work>/out/results.json  - the same files the old Kaggle notebook produced, so
lyrics_pipeline.apply_track() is unchanged.

Setup (once):   pip install stable-ts          (installs openai-whisper + torch)     + ffmpeg
Lighter option: pip install stable-ts faster-whisper   and set the backend to "faster" (int8 on CPU: about 4x less RAM, much faster)
"""
import gc
import json
import os
import re
import shutil
import statistics
import subprocess
import traceback

# ---- timing ----
MIN_SCORE = 0.40               # Whisper confidence needed before aligned lyrics are accepted
MAX_DRIFT = 6.0                # a line more than this many seconds away from where its neighbours' offset puts it is moved back
MAX_FIXED_FRACTION = 0.35      # ... if more than this share of the lines needed moving, the alignment is not trusted at all
OFFSET_WINDOW = 3              # neighbours on each side that vote for the local Gemini -> Whisper offset
LEAD_IN = 0.15                 # seconds: a line is shown this much before it is sung, so the highlight never feels late
MIN_LINE_GAP = 0.05            # seconds: two lines never start at the same moment
# ---- completeness ----
GAP_CHECK_SEC = 25.0           # a stretch without lyrics at least this long (intro / break / end) is listened to
GAP_MARGIN = 3.0               # seconds trimmed from both ends of such a stretch (the neighbouring lines' own singing)
HEARD_MIN_WORDS = 6            # at least this many confidently heard words = "someone is singing here"
HEARD_MIN_PROB = 0.50          # a word counts as heard when Whisper is at least this sure of it
MAX_GAPS_CHECKED = 8           # per song (a cost limit)
HALLUCINATIONS = ('thanks for watching', 'thank you for watching', 'subtitles by', 'amara.org', 'subscribe', 'www.', 'http', '.com',
                  'like and subscribe', 'please subscribe', 'transcribed by')

MODEL_CHOICES = ('tiny', 'base', 'small', 'medium', 'large-v3')


def say(*parts):
    try:
        print(*parts, flush=True)
    except UnicodeEncodeError:                                 # Windows cp1252 console and a Hindi / Punjabi line: never crash a song over a log line
        print(' '.join(str(x) for x in parts).encode('ascii', 'backslashreplace').decode('ascii'), flush=True)


# --------------------------------------------------------------------------
# pure helpers (no Whisper needed - these are what the tests exercise)
# --------------------------------------------------------------------------
def fix_outliers(aligned, draft, tol=MAX_DRIFT, window=OFFSET_WINDOW):
    """aligned / draft: start times (s) of the same lines from Whisper / from Gemini. -> (fixed starts, number of lines moved).
    offset_i = aligned_i - draft_i. For each line the median offset of its neighbours (not itself) says where it should be; if the line
    itself disagrees by more than `tol` seconds it is replaced by draft_i + that median offset. A smooth drift of Gemini's timings is
    therefore kept (it is real), a single wild line is not."""
    n = len(aligned)
    if n != len(draft) or n < 3:
        return list(aligned), 0
    off = [a - d for a, d in zip(aligned, draft)]
    out, moved = list(aligned), 0
    for i in range(n):
        lo, hi = max(0, i - window), min(n, i + window + 1)
        neigh = [off[j] for j in range(lo, hi) if j != i]
        if not neigh:
            continue
        med = statistics.median(neigh)
        if abs(off[i] - med) > tol:
            out[i] = draft[i] + med
            moved += 1
    return out, moved


def finish_starts(starts, duration=None, lead_in=LEAD_IN):
    """Final clean-up: shift every line a hair earlier, never before 0, strictly increasing, never past the end of the song."""
    out, last = [], -1.0
    for t in starts:
        t = max(0.0, float(t) - lead_in)
        t = max(t, last + MIN_LINE_GAP) if last >= 0 else t
        out.append(round(t, 2))
        last = t
    if duration and out and out[-1] > duration:
        out = [round(min(t, max(0.0, duration - 0.5 * (len(out) - i))), 2) for i, t in enumerate(out)]
    return out


def line_ends(starts, texts, ends=None):
    """Estimated moment each line stops being sung: Whisper's own segment end when we have it, else ~0.45 s per word (2 s - 10 s),
    and never after the next line starts."""
    out = []
    for i, (s, tx) in enumerate(zip(starts, texts)):
        if ends and i < len(ends) and ends[i] is not None and ends[i] > s:
            e = float(ends[i])
        else:
            e = s + min(10.0, max(2.0, 0.45 * len(str(tx).split())))
        if i + 1 < len(starts):
            e = min(e, starts[i + 1])
        out.append(e)
    return out


def lyric_gaps(starts, texts, duration, ends=None, min_gap=GAP_CHECK_SEC):
    """Stretches of the song without any lyric line, long enough that a missing verse could hide there: the start of the song, the
    breaks between lines and the end. -> [(from_s, to_s)]"""
    if not starts:
        return [(0.0, float(duration))] if duration and duration >= min_gap else []
    ends_ = line_ends(starts, texts, ends)
    gaps = []
    if starts[0] >= min_gap:
        gaps.append((0.0, float(starts[0])))
    for i in range(len(starts) - 1):
        if starts[i + 1] - ends_[i] >= min_gap:
            gaps.append((float(ends_[i]), float(starts[i + 1])))
    if duration and duration - ends_[-1] >= min_gap:
        gaps.append((float(ends_[-1]), float(duration)))
    return gaps


def sung_words(words):
    """words: [(text, probability)] heard in a stretch -> (count of confidently heard words, the text) with Whisper's habit of making
    up 'thanks for watching' / repeating one word over music filtered out."""
    good = [(w.strip(), p) for w, p in words if w and w.strip() and (p is None or p >= HEARD_MIN_PROB)]
    text = ' '.join(w for w, _ in good)
    low = text.lower()
    if any(h in low for h in HALLUCINATIONS):
        return 0, ''
    toks = [re.sub(r'\W+', '', w.lower()) for w, _ in good]
    toks = [t for t in toks if t]
    if len(toks) >= 6 and len(set(toks)) / len(toks) < 0.4:        # "la la la la la" or a decoding loop
        return 0, ''
    return len(good), text


def fmt(sec):
    sec = max(0, int(round(float(sec))))
    return f'{sec // 60}:{sec % 60:02d}'


def describe_gaps(gaps):
    return ', '.join(f'{fmt(g["from"])}-{fmt(g["to"])}' for g in gaps)


# --------------------------------------------------------------------------
# environment: is Whisper there, which device, which model
# --------------------------------------------------------------------------
def _has(module):
    import importlib.util
    try:
        return importlib.util.find_spec(module) is not None
    except (ImportError, ValueError):
        return False


def device_name(want='auto'):
    """'cuda' when asked for (or auto) and torch sees a GPU, else 'cpu'. faster-whisper without torch: asks CTranslate2."""
    if want == 'cpu':
        return 'cpu'
    try:
        import torch
        if torch.cuda.is_available():
            return 'cuda'
    except Exception:
        pass
    if _has('ctranslate2'):
        try:
            import ctranslate2
            if ctranslate2.get_cuda_device_count() > 0:
                return 'cuda'
        except Exception:
            pass
    return 'cpu'


def environment(backend='openai', model='small', device='auto'):
    """-> {'installed', 'ready', 'backend', 'model', 'device', 'message', 'instructions'} - what the admin card shows.
    Nothing is loaded or downloaded here: it only looks whether the pieces are installed."""
    info = {'installed': False, 'ready': False, 'backend': backend, 'model': model, 'device': '', 'message': '', 'instructions': ''}
    if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):
        info.update(message='ffmpeg / ffprobe were not found on this machine.',
                    instructions='Install ffmpeg (Windows: winget install ffmpeg   |   Linux: sudo apt install ffmpeg) and restart PiFlix.')
        return info
    if not _has('stable_whisper'):
        info.update(message='Whisper (stable-ts) is not installed on this machine.',
                    instructions='Run:  pip install -U stable-ts' + ('   and   pip install -U faster-whisper' if backend == 'faster' else '')
                    + '\nOn a machine without a GPU install the small CPU build of PyTorch first:  '
                    'pip install torch --index-url https://download.pytorch.org/whl/cpu')
        return info
    if backend == 'faster' and not _has('faster_whisper'):
        info.update(message='The faster-whisper backend is selected but not installed.',
                    instructions='Run:  pip install -U faster-whisper   (or choose the "openai" backend).')
        return info
    if backend != 'faster' and not _has('whisper'):
        info.update(message='openai-whisper is not installed (stable-ts needs it).', instructions='Run:  pip install -U openai-whisper')
        return info
    if not _has('mutagen'):
        info.update(message='mutagen is not installed (it writes the lyrics into the mp3).', instructions='Run:  pip install -U mutagen')
        return info
    dev = device_name(device)
    info.update(installed=True, ready=True, device=dev,
                message=f'Whisper {model} ({"faster-whisper" if backend == "faster" else "openai-whisper"}) on {"GPU" if dev == "cuda" else "CPU"} '
                        'is ready. The model is downloaded the first time it is used.')
    if dev == 'cpu' and model in ('medium', 'large-v3'):
        info['message'] += f' ({model} on a CPU is very slow - "small" is usually enough.)'
    return info


_MODEL = {'key': None, 'model': None}


def load_model(name='small', backend='openai', device='auto'):
    """The Whisper model (cached for the rest of the process)."""
    dev = device_name(device)
    key = (name, backend, dev)
    if _MODEL['key'] == key:
        return _MODEL['model']
    free_model()
    import stable_whisper
    say(f'Loading Whisper {name} ({backend}) on {"GPU" if dev == "cuda" else "CPU"} ... (the first time this downloads the model)')
    if backend == 'faster':
        model = stable_whisper.load_faster_whisper(name, device=dev, compute_type='float16' if dev == 'cuda' else 'int8')
    else:
        model = stable_whisper.load_model(name, device=dev)
    _MODEL.update(key=key, model=model)
    return model


def free_model():
    _MODEL.update(key=None, model=None)
    gc.collect()
    try:
        import torch
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:
        pass


# --------------------------------------------------------------------------
# ffmpeg
# --------------------------------------------------------------------------
def _ffmpeg(cmd):
    r = subprocess.run(['ffmpeg', '-y', '-loglevel', 'error'] + cmd, capture_output=True, text=True, stdin=subprocess.DEVNULL)
    return r.returncode == 0 and os.path.isfile(cmd[-1]) and os.path.getsize(cmd[-1]) > 1000


def to_mp3(src, dst):
    """Convert to a high-quality mp3, keeping the cover art when possible."""
    return (_ffmpeg(['-i', src, '-map', '0:a', '-map', '0:v?', '-c:a', 'libmp3lame', '-q:a', '2', '-c:v', 'copy',
                     '-map_metadata', '0', '-id3v2_version', '3', dst])
            or _ffmpeg(['-i', src, '-vn', '-c:a', 'libmp3lame', '-q:a', '2', '-map_metadata', '0', '-id3v2_version', '3', dst]))


def cut_slice(src, a, b, dst):
    """16 kHz mono wav of src between a and b seconds (what Whisper wants). The song itself is never cut."""
    return _ffmpeg(['-ss', f'{a:.2f}', '-t', f'{max(0.5, b - a):.2f}', '-i', src, '-vn', '-ac', '1', '-ar', '16000', dst])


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


# --------------------------------------------------------------------------
# alignment + timing fix
# --------------------------------------------------------------------------
def align_lines(model, audio, texts, draft, lang, duration):
    """Whisper forced alignment of the lyric lines + the timing fix. -> (starts, ends, score, moved).
    Raises ValueError with the reason when the result does not look right (the caller then keeps Gemini's timings)."""
    import lyrics_sync
    aligned = model.align(audio, '\n'.join(texts), language=lang, original_split=True, failure_threshold=0.5)
    if aligned is None:
        raise ValueError('Whisper could not align these lyrics to the audio')
    raw, _method = lyrics_sync.starts_from_result(aligned, texts)
    segs = list(getattr(aligned, 'segments', []) or [])
    ends = [float(s.end) for s in segs] if len(segs) == len(texts) else None
    probs = [getattr(w, 'probability', None) for w in aligned.all_words()]
    probs = [p for p in probs if p is not None]
    score = sum(probs) / len(probs) if probs else None
    if score is not None and score < MIN_SCORE:
        raise ValueError(f'Whisper is not sure these words are sung (score {score:.2f})')
    # the fix works on Whisper's own times: forcing them to increase first would let one wild line drag the lines after it along
    fixed, moved = fix_outliers(raw, draft)
    if moved > MAX_FIXED_FRACTION * len(texts):
        raise ValueError(f'{moved} of {len(texts)} lines were far from where Gemini heard them - the alignment is not reliable')
    fixed = lyrics_sync.monotonic(fixed)
    bad = lyrics_sync.validate_starts(fixed, duration)
    if bad:
        raise ValueError(bad)
    if fixed and duration and fixed[-1] < 0.45 * duration:
        raise ValueError(f'aligned lyrics end at {int(100 * fixed[-1] / duration)}% of the song')
    return fixed, ends, score, moved


def listen_to_gap(model, audio, a, b, lang, work):
    """Cut the stretch a..b out of the audio and let Whisper listen to it. -> (confident words, their text)."""
    wav = os.path.join(work, f'gap_{int(a)}_{int(b)}.wav')
    if not cut_slice(audio, a, b, wav):
        return 0, ''
    try:
        res = model.transcribe(wav, language=lang, condition_on_previous_text=False)
    finally:
        try:
            os.remove(wav)
        except OSError:
            pass
    words = []
    for seg in list(getattr(res, 'segments', []) or []):
        if (getattr(seg, 'no_speech_prob', None) or 0) > 0.6:       # Whisper itself says: no speech in this segment
            continue
        for w in (getattr(seg, 'words', None) or []):
            words.append((getattr(w, 'word', ''), getattr(w, 'probability', None)))
    return sung_words(words)


def check_full_song(model, audio, starts, texts, ends, duration, lang, work):
    """Is anything sung where the lyrics have no line? -> list of {'from', 'to', 'words', 'text'} (empty = the lyrics look complete)."""
    found = []
    for a, b in lyric_gaps(starts, texts, duration, ends)[:MAX_GAPS_CHECKED]:
        a2, b2 = a + GAP_MARGIN, b - GAP_MARGIN
        if b2 - a2 < 8:
            continue
        try:
            n, text = listen_to_gap(model, audio, a2, b2, lang, work)
        except Exception as e:                                       # a stretch that cannot be listened to is skipped, not a failure
            say(f'    could not listen to {fmt(a)}-{fmt(b)}: {str(e)[:80]}')
            continue
        if n >= HEARD_MIN_WORDS:
            found.append({'from': round(a, 1), 'to': round(b, 1), 'words': n, 'text': text[:80]})
    return found


# --------------------------------------------------------------------------
# one song
# --------------------------------------------------------------------------
def process_job(job, src, staged_lrc, model, work, out_root, check_gaps=True):
    """job = Stage 1's job.json; src = the song as it is in the library (read only); staged_lrc = Gemini's lyrics for it.
    -> result dict ('ok', 'converted', 'aligned', 'score', 'new_duration', 'note' + 'complete', 'gaps', 'moved')."""
    import lyrics_core
    import lyrics_pipeline as P
    import lyrics_sync
    tid = job['track_id']
    ext = os.path.splitext(src)[1].lower() or '.mp3'
    with open(staged_lrc, encoding='utf-8') as f:
        staged = [l for l in lyrics_core.parse_lrc(f.read()) if l['text'].strip()]
    texts, draft = [l['text'] for l in staged], [float(l['t']) for l in staged]
    duration = float(job.get('duration') or 0) or P.probe_duration(src)
    result = {'track_id': tid, 'ok': False, 'converted': ext != '.mp3', 'aligned': False, 'new_duration': duration, 'score': None,
              'complete': None, 'gaps': [], 'moved': 0, 'note': ''}
    notes = []
    clean = src
    if ext != '.mp3':
        clean = os.path.join(work, 'clean.mp3')
        if not to_mp3(src, clean):
            result['note'] = 'ffmpeg could not convert this track; left unchanged'
            return result
    new_duration = P.probe_duration(clean) or duration
    lang = P.guess_language(' '.join(texts))
    if lang == 'en':                                    # Latin script can be many languages (Hinglish!): let Whisper listen first
        try:
            lang = model.transcribe(clean).language or lang
        except Exception as e:
            say('    language detection failed: ' + str(e)[:80])
    ends = None
    try:
        starts, ends, score, moved = align_lines(model, clean, texts, draft, lang, new_duration)
        result.update(aligned=True, score=round(score, 3) if score is not None else None, moved=moved)
        if moved:
            notes.append(f'{moved} line(s) moved back to where Gemini heard them')
    except Exception as e:                                             # alignment failed: Gemini's own timings
        bad = lyrics_sync.validate_starts(draft, new_duration)
        if bad:
            result['note'] = f'alignment failed ({str(e)[:80]}) and Gemini timings are not usable either ({bad}); left unchanged'
            return result
        starts = lyrics_sync.monotonic(draft)
        notes.append(f'WARNING: alignment failed ({str(e)[:80]}); used Gemini timings')
    if check_gaps:
        gaps = check_full_song(model, clean, starts, texts, ends, new_duration, lang, work)
        result.update(complete=not gaps, gaps=gaps)
        if gaps:
            notes.append('POSSIBLY MISSING LYRICS at ' + describe_gaps(gaps))
    starts = finish_starts(starts, new_duration)
    lines = [{'t': t, 'text': x} for x, t in zip(texts, starts)]
    lrc_text = lyrics_core.to_lrc_text({'synced': True, 'lines': lines}, job.get('title', ''), job.get('artist', ''))
    out = os.path.join(out_root, str(tid))
    os.makedirs(out, exist_ok=True)
    final = os.path.join(out, 'final.mp3')
    shutil.copyfile(clean, final)
    write_tags(final, lrc_text, lines)
    with open(os.path.join(out, 'final.lrc'), 'w', encoding='utf-8') as f:
        f.write(lrc_text)
    result.update(ok=True, new_duration=new_duration, note='; '.join(notes) or 'aligned')
    return result


def run_jobs(jobs, paths_for, out_root, work_root, settings, log=say, should_stop=lambda: False):
    """Process the jobs one by one with one model. paths_for(job) -> (path of the song, path of Gemini's staged .lrc).
    -> list of result dicts (saved to out_root/results.json after every track, so a crash loses nothing)."""
    os.makedirs(out_root, exist_ok=True)
    model = load_model(settings.get('whisper_model', 'small'), settings.get('whisper_backend', 'openai'), settings.get('whisper_device', 'auto'))
    results = []
    try:
        for i, job in enumerate(jobs, 1):
            if should_stop():
                break
            log(f"[{i}/{len(jobs)}] {job.get('artist')} - {job.get('title')}")
            work = os.path.join(work_root, f"_work_{job['track_id']}")
            os.makedirs(work, exist_ok=True)
            try:
                src, staged_lrc = paths_for(job)
                res = process_job(job, src, staged_lrc, model, work, out_root, check_gaps=bool(settings.get('check_gaps', True)))
            except Exception as e:                                       # one bad track never stops the batch
                traceback.print_exc()
                res = {'track_id': job['track_id'], 'ok': False, 'new_duration': None, 'note': 'error: ' + str(e)[:200]}
            finally:
                shutil.rmtree(work, ignore_errors=True)
            results.append(res)
            with open(os.path.join(out_root, 'results.json'), 'w', encoding='utf-8') as f:
                json.dump({'results': results}, f)
            log('    ' + str(res.get('note')))
            log(f'PROGRESS {i}/{len(jobs)}')
    finally:
        free_model()
    return results
