#!/bin/bash
echo "=== book7 index_jobs ==="
docker exec novel-rag-postgres-1 psql -U rag -d novel_rag -c "select id,stage,status,done_items,total_items,started_at,heartbeat_at,left(error,80) from index_jobs where book_id=7 order by id desc limit 4;"
echo ""
echo "=== 最近 run_logs (book 7) ==="
docker exec novel-rag-postgres-1 psql -U rag -d novel_rag -c "select to_char(created_at,'HH24:MI:SS') t,level,stage,left(message,100) msg from run_logs where book_id=7 order by id desc limit 14;"
echo ""
echo "=== longform run 9 进度 ==="
docker exec novel-rag-postgres-1 psql -U rag -d novel_rag -c "select id,status,stage,total_batches,completed_batches,failed_batches,to_char(updated_at,'HH24:MI:SS') upd from longform_runs where id=9;"
