import io, sys, re

PATH = "/home/dev/novel-rag/app/api/routes/system.py"
src = io.open(PATH, encoding="utf-8").read()

OLD = '''                "from books b order by b.id"
            )
        ).all()

    books: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for row in rows:
        item = dict(row._mapping)
        total = item.get("job_total") or 0
        done = item.get("job_done") or 0
        item["percent"] = round(min(100.0, done * 100.0 / total), 1) if total else None
'''

NEW = '''                "from books b order by b.id"
            )
        ).all()
        # annotate / embed 这些阶段不往 index_jobs.done_items 写字：annotate_book()
        # 没接进度回调，done_items 永远是 0，只靠 job_done 页面就永远卡在 0%。
        # 真进度只能从 scenes 的状态列反推：annotated + failed_permanent = 已处理，
        # reference_status='selected' = 应处理总数。
        scene_rows = connection.execute(
            text(
                "select book_id, "
                "count(*) filter (where reference_status = 'selected') as sel, "
                "count(*) filter (where annotate_status = 'annotated') as ann_done, "
                "count(*) filter (where annotate_status = 'failed_permanent') as ann_fail, "
                "count(*) filter (where annotate_status = 'running') as ann_running, "
                "count(*) filter (where annotate_status = 'pending') as ann_pending, "
                "count(*) filter (where index_status = 'indexed') as idx_done, "
                "count(*) as total_scenes "
                "from scenes group by book_id"
            )
        ).all()

    scene_stats = {int(r._mapping["book_id"]): dict(r._mapping) for r in scene_rows}

    books: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for row in rows:
        item = dict(row._mapping)
        total = item.get("job_total") or 0
        done = item.get("job_done") or 0
        ss = scene_stats.get(int(item["id"])) or {}
        sel = int(ss.get("sel") or 0)
        stage = str(item.get("job_stage") or "")
        # 按阶段把 done/total 换成 scenes 里的真实计数
        if stage == "annotate" and sel:
            total = sel
            done = int(ss.get("ann_done") or 0) + int(ss.get("ann_fail") or 0)
        elif stage in {"embed", "store", "sync"} and sel:
            total = sel
            done = int(ss.get("idx_done") or 0)
        item["job_done"], item["job_total"] = done, total
        item["percent"] = round(min(100.0, done * 100.0 / total), 1) if total else None
        # 每本书每个阶段的开关式进度，页面按书显示
        item["stages"] = {
            "select": {"done": sel, "total": int(ss.get("total_scenes") or 0)},
            "annotate": {
                "done": int(ss.get("ann_done") or 0) + int(ss.get("ann_fail") or 0),
                "total": sel,
                "failed": int(ss.get("ann_fail") or 0),
                "running": int(ss.get("ann_running") or 0),
                "pending": int(ss.get("ann_pending") or 0),
            },
            "embed": {"done": int(ss.get("idx_done") or 0), "total": sel},
        }
'''

if OLD not in src:
    print("FAIL: OLD block not found")
    sys.exit(1)

src = src.replace(OLD, NEW, 1)

# current 里也带上 stages，页面顶部大字进度条用同一份真数据
OLD2 = '''                "elapsed_seconds": item.get("job_elapsed_seconds"),
                "heartbeat_ago": item.get("job_heartbeat_ago"),
                "note": item.get("pipeline_note"),
            }'''
NEW2 = '''                "elapsed_seconds": item.get("job_elapsed_seconds"),
                "heartbeat_ago": item.get("job_heartbeat_ago"),
                "note": item.get("pipeline_note"),
                "stages": item.get("stages"),
            }'''

if OLD2 not in src:
    print("FAIL: OLD2 not found")
    sys.exit(1)
src = src.replace(OLD2, NEW2, 1)

io.open(PATH, "w", encoding="utf-8").write(src)
print("OK patched", PATH)
