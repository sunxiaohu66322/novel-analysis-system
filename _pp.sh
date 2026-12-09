#!/bin/bash
cd /home/dev/novel-rag/dashboard || exit 1
for f in index.html distill.html longform.html; do
  cp -f "$f" "$f.bak-progress-$(date +%Y%m%d-%H%M%S)"
done
echo "备份完成:"; ls -1 *.bak-progress-* 2>/dev/null | tail -5
echo "--- 跑补丁 ---"
python3 /home/dev/novel-rag/_patch_pages.py
echo "--- 校验 ---"
for f in index.html distill.html longform.html; do
  n=$(grep -c 'live-list\|progress-rows' "$f" 2>/dev/null || echo 0)
  m=$(grep -c 'LIVE_URL' "$f" 2>/dev/null || echo 0)
  echo "$f : 挂载点=$n LIVE_URL=$m"
done
