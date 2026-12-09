#!/bin/bash
cd /home/dev/novel-rag || exit 1
python3 _patch1.py
python3 - <<'EOF'
import ast, io
p="/home/dev/novel-rag/app/api/routes/system.py"
ast.parse(io.open(p,encoding="utf-8").read())
print("语法 OK")
EOF
