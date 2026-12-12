# 音符を直した小節の練習音源を、音符データから作った合成音に差し替える
#   python3 tools/resynth.py <notes.json>
# - この notes.json を使う曲 (フル版・カット版) の audio/<曲>/ の全トラックが対象
# - 元の音源は audio-orig/<曲>/ に控える (初回に自動でコピー。GitHub には上げない)
# - 元の音符 (notes.json の隣の notes-orig.json) と違う小節だけ (audio-mode.json の orig の小節は除く)、毎回「元の音源」から作り直す
#   → 修正を元に戻せば音源も元に戻る
# - 差し替えた小節: 5パートのピアノっぽい音 (そのトラックのパートを大きく) + 元の音源の高い音 (ボイパのシンバルなど)
# - score/audio-rev.json に版を書く (スマホに残った古い音源を使わせない)
import json, math, os, sys, shutil, subprocess, tempfile, wave, array, hashlib, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCORE_DIR = os.path.join(ROOT, 'score'); AUDIO_DIR = os.path.join(ROOT, 'audio'); ORIG_DIR = os.path.join(ROOT, 'audio-orig')
REV_FILE = os.path.join(SCORE_DIR, 'audio-rev.json')
EXT = ('.mp3', '.m4a', '.wav', '.aac')
NP = os.path.abspath(sys.argv[1])
CUR = json.load(open(NP))
PRISTINE_P = os.path.join(os.path.dirname(NP), 'notes-orig.json')     # 元の音符
if not os.path.exists(PRISTINE_P): shutil.copyfile(NP, PRISTINE_P)
ORIG = json.load(open(PRISTINE_P))
# 「音源だけ元に戻す」にした小節 (音符は直したまま、音源は元の録音)
MODE_P = os.path.join(os.path.dirname(NP), 'audio-mode.json')
KEEP_ORIG = set(json.load(open(MODE_P)).get('orig', [])) if os.path.exists(MODE_P) else set()
VOICES = list(CUR.keys())

def frags(notes, m):
    a, b = (m - 1) * 16, m * 16
    return sorted((max(s, a), min(e, b), p) for s, e, p in notes if e > a and s < b)
def changed_measures(nmeas):
    """{小節: 直したパートの番号の集合}"""
    out = {}
    for m in range(1, nmeas + 1):
        if m in KEEP_ORIG: continue
        vs = {vi for vi, v in enumerate(VOICES) if frags(ORIG.get(v, []), m) != frags(CUR.get(v, []), m)}
        if vs: out[m] = vs
    return out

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

# ---- 合成 ----
# ピアノっぽい音: 鳴った瞬間がはっきりして、だんだん弱くなる (長い音でも音程が聞こえるよう少し残す)
# こもらないように高い倍音も残す (明るいピアノ・エレピの音)
PIANO_UP = [1, .8, .6, .45, .35, .25, .18, .12, .08]
PIANO_LOW = [.5, 1, .85, .7, .55, .4, .3, .2, .12]     # 低い音は基音がスマホで聞こえにくいので倍音を強く
SYN_CACHE = {}
def synth_voice(v, notes, t0, t1, tmap, sr, own=False):
    """t0〜t1 秒のこのパートの音 (振幅 1 前後)。tmap(16分の位置) → 秒"""
    ck = (v, t0, t1, sr, own)
    if ck in SYN_CACHE: return SYN_CACHE[ck]
    n = int((t1 - t0) * sr) + 1
    buf = array.array('d', bytes(8 * n))
    for s, e, p in notes:
        ts, te = tmap(s), tmap(e)
        if te <= t0 or ts >= t1: continue
        f = 440 * 2 ** ((p - 69) / 12)
        amps = PIANO_UP if f > 180 else PIANO_LOW
        # 自分のパートは音を伸ばす (弱くならない) → 音程がわかりやすい
        hs = [(h, a, 0.8 + 0.35 * h, (0.7 if h <= 4 else 0.45) if own else 0.2 / h) for h, a in enumerate(amps, 1) if h * f < min(sr / 2, 8000)]
        k0 = max(0, int((ts - t0) * sr)); k1 = min(n, int((te + 0.08 - t0) * sr))
        w = 2 * math.pi * f
        for k in range(k0, k1):
            u = t0 + k / sr - ts
            if u < 0: continue
            env = min(1.0, u / 0.004)
            if u > te - ts: env *= max(0.0, 1 - (u - (te - ts)) / 0.08)
            y = 0.0
            for h, a, rate, floor in hs:
                y += a * (floor + (1 - floor) * math.exp(-u * rate)) * math.sin(h * w * u)
            buf[k] += env * y * 0.45
    SYN_CACHE[ck] = buf
    return buf

def highpass(sig, sr, fc=2500.0):
    q = 0.707; w0 = 2 * math.pi * fc / sr; al = math.sin(w0) / (2 * q); c = math.cos(w0)
    b0 = (1 + c) / 2; b1 = -(1 + c); b2 = (1 + c) / 2; a0 = 1 + al; a1 = -2 * c; a2 = 1 - al
    b0, b1, b2, a1, a2 = b0 / a0, b1 / a0, b2 / a0, a1 / a0, a2 / a0
    for _ in range(2):
        y = [0.0] * len(sig); x1 = x2 = y1 = y2 = 0.0
        for k, v in enumerate(sig):
            o = b0 * v + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2
            x2, x1, y2, y1 = x1, v, y1, o; y[k] = o
        sig = y
    return sig

def read_wav(fp):
    """16bit PCM の WAV (WAVE_FORMAT_EXTENSIBLE も) を読む → (サンプリング周波数, チャンネル数, array('h'))"""
    import struct
    data = open(fp, 'rb').read(); pos = 12; sr = nch = None; x = array.array('h')
    while pos + 8 <= len(data):
        cid = data[pos:pos + 4]; size = struct.unpack('<I', data[pos + 4:pos + 8])[0]; body = data[pos + 8:pos + 8 + size]
        if cid == b'fmt ': _, nch, sr = struct.unpack('<HHI', body[:8])
        elif cid == b'data': x.frombytes(body[:len(body) // 2 * 2])
        pos += 8 + size + (size & 1)
    return sr, nch, x

def run(cmd): subprocess.run(cmd, check=True, capture_output=True)

def track_voice(fname, d):
    """トラックのパート名 (staffParts のキー) を返す。'all' は全パート"""
    if 'all' in fname.lower(): return 'all'
    for k in sorted(d.get('staffParts', {}), key=len, reverse=True):
        if k in fname: return k
    return 'all'

def songs_using():
    out = []
    for s in sorted(os.listdir(SCORE_DIR)):
        sj = os.path.join(SCORE_DIR, s, 'score.json')
        if not os.path.exists(sj): continue
        d = json.load(open(sj))
        if d.get('notes') and os.path.normpath(os.path.join(SCORE_DIR, s, d['notes'])) == NP and os.path.isdir(os.path.join(AUDIO_DIR, s)):
            out.append((s, d))
    return out

revs = json.load(open(REV_FILE)) if os.path.exists(REV_FILE) else {}
changed_any = []
for song, d in songs_using():
    seq = [m for a, b in (d.get('sequence') or [[1, d['measures']]]) for m in range(a, b + 1)]
    starts = measure_starts(d, seq)
    ch = changed_measures(d['measures'])
    def own_vi(tv, m):
        """このトラックが m 小節目で歌う五線の番号 (all は None)"""
        if tv == 'all': return None
        part = tv
        for sw in d.get('partSwaps', []):
            if sw['from'] <= m <= sw['to'] and part in sw['map']: part = sw['map'][part]
        return d['staffParts'].get(part)
    def ranges_for(tv):
        # そのトラックのパートを直した小節だけ作り直す (ほかのパートのトラック・all は元の録音のまま)
        # 演奏順で続いている小節をまとめる → [(i0, i1)] (seq の番号、i1 は含まない)
        ranges = []
        for i, m in enumerate(seq):
            if own_vi(tv, m) in ch.get(m, ()):
                if ranges and ranges[-1][1] == i: ranges[-1][1] = i + 1
                else: ranges.append([i, i + 1])
        return ranges
    odir = os.path.join(ORIG_DIR, song); adir = os.path.join(AUDIO_DIR, song)
    if not os.path.isdir(odir):
        os.makedirs(odir); [shutil.copyfile(os.path.join(adir, f), os.path.join(odir, f)) for f in os.listdir(adir) if f.lower().endswith(EXT)]
    files = sorted(f for f in os.listdir(odir) if f.lower().endswith(EXT))
    off = d['offset']
    # 16分の位置 → この曲の秒 (演奏順で最初に出てくる所)
    idx = {m: i for i, m in reversed(list(enumerate(seq)))}
    def tmap_for(i_ref):
        def f(p):
            m = p // 16 + 1; r = (p % 16) / 16
            i = idx.get(m)
            if i is None or abs(i - i_ref) > 2: i = i_ref + (m - seq[i_ref])   # カットで飛ぶ所は近い方で
            i = max(0, min(len(starts) - 2, i))
            return off + starts[i] + (starts[i + 1] - starts[i]) * r
        return f
    for f in files:
        stem, ext = os.path.splitext(f)
        tv = track_voice(stem, d)
        ranges = ranges_for(tv)
        sig = hashlib.sha1(json.dumps([ranges, [[frags(CUR.get(v, []), seq[i]) for v in VOICES] for r in ranges for i in range(*r)], starts]).encode()).hexdigest()[:12]
        out_name = f if (not ranges or ext.lower() in ('.m4a', '.wav')) else stem + '.m4a'
        key = song + '/' + out_name
        if revs.get(key, {}).get('sig') == sig and os.path.exists(os.path.join(adir, out_name)): continue
        if not ranges and key not in revs and os.path.exists(os.path.join(adir, out_name)): continue   # 元のまま
        for g in os.listdir(adir):   # 古い形式のファイルを片付ける
            if os.path.splitext(g)[0] == stem and g != out_name and g.lower().endswith(EXT): os.remove(os.path.join(adir, g))
        for g in list(revs):   # 前に別の拡張子で作り直した時の記録を消す
            if g != key and g.startswith(song + '/') and os.path.splitext(g[len(song) + 1:])[0] == stem: del revs[g]
        if not ranges:
            shutil.copyfile(os.path.join(odir, f), os.path.join(adir, out_name))
        else:
            tmp = tempfile.mkdtemp(prefix='resynth-')
            wav = os.path.join(tmp, 'a.wav')
            run(['afconvert', '-f', 'WAVE', '-d', 'LEI16', os.path.join(odir, f), wav])
            sr, nch, x = read_wav(wav); n = len(x) // nch
            for i0, i1 in ranges:
                t0 = off + starts[i0]; t1 = off + starts[i1]
                k0 = max(0, int(t0 * sr)); k1 = min(n, int(t1 * sr)); L = k1 - k0
                if L <= 0: continue
                tm = tmap_for(i0)
                # パートごとの重み (このトラックのパートは大きく。入れ替えの小節はそのパートが歌う五線)
                mix = [0.0] * L
                for vi, v in enumerate(VOICES):
                    own = own_vi(tv, seq[i0]) == vi
                    # 自分のパートをはっきり (ほかは約 -20dB)。ベースは低くて響きやすいので、自分のパート以外のときだけ少し下げる
                    wgt = (1.0 if own else 0.10) if tv != 'all' else 0.36
                    if v == 'bass' and not own: wgt *= 0.6
                    vb = synth_voice(v, CUR.get(v, []), k0 / sr, k1 / sr, tm, sr, own)
                    for k in range(L): mix[k] += wgt * vb[k]
                orig_rms = math.sqrt(sum(x[(k0 + k) * nch] ** 2 for k in range(0, L, 7)) / max(1, len(range(0, L, 7))))
                syn_rms = math.sqrt(sum(mix[k] ** 2 for k in range(0, L, 7)) / max(1, len(range(0, L, 7))))
                gain = (orig_rms * 0.85 / syn_rms) if syn_rms > 1e-6 else 0.0
                hpg = 1.0 if tv == "all" else 0.45   # 元の録音の高い音 (ボイパなど) はパートのトラックでは控えめに
                XF = int(0.04 * sr); pre = int(0.1 * sr)
                for c in range(nch):
                    a = max(0, k0 - pre)
                    seg = [float(x[k * nch + c]) for k in range(a, k1)]
                    hp = highpass(seg, sr)[k0 - a:]
                    for k in range(L):
                        new = mix[k] * gain + hp[k] * hpg
                        g = min(1.0, k / XF, (L - k) / XF)        # 前後 40ms でつなぐ
                        j = (k0 + k) * nch + c
                        x[j] = int(max(-32768, min(32767, x[j] * (1 - g) + new * g)))
            o = wave.open(wav, 'wb'); o.setnchannels(nch); o.setsampwidth(2); o.setframerate(sr); o.writeframes(x.tobytes()); o.close()
            if out_name.lower().endswith('.wav'): shutil.copyfile(wav, os.path.join(adir, out_name))
            else: run(['afconvert', '-f', 'm4af', '-d', 'aac', '-b', '160000', wav, os.path.join(adir, out_name)])
            shutil.rmtree(tmp, ignore_errors=True)
        revs[key] = {'r': int(time.time()), 'sig': sig}
        changed_any.append(key)
    print(song, 'measures', {m: sorted(VOICES[i] for i in vs) for m, vs in sorted(ch.items())}, 'files', len(files))
json.dump(revs, open(REV_FILE, 'w'), ensure_ascii=False, indent=1)
print('updated', changed_any)
# 本番上映音源 (ベースの機械の音 + クリック) も今の音符に合わせて作り直す (変わっていなければ何もしない)
subprocess.run([sys.executable, os.path.join(ROOT, 'tools', 'make_perf.py')] + [s for s, _ in songs_using()])
