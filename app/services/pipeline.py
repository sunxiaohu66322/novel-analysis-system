from __future__ import annotations

import logging
import threading
from typing import Any

from sqlalchemy import text

from app.clients.llm_client import JsonLLMClient
from app.config import Settings
from app.db import distillation_repo
from app.db import intimacy_repo
from app.services.distiller import BookDistiller
from app.services.intimacy_research import IntimacyResearcher

logger = logging.getLogger(__name__)

"""一条流水线跑到底（AutoPipeline）。

目标：作者只做一件事——把书传上来。之后索引、全书蒸馏、亲密戏研究
按顺序自己往下走，页面只负责显示走到哪了，不需要人点第二步、第三步。

状态机（每 20 秒扫一遍带 auto_pipeline 标记的书）：

    pending/splitting/...  → 确保有一个索引 job 在跑（没有就补一个）
    ready                  → 没有当前版本的蒸馏 → 起一个蒸馏线程
    distillation ready     → 没有亲密戏档案     → 起一次亲密戏扫描

同一本书同时只跑一件事；失败不重试轰炸，只在 pipeline_note 里写原因。
"""

POLL_SECONDS = 20
INDEX_STATUSES = ("splitting", "screening", "evaluating", "annotating", "embedding", "indexing")


class AutoPipeline:
    def __init__(self, *, repository: Any, settings: Settings) -> None:
        self.repository = repository
        self.engine = repository.engine
        self.settings = settings
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._busy: set[int] = set()
        self._distill_book: int | None = None
        self._lock = threading.Lock()

    # ------------------------------------------------------------- lifecycle

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._fail_orphan_distillations()
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._loop, name="auto-pipeline", daemon=True,
        )
        self._thread.start()
        logger.info("auto pipeline started")

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)

    def _fail_orphan_distillations(self) -> None:
        """容器重启后，正在跑的蒸馏线程已经消失，行还停在 running。

        不处理的话页面永远显示"蒸馏中"，而流水线也不会重跑。启动时标失败，
        让流水线按正常路径重来。
        """

        try:
            with self.engine.begin() as connection:
                connection.execute(
                    text(
                        "update book_distillations set status = 'failed', "
                        "error_message = coalesce(error_message, 'interrupted by restart') "
                        "where status in ('running', 'pending')"
                    )
                )
        except Exception:  # noqa: BLE001
            logger.warning("orphan_distillation_cleanup_failed")

    def _loop(self) -> None:
        while not self._stop.wait(POLL_SECONDS):
            try:
                self.tick()
            except Exception:  # noqa: BLE001 - 巡检失败不该拖垮服务
                logger.exception("auto_pipeline_tick_failed")

    # ------------------------------------------------------------------ tick

    def tick(self) -> None:
        if not self._model_ready():
            # 模型没起来时不要空转：不要去排任务、不要消耗重试次数，
            # 只在 note 里写清楚"在等模型"，页面一眼能看出来不是软件坏了。
            self._note_waiting()
            return

        with self.engine.connect() as connection:
            books = connection.execute(
                text(
                    "select id, title, status, current_version from books "
                    "where auto_pipeline and status <> 'ready' "
                    "union all "
                    "select id, title, status, current_version from books "
                    "where auto_pipeline and status = 'ready'"
                )
            ).all()

        for row in books:
            book_id = int(row._mapping["id"])
            status = str(row._mapping["status"])
            version = int(row._mapping["current_version"] or 0)
            with self._lock:
                if book_id in self._busy:
                    continue
            try:
                self._advance(book_id, status, version, str(row._mapping["title"]))
            except Exception:  # noqa: BLE001
                logger.exception("auto_pipeline_advance_failed", extra={"book_id": book_id})

    def _llm_can_serve(self) -> bool:
        """千问底座能不能真的完成一次请求（1 token 探针）。

        有些时候 /health 是 200，但模型实例正在被释放，真正请求会 409。
        阶段开跑前先探一次，避免让一本书白跑到一半再失败。
        """

        try:
            import httpx
            import json as _json

            base = self.settings.llm_base_url.rstrip("/")
            key = self.settings.llm_api_key.get_secret_value() if self.settings.llm_api_key else ""
            body = {
                "model": self.settings.llm_model,
                "messages": [{"role": "user", "content": "hi"}],
                "max_tokens": 1,
                "stream": False,
            }
            with httpx.Client(timeout=90.0) as client:
                response = client.post(
                    f"{base}/chat/completions",
                    json=body,
                    headers={"Authorization": f"Bearer {key}"},
                )
                return response.status_code == 200
        except Exception:  # noqa: BLE001
            return False

    def _advance(self, book_id: int, status: str, version: int, title: str) -> None:
        if status == "failed":
            # 失败自动重排，但最多三次，避免死循环烧模型
            with self.engine.connect() as connection:
                failed = connection.execute(
                    text(
                        "select count(*) from index_jobs where book_id = :book_id "
                        "and job_type = 'index' and status = 'failed'"
                    ),
                    {"book_id": book_id},
                ).scalar() or 0
            if int(failed) >= 3:
                self._note(book_id, "索引连续失败三次，已停止自动重试，请查看错误")
                return
            with self.engine.begin() as connection:
                connection.execute(
                    text("update books set status = 'pending', error_message = null where id = :book_id"),
                    {"book_id": book_id},
                )
            self._note(book_id, f"索引失败，自动第 {int(failed) + 1} 次重排")
            return

        if status in INDEX_STATUSES or status in {"pending", "converting"}:
            if str(getattr(self.settings, "index_llm_mode", "auto")).lower() != "rule":
                if not self._llm_can_serve():
                    self._note(
                        book_id,
                        "千问底座无法完成请求（模型过大被释放）。"
                        "可切 INDEX_LLM_MODE=rule 先用 Ollama 跑通，或换更小的模型。",
                    )
                    return
            self._ensure_index_job(book_id, status)
            return

        if status == "ready" and version > 0:
            if not bool(getattr(self.settings, "auto_distill_enabled", True)):
                self._note(book_id, "索引完成；自动蒸馏已关闭（等可用的大模型）")
                return
            # 蒸馏串行：一次只跑一本。单卡单槽，三本同时跑只会互相拖死。
            with self._lock:
                busy = self._distill_book
            if busy is not None and busy != book_id:
                self._note(book_id, f"蒸馏排队中：等 #{busy} 跑完")
                return
            latest = distillation_repo.get_latest(self.engine, book_id)
            if latest is None or latest.get("status") in {"failed", None}:
                self._run_in_thread(book_id, self._distill, book_id, version)
                return
            if latest.get("status") == "ready":
                profiles = intimacy_repo.get_profiles(self.engine, book_id, limit=1)
                if not profiles:
                    self._run_in_thread(book_id, self._intimacy, book_id)

    # --------------------------------------------------------------- actions

    def _ensure_index_job(self, book_id: int, status: str) -> None:
        with self.engine.connect() as connection:
            active = connection.execute(
                text(
                    "select id from index_jobs where book_id = :book_id "
                    "and job_type = 'index' "
                    "and status in ('queued','leased','running','retrying') limit 1"
                ),
                {"book_id": book_id},
            ).first()
            others = connection.execute(
                text(
                    "select book_id from index_jobs where book_id <> :book_id "
                    "and job_type = 'index' "
                    "and status in ('queued','leased','running','retrying') limit 1"
                ),
                {"book_id": book_id},
            ).first()
        if active:
            return
        if others:
            # 一台 8G 显卡同时只喂得起一个推理请求：别的书在索引时，
            # 这本书排队等待，避免两个线程同时打模型把服务打挂。
            self._note(book_id, f"等待其他书索引完成（当前 #{int(others[0])}）")
            return
        job = self.repository.enqueue_index_job(book_id)
        logger.info("auto_pipeline_requeued_index", extra={
            "book_id": book_id, "status": status, "job_id": job.get("id"),
        })
        self._note(book_id, f"自动补索引任务（原本停在 {status}）")

    def _distill(self, book_id: int, version: int) -> None:
        with self._lock:
            self._distill_book = book_id
        client: JsonLLMClient = _build_client(self.settings)
        try:
            run_id = distillation_repo.create_run(
                self.engine, book_id=book_id, version=version,
                model=client.model, prompt_version="distill-v1",
            )
            distiller = BookDistiller(engine=self.engine, llm_client=client, settings=self.settings)
            self._note(book_id, "全书蒸馏进行中")
            distiller.run(book_id=book_id, version=version, run_id=run_id)
            self._note(book_id, "全书蒸馏完成")
        finally:
            client.close()
            with self._lock:
                self._distill_book = None

    def _intimacy(self, book_id: int) -> None:
        client = _build_client(self.settings)
        try:
            researcher = IntimacyResearcher(engine=self.engine, llm_client=client, settings=self.settings)
            self._note(book_id, "亲密戏研究进行中")
            stats = researcher.run(book_id=book_id)
            self._note(book_id, f"亲密戏研究完成：{stats.get('researched', 0)} 场")
        finally:
            client.close()

    # ---------------------------------------------------------------- helpers

    def _run_in_thread(self, book_id: int, fn: Any, *args: Any) -> None:
        with self._lock:
            if book_id in self._busy:
                return
            self._busy.add(book_id)

        def runner() -> None:
            try:
                fn(*args)
            except Exception as exc:  # noqa: BLE001
                logger.exception("auto_pipeline_step_failed", extra={"book_id": book_id})
                self._note(book_id, f"失败：{str(exc)[:120]}")
            finally:
                with self._lock:
                    self._busy.discard(book_id)

        threading.Thread(target=runner, name=f"auto-pipeline-{book_id}", daemon=True).start()

    def _model_ready(self) -> bool:
        """底座是否可用。

        只做 TCP 连通性检查，不发 HTTP 健康请求：llama.cpp 是单槽服务，
        正在生成时 /health 会排在请求后面，HTTP 探活会被误判成"没起来"，
        流水线因此误挂起。端口能连上就算活。
        """

        from urllib.parse import urlparse
        import socket

        urls = [self.settings.llm_base_url]
        fallback = (getattr(self.settings, "llm_fallback_base_url", "") or "").strip()
        if fallback:
            urls.append(fallback)

        for url in urls:
            if not url:
                continue
            parsed = urlparse(url)
            host = parsed.hostname
            port = parsed.port or (443 if parsed.scheme == "https" else 80)
            if not host:
                continue
            try:
                with socket.create_connection((host, port), timeout=3):
                    return True
            except OSError:
                continue
        return False

    def _note_waiting(self) -> None:
        try:
            with self.engine.begin() as connection:
                connection.execute(
                    text(
                        "update books set pipeline_note = '模型未就绪，流水线挂起等待', "
                        "pipeline_updated_at = now() "
                        "where auto_pipeline and status not in ('ready') "
                        "and pipeline_note not like '%模型未就绪%'"
                    )
                )
        except Exception:  # noqa: BLE001
            logger.warning("auto_pipeline_note_waiting_failed")

    def _note(self, book_id: int, note: str) -> None:
        try:
            with self.engine.begin() as connection:
                connection.execute(
                    text(
                        "update books set pipeline_note = :note, "
                        "pipeline_updated_at = now() where id = :book_id"
                    ),
                    {"note": note[:200], "book_id": book_id},
                )
        except Exception:  # noqa: BLE001
            logger.warning("auto_pipeline_note_failed", extra={"book_id": book_id})


def _build_client(settings: Settings) -> JsonLLMClient:
    from app.clients.llm_client import build_llm_client

    if settings.distill_llm_base_url.strip():
        override = settings.model_copy(update={
            "llm_base_url": settings.distill_llm_base_url.strip(),
            "llm_model": settings.distill_llm_model.strip() or settings.llm_model,
            "llm_api_key": settings.distill_llm_api_key,
        })
        return build_llm_client(override)
    return build_llm_client(settings)
