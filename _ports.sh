#!/bin/bash
echo "=== 已发布端口 ==="
docker port novel-rag-app-1
echo "--- postgres ---"
docker port novel-rag-postgres-1
echo ""
echo "=== WSL 端口监听 ==="
ss -tlnp 2>/dev/null | grep -E ':(8000|8010|5432)' || echo "none"
echo ""
echo "=== WSL 能连到 postgres 吗 ==="
timeout 5 bash -c 'cat < /dev/null > /dev/tcp/172.19.0.4/5432' && echo "172.19.0.4:5432 可连" || echo "不可连"
echo ""
echo "=== pip 可用性 ==="
python3 -m pip --version 2>&1 | head -2
