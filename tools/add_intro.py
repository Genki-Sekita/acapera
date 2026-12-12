#!/usr/bin/env python3
"""曲の頭に「音取り 1小節 + カウント 1小節」を足す (気まぐれの冒頭と同じ形)

  python3 tools/add_intro.py <曲フォルダ名> [<曲フォルダ名> ...]

- audio-orig/<曲>/ (元の録音の控え) の各トラックの頭に 2小節ぶんの音を足す
    1小節目: そのトラックのパートの歌い出しの音 (ピアノっぽい音)
    2小節目: ハイハットのカウント 4つ (1拍目を強め)
- score.json の offset を 2小節ぶん後ろへずらし、"intro" を記録 (2回目は何もしない)
- そのあと resynth.py で audio/ を作り直す (直した小節の音源もそのまま反映)
"""
import os, sys, json, math, random, shutil, subprocess, tempfile, wave, array

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCORE_DIR = os.path.join(ROOT, 'score'); AUDIO_DIR = os.path.join(ROOT, 'audio'); ORIG_DIR = os.path.join(ROOT, 'audio-orig')
REV_FILE = os.path.join(SCORE_DIR, 'audio-rev.json')
EXT = ('.m4a', '.mp3', '.wav', '.aac')
PIANO_UP = [1, .8, .6, .45, .35, .25, .18, .12, .08]
PIANO_LOW = [.5, 1, .85, .7, .55, .4, .3, .2, .12]

src = open(os.path.join(ROOT, 'tools', 'resynth.py')).read()
ns = {}; exec('import struct, array, wave, math\n' + src[src.index('def read_wav'):src.index('def run(')], ns)
read_wav = ns['read_wav']

def run(cmd): subprocess.run(cmd, check=True, capture_output=True)

def track_voice(fname, d):
    for k in sorted(d.get('staffParts', {}), key=len, reverse=True):
        if k in fname: return k
    return None

def tone(midi, L, sr, beat):
    f = 440 * 2 ** ((midi - 69) / 12)
    amps = PIANO_LOW if midi < 55 else PIANO_UP
    hs = [(h, a) for h, a in enumerate(amps, 1) if h * f < min(sr / 2, 8000)]
    norm = sum(a for _, a in hs)
    sus = int(beat * 3.6 * sr)   # 3拍半ほど伸ばして、次の小節の前で消す
    out = [0.0] * L
    for k in range(min(L, sus + int(0.25 * sr))):
        t = k / sr
        env = min(1.0, t / 0.008) * (0.6 + 0.4 * math.exp(-t / 0.5))
        if k > sus: env *= max(0.0, 1 - (k - sus) / (0.25 * sr))
        out[k] = env * sum(a * math.sin(2 * math.pi * h * f * t) for h, a in hs) / norm
    return out

def hats(L, sr, beat):
    rnd = random.Random(1)
    out = [0.0] * L
    for b in range(4):
        k0 = int(b * beat * sr); amp = 1.0 if b == 0 else 0.6
        prev = 0.0
        for k in range(int(0.09 * sr)):
            if k0 + k >= L: break
            n = rnd.uniform(-1, 1); hp = n - prev; prev = n      # ざっくり高い音だけ
            out[k0 + k] += amp * hp * 0.5 * math.exp(-k / sr / 0.025)
    return out

def rms(xs): return math.sqrt(sum(v * v for v in xs) / max(1, len(xs)))

for song in sys.argv[1:]:
    sj = os.path.join(SCORE_DIR, song, 'score.json')
    d = json.load(open(sj))
    if d.get('intro'): print(song, 'もう追加済み'); continue
    beat = 60 / d['bpm']; meas = beat * d.get('beats', 4)
    npath = os.path.normpath(os.path.join(SCORE_DIR, song, d['notes']))
    first = {v: (min(l)[2] if l else None) for v, l in json.load(open(npath)).items()}   # いまの楽譜の歌い出しの音
    voices = list(first.keys())
    odir = os.path.join(ORIG_DIR, song); adir = os.path.join(AUDIO_DIR, song)
    if not os.path.isdir(odir):
        os.makedirs(odir); [shutil.copyfile(os.path.join(adir, f), os.path.join(odir, f)) for f in os.listdir(adir) if f.lower().endswith(EXT)]
    for f in sorted(os.listdir(odir)):
        if not f.lower().endswith(EXT): continue
        tmp = tempfile.mkdtemp(prefix='intro-'); wav = os.path.join(tmp, 'a.wav')
        run(['afconvert', '-f', 'WAVE', '-d', 'LEI16', os.path.join(odir, f), wav])
        sr, nch, x = read_wav(wav); n = len(x) // nch
        part = track_voice(os.path.splitext(f)[0], d)
        vi = d['staffParts'].get(part) if part else None
        midi = first.get(voices[vi]) if vi is not None and vi < len(voices) else None
        L = int(round(meas * sr))
        # 音量: 歌っている所 (offset から 20 秒) の大きさに合わせる
        k0 = int(d['offset'] * sr); seg = [x[(k0 + k) * nch] / 32768 for k in range(0, min(n - k0, int(20 * sr)), 5)]
        lvl = rms(seg) or 0.1
        t1 = tone(midi, L, sr, beat) if midi else [0.0] * L
        if midi:
            g = lvl * 0.9 / (rms(t1[:int(beat * 3 * sr):5]) or 1); t1 = [v * g for v in t1]
        h = hats(L, sr, beat); gh = min(0.9, lvl * 6) / (max(abs(v) for v in h) or 1); h = [v * gh for v in h]
        intro = t1 + h
        pre = array.array('h', (int(max(-32768, min(32767, v * 32767))) for v in intro for _ in range(nch)))
        o = wave.open(wav, 'wb'); o.setnchannels(nch); o.setsampwidth(2); o.setframerate(sr); o.writeframes(pre.tobytes() + x.tobytes()); o.close()
        outp = os.path.join(odir, f)
        if f.lower().endswith('.wav'): shutil.copyfile(wav, outp)
        else:
            stem = os.path.splitext(f)[0]; outp = os.path.join(odir, stem + '.m4a')
            run(['afconvert', '-f', 'm4af', '-d', 'aac', '-b', '160000', wav, outp])
            if outp != os.path.join(odir, f): os.remove(os.path.join(odir, f))
        shutil.rmtree(tmp, ignore_errors=True)
        print(song, f, part, 'first note', midi)
    added = round(2 * meas, 4)
    d['offset'] = round(d['offset'] + added, 4)
    d['intro'] = {'measures': 2, 'seconds': added}
    raw = open(sj, encoding='utf-8').read()
    ind = 1 if '\n "' in raw else 2
    open(sj, 'w', encoding='utf-8').write(json.dumps(d, ensure_ascii=False, indent=ind) + '\n')
    # audio/ を作り直させる (全トラックの版を上げる)
    revs = json.load(open(REV_FILE)) if os.path.exists(REV_FILE) else {}
    for f in os.listdir(odir):
        if f.lower().endswith(EXT):
            revs[song + '/' + f] = {'r': 0, 'sig': 'intro'}
            for g in os.listdir(adir):
                if os.path.splitext(g)[0] == os.path.splitext(f)[0] and g != f: os.remove(os.path.join(adir, g))
            shutil.copyfile(os.path.join(odir, f), os.path.join(adir, f))
    json.dump(revs, open(REV_FILE, 'w'), ensure_ascii=False, indent=1)
    print(song, 'offset ->', d['offset'])

# 直した小節の音源と版を作り直す
for np_ in sorted({os.path.normpath(os.path.join(SCORE_DIR, s, json.load(open(os.path.join(SCORE_DIR, s, 'score.json')))['notes'])) for s in sys.argv[1:]}):
    subprocess.run([sys.executable, os.path.join(ROOT, 'tools', 'resynth.py'), np_], check=True)
