# -*- coding: utf-8 -*-
"""给编排器加「失败自愈」：把瞬时错误造成的 failed_permanent 复活。

为什么必须有
────────────────────────────────────────────────────────────────
实测 book 7 的 21 条 failed_permanent 全是瞬时错误：
  · 14 条 LLM response validation failed（模型输出越界）
  ·  7 条 LLM request failed: Connection refused（切档重启 Strata 时断连）
这些跟"这段文本本身标不了"完全不是一回事 —— 模型下次跑就过了。
但现在它们被钉成永久失败，重试 3 次后整本书 status=failed，
全自动流程就此停摆，得人来手工修。切一次档留一批，越积越多。

修法
────────────────────────────────────────────────────────────────
只复活「错因可识别为瞬时」的那批：
  Connection refused / timeout / validation failed / invalid *  / rate limit / 5xx
不动真正的硬错误（文本为空、章节缺失之类）。

安全闸门（三个都过才动手）：
  1. 书的 status 是 failed 或 ready（不在索引中途，避免和 annotator 抢）
  2. 当前没有任何 LLM 任务在跑（不然复活了也是排队空转）
  3. 同一本书 30 分钟内最多复活一次（防抖动死循环）

用法：
    python3 heal_failed.py --dry      # 只看会复活多少
    python3 heal_failed.py            # 真做
    （编排器每一轮会自动调一次，带上面三道闸门）
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

PG = ["docker", "exec", "novel-rag-postgres-1", "psql", "-U", "rag", "-d", "novel_rag", "-tAc"]
HEAL_STATE = Path(r"D:\DSH_Cache\logs\auto-orchestrator.heal.json")
COOLDOWN = 1800          # 同一本书 30 分钟内只复活一次

# 可识别为瞬时的错误特征（小写包含匹配）
TRANSIENT = (
    "connection refused", "connection reset", "timed out", "timeout",
    "llm response validation failed", "llm request failed",
    "validation error for", "invalid ", "rate limit", "429", "502",
    "503", "504", "temporarily", "overloaded", "eof occurred",
)


def psql(sql: str) -> list[str]:
    r = subprocess.run(PG + [sql], capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip()[:200])
    return [ln for ln in r.stdout.splitlines() if ln.strip()]


def load_heal() -> dict:
    try:
        return json.loads(HEAL_STATE.read_text(encoding="utf-8"))
    except Exception:                                       # noqa: BLE001
        return {}


def save_heal(st: dict) -> None:
    try:
        HEAL_STATE.parent.mkdir(parents=True, exist_ok=True)
        HEAL_STATE.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass


def is_transient(err: str) -> bool:
    low = (err or "").lower()
    return any(t in low for t in TRANSIENT)


def find_healable() -> list[dict]:
    """找出「失败原因全是瞬时错误」的书。"""
    rows = psql(
        "select b.id, b.title, b.status, "
        "count(s.id) as total_failed, "
        "count(s.id) filter (where coalesce(s.error_message,'') <> '') as with_err, "
        "string_agg(distinct left(coalesce(s.error_message,''), 70), ' | ') as errs "
        "from books b join scenes s on s.book_id = b.id "
        "where s.annotate_status = 'failed_permanent' "
        "and b.status in ('failed','ready') "
        "group by b.id, b.title, b.status"
    )
    out: list[dict] = []
    for ln in rows:
        parts = ln.split("|")
        if len(parts) < 5:
            continue
        bid, title, status, nfail, nerr, errs = (p.strip() for p in parts[:6])
        err_list = [e.strip() for e in errs.split("|") if e.strip()]
        # 全部错因都可判为瞬时 → 可救
        if err_list and all(any(t in e.lower() for t in TRANSIENT) for e in err_list):
            out.append({"id": int(bid), "title": title, "status": status,
                        "failed": int(nfail), "errs": err_list[:3]})
    return out


def heal_book(book_id: int, dry: bool = False) -> int:
    """把该书 failed_permanent 的场景重置为 pending，书退回 pending。"""
    if dry:
        n = psql(f"select count(*) from scenes where book_id={book_id} "
                 f"and annotate_status='failed_permanent'")[0]
        return int(n)
    psql(f"update scenes set annotate_status='pending', error_message=NULL "
         f"where book_id={book_id} and annotate_status='failed_permanent'")
    psql(f"update books set status='pending', error_message=NULL, "
         f"pipeline_note='自动复活：瞬时错误导致的重试', "
         f"pipeline_updated_at=now() where id={book_id}")
    n = psql(f"select count(*) from scenes where book_id={book_id} "
             f"and annotate_status='pending'")[0]
    return int(n)


def main() -> int:
    dry = "--dry" in sys.argv
    cands = find_healable()
    if not cands:
        print("没有可复活的书")
        return 0
    st = load_heal()
    now = time.time()
    done = 0
    for c in cands:
        last = float(st.get(str(c["id"]), 0) or 0)
        if now - last < COOLDOWN:
            print(f"#{c['id']} 冷却中（{int((COOLDOWN - (now - last)) / 60)} 分钟后再看）")
            continue
        print(f"#{c['id']} {c['title'][:30]} 永久失败 {c['failed']} 条，"
              f"错因：{c['errs'][0][:60] if c['errs'] else '-'}")
        if not dry:
            st[str(c["id"])] = now
            save_heal(st)
            left = heal_book(c["id"])
            print(f"    已复活 → 现在 pending {left} 条，书退回 pending")
        done += 1
    print(f"{'将' if dry else '已'}处理 {done} 本")
    return 0


if __name__ == "__main__":
    sys.exit(main())
