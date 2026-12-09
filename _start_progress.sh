#!/bin/bash
# 起进度服务：优先在 app 容器内跑（psycopg 已装），不必另装依赖
set -e
cd /home/dev/novel-rag

# 先看容器里有没有 psycopg
if docker exec novel-rag-app-1 python -c "import psycopg" 2>/dev/null; then
  echo "容器内有 psycopg"
else
  echo "容器内无 psycopg，尝试 psycopg2"
  docker exec novel-rag-app-1 python -c "import psycopg2" 2>/dev/null && echo "有 psycopg2" || echo "都没有"
fi

echo "--- 停掉旧的 8010 ---"
docker exec novel-rag-app-1 bash -c "pkill -f progress_service.py" 2>/dev/null || true

echo "--- 启动 ---"
docker exec -d novel-rag-app-1 bash -c "cd /app && nohup python /app/../progress_service.py > /tmp/progress.log 2>&1"
sleep 3
echo "--- 日志 ---"
docker exec novel-rag-app-1 bash -c "cat /tmp/progress.log" 2>&1 | head -20
