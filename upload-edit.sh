#!/bin/bash
# GitHub 版で直した楽譜を、みんなの楽譜 (GitHub Pages) にアップロードする
#   1. 届いた「AcaPera…の楽譜の修正です」のメッセージをコピーする
#   2. ./upload-edit.sh を実行 (ファイルに保存した場合は ./upload-edit.sh 修正.txt)
# 修正を score/ に反映 → docs/ を作り直す → GitHub に push。数分後に GitHub 版に出る
set -e
cd "$(dirname "$0")"
if [ -n "$1" ]; then node tools/apply-edit.js "$1"; else pbpaste | node tools/apply-edit.js; fi
if git diff --quiet -- score audio && [ -z "$(git status --porcelain -- score audio)" ]; then echo "GitHub に上げる変更はありません"; exit 0; fi
./build-static.sh
git add score audio docs
git -c user.name="Genki-Sekita" -c user.email="Genki-Sekita@users.noreply.github.com" commit -q -m "Score edits from the app"
git push -q
echo "GitHub に上げました。数分で GitHub 版に反映されます"
