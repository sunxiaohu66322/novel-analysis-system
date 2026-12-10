"""长篇分析 · 大纲 / 细纲 / 复写包（后台任务 + 查询）。

路由挂在 /api/v1 下：
    GET  /longform/runs/{run_id}/outline            现状
    POST /longform/runs/{run_id}/outline            生成大纲（后台线程）
    GET  /longform/runs/{run_id}/outline.json|.md   下载
    GET  /longform/runs/{run_id}/beats              现状
    POST /longform/runs/{run_id}/beats              生成细纲（后台线程，可按章号过滤）
    GET  /longform/runs/{run_id}/beats.json         全部细纲合集
    GET  /longform/runs/{run_id}/beats/{chapter}.md 单章细纲
    POST /longform/runs/{run_id}/rewrite-pack       生成复写包
    GET  /longform/runs/{run_id}/rewrite-pack.json|.md
"""

from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse

from app.api.dependencies import get_app_settings, get_repository
from app.api.routes.longform import build_longform_client
from app.config import Settings
from app.db.longform_repo import LongformRepo
from app.db.postgres import PostgresRepository
from app.services import run_log
from app.services.longform import outline_service as svc
from app.services.longform import pipeline as lf_pipeline

logger = logging.getLogger(__name__)
router = APIRouter(tags=["longform-outline"])

_JOBS: dict[str, threading.Thread] = {}
_JOBS_LOCK = threading.Lock()


def _job_key(run_id: int, kind: str) -> str:
    return f"{kind}:{run_id}"


def _busy(run_id: int, kind: str) -> bool:
    with _JOBS_LOCK:
        thread = _JOBS.get(_job_key(run_id, kind))
        return bool(thread and thread.is_alive())


def _spawn(run_id: int, kind: str, engine: Any, settings: Settings, worker) -> None:
    def _target() -> None:
        client = build_longform_client(settings)
        try:
            pipeline = lf_pipeline.LongformPipeline(
                engine=engine, settings=settings, llm_client=client,
                repo=LongformRepo(engine),
            )
            worker(svc.OutlineService(repo=pipeline.repo, pipeline=pipeline))
        except Exception:  # noqa: BLE001 - 失败要留痕，不要静默
            logger.exception("longform_outline_job_failed", extra={"run_id": run_id, "kind": kind})
            run_log.log_event("error", f"大纲/细纲任务失败：{kind}", run_id=run_id)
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


@router.get("/longform/runs/{run_id}/outline")
def outline_status(
    run_id: int,
    repository: PostgresRepository = Depends(get_repository),
    settings: Settings = Depends(get_app_settings),
) -> dict[str, Any]:
    _require_run(repository, run_id)
    pipeline = lf_pipeline.LongformPipeline(
        engine=repository.engine, settings=settings,
        llm_client=build_longform_client(settings), repo=LongformRepo(repository.engine),
    )
    try:
        status = svc.OutlineService(repo=pipeline.repo, pipeline=pipeline).status(run_id)
    finally:
        try:
            pipeline.llm.close()
        except Exception:  # noqa: BLE001
            pass
    status["running"] = {"outline": _busy(run_id, "outline"), "beats": _busy(run_id, "beats")}
    return status


@router.post("/longform/runs/{run_id}/outline")
def build_outline(
    run_id: int,
    repository: PostgresRepository = Depends(get_repository),
    settings: Settings = Depends(get_app_settings),
) -> dict[str, Any]:
    _require_run(repository, run_id)
    if _busy(run_id, "outline"):
        return {"run_id": run_id, "status": "running"}
    try:
        chapters, missing = svc.OutlineService(
            repo=LongformRepo(repository.engine),
            pipeline=lf_pipeline.LongformPipeline(
                engine=repository.engine, settings=settings,
                llm_client=build_longform_client(settings), repo=LongformRepo(repository.engine),
            ),
        ).chapters(run_id)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(409, str(exc)) from exc
    if not chapters:
        raise HTTPException(
            409,
            "这本书没有逐章档案（旧提示词跑出的 run 不含 chapterSummaries）。"
            "用 v2 提示词重跑一次批次后再生成大纲；已完成批次会因提示词版本变化自动重算。",
        )
    if missing:
        run_log.log_event("warn", f"大纲生成：{len(missing)} 章缺逐章档案", run_id=run_id)

    def worker(service: svc.OutlineService) -> None:
        result = service.build_outline(run_id)
        run_log.log_event(
            "info", f"大纲已生成（{len(result['outline'].get('parts') or [])} 幕）", run_id=run_id,
        )

    _spawn(run_id, "outline", repository.engine, settings, worker)
    return {"run_id": run_id, "status": "running", "chaptersWithProfile": len(chapters),
            "missingChapters": missing}


@router.get("/longform/runs/{run_id}/outline.json")
def outline_json(
    run_id: int,
    repository: PostgresRepository = Depends(get_repository),
    settings: Settings = Depends(get_app_settings),
) -> JSONResponse:
    _require_run(repository, run_id)
    data = svc.load(settings.data_converted_dir, f"run-{run_id}", "outline.json")
    if data is None:
        raise HTTPException(409, "还没有大纲，先 POST /longform/runs/{run_id}/outline")
    return JSONResponse(data)


@router.get("/longform/runs/{run_id}/outline.md", response_class=PlainTextResponse)
def outline_md(
    run_id: int,
    repository: PostgresRepository = Depends(get_repository),
    settings: Settings = Depends(get_app_settings),
) -> PlainTextResponse:
    _require_run(repository, run_id)
    path = _base_dir(settings, run_id) / "outline.md"
    if not path.is_file():
        raise HTTPException(409, "还没有大纲，先生成")
    return PlainTextResponse(path.read_text(encoding="utf-8"), media_type="text/markdown; charset=utf-8")


@router.get("/longform/runs/{run_id}/beats")
def beats_status(
    run_id: int,
    repository: PostgresRepository = Depends(get_repository),
    settings: Settings = Depends(get_app_settings),
) -> dict[str, Any]:
    _require_run(repository, run_id)
    pipeline = lf_pipeline.LongformPipeline(
        engine=repository.engine, settings=settings,
        llm_client=build_longform_client(settings), repo=LongformRepo(repository.engine),
    )
    try:
        status = svc.OutlineService(repo=pipeline.repo, pipeline=pipeline).status(run_id)
    finally:
        try:
            pipeline.llm.close()
        except Exception:  # noqa: BLE001
            pass
    status["running"] = _busy(run_id, "beats")
    return status


@router.post("/longform/runs/{run_id}/beats")
def build_beats(
    run_id: int,
    chapters: str = Query("", description="逗号分隔的章号；留空 = 全部章节"),
    repository: PostgresRepository = Depends(get_repository),
    settings: Settings = Depends(get_app_settings),
) -> dict[str, Any]:
    _require_run(repository, run_id)
    if _busy(run_id, "beats"):
        return {"run_id": run_id, "status": "running"}
    wanted: list[int] | None = None
    if chapters.strip():
        try:
            wanted = sorted({int(item) for item in chapters.split(",") if item.strip()})
        except ValueError as exc:
            raise HTTPException(422, "chapters 必须是逗号分隔的整数章号") from exc

    def worker(service: svc.OutlineService) -> None:
        result = service.build_beats(run_id, chapters_filter=wanted)
        run_log.log_event(
            "info", f"细纲已生成 {result['chapterCount']} 章"
                    f"（兜底 {len(result['degradedChapters'])} 章）",
            run_id=run_id,
        )

    _spawn(run_id, "beats", repository.engine, settings, worker)
    return {"run_id": run_id, "status": "running", "chapters": wanted or "all"}


@router.get("/longform/runs/{run_id}/beats.json")
def beats_json(
    run_id: int,
    repository: PostgresRepository = Depends(get_repository),
    settings: Settings = Depends(get_app_settings),
) -> JSONResponse:
    _require_run(repository, run_id)
    data = svc.load(settings.data_converted_dir, f"run-{run_id}", "beats.json")
    if data is None:
        raise HTTPException(409, "还没有细纲，先生成")
    return JSONResponse(data)


@router.get("/longform/runs/{run_id}/beats/{chapter}.md", response_class=PlainTextResponse)
def beats_md(
    run_id: int,
    chapter: int,
    repository: PostgresRepository = Depends(get_repository),
    settings: Settings = Depends(get_app_settings),
) -> PlainTextResponse:
    _require_run(repository, run_id)
    path = _base_dir(settings, run_id) / "beats" / f"第{chapter:04d}章.md"
    if not path.is_file():
        raise HTTPException(404, "这一章还没有细纲")
    return PlainTextResponse(path.read_text(encoding="utf-8"), media_type="text/markdown; charset=utf-8")


@router.post("/longform/runs/{run_id}/rewrite-pack")
def build_rewrite_pack(
    run_id: int,
    repository: PostgresRepository = Depends(get_repository),
    settings: Settings = Depends(get_app_settings),
) -> dict[str, Any]:
    """同步生成复写包（只做拼装 + 必要时补算大纲/细纲，不额外调用模型）。"""

    run = _require_run(repository, run_id)
    client = build_longform_client(settings)
    try:
        pipeline = lf_pipeline.LongformPipeline(
            engine=repository.engine, settings=settings, llm_client=client,
            repo=LongformRepo(repository.engine),
        )
        service = svc.OutlineService(repo=pipeline.repo, pipeline=pipeline)
        try:
            pack = service.build_rewrite_pack(run_id)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
    finally:
        try:
            client.close()
        except Exception:  # noqa: BLE001
            pass
    run_log.log_event(
        "info", f"复写包已生成（{len(pack.get('chapters') or [])} 章）", run_id=run_id,
    )
    return {
        "run_id": run_id,
        "chapters": len(pack.get("chapters") or []),
        "json": str(_base_dir(settings, run_id) / "rewrite-pack.json"),
        "md": str(_base_dir(settings, run_id) / "rewrite-pack.md"),
        "sample": (pack.get("chapters") or [{}])[0],
        "bookRun": run.get("id"),
    }


@router.get("/longform/runs/{run_id}/rewrite-pack.json")
def rewrite_pack_json(
    run_id: int,
    repository: PostgresRepository = Depends(get_repository),
    settings: Settings = Depends(get_app_settings),
) -> JSONResponse:
    _require_run(repository, run_id)
    data = svc.load(settings.data_converted_dir, f"run-{run_id}", "rewrite-pack.json")
    if data is None:
        raise HTTPException(409, "还没有复写包，先 POST 生成")
    return JSONResponse(data)


@router.get("/longform/runs/{run_id}/rewrite-pack.md", response_class=PlainTextResponse)
def rewrite_pack_md(
    run_id: int,
    repository: PostgresRepository = Depends(get_repository),
    settings: Settings = Depends(get_app_settings),
) -> PlainTextResponse:
    _require_run(repository, run_id)
    path = _base_dir(settings, run_id) / "rewrite-pack.md"
    if not path.is_file():
        raise HTTPException(409, "还没有复写包，先生成")
    return PlainTextResponse(path.read_text(encoding="utf-8"), media_type="text/markdown; charset=utf-8")


@router.get("/longform/runs/{run_id}/chapters.json")
def chapters_json(
    run_id: int,
    repository: PostgresRepository = Depends(get_repository),
    settings: Settings = Depends(get_app_settings),
) -> JSONResponse:
    """逐章档案（L1 汇总）。"""
    _require_run(repository, run_id)
    data = svc.load(settings.data_converted_dir, f"run-{run_id}", "chapters.json")
    if data is None:
        raise HTTPException(
            409, "还没有逐章档案：批次需用 v2 提示词重跑（旧 run 不含 chapterSummaries）",
        )
    return JSONResponse(data)


@router.get("/longform/runs/{run_id}/bundle")
def bundle_files(
    run_id: int,
    repository: PostgresRepository = Depends(get_repository),
    settings: Settings = Depends(get_app_settings),
) -> dict[str, Any]:
    """本次 run 在磁盘上的全部产物（大纲 / 细纲 / 复写包 / 导出物）。"""

    _require_run(repository, run_id)
    base = _base_dir(settings, run_id)
    files: list[dict[str, Any]] = []
    if base.is_dir():
        for path in sorted(base.rglob("*")):
            if path.is_file() and not path.name.endswith(".tmp"):
                files.append({
                    "name": str(path.relative_to(base)),
                    "bytes": path.stat().st_size,
                })
    return {"run_id": run_id, "dir": str(base), "files": files}