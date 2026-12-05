#!/bin/bash
# AcaPera サーバー (localhost:3000) を trycloudflare の公開URLで出す。混雑(429)で失敗したら自動で再試行。
while true; do
  cloudflared tunnel --url http://localhost:3000
  echo "接続できませんでした。30秒後にもう一度試します…"
  sleep 30
done
