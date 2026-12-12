"""
autosync.py - server-side only. Re-times a song's synced lyrics (.lrc) so EVERY line matches the real audio file.

How it works (nothing of this is visible in the HUD):
  1. faster-whisper transcribes the whole file with word timestamps -> "when is something being sung".
  2. The words are grouped into sung phrases (a new phrase starts after a pause of ~0.9 s).
  3. Every lyric line is matched, in order, to the phrase it belongs to:
       - the whole lyrics file is first moved by the single shift that makes most lines land on a phrase,
       - then each line takes the nearest phrase (within +-3 s); where the heard words are in the same script as the lyrics
         and look like the line, the text decides between candidates.
  4. Matches that disagree with their neighbours are thrown away; lines that found no phrase (sung without a pause,
     or not heard) are timed by interpolating the shift of the lines around them, so drift and stretch are followed too.
  5. The new line times are saved by the server and the HUD simply receives them.

Needs (only for this feature):   py -3.13 -m pip install faster-whisper
The speech model downloads on first use (default 'small' ~460 MB). Environment variables:
  PIFLIX_WHISPER_MODEL   tiny | base | small | medium     (default small)
  PIFLIX_ALIGN_THREADS   CPU threads the transcription may use (default 2, so the server stays responsive)
"""
import difflib
import math
import os
import threading

MODEL_NAME = os.environ.get('PIFLIX_WHISPER_MODEL', 'small')
CPU_THREADS = int(os.environ.get('PIFLIX_ALIGN_THREADS', '2'))

PHRASE_GAP = 0.9            # seconds of silence that end a sung phrase
MAX_SHIFT = 20.0            # biggest whole-file shift considered
MATCH_WINDOW = 3.0          # a line may move at most this far from where the global shift puts it
NEIGHBOUR_TOL = 1.0         # a match must agree with the median shift of its neighbours within this
MIN_TEXT_RATIO = 0.55
MIN_ANCHOR_FRACTION = 0.45  # at least this share of the lines must be matched, or the song is left untouched
MIN_GAP = 0.05              # lines stay in order, at least this far apart

_model = None
_model_lock = threading.Lock()


class AutoSyncUnavailable(Exception):
    pass


# --------------------------------------------------------------------------
# listening (needs faster-whisper)
# --------------------------------------------------------------------------
def _get_model():
    global _model
    with _model_lock:
        if _model is None:
            try:
                from faster_whisper import WhisperModel
            except ImportError as e:
                raise AutoSyncUnavailable('faster-whisper is not installed') from e
            _model = WhisperModel(MODEL_NAME, device='cpu', compute_type='int8', cpu_threads=CPU_THREADS)
        return _model


def transcribe_words(path, should_stop=lambda: False):
    """
    Every word heard in the file: [{'start', 'end', 'text', 'prob'}] in seconds, or None if should_stop() became true
    (the server got busy) - the caller simply tries the song again the next time the server is idle.
    """
    model = _get_model()
    from faster_whisper.audio import decode_audio
    audio = decode_audio(path, sampling_rate=16000)
    segments, _info = model.transcribe(audio, word_timestamps=True, beam_size=1, temperature=0.0,
                                       condition_on_previous_text=False, vad_filter=False)
    words = []
    for seg in segments:                                        # lazy: the work happens while we loop
        if should_stop():
            return None
        if seg.no_speech_prob > 0.7 or seg.avg_logprob < -1.5 or getattr(seg, 'compression_ratio', 0) > 2.4:
            continue                                            # music, silence or a repeating hallucination
        for w in (seg.words or []):
            txt = (w.word or '').strip()
            if txt and w.probability >= 0.2:
                words.append({'start': float(w.start), 'end': float(w.end), 'text': txt, 'prob': float(w.probability)})
    return words


# --------------------------------------------------------------------------
# the alignment maths (plain Python, tested on its own)
# --------------------------------------------------------------------------
def _norm(text):
    return ''.join(ch for ch in str(text).casefold() if ch.isalnum() or '\u0900' <= ch <= '\u0DFF' or '\u0600' <= ch <= '\u06FF')


def _script(text):
    s = [ch for ch in str(text) if ch.isalpha()]
    if not s:
        return 'none'
    if sum('\u0900' <= ch <= '\u097F' for ch in s) > len(s) / 2: return 'devanagari'
    if sum('\u0600' <= ch <= '\u06FF' for ch in s) > len(s) / 2: return 'arabic'
    return 'latin'


def build_phrases(words, gap=PHRASE_GAP, max_words=14):
    phrases, cur = [], None
    for w in sorted(words, key=lambda x: x['start']):
        if cur and w['start'] - cur['end'] <= gap and len(cur['words']) < max_words:
            cur['words'].append(w)
            cur['end'] = max(cur['end'], w['end'])
        else:
            cur = {'start': w['start'], 'end': w['end'], 'words': [w]}
            phrases.append(cur)
    for p in phrases:
        p['text'] = ' '.join(x['text'] for x in p['words'])
    return phrases


def _shift_candidates(line_ts, phrase_ts, max_shift=MAX_SHIFT, top=5):
    """The few whole-file shifts (phrase time - lyric time) most lines agree on, best first, found by voting in 0.5 s bins."""
    bins = {}
    for t in line_ts:
        for p in phrase_ts:
            d = p - t
            if abs(d) <= max_shift:
                b = int(round(d / 0.5))
                bins[b] = bins.get(b, 0) + 1
    score = {b: bins.get(b - 2, 0) + 2 * bins.get(b - 1, 0) + 3 * bins[b] + 2 * bins.get(b + 1, 0) + bins.get(b + 2, 0) for b in bins}
    picked = []
    for b in sorted(score, key=lambda b: (-score[b], abs(b))):
        if all(abs(b - q) >= 3 for q in picked):                # peaks at least 1.5 s apart
            picked.append(b)
        if len(picked) >= top:
            break
    out = []
    for b in picked:
        near = [p - t for t in line_ts for p in phrase_ts if abs((p - t) - b * 0.5) <= 0.75]
        out.append(sum(near) / len(near))
    return out


def _median(vals):
    s = sorted(vals)
    n = len(s)
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2


def _match_lines(lines, sung_idx, phrases, d0):
    """
    Give every sung line, in order, the phrase it belongs to when the whole file is moved by d0.
    -> (kept, text_hits, lead): kept = [(line index, heard time, shift)], text_hits = matches the words confirmed,
       stranded = sung phrases (3+ words) that no lyric line claims (a sign the shift is a line too far).
    """
    anchors, text_hits, last_phrase = [], 0, -1
    cur = d0                                                    # the shift we expect at this point; follows slow drift
    for i in sung_idx:
        line = lines[i]
        expect = line['t'] + cur
        best, best_score, best_text = None, None, False
        for k, p in enumerate(phrases):
            if k <= last_phrase or abs(p['start'] - expect) > MATCH_WINDOW:
                continue
            score, text_ok = abs(p['start'] - expect), False
            if _script(p['text']) == _script(line['text']):
                ratio = difflib.SequenceMatcher(None, _norm(' '.join(p['text'].split()[:8])),
                                                _norm(' '.join(str(line['text']).split()[:8]))).ratio()
                if ratio >= MIN_TEXT_RATIO:
                    score -= 2.0 * ratio                        # the words agree: prefer this phrase
                    text_ok = True
            if best_score is None or score < best_score:
                best, best_score, best_text = k, score, text_ok
        if best is not None:
            anchors.append((i, phrases[best]['start'], best, best_text))
            last_phrase = best
            cur = 0.6 * cur + 0.4 * (phrases[best]['start'] - line['t'])
    resid = [h - lines[i]['t'] for i, h, _k, _t in anchors]
    kept, hits = [], 0
    for n, (i, h, k, t_ok) in enumerate(anchors):
        around = resid[max(0, n - 3):n] + resid[n + 1:n + 4]
        if not around or abs(resid[n] - _median(around)) <= NEIGHBOUR_TOL:
            kept.append((i, h, resid[n], k))
            hits += t_ok
    used = {k for _i, _h, _r, k in kept}
    stranded = sum(1 for n, p in enumerate(phrases) if n not in used and len(p['words']) >= 3)   # real singing no line claims
    return [(i, h, r) for i, h, r, _k in kept], hits, stranded


def align_lines(lines, words):
    """
    lines: [{'t': seconds, 'text': str}] synced lyrics.  words: transcribe_words() output.
    -> {'ok': True, 'status': 'ok'|'already', 'lines': [...new times...], 'stats': {...}}  or  {'ok': False, 'reason': ...}
    """
    if not lines or any(l.get('t') is None for l in lines):
        return {'ok': False, 'reason': 'NO_SYNCED_LYRICS'}
    phrases = build_phrases(words)
    sung_idx = [i for i, l in enumerate(lines) if str(l.get('text', '')).strip()]
    if len(phrases) < 3 or len(sung_idx) < 3:
        return {'ok': False, 'reason': 'NOT_CONFIDENT', 'detail': 'too little singing heard'}

    cands = _shift_candidates([lines[i]['t'] for i in sung_idx], [p['start'] for p in phrases])
    if not cands:
        return {'ok': False, 'reason': 'NOT_CONFIDENT', 'detail': 'no common shift found'}
    # try each candidate shift; the true one matches the most lines, leaves no sung phrase stranded before the first line,
    # and is slightly preferred when smaller (a whole line too far looks almost as good by timing alone)
    best = None
    for d0 in cands:
        kept, hits, stranded = _match_lines(lines, sung_idx, phrases, d0)
        quality = len(kept) + 1.0 * hits - 0.6 * stranded - 0.1 * abs(d0)
        if best is None or quality > best[0]:
            best = (quality, d0, kept)
    _q, d0, kept = best
    if len(kept) < max(3, math.ceil(MIN_ANCHOR_FRACTION * len(sung_idx))):
        return {'ok': False, 'reason': 'NOT_CONFIDENT', 'detail': f'only {len(kept)} of {len(sung_idx)} lines matched'}
    # the matches must reach from near the start to near the end: never guess the shift of a long unmatched stretch
    pos = {i: n for n, i in enumerate(sung_idx)}
    first_pos, last_pos = min(pos[k[0]] for k in kept), max(pos[k[0]] for k in kept)
    if first_pos > 0.25 * len(sung_idx) or last_pos < 0.75 * len(sung_idx) - 1:
        return {'ok': False, 'reason': 'NOT_CONFIDENT', 'detail': 'matches do not cover the whole song'}

    # the shift is systematic only if the matched lines agree on it: a tiny constant shift is just transcription noise
    med_r = _median([r for _i, _h, r in kept])
    drift_all = (kept[-1][2] - kept[0][2]) if len(kept) > 1 else 0.0
    if abs(med_r) < 0.4 and abs(drift_all) < 0.8:
        return {'ok': True, 'status': 'already', 'lines': None,
                'stats': {'lines': len(lines), 'matched': len(kept), 'global_shift': round(med_r, 2), 'median_change': 0.0,
                          'max_change': 0.0, 'drift': round(drift_all, 2)}}

    # new time for every line: heard time where matched, otherwise original + interpolated shift
    pts = sorted((lines[i]['t'], r) for i, _h, r in kept)
    ordered = sorted(kept, key=lambda k: lines[k[0]]['t'])
    smooth = {k[0]: _median([o[2] for o in ordered[max(0, n - 2):n + 3]]) for n, k in enumerate(ordered)}   # local median shift
    def shift_at(t):
        if t <= pts[0][0]: return pts[0][1]
        if t >= pts[-1][0]: return pts[-1][1]
        for (t0, r0), (t1, r1) in zip(pts, pts[1:]):
            if t0 <= t <= t1:
                return r0 if t1 == t0 else r0 + (r1 - r0) * (t - t0) / (t1 - t0)
        return pts[-1][1]
    heard = {}
    for i, h, _r in kept:
        model = lines[i]['t'] + smooth[i]
        heard[i] = (h + model) / 2 if abs(h - model) <= 0.5 else h        # average out word-timing noise, keep real local differences
    new = []
    for i, l in enumerate(lines):
        t = heard.get(i, l['t'] + shift_at(l['t']))
        t = max(t, 0.0)
        if new and t < new[-1]['t'] + MIN_GAP:
            t = new[-1]['t'] + MIN_GAP
        new.append({'t': round(t, 2), 'text': l['text']})

    changes = [abs(n['t'] - o['t']) for n, o in zip(new, lines)]
    stats = {'lines': len(lines), 'matched': len(kept), 'global_shift': round(d0, 2),
             'median_change': round(_median(changes), 2), 'max_change': round(max(changes), 2),
             'drift': round(pts[-1][1] - pts[0][1], 2)}
    if stats['median_change'] < 0.2 and stats['max_change'] < 0.6:
        return {'ok': True, 'status': 'already', 'lines': None, 'stats': stats}    # already in sync, leave it alone
    return {'ok': True, 'status': 'ok', 'lines': new, 'stats': stats}


def analyse(path, lyric_lines, should_stop=lambda: False):
    """Listen to the whole file and return align_lines()'s answer, or {'ok': False, 'reason': 'INTERRUPTED'}."""
    words = transcribe_words(path, should_stop)
    if words is None:
        return {'ok': False, 'reason': 'INTERRUPTED'}
    return align_lines(lyric_lines, words)
