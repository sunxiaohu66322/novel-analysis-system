#!/bin/bash
# 在 app 容器里后台跑进度服务（不重启容器，不影响正在跑的任务）
cd /home/dev/novel-rag || exit 1
cp -f progress_service.py dashboard/progress_service.py

echo "--- 确认容器内可见 ---"
docker exec novel-rag-app-1 ls -la /app/dashboard/progress_service.py 2>&1 | head -2

echo "--- 停旧 ---"
docker exec novel-rag-app-1 bash -c 'for p in /proc/[0-9]*; do if grep -qa progress_service "$p/cmdline" 2>/dev/null; then kill -9 "${p#/proc/}" 2>/dev/null && echo "killed ${p#/proc/}"; fi; done' 2>&1
sleep 1

echo "--- 启动 ---"
docker exec -d -e RAG_DSN="host=postgres port=5432 dbname=novel_rag user=rag password=Rag!2026#Strong" \
  novel-rag-app-1 bash -c "cd /app/dashboard && nohup python progress_service.py > /tmp/progress.log 2>&1"
sleep 5

echo "--- 日志 ---"
docker exec novel-rag-app-1 cat /tmp/progress.log 2>&1 | head -25

echo "--- 探活 ---"
docker exec novel-rag-app-1 python -c "
import urllib.request,json
d=json.load(urllib.request.urlopen('http://127.0.0.1:8010/live',timeout=15))
print('books',len(d['books']),'longform',len(d['longform']),'distill',len(d['distill']))
for b in d['books']:
    st=b['stages']
    print(' #%s %s | stage=%s %s%% ETA=%ss | ann %s/%s | idx %s/%s' % (
      b['id'], b['title'][:20], b['stage'], b['percent'], b['eta_seconds'],
      st['annotate']['done'], st['annotate']['total'],
      st['embed']['done'], st['embed']['total']))
" 2>&1
