from __future__ import annotations

import json
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Engine

"""Persistence helpers for book distillations.

Kept separate from PostgresRepository so the distillation feature can evolve
without touching the indexing hot path.
"""

_COLUMNS = (
    "id, book_id, version, status, stage, progress_current, progress_total, "
    "fingerprint, chapter_profiles, characters, relations, structure, "
    "techniques, recipe, report_md, model, prompt_version, error_message, "
    "created_at, updated_at"
)


def _as_row(row: Any) -> dict[str, Any] | None:
    if row is None:
        return None
    return dict(row._mapping)


def get_book(engine: Engine, book_id: int) -> dict[str, Any] | None:
    with engine.connect() as connection:
        row = connection.execute(
            text(
                "select id, title, author, status, current_version, total_chapters, "
                "total_scenes, selected_scenes from books where id = :book_id"
            ),
            {"book_id": book_id},
        ).first()
    return _as_row(row)


def list_chapters(engine: Engine, book_id: int) -> list[dict[str, Any]]:
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                "select chapter_index, title, raw_text, char_count from chapters "
                "where book_id = :book_id order by chapter_index"
            ),
            {"book_id": book_id},
        ).all()
    return [dict(row._mapping) for row in rows]


def get_latest(engine: Engine, book_id: int) -> dict[str, Any] | None:
    with engine.connect() as connection:
        row = connection.execute(
            text(
                f"select {_COLUMNS} from book_distillations "
                "where book_id = :book_id order by version desc limit 1"
            ),
            {"book_id": book_id},
        ).first()
    return _as_row(row)


def get_run(engine: Engine, run_id: int) -> dict[str, Any] | None:
    with engine.connect() as connection:
        row = connection.execute(
            text(f"select {_COLUMNS} from book_distillations where id = :run_id"),
            {"run_id": run_id},
        ).first()
    return _as_row(row)


def create_run(
    engine: Engine,
    *,
    book_id: int,
    version: int,
    model: str,
    prompt_version: str,
) -> int:
    with engine.begin() as connection:
        row = connection.execute(
            text(
                "insert into book_distillations "
                "(book_id, version, status, stage, model, prompt_version) "
                "values (:book_id, :version, 'pending', 'queued', :model, :prompt_version) "
                "on conflict (book_id, version) do update set "
                "status = 'pending', stage = 'queued', error_message = null, "
                "model = excluded.model, prompt_version = excluded.prompt_version, "
                "updated_at = now() "
                "returning id"
            ),
            {
                "book_id": book_id,
                "version": version,
                "model": model,
                "prompt_version": prompt_version,
            },
        ).first()
    return int(row[0])


def mark_running_target(engine: Engine, run_id: int) -> None:
    """Reject a stale run that a newer one already replaced."""

    with engine.begin() as connection:
        current = connection.execute(
            text('select status, stage from book_distillations where id = :run_id'),
            {"run_id": run_id},
        ).first()
        if current is None:
            return
        connection.execute(
            text(
                "update book_distillations set status = 'running', stage = 'starting', "
                "error_message = null, updated_at = now() where id = :run_id"
            ),
            {"run_id": run_id},
        )


def set_progress(
    engine: Engine,
    run_id: int,
    *,
    stage: str | None = None,
    current: int | None = None,
    total: int | None = None,
) -> None:
    fields = ["updated_at = now()"]
    params: dict[str, Any] = {"run_id": run_id}
    if stage is not None:
        fields.append("stage = :stage")
        params["stage"] = stage
    if current is not None:
        fields.append("progress_current = :current")
        params["current"] = current
    if total is not None:
        fields.append("progress_total = :total")
        params["total"] = total
    with engine.begin() as connection:
        connection.execute(
            text(f"update book_distillations set {', '.join(fields)} where id = :run_id"),
            params,
        )


_JSON_FIELDS = {
    "fingerprint",
    "chapter_profiles",
    "characters",
    "relations",
    "structure",
    "techniques",
    "recipe",
}


def save_partial(engine: Engine, run_id: int, **fields: Any) -> None:
    """Persist one payload group; JSON values are serialised explicitly."""

    assignments = ["updated_at = now()"]
    params: dict[str, Any] = {"run_id": run_id}
    for key, value in fields.items():
        if key not in _JSON_FIELDS and key != "report_md":
            raise KeyError(f"unsupported distillation field: {key}")
        assignments.append(f"{key} = cast(:{key} as jsonb)" if key in _JSON_FIELDS
                           else f"{key} = :{key}")
        params[key] = json.dumps(value, ensure_ascii=False) if key in _JSON_FIELDS else value
    with engine.begin() as connection:
        connection.execute(
            text(f"update book_distillations set {', '.join(assignments)} where id = :run_id"),
            params,
        )


def finish_run(engine: Engine, run_id: int, *, status: str, error: str | None = None) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "update book_distillations set status = :status, stage = :stage, "
                "error_message = :error, updated_at = now() where id = :run_id"
            ),
            {
                "run_id": run_id,
                "status": status,
                "stage": "done" if status == "ready" else "failed",
                "error": error,
            },
        )
