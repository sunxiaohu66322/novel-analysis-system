from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.api.dependencies import get_app_settings, get_repository
from app.config import Settings
from app.db.postgres import PostgresRepository
from app.services.longform_chain import STAGES, ChainService

logger = logging.getLogger(__name__)
router = APIRouter(tags=["longform-chain"])


class ChainRequest(BaseModel):
    book_id: int
    all_beats: bool = Field(default=False, description="是否把全书章节都生成细纲")
    cards: bool = Field(default=True, description="分析完成后是否自动生成人物卡")
    cards_limit: int = Field(default=8, ge=1, le=30)


def _service(repository: PostgresRepository, settings: Settings) -> ChainService:
    return ChainService(repository=repository, settings=settings)


@router.get("/longform/chain/stages")
def chain_stages() -> dict[str, Any]:
    return {"stages": [{"key": key, "label": label} for key, label in STAGES]}


@router.post("/books/{book_id}/chain")
def start_chain(
    book_id: int,
    payload: dict[str, Any] | None = None,
    repository: PostgresRepository = Depends(get_repository),
    settings: Settings = Depends(get_app_settings),
) -> dict[str, Any]:
    """一键：索引 → 分析（含大纲/细纲）→ 人物卡。已经完成的部分自动跳过。"""

    if repository.get_book(book_id) is None:
        raise HTTPException(404, "book not found")
    service = _service(repository, settings)
    options = payload or {}
    pipeline_id = service.create(book_id, options=options)
    if not service.start(pipeline_id):
        raise HTTPException(409, "这条书已经有流程在跑")
    return {"pipeline_id": pipeline_id, "book_id": book_id, "status": "running"}


@router.post("/longform/chain/start")
def start_chain_body(
    payload: ChainRequest,
    repository: PostgresRepository = Depends(get_repository),
    settings: Settings = Depends(get_app_settings),
) -> dict[str, Any]:
    return start_chain(payload.book_id, {
        "all_beats": payload.all_beats, "cards": payload.cards,
        "cards_limit": payload.cards_limit,
    }, repository, settings)


@router.get("/longform/chain/{pipeline_id}")
def chain_status(
    pipeline_id: int,
    repository: PostgresRepository = Depends(get_repository),
    settings: Settings = Depends(get_app_settings),
) -> dict[str, Any]:
    service = _service(repository, settings)
    pipeline = service.get(pipeline_id)
    if pipeline is None:
        raise HTTPException(404, "pipeline not found")
    return pipeline


@router.get("/books/{book_id}/chain")
def chain_latest(
    book_id: int,
    repository: PostgresRepository = Depends(get_repository),
    settings: Settings = Depends(get_app_settings),
) -> dict[str, Any]:
    service = _service(repository, settings)
    pipeline = service.latest(book_id)
    if pipeline is None:
        raise HTTPException(404, "这本书还没有一键流程")
    return pipeline
