# ---------------------------------------------------------------------------
# REPLACE the existing `api_mix_seed` function in app.py (keep _camelot_compatible
# as it is) with everything below. AutoMix behaves exactly as before; the new
# `mode=vibe` / `exclude=` query options are only used by the Audio Hub "VIBE" queue.
# ---------------------------------------------------------------------------

def _fold_bpm_diff(a, b):
    """BPM distance that treats half/double time as close (70 vs 140 BPM = same feel)."""
    return min(abs(a - b), abs(a * 2 - b), abs(a - b * 2))


def _mix_order(seed, pool, limit, vibe=False):
    """Greedy chain: always pick the unused track closest to the previous one.
    vibe=False -> original AutoMix scoring (BPM + key + album penalty).
    vibe=True  -> BPM (half/double aware) + key + loudness + same-artist bonus,
                  lightly anchored to the seed so a long chain does not drift away."""
    import random
    ordered = [seed]
    cur = seed
    used = {seed.id}
    while len(ordered) < limit and len(used) <= len(pool):
        best, best_score = None, 1e9
        for cand in pool:
            if cand.id in used:
                continue
            both_bpm = bool(cand.bpm and cur.bpm)
            key_pen = 0.0 if _camelot_compatible(cur.musical_key, cand.musical_key) else 18.0
            if not vibe:
                bpm_diff = abs((cand.bpm or 120.0) - (cur.bpm or 120.0)) if both_bpm else 8.0
                album_pen = 6.0 if (cand.album and cur.album and cand.album == cur.album) else 0.0
                score = bpm_diff + key_pen + album_pen
            else:
                bpm_diff = _fold_bpm_diff(cand.bpm, cur.bpm) if both_bpm else 8.0
                anchor = 0.4 * _fold_bpm_diff(cand.bpm, seed.bpm) if (cand.bpm and seed.bpm) else 0.0
                loud = 1.5 * abs(cand.loudness - cur.loudness) if (cand.loudness is not None and cur.loudness is not None) else 0.0
                same_artist = -3.0 if (cand.artist and cand.artist == cur.artist and cand.artist != 'Unknown Artist') else 0.0
                score = bpm_diff + anchor + key_pen + loud + same_artist + random.random() * 0.5  # jitter: varied picks when little is analysed
            if score < best_score:
                best, best_score = cand, score
        if not best:
            break
        ordered.append(best)
        used.add(best.id)
        cur = best
    return ordered


@app.route('/api/mix/seed/<int:track_id>')
def api_mix_seed(track_id):
    require_member()
    seed = db.session.get(MediaItem, track_id)
    if not seed or seed.media_type != 'audio':
        abort(404)
    limit = max(5, min(request.args.get('n', 25, type=int), 60))
    vibe = request.args.get('mode') == 'vibe'
    exclude = set()
    for part in (request.args.get('exclude') or '').split(',')[:400]:   # ids already in the player's queue
        part = part.strip()
        if part.isdigit():
            exclude.add(int(part))
    pool = [m for m in MediaItem.query.filter_by(media_type='audio').all()
            if m.id != seed.id and m.id not in exclude and exists_cached(m.file_path)]
    ordered = _mix_order(seed, pool, limit, vibe=vibe)
    return jsonify([{
        'id': i.id, 'title': i.title, 'media_type': i.media_type, 'artist': i.artist,
        'album': i.album, 'is_available': True, 'poster': generate_poster_url(i),
        'loudness': i.loudness, 'peak_db': i.peak_db, 'bpm': i.bpm, 'musical_key': i.musical_key, 'intro_end': i.intro_end,
        'outro_start': i.outro_start, 'analyzed': i.analyzed, 'duration': i.duration
    } for i in ordered])
