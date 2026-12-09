from __future__ import annotations

import logging
import threading
from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from app.api.dependencies import get_app_settings, get_repository
from app.api.routes.distillation import build_distill_client
from app.config import Settings
from app.db import intimacy_repo as repo
from app.db.postgres import PostgresRepository
from app.services.intimacy_research import IntimacyResearcher, looks_like_intimacy

logger = logging.getLogger(__name__)
router = APIRouter(tags=["intimacy"])


def _run(engine: Any, book_id: int, limit: int | None) -> None:
    settings = get_app_settings()
    client = build_distill_client(settings)
    try:
        researcher = IntimacyResearcher(engine=engine, llm_client=client, settings=settings)
        researcher.run(book_id=book_id, limit=limit)
    finally:
        client.close()


@router.post("/books/{book_id}/intimacy-scan")
def start_intimacy_scan(
    book_id: int,
    limit: int | None = None,
    promote_cards: bool = True,
    repository: PostgresRepository = Depends(get_repository),
) -> dict[str, Any]:
    """扫描一本书里的亲密戏场景并逐场研究（后台线程）。

    `limit` 只用于试跑，不传则全书扫描。同一场景同模型同提示词重跑会更新
    而不是重复建行。
    """

    engine = repository.engine
    book = repo.list_candidate_scenes(engine, book_id)
    if not book:
        raise HTTPException(404, "这本书还没有场景数据，先完成索引")
    thread = threading.Thread(
        target=_run, args=(engine, book_id, limit),
        name=f"intimacy-scan-{book_id}", daemon=True,
    )
    thread.start()
    logger.info("intimacy_scan_started", extra={"book_id": book_id, "limit": limit})
    return {
        "book_id": book_id, "status": "running",
        "scenes_total": len(book), "limit": limit, "promote_cards": promote_cards,
    }


@router.get("/books/{book_id}/intimacy-profiles")
def list_intimacy_profiles(
    book_id: int,
    limit: int = 100,
    repository: PostgresRepository = Depends(get_repository),
) -> dict[str, Any]:
    rows = repo.get_profiles(repository.engine, book_id, limit=limit)
    return {"book_id": book_id, "count": len(rows), "profiles": rows}


@router.get("/books/{book_id}/intimacy-devices")
def list_intimacy_devices(
    book_id: int,
    limit: int = 200,
    repository: PostgresRepository = Depends(get_repository),
) -> dict[str, Any]:
    """这本书里发现的所有写法（未去重、未合并），供人工筛选升级。"""

    rows = repo.list_devices(repository.engine, book_id, limit=limit)
    return {"book_id": book_id, "count": len(rows), "devices": rows}


@router.get("/intimacy-profiles/{scene_id}")
def get_intimacy_profile(
    scene_id: int,
    repository: PostgresRepository = Depends(get_repository),
) -> dict[str, Any]:
    row = repo.get_profile_by_scene(repository.engine, scene_id)
    if row is None:
        raise HTTPException(404, "这个场景还没有亲密戏研究记录")
    return row


@router.get("/intimacy/prefilter")
def prefilter(scene_id: int, repository: PostgresRepository = Depends(get_repository)) -> dict[str, Any]:
    """调试用：看某个场景是否会被词面粗筛命中，以及命中了哪些词。"""

    from sqlalchemy import text

    with repository.engine.connect() as connection:
        row = connection.execute(
            text("select id, text from scenes where id = :id"), {"id": scene_id},
        ).first()
    if row is None:
        raise HTTPException(404, "scene not found")
    is_candidate, hits = looks_like_intimacy(row._mapping["text"] or "")
    return {"scene_id": scene_id, "is_candidate": is_candidate, "hits": hits}
