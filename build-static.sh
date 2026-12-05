#!/bin/bash
# 「ひとりで練習」だけが動く静的版を docs/ に生成する (GitHub Pages 用)
set -e
cd "$(dirname "$0")"
rm -rf docs
mkdir -p docs
# サーバーなしモードのフラグを埋め込む
sed 's|<!--STATIC_FLAG-->|<script>window.ACAPERA_STATIC = true;</script>|' public/index.html > docs/index.html
cp public/sw.js docs/sw.js
# 曲一覧 (server.js の listSongs と同じ規則)
node -e '
const fs = require("fs"), path = require("path");
const EXT = new Set([".mp3",".m4a",".wav",".ogg",".aac",".flac"]);
const songs = {};
for (const ent of fs.readdirSync("audio", { withFileTypes: true })) {
  if (ent.name.startsWith(".")) continue;
  if (ent.isDirectory()) {
    const files = fs.readdirSync(path.join("audio", ent.name)).filter(f => !f.startsWith(".") && EXT.has(path.extname(f).toLowerCase())).sort((a,b)=>a.localeCompare(b,"ja"));
    if (files.length) songs[ent.name] = files;
  } else if (EXT.has(path.extname(ent.name).toLowerCase())) (songs["その他"] ||= []).push(ent.name);
}
fs.writeFileSync("docs/files.json", JSON.stringify(songs));
console.log(Object.entries(songs).map(([s,f])=>`${s}: ${f.length}曲`).join(", "));
'
# 各音源の長さ (秒)。再生前でもシークバーが使えるように
python3 - <<'PY'
import json, os, subprocess, re
out = {}
for song in sorted(os.listdir('audio')):
    d = os.path.join('audio', song)
    if not os.path.isdir(d): continue
    for f in sorted(os.listdir(d)):
        if f.startswith('.'): continue
        info = subprocess.run(['afinfo', os.path.join(d, f)], capture_output=True, text=True).stdout
        m = re.search(r'estimated duration: ([0-9.]+)', info)
        if m: out[song + '/' + f] = round(float(m.group(1)), 3)
for dst in ('public/durations.json', 'docs/durations.json'):
    json.dump(out, open(dst, 'w'), ensure_ascii=False)
print(len(out), 'durations')
PY
# 音源 (audio/ 直下のファイルは その他/ に)
mkdir -p docs/audio
for d in audio/*/; do [ -d "$d" ] && cp -R "${d%/}" docs/audio/; done
for f in audio/*.*; do [ -f "$f" ] && mkdir -p "docs/audio/その他" && cp "$f" "docs/audio/その他/"; done
# 楽譜 (score/<曲名>/score.json + pages/*.jpg)
[ -d score ] && cp -R score docs/score
touch docs/.nojekyll
echo "docs/ を生成しました ($(du -sh docs | cut -f1))"
