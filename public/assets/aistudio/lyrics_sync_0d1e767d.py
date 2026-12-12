"""
PiFlix lyrics sync: turns plain lyrics (.txt) into time-stamped lyrics (.lrc).

  lyrics_inbox/Kesariya - Arijit Singh.txt   ->   <music folder>/Kesariya.lrc   (txt deleted afterwards)

For every .txt in the inbox folder it
  1. ranks the 5 best matching songs of your library (file name vs. song title / artist),
  2. uses the best one automatically only when it is clearly ahead of the others,
  3. listens to the song and aligns your text to it (stable-ts + Whisper, runs on YOUR PC, not on the cloud VM),
  4. checks that the timings are sane, writes <song>.lrc next to the audio file and deletes the .txt.
Anything unclear is left alone and listed in the report. A song that already has an .lrc is skipped.

Setup (once, on the PC that has the music files):
    pip install stable-ts          # needs ffmpeg installed too
Run:
    python lyrics_sync.py --dry-run          # only shows the matches, changes nothing
    python lyrics_sync.py                    # does the work
    python lyrics_sync.py --map map.json     # {"Some file.txt": 123}  forces a file onto a song id
Options: --inbox DIR  --model small|medium  --language hi  --keep-txt  --force  --limit N
"""
import argparse
import json
import os
import re
import sys

NOISE_WORDS = {'lyrics', 'lyric', 'lrc', 'txt', 'official', 'full', 'video', 'audio', 'hd', 'song', 'with'}
AUTO_MIN_SCORE = 0.75      # best candidate must reach this ...
AUTO_MIN_MARGIN = 0.12     # ... and lead the runner-up by this much (or the runner-up must be weak)
LANG_CODES = {
    'hindi': 'hi', 'english': 'en', 'marathi': 'mr', 'punjabi': 'pa', 'tamil': 'ta', 'telugu': 'te', 'kannada': 'kn',
    'bengali': 'bn', 'gujarati': 'gu', 'urdu': 'ur', 'malayalam': 'ml', 'bhojpuri': 'hi', 'haryanvi': 'hi',
    'rajasthani': 'hi',
}


# ----------------------------------------------------------------- reading the txt
def read_text_file(path):
    raw = open(path, 'rb').read()
    for enc in ('utf-16', 'utf-8-sig') if raw[:2] in (b'\xff\xfe', b'\xfe\xff') else ('utf-8-sig', 'cp1252'):
        try:
            return raw.decode(enc).lstrip('\ufeff')          # also drops a stray second byte-order mark
        except UnicodeDecodeError:
            continue
    return raw.decode('latin-1')


def lyric_lines(text):
    """Text -> the lines to be sung: blank lines and [Chorus]-style headers removed."""
    out = []
    for ln in (text or '').splitlines():
        ln = re.sub(r'\s+', ' ', ln).strip()
        if not ln or re.fullmatch(r'[\[\(][^\]\)]{1,40}[\]\)]', ln):
            continue
        out.append(ln)
    return out


# ----------------------------------------------------------------- matching a txt to songs
def _tokens(s):
    s = re.sub(r'[\(\[][^\)\]]*(?:from|feat|ft\.|remaster|version|official|lyric|video)[^\)\]]*[\)\]]', ' ', s or '', flags=re.I)
    return {t for t in re.split(r'[\s\-_,.:;!?()"\[\]/\\|&\'+]+', s.lower()) if t and t not in NOISE_WORDS}


def match_score(stem, item):
    """0..1: how well a file name like 'Kesariya - Arijit Singh' fits a library song."""
    s = _tokens(stem)
    t = _tokens(item.get('title'))
    a = _tokens(item.get('artist')) if item.get('artist') not in (None, '', 'Unknown Artist') else set()
    if not s or not t:
        return 0.0
    title_cov = len(s & t) / len(t)
    artist_cov = (len(s & a) / len(a)) if a else 0.0
    unexplained = len(s - t - a) / len(s)
    if a and artist_cov == 0:
        artist_part = 0.0
    elif a:
        artist_part = 0.25 * artist_cov
    else:
        artist_part = 0.0
    w_title = 0.65 if a else 0.9
    return round(w_title * title_cov + artist_part + 0.10 * (1 - unexplained), 3)


def rank_candidates(stem, items, k=5):
    scored = [(match_score(stem, it), it) for it in items]
    scored = [x for x in scored if x[0] > 0]
    scored.sort(key=lambda x: -x[0])
    return [{'id': it['id'], 'title': it.get('title'), 'artist': it.get('artist'), 'score': sc} for sc, it in scored[:k]]


def decide(cands):
    """('auto', best) when clearly the right song, else ('ambiguous' | 'none', None)."""
    if not cands:
        return 'none', None
    best = cands[0]
    second = cands[1]['score'] if len(cands) > 1 else 0.0
    if best['score'] >= AUTO_MIN_SCORE and (best['score'] - second >= AUTO_MIN_MARGIN or second < 0.5):
        return 'auto', best
    return ('ambiguous' if best['score'] >= 0.4 else 'none'), None


def lrc_path_for(item):
    return os.path.splitext(item['file_path'])[0] + '.lrc'


def inbox_report(inbox, items, mapping=None):
    """What the tool would do for every .txt in the inbox (used by the admin preview endpoint too)."""
    mapping = mapping or {}
    by_id = {it['id']: it for it in items}
    rows = []
    if not os.path.isdir(inbox):
        return rows
    for name in sorted(os.listdir(inbox)):
        if not name.lower().endswith('.txt'):
            continue
        stem = os.path.splitext(name)[0]
        cands = rank_candidates(stem, items)
        if name in mapping and mapping[name] in by_id:
            kind, best = 'mapped', {'id': mapping[name], 'title': by_id[mapping[name]].get('title'),
                                    'artist': by_id[mapping[name]].get('artist'), 'score': 1.0}
        else:
            kind, best = decide(cands)
        row = {'file': name, 'decision': kind, 'candidates': cands, 'song': best, 'has_lrc': False}
        if best:
            row['has_lrc'] = os.path.isfile(lrc_path_for(by_id[best['id']]))
        rows.append(row)
    return rows


# ----------------------------------------------------------------- timings -> LRC
def starts_from_result(result, lines):
    """Start time of every lyric line from a stable-ts result. Returns (starts, method)."""
    segs = list(getattr(result, 'segments', []) or [])
    if len(segs) == len(lines):                                   # original_split kept one segment per line
        return [float(s.start) for s in segs], 'segments'
    words = [w for s in segs for w in (getattr(s, 'words', None) or [])]
    counts = [max(1, len(ln.split())) for ln in lines]
    if words and len(words) == sum(counts):                       # same words in the same order: count them off
        starts, pos = [], 0
        for c in counts:
            starts.append(float(words[pos].start))
            pos += c
        return starts, 'words'
    if words:                                                     # word counts differ: spread proportionally (less exact)
        total = sum(counts)
        starts, pos = [], 0
        for c in counts:
            starts.append(float(words[min(len(words) - 1, int(pos * len(words) / total))].start))
            pos += c
        return starts, 'proportional'
    raise ValueError('aligner returned no timings')


def monotonic(starts):
    out, last = [], 0.0
    for t in starts:
        last = max(last, t)
        out.append(round(last, 2))
    return out


def validate_starts(starts, duration=None):
    """None when the timings look sane, otherwise the reason they do not."""
    n = len(starts)
    if n < 3:
        return 'fewer than 3 lines'
    same = sum(1 for i in range(1, n) if starts[i] - starts[i - 1] < 0.05)
    if same / n > 0.3:
        return 'alignment collapsed (many lines share one time)'
    if duration:
        if starts[-1] > duration + 3:
            return 'timings run past the end of the song'
        if starts[0] > duration * 0.6:
            return 'first line starts too late'
        if starts[-1] - starts[0] < duration * 0.2:
            return 'lyrics squeezed into a small part of the song'
    return None


def to_lrc(lines, starts, title='', artist=''):
    def stamp(t):
        m, s = divmod(t, 60)
        return f'[{int(m):02d}:{s:05.2f}]'
    head = ([f'[ti:{title}]'] if title else []) + ([f'[ar:{artist}]'] if artist else []) + ['[by:PiFlix auto-align]']
    return '\n'.join(head + [f'{stamp(t)}{ln}' for ln, t in zip(lines, starts)]) + '\n'


def count_lrc_lines(text):
    return len(re.findall(r'^\[\d{1,3}:\d{2}(?:[.:]\d{1,3})?\]\S', text, re.M))


# ----------------------------------------------------------------- the aligner (stable-ts, optional dependency)
def make_stable_ts_aligner(model_name='small'):
    import stable_whisper                       # pip install stable-ts
    model = stable_whisper.load_model(model_name)

    def align(audio_path, lines, language):
        result = model.align(audio_path, '\n'.join(lines), language=language, original_split=True)
        return starts_from_result(result, lines)
    return align


# ----------------------------------------------------------------- the whole job
def process_inbox(items, inbox, align_fn, dry_run=False, keep_txt=False, force=False, mapping=None,
                  language=None, limit=None, log=print):
    by_id = {it['id']: it for it in items}
    report = []
    done = 0
    for row in inbox_report(inbox, items, mapping):
        name = row['file']
        res = {'file': name, 'decision': row['decision'], 'status': '', 'detail': ''}
        report.append(res)
        if row['decision'] not in ('auto', 'mapped'):
            top = ', '.join(f"{c['title']} - {c['artist']} ({c['score']})" for c in row['candidates'][:5]) or 'no similar song'
            res.update(status='left alone', detail=f"{row['decision']}: {top}")
            continue
        item = by_id[row['song']['id']]
        out_path = lrc_path_for(item)
        if os.path.isfile(out_path) and not force:
            res.update(status='skipped', detail=f"{os.path.basename(out_path)} already exists")
            continue
        if dry_run:
            res.update(status='would convert', detail=f"-> {item.get('title')} - {item.get('artist')} ({row['song']['score']})")
            continue
        if limit is not None and done >= limit:
            res.update(status='left alone', detail='--limit reached')
            continue
        try:
            text = read_text_file(os.path.join(inbox, name))
            lines = lyric_lines(text)
            if len(lines) < 3:
                raise ValueError('fewer than 3 lyric lines in the txt')
            lang = language or LANG_CODES.get((item.get('language') or '').lower())
            if (item.get('language') or '').lower() == 'instrumental':
                raise ValueError('song is marked instrumental')
            log(f'  aligning {name} -> {os.path.basename(item["file_path"])} ({lang or "auto language"}) ...')
            starts, method = align_fn(item['file_path'], lines, lang)
            starts = monotonic(starts)
            problem = validate_starts(starts, item.get('duration'))
            if problem:
                raise ValueError(problem)
            lrc = to_lrc(lines, starts, item.get('title') or '', item.get('artist') or '')
            tmp = out_path + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as f:
                f.write(lrc)
            if count_lrc_lines(open(tmp, encoding='utf-8').read()) != len(lines):
                os.remove(tmp)
                raise ValueError('written file did not read back correctly')
            os.replace(tmp, out_path)
            if not keep_txt:
                os.remove(os.path.join(inbox, name))            # only after the .lrc is safely written and checked
            done += 1
            res.update(status='converted', detail=f"{os.path.basename(out_path)} ({method})" + ('' if not keep_txt else ', txt kept'))
        except Exception as e:                                   # leave the txt in place so nothing is lost
            res.update(status='failed', detail=str(e))
    return report


# ----------------------------------------------------------------- command line
def _load_items():
    here = os.path.dirname(os.path.abspath(__file__))
    sys.path.insert(0, here)
    from app import app, db, MediaItem          # uses PiFlix's own database
    items = []
    with app.app_context():
        for m in MediaItem.query.filter_by(media_type='audio').all():
            if os.path.isfile(m.file_path):
                items.append({'id': m.id, 'title': m.title, 'artist': m.artist, 'album': m.album,
                              'file_path': m.file_path, 'duration': m.duration, 'language': m.language})
    return items


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser(description='Convert lyrics .txt files into time-stamped .lrc files.')
    ap.add_argument('--inbox', default=os.environ.get('PIFLIX_LYRICS_INBOX', os.path.join(here, 'lyrics_inbox')))
    ap.add_argument('--dry-run', action='store_true', help='only show the matches')
    ap.add_argument('--model', default='small', help='Whisper model: base, small, medium ...')
    ap.add_argument('--language', help='force a language code (hi, en, mr, pa ...)')
    ap.add_argument('--keep-txt', action='store_true', help='do not delete the txt after converting')
    ap.add_argument('--force', action='store_true', help='replace an existing .lrc')
    ap.add_argument('--map', help='json file {"file.txt": song_id}')
    ap.add_argument('--limit', type=int, help='convert at most N files this run')
    a = ap.parse_args()
    os.makedirs(a.inbox, exist_ok=True)
    mapping = json.load(open(a.map, encoding='utf-8')) if a.map else {}
    items = _load_items()
    print(f'{len(items)} songs in the library, inbox: {a.inbox}')
    align = None if a.dry_run else make_stable_ts_aligner(a.model)
    rep = process_inbox(items, a.inbox, align, dry_run=a.dry_run, keep_txt=a.keep_txt, force=a.force,
                        mapping=mapping, language=a.language, limit=a.limit)
    for r in rep:
        print(f"[{r['status']:>13}] {r['file']}  {r['detail']}")
    tally = {}
    for r in rep:
        tally[r['status']] = tally.get(r['status'], 0) + 1
    print('summary:', tally or 'inbox is empty')


if __name__ == '__main__':
    main()
