#!/bin/bash
echo "=== 容器内 python 依赖 ==="
docker exec novel-rag-app-1 python -c "import psycopg; print('psycopg OK', psycopg.__version__)" 2>&1
docker exec novel-rag-app-1 python -c "import psycopg2; print('psycopg2 OK')" 2>&1
echo ""
echo "=== 容器内 DB 连接参数 ==="
docker exec novel-rag-app-1 env | grep -iE 'DATABASE|POSTGRES|PG' | sort
echo ""
echo "=== 宿主机 python3 psycopg ==="
python3 -c "import psycopg; print('host psycopg OK')" 2>&1
python3 -c "import psycopg2; print('host psycopg2 OK')" 2>&1
echo ""
echo "=== postgres 容器 IP ==="
docker inspect novel-rag-postgres-1 --format '{{range .NetworkSettings.Networks}}{{.IPAddress}} {{end}}'
