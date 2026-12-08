# 元の楽譜画像 (PDF から作ったもの) の、音符を直した小節だけを描き直す
#   python3 tools/engrave_patch.py <notes.json> <出力フォルダ>
# notes.json と同じフォルダの engrave.json に設定がある:
#   src    … 元の画像 (pages/*.jpg) と textmask.json のフォルダ。元の音符は notes.json の隣の notes-orig.json
#   voices … 上の五線から順にパート名 / clefs … パートごとの音部記号 (G / G8 / F) / key … ♯の数
# 毎回「元の画像」から作り直すので、修正を元に戻せば画像も元に戻る
import json, math, os, sys, shutil
from PIL import Image, ImageDraw

NOTES = sys.argv[1]; OUT = sys.argv[2]
DIR = os.path.dirname(os.path.abspath(NOTES))
CFG = json.load(open(os.path.join(DIR, 'engrave.json')))
SRC = os.path.normpath(os.path.join(DIR, CFG['src']))
SCORE = json.load(open(os.path.join(DIR, 'score.json')))
CUR = json.load(open(NOTES))
ORIG = json.load(open(os.path.join(DIR, 'notes-orig.json')))   # 元の音符 (PDF から読んだまま)
MASK = json.load(open(os.path.join(SRC, 'textmask.json')))
VOICES = CFG['voices']
CLEF = CFG['clefs']
NMEAS = SCORE['measures']
KEY_LETTERS = set([3, 0, 4, 1, 5, 2, 6][:CFG.get('key', 0)])
Z = 3
SP = 10.0

SPELL = {0: (0, 0), 1: (0, 1), 2: (1, 0), 3: (1, 1), 4: (2, 0), 5: (3, 0), 6: (3, 1), 7: (4, 0), 8: (4, 1), 9: (5, 0), 10: (5, 1), 11: (6, 0)}
def step_of(m, clef):
    if clef == 'G8': m += 12            # ト音記号8va bassa: 1オクターブ上に書く
    letter, acc = SPELL[m % 12]
    dn = (m // 12 - 1) * 7 + letter
    return dn - (18 if clef == 'F' else 30), acc, letter, dn

def split_dur(p, L, rest=False):
    out = []
    while L > 0:
        if p % 16 == 0 and L >= 16: d = 16
        elif p == 0 and L >= 12 and not rest: d = 12
        elif p % 8 == 0 and L >= 8: d = 8
        elif p % 8 == 0 and L >= 6 and not rest: d = 6
        elif p % 4 == 0 and L >= 4: d = 4
        elif p % 4 == 0 and L >= 3 and not rest: d = 3
        elif p % 4 == 1 and L >= 3 and not rest: d = 3
        elif p % 2 == 0 and L >= 2: d = 2
        else: d = 1
        out.append(d); p += d; L -= d
    return out

def events_for(notes):
    per = [[] for _ in range(NMEAS)]
    for s, e, m in notes:
        while s < e:
            mi = s // 16
            if mi >= NMEAS: break
            me = min(e, (mi + 1) * 16)
            ds = split_dur(s % 16, me - s); p = s % 16
            for k, d in enumerate(ds):
                per[mi].append([p, d, m, not ((me == e) and k == len(ds) - 1)]); p += d
            s = me
    for mi in range(NMEAS):
        ev = sorted(per[mi]); filled = []; p = 0
        for x in ev:
            if x[0] > p:
                for d in split_dur(p, x[0] - p, rest=True): filled.append([p, d, None, False]); p += d
            filled.append(x); p = x[0] + x[1]
        if p < 16:
            for d in split_dur(p, 16 - p, rest=True): filled.append([p, d, None, False]); p += d
        if all(x[2] is None for x in filled): filled = [[0, 16, None, False]]
        per[mi] = filled
    return per

# ---- 描き直す小節を決める ----
redraw = {}   # (パート, 小節 0始まり)
for v in VOICES:
    a, b = events_for(ORIG.get(v, [])), events_for(CUR.get(v, []))
    for mi in range(NMEAS):
        tin_a = mi > 0 and a[mi - 1][-1][3]; tin_b = mi > 0 and b[mi - 1][-1][3]
        if a[mi] != b[mi] or tin_a != tin_b:
            redraw[(v, mi)] = b
            # 次の小節へのタイの弧も描き直す
            if mi + 1 < NMEAS and (a[mi][-1][3] or b[mi][-1][3]): redraw[(v, mi + 1)] = b

# ---- 描画の道具 (tools/engrave.py と同じ形) ----
class Layer:
    def __init__(self, W, H):
        self.im = Image.new('L', (W * Z, H * Z), 255); self.g = ImageDraw.Draw(self.im)
    def line(self, x0, y0, x1, y1, w=1.0):
        self.g.line([(x0 * Z, y0 * Z), (x1 * Z, y1 * Z)], fill=0, width=max(1, round(w * Z)))
    def rect(self, x0, y0, x1, y1): self.g.rectangle([x0 * Z, y0 * Z, x1 * Z, y1 * Z], fill=0)
    def poly(self, pts, fill=0): self.g.polygon([(x * Z, y * Z) for x, y in pts], fill=fill)
    def dot(self, x, y, r): self.g.ellipse([(x - r) * Z, (y - r) * Z, (x + r) * Z, (y + r) * Z], fill=0)

def notehead(pg, cx, cy, kind):
    w = 1.32 * SP; h = 0.98 * SP
    ang = math.radians(-22) if kind != 'whole' else 0
    if kind == 'whole': w = 1.65 * SP
    po, pi = [], []
    for k in range(48):
        a = 2 * math.pi * k / 48
        ex, ey = w / 2 * math.cos(a), h / 2 * math.sin(a)
        po.append((cx + ex * math.cos(ang) - ey * math.sin(ang), cy + ex * math.sin(ang) + ey * math.cos(ang)))
        if kind == 'whole': iw, ih, ia = w * 0.30, h * 0.40, math.radians(55)
        else: iw, ih, ia = w * 0.36, h * 0.28, math.radians(-40)
        ix, iy = iw * math.cos(a), ih * math.sin(a)
        pi.append((cx + ix * math.cos(ia) - iy * math.sin(ia), cy + ix * math.sin(ia) + iy * math.cos(ia)))
    pg.poly(po)
    if kind in ('half', 'whole'): pg.poly(pi, fill=255)
    return w / 2

def sharp(pg, cx, cy):
    s = SP
    pg.line(cx - 0.25 * s, cy - 1.3 * s, cx - 0.25 * s, cy + 1.4 * s, 1.0)
    pg.line(cx + 0.25 * s, cy - 1.4 * s, cx + 0.25 * s, cy + 1.3 * s, 1.0)
    pg.poly([(cx - 0.6 * s, cy - 0.35 * s), (cx + 0.6 * s, cy - 0.65 * s), (cx + 0.6 * s, cy - 0.35 * s), (cx - 0.6 * s, cy - 0.05 * s)])
    pg.poly([(cx - 0.6 * s, cy + 0.45 * s), (cx + 0.6 * s, cy + 0.15 * s), (cx + 0.6 * s, cy + 0.45 * s), (cx - 0.6 * s, cy + 0.75 * s)])

def natural(pg, cx, cy):
    s = SP
    pg.line(cx - 0.3 * s, cy - 1.4 * s, cx - 0.3 * s, cy + 0.6 * s, 1.0)
    pg.line(cx + 0.3 * s, cy - 0.6 * s, cx + 0.3 * s, cy + 1.4 * s, 1.0)
    pg.poly([(cx - 0.3 * s, cy - 0.35 * s), (cx + 0.3 * s, cy - 0.55 * s), (cx + 0.3 * s, cy - 0.25 * s), (cx - 0.3 * s, cy - 0.05 * s)])
    pg.poly([(cx - 0.3 * s, cy + 0.25 * s), (cx + 0.3 * s, cy + 0.05 * s), (cx + 0.3 * s, cy + 0.35 * s), (cx - 0.3 * s, cy + 0.55 * s)])

def flat(pg, cx, cy):
    s = SP
    pg.line(cx - 0.3 * s, cy - 1.9 * s, cx - 0.3 * s, cy + 0.5 * s, 1.0)
    pts = []
    for k in range(13):
        u = k / 12; pts.append((cx - 0.3 * s + 0.75 * s * math.sin(u * math.pi) , cy + 0.5 * s - 0.9 * s * u))
    for p1, p2 in zip(pts, pts[1:]): pg.line(p1[0], p1[1], p2[0], p2[1], 1.6)

def flag(pg, x, y, up, n):
    for k in range(n):
        yy = y + (k * 0.8 * SP if up else -k * 0.8 * SP); d = 1 if up else -1
        pg.poly([(x, yy), (x + 0.9 * SP, yy + d * 1.4 * SP), (x + 0.75 * SP, yy + d * 2.4 * SP), (x + 0.7 * SP, yy + d * 2.3 * SP), (x + 0.6 * SP, yy + d * 1.6 * SP), (x, yy + d * 0.9 * SP)])

def tie(pg, x0, x1, y, up):
    h = 0.6 * SP * (-1 if up else 1); top, bot = [], []
    for k in range(25):
        u = k / 24; xx = x0 + (x1 - x0) * u; c = 4 * u * (1 - u)
        top.append((xx, y + h * c)); bot.append((xx, y + h * c * 0.65))
    pg.poly(top + bot[::-1])

def rest(pg, cx, top, d):
    mid = top + 2 * SP
    base = {16: 16, 12: 8, 8: 8, 6: 4, 4: 4, 3: 2, 2: 2, 1: 1}[d]
    dotted = d in (12, 6, 3)
    if base == 16:
        pg.rect(cx - 0.65 * SP, top + SP, cx + 0.65 * SP, top + 1.5 * SP); return
    if base == 8:
        pg.rect(cx - 0.65 * SP, mid - 0.5 * SP, cx + 0.65 * SP, mid); w = 1.3 * SP
    elif base == 4:
        pts = [(0.15, -1.45), (0.75, -0.65), (0.25, 0.0), (0.8, 0.75), (0.05, 0.6), (0.55, 1.35)]
        for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
            wd = 2.6 if (x1, y1) in ((0.75, -0.65), (0.25, 0.0)) else 1.4
            pg.line(cx + (x1 - 0.45) * SP, mid + y1 * SP, cx + (x2 - 0.45) * SP, mid + y2 * SP, wd)
        w = 1.0 * SP
    else:
        nb = 1 if base == 2 else 2
        x_top = cx + 0.45 * SP; y_top = mid - 0.9 * SP
        pg.line(x_top, y_top, cx - 0.35 * SP, mid + (1.2 if nb == 1 else 2.0) * SP, 1.3)
        for k in range(nb):
            yy = y_top + k * 0.95 * SP; xx = x_top - k * 0.3 * SP
            pg.dot(xx - 0.75 * SP, yy + 0.05 * SP, 0.3 * SP)
            tp = [(xx - 0.75 * SP + q / 8 * 0.75 * SP, yy + 0.3 * SP - 0.35 * SP * math.sin(q / 8 * math.pi * 0.9)) for q in range(9)]
            for p1, p2 in zip(tp, tp[1:]): pg.line(p1[0], p1[1], p2[0], p2[1], 1.1)
        w = 1.0 * SP
    if dotted: pg.dot(cx + w / 2 + 0.5 * SP, mid - 0.5 * SP, 0.18 * SP)

# ---- 1つの五線・1小節を描く ----
def draw_measure(pg, ev, v, top, xa, xb, tie_in):
    bot = top + 4 * SP; clef = CLEF.get(v, 'G')
    ys = lambda st: bot - st * SP / 2
    a = xa + 1.5 * SP; b = xb - 1.0 * SP
    xpos = lambda p: a + (b - a) * p / 16
    groups = {}
    for bi in range(4):
        run = []
        for idx, (p, d, m, tl) in enumerate(ev):
            if bi * 4 <= p and p + d <= bi * 4 + 4 and d < 4 and m is not None: run.append(idx)
            elif run and p >= bi * 4: break
        cur = []
        for idx in run:
            if cur and idx != cur[-1] + 1:
                if len(cur) >= 2:
                    for c in cur: groups[c] = tuple(cur)
                cur = []
            cur.append(idx)
        if len(cur) >= 2:
            for c in cur: groups[c] = tuple(cur)
    heads = {}; altered = {}
    for idx, (p, d, m, tl) in enumerate(ev):
        x = xpos(p)
        if m is None:
            if d == 16 and p == 0: rest(pg, (xa + xb) / 2, top, 16)
            else: rest(pg, x + 0.66 * SP, top, d)
            continue
        st, acc, letter, dnum = step_of(m, clef)
        y = ys(st); cx = x + 0.66 * SP
        for L in range(-2, st - 1, -2): pg.line(cx - 1.1 * SP, ys(L), cx + 1.1 * SP, ys(L), 1.0)
        for L in range(10, st + 1, 2): pg.line(cx - 1.1 * SP, ys(L), cx + 1.1 * SP, ys(L), 1.0)
        key_acc = 1 if letter in KEY_LETTERS else 0
        curacc = altered.get(dnum, key_acc)
        tied_in = (idx == 0 and tie_in) or (idx > 0 and ev[idx - 1][3] and ev[idx - 1][2] == m)
        if acc != curacc and not tied_in:
            (sharp if acc == 1 else natural)(pg, cx - 1.35 * SP, y)
        altered[dnum] = acc
        kind = {16: 'whole', 12: 'half', 8: 'half'}.get(d, 'q')
        hw = notehead(pg, cx, y, kind)
        heads[idx] = (cx, y, st, hw)
        if d in (12, 6, 3):
            pg.dot(cx + hw + 0.55 * SP, y if st % 2 else y - SP / 2, 0.18 * SP)
        if idx == 0 and tie_in:
            up_ = st >= 4
            tie(pg, xa + 1, cx - hw - 1, y + (-0.9 if up_ else 0.9) * SP, up_)
    done = set()
    for idx, (p, d, m, tl) in enumerate(ev):
        if m is None or d == 16 or idx in done: continue
        if idx in groups:
            g_ = groups[idx]; done.update(g_)
            hs = [heads[j] for j in g_]
            up = sum(h[2] for h in hs) / len(hs) < 4
            if up: yb = min(h[1] for h in hs) - 3.4 * SP; xs = [h[0] + h[3] - 0.6 for h in hs]
            else: yb = max(h[1] for h in hs) + 3.4 * SP; xs = [h[0] - h[3] + 0.6 for h in hs]
            for (hx, hy, hst, hw), sx in zip(hs, xs): pg.line(sx, hy, sx, yb, 1.3)
            th = 0.5 * SP; d2 = 1 if up else -1
            pg.rect(xs[0] - 0.6, min(yb, yb + d2 * th), xs[-1] + 0.6, max(yb, yb + d2 * th))
            y2 = yb + d2 * 0.8 * SP
            durs = [ev[j][1] for j in g_]
            for a_ in range(len(g_)):
                if durs[a_] != 1: continue
                if a_ + 1 < len(g_) and durs[a_ + 1] == 1:
                    pg.rect(xs[a_] - 0.6, min(y2, y2 + d2 * th), xs[a_ + 1] + 0.6, max(y2, y2 + d2 * th))
                elif not (a_ > 0 and durs[a_ - 1] == 1):
                    xa_, xb_ = (xs[a_], xs[a_] + 0.9 * SP) if a_ + 1 < len(g_) else (xs[a_] - 0.9 * SP, xs[a_])
                    pg.rect(xa_ - 0.6, min(y2, y2 + d2 * th), xb_ + 0.6, max(y2, y2 + d2 * th))
        else:
            hx, hy, hst, hw = heads[idx]
            up = hst < 4
            sx, ye = (hx + hw - 0.6, hy - 3.5 * SP) if up else (hx - hw + 0.6, hy + 3.5 * SP)
            pg.line(sx, hy, sx, ye, 1.3)
            nf = {3: 1, 2: 1, 1: 2}.get(d, 0)
            if nf: flag(pg, sx, ye, up, nf)
    for idx, (p, d, m, tl) in enumerate(ev):
        if m is None or not tl: continue
        hx, hy, hst, hw = heads[idx]
        up = hst >= 4; yy = hy + (-0.9 if up else 0.9) * SP
        nx = heads.get(idx + 1) if idx + 1 < len(ev) else None
        if nx: tie(pg, hx + hw + 1, nx[0] - nx[3] - 1, yy, up)
        elif idx + 1 == len(ev): tie(pg, hx + hw + 1, xb - 1, yy, up)

# ---- 小節線の実際の位置を画像から探す ----
def find_bar(gray, x, top, bot):
    W = gray.width; px = gray.load(); best = []
    for xx in range(max(0, int(x) - 7), min(W, int(x) + 8)):
        ys = range(int(top) + 1, int(bot))
        if sum(1 for y in ys if px[xx, y] < 150) >= 0.9 * len(ys): best.append(xx)
    if not best: return None
    near = min(best, key=lambda xx: abs(xx - x))
    cols = [near]
    while cols[0] - 1 in best: cols.insert(0, cols[0] - 1)
    while cols[-1] + 1 in best: cols.append(cols[-1] + 1)
    return cols[0], cols[-1]

# ---- ページごとに描き直す ----
os.makedirs(os.path.join(OUT, 'pages'), exist_ok=True)
changed_pages = 0
for pi, pg_meta in enumerate(SCORE['pages']):
    fname = os.path.basename(pg_meta['file'])
    src_img = os.path.join(SRC, 'pages', fname)
    jobs = []
    for sy in pg_meta['systems']:
        for (v, mi), ev_all in redraw.items():
            if sy['from'] <= mi + 1 <= sy['to']: jobs.append((sy, v, mi, ev_all))
    if not jobs:
        shutil.copyfile(src_img, os.path.join(OUT, 'pages', fname)); continue
    im = Image.open(src_img).convert('RGB'); W, H = im.size
    gray = im.convert('L'); gp = gray.load()
    # 消さない所 (歌詞などの文字) と、グリッサンド (直した小節に触れていたら丸ごと消す)
    masks = (MASK.get('keep', MASK) if isinstance(MASK.get('keep'), dict) else MASK).get(str(pi + 1), [])
    glisses = MASK.get('gliss', {}).get(str(pi + 1), []) if isinstance(MASK.get('gliss'), dict) else []
    layer = Layer(W, H)
    erase = Image.new('L', (W, H), 0); ep = erase.load()
    fill = Image.new('L', (W, H), 255); fp = fill.load()
    for sy, v, mi, ev_all in jobs:
        si = VOICES.index(v)
        top, bot = sy['staves'][si][0] * H, sy['staves'][si][1] * H
        SP = (bot - top) / 4
        li = mi + 1 - sy['from']
        xl, xr = sy['x'][li] * W, sy['x'][li + 1] * W
        bl = find_bar(gray, xl, top, bot) if li > 0 else None
        br = find_bar(gray, xr, top, bot)
        x0 = bl[1] + 1 if bl else int(xl) + 1
        x1 = br[0] - 1 if br else int(xr) - 1
        y0 = int(top - 3.0 * SP); y1 = int(bot + 3.6 * SP)
        # 行ごとの「何もない所」の色: 五線の5本の線の行だけ元の色 (中央値)、ほかは白
        # (加線が小節いっぱいに並んでいても線として残さない)
        lines_y = [top + k * SP for k in range(5)]
        rowbase = {}
        for y in range(y0, y1 + 1):
            if min(abs(y - ly) for ly in lines_y) <= 1.2:
                # 音符・連桁は線より暗いので、明るい方 (95%) を線の色にする
                row = sorted(gp[x, y] for x in range(x0, x1 + 1)); rowbase[y] = row[int(len(row) * 0.95)]
            else: rowbase[y] = 255
        mb = [m for m in masks if m[2] >= x0 and m[0] <= x1 and m[3] >= y0 and m[1] <= y1]
        for y in range(y0, y1 + 1):
            base = rowbase[y]
            for x in range(x0, x1 + 1):
                if any(m[0] <= x <= m[2] and m[1] <= y <= m[3] for m in mb): continue
                ep[x, y] = 255; fp[x, y] = base
        # グリッサンド: この小節の範囲に触れていたら、前の小節にはみ出した部分も含めて消す (小節線は残す)
        bars_x = set(range(bl[0], bl[1] + 1)) if bl else set()
        if br: bars_x |= set(range(br[0], br[1] + 1))
        for g in glisses:
            if g[2] < x0 or g[0] > x1 or g[3] < y0 or g[1] > y1: continue
            for y in range(max(0, int(g[1])), min(H, int(g[3]) + 1)):
                for x in range(max(0, int(g[0])), min(W, int(g[2]) + 1)):
                    if x in bars_x: continue
                    ep[x, y] = 255; fp[x, y] = rowbase.get(y, 255)
        tie_in = mi > 0 and ev_all[mi - 1][-1][3] and ev_all[mi - 1][-1][2] == next((e[2] for e in ev_all[mi] if e[2] is not None), None)
        draw_measure(layer, ev_all[mi], v, top, x0, x1, tie_in)
    base_rgb = Image.merge('RGB', [fill] * 3)
    im = Image.composite(base_rgb, im, erase)
    ink = layer.im.resize((W, H), Image.LANCZOS)
    im = Image.composite(im, Image.new('RGB', (W, H), (0, 0, 0)), ink)
    im.save(os.path.join(OUT, 'pages', fname), quality=85)
    changed_pages += 1
print('redraw', len(redraw), 'measures on', changed_pages, 'pages')
