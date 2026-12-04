from __future__ import annotations

import logging
import threading
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import PlainTextResponse

from app.api.dependencies import get_app_settings, get_repository
from app.clients.llm_client import build_llm_client
from app.config import Settings
from app.db import distillation_repo as repo
from app.db.postgres import PostgresRepository
from app.services.distiller import PROMPT_VERSION, BookDistiller

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/books", tags=["distillation"])


def _run(engine: Any, book_id: int, version: int, run_id: int) -> None:
    settings = get_app_settings()
    distiller = BookDistiller(
        engine=engine, llm_client=build_distill_client(settings), settings=settings,
    )
    try:
        distiller.run(book_id=book_id, version=version, run_id=run_id)
    finally:
        distiller.llm.close()


def build_distill_client(settings: Settings) -> Any:
    """Use the dedicated distillation endpoint when one is configured."""

    if settings.distill_llm_base_url.strip():
        override = settings.model_copy(update={
            "llm_base_url": settings.distill_llm_base_url.strip(),
            "llm_model": settings.distill_llm_model.strip() or settings.llm_model,
            "llm_api_key": settings.distill_llm_api_key,
        })
        return build_llm_client(override)
    return build_llm_client(settings)


@router.post("/{book_id}/distill")
def start_distillation(
    book_id: int,
    repository: PostgresRepository = Depends(get_repository),
    settings: Settings = Depends(get_app_settings),
) -> dict[str, Any]:
    """Start whole-book distillation in a background thread."""

    engine = repository.engine
    book = repo.get_book(engine, book_id)
    if book is None:
        raise HTTPException(404, "book not found")
    chapters = repo.list_chapters(engine, book_id)
    if not chapters:
        raise HTTPException(
            409, "这本书还没有章节文本，先完成索引再蒸馏",
        )
    latest = repo.get_latest(engine, book_id)
    if latest is not None and latest.get("status") == "running":
        raise HTTPException(409, "这本书正在蒸馏中，请等待当前任务结束")

    version = int(book.get("current_version") or 0) or 1
    client = build_distill_client(settings)
    model = client.model
    client.close()

    run_id = repo.create_run(
        engine, book_id=book_id, version=version,
        model=model, prompt_version=PROMPT_VERSION,
    )
    thread = threading.Thread(
        target=_run, args=(engine, book_id, version, run_id),
        name=f"distill-book-{book_id}", daemon=True,
    )
    thread.start()
    logger.info("book_distillation_started", extra={
        "book_id": book_id, "run_id": run_id, "chapters": len(chapters),
    })
    return {
        "run_id": run_id, "book_id": book_id, "version": version,
        "status": "running", "chapters": len(chapters), "model": model,
    }


@router.get("/{book_id}/distillation")
def get_distillation(
    book_id: int,
    repository: PostgresRepository = Depends(get_repository),
) -> dict[str, Any]:
    latest = repo.get_latest(repository.engine, book_id)
    if latest is None:
        raise HTTPException(404, "还没有蒸馏结果")
    return latest


@router.get("/{book_id}/distillation/report.md", response_class=PlainTextResponse)
def get_distillation_report(
    book_id: int,
    repository: PostgresRepository = Depends(get_repository),
) -> PlainTextResponse:
    latest = repo.get_latest(repository.engine, book_id)
    if latest is None or not latest.get("report_md"):
        raise HTTPException(404, "还没有可下载的蒸馏报告")
    title = (latest.get("report_md") or "").splitlines()[0].strip("# ").strip() or "report"
    filename = f"distillation-{book_id}.md"
    return PlainTextResponse(
        latest["report_md"],
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
