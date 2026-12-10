from __future__ import annotations

import logging

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from sqlalchemy.exc import ProgrammingError

from app.api.dependencies import close_app_resources, get_repository
from app.api.routes import (
    assemble,
    books,
    direct_query,
    distillation,
    health,
    intimacy,
    library,
    longform,
    longform_cards,
    chain_page,
    longform_chain,
    longform_outline,
    longform_rewrite,
    multi_search,
    observe,
    prompts,
    search,
    system,
    technique_cards,
)
from app.config import get_settings
from app.logging_config import configure_logging
from app.services.index_worker import build_index_worker
from app.utils.errors import NovelRagError


@asynccontextmanager
async def lifespan(_: FastAPI):
    configure_logging()
    settings = get_settings()
    worker = None
    pipeline = None
    repository = get_repository()
    from app.services import run_log

    run_log.bind_engine(repository.engine)
    # 长篇分析：进程异常退出后，未完成的批次不得被当成成功
    try:
        from app.db.longform_repo import LongformRepo

        LongformRepo(repository.engine).recover_running()
    except Exception:  # noqa: BLE001 - 表还没迁移时不能拖垮启动
        logging.getLogger(__name__).warning("longform_recover_skipped", exc_info=True)
    if settings.index_worker_enabled:
        worker = build_index_worker(repository, settings=settings)
        worker.start()
    if settings.auto_pipeline_enabled:
        from app.services.pipeline import AutoPipeline

        pipeline = AutoPipeline(repository=repository, settings=settings)
        pipeline.start()
    try:
        yield
    finally:
        if pipeline is not None:
            pipeline.stop()
        if worker is not None:
            worker.stop()
        close_app_resources()


settings = get_settings()
app = FastAPI(
    title="小说分析系统",
    version=settings.app_version,
    lifespan=lifespan,
)
app.include_router(health.router)
app.include_router(books.router, prefix=settings.api_prefix)
app.include_router(direct_query.router, prefix=settings.api_prefix)
app.include_router(search.router, prefix=settings.api_prefix)
app.include_router(multi_search.router, prefix=settings.api_prefix)
app.include_router(assemble.router, prefix=settings.api_prefix)
app.include_router(observe.router, prefix=settings.api_prefix)
app.include_router(prompts.router, prefix=settings.api_prefix)
app.include_router(distillation.router, prefix=settings.api_prefix)
app.include_router(technique_cards.router, prefix=settings.api_prefix)
app.include_router(intimacy.router, prefix=settings.api_prefix)
app.include_router(longform.router, prefix=settings.api_prefix)
app.include_router(longform_outline.router, prefix=settings.api_prefix)
app.include_router(longform_cards.router, prefix=settings.api_prefix)
app.include_router(longform_chain.router, prefix=settings.api_prefix)
app.include_router(chain_page.router)
app.include_router(longform_rewrite.router, prefix=settings.api_prefix)
app.include_router(library.router, prefix=settings.api_prefix)
app.include_router(system.router, prefix=settings.api_prefix)


@app.get("/", include_in_schema=False)
def index() -> RedirectResponse:
    return RedirectResponse(url="/dashboard")


@app.get("/dashboard", include_in_schema=False)
def dashboard() -> FileResponse:
    return FileResponse(
        Path(__file__).resolve().parents[1] / "dashboard" / "index.html",
        headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
    )


@app.get("/distill", include_in_schema=False)
def distill_page() -> FileResponse:
    return FileResponse(
        Path(__file__).resolve().parents[1] / "dashboard" / "distill.html",
        headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
    )


@app.get("/prompts", include_in_schema=False)
def prompts_page() -> FileResponse:
    return FileResponse(
        Path(__file__).resolve().parents[1] / "dashboard" / "prompts.html",
        headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
    )


@app.get("/cards", include_in_schema=False)
def cards_page() -> FileResponse:
    return FileResponse(
        Path(__file__).resolve().parents[1] / "dashboard" / "cards.html",
        headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
    )


@app.get("/longform", include_in_schema=False)
def longform_page() -> FileResponse:
    return FileResponse(
        Path(__file__).resolve().parents[1] / "dashboard" / "longform.html",
        headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
    )


@app.exception_handler(NovelRagError)
async def novel_rag_error_handler(
    _: Request,
    exc: NovelRagError,
) -> JSONResponse:
    return JSONResponse(
        status_code=422,
        content={"detail": str(exc), "error_type": exc.__class__.__name__},
    )


@app.exception_handler(ProgrammingError)
async def database_schema_error_handler(
    _: Request,
    exc: ProgrammingError,
) -> JSONResponse:
    if getattr(exc.orig, "sqlstate", None) == "42P01":
        return JSONResponse(
            status_code=503,
            content={"detail": "配置的 PostgreSQL 库缺少项目表。默认库 novel_rag 应已完成迁移；新库请先运行 migrations 下的迁移脚本。"},
        )
    return JSONResponse(status_code=500, content={"detail": "PostgreSQL 查询失败"})
