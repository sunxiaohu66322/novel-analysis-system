from __future__ import annotations

import json
import re
import unicodedata
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Engine

"""Technique cards: the retrievable unit of craft knowledge (layer 7).

Evidence is validated against the real chapter/scene text, so a card can never
cite a paragraph that does not exist. Model inference and observed fact are
kept apart by the `confidence` column.
"""

_JSON_FIELDS = {
    "evidence_locations",
    "trigger_conditions",
    "execution_steps",
    "applicable_scenarios",
    "contraindications",
    "common_misuse",
    "transferable_variants",
    "observed_facts",
    "inferred_effects",
    "counterexamples",
    "validation_scope",
}

_ARRAY_FIELDS = {"scene_types", "source_book_ids"}

_COLUMNS = (
    "id, technique_id, technique_name, target_department, layer, source_book_id, "
    "source_version, evidence_locations, problem_to_solve, narrative_purpose, "
    "trigger_conditions, mechanism, execution_steps, applicable_scenarios, "
    "contraindications, common_misuse, transferable_variants, overuse_effect, "
    "confidence, validation_status, validation_note, version, created_at, updated_at, "
    "mechanism_id, scene_types, source_type, source_book_ids, source_model, "
    "prompt_version, inference_confidence"
)


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "")
    text = re.sub(r"\s+", "", text)
    return text


def validate_evidence(engine: Engine, locations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Check every location against real rows and real text.

    Returns the annotated list; raises ValueError when a citation is false.
    """

    checked: list[dict[str, Any]] = []
    with engine.connect() as connection:
        for item in locations:
            chapter_id = item.get("chapter_id")
            scene_id = item.get("scene_id")
            quote = str(item.get("quote") or "").strip()
            if not chapter_id or not quote:
                raise ValueError("evidence needs chapter_id and quote")
            chapter = connection.execute(
                text("select id, book_id, chapter_index, title, raw_text from chapters where id = :id"),
                {"id": chapter_id},
            ).first()
            if chapter is None:
                raise ValueError(f"chapter_id {chapter_id} does not exist")
            haystack = normalize(chapter._mapping["raw_text"])
            needle = normalize(quote)
            if needle not in haystack:
                scene_text = ""
                if scene_id:
                    scene = connection.execute(
                        text("select text from scenes where id = :id"), {"id": scene_id}
                    ).first()
                    scene_text = normalize(scene[0]) if scene else ""
                if needle not in scene_text:
                    raise ValueError(
                        f"quote not found in chapter {chapter_id}: {quote[:40]}"
                    )
            checked.append({
                "chapter_id": int(chapter_id),
                "chapter_index": int(chapter._mapping["chapter_index"]),
                "chapter_title": chapter._mapping["title"],
                "scene_id": int(scene_id) if scene_id else None,
                "quote": quote,
                "verified": True,
            })
    return checked


def upsert_card(engine: Engine, card: dict[str, Any]) -> int:
    payload: dict[str, Any] = dict(card)
    locations = list(payload.get("evidence_locations") or [])
    if not locations:
        # 空证据的卡不是知识，是猜测：一律拒绝
        raise ValueError("technique card needs at least one evidence location")
    payload["evidence_locations"] = validate_evidence(engine, locations)
    if not payload.get("validation_status"):
        payload["validation_status"] = "draft"
    if not payload.get("confidence"):
        payload["confidence"] = "observed"
    if not payload.get("layer"):
        payload["layer"] = "mechanism"
    if not payload.get("source_type"):
        payload["source_type"] = "manual"
    if not payload.get("scene_types"):
        payload["scene_types"] = []
    if payload.get("source_book_ids") is None:
        payload["source_book_ids"] = [payload["source_book_id"]] if payload.get("source_book_id") else []
    columns = [
        "technique_id", "technique_name", "target_department", "layer",
        "source_book_id", "source_version", "evidence_locations",
        "problem_to_solve", "narrative_purpose", "trigger_conditions",
        "mechanism", "execution_steps", "applicable_scenarios",
        "contraindications", "common_misuse", "transferable_variants",
        "overuse_effect", "confidence", "validation_status", "validation_note",
        "mechanism_id", "scene_types", "source_type", "source_book_ids",
        "source_model", "prompt_version", "inference_confidence",
    ]
    values = {}
    for column in columns:
        value = payload.get(column)
        if column in _JSON_FIELDS:
            values[column] = json.dumps(value or [], ensure_ascii=False)
        elif column in _ARRAY_FIELDS:
            values[column] = list(value or [])
        elif column in ("source_book_id", "source_version"):
            values[column] = value
        elif value is None:
            values[column] = ""
        else:
            values[column] = value

    insert_columns = ", ".join(columns)
    def _param(column: str) -> str:
        if column in _JSON_FIELDS:
            return f"cast(:{column} as jsonb)"
        if column in _ARRAY_FIELDS:
            return f"cast(:{column} as text[])" if column == "scene_types" else f"cast(:{column} as bigint[])"
        return f":{column}"

    insert_params = ", ".join(_param(c) for c in columns)
    updates = ", ".join(
        f"{c} = excluded.{c}" for c in columns if c != "technique_id"
    )
    with engine.begin() as connection:
        row = connection.execute(
            text(
                f"insert into technique_cards ({insert_columns}) values ({insert_params}) "
                f"on conflict (technique_id) do update set {updates}, "
                "version = technique_cards.version + 1, updated_at = now() "
                "returning id"
            ),
            values,
        ).first()
    return int(row[0])


def list_cards(
    engine: Engine,
    *,
    department: str | None = None,
    book_id: int | None = None,
    status: str | None = None,
    query: str | None = None,
    limit: int = 20,
) -> list[dict[str, Any]]:
    where = ["1 = 1"]
    params: dict[str, Any] = {"limit": max(1, min(limit, 100))}
    if department:
        where.append("target_department = :department")
        params["department"] = department
    if book_id:
        where.append("source_book_id = :book_id")
        params["book_id"] = book_id
    if status:
        where.append("validation_status = :status")
        params["status"] = status
    if query:
        where.append(
            "(technique_name ilike :q or mechanism ilike :q or problem_to_solve ilike :q "
            "or narrative_purpose ilike :q)"
        )
        params["q"] = f"%{query}%"
    sql = (
        f"select {_COLUMNS} from technique_cards where {' and '.join(where)} "
        "order by target_department, technique_id limit :limit"
    )
    with engine.connect() as connection:
        rows = connection.execute(text(sql), params).all()
    return [dict(row._mapping) for row in rows]


def get_card(engine: Engine, technique_id: str) -> dict[str, Any] | None:
    with engine.connect() as connection:
        row = connection.execute(
            text(f"select {_COLUMNS} from technique_cards where technique_id = :tid"),
            {"tid": technique_id},
        ).first()
    return dict(row._mapping) if row else None


def set_validation(
    engine: Engine, technique_id: str, *, status: str, note: str = "",
) -> bool:
    if status not in {"draft", "verified", "limited", "rejected"}:
        raise ValueError("unknown validation status")
    with engine.begin() as connection:
        row = connection.execute(
            text(
                "update technique_cards set validation_status = :status, "
                "validation_note = :note, updated_at = now() "
                "where technique_id = :tid returning id"
            ),
            {"status": status, "note": note, "tid": technique_id},
        ).first()
    return row is not None
