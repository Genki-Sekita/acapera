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
    if (o.notes) {
      const r = await applyNotesEdit(o.song, o.notes);
      if (r.measures) console.log(`  音符 ${r.measures}小節 → 楽譜を描き直しました (${r.updated.join(', ')})`);
      if (r.measures) console.log((await r.audio) ? '  練習音源: 直した小節を合成音に差し替えました' : '  練習音源の差し替えに失敗しました');
      changed += r.measures;
    }
    changed += upd.length;
  }
  console.log(changed ? '反映しました' : '変更はありませんでした (もう反映済み)');
})().catch(e => { console.error(e.message || e); process.exit(1); });
