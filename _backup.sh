#!/bin/bash
set -e
cd /home/dev/novel-rag/app/api/routes
STAMP=$(date +%Y%m%d-%H%M%S)
cp system.py "system.py.bak-progress-$STAMP"
echo "已备份: system.py.bak-progress-$STAMP"
ls -la system.py.bak-progress-* | tail -2
