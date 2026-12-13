# 本番上映音源 (ベース・パーカスの人用。表示名は「本番上映版」) を作る
#   python3 tools/make_perf.py [曲フォルダ名...]   (省略すると全曲)
# - 全パートの音: リードはそのまま、リード以外は控えめ (OTHERS 倍)
#     リードのトラックがある曲 → リードのトラック + ほかのトラック × OTHERS
#     リードのトラックがなく all がある曲 → all から ほかのパートのトラックを引いた残り (≒リード) を取り出して
#       all × OTHERS + 残り × (1 - OTHERS)
#   + ベースの音符どおりの機械の音 (はっきり聞こえる大きさ)
#   + ずっと拍を刻むクリック (小節の頭は高い音)
# - ベースは今の notes.json から作る (partSwaps でベースが別の段を歌う小節はその段)
# - audio/<曲>/本番上映版.m4a に書く。audio-orig には置かない (resynth の対象外)
# - 音符・元の音源が変わっていなければ作り直さない (score/audio-rev.json の sig)
import json, math, os, sys, subprocess, tempfile, shutil, array, hashlib, time, wave, struct

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCORE_DIR = os.path.join(ROOT, 'score'); AUDIO_DIR = os.path.join(ROOT, 'audio')
REV_FILE = os.path.join(SCORE_DIR, 'audio-rev.json')
EXT = ('.mp3', '.m4a', '.wav', '.aac')
PERF = '本番上映版'   # ベース・パーカスの人用
VERSION = 20
OTHERS = 0.25
SR = 44100
# 曲ごとの設定 (曲名の（）より前で探す)
#   edges     : 最初と最後の間奏 (リードが4小節以上休む所のうち最初と最後) はベースの練習音源をそのまま流す
#   lead_swap : この小節の間は「ベースの段」がリード → 元の録音でその段を歌うトラックを大きく、機械の音でもその段を少し鳴らす
#               (ベースの人はこの間 partSwaps どおり別の段 (3rd) を歌う → その段を機械のベースではっきり鳴らし、元の録音のベースのトラックも大きく)
SONG_OPTS = {
    '気まぐれロマンティック': {'edges': True, 'lead_swap': (126, 133)},
    'ハナミズキ': {'intro_bass_only': True, 'others': 0.2, 'mix_gain': 1.35},
}
#   intro_bass_only : 前奏 (intro) はベースのトラックだけ (最初の合わせる音はベースの音だけ。ハイハットはそのまま)
#   others          : リード以外のパートの大きさ (OTHERS の代わり)
#   mix_gain        : 歌全体 (リード中心) の大きさを何倍にするか
def song_opts(song): return SONG_OPTS.get(song.split('（')[0].split('(')[0], {})

def measure_starts(d, seq):
    tempo_at = lambda m: ([d['bpm']] + [x['bpm'] for x in d.get('tempo', []) if m >= x['from']])[-1]
    arr = [0.0]; t = 0.0
    for m in seq: t += 60 / tempo_at(m) * d.get('beats', 4); arr.append(t)
    an = sorted([(seq.index(int(m)), t - d['offset']) for m, t in (d.get('anchors') or {}).items() if int(m) in seq])
    if not an: return arr
    res = []
    for k, v in enumerate(arr):
        a = b = None
        for x in an:
            if x[0] <= k: a = x
            if x[0] >= k and b is None: b = x
        if a and a[0] == k: res.append(a[1])
        elif a and b: res.append(a[1] + (v - arr[a[0]]) * (b[1] - a[1]) / (arr[b[0]] - arr[a[0]]))
        else: r = a or b; res.append(v + (r[1] - arr[r[0]]))
    return res

def read_wav(fp):
    data = open(fp, 'rb').read(); pos = 12; sr = nch = None; x = array.array('h')
    while pos + 8 <= len(data):
        cid = data[pos:pos + 4]; size = struct.unpack('<I', data[pos + 4:pos + 8])[0]; body = data[pos + 8:pos + 8 + size]
        if cid == b'fmt ': _, nch, sr = struct.unpack('<HHI', body[:8])
        elif cid == b'data': x.frombytes(body[:len(body) // 2 * 2])
        pos += 8 + size + (size & 1)
    return sr, nch, x

def run(cmd): subprocess.run(cmd, check=True, capture_output=True)

def is_all(stem): return 'all' in stem.lower()

def bass_notes(d, seq, starts, notes, lead_swap=None, only=False):
    """ベースの人が歌う音 [(開始秒, 終了秒, midi)] (曲の頭からの秒)"""
    voices = list(notes.keys())
    bkey = next((k for k in d.get('staffParts', {}) if k in ('ベース', 'bass')), None)
    def staff(m):
        part = bkey
        if lead_swap and lead_swap[0] <= m <= lead_swap[1]: return d['staffParts'][bkey]   # ベースの段がリードの所
        for sw in d.get('partSwaps', []):
            if sw['from'] <= m <= sw['to'] and part in sw['map']: part = sw['map'][part]
        return d['staffParts'].get(part, len(voices) - 1)
    off = d['offset']; out = []; prev_end = None
    for i, m in enumerate(seq):
        if only and not (lead_swap[0] <= m <= lead_swap[1]): continue   # only: ベースの段がリードの所だけ
        v = voices[staff(m)]
        a, b = (m - 1) * 16, m * 16
        t0, t1 = off + starts[i], off + starts[i + 1]
        cont = i > 0 and seq[i - 1] == m - 1 and staff(seq[i - 1]) == staff(m)
        for s, e, p in sorted(notes.get(v, [])):
            if e <= a or s >= b: continue
            s2, e2 = max(s, a), min(e, b)
            ts = t0 + (t1 - t0) * (s2 - a) / 16; te = t0 + (t1 - t0) * (e2 - a) / 16
            # 小節をまたいで伸ばしている音はつなげる (頭を打ち直さない)
            if s < a and cont and out and out[-1][2] == p and abs(out[-1][1] - ts) < 1e-6: out[-1][1] = te
            else: out.append([ts, te, p])
    return out

def beat_times(d, seq, starts):
    """拍の時刻と小節の頭かどうか [(秒, 頭?)]。前奏 (intro) の小節も刻む"""
    beats = d.get('beats', 4); off = d['offset']; out = []
    intro = d.get('intro') or {}
    if intro.get('measures'):
        bl = intro['seconds'] / intro['measures'] / beats
        for k in range(intro['measures'] * beats): out.append((off - intro['seconds'] + k * bl, k % beats == 0))
    for i in range(len(seq)):
        t0, t1 = starts[i], starts[i + 1]
        for k in range(beats): out.append((off + t0 + (t1 - t0) * k / beats, k == 0))
    return out

# ベースの機械の音の音色 (TIMBRE)。どれも伸ばしても音程が残るようにしてある
#   organ : オルガン風 (倍音多め・ずっと同じ音色)
#   pluck : エレキベース風 (弾いた瞬間が明るく、すぐ丸い音になる)
#   round : 丸いシンセベース (やわらかい・倍音少なめ)
#   hum   : ハミング風 (「ん〜」に近い音。少しビブラート)
TIMBRE = 'organ'
TBL = 4096
TIMBRES = {
    'organ': dict(a=[1, .85, .6, .42, .3, .2, .13, .08], b=None, att=.006, rel=.035),
    'pluck': dict(a=[1, .9, .75, .6, .48, .38, .3, .22, .16, .1], b=[1, .55, .28, .12, .05], fade=.12, decay=.45, floor=.55, att=.003, rel=.05),
    'round': dict(a=[1, .5, .22, .1, .04], b=None, att=.015, rel=.06),
    'hum':   dict(a=[1, .62, .38, .22, .12, .06], b=None, att=.035, rel=.08, vib=(5.2, 0.010, .25)),
}
def make_table(h):
    t = [sum(a * math.sin(2 * math.pi * i * k / TBL) for i, a in enumerate(h, 1)) for k in range(TBL)]
    pk = max(abs(v) for v in t)
    return [v / pk for v in t]

def synth_bass(notes, n, timbre=None):
    P = TIMBRES[timbre or TIMBRE]
    ta = make_table(P['a']); tb = make_table(P['b']) if P.get('b') else None
    buf = array.array('f', bytes(4 * n))
    att = max(1, int(P['att'] * SR)); rel = int(P['rel'] * SR)
    fade = math.exp(-1 / (P['fade'] * SR)) if tb else 1.0
    dec = math.exp(-1 / (P['decay'] * SR)) if P.get('decay') else 1.0; floor = P.get('floor', 1.0)
    vib = P.get('vib')
    for ts, te, p in notes:
        f = 440 * 2 ** ((p - 69) / 12); inc = f * TBL / SR
        k0 = int(ts * SR); k1 = int(te * SR)
        L = k1 - k0
        if L <= 0 or k0 >= n: continue
        r = min(rel, L // 2)
        ph = 0.0; wa = 1.0; dv = 1.0
        vd = int(vib[2] * SR) if vib else 0
        for j in range(min(L, n - k0)):
            e = floor + (1 - floor) * dv
            if j < att: e *= j / att
            if j > L - r: e *= (L - j) / r
            i = int(ph) & (TBL - 1)
            y = ta[i] if tb is None else wa * ta[i] + (1 - wa) * tb[i]
            buf[k0 + j] += e * y
            wa *= fade; dv *= dec
            if vib and j > vd:
                ph += inc * (1 + vib[1] * min(1.0, (j - vd) / SR / 0.3) * math.sin(2 * math.pi * vib[0] * j / SR))
            else: ph += inc
    return buf

def synth_click(beats, n):
    buf = array.array('f', bytes(4 * n))
    L = int(0.045 * SR)
    for t, head in beats:
        k0 = int(t * SR)
        if k0 < 0 or k0 >= n: continue
        f = 2000.0 if head else 1300.0; amp = 1.0 if head else 0.75
        w = 2 * math.pi * f / SR
        for j in range(min(L, n - k0)):
            buf[k0 + j] += amp * math.exp(-j / (0.012 * SR)) * math.sin(w * j)
    return buf

def rms_of(buf, step=13, mask=None):
    s = c = 0
    for k in range(0, len(buf), step):
        if mask is not None and not mask[k]: continue
        s += buf[k] * buf[k]; c += 1
    return math.sqrt(s / c) if c else 0.0

def build(song, d, revs, timbre=None, out=None, seconds=None):
    adir = os.path.join(AUDIO_DIR, song)
    # 音源は元の録音のままにする曲 (audioDefault: orig) は、直した小節を作り直す前の元の音源を使う
    odir = os.path.join(ROOT, 'audio-orig', song)
    src_dir = odir if d.get('audioDefault') == 'orig' and os.path.isdir(odir) else adir
    sp = lambda f: os.path.join(src_dir, f) if os.path.exists(os.path.join(src_dir, f)) else os.path.join(adir, f)
    files = sorted(f for f in os.listdir(adir) if f.lower().endswith(EXT) and not f.startswith(PERF) and not f.startswith('.'))
    def part_of(f):
        st = os.path.splitext(f)[0]
        if is_all(st): return 'all'
        return next((k for k in sorted(d.get('staffParts', {}), key=len, reverse=True) if k in st), None)
    lead = [f for f in files if part_of(f) is not None and part_of(f) != 'all' and d['staffParts'][part_of(f)] == 0]
    alls = [f for f in files if part_of(f) == 'all']
    others = [f for f in files if f not in lead and f not in alls]
    if lead: srcs = lead[:1] + others
    elif alls: srcs = alls[:1] + others
    else: srcs = files
    notes = json.load(open(os.path.normpath(os.path.join(SCORE_DIR, song, d['notes']))))
    seq = [m for a, b in (d.get('sequence') or [[1, d['measures']]]) for m in range(a, b + 1)]
    starts = measure_starts(d, seq)
    opts = song_opts(song)
    bkey0 = next((k for k in d.get('staffParts', {}) if k in ('ベース', 'bass')), None)
    bn = bass_notes(d, seq, starts, notes)   # ベースの人が歌う段 (入れ替えの所は 3rd)
    lbn = bass_notes(d, seq, starts, notes, opts['lead_swap'], only=True) if opts.get('lead_swap') else []   # ベースの段のリード
    off = d['offset']
    def spans(ms):   # 小節の集合 → 秒の区間
        return [(off + starts[i], off + starts[i + 1]) for i, m in enumerate(seq) if m in ms]
    full_sp = []     # ほかのパートも大きくする所
    if opts.get('edges'):
        lead_ms = {s0 // 16 + 1 for s0, e0, p0 in notes[list(notes)[0]]}
        runs = []
        for m in range(1, d['measures'] + 1):
            if m in lead_ms: continue
            if runs and runs[-1][1] == m - 1: runs[-1][1] = m
            else: runs.append([m, m])
        runs = [r for r in runs if r[1] - r[0] + 1 >= 4]
        for r in ([runs[0], runs[-1]] if runs else []): full_sp += spans(set(range(r[0], r[1] + 1)))
    swap_sp = []; swap_tracks = set(); bass_sp = []   # ベースの段がリードの所と、そこでベースの段を歌うトラックのパート名
    if opts.get('lead_swap'):
        a0, b0 = opts['lead_swap']; swap_sp = spans(set(range(a0, b0 + 1)))
        bkey = next((k for k in d['staffParts'] if k in ('ベース', 'bass')), None)
        for sw in d.get('partSwaps', []):
            if sw['from'] <= b0 and sw['to'] >= a0:
                swap_tracks |= {k for k, v in sw['map'].items() if v == bkey}
                if bkey in sw['map']: bass_sp = spans(set(range(sw['from'], sw['to'] + 1)))   # ベースの人が別の段を歌う所
    bt = beat_times(d, seq, starts)
    out_name = PERF + '.m4a'; key = song + '/' + out_name
    sig = hashlib.sha1(json.dumps([VERSION, [[round(a, 4), round(b, 4), p] for a, b, p in bn + lbn], bt, bass_sp,
                                   [[sp(f), os.path.getsize(sp(f)), revs.get(song + '/' + f, {}).get('sig')] for f in srcs], timbre or TIMBRE, full_sp, swap_sp, sorted(swap_tracks)]).encode()).hexdigest()[:12]
    if not out and revs.get(key, {}).get('sig') == sig and os.path.exists(os.path.join(adir, out_name)):
        print(song, 'unchanged'); return False
    tmp = tempfile.mkdtemp(prefix='perf-')
    try:
        tr = {}
        for f in srcs:
            wav = os.path.join(tmp, 'src.wav')
            run(['afconvert', '-f', 'WAVE', '-d', 'LEI16@%d' % SR, '-c', '2', sp(f), wav])
            sr, nch, x = read_wav(wav)
            assert sr == SR and nch == 2, (f, sr, nch)
            tr[f] = x
        N = max(len(x) for x in tr.values())
        mix = array.array('f', bytes(4 * N))
        BL = 441; nb = N // 2 // BL + 2; XF = 0.3   # 10ms ごとの重み。切り替えは 0.3 秒でなめらかに
        def wcurve(sps, base, hi):
            w = array.array('f', [base] * nb)
            for t0, t1 in sps:
                for b in range(max(0, int((t0 - XF) * SR / BL)), min(nb, int((t1 + XF) * SR / BL) + 1)):
                    t = b * BL / SR
                    u = min(1.0, max(0.0, min((t - (t0 - XF)) / XF, ((t1 + XF) - t) / XF)))
                    w[b] = max(w[b], base + (hi - base) * u)
            return w
        def other_w(f):   # パートのトラックの重み (時間で変わる)
            sps = full_sp + (swap_sp if part_of(f) in swap_tracks else []) + (bass_sp if part_of(f) == bkey0 else [])
            return wcurve(sps, opts.get('others', OTHERS), 1.0)
        def add_w(x, w, sign=1.0, scale=1.0):
            for k in range(len(x)): mix[k] += sign * scale * w[(k >> 1) // BL] * x[k]
        if lead:
            # 前奏をベースのトラックだけにする曲: 前奏の間はほかのトラックを 0、ベースのトラックを (前と同じ大きさになるよう) 大きく
            iend = d['offset'] if opts.get('intro_bass_only') and d.get('intro') else 0.0
            def intro_cut(w, val):
                for b in range(nb):
                    t = b * BL / SR
                    if t < iend: u = min(1.0, (iend - t) / 0.05); w[b] = w[b] * (1 - u) + val * u
                return w
            ow = opts.get('others', OTHERS); ib = 1.0 + ow * (len(srcs) - 1)
            add_w(tr[srcs[0]], intro_cut(array.array('f', [1.0] * nb), 0.0))
            for f in srcs[1:]: add_w(tr[f], intro_cut(other_w(f), ib if part_of(f) == bkey0 else 0.0))
        elif alls and others:
            # all ≒ Σ c_i × パートのトラック + リード。c_i を最小二乗で求め、残りをリードとする
            A = tr[srcs[0]]; P = [tr[f] for f in others]; m = len(P)
            L = min(len(A), *map(len, P))
            G = [[0.0] * (m + 1) for _ in range(m)]
            for k in range(0, L, 7):
                v = [q[k] for q in P]
                for i in range(m):
                    G[i][m] += v[i] * A[k]
                    for j in range(m): G[i][j] += v[i] * v[j]
            for i in range(m):
                piv = max(range(i, m), key=lambda r: abs(G[r][i])); G[i], G[piv] = G[piv], G[i]
                for r in range(m):
                    if r != i: fct = G[r][i] / G[i][i]; G[r] = [x - fct * y for x, y in zip(G[r], G[i])]
            c = [G[i][m] / G[i][i] for i in range(m)]
            print(song, 'parts in all', dict(zip(others, [round(x, 3) for x in c])))
            # all − Σ (1 − 重み) × c_i × P_i   (重み 1 の所はそのパートも all のまま)
            for k in range(len(A)): mix[k] += A[k]
            for ci, q, f in zip(c, P, others):
                w = other_w(f); inv = array.array('f', [1 - x for x in w])
                for k in range(L): mix[k] -= ci * inv[(k >> 1) // BL] * q[k]
        else:
            for f in srcs: add(tr[f], 1.0)
        # 間奏で流すベースの練習音源 (edges の曲)
        btr = next((tr[f] for f in srcs if part_of(f) == bkey0), None) if full_sp else None
        tr = None
        n = len(mix) // 2
        if seconds: n = min(n, int(seconds * SR))
        # 全パートの音 (リード中心) の大きさをそろえる (-1〜1 で RMS 0.14)
        g = 0.14 / max(1e-9, rms_of(mix)) * opts.get('mix_gain', 1.0)
        bass = synth_bass(bn, n, timbre); click = synth_click(bt, n)
        if lbn:   # ベースの段のリードは機械のベースの半分の大きさで重ねる
            lb = synth_bass(lbn, n, timbre)
            for k in range(n): bass[k] += 0.5 * lb[k]
        sounding = array.array('b', bytes(n))
        for ts, te, p in bn:
            for k in range(max(0, int(ts * SR)), min(n, int(te * SR)), 13): sounding[k] = 1
        bg = 0.36 / max(1e-9, rms_of(bass, mask=sounding))   # ベースは全体より大きく (約 +8dB) → はっきり聞こえる
        cg = 0.45                                              # クリックの一番大きい所
        # 最初と最後の間奏はベースの練習音源をそのまま (機械のベース・ほかの音は入れない)。クリックは鳴らす
        bon = wcurve(full_sp, 0.0, 1.0) if btr is not None else array.array('f', [0.0] * nb)
        gt = (0.24 / 0.8) / max(1e-9, rms_of(btr)) if btr is not None else 0.0
        def pre(k, c):
            u = bon[k // BL]
            return mix[2 * k + c] * g * (1 - u) + (btr[2 * k + c] * gt * u if u > 0 and 2 * k + c < len(btr) else 0.0) + bass[k] * bg * (1 - u) + click[k] * cg
        # 全体の大きさ: 強い所 (上位 0.1%) が 0.85 に収まるように下げる (最大 0.8 倍)。バランスは変えない
        smp = sorted(abs(pre(k, k & 1)) for k in range(0, n, 7))
        master = min(0.8, 0.85 / max(1e-9, smp[int(len(smp) * 0.999)]))
        o = array.array('h', bytes(2 * 2 * n))
        for k in range(n):
            for c in (0, 1):
                v = pre(k, c) * master
                if v > 0.85: v = 0.85 + 0.14 * math.tanh((v - 0.85) / 0.14)      # 大きすぎる所だけやわらかく抑える
                elif v < -0.85: v = -0.85 - 0.14 * math.tanh((-v - 0.85) / 0.14)
                o[2 * k + c] = int(v * 32767)
        wav = os.path.join(tmp, 'out.wav')
        w = wave.open(wav, 'wb'); w.setnchannels(2); w.setsampwidth(2); w.setframerate(SR); w.writeframes(o.tobytes()); w.close()
        run(['afconvert', '-f', 'm4af', '-d', 'aac', '-b', '192000', wav, out or os.path.join(adir, out_name)])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if out: print(song, 'preview', timbre, out); return False
    revs[key] = {'r': int(time.time()), 'sig': sig}
    print(song, "built from", srcs, "bass notes", len(bn), "full", [(round(a, 1), round(b, 1)) for a, b in full_sp], "swap", sorted(swap_tracks), [(round(a, 1), round(b, 1)) for a, b in swap_sp][:1], "...")
    return True

def main():
    args = sys.argv[1:]
    if args[:1] == ['--preview']:   # --preview <曲> <音色> <出力.m4a> <秒>  (試し聴き用。audio/ は変えない)
        s, tim, out, sec = args[1:5]
        build(s, json.load(open(os.path.join(SCORE_DIR, s, 'score.json'))), {}, tim, out, float(sec)); return
    want = args
    revs = json.load(open(REV_FILE)) if os.path.exists(REV_FILE) else {}
    changed = False
    for s in sorted(os.listdir(SCORE_DIR)):
        if want and s not in want: continue
        sj = os.path.join(SCORE_DIR, s, 'score.json')
        if not os.path.exists(sj) or not os.path.isdir(os.path.join(AUDIO_DIR, s)): continue
        d = json.load(open(sj))
        if not d.get('notes') or not d.get('staffParts'): continue
        changed |= build(s, d, revs)
    if changed: json.dump(revs, open(REV_FILE, 'w'), ensure_ascii=False, indent=1)

if __name__ == '__main__': main()
