#!/usr/bin/env node
// GitHub 版の「📤 この修正を送る」で届いた文章 (ACAPERA1:...) を score/ に反映する
//   node tools/apply-edit.js 修正.txt      … ファイルから
//   pbpaste | node tools/apply-edit.js     … コピーした文章から
// 複数の修正が1つの文章に入っていても、順番に全部反映する
const fs = require('fs');
const { applyScoreEdit, applyNotesEdit, decodeEditText } = require('../score-edit');

(async () => {
  const text = process.argv[2] ? fs.readFileSync(process.argv[2], 'utf8') : fs.readFileSync(0, 'utf8');
  const codes = text.match(/ACAPERA1:[A-Za-z0-9+/=]+/g) || [];
  if (!codes.length) { console.error('修正の文字 (ACAPERA1:...) が見つかりませんでした'); process.exit(1); }
  let changed = 0;
  for (const c of codes) {
    const o = decodeEditText(c);
    if (!o) { console.error('読めない修正がありました'); process.exitCode = 1; continue; }
    console.log(`■ ${o.song}`);
    const upd = applyScoreEdit({ song: o.song, anchors: o.anchors, systems: o.systems });
    if (upd.length) console.log(`  タイミング・小節線 → ${upd.join(', ')}`);
    if (o.notes || o.audioOrig) {
      const r = await applyNotesEdit(o.song, o.notes || {}, o.audioOrig);
      if (r.measures) console.log(`  音符 ${r.measures}小節 → 楽譜を描き直しました (${r.updated.join(', ')})`);
      if (r.audioModes) console.log(`  音源の設定 ${r.audioModes}小節 (元の録音 / 楽譜どおり)`);
      if (r.measures || r.audioModes) console.log((await r.audio) ? '  練習音源を作り直しました' : '  練習音源の作り直しに失敗しました');
      changed += r.measures + (r.audioModes || 0);
    }
    changed += upd.length;
  }
  console.log(changed ? '反映しました' : '変更はありませんでした (もう反映済み)');
})().catch(e => { console.error(e.message || e); process.exit(1); });
