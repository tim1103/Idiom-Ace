#!/usr/bin/env bash
# 词林奇才 · 对战 —— 一键启动（后台运行；加 --foreground 前台调试）
# 用法：PORT=8792 BASE_PATH=/battle/ ./start.sh
set -euo pipefail
cd "$(dirname "$0")"

ulimit -n 65535 2>/dev/null || true
export PYTHONUNBUFFERED=1
export HOST="${HOST:-0.0.0.0}"
export PORT="${PORT:-8792}"
export BASE_PATH="${BASE_PATH:-/battle/}"
WORKERS="${WORKERS:-1}"
if [ "$WORKERS" != "1" ]; then
  echo "WARN: live rooms are in process memory, forcing WORKERS=1" >&2
  WORKERS=1
fi

if [ -d .packages ]; then
  export PYTHONPATH="$PWD/.packages:${PYTHONPATH:-}"
fi

if ! python3 -c "import flask, flask_socketio, gevent, gunicorn" >/dev/null 2>&1; then
  echo "依赖未安装：请先运行 ./deploy.sh（不需要 venv）" >&2
  exit 1
fi

if [ "${1:-}" = "--foreground" ]; then
  exec python3 -m gunicorn -k gevent -w "$WORKERS" \
    -b "${HOST}:${PORT}" --timeout 0 --graceful-timeout 30 \
    --log-level info --error-logfile - wsgi:application
fi

mkdir -p logs
if [ -f .gunicorn.pid ] && kill -0 "$(cat .gunicorn.pid)" 2>/dev/null; then
  echo "已经在运行（PID $(cat .gunicorn.pid)）。停止请用 ./stop.sh"
  exit 0
fi
nohup python3 -m gunicorn -k gevent -w "$WORKERS" \
  -b "${HOST}:${PORT}" --timeout 0 --graceful-timeout 30 \
  --log-level info wsgi:application >> logs/server.log 2>&1 &
echo $! > .gunicorn.pid
echo "已启动：http://${HOST}:${PORT}${BASE_PATH}（PID $(cat .gunicorn.pid)）"
echo "停止：./stop.sh；前台调试：./start.sh --foreground"
