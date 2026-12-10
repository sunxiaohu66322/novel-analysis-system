"""长篇分析 · 复写器 + 成书装配（后台任务 + 下载）。

路由挂在 /api/v1 下（与 longform_outline.py 并列，不修改那个文件）：
    POST /longform/runs/{run_id}/rewrite?chapters=1,2   逐章复写（后台线程）
    GET  /longform/runs/{run_id}/rewrite                复写进度
    GET  /longform/runs/{run_id}/rewrite/{chapter}.md   单章正文
    POST /longform/runs/{run_id}/assemble               成书装配（同步，不调模型）
    GET  /longform/runs/{run_id}/book.md                整本 Markdown
    GET  /longform/runs/{run_id}/book.txt               整本纯文本

错误约定：
    404  run 不存在
    409  还没有复写包（rewrite-pack.json）/ 还没有可装配的章节
"""

from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse, PlainTextResponse

from app.api.dependencies import get_app_settings, get_repository
from app.api.routes.longform import build_longform_client
from app.config import Settings
from app.db.longform_repo import LongformRepo
from app.db.postgres import PostgresRepository
from app.services import run_log
from app.services.longform import pipeline as lf_pipeline
from app.services.longform import rewrite_service as rw_svc

logger = logging.getLogger(__name__)
router = APIRouter(tags=["longform-rewrite"])

_JOBS: dict[str, threading.Thread] = {}
_JOBS_LOCK = threading.Lock()


def _job_key(run_id: int, kind: str) -> str:
    return f"{kind}:{run_id}"


def _busy(run_id: int, kind: str) -> bool:
    with _JOBS_LOCK:
        thread = _JOBS.get(_job_key(run_id, kind))
        return bool(thread and thread.is_alive())


def _spawn(run_id: int, kind: str, engine: Any, settings: Settings, worker) -> None:
    """与 longform_outline._spawn 同构：新开线程、独立 pipeline、结束关 client。"""

    def _target() -> None:
        client = build_longform_client(settings)
        try:
            pipeline = lf_pipeline.LongformPipeline(
                engine=engine, settings=settings, llm_client=client,
                repo=LongformRepo(engine),
            )
            worker(rw_svc.RewriteService(
                repo=pipeline.repo, pipeline=pipeline, settings=settings,
            ))
        except Exception:  # noqa: BLE001 - 失败要留痕，不要静默
            logger.exception("longform_rewrite_job_failed", extra={"run_id": run_id, "kind": kind})
            run_log.log_event("error", f"复写/成书任务失败：{kind}", run_id=run_id)
        finally:
            try:
                client.close()
            except Exception:  # noqa: BLE001
                pass

    with _JOBS_LOCK:
        _JOBS[_job_key(run_id, kind)] = threading.Thread(
            target=_target, name=f"longform-{kind}-{run_id}", daemon=True,
        )
        _JOBS[_job_key(run_id, kind)].start()


def _require_run(repository: PostgresRepository, run_id: int) -> dict[str, Any]:
    run = LongformRepo(repository.engine).get_run(run_id)
    if run is None:
        raise HTTPException(404, "run not found")
    return run


def _base_dir(settings: Settings, run_id: int) -> Path:
    return Path(settings.data_converted_dir) / "longform" / f"run-{run_id}"


def _service(repository: PostgresRepository, settings: Settings) -> rw_svc.RewriteService:
    """不需要调模型的接口（进度 / 装配 / 下载）用轻量构造，不建 LLM client。"""

    return rw_svc.RewriteService(
        repo=LongformRepo(repository.engine), pipeline=None, settings=settings,
    )


def _require_pack(settings: Settings, run_id: int) -> None:
    if not (_base_dir(settings, run_id) / "rewrite-pack.json").is_file():
        raise HTTPException(
            409,
            "这个 run 还没有复写包（rewrite-pack.json）。先生成复写包："
            f"POST /api/v1/longform/runs/{run_id}/rewrite-pack",
        )


# ------------------------------------------------------------------ 复写

@router.post("/longform/runs/{run_id}/rewrite")
def start_rewrite(
    run_id: int,
    chapters: str = Query("", description="逗号分隔的章号，支持 1,2,5-7；留空 = 复写包里的全部章节"),
    repository: PostgresRepository = Depends(get_repository),
    settings: Settings = Depends(get_app_settings),
) -> dict[str, Any]:
    """逐章复写（后台线程）。已经有一轮在跑就直接返回 running，不重复开线程。"""

    _require_run(repository, run_id)
    _require_pack(settings, run_id)
    if _busy(run_id, "rewrite"):
        return {"run_id": run_id, "status": "running", "chapters": chapters or "all"}
    wanted: list[int] | None = None
    if chapters.strip():
        try:
            wanted = rw_svc.parse_chapter_spec(chapters)
        except ValueError as exc:
            raise HTTPException(422, "chapters 必须是逗号分隔的章号，支持 1,2,5-7") from exc
        if not wanted:
            raise HTTPException(422, "chapters 解析后没有任何有效章号")
    service = _service(repository, settings)
    pack = service.load_pack(run_id) or {}
    available = sorted(
        int(block.get("chapter") or 0) for block in (pack.get("chapters") or [])
        if isinstance(block, dict) and int(block.get("chapter") or 0) > 0
    )
    if not available:
        raise HTTPException(409, "复写包里没有任何章节，先重新生成复写包")
    target = wanted or available
    missing = [number for number in target if number not in available]
    if wanted and len(missing) == len(wanted):
        raise HTTPException(409, f"复写包里没有这些章：{wanted[:20]}")

    def worker(service_: rw_svc.RewriteService) -> None:
        result = service_.render_all(run_id, target)
        run_log.log_event(
            "info",
            f"复写完成 {result['rendered']}/{result['total']} 章"
            f"（失败 {len(result['failures'])} 章，偏短 {len(result['shortChapters'])} 章）",
            run_id=run_id,
        )

    _spawn(run_id, "rewrite", repository.engine, settings, worker)
    return {
        "run_id": run_id,
        "status": "running",
        "chapters": target,
        "missingFromPack": missing,
        "progress": str(_base_dir(settings, run_id) / "rewrite" / "progress.json"),
    }


@router.get("/longform/runs/{run_id}/rewrite")
def rewrite_progress(
    run_id: int,
    repository: PostgresRepository = Depends(get_repository),
    settings: Settings = Depends(get_app_settings),
) -> dict[str, Any]:
    """复写进度：已复写章号、总章数、失败章、偏短章；running 表示还有线程在跑。"""

    _require_run(repository, run_id)
    state = _service(repository, settings).progress(run_id)
    state["running"] = _busy(run_id, "rewrite")
    state["hasPack"] = (_base_dir(settings, run_id) / "rewrite-pack.json").is_file()
    state["dir"] = str(_base_dir(settings, run_id) / "rewrite")
    return state


@router.get("/longform/runs/{run_id}/rewrite/{chapter}.md", response_class=PlainTextResponse)
def rewrite_chapter_md(
    run_id: int,
    chapter: int,
    repository: PostgresRepository = Depends(get_repository),
    settings: Settings = Depends(get_app_settings),
) -> PlainTextResponse:
    _require_run(repository, run_id)
    path = _base_dir(settings, run_id) / "rewrite" / f"第{chapter:04d}章.md"
    if not path.is_file():
        raise HTTPException(404, "这一章还没有复写结果")
    return PlainTextResponse(path.read_text(encoding="utf-8"), media_type="text/markdown; charset=utf-8")


# ------------------------------------------------------------------ 成书

@router.post("/longform/runs/{run_id}/assemble")
def assemble_book(
    run_id: int,
    repository: PostgresRepository = Depends(get_repository),
    settings: Settings = Depends(get_app_settings),
) -> dict[str, Any]:
    """把 rewrite/第*.md 按章号拼成 book.md / book.txt / book.json。同步执行，不调用模型。"""

    _require_run(repository, run_id)
    result = _service(repository, settings).assemble(run_id)
    if not result.get("ok"):
        raise HTTPException(409, str(result.get("error") or "还没有可装配的章节"))
    return result


@router.get("/longform/runs/{run_id}/book.md")
def book_md(
    run_id: int,
    repository: PostgresRepository = Depends(get_repository),
    settings: Settings = Depends(get_app_settings),
) -> FileResponse:
    _require_run(repository, run_id)
    path = _base_dir(settings, run_id) / "book.md"
    if not path.is_file():
        raise HTTPException(409, "还没有成书，先 POST /longform/runs/{run_id}/assemble")
    return FileResponse(
        path,
        media_type="text/markdown; charset=utf-8",
        filename=f"run-{run_id}.book.md",
    )


@router.get("/longform/runs/{run_id}/book.txt")
def book_txt(
    run_id: int,
    repository: PostgresRepository = Depends(get_repository),
    settings: Settings = Depends(get_app_settings),
) -> FileResponse:
    _require_run(repository, run_id)
    path = _base_dir(settings, run_id) / "book.txt"
    if not path.is_file():
        raise HTTPException(409, "还没有成书，先 POST /longform/runs/{run_id}/assemble")
    return FileResponse(
        path,
        media_type="text/plain; charset=utf-8",
        filename=f"run-{run_id}.book.txt",
    )
