#!/bin/bash
# 进度服务保活：容器内跑采集(progress_service.py)，WSL 宿主跑转发(progress_proxy.py)。
# 两者都幂等，可反复执行。被 systemd timer 每 2 分钟调一次。
cd /home/dev/novel-rag || exit 1

# ---------- 1. 容器内采集 ----------
docker exec novel-rag-app-1 python -c "import socket;s=socket.socket();s.settimeout(2);s.connect(('127.0.0.1',8010));s.close()" 2>/dev/null
if [ $? -ne 0 ]; then
  cp -f progress_service.py dashboard/progress_service.py
  docker exec -d -e RAG_DSN="host=postgres port=5432 dbname=novel_rag user=rag password=Rag!2026#Strong" \
    novel-rag-app-1 bash -c "cd /app/dashboard && nohup python progress_service.py > /tmp/progress.log 2>&1"
  echo "$(date '+%F %T') started progress_service in container"
fi

# ---------- 2. WSL 宿主转发 ----------
python3 -c "import socket;s=socket.socket();s.settimeout(2);s.connect(('127.0.0.1',8010));s.close()" 2>/dev/null
if [ $? -ne 0 ]; then
  for p in /proc/[0-9]*; do
    if grep -qa progress_proxy "$p/cmdline" 2>/dev/null; then kill -9 "${p#/proc/}" 2>/dev/null; fi
  done
  nohup python3 /home/dev/novel-rag/progress_proxy.py > /tmp/progress_proxy.log 2>&1 &
  echo "$(date '+%F %T') started progress_proxy on host"
fi
