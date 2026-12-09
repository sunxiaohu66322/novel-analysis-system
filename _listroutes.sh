#!/bin/bash
cd /home/dev/novel-rag/app/api/routes || exit 1
echo "=== 所有路由 ==="
grep -hn "@router\." *.py | sed 's/^[[:space:]]*//' | sort | uniq
echo ""
echo "=== 文件清单 ==="
ls -1 *.py
