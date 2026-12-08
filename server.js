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

// ====== 楽譜の編集 (アプリの編集モードから)。中身は score-edit.js ======
const scoreEdit = require('./score-edit');
function readBody(req) {
  return new Promise((resolve, reject) => {
    let body = '';
    req.on('data', c => { body += c; if (body.length > 2e6) { req.destroy(); reject(new Error('too big')); } });
    req.on('end', () => resolve(body)); req.on('error', reject);
  });
}
const replyJson = (res, code, obj) => { res.writeHead(code, { 'Content-Type': MIME['.json'] }); res.end(JSON.stringify(obj)); };
// タイミング・小節線: body { song, anchors, systems }
async function saveScoreEdit(req, res) {
  try {
    const msg = JSON.parse(await readBody(req));
    const updated = scoreEdit.applyScoreEdit(msg);
    replyJson(res, 200, { ok: true, updated });
    if (updated.length) { console.log('score edited:', updated.join(', ')); broadcast({ type: 'scoreUpdated', songs: updated }); }
  } catch (e) { replyJson(res, 400, { ok: false, error: String(e.message || e) }); }
}
// 音符: body { song, patch }。楽譜画像を描き直してから返す
async function saveNotesEdit(req, res) {
  try {
    const msg = JSON.parse(await readBody(req));
    const r = await scoreEdit.applyNotesEdit(String(msg.song || ''), msg.patch, msg.audioOrig);
    replyJson(res, 200, { ok: true, rev: r.rev, updated: r.updated, measures: r.measures, audioModes: r.audioModes });
    if (r.updated.length) { console.log('notes edited:', r.updated.join(', ')); broadcast({ type: 'scoreUpdated', songs: r.updated }); }
    // 練習音源の差し替えが終わったら、みんなに新しい音源を読み直してもらう
    if (await r.audio) { console.log('audio resynthesized'); broadcast({ type: 'audioUpdated', songs: listSongs() }); }
  } catch (e) { console.error(e); replyJson(res, 500, { ok: false, error: String(e.message || e) }); }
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
