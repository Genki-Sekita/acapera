# 楽譜画像の「消してはいけない所」(歌詞・小節番号・テンポなどの文字) を PDF から求める
import fitz, json, sys
from PIL import Image
PDF = '/Users/genkisekita/Downloads/気まぐれロマンティック-統合後-siurfu.pdf'
SRC = sys.argv[1]   # score-src/気まぐれロマンティック
doc = fitz.open(PDF)
S = 1200 / 595
# MScore の記号で残すのは 音部記号・拍子 だけ (音符・休符・臨時記号・アーティキュレーション・グリッサンドの波線は消してよい)
KEEP_MS = lambda c: 0xe050 <= c <= 0xe09f
sc = json.load(open('/Users/genkisekita/Create/AcaPera/score/気まぐれロマンティック（フル版）/score.json'))
out = {}
gl_out = {}
for pi in range(22):
    boxes = []; wig = []; gtx = []
    for b in doc[pi].get_text('rawdict')['blocks']:
        for l in b.get('lines', []):
            for sp in l['spans']:
                for c in sp['chars']:
                    if sp['font'] == 'MScore' and not KEEP_MS(ord(c['c'])):
                        if ord(c['c']) == 0xeaa4: wig.append(c['origin'])
                        continue
                    if 'gliss' in sp['text' if 'text' in sp else 'font'] or 'gliss' in ''.join(x['c'] for x in sp['chars']):
                        gtx.append(sp['bbox']); break
                    if not c['c'].strip(): continue
                    x0, y0, x1, y1 = c['bbox']; oy = c['origin'][1]; sz = sp['size']
                    if sp['font'] != 'MScore': y0, y1 = oy - 0.75 * sz, oy + 0.25 * sz
                    boxes.append([x0 * S - 1, y0 * S - 1, x1 * S + 1, y1 * S + 1])
    # 歌詞の伸ばし線 (横線)。加線 (五線の上下に線の間隔どおり並ぶ短い線) は音符の一部なので除く
    staffs = []
    for d in doc[pi].get_drawings():
        it = d['items']
        if d['type'] == 's' and len(it) == 5 and all(x[0] == 'l' for x in it):
            ys = sorted(x[1].y for x in it); staffs.append((ys[0], ys[4], (ys[4] - ys[0]) / 4, d['rect'].x0, d['rect'].x1))
    def is_ledger(x, y):
        for t, bt, sp, sx0, sx1 in staffs:
            if not (sx0 - 2 <= x <= sx1 + 2): continue
            for k in range(1, 7):
                if abs(y - (t - k * sp)) < 0.2 * sp or abs(y - (bt + k * sp)) < 0.2 * sp: return True
        return False
    for d in doc[pi].get_drawings():
        it = d['items']
        if d['type'] == 's' and len(it) == 1 and it[0][0] == 'l':
            p, q = it[0][1], it[0][2]
            if abs(p.y - q.y) < 0.2 and abs(p.x - q.x) > 2 and not (abs(p.x - q.x) < 25 and is_ledger((p.x + q.x) / 2, p.y)):
                boxes.append([min(p.x, q.x) * S - 1, p.y * S - 2, max(p.x, q.x) * S + 1, p.y * S + 2])
    out[pi + 1] = boxes
    # グリッサンド (波線 + gliss.) のまとまり: 直した小節に触れていたら丸ごと消す
    groups = []
    for ox, oy in sorted(wig):
        x, y = ox * S, oy * S
        if groups and x - groups[-1][2] < 16 and abs(y - groups[-1][3]) < 16 + abs(groups[-1][3] - groups[-1][1]): g = groups[-1]; g[2] = max(g[2], x); g[3] = y; g[4] = min(g[4], y); g[5] = max(g[5], y)
        else: groups.append([x, y, x, y, y, y])
    gl = [[g[0] - 7, g[4] - 11, g[2] + 13, g[5] + 7] for g in groups]
    for x0, y0, x1, y1 in gtx:
        bx = [x0 * S - 1, y0 * S - 1, x1 * S + 1, y1 * S + 1]
        near = min(gl, key=lambda g: abs(g[0] - bx[2]) + abs(g[1] - bx[3])) if gl else None
        if near and abs(near[0] - bx[2]) < 60 and abs(near[1] - bx[3]) < 60:
            near[0] = min(near[0], bx[0]); near[1] = min(near[1], bx[1]); near[2] = max(near[2], bx[2]); near[3] = max(near[3], bx[3])
    if gl: gl_out[pi + 1] = gl
# 22ページ: 170小節目からは描き直した画像なので PDF の情報は使わず、画像から歌詞 (fu) を探す
sy = sc['pages'][21]['systems'][0]; W, H = 1200, 1698
X170 = sy['x'][1] * W
lines = [b for b in out[22] if b[0] < X170 - 4]
staff_lines = [b for b in out[22] if b[0] >= X170 - 4 and b[3] - b[1] <= 4]   # (横線は不要)
im = Image.open(SRC + '/pages/22.jpg').convert('L'); px = im.load()
for i in range(5):
    top, bot = sy['staves'][i][0] * H, sy['staves'][i][1] * H
    for x0_, x1_ in ((X170, X170 + 90),):
        bb = None
        for y in range(int(bot) + 16, int(bot) + 42):
            for x in range(int(x0_) + 4, int(x1_) - 4):
                if px[x, y] < 140: bb = [x, y, x, y] if bb is None else [min(bb[0], x), min(bb[1], y), max(bb[2], x), max(bb[3], y)]
        if bb: lines.append([bb[0] - 2, bb[1] - 2, bb[2] + 2, bb[3] + 2]); print('fu', i, bb)
out[22] = lines
json.dump({'keep': {k: [[round(v, 1) for v in b] for b in bs] for k, bs in out.items()},
           'gliss': {k: [[round(v, 1) for v in b] for b in bs] for k, bs in gl_out.items()}}, open(SRC + '/textmask.json', 'w'))
print('gliss', {k: len(v) for k, v in gl_out.items()})
print({k: len(v) for k, v in out.items()})
