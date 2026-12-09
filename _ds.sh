#!/bin/bash
echo "=== book_distillations 结构 ==="
docker exec novel-rag-postgres-1 psql -U rag -d novel_rag -c "\d book_distillations"
echo ""
echo "=== 数据 ==="
docker exec novel-rag-postgres-1 psql -U rag -d novel_rag -c "select id,book_id,status,stage,progress_current,progress_total from book_distillations order by id desc limit 5;" 2>&1 | head -12
