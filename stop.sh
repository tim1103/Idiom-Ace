#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
if [ -f .gunicorn.pid ]; then
  PID="$(cat .gunicorn.pid)"
  if kill -0 "$PID" 2>/dev/null; then
    kill "$PID"
    echo "已停止（PID $PID）"
  else
    echo "进程不存在（PID $PID）"
  fi
  rm -f .gunicorn.pid
else
  echo "没有后台 PID；如果是 ./start.sh --foreground 启动的，请 Ctrl+C。"
fi
