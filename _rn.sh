#!/bin/bash
cd /home/dev/novel-rag || exit 1
python3 _fixnote.py || exit 1
cp -f progress_service.py dashboard/progress_service.py
# 重启容器内采集服务
docker exec novel-rag-app-1 bash -c 'for p in /proc/[0-9]*; do if grep -qa progress_service "$p/cmdline" 2>/dev/null; then kill -9 "${p#/proc/}" 2>/dev/null; fi; done'
sleep 1
docker exec -d -e RAG_DSN="host=postgres port=5432 dbname=novel_rag user=rag password=Rag!2026#Strong" \
  novel-rag-app-1 bash -c "cd /app/dashboard && nohup python progress_service.py > /tmp/progress.log 2>&1"
sleep 5
echo "--- 容器日志 ---"
docker exec novel-rag-app-1 cat /tmp/progress.log 2>&1 | head -10
echo "--- 通过代理看 book7 note ---"
curl -s --max-time 15 http://127.0.0.1:8010/live | python3 -c "
import json,sys
d=json.load(sys.stdin)
for b in d['books']:
    if b['id']==7:
        print('note     :', b['note'])
        print('note_raw :', b['note_raw'])
        print('stale    :', b['note_stale'])
        print('percent  :', b['percent'], 'ETA', b['eta_seconds'])
"
