# 本番上映音源 (ベース・パーカス用) を作る
#   python3 tools/make_perf.py [曲フォルダ名...]   (省略すると全曲)
# - 全パートの音: リードはそのまま、リード以外は控えめ (OTHERS 倍)
#     リードのトラックがある曲 → リードのトラック + ほかのトラック × OTHERS
#     リードのトラックがなく all がある曲 → all から ほかのパートのトラックを引いた残り (≒リード) を取り出して
#       all × OTHERS + 残り × (1 - OTHERS)
#   + ベースの音符どおりの機械の音 (はっきり聞こえる大きさ)
#   + ずっと拍を刻むクリック (小節の頭は高い音)
# - ベースは今の notes.json から作る (partSwaps でベースが別の段を歌う小節はその段)
# - audio/<曲>/本番上映（ベース・パーカス用）.m4a に書く。audio-orig には置かない (resynth の対象外)
# - 音符・元の音源が変わっていなければ作り直さない (score/audio-rev.json の sig)
import json, math, os, sys, subprocess, tempfile, shutil, array, hashlib, time, wave, struct

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCORE_DIR = os.path.join(ROOT, 'score'); AUDIO_DIR = os.path.join(ROOT, 'audio')
REV_FILE = os.path.join(SCORE_DIR, 'audio-rev.json')
EXT = ('.mp3', '.m4a', '.wav', '.aac')
PERF = '本番上映（ベース・パーカス用）'
VERSION = 10
OTHERS = 0.3
SR = 44100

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

def bass_notes(d, seq, starts, notes):
    """ベースの人が歌う音 [(開始秒, 終了秒, midi)] (曲の頭からの秒)"""
    voices = list(notes.keys())
    bkey = next((k for k in d.get('staffParts', {}) if k in ('ベース', 'bass')), None)
    def staff(m):
        part = bkey
        for sw in d.get('partSwaps', []):
            if sw['from'] <= m <= sw['to'] and part in sw['map']: part = sw['map'][part]
        return d['staffParts'].get(part, len(voices) - 1)
    off = d['offset']; out = []; prev_end = None
    for i, m in enumerate(seq):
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

# ベースの機械の音: 倍音を多めにしてスマホのスピーカーでも音程がわかる音 (伸ばしても弱くならない)
TBL = 4096
HARM = [1, .85, .6, .42, .3, .2, .13, .08]
def make_table():
    t = [sum(a * math.sin(2 * math.pi * h * k / TBL) for h, a in enumerate(HARM, 1)) for k in range(TBL)]
    pk = max(abs(v) for v in t)
    return [v / pk for v in t]

def synth_bass(notes, n):
    tbl = make_table(); buf = array.array('f', bytes(4 * n))
    att = int(0.006 * SR); rel = int(0.035 * SR)
    for ts, te, p in notes:
        f = 440 * 2 ** ((p - 69) / 12); inc = f * TBL / SR
        k0 = int(ts * SR); k1 = int(te * SR)
        L = k1 - k0
        if L <= 0: continue
        r = min(rel, L // 2)
        ph = 0.0
        for j in range(min(L, n - k0)):
            e = 1.0
            if j < att: e = j / att
            if j > L - r: e = min(e, (L - j) / r)
            buf[k0 + j] += e * tbl[int(ph) & (TBL - 1)]
            ph += inc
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

def build(song, d, revs):
    adir = os.path.join(AUDIO_DIR, song)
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
    bn = bass_notes(d, seq, starts, notes)
    bt = beat_times(d, seq, starts)
    out_name = PERF + '.m4a'; key = song + '/' + out_name
    sig = hashlib.sha1(json.dumps([VERSION, [[round(a, 4), round(b, 4), p] for a, b, p in bn], bt,
                                   [[f, os.path.getsize(os.path.join(adir, f)), revs.get(song + '/' + f, {}).get('sig')] for f in srcs]]).encode()).hexdigest()[:12]
    if revs.get(key, {}).get('sig') == sig and os.path.exists(os.path.join(adir, out_name)):
        print(song, 'unchanged'); return False
    tmp = tempfile.mkdtemp(prefix='perf-')
    try:
        tr = {}
        for f in srcs:
            wav = os.path.join(tmp, 'src.wav')
            run(['afconvert', '-f', 'WAVE', '-d', 'LEI16@%d' % SR, '-c', '2', os.path.join(adir, f), wav])
            sr, nch, x = read_wav(wav)
            assert sr == SR and nch == 2, (f, sr, nch)
            tr[f] = x
        N = max(len(x) for x in tr.values())
        mix = array.array('f', bytes(4 * N))
        def add(x, w):
            for k in range(len(x)): mix[k] += w * x[k]
        if lead:
            add(tr[srcs[0]], 1.0)
            for f in srcs[1:]: add(tr[f], OTHERS)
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
            # all × OTHERS + (all − Σ c_i P_i) × (1 − OTHERS)
            add(A, 1.0)
            for ci, q in zip(c, P):
                w = -ci * (1 - OTHERS)
                for k in range(L): mix[k] += w * q[k]
        else:
            for f in srcs: add(tr[f], 1.0)
        tr = None
        n = len(mix) // 2
        # 全パートの音 (リード中心) の大きさをそろえる (-1〜1 で RMS 0.12)
        g = 0.12 / max(1e-9, rms_of(mix))
        bass = synth_bass(bn, n); click = synth_click(bt, n)
        sounding = array.array('b', bytes(n))
        for ts, te, p in bn:
            for k in range(max(0, int(ts * SR)), min(n, int(te * SR)), 13): sounding[k] = 1
        bg = 0.40 / max(1e-9, rms_of(bass, mask=sounding))   # ベースは全体より大きく (約 +10dB) → はっきり聞こえる
        cg = 0.45                                              # クリックの一番大きい所
        o = array.array('h', bytes(2 * 2 * n))
        for k in range(n):
            add = bass[k] * bg + click[k] * cg
            for c in (0, 1):
                v = (mix[2 * k + c] * g + add) * 0.8   # 全体を少し下げて音割れを防ぐ
                if v > 0.85: v = 0.85 + 0.14 * math.tanh((v - 0.85) / 0.14)      # 大きすぎる所だけやわらかく抑える
                elif v < -0.85: v = -0.85 - 0.14 * math.tanh((-v - 0.85) / 0.14)
                o[2 * k + c] = int(v * 32767)
        wav = os.path.join(tmp, 'out.wav')
        w = wave.open(wav, 'wb'); w.setnchannels(2); w.setsampwidth(2); w.setframerate(SR); w.writeframes(o.tobytes()); w.close()
        run(['afconvert', '-f', 'm4af', '-d', 'aac', '-b', '192000', wav, os.path.join(adir, out_name)])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    revs[key] = {'r': int(time.time()), 'sig': sig}
    print(song, 'built from', srcs, 'bass notes', len(bn), 'beats', len(bt))
    return True

def main():
    want = sys.argv[1:]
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
