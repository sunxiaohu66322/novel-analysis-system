from __future__ import annotations

import contextvars
import json
import logging
import traceback
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Engine

logger = logging.getLogger(__name__)

"""运行日志（run_logs）。

索引卡住时最需要的不是"再猜一次"，而是能看见：

    哪个阶段、第几项、调了哪个端点、花了多久、报了什么错

`_ctx` 是一个上下文变量，`_run_job` 进入某个阶段时设置它，
模型客户端在每次请求前后读取它，于是每一行日志都能自动带上 book/stage/job。
"""

_ctx: contextvars.ContextVar[dict[str, Any]] = contextvars.ContextVar("run_log_ctx", default={})

_ENGINE: Engine | None = None


def bind_engine(engine: Engine | None) -> None:
    global _ENGINE
    _ENGINE = engine


def set_context(**fields: Any) -> None:
    current = dict(_ctx.get())
    current.update({k: v for k, v in fields.items() if v is not None})
    _ctx.set(current)


def clear_context() -> None:
    _ctx.set({})


def current_context() -> dict[str, Any]:
    return dict(_ctx.get())


def log_event(
    level: str,
    message: str,
    *,
    detail: dict[str, Any] | None = None,
    elapsed_ms: int = 0,
    **extra: Any,
) -> None:
    """写一行日志。任何异常都不允许影响主流程。"""

    ctx = _ctx.get()
    payload = {**(detail or {}), **extra}
    try:
        if _ENGINE is not None:
            with _ENGINE.begin() as connection:
                connection.execute(
                    text(
                        "insert into run_logs (book_id, job_id, stage, level, message, detail, elapsed_ms) "
                        "values (:book_id, :job_id, :stage, :level, :message, cast(:detail as jsonb), :elapsed_ms)"
                    ),
                    {
                        "book_id": ctx.get("book_id"),
                        "job_id": ctx.get("job_id"),
                        "stage": str(ctx.get("stage") or ""),
                        "level": level if level in {"debug", "info", "warn", "error"} else "info",
                        "message": message[:2000],
                        "detail": json.dumps(payload, ensure_ascii=False, default=str)[:20000],
                        "elapsed_ms": int(elapsed_ms or 0),
                    },
                )
    except Exception:  # noqa: BLE001 - 日志失败绝不影响业务
        logger.debug("run_log_write_failed", exc_info=True)

    getattr(logger, "error" if level == "error" else "info")(
        "%s %s", message, payload if payload else "",
    )


def log_exception(message: str, exc: BaseException, **extra: Any) -> None:
    log_event(
        "error",
        message,
        detail={
            "error_type": type(exc).__name__,
            "error": str(exc)[:800],
            "traceback": traceback.format_exc(limit=6)[-1500:],
            **extra,
        },
    )


def list_logs(engine: Engine, *, book_id: int | None = None, level: str | None = None,
              limit: int = 200) -> list[dict[str, Any]]:
    where = ["1 = 1"]
    params: dict[str, Any] = {"limit": max(1, min(limit, 1000))}
    if book_id is not None:
        where.append("book_id = :book_id")
        params["book_id"] = book_id
    if level:
        where.append("level = :level")
        params["level"] = level
    sql = (
        "select id, book_id, job_id, stage, level, message, detail, elapsed_ms, created_at "
        f"from run_logs where {' and '.join(where)} order by id desc limit :limit"
    )
    with engine.connect() as connection:
        rows = connection.execute(text(sql), params).all()
    return [dict(row._mapping) for row in rows]
