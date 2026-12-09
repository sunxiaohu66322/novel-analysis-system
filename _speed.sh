#!/bin/bash
echo "=== 从 run_logs 算 annotate 真实单条耗时 ==="
docker exec novel-rag-postgres-1 psql -U rag -d novel_rag -c "
select to_char(created_at,'HH24:MI:SS') t,
       round(extract(epoch from (created_at - lag(created_at) over (order by id)))::numeric,1) as 距上条秒
from run_logs where book_id=7 and stage='annotate' and message like '模型返回成功%'
order by id desc limit 12;"
echo ""
echo "=== annotate 阶段已跑多久 ==="
docker exec novel-rag-postgres-1 psql -U rag -d novel_rag -c "
select to_char(started_at,'HH24:MI:SS') 开始,
       round(extract(epoch from (now()-started_at))/60,1) as 已跑分钟,
       (select count(*) from run_logs where book_id=7 and stage='annotate' and message like '模型返回成功%') as 已完成条数
from index_jobs where id=496;"
echo ""
echo "=== 场景总数 / 待标注 ==="
docker exec novel-rag-postgres-1 psql -U rag -d novel_rag -c "
select annotate_status, count(*) from scenes where book_id=7 group by annotate_status order by 2 desc;"
