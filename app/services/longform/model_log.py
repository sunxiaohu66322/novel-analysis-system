"""模型运行日志：把每一次真实调用记成一行 JSON，供「模型诊断」页与页头状态用。

为什么单独记：
    之前模型是好的，却表现为"挂了"——实际是节点重启后在等一个不存在的端点（8080）。
    接口探活只能说明"某个进程在"，看不出"这一次调用到底发往哪、多久、返回什么"。
    这里记 in-flight / 端点 / 耗时 / finish_reason / 内容长度 / 错误，一眼能定位。

日志文件：<data_converted_dir>/model-log/YYYY-MM-DD.jsonl（按天滚动），只保留最近 7 天。
"""

from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

_LOCK = threading.Lock()
_MAX_BYTES = 2 * 1024 * 1024  # 单文件上限，超了只保留尾部


def _log_dir(converted_dir: str | Path) -> Path:
    path = Path(converted_dir) / "model-log"
    path.mkdir(parents=True, exist_ok=True)
    return path


def record(converted_dir: str | Path, event: dict[str, Any]) -> None:
    """追加一行。任何异常都不能影响主流程。"""

    try:
        now = datetime.now(timezone.utc)
        path = _log_dir(converted_dir) / f"{now:%Y-%m-%d}.jsonl"
        line = json.dumps({"ts": now.isoformat(), **event}, ensure_ascii=False, default=str)[:4000]
        with _LOCK:
            with path.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
            if path.stat().st_size > _MAX_BYTES:
                keep = path.read_text(encoding="utf-8").splitlines()[-500:]
                path.write_text("\n".join(keep) + "\n", encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def prune(converted_dir: str | Path, days: int = 7) -> None:
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    for path in _log_dir(converted_dir).glob("*.jsonl"):
        try:
            stamp = datetime.strptime(path.stem, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        if stamp < cutoff:
            path.unlink(missing_ok=True)


def tail(converted_dir: str | Path, *, limit: int = 60) -> list[dict[str, Any]]:
    """最近 N 条（含 in-flight 的标记，前端可自己算是否卡住）。"""

    files = sorted(_log_dir(converted_dir).glob("*.jsonl"), reverse=True)
    out: list[dict[str, Any]] = []
    for path in files:
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in reversed(lines):
            if len(out) >= limit:
                break
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        if len(out) >= limit:
            break
    out.reverse()
    return out


def summarize(entries: list[dict[str, Any]]) -> dict[str, Any]:
    """给页头的一句话状态：最近成功、最近失败、当前是否有调用在进行。"""

    ok = [e for e in entries if e.get("phase") == "done" and e.get("ok")]
    bad = [e for e in entries if e.get("phase") == "error"]
    pending = [e for e in entries if e.get("phase") == "start"]
    last_ok = ok[-1] if ok else None
    last_bad = bad[-1] if bad else None
    in_flight = None
    if pending:
        started = pending[-1].get("ts", "")
        in_flight = {"since": started, "endpoint": pending[-1].get("endpoint"),
                     "kind": pending[-1].get("kind")}
    state = "idle"
    if in_flight:
        state = "busy"
    elif bad and (not last_ok or str(bad[-1].get("ts")) > str(last_ok.get("ts"))):
        state = "error"
    elif last_ok:
        state = "ok"
    return {
        "state": state,
        "lastOk": last_ok,
        "lastError": last_bad,
        "inFlight": in_flight,
        "counts": {"ok": len(ok), "error": len(bad), "start": len(pending)},
    }


def slowest(entries: list[dict[str, Any]], *, limit: int = 5) -> list[dict[str, Any]]:
    done = [e for e in entries if e.get("phase") == "done" and e.get("elapsed_ms")]
    done.sort(key=lambda e: -(e.get("elapsed_ms") or 0))
    return done[:limit]


def stamp() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
