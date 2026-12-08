// AcaPera 同期再生サーバー
// - 静的ファイル配信 (public/, audio/)
// - WebSocket で時刻同期と再生コマンドの配信
const http = require('http');
const fs = require('fs');
const path = require('path');
const { WebSocketServer } = require('ws');

const PORT = process.env.PORT || 3000;
const AUDIO_DIR = path.join(__dirname, 'audio');
const PUBLIC_DIR = path.join(__dirname, 'public');
const SCORE_DIR = path.join(__dirname, 'score');
const AUDIO_EXT = new Set(['.mp3', '.m4a', '.wav', '.ogg', '.aac', '.flac']);
const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'application/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.mp3': 'audio/mpeg',
  '.m4a': 'audio/mp4',
  '.wav': 'audio/wav',
  '.ogg': 'audio/ogg',
  '.aac': 'audio/aac',
  '.flac': 'audio/flac',
  '.png': 'image/png',
  '.svg': 'image/svg+xml',
  '.jpg': 'image/jpeg',
};

// サーバー時刻 (ms, 単調増加)。全端末はこの時計に合わせる。
const serverNow = () => Number(process.hrtime.bigint() / 1000000n);

// audio/<曲名>/<パート>.mp3 の構成。audio/ 直下のファイルは「その他」扱い
function listSongs() {
  const songs = {};
  try {
    for (const ent of fs.readdirSync(AUDIO_DIR, { withFileTypes: true })) {
      if (ent.name.startsWith('.')) continue;
      if (ent.isDirectory()) {
        const files = fs.readdirSync(path.join(AUDIO_DIR, ent.name))
          .filter(f => !f.startsWith('.') && AUDIO_EXT.has(path.extname(f).toLowerCase()))
          .sort((a, b) => a.localeCompare(b, 'ja'));
        if (files.length) songs[ent.name] = files;
      } else if (AUDIO_EXT.has(path.extname(ent.name).toLowerCase())) {
        (songs['その他'] ||= []).push(ent.name);
      }
    }
  } catch {}
  return songs;
}
function audioPath(song, file) {
  const songs = listSongs();
  if (!songs[song] || !songs[song].includes(file)) return null;
  return song === 'その他' && !fs.existsSync(path.join(AUDIO_DIR, song)) ? path.join(AUDIO_DIR, file) : path.join(AUDIO_DIR, song, file);
}

// 再生状態 (遅れて入った人にも配る)
// playing: file/position/startAt (サーバー時刻) で再生中
// paused:  file/position で停止中
// position は「元の曲の秒数」。rate (再生速度) が 1 未満なら実時間はその分長くかかる
let state = { status: 'idle', song: Object.keys(listSongs())[0] || null, position: 0, startAt: 0, rate: 1 };
const clampRate = r => Math.round(Math.max(0.5, Math.min(1.5, Number(r) || 1)) * 100) / 100;
function currentPosition() {
  if (state.status !== 'playing') return state.position;
  return Math.max(0, state.position + (serverNow() - state.startAt) / 1000 * (state.rate || 1));
}
let leaderId = null;
// 曲ごとの記憶位置 (秒)。marks.json に保存して共有
const MARKS_FILE = path.join(__dirname, 'marks.json');
let marks = {};
try { marks = JSON.parse(fs.readFileSync(MARKS_FILE, 'utf8')); } catch {}
function saveMarks() { try { fs.writeFileSync(MARKS_FILE, JSON.stringify(marks, null, 2)); } catch (e) { console.error(e); } }
let nextId = 1;
const clients = new Map(); // id -> { ws, name, offsetRtt }

function sendFile(res, filePath, req) {
  fs.stat(filePath, (err, st) => {
    if (err || !st.isFile()) { res.writeHead(404); res.end('not found'); return; }
    const ext = path.extname(filePath).toLowerCase();
    const headers = {
      'Content-Type': MIME[ext] || 'application/octet-stream',
      'Accept-Ranges': 'bytes',
      'Cache-Control': AUDIO_EXT.has(ext) ? 'public, max-age=86400' : 'no-cache',
    };
    const range = req.headers.range;
    if (range) {
      const m = /bytes=(\d*)-(\d*)/.exec(range);
      let start = m[1] ? parseInt(m[1], 10) : 0;
      let end = m[2] ? parseInt(m[2], 10) : st.size - 1;
      end = Math.min(end, st.size - 1);
      headers['Content-Range'] = `bytes ${start}-${end}/${st.size}`;
      headers['Content-Length'] = end - start + 1;
      res.writeHead(206, headers);
      fs.createReadStream(filePath, { start, end }).pipe(res);
    } else {
      headers['Content-Length'] = st.size;
      res.writeHead(200, headers);
      fs.createReadStream(filePath).pipe(res);
    }
  });
}

// ====== 楽譜の編集 (アプリの編集モードから) ======
// body: { song, anchors: { 小節番号: 秒 }, systems: [{ file, idx, x: [...] }] }
// anchors はその曲の score.json だけ、小節線 (x) は同じページ画像を使う全ての score.json に反映する。
// 書き換える前のファイルは score-backups/ に残す (GitHub 版には含めない)
const BACKUP_DIR = path.join(__dirname, 'score-backups');
function scoreJsonPath(song) {
  const fp = path.normalize(path.join(SCORE_DIR, path.basename(song), 'score.json'));
  return fp.startsWith(SCORE_DIR) && fs.existsSync(fp) ? fp : null;
}
function backupScore(fp, song) {
  try {
    fs.mkdirSync(BACKUP_DIR, { recursive: true });
    const ts = new Date().toISOString().replace(/[:.]/g, '-');
    fs.copyFileSync(fp, path.join(BACKUP_DIR, `${song}__${ts}.json`));
  } catch (e) { console.error(e); }
}
function saveScoreEdit(req, res) {
  let body = '';
  req.on('data', c => { body += c; if (body.length > 1e6) req.destroy(); });
  req.on('end', () => {
    const fail = (code, msg) => { res.writeHead(code, { 'Content-Type': MIME['.json'] }); res.end(JSON.stringify({ ok: false, error: msg })); };
    let msg;
    try { msg = JSON.parse(body); } catch { return fail(400, 'bad json'); }
    const song = String(msg.song || '');
    const fp = scoreJsonPath(song);
    if (!fp) return fail(404, 'no score');
    const changed = new Map();   // song -> data
    const orig = new Map();      // song -> 読み込んだ時点の内容 (変わったかの判定用)
    const load = s => {
      if (!changed.has(s)) { const d = JSON.parse(fs.readFileSync(scoreJsonPath(s), 'utf8')); orig.set(s, JSON.stringify(d)); changed.set(s, d); }
      return changed.get(s);
    };
    const main = load(song);
    // タイミング
    if (msg.anchors && typeof msg.anchors === 'object') {
      const a = {};
      for (const [m, t] of Object.entries(msg.anchors)) {
        const mm = parseInt(m, 10), tt = Number(t);
        if (mm >= 1 && mm <= (main.measures || 9999) && isFinite(tt) && tt >= 0) a[mm] = Math.round(tt * 1000) / 1000;
      }
      if (Object.keys(a).length) main.anchors = a; else delete main.anchors;
    }
    // 小節線: ページ画像の実際の場所で照合して、同じ画像を使う全曲へ
    const pageAbs = (s, file) => path.normalize(path.join(SCORE_DIR, s, file));
    const allSongs = fs.readdirSync(SCORE_DIR).filter(s => scoreJsonPath(s));
    for (const e of (Array.isArray(msg.systems) ? msg.systems : [])) {
      if (!Array.isArray(e.x) || !e.x.every(v => isFinite(v) && v >= 0 && v <= 1)) continue;
      const xs = e.x.map(v => Math.round(v * 10000) / 10000);
      const target = pageAbs(song, String(e.file || ''));
      for (const s of allSongs) {
        const d = load(s);
        for (const pg of d.pages || []) {
          if (!pg.file || pageAbs(s, pg.file) !== target) continue;
          const sy = pg.systems && pg.systems[e.idx];
          if (sy && sy.x.length === xs.length) sy.x = xs;
        }
      }
    }
    const updated = [];
    for (const [s, d] of changed) {
      const p2 = scoreJsonPath(s);
      if (JSON.stringify(d) === orig.get(s)) continue;
      backupScore(p2, s);
      fs.writeFileSync(p2, JSON.stringify(d, null, 1) + '\n');
      updated.push(s);
    }
    res.writeHead(200, { 'Content-Type': MIME['.json'] });
    res.end(JSON.stringify({ ok: true, updated }));
    if (updated.length) { console.log('score edited:', updated.join(', ')); broadcast({ type: 'scoreUpdated', songs: updated }); }
  });
}

// ====== 音符の編集 (音符データがある曲だけ。今はハナミズキ) ======
// body: { song, patch: { パート: { 小節番号: [[開始, 終了, 音高], ...] } } }
//   その小節で始まる音符を、送られてきたものに置き換える (開始・終了は曲頭からの16分音符の数)
// 保存したら tools/engrave.py で楽譜画像を描き直し、同じ画像を使う曲の score.json の rev を上げて全員に知らせる
const { execFile } = require('child_process');
let notesQueue = Promise.resolve();
function readBody(req) {
  return new Promise((resolve, reject) => {
    let body = '';
    req.on('data', c => { body += c; if (body.length > 2e6) { req.destroy(); reject(new Error('too big')); } });
    req.on('end', () => resolve(body)); req.on('error', reject);
  });
}
function notesPathOf(song) {
  const sj = scoreJsonPath(song); if (!sj) return null;
  const d = JSON.parse(fs.readFileSync(sj, 'utf8'));
  if (!d.notes) return null;
  const np = path.normalize(path.join(path.dirname(sj), d.notes));
  return np.startsWith(SCORE_DIR) && fs.existsSync(np) ? np : null;
}
function applyNotesPatch(notes, patch) {
  for (const [voice, byMeasure] of Object.entries(patch || {})) {
    if (!Array.isArray(notes[voice]) || !byMeasure || typeof byMeasure !== 'object') continue;
    for (const [mStr, list] of Object.entries(byMeasure)) {
      const m = parseInt(mStr, 10); if (!(m >= 1)) continue;
      const a = (m - 1) * 16, b = m * 16;
      notes[voice] = notes[voice].filter(([s0]) => s0 < a || s0 >= b);
      for (const n of (Array.isArray(list) ? list : [])) {
        const [s0, e0, mi] = n.map(Number);
        if (![s0, e0, mi].every(Number.isInteger) || s0 < a || s0 >= b || e0 <= s0 || e0 - s0 > 256 || mi < 21 || mi > 108) continue;
        notes[voice].push([s0, e0, mi]);
      }
    }
    // 1つのパートは同時に1音: 重なったら前の音を短くする
    const arr = notes[voice].sort((x, y) => x[0] - y[0]), out = [];
    for (const n of arr) {
      const prev = out[out.length - 1];
      if (prev && prev[0] === n[0]) { out[out.length - 1] = n; continue; }
      if (prev && prev[1] > n[0]) prev[1] = n[0];
      out.push(n);
    }
    notes[voice] = out;
  }
}
async function saveNotesEdit(req, res) {
  const reply = (code, obj) => { res.writeHead(code, { 'Content-Type': MIME['.json'] }); res.end(JSON.stringify(obj)); };
  let msg;
  try { msg = JSON.parse(await readBody(req)); } catch { return reply(400, { ok: false, error: 'bad json' }); }
  const np = notesPathOf(String(msg.song || ''));
  if (!np) return reply(404, { ok: false, error: 'no notes' });
  const job = notesQueue.then(() => new Promise(resolve => {
    try {
      const notes = JSON.parse(fs.readFileSync(np, 'utf8'));
      applyNotesPatch(notes, msg.patch);
      fs.mkdirSync(BACKUP_DIR, { recursive: true });
      fs.copyFileSync(np, path.join(BACKUP_DIR, `notes__${path.basename(path.dirname(np))}__${new Date().toISOString().replace(/[:.]/g, '-')}.json`));
      fs.writeFileSync(np, JSON.stringify(notes));
      const tmp = fs.mkdtempSync(path.join(require('os').tmpdir(), 'acapera-'));
      execFile('python3', [path.join(__dirname, 'tools', 'engrave.py'), np, tmp], { timeout: 60000 }, err => {
        if (err) { console.error('engrave failed', err); resolve({ ok: false, error: 'engrave failed' }); return; }
        const pagesDir = path.join(path.dirname(np), 'pages');
        for (const f of fs.readdirSync(path.join(tmp, 'pages'))) fs.copyFileSync(path.join(tmp, 'pages', f), path.join(pagesDir, f));
        fs.rmSync(tmp, { recursive: true, force: true });
        // この画像を使う曲の rev を上げる (スマホに残った古い画像を使わせない)
        const rev = Date.now(), updated = [];
        for (const s of fs.readdirSync(SCORE_DIR)) {
          const sj = scoreJsonPath(s); if (!sj) continue;
          const d = JSON.parse(fs.readFileSync(sj, 'utf8'));
          if (!(d.pages || []).some(pg => pg.file && path.normalize(path.join(SCORE_DIR, s, pg.file)).startsWith(pagesDir + path.sep))) continue;
          d.rev = rev;
          fs.writeFileSync(sj, JSON.stringify(d, null, 1) + '\n');
          updated.push(s);
        }
        console.log('notes edited:', updated.join(', '));
        broadcast({ type: 'scoreUpdated', songs: updated });
        resolve({ ok: true, rev, updated });
      });
    } catch (e) { console.error(e); resolve({ ok: false, error: String(e.message || e) }); }
  }));
  notesQueue = job.catch(() => {});
  const r = await job;
  reply(r.ok ? 200 : 500, r);
}

const server = http.createServer((req, res) => {
  const url = new URL(req.url, 'http://x');
  const p = decodeURIComponent(url.pathname);
  if (p === '/api/files') {
    res.writeHead(200, { 'Content-Type': MIME['.json'], 'Cache-Control': 'no-cache' });
    res.end(JSON.stringify(listSongs()));
    return;
  }
  if (p === '/api/score' && req.method === 'POST') { saveScoreEdit(req, res); return; }
  if (p === '/api/notes' && req.method === 'POST') { saveNotesEdit(req, res); return; }
  if (p.startsWith('/audio/')) {
    const parts = p.slice('/audio/'.length).split('/').map(x => path.basename(x));
    const fp = parts.length === 2 ? audioPath(parts[0], parts[1]) : null;
    if (!fp) { res.writeHead(404); res.end(); return; }
    sendFile(res, fp, req);
    return;
  }
  if (p.startsWith('/score/')) { // 楽譜 (score/<曲>/score.json, pages/*.jpg)
    const target = path.normalize(path.join(SCORE_DIR, p.slice('/score/'.length)));
    if (!target.startsWith(SCORE_DIR)) { res.writeHead(403); res.end(); return; }
    sendFile(res, target, req);
    return;
  }
  const rel = p === '/' ? 'index.html' : p.replace(/^\/+/, '');
  const target = path.normalize(path.join(PUBLIC_DIR, rel));
  if (!target.startsWith(PUBLIC_DIR)) { res.writeHead(403); res.end(); return; }
  sendFile(res, target, req);
});

const wss = new WebSocketServer({ server });

function broadcast(msg, except) {
  const s = JSON.stringify(msg);
  for (const [id, c] of clients) {
    if (id !== except && c.ws.readyState === 1) c.ws.send(s);
  }
}

function roster() {
  return [...clients.entries()].map(([id, c]) => ({
    id, name: c.name, leader: id === leaderId, rtt: c.rtt ?? null, ready: c.ready ?? false, file: c.file,
  }));
}

function broadcastRoster() {
  broadcast({ type: 'roster', members: roster(), leaderId });
}

wss.on('connection', ws => {
  const id = nextId++;
  clients.set(id, { ws, name: `参加者${id}`, rtt: null, ready: false, file: null });
  ws.send(JSON.stringify({ type: 'hello', id, state, leaderId, songs: listSongs(), marks, serverTime: serverNow() }));
  broadcastRoster();

  ws.on('message', raw => {
    let msg;
    try { msg = JSON.parse(raw); } catch { return; }
    const c = clients.get(id);
    if (!c) return;

    switch (msg.type) {
      case 'ping': // 時刻同期: クライアントの送信時刻を返し、サーバー時刻を添える
        ws.send(JSON.stringify({ type: 'pong', t0: msg.t0, serverTime: serverNow() }));
        return;
      case 'status':
        if (typeof msg.rtt === 'number') c.rtt = Math.round(msg.rtt);
        if (typeof msg.ready === 'boolean') c.ready = msg.ready;
        if (typeof msg.name === 'string' && msg.name.trim()) c.name = msg.name.trim().slice(0, 20);
        if (msg.file === null || typeof msg.file === 'string') c.file = msg.file;
        broadcastRoster();
        return;
      case 'claimLeader':
        leaderId = id;
        broadcastRoster();
        return;
      case 'releaseLeader':
        if (leaderId === id) leaderId = null;
        broadcastRoster();
        return;
    }

    // 以下はリーダーのみ
    if (id !== leaderId) return;
    switch (msg.type) {
      case 'play': {
        // position(秒) から、startAt(サーバー時刻ms) に全員で再生開始 (ファイルは各自が選ぶ)
        const lead = Math.max(300, Math.min(5000, msg.leadMs || 1500));
        state = { status: 'playing', song: state.song, position: Math.max(0, msg.position || 0), startAt: serverNow() + lead, rate: state.rate || 1 };
        broadcast({ type: 'state', state });
        return;
      }
      case 'pause': {
        if (state.status === 'playing') {
          state = { status: 'paused', song: state.song, position: currentPosition(), startAt: 0, rate: state.rate || 1 };
        }
        broadcast({ type: 'state', state });
        return;
      }
      case 'stop':
        state = { status: 'paused', song: state.song, position: 0, startAt: 0, rate: state.rate || 1 };
        broadcast({ type: 'state', state });
        return;
      case 'markAdd': {
        const t = Math.round(Number(msg.t) * 10) / 10;
        if (!state.song || !isFinite(t) || t < 0) return;
        const arr = marks[state.song] || (marks[state.song] = []);
        if (!arr.some(m => Math.abs(m - t) < 0.5)) { arr.push(t); arr.sort((a, b) => a - b); saveMarks(); }
        broadcast({ type: 'marks', marks });
        return;
      }
      case 'markDel': {
        if (!state.song || !marks[state.song]) return;
        marks[state.song] = marks[state.song].filter(m => m !== Number(msg.t));
        saveMarks();
        broadcast({ type: 'marks', marks });
        return;
      }
      case 'rate': { // 速度変更: 再生中なら現在位置で一旦停止 (各端末が変換し直すため)
        const rate = clampRate(msg.rate);
        state = { status: 'paused', song: state.song, position: currentPosition(), startAt: 0, rate };
        broadcast({ type: 'state', state });
        return;
      }
      case 'song': // 曲の切り替え (全員に配信、頭に戻して停止)
        if (!listSongs()[msg.song]) return;
        state = { status: 'paused', song: msg.song, position: 0, startAt: 0, rate: state.rate || 1 };
        broadcast({ type: 'state', state, songs: listSongs() });
        return;
    }
  });

  ws.on('close', () => {
    clients.delete(id);
    if (leaderId === id) leaderId = null;
    broadcastRoster();
  });
});

server.listen(PORT, () => {
  console.log(`AcaPera server: http://localhost:${PORT}`);
  for (const [song, files] of Object.entries(listSongs())) console.log(`  ${song}: ${files.length} files`);
});
