#!/bin/bash
cd /home/dev/novel-rag || exit 1
# 停旧的代理
for p in /proc/[0-9]*; do
  if grep -qa progress_proxy "$p/cmdline" 2>/dev/null; then kill -9 "${p#/proc/}" 2>/dev/null; fi
done
sleep 1
nohup python3 /home/dev/novel-rag/progress_proxy.py > /tmp/progress_proxy.log 2>&1 &
sleep 3
echo "--- 代理日志 ---"
cat /tmp/progress_proxy.log
echo "--- 探活 ---"
curl -s --max-time 15 http://127.0.0.1:8010/live | head -c 400
echo ""
