"""长篇文学分析的持久化（PostgreSQL，独立表，raw SQL）。

不做大型数据库服务；状态与结果直接落库，异常退出后未完成批次不得被标记成功：
`status` 只由本进程在拿到模型完整响应后写成 `completed`，
`running` 在进程重启时由 `recover_running` 改回 `pending`。
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Sequence

from sqlalchemy import text


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def cache_key(source_hash: str, batch_index: int, prompt_version: str,
              model_fingerprint: str, input_hash: str) -> str:
    raw = "|".join([source_hash, str(batch_index), prompt_version, model_fingerprint, input_hash])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class LongformRepo:
    def __init__(self, engine: Any) -> None:
        self.engine = engine

    # ------------------------------------------------------------- runs
    def create_run(
        self,
        *,
        book_id: int,
        version: int,
        source_hash: str,
        source_path: str,
        line_source: str,
        model: str,
        model_fingerprint: str,
        prompt_version: str,
        ctx_size: int,
        max_input_tokens: int,
        max_output_tokens: int,
        safety_margin: float,
        temperature: float,
    ) -> int:
        with self.engine.begin() as connection:
            row = connection.execute(
                text(
                    """
                    insert into longform_runs (
                        book_id, version, source_hash, source_path, line_source,
                        status, stage, model, model_fingerprint, prompt_version,
                        ctx_size, max_input_tokens, max_output_tokens,
                        safety_margin, temperature
                    ) values (
                        :book_id, :version, :source_hash, :source_path, :line_source,
                        'pending', 'split', :model, :model_fingerprint, :prompt_version,
                        :ctx_size, :max_input_tokens, :max_output_tokens,
                        :safety_margin, :temperature
                    ) returning id
                    """
                ),
                {
                    "book_id": book_id, "version": version, "source_hash": source_hash,
                    "source_path": source_path, "line_source": line_source,
                    "model": model, "model_fingerprint": model_fingerprint,
                    "prompt_version": prompt_version, "ctx_size": ctx_size,
                    "max_input_tokens": max_input_tokens,
                    "max_output_tokens": max_output_tokens,
                    "safety_margin": safety_margin, "temperature": temperature,
                },
            ).scalar_one()
        return int(row)

    def get_run(self, run_id: int) -> dict[str, Any] | None:
        with self.engine.connect() as connection:
            row = connection.execute(
                text("select * from longform_runs where id = :id"), {"id": run_id}
            ).mappings().first()
        return dict(row) if row else None

    def latest_run(self, book_id: int) -> dict[str, Any] | None:
        with self.engine.connect() as connection:
            row = connection.execute(
                text(
                    "select * from longform_runs where book_id = :book_id "
                    "order by id desc limit 1"
                ),
                {"book_id": book_id},
            ).mappings().first()
        return dict(row) if row else None

    def set_status(self, run_id: int, status: str, *, stage: str | None = None,
                   error: str | None = None, finished: bool = False) -> None:
        pieces = ["status = :status", "updated_at = now()"]
        params: dict[str, Any] = {"id": run_id, "status": status}
        if stage is not None:
            pieces.append("stage = :stage")
            params["stage"] = stage[:60]
        if error is not None:
            pieces.append("error = :error")
            params["error"] = error[:2000]
        if finished:
            pieces.append("finished_at = now()")
        with self.engine.begin() as connection:
            connection.execute(
                text(f"update longform_runs set {', '.join(pieces)} where id = :id"), params,
            )

    def merge_stats(self, run_id: int, patch: dict[str, Any]) -> None:
        with self.engine.begin() as connection:
            connection.execute(
                text(
                    "update longform_runs set stats = stats || cast(:patch as jsonb), "
                    "updated_at = now() where id = :id"
                ),
                {"id": run_id, "patch": _json(patch)},
            )

    def refresh_counters(self, run_id: int) -> dict[str, Any]:
        with self.engine.begin() as connection:
            row = connection.execute(
                text(
                    """
                    update longform_runs set
                        total_batches = coalesce(c.total, 0),
                        completed_batches = coalesce(c.completed, 0),
                        failed_batches = coalesce(c.failed, 0),
                        processed_tokens = coalesce(c.prompt_tokens, 0),
                        output_tokens = coalesce(c.completion_tokens, 0),
                        elapsed_ms = coalesce(c.elapsed_ms, 0),
                        coverage = case when coalesce(c.total, 0) = 0 then 0
                                   else coalesce(c.completed, 0)::double precision / c.total end,
                        updated_at = now()
                    from (
                        select run_id,
                               count(*) as total,
                               count(*) filter (where status = 'completed') as completed,
                               count(*) filter (where status = 'failed') as failed,
                               sum(prompt_tokens) as prompt_tokens,
                               sum(completion_tokens) as completion_tokens,
                               sum(elapsed_ms) as elapsed_ms
                        from longform_batches where run_id = :id group by run_id
                    ) c
                    where longform_runs.id = c.run_id and longform_runs.id = :id
                    returning longform_runs.*
                    """
                ),
                {"id": run_id},
            ).mappings().first()
        return dict(row) if row else {}

    def recover_running(self) -> int:
        """程序异常退出后，把卡在 running 的批次与汇总改回 pending。"""

        with self.engine.begin() as connection:
            connection.execute(
                text("update longform_batches set status = 'pending', updated_at = now() "
                     "where status = 'running'")
            )
            connection.execute(
                text("update longform_summaries set status = 'pending', updated_at = now() "
                     "where status = 'running'")
            )
            connection.execute(
                text("update longform_runs set status = 'paused', stage = 'recovered', "
                     "updated_at = now() where status = 'running'")
            )

    def reset_running(self, run_id: int) -> int:
        """线程已死但状态还停在 running 的批次，重新排队。"""

        with self.engine.begin() as connection:
            rows = connection.execute(
                text(
                    "update longform_batches set status = 'pending', updated_at = now() "
                    "where run_id = :id and status = 'running' returning id"
                ),
                {"id": run_id},
            ).scalars().all()
        return len(rows)

    # ----------------------------------------------------------- batches
    def replace_batches(self, run_id: int, drafts: Sequence[Any], *,
                        prompt_version: str, model_fingerprint: str,
                        source_hash: str) -> None:
        with self.engine.begin() as connection:
            connection.execute(
                text("delete from longform_batches where run_id = :id"), {"id": run_id}
            )
            for draft in drafts:
                input_hash = hashlib.sha256(draft.text.encode("utf-8")).hexdigest()
                connection.execute(
                    text(
                        """
                        insert into longform_batches (
                            run_id, batch_index, chapter_start, chapter_end, start_line,
                            end_line, token_count, char_count, prompt_version,
                            model_fingerprint, input_hash, cache_key, split_reason, body
                        ) values (
                            :run_id, :batch_index, :chapter_start, :chapter_end, :start_line,
                            :end_line, :token_count, :char_count, :prompt_version,
                            :model_fingerprint, :input_hash, :cache_key, :split_reason, :body
                        )
                        """
                    ),
                    {
                        "run_id": run_id,
                        "batch_index": draft.batch_index,
                        "chapter_start": draft.chapter_start,
                        "chapter_end": draft.chapter_end,
                        "start_line": draft.start_line,
                        "end_line": draft.end_line,
                        "token_count": draft.token_count,
                        "char_count": draft.char_count,
                        "prompt_version": prompt_version,
                        "model_fingerprint": model_fingerprint,
                        "input_hash": input_hash,
                        "cache_key": cache_key(source_hash, draft.batch_index,
                                                prompt_version, model_fingerprint, input_hash),
                        "split_reason": draft.split_reason,
                        "body": draft.text,
                    },
                )
        self.refresh_counters(run_id)

    def append_batches(self, run_id: int, drafts: Sequence[Any], *,
                       prompt_version: str, model_fingerprint: str,
                       source_hash: str) -> None:
        """批次因上下文溢出被拆小后，追加新的批次行（索引续接）。"""

        with self.engine.begin() as connection:
            max_index = connection.execute(
                text("select coalesce(max(batch_index), -1) from longform_batches where run_id = :id"),
                {"id": run_id},
            ).scalar_one()
            for offset, draft in enumerate(drafts, start=1):
                index = int(max_index) + offset
                input_hash = hashlib.sha256(draft.text.encode("utf-8")).hexdigest()
                connection.execute(
                    text(
                        """
                        insert into longform_batches (
                            run_id, batch_index, chapter_start, chapter_end, start_line,
                            end_line, token_count, char_count, prompt_version,
                            model_fingerprint, input_hash, cache_key, split_reason,
                            shrink_level, body
                        ) values (
                            :run_id, :batch_index, :chapter_start, :chapter_end, :start_line,
                            :end_line, :token_count, :char_count, :prompt_version,
                            :model_fingerprint, :input_hash, :cache_key, :split_reason,
                            :shrink_level, :body
                        )
                        """
                    ),
                    {
                        "run_id": run_id,
                        "batch_index": index,
                        "chapter_start": draft.chapter_start,
                        "chapter_end": draft.chapter_end,
                        "start_line": draft.start_line,
                        "end_line": draft.end_line,
                        "token_count": draft.token_count,
                        "char_count": draft.char_count,
                        "prompt_version": prompt_version,
                        "model_fingerprint": model_fingerprint,
                        "input_hash": input_hash,
                        "cache_key": cache_key(source_hash, index, prompt_version,
                                                model_fingerprint, input_hash),
                        "split_reason": draft.split_reason,
                        "shrink_level": draft.meta.get("shrink_level", 1) if draft.meta else 1,
                        "body": draft.text,
                    },
                )
        self.refresh_counters(run_id)

    def list_batches(self, run_id: int) -> list[dict[str, Any]]:
        with self.engine.connect() as connection:
            rows = connection.execute(
                text("select * from longform_batches where run_id = :id order by batch_index"),
                {"id": run_id},
            ).mappings().all()
        return [dict(row) for row in rows]

    def next_pending_batch(self, run_id: int) -> dict[str, Any] | None:
        with self.engine.connect() as connection:
            row = connection.execute(
                text(
                    "select * from longform_batches where run_id = :id and status = 'pending' "
                    "order by batch_index limit 1"
                ),
                {"id": run_id},
            ).mappings().first()
        return dict(row) if row else None

    def mark_batch(self, batch_id: int, status: str, *, error: str = "",
                   result: Any = None, elapsed_ms: int = 0,
                   prompt_tokens: int = 0, completion_tokens: int = 0,
                   tokens_per_sec: float = 0.0, bump_attempts: bool = False) -> None:
        pieces = ["status = :status", "updated_at = now()", "error = :error"]
        params: dict[str, Any] = {"id": batch_id, "status": status, "error": error[:2000]}
        if bump_attempts:
            pieces.append("attempts = attempts + 1")
        if result is not None:
            pieces.append("result = cast(:result as jsonb)")
            params["result"] = _json(result)
        if elapsed_ms:
            pieces += ["elapsed_ms = :elapsed_ms", "prompt_tokens = :prompt_tokens",
                       "completion_tokens = :completion_tokens", "tokens_per_sec = :tps"]
            params.update({"elapsed_ms": elapsed_ms, "prompt_tokens": prompt_tokens,
                           "completion_tokens": completion_tokens, "tps": tokens_per_sec})
        if status in ("completed", "failed", "skipped"):
            pieces.append("finished_at = now()")
        with self.engine.begin() as connection:
            connection.execute(
                text(f"update longform_batches set {', '.join(pieces)} where id = :id"), params,
            )

    def cached_result(self, key: str) -> dict[str, Any] | None:
        with self.engine.connect() as connection:
            row = connection.execute(
                text(
                    "select result from longform_batches where cache_key = :key "
                    "and status = 'completed' and result is not null "
                    "order by id desc limit 1"
                ),
                {"key": key},
            ).mappings().first()
        return dict(row["result"]) if row and row["result"] else None

    # ---------------------------------------------------------- summaries
    def list_summaries(self, run_id: int, level: int) -> list[dict[str, Any]]:
        with self.engine.connect() as connection:
            rows = connection.execute(
                text("select * from longform_summaries where run_id = :id and level = :level "
                     "order by group_index"),
                {"id": run_id, "level": level},
            ).mappings().all()
        return [dict(row) for row in rows]

    def upsert_summary(self, run_id: int, *, level: int, group_index: int,
                       chapter_start: int, chapter_end: int, batch_start: int,
                       batch_end: int, input_hash: str, prompt_version: str,
                       model_fingerprint: str) -> int:
        with self.engine.begin() as connection:
            row = connection.execute(
                text(
                    """
                    insert into longform_summaries (
                        run_id, level, group_index, chapter_start, chapter_end,
                        batch_start, batch_end, input_hash, prompt_version,
                        model_fingerprint, status
                    ) values (
                        :run_id, :level, :group_index, :chapter_start, :chapter_end,
                        :batch_start, :batch_end, :input_hash, :prompt_version,
                        :model_fingerprint, 'pending'
                    )
                    on conflict (run_id, level, group_index) do update set
                        chapter_start = excluded.chapter_start,
                        chapter_end = excluded.chapter_end,
                        batch_start = excluded.batch_start,
                        batch_end = excluded.batch_end,
                        input_hash = excluded.input_hash,
                        status = case
                            when longform_summaries.input_hash = excluded.input_hash
                             and longform_summaries.status = 'completed'
                            then 'completed' else 'pending' end,
                        updated_at = now()
                    returning id
                    """
                ),
                {
                    "run_id": run_id, "level": level, "group_index": group_index,
                    "chapter_start": chapter_start, "chapter_end": chapter_end,
                    "batch_start": batch_start, "batch_end": batch_end,
                    "input_hash": input_hash, "prompt_version": prompt_version,
                    "model_fingerprint": model_fingerprint,
                },
            ).scalar_one()
        return int(row)

    def mark_summary(self, summary_id: int, status: str, *, result: Any = None,
                     error: str = "", elapsed_ms: int = 0) -> None:
        pieces = ["status = :status", "updated_at = now()", "error = :error"]
        params: dict[str, Any] = {"id": summary_id, "status": status, "error": error[:2000]}
        if result is not None:
            pieces.append("result = cast(:result as jsonb)")
            params["result"] = _json(result)
        if elapsed_ms:
            pieces.append("elapsed_ms = :elapsed_ms")
            params["elapsed_ms"] = elapsed_ms
        with self.engine.begin() as connection:
            connection.execute(
                text(f"update longform_summaries set {', '.join(pieces)} where id = :id"), params,
            )

    def summary_by_key(self, run_id: int, level: int, group_index: int) -> dict[str, Any] | None:
        with self.engine.connect() as connection:
            row = connection.execute(
                text("select * from longform_summaries where run_id = :id and level = :level "
                     "and group_index = :g"),
                {"id": run_id, "level": level, "g": group_index},
            ).mappings().first()
        return dict(row) if row else None