from __future__ import annotations

import hashlib
import json
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Engine

"""Persistence for adult-intimacy scene research (V3.0 layer I3/I4).

Separate from book_distillations on purpose: an intimacy profile is per *scene*
and can be re-run without touching the whole-book run state.
"""

_COLUMNS = (
    "id, book_id, scene_id, chapter_start_index, chapter_end_index, intimacy_types, "
    "explicitness, char_count, tracks, devices, evidence, metrics, source_type, "
    "source_model, prompt_version, content_hash, status, created_at, updated_at"
)


def content_hash(scene_text: str, prompt_version: str, model: str) -> str:
    payload = f"{prompt_version}|{model}|{scene_text}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:32]


def list_candidate_scenes(engine: Engine, book_id: int) -> list[dict[str, Any]]:
    """Scenes worth researching, cheapest signal first.

    A scene is a candidate when it already carries an intimacy flag, or when its
    text trips the lexical prefilter. The prefilter is deliberately broad: a
    missed sex scene costs more than a false positive (the LLM just returns
    'not intimacy' and we drop it).
    """

    with engine.connect() as connection:
        rows = connection.execute(
            text(
                "select s.id, s.book_id, s.scene_index_in_book, s.chapter_start_index, "
                "s.chapter_end_index, s.text, s.char_count, s.scene_type, "
                "s.intimacy_flags, c.id as chapter_id, c.title as chapter_title "
                "from scenes s "
                "left join chapters c on c.book_id = s.book_id "
                "  and c.chapter_index = s.chapter_start_index "
                "where s.book_id = :book_id "
                "order by s.scene_index_in_book"
            ),
            {"book_id": book_id},
        ).all()
    return [dict(row._mapping) for row in rows]


def save_profile(engine: Engine, payload: dict[str, Any]) -> int:
    json_fields = ("tracks", "devices", "evidence", "metrics", "intimacy_types")
    values = {
        "book_id": payload["book_id"],
        "scene_id": payload.get("scene_id"),
        "chapter_start_index": int(payload.get("chapter_start_index") or 0),
        "chapter_end_index": int(payload.get("chapter_end_index") or 0),
        "intimacy_types": payload.get("intimacy_types") or [],
        "explicitness": int(payload.get("explicitness") or 0),
        "char_count": int(payload.get("char_count") or 0),
        "tracks": json.dumps(payload.get("tracks") or {}, ensure_ascii=False),
        "devices": json.dumps(payload.get("devices") or [], ensure_ascii=False),
        "evidence": json.dumps(payload.get("evidence") or [], ensure_ascii=False),
        "metrics": json.dumps(payload.get("metrics") or {}, ensure_ascii=False),
        "source_type": payload.get("source_type") or "model",
        "source_model": payload.get("source_model") or "",
        "prompt_version": payload.get("prompt_version") or "",
        "content_hash": payload.get("content_hash") or "",
        "status": payload.get("status") or "ready",
    }
    with engine.begin() as connection:
        row = connection.execute(
            text(
                "insert into intimacy_profiles "
                "(book_id, scene_id, chapter_start_index, chapter_end_index, intimacy_types, "
                " explicitness, char_count, tracks, devices, evidence, metrics, "
                " source_type, source_model, prompt_version, content_hash, status) values "
                "(:book_id, :scene_id, :chapter_start_index, :chapter_end_index, "
                " :intimacy_types, :explicitness, :char_count, cast(:tracks as jsonb), "
                " cast(:devices as jsonb), cast(:evidence as jsonb), cast(:metrics as jsonb), "
                " :source_type, :source_model, :prompt_version, :content_hash, :status) "
                "on conflict (scene_id, content_hash) do update set "
                " intimacy_types = excluded.intimacy_types, "
                " explicitness = excluded.explicitness, "
                " tracks = excluded.tracks, devices = excluded.devices, "
                " evidence = excluded.evidence, metrics = excluded.metrics, "
                " status = excluded.status, updated_at = now() "
                "returning id"
            ),
            values,
        ).first()
    return int(row[0])


def get_profiles(engine: Engine, book_id: int, *, limit: int = 100) -> list[dict[str, Any]]:
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                f"select {_COLUMNS} from intimacy_profiles "
                "where book_id = :book_id and status = 'ready' "
                "order by chapter_start_index, scene_id nulls last limit :limit"
            ),
            {"book_id": book_id, "limit": max(1, min(limit, 500))},
        ).all()
    return [dict(row._mapping) for row in rows]


def get_profile_by_scene(engine: Engine, scene_id: int) -> dict[str, Any] | None:
    with engine.connect() as connection:
        row = connection.execute(
            text(
                f"select {_COLUMNS} from intimacy_profiles "
                "where scene_id = :scene_id order by updated_at desc limit 1"
            ),
            {"scene_id": scene_id},
        ).first()
    return dict(row._mapping) if row else None


def list_devices(engine: Engine, book_id: int, *, limit: int = 200) -> list[dict[str, Any]]:
    """Flatten every device discovered in a book, for review and promotion."""

    with engine.connect() as connection:
        rows = connection.execute(
            text(
                "select id, scene_id, intimacy_types, devices, source_model, "
                "prompt_version, updated_at from intimacy_profiles "
                "where book_id = :book_id and status = 'ready' order by id desc limit :limit"
            ),
            {"book_id": book_id, "limit": max(1, min(limit, 500))},
        ).all()
    out: list[dict[str, Any]] = []
    for row in rows:
        mapping = row._mapping
        for device in mapping["devices"] or []:
            item = dict(device)
            item["scene_id"] = mapping["scene_id"]
            item["intimacy_types"] = mapping["intimacy_types"]
            item["profile_id"] = mapping["id"]
            out.append(item)
    return out
