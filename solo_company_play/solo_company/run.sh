#!/usr/bin/env bash
# 一键启动 solo_company（端口 8643）。
# 用法：
#   ./run.sh          前台启动（Ctrl-C 停止）
#   ./run.sh stop     停止后台实例
#   ./run.sh restart  重启后台实例
#   ./run.sh logs     查看后台实例日志
set -euo pipefail
cd "$(dirname "$0")"

PORT=8643
LOG=/tmp/solo_company_uvicorn.log

pid() { lsof -ti ":$PORT" 2>/dev/null || true; }

stop() {
  local pids; pids="$(pid)"
  if [ -z "$pids" ]; then
    echo "端口 $PORT 无运行中的实例"
  else
    kill $pids
    echo "已停止: $pids"
  fi
}

case "${1:-run}" in
  stop)    stop ;;
  restart) stop; sleep 1; nohup uv run uvicorn app.main:create_app --factory \
             --host 127.0.0.1 --port "$PORT" > "$LOG" 2>&1 &
           sleep 2; echo "后台启动: http://127.0.0.1:$PORT （日志 ${LOG}）" ;;
  logs)    tail -f "$LOG" ;;
  run)     exec uv run uvicorn app.main:create_app --factory \
             --host 127.0.0.1 --port "$PORT" ;;
  *)       echo "用法: $0 [run|stop|restart|logs]"; exit 1 ;;
esac
