# ハナミズキの楽譜ページ画像を、音符データ (notes.json) から描く
#   python3 tools/engrave.py <notes.json> <出力フォルダ>   → <出力フォルダ>/pages/01.jpg ...
# 音符データ: { パート: [[開始, 終了, MIDI音高], ...] }  開始・終了は曲頭からの16分音符の数
# アプリの編集モードで音符を直して保存すると、サーバー (server.js) がこれを呼んで描き直す。
# 小節の配置は毎回同じなので、score.json (小節線の位置など) は書き換えない
import json, math, os, sys
from PIL import Image, ImageDraw, ImageFont

Q = json.load(open(sys.argv[1]))
OUT = sys.argv[2]
VOICES = ['lead', 'sop', 'mezzo', 'alto', 'bass']
LABEL = {'lead': 'リード', 'sop': 'ソプラノ', 'mezzo': 'メゾ', 'alto': 'アルト', 'bass': 'ベース'}
CLEF = {v: ('F' if v == 'bass' else 'G') for v in VOICES}
NMEAS = 95
PER_SYS = 3
SYS_PER_PAGE = 3

Z = 2                      # 2倍で描いて縮小
W, H = 1200, 1697
SP = 10                    # 五線の間隔
STAFF_GAP = 96             # 五線の上端どうしの距離
SYS_H = 4 * STAFF_GAP + 4 * SP
LEFT, RIGHT = 72, 1168

SYM = '/System/Library/Fonts/Apple Symbols.ttf'
JP = '/System/Library/Fonts/ヒラギノ角ゴシック W6.ttc'
JP3 = '/System/Library/Fonts/ヒラギノ角ゴシック W3.ttc'
SERIF_B = '/System/Library/Fonts/Supplemental/Times New Roman Bold.ttf'

KEY_SHARPS_LETTERS = {3, 0, 4, 1}  # F C G D (E major)
# 半音 → (音名番号 C=0..B=6, 臨時記号 +1/0/-1)
SPELL = {0: (0, 0), 1: (0, 1), 2: (1, 0), 3: (1, 1), 4: (2, 0), 5: (3, 0), 6: (3, 1), 7: (4, 0), 8: (4, 1), 9: (5, 0), 10: (5, 1), 11: (6, 0)}

def dn_acc(m):
    letter, acc = SPELL[m % 12]
    return (m // 12 - 1) * 7 + letter, acc, letter

def step_of(m, clef):
    dn, acc, letter = dn_acc(m)
    base = 30 if clef == 'G' else 18      # 下の線: E4 / G2
    return dn - base, acc, letter, dn

# ---------- 音価の分け方 ----------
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

# 各パート・各小節のイベント: [p, d, midi|None, tie]
def events_for(v):
    notes = Q[v]
    per = [[] for _ in range(NMEAS)]
    for s, e, m in notes:
        while s < e:
            mi = s // 16
            if mi >= NMEAS: break
            me = min(e, (mi + 1) * 16)
            ds = split_dur(s % 16, me - s)
            p = s % 16
            for k, d in enumerate(ds):
                last = (me == e) and k == len(ds) - 1
                per[mi].append([p, d, m, not last])
                p += d
            s = me
    # 休符で埋める
    for mi in range(NMEAS):
        ev = sorted(per[mi]); filled = []; p = 0
        for x in ev:
            if x[0] > p:
                for d in split_dur(p, x[0] - p, rest=True):
                    filled.append([p, d, None, False]); p += d
            filled.append(x); p = x[0] + x[1]
        if p < 16:
            for d in split_dur(p, 16 - p, rest=True):
                filled.append([p, d, None, False]); p += d
        if all(x[2] is None for x in filled): filled = [[0, 16, None, False]]
        per[mi] = filled
    return per

EV = {v: events_for(v) for v in VOICES}

# ---------- 描画ヘルパ ----------
def font(path, size):
    return ImageFont.truetype(path, int(size * Z))

class Page:
    def __init__(self):
        self.im = Image.new('L', (W * Z, H * Z), 255)
        self.g = ImageDraw.Draw(self.im)
    def line(self, x0, y0, x1, y1, w=1.0):
        self.g.line([(x0 * Z, y0 * Z), (x1 * Z, y1 * Z)], fill=0, width=max(1, round(w * Z)))
    def rect(self, x0, y0, x1, y1):
        self.g.rectangle([x0 * Z, y0 * Z, x1 * Z, y1 * Z], fill=0)
    def poly(self, pts, fill=0):
        self.g.polygon([(x * Z, y * Z) for x, y in pts], fill=fill)
    def text(self, x, y, s, f, anchor='la'):
        self.g.text((x * Z, y * Z), s, font=f, fill=0, anchor=anchor)
    def glyph(self, ch, cx, top, height, size_guess=100):
        f = font(SYM, size_guess)
        m = f.getmask(ch); bb = m.getbbox()
        if not bb: return
        gh = (bb[3] - bb[1]) / Z
        f = font(SYM, size_guess * height / gh)
        bb = f.getbbox(ch)
        w = (bb[2] - bb[0]) / Z
        self.g.text(((cx - w / 2) * Z - bb[0], top * Z - bb[1]), ch, font=f, fill=0)
        return w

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

def flag(pg, x, y, up, n):
    for k in range(n):
        yy = y + (k * 0.8 * SP if up else -k * 0.8 * SP)
        d = 1 if up else -1
        pts = [(x, yy), (x + 0.9 * SP, yy + d * 1.4 * SP), (x + 0.75 * SP, yy + d * 2.4 * SP), (x + 0.7 * SP, yy + d * 2.3 * SP), (x + 0.6 * SP, yy + d * 1.6 * SP), (x, yy + d * 0.9 * SP)]
        pg.poly(pts)

def tie(pg, x0, x1, y, up):
    h = 0.6 * SP * (-1 if up else 1)
    top, bot = [], []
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
            r = 0.3 * SP
            pg.g.ellipse([(xx - 0.75 * SP - r) * Z, (yy - r + 0.05 * SP) * Z, (xx - 0.75 * SP + r) * Z, (yy + r + 0.05 * SP) * Z], fill=0)
            tie_pts = []
            for q in range(9):
                u = q / 8
                tie_pts.append((xx - 0.75 * SP + u * 0.75 * SP, yy + 0.3 * SP - 0.35 * SP * math.sin(u * math.pi * 0.9)))
            for p1, p2 in zip(tie_pts, tie_pts[1:]): pg.line(p1[0], p1[1], p2[0], p2[1], 1.1)
        w = 1.0 * SP
    if dotted:
        r = 0.18 * SP; dx = cx + (w or SP) / 2 + 0.5 * SP; dy = mid - 0.5 * SP
        pg.g.ellipse([(dx - r) * Z, (dy - r) * Z, (dx + r) * Z, (dy + r) * Z], fill=0)

# ---------- ページを組む ----------
os.makedirs(os.path.join(OUT, 'pages'), exist_ok=True)
nsys = math.ceil(NMEAS / PER_SYS)
pages_meta = []
pg = None; page_no = 0
for si in range(nsys):
    if si % SYS_PER_PAGE == 0:
        if pg: pages_meta[-1]['img'] = pg
        pg = Page(); page_no += 1
        pages_meta.append({'file': f'pages/{page_no:02d}.jpg', 'w': W, 'h': H, 'systems': []})
        if page_no == 1:
            pg.text(W / 2, 40, 'ハナミズキ', font(JP, 30), 'ma')
            pg.text(W / 2, 84, '音源から自動で起こした楽譜（Basic Pitch で解析・細かいところは参考程度）', font(JP3, 13), 'ma')
            pg.text(LEFT + 30, 118, '♩ = 70', font(JP3, 15))
    k = si % SYS_PER_PAGE
    top0 = (150 if page_no == 1 else 70) + k * (SYS_H + 115)
    m0 = si * PER_SYS
    ms = list(range(m0, min(NMEAS, m0 + PER_SYS)))
    tops = [top0 + i * STAFF_GAP for i in range(len(VOICES))]
    # 左端の縦線・パート名
    pg.line(LEFT, tops[0], LEFT, tops[-1] + 4 * SP, 1.6)
    for i, v in enumerate(VOICES):
        pg.text(LEFT - 8, tops[i] + 2 * SP, LABEL[v], font(JP3, 12), 'rm')
        for l in range(5): pg.line(LEFT, tops[i] + l * SP, RIGHT, tops[i] + l * SP, 0.9)
    # 音部記号・調号・拍子
    for i, v in enumerate(VOICES):
        t = tops[i]
        if CLEF[v] == 'G': pg.glyph('\U0001D11E', LEFT + 16, t - 1.6 * SP, 7.3 * SP)
        else: pg.glyph('\U0001D122', LEFT + 17, t - 0.05 * SP, 3.4 * SP)
        steps = [8, 5, 9, 6] if CLEF[v] == 'G' else [6, 3, 7, 4]
        for j, st in enumerate(steps):
            sharp(pg, LEFT + 42 + j * 12, t + 4 * SP - st * SP / 2)
        if si == 0:
            ft = font(SERIF_B, 21)
            pg.text(LEFT + 104, t + 1 * SP, '4', ft, 'mm'); pg.text(LEFT + 104, t + 3 * SP, '4', ft, 'mm')
    x0 = LEFT + (124 if si == 0 else 102)
    mw = (RIGHT - x0) / PER_SYS
    bars = [x0 + i * mw for i in range(len(ms) + 1)]
    # 小節番号
    pg.text(LEFT + 2, tops[0] - 22, str(ms[0] + 1), font(JP3, 11))
    for b in bars[1:]:
        pg.line(b, tops[0], b, tops[-1] + 4 * SP, 1.2)
    if ms[-1] == NMEAS - 1:
        pg.rect(bars[-1] - 3, tops[0], bars[-1] + 1, tops[-1] + 4 * SP)
        pg.line(bars[-1] - 8, tops[0], bars[-1] - 8, tops[-1] + 4 * SP, 1.2)
    PAD = 16
    def xpos(mi_local, p):
        a = bars[mi_local] + PAD; b = bars[mi_local + 1] - 8
        return a + (b - a) * p / 16
    sys_slots = []
    for i, v in enumerate(VOICES):
        t = tops[i]; bot = t + 4 * SP; clef = CLEF[v]
        ys = lambda st: bot - st * SP / 2
        prev_tie = None   # (x, y, up) 小節をまたぐタイ
        for li, mi in enumerate(ms):
            ev = EV[v][mi]
            altered = {}
            # 連桁グループ
            groups = {}
            for bi in range(4):
                run = []
                for idx, (p, d, m, tl) in enumerate(ev):
                    if bi * 4 <= p and p + d <= bi * 4 + 4 and d < 4 and m is not None: run.append(idx)
                    elif run and p >= bi * 4: break
                # 連続しているもの (休符をはさまない)
                cur = []
                for idx in run:
                    if cur and idx != cur[-1] + 1:
                        if len(cur) >= 2:
                            for c in cur: groups[c] = tuple(cur)
                        cur = []
                    cur.append(idx)
                if len(cur) >= 2:
                    for c in cur: groups[c] = tuple(cur)
            heads = {}
            for idx, (p, d, m, tl) in enumerate(ev):
                x = xpos(li, p)
                if m is None:
                    if d == 16 and p == 0: rest(pg, (bars[li] + bars[li + 1]) / 2, t, 16)
                    else: rest(pg, x + 0.66 * SP, t, d)
                    continue
                st, acc, letter, dnum = step_of(m, clef)
                y = ys(st)
                cx = x + 0.66 * SP
                # 加線
                for L in range(-2, st - 1, -2): pg.line(cx - 1.1 * SP, ys(L), cx + 1.1 * SP, ys(L), 1.0)
                for L in range(10, st + 1, 2): pg.line(cx - 1.1 * SP, ys(L), cx + 1.1 * SP, ys(L), 1.0)
                # 臨時記号
                key_acc = 1 if letter in KEY_SHARPS_LETTERS else 0
                curacc = altered.get(dnum, key_acc)
                tied_in = prev_tie is not None and idx == 0 or (idx > 0 and ev[idx - 1][3] and ev[idx - 1][2] == m)
                if acc != curacc and not tied_in:
                    (sharp if acc == 1 else natural)(pg, cx - 1.35 * SP, y)
                altered[dnum] = acc
                base = {16: 'whole', 12: 'half', 8: 'half', 6: 'q', 4: 'q', 3: 'q', 2: 'q', 1: 'q'}[d]
                hw = notehead(pg, cx, y, base)
                heads[idx] = (cx, y, st, hw)
                if v == 'lead' and not tied_in: sys_slots.append([mi + 1, cx, y])
                # 付点
                if d in (12, 6, 3):
                    dy = y if st % 2 else y - SP / 2
                    r = 0.18 * SP; dx = cx + hw + 0.55 * SP
                    pg.g.ellipse([(dx - r) * Z, (dy - r) * Z, (dx + r) * Z, (dy + r) * Z], fill=0)
                # タイ (前の小節から)
                if idx == 0 and prev_tie is not None:
                    px_, py_, up_ = prev_tie
                    if px_ is None: tie(pg, bars[li] - 6, cx - hw - 1, y + (-0.9 if up_ else 0.9) * SP, up_)
                    else: tie(pg, px_, cx - hw - 1, y + (-0.9 if up_ else 0.9) * SP, up_)
                    prev_tie = None
            # 符尾・旗・連桁
            done = set()
            for idx, (p, d, m, tl) in enumerate(ev):
                if m is None or d == 16 or idx in done: continue
                if idx in groups:
                    g_ = groups[idx]; done.update(g_)
                    hs = [heads[j] for j in g_]
                    up = sum(h[2] for h in hs) / len(hs) < 4
                    if up:
                        yb = min(h[1] for h in hs) - 3.4 * SP
                        xs = [h[0] + h[3] - 0.6 for h in hs]
                    else:
                        yb = max(h[1] for h in hs) + 3.4 * SP
                        xs = [h[0] - h[3] + 0.6 for h in hs]
                    for (hx, hy, hst, hw), sx in zip(hs, xs): pg.line(sx, hy, sx, yb, 1.3)
                    th = 0.5 * SP; d2 = 1 if up else -1
                    pg.rect(xs[0] - 0.6, min(yb, yb + d2 * th), xs[-1] + 0.6, max(yb, yb + d2 * th))
                    # 16分の2本目
                    y2 = yb + d2 * 0.8 * SP
                    durs = [ev[j][1] for j in g_]
                    for a_ in range(len(g_)):
                        if durs[a_] != 1: continue
                        if a_ + 1 < len(g_) and durs[a_ + 1] == 1:
                            pg.rect(xs[a_] - 0.6, min(y2, y2 + d2 * th), xs[a_ + 1] + 0.6, max(y2, y2 + d2 * th))
                        elif not (a_ > 0 and durs[a_ - 1] == 1):
                            if a_ + 1 < len(g_): xa, xb = xs[a_], xs[a_] + 0.9 * SP
                            else: xa, xb = xs[a_] - 0.9 * SP, xs[a_]
                            pg.rect(xa - 0.6, min(y2, y2 + d2 * th), xb + 0.6, max(y2, y2 + d2 * th))
                else:
                    hx, hy, hst, hw = heads[idx]
                    up = hst < 4
                    if up:
                        sx = hx + hw - 0.6; ye = hy - 3.5 * SP
                    else:
                        sx = hx - hw + 0.6; ye = hy + 3.5 * SP
                    pg.line(sx, hy, sx, ye, 1.3)
                    nf = {3: 1, 2: 1, 1: 2}.get(d, 0)
                    if nf: flag(pg, sx, ye, up, nf)
            # タイ (小節内・次の小節へ)
            for idx, (p, d, m, tl) in enumerate(ev):
                if m is None or not tl: continue
                hx, hy, hst, hw = heads[idx]
                up = hst >= 4
                yy = hy + (-0.9 if up else 0.9) * SP
                if idx + 1 < len(ev):
                    nx = heads.get(idx + 1)
                    if nx: tie(pg, hx + hw + 1, nx[0] - nx[3] - 1, yy, up)
                else:
                    if li + 1 < len(ms): prev_tie = (hx + hw + 1, hy, up)
                    else:
                        tie(pg, hx + hw + 1, RIGHT - 2, yy, up); prev_tie = (None, hy, up)
    staves = [[round(tp / H, 4), round((tp + 4 * SP) / H, 4)] for tp in tops]
    lead_bot = tops[0] + 4 * SP
    base_y = max([lead_bot + 22] + [yy + 16 for _, _, yy in sys_slots])
    pages_meta[-1].setdefault('lyricSlots', []).extend([[mm, round(xx, 1), round(base_y, 1)] for mm, xx, _ in sys_slots if mm >= 6])
    pages_meta[-1]['systems'].append({
        'y0': round((tops[0]) / H, 4), 'y1': round((tops[-1] + 4 * SP) / H, 4),
        'x': [round(b / W, 4) for b in bars], 'from': ms[0] + 1, 'to': ms[-1] + 1, 'staves': staves})
    # 次の段の最初の小節へタイを持ち越す
pages_meta[-1]['img'] = pg

for pm in pages_meta:
    im = pm.pop('img').im.resize((W, H), Image.LANCZOS).convert('RGB')
    im.save(os.path.join(OUT, pm['file']), quality=70)
print('pages', len(pages_meta))
