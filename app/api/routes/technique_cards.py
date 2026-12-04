from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.api.dependencies import get_repository
from app.db import technique_repo as repo
from app.db.postgres import PostgresRepository

router = APIRouter(prefix="/technique-cards", tags=["technique-cards"])


class ValidationRequest(BaseModel):
    status: str = Field(pattern="^(draft|verified|limited|rejected)$")
    note: str = ""


@router.get("")
def list_cards(
    department: str | None = None,
    book_id: int | None = None,
    status: str | None = None,
    q: str | None = None,
    limit: int = 20,
    repository: PostgresRepository = Depends(get_repository),
) -> list[dict[str, Any]]:
    """Retrieve a few highly relevant cards, not the whole report."""

    return repo.list_cards(
        repository.engine, department=department, book_id=book_id,
        status=status, query=q, limit=limit,
    )


@router.get("/{technique_id}")
def get_card(
    technique_id: str,
    repository: PostgresRepository = Depends(get_repository),
) -> dict[str, Any]:
    card = repo.get_card(repository.engine, technique_id)
    if card is None:
        raise HTTPException(404, "technique card not found")
    return card


@router.post("/{technique_id}/validation")
def set_validation(
    technique_id: str,
    payload: ValidationRequest,
    repository: PostgresRepository = Depends(get_repository),
) -> dict[str, Any]:
    ok = repo.set_validation(
        repository.engine, technique_id,
        status=payload.status, note=payload.note,
    )
    if not ok:
        raise HTTPException(404, "technique card not found")
    return {"technique_id": technique_id, "validation_status": payload.status}
