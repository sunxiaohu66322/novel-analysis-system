from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from app.prompts.unified import v1 as unified

router = APIRouter(tags=["prompts"])


@router.get("/prompts/templates")
def list_templates() -> dict:
    return {
        "libraryVersion": unified.PROMPT_VERSION,
        "contract": unified._LIBRARY["contract"],
        "dimensions": unified.DIMS,
        "stages": unified.list_stages(),
    }


@router.get("/prompts/templates/{stage_id}")
def get_template(
    stage_id: str,
    book_title: str = "",
    selection: str = Query("", description="逗号分隔的多选维度"),
) -> dict:
    try:
        picked = [item.strip() for item in selection.split(",") if item.strip()]
        return unified.render(stage_id, book_title=book_title, selection=picked)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"未知阶段：{stage_id}")
