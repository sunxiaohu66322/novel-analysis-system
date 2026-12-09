#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""修 progress_service.py：把陈旧的 pipeline_note 换成实时状态。"""
import io, sys

P = "/home/dev/novel-rag/progress_service.py"
src = io.open(P, encoding="utf-8").read()

OLD = '''    books = []
    for r in rows:
        sel = int(r["scenes_selected"] or 0)'''
NEW = '''    books = []
    STALE_WORDS = ("未就绪", "挂起", "等待", "排队")
    for r in rows:
        sel = int(r["scenes_selected"] or 0)'''
if OLD not in src:
    print("FAIL 1"); sys.exit(1)
src = src.replace(OLD, NEW, 1)

OLD = '''        books.append({
            "id": r["id"],
            "title": r["title"],
            "status": r["status"],
            "note": r.get("pipeline_note"),'''
NEW = '''        # pipeline_note 可能是几天前写下的陈旧文案（例如“模型未就绪，挂起等待”），
        # 但任务其实一直在跑。只要当前阶段还在跑，就别让旧文案冒充现状；
        # 陈旧原文保留在 note_raw 里备查。
        note = r.get("pipeline_note")
        note_raw = note
        note_stale = False
        if note and stage and any(w in str(note) for w in STALE_WORDS):
            note_stale = True
            note = "%s 进行中（%s/%s）" % (
                stage, 0 if cur_done is None else cur_done,
                0 if cur_total is None else cur_total)

        books.append({
            "id": r["id"],
            "title": r["title"],
            "status": r["status"],
            "note": note,
            "note_raw": note_raw,
            "note_stale": note_stale,'''
if OLD not in src:
    print("FAIL 2"); sys.exit(1)
src = src.replace(OLD, NEW, 1)

io.open(P, "w", encoding="utf-8").write(src)
print("OK patched progress_service.py")
