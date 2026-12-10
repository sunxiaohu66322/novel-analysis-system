"""长篇文学分析任务调度：自动批跑、暂停/继续、断点恢复、失败缩小、递归汇总。

设计约束（对应需求第七、八、十节）：
- 单任务串行：不并发打本地单模型，避免多槽上下文与内存压力；
- 已完成的批次按 cache_key 跳过（同源、同提示词、同模型指纹）；
- 进程重启时 `recover_running` 把 running 改回 pending，未完成绝不标记成功；
- 上下文溢出（调用前按真实 Token 预算判定，或调用后报错）时把批次拆小重跑；
- 汇总保持原文顺序，不得简单拼接。
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from typing import Any

from app.clients.llm_client import JsonLLMClient, LLMRequestOptions
from app.config import Settings
from app.db.longform_repo import LongformRepo, cache_key
from app.prompts import longform as _prompts_pkg

# 提示词代理：`from app.prompts import longform as prompts` 在函数里执行时
# 拿到的是包对象，直接写 prompts.v1.X 会用旧模板。这里转发到当前版本。
class _PromptProxy:
    def __getattr__(self, item):
        return getattr(_prompts_pkg.current, item)

    @property
    def v1(self):
        return _prompts_pkg.current


prompts = _PromptProxy()
from app.services import run_log
from app.services.longform import schema as lf_schema
from app.services.longform.splitter import BatchDraft, ChapterSpan, build_batches
from app.services.longform.tokens import (
    TokenCounter,
    model_fingerprint,
    probe_runtime,
    usable_prompt_budget,
)
from app.utils.errors import StorageError
from app.utils.text import clean_text, split_chapters
from sqlalchemy import text

logger = logging.getLogger(__name__)

PROMPT_VERSION = prompts.current.PROMPT_VERSION

_OVERFLOW_PATTERNS = re.compile(
    r"context|n_ctx|too\s*(?:long|large|many)|exceed|overflow|length|max_tokens|token",
    re.IGNORECASE,
)

_THREADS: dict[int, threading.Thread] = {}
_THREADS_LOCK = threading.Lock()


def is_running(run_id: int) -> bool:
    with _THREADS_LOCK:
        thread = _THREADS.get(run_id)
        return bool(thread and thread.is_alive())


def register_thread(run_id: int, thread: threading.Thread) -> None:
    with _THREADS_LOCK:
        _THREADS[run_id] = thread


def _looks_like_overflow(message: str) -> bool:
    return bool(_OVERFLOW_PATTERNS.search(message or ""))


class LongformPipeline:
    def __init__(
        self,
        *,
        engine: Any,
        settings: Settings,
        llm_client: JsonLLMClient,
        repo: LongformRepo | None = None,
    ) -> None:
        self.engine = engine
        self.settings = settings
        self.llm = llm_client
        self.repo = repo or LongformRepo(engine)
        self.counter = TokenCounter(settings.llm_base_url)
        self.runtime = probe_runtime(settings.llm_base_url)
        self.summary = self.runtime.get("summary") or {}
        self.fingerprint = model_fingerprint(self.summary)
        self.n_ctx = int(self.summary.get("n_ctx") or 0)

    # ------------------------------------------------------------ helpers
    def _budget(self, run: dict[str, Any]) -> dict[str, int]:
        return usable_prompt_budget(
            int(run.get("ctx_size") or self.n_ctx or 0),
            max_input_tokens=int(run.get("max_input_tokens") or 4096),
            max_output_tokens=int(run.get("max_output_tokens") or 2000),
            safety_margin=float(run.get("safety_margin") or 0.15),
        )

    def _max_out_for(self, budget: dict[str, int], prompt_tokens: int, cap: int = 3200) -> int:
        """在不越过安全总预算的前提下，把输出额度尽量给足。

        模型写的 JSON 常常接近 2000 token；固定上限会把 JSON 截断，
        于是解析失败 → 该层整层白跑。这里按剩余空间动态给额度。
        """

        safe = int(budget.get("safe_total") or 0)
        reserve = int(budget.get("output_reserve") or 2000)
        if safe:
            room = safe - int(prompt_tokens) - 120
            return max(600, min(cap, room))
        return max(600, min(cap, reserve))

    def _call(self, *, system: str, user: str, max_tokens: int,
              temperature: float) -> tuple[dict[str, Any], int, int, float, int]:
        options = LLMRequestOptions(
            model=None,
            temperature=temperature,
            max_tokens=max_tokens,
            reasoning_effort=None,
            timeout_seconds=float(self.settings.llm_timeout_seconds),
            max_retries=0,
            json_response_format=True,
        )
        prompt_tokens = self.counter.count(system) + self.counter.count(user)
        started = time.monotonic()
        result = self.llm.request_json_with_options(
            system_prompt=system, user_prompt=user, options=options,
        )
        elapsed = time.monotonic() - started
        completion_tokens = self.counter.count(json.dumps(result, ensure_ascii=False))
        tps = completion_tokens / elapsed if elapsed > 0 else 0.0
        return result, prompt_tokens, completion_tokens, tps, int(elapsed * 1000)

    def _control(self, run_id: int) -> str:
        """读取控制状态：running / paused / cancelled / completed / failed。"""

        current = self.repo.get_run(run_id) or {}
        return str(current.get("status") or "running")

    def _wait_if_paused(self, run_id: int) -> str:
        while True:
            status = self._control(run_id)
            if status == "running":
                return "running"
            if status in {"cancelled", "failed", "completed"}:
                return status
            time.sleep(2.0)

    # ------------------------------------------------------------ prepare
    def prepare(self, run_id: int) -> list[BatchDraft]:
        run = self.repo.get_run(run_id)
        if run is None:
            raise StorageError("longform run not found")
        book_id = int(run["book_id"])
        source_text, source_path = self._read_source(run)
        spans = self._chapter_spans(book_id, source_text)
        if not spans:
            raise StorageError("这本书还没有章节文本，先完成索引再分析")
        budget = self._budget(run)
        drafts = build_batches(spans, self.counter, budget["body_budget"])
        self.repo.replace_batches(
            run_id, drafts,
            prompt_version=PROMPT_VERSION,
            model_fingerprint=self.fingerprint,
            source_hash=str(run["source_hash"]),
        )
        self.repo.merge_stats(run_id, {
            "chapter_count": len(spans),
            "word_count": sum(1 for char in source_text if not char.isspace()) or sum(
                span.text.count(c) for span in spans for c in [""]
            ),
            "budget": budget,
            "tokenizer": self.counter.info(),
            "model": self.summary,
            "line_source": run.get("line_source"),
        })
        run_log.log_event(
            "info",
            f"长篇分析已切分 · {len(spans)} 章 → {len(drafts)} 批",
            run_id=run_id, book_id=book_id,
        )
        return drafts

    def _read_source(self, run: dict[str, Any]) -> tuple[str, str]:
        path = str(run.get("source_path") or "")
        from pathlib import Path

        from app.utils.text_encoding import read_text_file

        if path and Path(path).is_file():
            try:
                return read_text_file(Path(path)), path
            except Exception as exc:  # noqa: BLE001 - 读不到就退回章节文本
                logger.warning("longform_source_read_failed", extra={"error": str(exc)[:200]})
        return "", path

    def _chapter_spans(self, book_id: int, source_text: str) -> list[ChapterSpan]:
        with self.engine.connect() as connection:
            rows = connection.execute(
                text("select chapter_index, title, raw_text from chapters "
                     "where book_id = :id order by chapter_index"),
                {"id": book_id},
            ).mappings().all()
        if not rows:
            if not source_text:
                return []
            return [
                ChapterSpan(
                    chapter_index=item.chapter_index,
                    title=item.title,
                    start_line=1,
                    end_line=len(source_text.split("\n")),
                    text=item.text,
                )
                for item in split_chapters(source_text)
            ]

        spans: list[ChapterSpan] = []
        lines = source_text.split("\n") if source_text else []
        cursor = 0
        exact = bool(lines)
        for row in rows:
            title = str(row["title"] or "").strip()
            body = str(row["raw_text"] or "")
            start_line = cursor + 1
            end_line = cursor + len(body.split("\n"))
            if lines:
                found = None
                for index in range(cursor, len(lines)):
                    candidate = lines[index].strip().lstrip("#").strip()
                    if candidate and (candidate == title or candidate.endswith(title)):
                        found = index
                        break
                if found is None:
                    exact = False
                else:
                    start_line = found + 1
                    end_line = len(lines)
                    for index in range(found + 1, len(lines)):
                        candidate = lines[index].strip().lstrip("#").strip()
                        if candidate and candidate.startswith("第") and title and candidate != title:
                            # 下一章标题：粗判即可，行号只用于定位证据
                            if candidate in ("",):
                                continue
                    cursor = found + 1
            spans.append(
                ChapterSpan(
                    chapter_index=int(row["chapter_index"]),
                    title=title or f"第{row['chapter_index']}章",
                    start_line=start_line,
                    end_line=max(start_line, end_line),
                    text=body,
                )
            )
        if not exact:
            self.repo.merge_stats(0, {}) if False else None
        # 行号精确化：用下一章起始行回填空缺的 end_line
        for index, span in enumerate(spans):
            if index + 1 < len(spans) and spans[index + 1].start_line > span.start_line:
                span.end_line = spans[index + 1].start_line - 1
        if lines and exact:
            spans[-1].end_line = min(spans[-1].end_line or len(lines), len(lines))
        return spans

    # ---------------------------------------------------------------- run
    def run(self, run_id: int) -> None:
        run = self.repo.get_run(run_id)
        if run is None:
            return
        try:
            if int(run.get("total_batches") or 0) == 0:
                self.prepare(run_id)
            self.repo.set_status(run_id, "running", stage="map")
            self._map_stage(run_id)
            if self._wait_if_paused(run_id) != "running":
                return
                self.repo.set_status(run_id, "running", stage="l2")
            self._persist_chapter_index(run_id)
            self._l2_stage(run_id)
            if self._wait_if_paused(run_id) != "running":
                return
            self.repo.set_status(run_id, "running", stage="l3")
            self._l3_stage(run_id)
            self.repo.refresh_counters(run_id)
            self.repo.set_status(run_id, "completed", stage="done", finished=True)
            run_log.log_event("info", "长篇分析完成", run_id=run_id, book_id=run["book_id"])
        except Exception as exc:  # noqa: BLE001 - 失败必须落库
            logger.exception("longform_run_failed", extra={"run_id": run_id})
            self.repo.set_status(run_id, "failed", stage="failed", error=str(exc)[:2000],
                                 finished=True)
            run_log.log_event("error", f"长篇分析失败：{str(exc)[:300]}", run_id=run_id)

    # --------------------------------------------------------------- map
    def _map_stage(self, run_id: int) -> None:
        run = self.repo.get_run(run_id) or {}
        budget = self._budget(run)
        guard = 0
        while True:
            guard += 1
            if guard > 100000:
                raise StorageError("map 阶段循环次数异常")
            if self._wait_if_paused(run_id) != "running":
                return
            batch = self.repo.next_pending_batch(run_id)
            if batch is None:
                return
            self._run_batch(run_id, batch, budget)

    def _run_batch(self, run_id: int, batch: dict[str, Any], budget: dict[str, int]) -> None:
        run = self.repo.get_run(run_id) or {}
        # 跨 run 缓存：同源 + 同提示词 + 同模型指纹 + 同输入 → 直接复用，不再调模型
        cached = self.repo.cached_result(str(batch.get("cache_key") or ""))
        if cached:
            self.repo.mark_batch(int(batch["id"]), "completed", result=cached)
            self.repo.refresh_counters(run_id)
            run_log.log_event("info", f"批次 {int(batch['batch_index']) + 1} 命中缓存，跳过模型调用",
                              run_id=run_id)
            return
        body = str(batch.get("body") or "")
        user = prompts.current.MAP_USER_TEMPLATE.format(
            chapter_start=batch["chapter_start"],
            chapter_end=batch["chapter_end"],
            token_count=batch["token_count"],
            batch_index=int(batch["batch_index"]) + 1,
            total_batches=int(run.get("total_batches") or 0),
            cover_from=round(100 * (int(batch["batch_index"]) / max(1, int(run.get("total_batches") or 1))), 1),
            cover_to=round(100 * ((int(batch["batch_index"]) + 1) / max(1, int(run.get("total_batches") or 1))), 1),
            body=body,
        )
        prompt_tokens = self.counter.count(prompts.current.MAP_SYSTEM) + self.counter.count(user)
        max_out = int(budget.get("output_reserve") or 2000)
        prompt_limit = int(budget.get("max_prompt") or 0)
        # /tokenize 不可用时是估算值，不能据此收缩批次；真实口径也留 12% 容差，
        # 避免"模板开销 + 分隔符"这类边界误差把整本拆碎。
        if prompt_limit and self.counter.remote_ok and prompt_tokens > prompt_limit * 1.12:
            self._shrink_batch(run_id, batch, budget, reason="pre_call_budget")
            return

        self.repo.mark_batch(int(batch["id"]), "running", bump_attempts=True)
        attempts = int(batch.get("attempts") or 0)
        max_attempts = int(getattr(self.settings, "longan_max_attempts", 2) or 2)
        try:
            raw, p_tokens, c_tokens, tps, elapsed_ms = self._call(
                system=prompts.current.MAP_SYSTEM, user=user, max_tokens=max_out,
                temperature=float(run.get("temperature") or 0.25),
            )
        except Exception as exc:  # noqa: BLE001 - 分类处理
            message = str(exc)
            truncated = "valid JSON object" in message or "non-text response" in message
            if truncated:
                # 输出被截断 / 只有思考没有正文：同样的输入也不该原样重试
                if attempts + 1 < max_attempts:
                    self.repo.mark_batch(int(batch["id"]), "pending",
                                         error=f"json_truncated: {message[:300]}")
                    return
                self.repo.mark_batch(int(batch["id"]), "failed",
                                     error=f"json_truncated: {message[:400]}")
                self._shrink_batch(run_id, batch, budget, reason="json_truncated")
                return
            if _looks_like_overflow(message):
                self.repo.mark_batch(int(batch["id"]), "failed", error=f"context_overflow: {message[:400]}")
                self._shrink_batch(run_id, batch, budget, reason="overflow_error")
                return
            if attempts + 1 >= max_attempts:
                self.repo.mark_batch(int(batch["id"]), "failed", error=message[:800])
                run_log.log_event("error", f"批次 {batch['batch_index']} 失败：{message[:200]}",
                                  run_id=run_id, batch=int(batch["batch_index"]))
                return
            self.repo.mark_batch(int(batch["id"]), "pending", error=message[:400])
            time.sleep(2.0)
            return

        normalized = lf_schema.normalize_l1(raw, batch=batch)
        missing = lf_schema.missing_keys(raw)
        if missing:
            normalized["schemaIssues"] = [f"missing:{key}" for key in missing]
        normalized["evidence"] = self._verify_evidence(normalized.get("evidence") or [], body)
        self.repo.mark_batch(
            int(batch["id"]), "completed", result=normalized,
            elapsed_ms=elapsed_ms,
            prompt_tokens=p_tokens, completion_tokens=c_tokens, tokens_per_sec=round(tps, 3),
        )
        self.repo.refresh_counters(run_id)
        run_log.log_event(
            "info",
            f"批次 {int(batch['batch_index']) + 1}/{(self.repo.get_run(run_id) or {}).get('total_batches', '?')} 完成",
            run_id=run_id, prompt_tokens=p_tokens, completion_tokens=c_tokens,
            tokens_per_sec=round(tps, 2),
        )

    def _verify_evidence(self, evidence: list[dict[str, Any]], body: str) -> list[dict[str, Any]]:
        """证据核对：出现在原文里标 verified，找不到标 unverified（不删除）。"""

        flat = re.sub(r"\s+", "", body)
        out: list[dict[str, Any]] = []
        for item in evidence:
            excerpt = str(item.get("excerpt") or "")
            needle = re.sub(r"\s+", "", excerpt)
            ok = bool(needle) and needle in flat
            out.append(dict(item) | {"verified": ok})
        return out

    def _shrink_batch(self, run_id: int, batch: dict[str, Any], budget: dict[str, int],
                      *, reason: str) -> None:
        """把超限批次按自然段落拆成两半，追加为新批次后重跑。"""

        body = str(batch.get("body") or "")
        pieces = [piece for piece in re.split(r"\n\s*\n", body) if piece.strip()]
        if len(pieces) < 2:
            self.repo.mark_batch(int(batch["id"]), "failed",
                                 error=f"cannot_shrink: {reason} (single paragraph)")
            return
        new_budget = max(256, int(int(batch["token_count"]) * 0.55))
        from app.services.longform.splitter import BatchDraft, _paragraph_spans

        header = f"# 第{batch['chapter_start']}章 续（行 {batch['start_line']}-{batch['end_line']}）\n\n"
        drafts: list[BatchDraft] = []
        pack: list[str] = []
        pack_tokens = self.counter.count(header)
        first_line = int(batch["start_line"])
        for piece in pieces:
            tokens = self.counter.count(piece)
            if pack and pack_tokens + tokens > new_budget:
                text_block = header + "\n\n".join(pack)
                drafts.append(BatchDraft(
                    batch_index=0, chapter_start=int(batch["chapter_start"]),
                    chapter_end=int(batch["chapter_end"]), start_line=first_line,
                    end_line=int(batch["end_line"]), text=text_block,
                    token_count=self.counter.count(text_block),
                    char_count=sum(1 for char in text_block if not char.isspace()),
                    split_reason="shrink", meta={"shrink_level": int(batch.get("shrink_level") or 0) + 1},
                ))
                pack = []
                pack_tokens = self.counter.count(header)
            pack.append(piece)
            pack_tokens += tokens
        if pack:
            text_block = header + "\n\n".join(pack)
            drafts.append(BatchDraft(
                batch_index=0, chapter_start=int(batch["chapter_start"]),
                chapter_end=int(batch["chapter_end"]), start_line=first_line,
                end_line=int(batch["end_line"]), text=text_block,
                token_count=self.counter.count(text_block),
                char_count=sum(1 for char in text_block if not char.isspace()),
                split_reason="shrink", meta={"shrink_level": int(batch.get("shrink_level") or 0) + 1},
            ))
        if not drafts:
            self.repo.mark_batch(int(batch["id"]), "failed", error=f"cannot_shrink: {reason}")
            return
        self.repo.mark_batch(int(batch["id"]), "skipped",
                             error=f"shrunk: {reason} → {len(drafts)} 批")
        run = self.repo.get_run(run_id) or {}
        self.repo.append_batches(
            run_id, drafts, prompt_version=PROMPT_VERSION,
            model_fingerprint=self.fingerprint, source_hash=str(run.get("source_hash") or ""),
        )
        run_log.log_event("warn",
                          f"批次 {batch['batch_index']} {reason} → 拆成 {len(drafts)} 批重跑",
                          run_id=run_id)

    def _persist_chapter_index(self, run_id: int) -> None:
        """把逐章档案拼成连续章节表并落盘，供大纲 / 细纲复用。"""

        try:
            from app.services.longform.outline_service import chapter_index, save

            chapters, missing = chapter_index(self._completed_batches(run_id))
            if not chapters:
                return
            save(self.settings.data_converted_dir, f"run-{run_id}", "chapters.json", {
                "schemaVersion": 1,
                "runId": run_id,
                "chapterCount": len(chapters),
                "missingChapters": missing,
                "chapters": chapters,
            })
        except Exception:  # noqa: BLE001 - 索引落盘失败不影响主流程
            logger.warning("longform_chapter_index_failed", extra={"run_id": run_id}, exc_info=True)

    # ---------------------------------------------------------------- L2
    def _completed_batches(self, run_id: int) -> list[dict[str, Any]]:
        return [b for b in self.repo.list_batches(run_id)
                if b["status"] == "completed" and b.get("result")]

    def _l2_stage(self, run_id: int) -> None:
        run = self.repo.get_run(run_id) or {}
        budget = self._budget(run)
        batches = self._completed_batches(run_id)
        if not batches:
            raise StorageError("没有任何完成的批次，无法做阶段汇总")
        groups: list[list[dict[str, Any]]] = []
        current: list[dict[str, Any]] = []
        current_tokens = 0
        limit = max(512, int(budget["body_budget"]) - 400)
        for batch in batches:
            payload = json.dumps(batch["result"], ensure_ascii=False)
            tokens = self.counter.count(payload)
            if current and current_tokens + tokens > limit:
                groups.append(current)
                current = []
                current_tokens = 0
            current.append(batch)
            current_tokens += tokens
        if current:
            groups.append(current)

        for group_index, group in enumerate(groups):
            if self._wait_if_paused(run_id) != "running":
                return
            payload = "\n\n".join(
                f"【批次 {int(item['batch_index']) + 1}｜第{item['chapter_start']}—{item['chapter_end']}章】"
                f"\n{json.dumps(item['result'], ensure_ascii=False)}"
                for item in group
            )
            import hashlib

            digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
            summary_id = self.repo.upsert_summary(
                run_id, level=2, group_index=group_index,
                chapter_start=int(group[0]["chapter_start"]),
                chapter_end=int(group[-1]["chapter_end"]),
                batch_start=int(group[0]["batch_index"]),
                batch_end=int(group[-1]["batch_index"]),
                input_hash=digest, prompt_version=PROMPT_VERSION,
                model_fingerprint=self.fingerprint,
            )
            existing = self.repo.summary_by_key(run_id, 2, group_index) or {}
            if existing.get("status") == "completed" and existing.get("input_hash") == digest:
                continue
            user = prompts.current.L2_USER_TEMPLATE.format(
                chapter_start=group[0]["chapter_start"], chapter_end=group[-1]["chapter_end"],
                batch_count=len(group), body=payload,
            )
            self.repo.mark_summary(summary_id, "running")
            try:
                raw, _, _, _, _ = self._call(
                    system=prompts.current.L2_SYSTEM, user=user,
                    max_tokens=self._max_out_for(
                        budget,
                        self.counter.count(prompts.current.L2_SYSTEM) + self.counter.count(user),
                    ),
                    temperature=float(run.get("temperature") or 0.25),
                )
            except Exception as exc:  # noqa: BLE001
                retry_tokens = self._max_out_for(
                    budget,
                    self.counter.count(prompts.current.L2_SYSTEM) + self.counter.count(user),
                )
                try:
                    raw, _, _, _, _ = self._call(
                        system=prompts.current.L2_SYSTEM, user=user,
                        max_tokens=retry_tokens,
                        temperature=float(run.get("temperature") or 0.25),
                    )
                except Exception as exc2:  # noqa: BLE001
                    if len(group) > 1:
                        self.repo.mark_summary(summary_id, "failed", error=str(exc2)[:800])
                        run_log.log_event("warn",
                                          f"L2 组 {group_index} 失败，拆半重算（{len(group)} 批）",
                                          run_id=run_id)
                        self._split_l2_group(run_id, group, group_index, budget, run)
                    else:
                        self.repo.mark_summary(summary_id, "failed", error=str(exc2)[:800])
                        run_log.log_event("error", f"L2 汇总失败：{str(exc2)[:200]}", run_id=run_id)
                    continue
            normalized = lf_schema.normalize_l2(raw, group={
                "group_index": group_index,
                "batch_start": group[0]["batch_index"], "batch_end": group[-1]["batch_index"],
                "chapter_start": group[0]["chapter_start"], "chapter_end": group[-1]["chapter_end"],
            })
            self.repo.mark_summary(summary_id, "completed", result=normalized)

    def _split_l2_group(self, run_id: int, group: list[dict[str, Any]],
                        group_index: int, budget: dict[str, int],
                        run: dict[str, Any]) -> None:
        """把失败的 L2 组按半拆成两个更小的组重新汇总。"""

        import hashlib

        middle = len(group) // 2
        for offset, part in enumerate((group[:middle], group[middle:])):
            if not part:
                continue
            payload = "\n\n".join(
                f"【批次 {int(item['batch_index']) + 1}｜第{item['chapter_start']}—{item['chapter_end']}章】"
                f"\n{json.dumps(item['result'], ensure_ascii=False)}"
                for item in part
            )
            digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
            child_index = group_index * 100 + offset + 1
            summary_id = self.repo.upsert_summary(
                run_id, level=2, group_index=child_index,
                chapter_start=int(part[0]["chapter_start"]),
                chapter_end=int(part[-1]["chapter_end"]),
                batch_start=int(part[0]["batch_index"]),
                batch_end=int(part[-1]["batch_index"]),
                input_hash=digest, prompt_version=PROMPT_VERSION,
                model_fingerprint=self.fingerprint,
            )
            user = prompts.current.L2_USER_TEMPLATE.format(
                chapter_start=part[0]["chapter_start"], chapter_end=part[-1]["chapter_end"],
                batch_count=len(part), body=payload,
            )
            self.repo.mark_summary(summary_id, "running")
            try:
                raw, _, _, _, _ = self._call(
                    system=prompts.current.L2_SYSTEM, user=user,
                    max_tokens=self._max_out_for(
                        budget,
                        self.counter.count(prompts.current.L2_SYSTEM) + self.counter.count(user),
                    ),
                    temperature=float(run.get("temperature") or 0.25),
                )
            except Exception as exc:  # noqa: BLE001
                self.repo.mark_summary(summary_id, "failed", error=str(exc)[:800])
                continue
            normalized = lf_schema.normalize_l2(raw, group={
                "group_index": child_index,
                "batch_start": part[0]["batch_index"], "batch_end": part[-1]["batch_index"],
                "chapter_start": part[0]["chapter_start"], "chapter_end": part[-1]["chapter_end"],
            })
            self.repo.mark_summary(summary_id, "completed", result=normalized)

    # ---------------------------------------------------------------- L3
    def _l3_stage(self, run_id: int) -> None:
        run = self.repo.get_run(run_id) or {}
        budget = self._budget(run)
        stages = [s for s in self.repo.list_summaries(run_id, 2) if s["status"] == "completed"]
        fallback_l1 = False
        if not stages:
            # 阶段汇总全部失败时，用 L1 批次结果直接做全书汇总（覆盖率照实写）
            batches = self._completed_batches(run_id)
            if not batches:
                raise StorageError("没有可用的批次结果，无法生成全书报告")
            stages = [{
                "group_index": index, "chapter_start": item["chapter_start"],
                "chapter_end": item["chapter_end"], "result": item["result"],
            } for index, item in enumerate(batches)]
            fallback_l1 = True
        payload = "\n\n".join(
            f"【阶段 {int(item['group_index']) + 1}｜第{item['chapter_start']}—{item['chapter_end']}章】"
            f"\n{json.dumps(item['result'], ensure_ascii=False)}"
            for item in stages
        )
        # 超出预算时按顺序等距取样，并在报告里声明取样，不冒充全量
        sampled = False
        limit = max(512, int(budget["body_budget"]) - 400)
        while self.counter.count(payload) > limit and len(stages) > 2:
            sampled = True
            keep = max(2, int(len(stages) * 0.8))
            stride = len(stages) / keep
            stages = [stages[int(index * stride)] for index in range(keep)]
            stages[-1] = [s for s in self.repo.list_summaries(run_id, 2) if s["status"] == "completed"][-1]
            payload = "\n\n".join(
                f"【阶段 {int(item['group_index']) + 1}｜第{item['chapter_start']}—{item['chapter_end']}章】"
                f"\n{json.dumps(item['result'], ensure_ascii=False)}"
                for item in stages
            )
        run_row = self.repo.refresh_counters(run_id) or run
        coverage = float(run_row.get("coverage") or 0)
        total_chapters = int((run.get("stats") or {}).get("chapter_count") or 0)
        covered = 0
        for batch in self._completed_batches(run_id):
            covered += int(batch["chapter_end"]) - int(batch["chapter_start"]) + 1
        covered = min(covered, total_chapters) if total_chapters else covered
        user = prompts.current.L3_USER_TEMPLATE.format(
            total_chapters=total_chapters, covered_chapters=covered,
            coverage=f"{coverage:.1%}", stage_count=len(stages), body=payload,
        )
        import hashlib

        digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        summary_id = self.repo.upsert_summary(
            run_id, level=3, group_index=0, chapter_start=1,
            chapter_end=total_chapters, batch_start=0, batch_end=0,
            input_hash=digest, prompt_version=PROMPT_VERSION,
            model_fingerprint=self.fingerprint,
        )
        existing = self.repo.summary_by_key(run_id, 3, 0) or {}
        if existing.get("status") == "completed" and existing.get("input_hash") == digest:
            report = lf_schema.normalize_l3((existing.get("result") or {}))
        else:
            self.repo.mark_summary(summary_id, "running")
            report = None
            errors: list[str] = []
            # 3200 的额度装不下全书 JSON：Strata 在 response_format=json_object 下
            # 遇到 finish_reason=length 会直接返回 502 structured_output_failed，
            # 于是整层被判定失败并降级成空报告。实测 5000 仍截断、7000 完整闭合。
            attempts = [(user, 7000)]
            if len(user) > 1200:
                compact = user[: int(len(user) * 0.6)] + "\n（材料已精简，请据此输出完整闭合的 JSON）"
                attempts.append((compact, 7000))
            for attempt_user, cap in attempts:
                max_out = self._max_out_for(
                    budget,
                    self.counter.count(prompts.current.L3_SYSTEM) + self.counter.count(attempt_user),
                    cap=cap,
                )
                try:
                    raw, _, _, _, _ = self._call(
                        system=prompts.current.L3_SYSTEM, user=attempt_user,
                        max_tokens=max_out,
                        temperature=float(run.get("temperature") or 0.25),
                    )
                except Exception as exc:  # noqa: BLE001
                    errors.append(str(exc)[:300])
                    continue
                report = lf_schema.normalize_l3(raw)
                break
            if report is None:
                # 最后一层兜底：不编造，直接把阶段汇总按结构合并成报告
                report = l3_from_stages(stages, total_chapters=total_chapters,
                                        coverage=coverage, errors=errors)
                run_log.log_event(
                    "warn",
                    "L3 模型输出不可用，已用阶段汇总直接成文（报告会标注）",
                    run_id=run_id, errors=errors[:2],
                )
            self.repo.mark_summary(summary_id, "completed", result=report)

        report["coveragePercent"] = round(coverage * 100, 2)
        report["coveredChapters"] = covered
        report["totalChapters"] = total_chapters
        report["stageSampled"] = sampled
        report["batchCount"] = len(self._completed_batches(run_id))
        report["model"] = run.get("model")
        report["l3FromL1"] = fallback_l1
        self.repo.merge_stats(run_id, {
            "l3": report,
            "report_md": render_report_md(run=run, report=report,
                                          stages=[s["result"] for s in stages]),
        })


def l3_from_stages(stages: list[dict[str, Any]], *, total_chapters: int,
                   coverage: float, errors: list[str]) -> dict[str, Any]:
    """阶段汇总直接成文：只搬运已有判断，不新增事实。"""

    narratives = [str(item.get("narrative") or "").strip() for item in stages if item.get("narrative")]
    characters: list[dict[str, Any]] = []
    rules: list[dict[str, Any]] = []
    style: list[dict[str, Any]] = []
    methods: list[dict[str, Any]] = []
    contradictions: list[str] = []
    uncertainties: list[str] = []
    for item in stages:
        characters.extend(item.get("characters") or [])
        rules.extend(item.get("rules") or [])
        style.extend(item.get("style") or [])
        methods.extend(item.get("methods") or [])
        contradictions.extend(item.get("contradictions") or [])
        uncertainties.extend(item.get("uncertainties") or [])
    covered = sum(
        int(item["chapterRange"][1]) - int(item["chapterRange"][0]) + 1
        for item in stages if item.get("chapterRange")
    )
    return {
        "level": 3,
        "coverage": {
            "chapters": f"已覆盖 {covered}/{total_chapters} 章",
            "ratio": f"{coverage:.1%}",
            "gaps": "见各阶段章节区间",
        },
        "genre": "",
        "premise": "",
        "mainNarrative": "；".join(narratives)[:600],
        "sideNarratives": [],
        "background": [],
        "structure": "由阶段汇总直接合并（L3 模型输出未能解析）",
        "protagonist": {},
        "characters": characters[:10],
        "worldRules": rules[:8],
        "causality": narratives[:8],
        "style": style[:8],
        "methods": methods[:12],
        "contradictions": contradictions[:6],
        "uncertainties": (uncertainties + ["L3 汇总模型输出被截断，本报告由阶段汇总合并而成"])[:8],
        "coverageNote": "报告未经过模型二次综合，仅合并阶段判断；如需完整全书综合请重跑 L3。",
        "l3Degraded": True,
        "l3Errors": errors[:3],
    }


def render_report_md(*, run: dict[str, Any], report: dict[str, Any],
                     stages: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    lines.append(f"# 长篇文学分析报告 · run #{run.get('id')}\n")
    lines.append(
        f"> 覆盖率 {report.get('coveragePercent')}%"
        f"（{report.get('coveredChapters')}/{report.get('totalChapters')} 章） · "
        f"批次 {report.get('batchCount')} · 模型 {report.get('model')} · "
        f"提示词 {run.get('prompt_version')}\n"
    )
    coverage = report.get("coverage") or {}
    lines.append("## 一、覆盖范围\n")
    lines.append(f"- 章节：{coverage.get('chapters') or '材料不足'}")
    lines.append(f"- 比例：{coverage.get('ratio') or str(report.get('coveragePercent')) + chr(37)}")
    lines.append(f"- 缺口：{coverage.get('gaps') or '无'}")
    if report.get("coverageNote"):
        lines.append(f"- 说明：{report['coverageNote']}")
    if report.get("stageSampled"):
        lines.append("- 注意：阶段汇总层做过等距取样，未逐份读取全部阶段报告。")
    lines.append("\n## 二、题材与结构\n")
    lines.append(f"- 题材：{report.get('genre') or '材料不足'}")
    lines.append(f"- 前提：{report.get('premise') or '材料不足'}")
    lines.append(f"- 主要叙事：{report.get('mainNarrative') or '材料不足'}")
    lines.append(f"- 结构：{report.get('structure') or '材料不足'}")
    for item in report.get("sideNarratives") or []:
        lines.append(f"- 辅助叙事：{item}")
    for item in report.get("background") or []:
        lines.append(f"- 背景：{item}")
    lines.append("\n## 三、主角\n")
    protagonist = report.get("protagonist") or {}
    lines.append(f"- 身份：{protagonist.get('identity') or '材料不足'}")
    lines.append(f"- 弧线：{protagonist.get('arc') or '材料不足'}")
    if report.get("characters"):
        lines.append("\n## 四、人物与文学功能\n")
        lines.append("| 人物 | 身份 | 动机 | 功能 | 变化 |\n|:--|:--|:--|:--|:--|")
        for item in report["characters"]:
            lines.append(
                f"| {item.get('name')} | {item.get('identity')} | {item.get('motive')} "
                f"| {item.get('function')} | {item.get('arc')} |"
            )
    if report.get("worldRules"):
        lines.append("\n## 五、世界规则与限制\n")
        for item in report["worldRules"]:
            lines.append(f"- **{item.get('rule')}** — 限制：{item.get('limit')}；用法：{item.get('narrativeUse')}")
    if report.get("causality"):
        lines.append("\n## 六、事件因果与阶段变化\n")
        for index, item in enumerate(report["causality"], start=1):
            lines.append(f"{index}. {item}")
    if report.get("style"):
        lines.append("\n## 七、语言与叙事\n")
        for item in report["style"]:
            lines.append(f"- **{item.get('aspect')}**（{item.get('stability')}）：{item.get('finding')}")
    if report.get("methods"):
        lines.append("\n## 八、可迁移创作方法\n")
        for index, item in enumerate(report["methods"], start=1):
            lines.append(f"{index}. **{item.get('name')}** — {item.get('how')}\n   - 迁移：{item.get('transfer')}")
    lines.append("\n## 九、矛盾与未解决问题\n")
    for item in report.get("contradictions") or ["无"]:
        lines.append(f"- 矛盾：{item}")
    for item in report.get("uncertainties") or ["无"]:
        lines.append(f"- 未解决：{item}")
    if stages:
        lines.append("\n## 十、阶段汇总索引\n")
        for item in stages:
            lines.append(
                f"- 阶段 {int(item.get('group') or 0) + 1}"
                f"（第{item.get('chapterRange', ['?', '?'])[0]}—{item.get('chapterRange', ['?', '?'])[1]}章）："
                f"{item.get('narrative') or ''}"
            )
    lines.append("")
    return "\n".join(lines)