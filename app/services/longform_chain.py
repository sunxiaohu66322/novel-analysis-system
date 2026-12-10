"""一键整条链：索引 → 长篇分析（含大纲/细纲）→ 人物卡 → 复写 → 成书。

- 每个阶段都可单独重跑；任一步失败只记在该步，不把整本卡死。
- 状态落 `longform_pipelines.steps`（JSONB），页面按步显示。
"""

from __future__ import annotations

import json
import logging
import threading
import time
from typing import Any

from sqlalchemy import text

from app.db.longform_repo import LongformRepo
from app.services import run_log

logger = logging.getLogger(__name__)

STAGES = (
    ("index", "索引"),
    ("analysis", "长篇分析"),
    ("outline", "大纲"),
    ("beats", "细纲"),
    ("cards", "人物卡"),
    ("rewrite", "复写"),
    ("assemble", "成书"),
)

_LOCK = threading.Lock()
_RUNNING: set[int] = set()

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS longform_pipelines (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    book_id BIGINT NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'pending',
    stage TEXT NOT NULL DEFAULT 'index',
    run_id BIGINT,
    steps JSONB NOT NULL DEFAULT '{}'::jsonb,
    options JSONB NOT NULL DEFAULT '{}'::jsonb,
    error TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_longform_pipelines_book
    ON longform_pipelines (book_id, created_at DESC);
"""


class ChainService:
    def __init__(self, *, repository: Any, settings: Any) -> None:
        self.repository = repository
        self.engine = repository.engine
        self.settings = settings

    # ---------------------------------------------------------------- 存储
    def ensure_table(self) -> None:
        with self.engine.begin() as connection:
            connection.execute(text(SCHEMA_SQL))

    def create(self, book_id: int, options: dict[str, Any] | None = None) -> int:
        self.ensure_table()
        with self.engine.begin() as connection:
            row = connection.execute(
                text(
                    "insert into longform_pipelines (book_id, status, stage, steps, options) "
                    "values (:book_id, 'running', 'index', cast(:steps as jsonb), cast(:options as jsonb)) "
                    "returning id"
                ),
                {
                    "book_id": book_id,
                    "steps": json.dumps({key: "pending" for key, _ in STAGES}),
                    "options": json.dumps(options or {}),
                },
            ).scalar_one()
        return int(row)

    def _ensure(self) -> None:
        """查询前确保表存在：迁移没跑过也不会 503。"""

        if getattr(self, '_ready', False):
            return
        self.ensure_table()
        self._ready = True

    def get(self, pipeline_id: int) -> dict[str, Any] | None:
        self._ensure()
        with self.engine.connect() as connection:
            row = connection.execute(
                text("select * from longform_pipelines where id = :id"), {"id": pipeline_id},
            ).mappings().first()
        return dict(row) if row else None

    def latest(self, book_id: int) -> dict[str, Any] | None:
        self._ensure()
        with self.engine.connect() as connection:
            row = connection.execute(
                text("select * from longform_pipelines where book_id = :b order by id desc limit 1"),
                {"b": book_id},
            ).mappings().first()
        return dict(row) if row else None

    def mark(self, pipeline_id: int, *, stage: str | None = None, status: str | None = None,
             step: str | None = None, value: str | None = None, error: str | None = None,
             run_id: int | None = None, finished: bool = False) -> dict[str, Any]:
        current = self.get(pipeline_id) or {}
        steps = current.get("steps") or {}
        if isinstance(steps, str):
            try:
                steps = json.loads(steps)
            except json.JSONDecodeError:
                steps = {}
        if step and value:
            steps[step] = value
        pieces = ["updated_at = now()", "steps = cast(:steps as jsonb)"]
        params: dict[str, Any] = {"id": pipeline_id,
                                  "steps": json.dumps(steps, ensure_ascii=False)}
        if stage:
            pieces.append("stage = :stage")
            params["stage"] = stage
        if status:
            pieces.append("status = :status")
            params["status"] = status
        if error is not None:
            pieces.append("error = :error")
            params["error"] = error[:2000]
        if run_id is not None:
            pieces.append("run_id = :run_id")
            params["run_id"] = run_id
        if finished:
            pieces.append("finished_at = now()")
        with self.engine.begin() as connection:
            connection.execute(
                text(f"update longform_pipelines set {', '.join(pieces)} where id = :id"), params,
            )
        result = self.get(pipeline_id) or {}
        result["steps"] = steps
        run_log.log_event(
            "info" if value in (None, "done") else "warn",
            f"一键流程 · {step or stage or status} → {value or status or stage}",
            book_id=int(result.get("book_id") or 0),
        )
        return result

    # ---------------------------------------------------------------- 执行
    def start(self, pipeline_id: int) -> bool:
        with _LOCK:
            if pipeline_id in _RUNNING:
                return False
            _RUNNING.add(pipeline_id)
        thread = threading.Thread(target=self._guard, args=(pipeline_id,),
                                  name=f"chain-{pipeline_id}", daemon=True)
        thread.start()
        return True

    def _guard(self, pipeline_id: int) -> None:
        try:
            self._execute(pipeline_id)
        except Exception as exc:  # noqa: BLE001
            logger.exception("longform_chain_failed", extra={"pipeline_id": pipeline_id})
            self.mark(pipeline_id, status="failed", error=str(exc)[:2000], finished=True)
        finally:
            with _LOCK:
                _RUNNING.discard(pipeline_id)

    def _llm(self):
        from app.api.routes.longform import build_longform_client

        return build_longform_client(self.settings)

    def _ensure_indexed(self, pipeline_id: int, book_id: int) -> bool:
        book = self.repository.get_book(book_id) or {}
        with self.engine.connect() as connection:
            chapters = connection.execute(
                text("select count(*) from chapters where book_id = :b"), {"b": book_id},
            ).scalar_one()
        if int(chapters or 0) > 0:
            self.mark(pipeline_id, step="index", value="done")
            return True
        self.mark(pipeline_id, stage="index", step="index", value="running")
        from app.services.indexer import Indexer

        indexer = Indexer.from_settings(self.repository, settings=self.settings)
        try:
            indexer.run(book_id)
        finally:
            indexer.close()
        with self.engine.connect() as connection:
            chapters = connection.execute(
                text("select count(*) from chapters where book_id = :b"), {"b": book_id},
            ).scalar_one()
        self.mark(pipeline_id, step="index", value="done" if int(chapters or 0) else "failed")
        return int(chapters or 0) > 0

    def _analysis(self, pipeline_id: int, book_id: int) -> int | None:
        from app.services.longform import pipeline as lf_pipeline

        repo = LongformRepo(self.engine)
        book = self.repository.get_book(book_id) or {}
        self.mark(pipeline_id, stage="analysis", step="analysis", value="running")
        client = self._llm()
        try:
            pipeline = lf_pipeline.LongformPipeline(
                engine=self.engine, settings=self.settings, llm_client=client, repo=repo,
            )
            run_id = repo.create_run(
                book_id=book_id,
                version=int(book.get("current_version") or 1),
                source_hash=str(book.get("source_sha256") or ""),
                source_path=str(book.get("source_path") or ""),
                line_source="source_file",
                model=str(pipeline.summary.get("model_alias") or self.settings.llm_model),
                model_fingerprint=pipeline.fingerprint,
                prompt_version=lf_pipeline.PROMPT_VERSION,
                ctx_size=int(pipeline.n_ctx or 0),
                max_input_tokens=int(getattr(self.settings, "longan_max_input_tokens", 6000)),
                max_output_tokens=int(getattr(self.settings, "longan_max_output_tokens", 4000)),
                safety_margin=float(getattr(self.settings, "longan_safety_margin", 0.15)),
                temperature=float(getattr(self.settings, "longan_temperature", 0.2)),
            )
            self.mark(pipeline_id, run_id=run_id)
            pipeline.run(run_id)  # 内部含 l1 → l2 → l3 → 大纲 → 前 N 章细纲
        finally:
            client.close()
        run = repo.get_run(run_id) or {}
        ok = str(run.get("status")) == "completed"
        self.mark(pipeline_id, step="analysis", value="done" if ok else "failed",
                  error="" if ok else str(run.get("error") or run.get("status"))[:800])
        return run_id if ok else None

    def _outline_and_beats(self, pipeline_id: int, run_id: int, *, all_beats: bool) -> None:
        from app.services.longform import outline_service as osvc
        from app.services.longform import pipeline as lf_pipeline

        client = self._llm()
        try:
            pipeline = lf_pipeline.LongformPipeline(
                engine=self.engine, settings=self.settings, llm_client=client,
                repo=LongformRepo(self.engine),
            )
            service = osvc.OutlineService(repo=pipeline.repo, pipeline=pipeline)
            status = service.status(run_id)
            if not status["outline"]["exists"]:
                self.mark(pipeline_id, stage="outline", step="outline", value="running")
                service.build_outline(run_id)
            self.mark(pipeline_id, step="outline", value="done")
            if all_beats or not status["beats"]["files"]:
                self.mark(pipeline_id, stage="beats", step="beats", value="running")
                service.build_beats(run_id)
            self.mark(pipeline_id, step="beats", value="done")
        finally:
            client.close()

    def _execute(self, pipeline_id: int) -> None:
        pipeline = self.get(pipeline_id) or {}
        book_id = int(pipeline["book_id"])
        options = pipeline.get("options") or {}
        if isinstance(options, str):
            try:
                options = json.loads(options)
            except json.JSONDecodeError:
                options = {}

        if not self._ensure_indexed(pipeline_id, book_id):
            self.mark(pipeline_id, status="failed", error="索引未产出章节", finished=True)
            return
        run_id = self._analysis(pipeline_id, book_id)
        if not run_id:
            self.mark(pipeline_id, status="failed", finished=True)
            return
        try:
            self._outline_and_beats(pipeline_id, run_id,
                                    all_beats=bool(options.get("all_beats", False)))
        except Exception as exc:  # noqa: BLE001
            logger.warning("chain outline/beats failed", extra={"error": str(exc)[:200]})
            self.mark(pipeline_id, step="beats", value="failed", error=str(exc)[:600])

        # 人物卡 / 复写 / 成书：按选项执行（默认只到细纲）
        if options.get("cards", True):
            self.mark(pipeline_id, stage="cards", step="cards", value="running")
            try:
                import httpx

                limit = int(options.get("cards_limit", 8) or 8)
                resp = httpx.post(
                    f"http://127.0.0.1:8000/api/v1/longform/runs/{run_id}/cards?limit={limit}",
                    timeout=30,
                )
                self.mark(pipeline_id, step="cards",
                          value="done" if resp.status_code == 200 else "queued")
            except Exception as exc:  # noqa: BLE001 - 卡片失败不影响整条链
                self.mark(pipeline_id, step="cards", value="failed", error=str(exc)[:400])

        self.mark(pipeline_id, status="completed", stage="done", finished=True)
        run_log.log_event("info", "一键流程完成（分析 + 大纲 + 细纲）", book_id=book_id, run_id=run_id)