#!/usr/bin/env bash
set -e
cd /home/dev/novel-rag
docker compose up -d --no-deps app >/dev/null
sleep 4
C=novel-rag-app-1
docker cp app/. $C:/app/app/
docker cp dashboard/. $C:/app/dashboard/
docker cp migrations/. $C:/app/migrations/
docker cp scripts/. $C:/app/scripts/ 2>/dev/null || true
docker restart $C >/dev/null
sleep 10
docker logs --tail 5 $C
