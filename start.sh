#!/bin/bash
# AcaPera を起動して、cloudflared で外部公開URLを発行する
cd "$(dirname "$0")"
PORT=${PORT:-3000}

# 起動中は Mac を自動スリープさせない (caffeinate 経由で自分を再実行)
if [ -z "$ACAPERA_CAFFEINATED" ] && command -v caffeinate >/dev/null; then
  ACAPERA_CAFFEINATED=1 exec caffeinate -i -s "$0" "$@"
fi

if ! command -v cloudflared >/dev/null; then
  echo "cloudflared が見つかりません: brew install cloudflared"
  exit 1
fi

# 前回のサーバーが残っていたら止める
lsof -ti tcp:$PORT | xargs kill 2>/dev/null; sleep 0.5
PORT=$PORT node server.js &
NODE_PID=$!
CF_PID=""
cleanup() { kill $NODE_PID $CF_PID 2>/dev/null; exit; }
trap cleanup INT TERM EXIT

sleep 1
LOG=$(mktemp)
while true; do
  echo
  echo "外部公開URLを取得中... (数秒かかります)"
  : > "$LOG"
  cloudflared tunnel --url "http://localhost:$PORT" > "$LOG" 2>&1 &
  CF_PID=$!
  URL=""
  for i in $(seq 1 30); do
    sleep 1
    URL=$(grep -o 'https://[a-z0-9-]*\.trycloudflare\.com' "$LOG" | head -1)
    [ -n "$URL" ] && break
    grep -q "failed" "$LOG" && break
  done
  if [ -z "$URL" ]; then
    echo "トンネル作成に失敗。5秒後に再試行します..."
    kill $CF_PID 2>/dev/null; sleep 5; continue
  fi
  # 実際に外から届くか確認 (DNS 反映に少し時間がかかる)
  OK=""
  for i in $(seq 1 40); do
    if curl -s -o /dev/null --max-time 5 "$URL/api/files"; then OK=1; break; fi
    sleep 2
  done
  if [ -z "$OK" ]; then
    echo "発行されたURL ($URL) に接続できません。作り直します..."
    kill $CF_PID 2>/dev/null; sleep 3; continue
  fi
  echo
  echo "=================================================="
  echo "  参加用URL:  $URL"
  echo "  (このURLをみんなに送ってください。QRコードはページ内にあります)"
  echo "  PC:         http://localhost:$PORT"
  echo "=================================================="
  echo
  echo "$URL" | pbcopy 2>/dev/null && echo "URLをクリップボードにコピーしました。終了は Ctrl+C"
  wait $CF_PID
  echo "トンネルが切れました。作り直します..."
done
