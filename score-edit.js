// 楽譜の修正を score/ に書き込む処理 (サーバーと tools/apply-edit.js の両方で使う)
// 修正の形: { song, anchors: { 小節番号: 秒 }, systems: [{ file, idx, x: [...] }], notes: { パート: { 小節番号: [[開始, 終了, 音高], ...] } } }
//   anchors  … タイミング (その曲の score.json だけ。丸ごと置き換え)
//   systems  … 小節線の位置 (同じページ画像を使う全ての score.json に反映)
//   notes    … 音符 (その小節で始まる音符を置き換え → tools/engrave.py か engrave_patch.py で楽譜画像を描き直す)
//   audioOrig … { 小節: true/false } その小節の練習音源を元の録音にするか (false なら楽譜どおりの合成音)
// 書き換える前のファイルは score-backups/ に残す (GitHub には上げない)
const fs = require('fs');
const path = require('path');
const os = require('os');
const { execFile } = require('child_process');

const ROOT = __dirname;
const SCORE_DIR = path.join(ROOT, 'score');
const BACKUP_DIR = path.join(ROOT, 'score-backups');
const stamp = () => new Date().toISOString().replace(/[:.]/g, '-');

function scoreJsonPath(song) {
  const fp = path.normalize(path.join(SCORE_DIR, path.basename(String(song)), 'score.json'));
  return fp.startsWith(SCORE_DIR) && fs.existsSync(fp) ? fp : null;
}
function backup(fp, name) {
  try { fs.mkdirSync(BACKUP_DIR, { recursive: true }); fs.copyFileSync(fp, path.join(BACKUP_DIR, `${name}__${stamp()}.json`)); } catch (e) { console.error(e); }
}
const allSongs = () => fs.readdirSync(SCORE_DIR).filter(s => scoreJsonPath(s));

// タイミングと小節線。書き換えた曲の名前を返す
function applyScoreEdit(msg) {
  const song = String(msg.song || '');
  if (!scoreJsonPath(song)) throw new Error('no score: ' + song);
  const changed = new Map(), orig = new Map();
  const load = s => {
    if (!changed.has(s)) { const d = JSON.parse(fs.readFileSync(scoreJsonPath(s), 'utf8')); orig.set(s, JSON.stringify(d)); changed.set(s, d); }
    return changed.get(s);
  };
  const main = load(song);
  if (msg.anchors && typeof msg.anchors === 'object') {
    const a = {};
    for (const [m, t] of Object.entries(msg.anchors)) {
      const mm = parseInt(m, 10), tt = Number(t);
      if (mm >= 1 && mm <= (main.measures || 9999) && isFinite(tt) && tt >= 0) a[mm] = Math.round(tt * 1000) / 1000;
    }
    if (Object.keys(a).length) main.anchors = a; else delete main.anchors;
  }
  const pageAbs = (s, file) => path.normalize(path.join(SCORE_DIR, s, file));
  const songsList = allSongs();
  for (const e of (Array.isArray(msg.systems) ? msg.systems : [])) {
    if (!Array.isArray(e.x) || !e.x.every(v => isFinite(v) && v >= 0 && v <= 1)) continue;
    const xs = e.x.map(v => Math.round(v * 10000) / 10000);
    const target = pageAbs(song, String(e.file || ''));
    for (const s of songsList) {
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
    if (JSON.stringify(d) === orig.get(s)) continue;
    const p2 = scoreJsonPath(s);
    backup(p2, s);
    fs.writeFileSync(p2, JSON.stringify(d, null, 1) + '\n');
    updated.push(s);
  }
  return updated;
}

function notesPathOf(song) {
  const sj = scoreJsonPath(song); if (!sj) return null;
  const d = JSON.parse(fs.readFileSync(sj, 'utf8'));
  if (!d.notes) return null;
  const np = path.normalize(path.join(path.dirname(sj), d.notes));
  return np.startsWith(SCORE_DIR) && fs.existsSync(np) ? np : null;
}
function applyNotesPatch(notes, patch) {
  let n = 0;
  for (const [voice, byMeasure] of Object.entries(patch || {})) {
    if (!Array.isArray(notes[voice]) || !byMeasure || typeof byMeasure !== 'object') continue;
    for (const [mStr, list] of Object.entries(byMeasure)) {
      const m = parseInt(mStr, 10); if (!(m >= 1)) continue;
      const a = (m - 1) * 16, b = m * 16;
      notes[voice] = notes[voice].filter(([s0]) => s0 < a || s0 >= b);
      for (const x of (Array.isArray(list) ? list : [])) {
        const [s0, e0, mi] = (Array.isArray(x) ? x : []).map(Number);
        if (![s0, e0, mi].every(Number.isInteger) || s0 < a || s0 >= b || e0 <= s0 || e0 - s0 > 256 || mi < 21 || mi > 108) continue;
        notes[voice].push([s0, e0, mi]);
      }
      n++;
    }
    // 1つのパートは同時に1音: 重なったら前の音を短くする
    const arr = notes[voice].sort((x, y) => x[0] - y[0]), out = [];
    for (const x of arr) {
      const prev = out[out.length - 1];
      if (prev && prev[0] === x[0]) { out[out.length - 1] = x; continue; }
      if (prev && prev[1] > x[0]) prev[1] = x[0];
      out.push(x);
    }
    notes[voice] = out;
  }
  return n;
}
// この notes.json を使う曲 (フル版・カット版)
function songsUsingNotes(np) {
  return allSongs().filter(s => {
    const d = JSON.parse(fs.readFileSync(scoreJsonPath(s), 'utf8'));
    return d.notes && path.normalize(path.join(SCORE_DIR, s, d.notes)) === np;
  });
}
// 「音源だけ元に戻す」の小節 (audio-mode.json の orig) を書き換える。audioOrig = { 小節: true/false }。変わったら true
function applyAudioMode(np, audioOrig) {
  if (!audioOrig || typeof audioOrig !== 'object') return 0;
  const mp = path.join(path.dirname(np), 'audio-mode.json');
  let mode = { orig: [] }; try { mode = JSON.parse(fs.readFileSync(mp, 'utf8')); } catch {}
  const set = new Set(mode.orig || []); let n = 0;
  for (const [m, on] of Object.entries(audioOrig)) {
    const mm = parseInt(m, 10); if (!(mm >= 1 && mm <= 9999)) continue;
    if (!!on !== set.has(mm)) { n++; on ? set.add(mm) : set.delete(mm); }
  }
  if (n) fs.writeFileSync(mp, JSON.stringify({ orig: [...set].sort((a, b) => a - b) }) + '\n');
  return n;
}
const runResynth = np => new Promise(res2 => execFile('python3', [path.join(ROOT, 'tools', 'resynth.py'), np], { timeout: 600000 }, err2 => {
  if (err2) console.error('resynth failed:', err2.message);
  res2(!err2);
}));
// 音符を直して楽譜画像を描き直し、練習音源も差し替える。1度に1つずつ
//   audioOrig … { 小節: true } で「その小節の音源だけ元の録音に戻す」、false で「楽譜と同じ音にする」
// 戻り値の audio は終わると true/false になる Promise (楽譜の描き直しより時間がかかるので別に待つ)
let queue = Promise.resolve();
function applyNotesEdit(song, patch, audioOrig) {
  const job = queue.then(() => new Promise((resolve, reject) => {
    const np = notesPathOf(song);
    if (!np) return reject(new Error('no notes: ' + song));
    const before = fs.readFileSync(np, 'utf8'), notes = JSON.parse(before);
    const n = applyNotesPatch(notes, patch);
    const notesChanged = n > 0 && JSON.stringify(notes) !== JSON.stringify(JSON.parse(before));
    const nAudio = applyAudioMode(np, audioOrig);
    if (!notesChanged) {
      if (!nAudio) return resolve({ rev: null, updated: [], measures: 0, audioModes: 0, audio: Promise.resolve(false) });   // もう反映済み
      return resolve({ rev: null, updated: songsUsingNotes(np), measures: 0, audioModes: nAudio, audio: runResynth(np) });
    }
    backup(np, 'notes__' + path.basename(path.dirname(np)));
    fs.writeFileSync(np, JSON.stringify(notes));
    const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'acapera-'));
    // engrave.json がある曲 (気まぐれ) は元の画像の直した小節だけを描き直す。ない曲 (ハナミズキ) は全部描き直す
    const tool = fs.existsSync(path.join(path.dirname(np), 'engrave.json')) ? 'engrave_patch.py' : 'engrave.py';
    execFile('python3', [path.join(ROOT, 'tools', tool), np, tmp], { timeout: 120000 }, err => {
      if (err) { fs.rmSync(tmp, { recursive: true, force: true }); return reject(new Error('engrave failed: ' + err.message)); }
      const pagesDir = path.join(path.dirname(np), 'pages');
      for (const f of fs.readdirSync(path.join(tmp, 'pages'))) fs.copyFileSync(path.join(tmp, 'pages', f), path.join(pagesDir, f));
      fs.rmSync(tmp, { recursive: true, force: true });
      // この画像を使う曲の rev を上げる (スマホに残った古い画像を使わせない)
      const rev = Date.now(), updated = [];
      for (const s of allSongs()) {
        const sj = scoreJsonPath(s);
        const d = JSON.parse(fs.readFileSync(sj, 'utf8'));
        if (!(d.pages || []).some(pg => pg.file && path.normalize(path.join(SCORE_DIR, s, pg.file)).startsWith(pagesDir + path.sep))) continue;
        d.rev = rev;
        fs.writeFileSync(sj, JSON.stringify(d, null, 1) + '\n');
        updated.push(s);
      }
      resolve({ rev, updated, measures: n, audioModes: nAudio, audio: runResynth(np) });
    });
  }));
  queue = job.then(r => r.audio).catch(() => {});   // 次の修正は音源の差し替えが終わってから
  return job;
}

// 送られてきた修正の文章 (ACAPERA1:...) を読む
function decodeEditText(text) {
  const m = /ACAPERA1:([A-Za-z0-9+/=]+)/.exec(text || '');
  if (!m) return null;
  try { const o = JSON.parse(Buffer.from(m[1], 'base64').toString('utf8')); return o && typeof o.song === 'string' ? o : null; } catch { return null; }
}

module.exports = { applyScoreEdit, applyNotesEdit, applyNotesPatch, decodeEditText, scoreJsonPath };
