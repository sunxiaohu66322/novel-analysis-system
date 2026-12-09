#!/bin/bash
echo "=== llm_concurrency / 相关配置 ==="
docker exec novel-rag-app-1 env | grep -iE 'concurrency|llm|worker|batch' | sort
echo ""
echo "=== config.py 里的默认值 ==="
grep -nE 'llm_concurrency|llm_max|distill_concurrency' /home/dev/novel-rag/app/config.py
echo ""
echo "=== annotate_scene 单条调用参数 ==="
grep -n 'def annotate_scene' -A 30 /home/dev/novel-rag/app/services/annotator.py | head -40
