#!/bin/bash
echo "=== index_jobs 表结构 ==="
docker exec novel-rag-postgres-1 psql -U rag -d novel_rag -c "\d index_jobs" | head -25
echo ""
echo "=== book7 的 job ==="
docker exec novel-rag-postgres-1 psql -U rag -d novel_rag -c "select id,stage,status,done_items,total_items,to_char(started_at,'HH24:MI:SS') st,to_char(heartbeat_at,'HH24:MI:SS') hb from index_jobs where book_id=7 order by id desc limit 5;"
echo ""
echo "=== 所有在跑的 job ==="
docker exec novel-rag-postgres-1 psql -U rag -d novel_rag -c "select id,book_id,stage,status,done_items,total_items from index_jobs where status in ('running','leased','queued','retrying') order by id desc;"
