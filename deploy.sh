#!/usr/bin/env bash
# 词林奇才 · 对战 —— 一键部署（安装依赖到当前用户 Python，不使用 venv）
set -u
cd "$(dirname "$0")"

echo "词林奇才 · 对战 一键部署"
echo "========================"

if ! command -v python3 >/dev/null 2>&1; then
  echo "未找到 python3。请先安装 Python 3.10+（Ubuntu/Debian: sudo apt install python3 python3-pip）" >&2
  exit 1
fi
if ! python3 - <<'PY'
import sys
raise SystemExit(0 if sys.version_info >= (3, 10) else 1)
PY
then
  echo "需要 Python 3.10+，当前：$(python3 -V 2>&1)" >&2
  exit 1
fi
if ! python3 -m pip --version >/dev/null 2>&1; then
  echo "未找到 pip。Ubuntu/Debian 可执行：sudo apt install python3-pip" >&2
  exit 1
fi

if python3 -c "import flask, flask_socketio, gevent, gunicorn" >/dev/null 2>&1; then
  echo "依赖已安装，跳过。"
else
  echo "安装依赖到当前用户的 Python（不使用 venv）..."
  if python3 -m pip install --user -r requirements.txt; then
    echo "依赖安装完成。"
  elif python3 -m pip install --break-system-packages --user -r requirements.txt; then
    echo "依赖安装完成（系统 Python 允许用户包）。"
  elif python3 -m pip install --target .packages -r requirements.txt; then
    echo "依赖安装到 .packages（start.sh 会自动加入 PYTHONPATH）。"
  else
    echo "依赖安装失败。请检查网络/pip，或安装 python3-pip 后重试。" >&2
    exit 1
  fi
fi

if ! python3 -c "import flask, flask_socketio, gevent, gunicorn" >/dev/null 2>&1; then
  echo "依赖仍未就绪，请把上面的错误信息发给老师/技术支持。" >&2
  exit 1
fi

mkdir -p data logs
echo "完成。启动：./start.sh（后台）；停止：./stop.sh；前台调试：./start.sh --foreground"
echo "访问：http://<本机IP>:${PORT:-8792}${BASE_PATH:-/battle/}"
