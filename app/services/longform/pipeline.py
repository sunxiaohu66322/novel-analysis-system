"""长篇分析 · 任务调度（v3）。

相对前两版的关键修正（都是实测踩出来的）：

1. 模型端点不再"只能试一个"：按 探测→列模型→试调用 的顺序，选第一个真能答的端点；
   探测抖动（/props 超时）不会让缓存键变化。
2. 用 /v1/models 的 max_context_length 当 ctx（Strata 在 8080 暴露的是这个，而不是 /props）。
3. 每次真实调用都记一行模型日志（模型诊断页/页头状态读它），"挂了"能一眼分清是
   端点不存在、在排队、还是模型自己慢/截断。
4. L1 分批照旧；L2 改成按维度分别汇总（themes/characters/world/style/methods/events），
   彻底解决"阶段材料超预算 → 等距取样丢章"。
5. 失败分三类处理：截断（放大输出再试一次 → 拆小）、端点不可用（换端点 → 等待）、其他（重试）。
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from typing import Any

import httpx

from app.clients.llm_client import JsonLLMClient, LLMRequestOptions, TruncatedOutputError
from app.config import Settings
from app.db.longform_repo import LongformRepo, cache_key
from app.prompts.longform import current as prompts
from app.services import run_log
from app.services.longform import model_log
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

PROMPT_VERSION = prompts.PROMPT_VERSION

_OVERFLOW_PATTERNS = re.compile(
    r"context|n_ctx|too\s*(?:long|large|many)|exceed|overflow|length|max_tokens|token",
    re.IGNORECASE,
)
_ENDPOINT_ERRORS = re.compile(
    r"Connection refused|Name or service not known|ConnectError|ReadTimeout|Read timed out|"
    r"Network is unreachable|timed out|Timeout",
    re.IGNORECASE,
)
_TRUNCATION_ERRORS = re.compile(
    r"valid JSON object|non-text response|json|truncat|finish_reason", re.IGNORECASE,
)

DIMENSION_ORDER = ("themes", "characters", "world", "style", "methods", "events")

_THREADS: dict[int, threading.Thread] = {}
_THREADS_LOCK = threading.Lock()

_DEFAULT_ROOTS = (
    "http://host.docker.internal:8080/v1",
    "http://host.docker.internal:8081/v1",
    "http://172.30.192.1:8080/v1",
    "http://172.30.192.1:8081/v1",
)


def is_running(run_id: int) -> bool:
    with _THREADS_LOCK:
        thread = _THREADS.get(run_id)
        return bool(thread and thread.is_alive())


def register_thread(run_id: int, thread: threading.Thread) -> None:
    with _THREADS_LOCK:
        _THREADS[run_id] = thread


def looks_like_overflow(message: str) -> bool:
    return bool(_OVERFLOW_PATTERNS.search(message or ""))


def looks_like_endpoint_error(message: str) -> bool:
    return bool(_ENDPOINT_ERRORS.search(message or ""))


def looks_like_truncation(message: str | BaseException) -> bool:
    if isinstance(message, TruncatedOutputError):
        return True
    text = message if isinstance(message, str) else str(message)
    if "finish_reason=length" in text or "truncated at max_tokens" in text:
        return True
    return bool(_TRUNCATION_ERRORS.search(text)) and not looks_like_endpoint_error(text)


# ------------------------------------------------------------------ 端点发现

def _root(base_url: str) -> str:
    root = (base_url or "").strip()
    for suffix in ("/v1/chat/completions", "/chat/completions", "/v1"):
        if root.endswith(suffix):
            root = root[: -len(suffix)]
            break
    return root.rstrip("/")


def _endpoint_facts(root: str, timeout: float = 8.0) -> dict[str, Any]:
    """列模型 + 读上下文：llama.cpp 用 /props，OpenAI 兼容（Strata）用 /v1/models。"""

    facts: dict[str, Any] = {"root": root, "ok": False, "models": [], "model": "", "ctx": 0,
                             "source": "", "unsupported": []}
    base = _root(root)
    try:
        with httpx.Client(timeout=timeout) as client:
            props = client.get(f"{base}/props")
        if props.status_code == 200:
            data = props.json()
            settings_block = data.get("default_generation_settings") or {}
            facts["ctx"] = int(data.get("n_ctx") or settings_block.get("n_ctx") or 0)
            facts["model"] = str(data.get("model_alias") or "")
            facts["source"] = "/props"
            facts["ok"] = True
    except Exception as exc:  # noqa: BLE001
        facts["unsupported"].append(f"/props: {exc}"[:120])
    try:
        with httpx.Client(timeout=timeout) as client:
            response = client.get(f"{root}/models")
        if response.status_code == 200:
            data = response.json()
            for item in data.get("data") or []:
                facts["models"].append({
                    "id": item.get("id"),
                    "ctx": int(item.get("max_context_length") or item.get("context_length")
                               or (item.get("limit") or {}).get("context") or 0),
                    "loaded": (item.get("status") or {}).get("value") or "",
                })
            facts["ok"] = facts["ok"] or bool(facts["models"])
            if facts["models"] and not facts["model"]:
                facts["model"] = str(facts["models"][0]["id"])
            if not facts["ctx"] and facts["models"]:
                facts["ctx"] = int(facts["models"][0]["ctx"] or 0)
            facts["source"] = facts["source"] or "/v1/models"
    except Exception as exc:  # noqa: BLE001
        facts["unsupported"].append(f"/v1/models: {exc}"[:120])
    return facts


def _can_answer(root: str, model: str, timeout: float = 25.0) -> bool:
    """真正调一次：短请求也要能回话，才叫"能答"。"""

    try:
        with httpx.Client(timeout=timeout) as client:
            response = client.post(
                f"{_root(root)}/v1/chat/completions",
                json={
                    "model": model,
                    "messages": [{"role": "user", "content": "回一个字：好"}],
                    "max_tokens": 8, "temperature": 0.0,
                    "chat_template_kwargs": {"enable_thinking": False},
                },
            )
        return response.status_code == 200
    except Exception:
        return False


def discover_endpoints(settings: Settings) -> list[dict[str, Any]]:
    """候选端点按"能答"排序：配置里的排第一，其次是常用本地地址。"""

    candidates: list[dict[str, Any]] = []
    seen: set[str] = set()
    roots = [_root(settings.llm_base_url)]
    if getattr(settings, "llm_fallback_base_url", ""):
        roots.append(_root(settings.llm_fallback_base_url))
    roots.extend(_root(item) for item in _DEFAULT_ROOTS)
    for root in roots:
        if not root or root in seen:
            continue
        seen.add(root)
        facts = _endpoint_facts(root)
        if not facts["ok"]:
            candidates.append(facts)
            continue
        model = facts["model"] or getattr(settings, "llm_model", "")
        facts["answers"] = _can_answer(root, model)
        facts["model"] = model
        candidates.append(facts)
    candidates.sort(key=lambda f: (0 if (f.get("answers") and f.get("ok")) else 1,))
    return candidates


def pick_endpoint(settings: Settings) -> dict[str, Any]:
    candidates = discover_endpoints(settings)
    for facts in candidates:
        if facts.get("answers"):
            return facts
    for facts in candidates:
        if facts.get("ok"):
            return facts
    return {"root": _root(settings.llm_base_url), "ok": False, "models": [], "model": "", "ctx": 0}


# ------------------------------------------------------------------ 调度器

class LongformPipeline:
    def __init__(
        self,
        *,
        engine: Any,
        settings: Settings,
        llm_client: JsonLLMClient,
        repo: LongformRepo | None = None,
        endpoint: dict[str, Any] | None = None,
    ) -> None:
        self.engine = engine
        self.settings = settings
        self.llm = llm_client
        self.repo = repo or LongformRepo(engine)
        self.endpoint = endpoint or pick_endpoint(settings)
        self.counter = TokenCounter((self.endpoint.get("root") or _root(settings.llm_base_url)) + "/v1")
        self.n_ctx = int(self.endpoint.get("ctx") or 0)
        self.summary = {
            "model_alias": self.endpoint.get("model") or getattr(settings, "llm_model", ""),
            "model_path": self.endpoint.get("model") or "",
            "model_ftype": "",
            "build_info": self.endpoint.get("source") or "",
            "n_ctx": self.n_ctx,
            "slot_ctx": self.n_ctx,
            "total_slots": 1,
            "gpu_offload": "unavailable (llama.cpp HTTP 接口不暴露 n_gpu_layers)",
            "kv_cache_type": "unavailable (接口不返回)",
            "vram_peak": "unavailable (需外部 nvidia-smi)",
        }
        self.fingerprint = model_fingerprint(self.summary)
        self._boost_output: dict[int, int] = {}
        model_log.prune(settings.data_converted_dir)

    # ------------------------------------------------------------ helpers
    def _converted_dir(self) -> str:
        return str(self.settings.data_converted_dir)

    def _budget(self, run: dict[str, Any]) -> dict[str, int]:
        run_ctx = int(run.get("ctx_size") or 0)
        # 端点真实上下文优先：run 里记的可能是旧配置（曾从 65536 改到 16384）
        if self.n_ctx:
            ctx = min(run_ctx, self.n_ctx) if run_ctx else self.n_ctx
        else:
            ctx = run_ctx
        assumed = False
        if not ctx:
            ctx = 32768  # 端点没给 ctx 时按 32k 起算；真实上限仍由调用错误暴露
            assumed = True
        budget = usable_prompt_budget(
            ctx,
            max_input_tokens=int(run.get("max_input_tokens") or 3000),
            max_output_tokens=int(run.get("max_output_tokens") or 3000),
            safety_margin=float(run.get("safety_margin") or 0.15),
        )
        if assumed:
            budget["assumed_ctx"] = ctx
        return budget

    def _output_need(self, body_tokens: int) -> int:
        """按正文长度估该批 JSON 需要多少输出 token。

        实测：2923 token 正文 → 2287 token JSON（约 0.78 倍）。
        给 2.2 倍 + 800 余量，低于 4000 时按 4000 兜底。
        """

        need = int(body_tokens * 0.8 * 2.2) + 800
        return max(4000, min(8000, need))

    def _max_out_for(self, budget: dict[str, int], prompt_tokens: int, cap: int = 4096) -> int:
        safe = int(budget.get("safe_total") or 0)
        reserve = int(budget.get("output_reserve") or 2000)
        if safe:
            room = safe - int(prompt_tokens) - 120
            return max(600, min(cap, room))
        return max(600, min(cap, reserve))

    def _call(self, *, system: str, user: str, max_tokens: int, temperature: float,
              kind: str = "llm") -> tuple[dict[str, Any], int, int, float, int]:
        options = LLMRequestOptions(
            model=None, temperature=temperature, max_tokens=max_tokens,
            reasoning_effort=None, timeout_seconds=float(self.settings.llm_timeout_seconds),
            max_retries=0, json_response_format=True,
        )
        prompt_tokens = self.counter.count(system) + self.counter.count(user)
        event = {"phase": "start", "kind": kind, "endpoint": self.endpoint.get("root"),
                 "model": self.endpoint.get("model"), "prompt_tokens": prompt_tokens,
                 "max_tokens": max_tokens}
        model_log.record(self._converted_dir(), event)
        started = time.monotonic()
        try:
            result = self.llm.request_json_with_options(
                system_prompt=system, user_prompt=user, options=options,
            )
        except Exception as exc:  # noqa: BLE001
            elapsed = int((time.monotonic() - started) * 1000)
            model_log.record(self._converted_dir(), {
                **event, "phase": "error", "elapsed_ms": elapsed,
                "error": str(exc)[:600], "error_type": type(exc).__name__,
            })
            raise
        elapsed = int((time.monotonic() - started) * 1000)
        completion_tokens = self.counter.count(json.dumps(result, ensure_ascii=False))
        tps = completion_tokens / (elapsed / 1000) if elapsed else 0.0
        model_log.record(self._converted_dir(), {
            **event, "phase": "done", "ok": True, "elapsed_ms": elapsed,
            "completion_tokens": completion_tokens, "tps": round(tps, 2),
            "keys": list(result.keys())[:8] if isinstance(result, dict) else [],
        })
        return result, prompt_tokens, completion_tokens, tps, elapsed

    def render_text(self, *, system: str, user: str, max_tokens: int,
                    temperature: float, kind: str = "text") -> str:
        """要正文（Markdown / 散文）时用它：不要求 JSON，也不做 JSON 解析。

        `_call` 走的是 request_json_with_options，模型一旦写出带引号/换行的长文本，
        JSON 就解析失败——人物卡、复写正文都属于这类。这里直接读 content。
        """

        client = getattr(self.llm, "primary", self.llm)
        base_url = str(getattr(client, "base_url", "") or (self.endpoint.get("root") or "") + "/v1").rstrip("/")
        endpoint = base_url + "/chat/completions" if base_url.endswith("/v1") else base_url + "/v1/chat/completions"
        model = getattr(client, "model", None) or self.endpoint.get("model") or self.settings.llm_model
        api_key = ""
        try:
            api_key = client.api_key or ""
        except Exception:  # noqa: BLE001
            api_key = ""
        payload = {
            "model": model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "temperature": temperature, "max_tokens": max_tokens,
            "chat_template_kwargs": {"enable_thinking": False},
        }
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        event = {"phase": "start", "kind": kind, "endpoint": self.endpoint.get("root"),
                 "model": model, "max_tokens": max_tokens}
        model_log.record(self._converted_dir(), event)
        started = time.monotonic()
        try:
            with httpx.Client(timeout=float(self.settings.llm_timeout_seconds)) as http:
                response = http.post(endpoint, json=payload, headers=headers)
                response.raise_for_status()
                body = response.json()
            message = (body.get("choices") or [{}])[0].get("message") or {}
            content = message.get("content") or ""
            if not str(content).strip():
                content = message.get("reasoning_content") or ""
        except Exception as exc:  # noqa: BLE001
            model_log.record(self._converted_dir(), {
                **event, "phase": "error", "elapsed_ms": int((time.monotonic() - started) * 1000),
                "error": str(exc)[:600], "error_type": type(exc).__name__,
            })
            raise StorageError(f"LLM text request failed: {exc}") from exc
        elapsed = int((time.monotonic() - started) * 1000)
        text_value = str(content).strip()
        if not text_value:
            raise StorageError("LLM returned empty text")
        model_log.record(self._converted_dir(), {
            **event, "phase": "done", "ok": True, "elapsed_ms": elapsed,
            "completion_tokens": self.counter.count(text_value),
            "tps": round(self.counter.count(text_value) / max(0.001, elapsed / 1000), 2),
        })
        return text_value

    def _control(self, run_id: int) -> str:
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

    def _completed_batches(self, run_id: int) -> list[dict[str, Any]]:
        return [b for b in self.repo.list_batches(run_id) if b.get("status") == "completed"]

    def _refresh_endpoint(self) -> None:
        endpoint = pick_endpoint(self.settings)
        if endpoint.get("answers") or not self.endpoint.get("root"):
            self.endpoint = endpoint
            self.n_ctx = int(endpoint.get("ctx") or self.n_ctx)
            try:
                self.llm.base_url = str(endpoint.get("root") or "") + "/v1"
                self.llm.model = str(endpoint.get("model") or self.llm.model)
            except Exception:  # noqa: BLE001
                pass
            model_log.record(self._converted_dir(), {"phase": "switch",
                                                     "endpoint": self.endpoint.get("root"),
                                                     "model": self.endpoint.get("model")})

    # ------------------------------------------------------------- prepare
    def prepare(self, run_id: int) -> list[BatchDraft]:
        run = self.repo.get_run(run_id)
        if run is None:
            raise StorageError("longform run not found")
        book_id = int(run["book_id"])
        source_text, _ = self._read_source(run)
        spans = self._chapter_spans(book_id, source_text)
        if not spans:
            raise StorageError("这本书还没有章节文本，先完成索引再分析")
        budget = self._budget(run)
        drafts = build_batches(spans, self.counter, budget["body_budget"])
        self.repo.replace_batches(
            run_id, drafts, prompt_version=PROMPT_VERSION,
            model_fingerprint=self.fingerprint, source_hash=str(run["source_hash"]),
        )
        self.repo.merge_stats(run_id, {
            "chapter_count": len(spans),
            "word_count": sum(1 for ch in source_text if not ch.isspace()) or sum(
                len(span.text) for span in spans),
            "budget": budget,
            "endpoint": {k: v for k, v in self.endpoint.items() if k != "models"},
            "tokenizer": self.counter.info(),
            "model": self.summary,
            "line_source": run.get("line_source"),
        })
        run_log.log_event("info", f"长篇分析已切分 · {len(spans)} 章 → {len(drafts)} 批",
                          run_id=run_id, book_id=book_id)
        return drafts

    def _read_source(self, run: dict[str, Any]) -> tuple[str, str]:
        from pathlib import Path

        from app.utils.text_encoding import read_text_file

        path = str(run.get("source_path") or "")
        if path and Path(path).is_file():
            try:
                return read_text_file(Path(path)), path
            except Exception as exc:  # noqa: BLE001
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
                ChapterSpan(chapter_index=item.chapter_index, title=item.title,
                            start_line=1, end_line=len(source_text.split("\n")), text=item.text)
                for item in split_chapters(source_text)
            ]
        spans: list[ChapterSpan] = []
        lines = source_text.split("\n") if source_text else []
        cursor = 0
        for row in rows:
            title = str(row["title"] or "").strip()
            body = str(row["raw_text"] or "")
            start_line = cursor + 1
            end_line = max(start_line, cursor + len(body.split("\n")))
            if lines:
                found = None
                for index in range(cursor, len(lines)):
                    candidate = lines[index].strip().lstrip("#").strip()
                    if candidate and (candidate == title or candidate.endswith(title)):
                        found = index
                        break
                if found is not None:
                    start_line = found + 1
                    cursor = found + 1
                    end_line = len(lines)
            spans.append(ChapterSpan(
                chapter_index=int(row["chapter_index"]),
                title=title or f"第{row['chapter_index']}章",
                start_line=start_line, end_line=end_line, text=body,
            ))
        for index, span in enumerate(spans[:-1]):
            following = spans[index + 1]
            if following.start_line > span.start_line:
                span.end_line = following.start_line - 1
        if spans and lines:
            spans[-1].end_line = min(max(spans[-1].end_line, spans[-1].start_line), len(lines))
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
            # 大纲与长篇分析一体输出：分析完了，大纲自动落地，不需要再点一次
            if self._wait_if_paused(run_id) == "running":
                self.repo.set_status(run_id, "running", stage="outline")
                self._outline_stage(run_id)
            if self._wait_if_paused(run_id) == "running":
                self.repo.set_status(run_id, "running", stage="beats")
                self._auto_beats_stage(run_id)
            self.repo.refresh_counters(run_id)
            self.repo.set_status(run_id, "completed", stage="done", finished=True)
            run_log.log_event("info", "长篇分析完成", run_id=run_id, book_id=run["book_id"])
        except Exception as exc:  # noqa: BLE001
            logger.exception("longform_run_failed", extra={"run_id": run_id})
            self.repo.set_status(run_id, "failed", stage="failed", error=str(exc)[:2000], finished=True)
            run_log.log_event("error", f"长篇分析失败：{str(exc)[:300]}", run_id=run_id)

    # ---------------------------------------------------------------- map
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
        cached = self.repo.cached_result(str(batch.get("cache_key") or ""))
        if cached:
            self.repo.mark_batch(int(batch["id"]), "completed", result=cached)
            self.repo.refresh_counters(run_id)
            run_log.log_event("info", f"批次 {int(batch['batch_index']) + 1} 命中缓存，跳过模型调用",
                              run_id=run_id)
            return
        body = str(batch.get("body") or "")
        total = max(1, int(run.get("total_batches") or 1))
        index = int(batch["batch_index"])
        user = prompts.MAP_USER_TEMPLATE.format(
            chapter_start=batch["chapter_start"], chapter_end=batch["chapter_end"],
            token_count=batch["token_count"], batch_index=index + 1, total_batches=total,
            cover_from=round(100 * index / total, 1), cover_to=round(100 * (index + 1) / total, 1),
            body=body,
        )
        prompt_tokens = self.counter.count(prompts.MAP_SYSTEM) + self.counter.count(user)
        need = self._output_need(int(batch.get("token_count") or 0))
        reserve = int(budget.get("output_reserve") or 0)
        boost = int(getattr(self, "_boost_output", {}).get(batch["id"], 0) or 0)
        max_out = self._max_out_for(budget, prompt_tokens, cap=max(need, reserve, boost, 4000))
        prompt_limit = int(budget.get("max_prompt") or 0)
        # 真实 tokenizer 可用：超了 12% 以上才拆批（模板开销与分隔符有边界误差）；
        # 估算模式：不据此拆批，让模型自己报"上下文不够"再处理——估算值不能当判据。
        over_real = self.counter.remote_ok and prompt_tokens > prompt_limit * 1.12
        over_hard = (not self.counter.remote_ok) and prompt_limit and prompt_tokens > prompt_limit * 3.0
        if prompt_limit and (over_real or over_hard):
            self._shrink_batch(run_id, batch, budget, reason="pre_call_budget")
            return

        self.repo.mark_batch(int(batch["id"]), "running", bump_attempts=True)
        attempts = int(batch.get("attempts") or 0)
        max_attempts = int(getattr(self.settings, "longan_max_attempts", 3) or 3)
        try:
            raw, p_tok, c_tok, tps, elapsed = self._call(
                system=prompts.MAP_SYSTEM, user=user, max_tokens=max_out,
                temperature=float(run.get("temperature") or 0.2), kind="l1",
            )
        except Exception as exc:  # noqa: BLE001
            message = str(exc)
            truncated_exc = isinstance(exc, TruncatedOutputError)
            if looks_like_endpoint_error(message):
                self._refresh_endpoint()
                self.repo.mark_batch(int(batch["id"]), "pending", error=f"endpoint: {message[:200]}")
                time.sleep(min(30, 5 * (attempts + 1)))
                return
            if truncated_exc or looks_like_truncation(message):
                # 截断优先"放大输出"再试，不要一上来就拆小；第二次仍截断才拆。
                if attempts + 1 < max_attempts:
                    try:
                        self._boost_output[batch["id"]] = min(
                            8000, int(self._boost_output.get(batch["id"], 0)) + 2500 or max_out * 2)
                    except Exception:  # noqa: BLE001
                        self._boost_output[batch["id"]] = 8000
                    self.repo.mark_batch(int(batch["id"]), "pending",
                                         error=f"truncated, retry with larger output: {message[:160]}")
                    return
                self._shrink_batch(run_id, batch, budget, reason="json_truncated")
                return
            if looks_like_overflow(message):
                if attempts + 1 < max_attempts:
                    self.repo.mark_batch(int(batch["id"]), "pending", error=f"overflow: {message[:200]}")
                    return
                self._shrink_batch(run_id, batch, budget, reason="overflow")
                return
            if attempts + 1 >= max_attempts:
                self.repo.mark_batch(int(batch["id"]), "failed", error=message[:800])
                run_log.log_event("error", f"批次 {index} 失败：{message[:200]}", run_id=run_id, batch=index)
                return
            self.repo.mark_batch(int(batch["id"]), "pending", error=message[:300])
            time.sleep(2.0)
            return

        normalized = lf_schema.normalize_l1(raw, batch=batch)
        missing = lf_schema.missing_keys(raw)
        if missing:
            normalized["schemaIssues"] = [f"missing:{key}" for key in missing]
        normalized["evidence"] = self._verify_evidence(normalized.get("evidence") or [], body)
        if not normalized.get("chapterSummaries"):
            normalized["schemaIssues"] = list(normalized.get("schemaIssues") or []) + ["no_chapter_summaries"]
        self.repo.mark_batch(int(batch["id"]), "completed", result=normalized, elapsed_ms=elapsed,
                             prompt_tokens=p_tok, completion_tokens=c_tok, tokens_per_sec=round(tps, 2))
        self.repo.refresh_counters(run_id)
        run_log.log_event("info", f"批次 {index + 1}/{total} 完成", run_id=run_id,
                          prompt_tokens=p_tok, completion_tokens=c_tok, tokens_per_sec=round(tps, 2))

    def _verify_evidence(self, evidence: list[dict[str, Any]], body: str) -> list[dict[str, Any]]:
        flat = re.sub(r"\s+", "", body)
        return [dict(item) | {"verified": bool(item.get("excerpt")) and
                              re.sub(r"\s+", "", str(item.get("excerpt"))) in flat}
                for item in evidence]

    def _shrink_batch(self, run_id: int, batch: dict[str, Any], budget: dict[str, int],
                      *, reason: str) -> None:
        body = str(batch.get("body") or "")
        pieces = [piece for piece in re.split(r"\n\s*\n", body) if piece.strip()]
        if len(pieces) < 2:
            self.repo.mark_batch(int(batch["id"]), "failed",
                                 error=f"cannot_shrink: {reason} (single paragraph)")
            return
        new_budget = max(256, int(int(batch["token_count"]) * 0.55))
        header = f"# 第{batch['chapter_start']}章 续（行 {batch['start_line']}-{batch['end_line']}）\n\n"

        def pack_block(items: list[str]) -> BatchDraft:
            text_block = header + "\n\n".join(items)
            return BatchDraft(
                batch_index=0, chapter_start=int(batch["chapter_start"]),
                chapter_end=int(batch["chapter_end"]), start_line=int(batch["start_line"]),
                end_line=int(batch["end_line"]), text=text_block,
                token_count=self.counter.count(text_block),
                char_count=sum(1 for ch in text_block if not ch.isspace()),
                split_reason="shrink",
                meta={"shrink_level": int(batch.get("shrink_level") or 0) + 1},
            )

        drafts: list[BatchDraft] = []
        pack: list[str] = []
        pack_tokens = self.counter.count(header)
        for piece in pieces:
            tokens = self.counter.count(piece)
            if pack and pack_tokens + tokens > new_budget:
                drafts.append(pack_block(pack))
                pack, pack_tokens = [], self.counter.count(header)
            pack.append(piece)
            pack_tokens += tokens
        if pack:
            drafts.append(pack_block(pack))
        self.repo.mark_batch(int(batch["id"]), "skipped", error=f"shrunk: {reason} → {len(drafts)} 批")
        run = self.repo.get_run(run_id) or {}
        self.repo.append_batches(run_id, drafts, prompt_version=PROMPT_VERSION,
                                 model_fingerprint=self.fingerprint,
                                 source_hash=str(run.get("source_hash") or ""))
        run_log.log_event("warn", f"批次 {batch['batch_index']} {reason} → 拆成 {len(drafts)} 批重跑",
                          run_id=run_id)

    def _persist_chapter_index(self, run_id: int) -> None:
        try:
            from app.services.longform.outline_service import chapter_index, save

            chapters, missing = chapter_index(self._completed_batches(run_id))
            if not chapters:
                return
            save(self.settings.data_converted_dir, f"run-{run_id}", "chapters.json", {
                "schemaVersion": 1, "runId": run_id, "chapterCount": len(chapters),
                "missingChapters": missing, "chapters": chapters,
            })
        except Exception:  # noqa: BLE001
            logger.warning("longform_chapter_index_failed", extra={"run_id": run_id}, exc_info=True)
    # --------------------------------------------------------------- L2
    def _l2_stage(self, run_id: int) -> None:
        run = self.repo.get_run(run_id) or {}
        budget = self._budget(run)
        batches = self._completed_batches(run_id)
        if not batches:
            raise StorageError("没有任何完成的批次，无法做阶段汇总")

        # 按章段落分阶段（控制在 8—14 章一段，便于人读也便于维度汇总）
        from app.services.longform.outline_service import chapter_index, stage_context  # noqa: F401

        chapters, _ = chapter_index(batches)
        if not chapters:
            raise StorageError("批次结果里没有逐章档案（chapterSummaries），无法做阶段汇总")
        group_size = int(getattr(self.settings, "longan_stage_chapters", 10) or 10)
        stages: list[list[dict[str, Any]]] = [
            chapters[index:index + group_size] for index in range(0, len(chapters), group_size)
        ]

        for group_index, group in enumerate(stages):
            if self._wait_if_paused(run_id) != "running":
                return
            start = int(group[0]["chapter"])
            end = int(group[-1]["chapter"])
            payload = "\n".join(
                f"第{c.get('chapter')}章《{c.get('title') or ''}》[{c.get('function') or ''}]"
                f"｜人:{'、'.join((c.get('persons') or [])[:6])}"
                f"｜地:{'、'.join((c.get('place') or [])[:3])}"
                f"｜事:{'；'.join((c.get('events') or [])[:5])}"
                + (f"｜对白:{c.get('_speech')}" if c.get("_speech") else "")
                for c in group
            )
            self._run_dimensions(run_id, run, budget, group, batch_range=(
                group_index * group_size, min(len(chapters), (group_index + 1) * group_size) - 1),
                chapter_text=payload)

    def _run_dimensions(self, run_id: int, run: dict[str, Any], budget: dict[str, int],
                        group: list[dict[str, Any]], *, batch_range: tuple[int, int],
                        chapter_text: str) -> None:
        start = int(group[0]["chapter"])
        end = int(group[-1]["chapter"])
        builders = {
            "themes": lambda: self._points_themes(run_id, start, end, chapter_text),
            "characters": lambda: self._points_characters(run_id, start, end, chapter_text),
            "world": lambda: self._points_world(run_id, start, end, chapter_text),
            "style": lambda: self._points_style(run_id, start, end, chapter_text),
            "methods": lambda: self._points_methods(run_id, start, end, chapter_text),
            "events": lambda: chapter_text,
        }
        for dimension in DIMENSION_ORDER:
            if self._wait_if_paused(run_id) != "running":
                return
            body = builders[dimension]()[: int(budget.get("body_budget") or 2500) * 3]
            template = prompts.L2_TEMPLATES.get(dimension)
            if not template:
                continue
            user = template.format(chapter_start=start, chapter_end=end, body=body)
            import hashlib

            digest = hashlib.sha256(f"{dimension}|{user}".encode("utf-8")).hexdigest()
            dimension_index = list(DIMENSION_ORDER).index(dimension) if dimension in DIMENSION_ORDER else 0
            slot_index = (int(group[0].get("chapter") or start) - 1) * 10 + dimension_index
            summary_id = self.repo.upsert_summary(
                run_id, level=2, group_index=slot_index,
                chapter_start=start, chapter_end=end,
                batch_start=batch_range[0], batch_end=batch_range[1],
                input_hash=digest, prompt_version=f"{PROMPT_VERSION}:{dimension}",
                model_fingerprint=self.fingerprint,
            )
            existing = self.repo.summary_by_key(run_id, 2, slot_index) or {}
            if existing.get("status") == "completed" and existing.get("input_hash") == digest:
                continue
            self.repo.mark_summary(summary_id, "running")
            prompt_tokens = self.counter.count(prompts.L2_SYSTEM) + self.counter.count(user)
            max_out = self._max_out_for(budget, prompt_tokens, cap=2400)
            try:
                raw, _, _, _, _ = self._call(
                    system=prompts.L2_SYSTEM, user=user, max_tokens=max_out,
                    temperature=float(run.get("temperature") or 0.2), kind=f"l2:{dimension}",
                )
                result = lf_schema.normalize_dimension(raw, dimension=dimension, group={
                    "group_index": start, "chapter_start": start, "chapter_end": end,
                    "batch_start": batch_range[0], "batch_end": batch_range[1],
                })
            except Exception as exc:  # noqa: BLE001
                self.repo.mark_summary(summary_id, "failed", error=str(exc)[:800])
                run_log.log_event("warn", f"L2 {dimension} {start}-{end} 失败：{str(exc)[:160]}",
                                  run_id=run_id)
                continue
            self.repo.mark_summary(summary_id, "completed", result=result)

    # 维度材料选取：点 vs 事件
    def _points_themes(self, run_id: int, start: int, end: int, chapters: str) -> str:
        return self._point_blocks(run_id, start, end, keys=("narrativeThemes",)) or chapters

    def _points_characters(self, run_id: int, start: int, end: int, chapters: str) -> str:
        return self._point_blocks(run_id, start, end, keys=("characterFunctions",)) or chapters

    def _points_world(self, run_id: int, start: int, end: int, chapters: str) -> str:
        return self._point_blocks(run_id, start, end, keys=("worldRules",)) or chapters

    def _points_style(self, run_id: int, start: int, end: int, chapters: str) -> str:
        return self._point_blocks(run_id, start, end, keys=("styleFindings",)) or chapters

    def _points_methods(self, run_id: int, start: int, end: int, chapters: str) -> str:
        return self._point_blocks(run_id, start, end, keys=("methodFindings",)) or chapters

    def _point_blocks(self, run_id: int, start: int, end: int, *, keys: tuple[str, ...]) -> str:
        batches = [b for b in self._completed_batches(run_id) if b.get("result")]
        out = []
        for batch in batches:
            if int(batch["chapter_end"]) < start or int(batch["chapter_start"]) > end:
                continue
            result = batch["result"]
            for key in keys:
                for item in (result.get(key) or [])[:6]:
                    out.append("｜".join(str(v) for v in item.values() if v))
        return "\n".join(out)[:3000]

    # ------------------------------------------------------- 大纲 / 细纲自动产出
    def _outline_stage(self, run_id: int) -> None:
        """用已完成的批次 + L3 直接出全书大纲；失败走兜底，绝不空转。"""

        try:
            from app.services.longform.outline_service import OutlineService

            service = OutlineService(repo=self.repo, pipeline=self)
            service.build_outline(run_id)
            run_log.log_event("info", "大纲已自动生成", run_id=run_id)
        except Exception as exc:  # noqa: BLE001 - 大纲失败不能拖垮整本书的完成状态
            logger.warning("longform_outline_auto_failed", extra={"run_id": run_id, "error": str(exc)[:200]})
            run_log.log_event("warn", f"大纲自动生成失败：{str(exc)[:200]}", run_id=run_id)

    def _auto_beats_stage(self, run_id: int) -> None:
        """先出前 N 章细纲（默认 3 章），其余可在页面按章补；N=0 表示不自动出。"""

        limit = int(getattr(self.settings, "longan_auto_beats_chapters", 3) or 3)
        if limit <= 0:
            return
        try:
            from app.services.longform.outline_service import OutlineService

            service = OutlineService(repo=self.repo, pipeline=self)
            chapters, _ = service.chapters(run_id)
            wanted = [int(c.get("chapter") or 0) for c in chapters[:limit]]
            if not wanted:
                return
            service.build_beats(run_id, chapters_filter=wanted)
            run_log.log_event("info", f"细纲已自动生成前 {len(wanted)} 章", run_id=run_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning("longform_beats_auto_failed", extra={"run_id": run_id, "error": str(exc)[:200]})
            run_log.log_event("warn", f"细纲自动生成失败：{str(exc)[:200]}", run_id=run_id)

    # ---------------------------------------------------------------- L3
    def _l3_stage(self, run_id: int) -> None:
        run = self.repo.get_run(run_id) or {}
        budget = self._budget(run)
        stages = [s for s in self.repo.list_summaries(run_id, 2) if s["status"] == "completed"]
        if not stages:
            raise StorageError("没有可用的阶段汇总，无法生成全书报告")
        payload_parts = []
        for stage in stages:
            result = stage.get("result") or {}
            payload_parts.append(
                f"[{result.get('dimension')}] 第{stage['chapter_start']}—{stage['chapter_end']}章 → "
                f"{json.dumps(result, ensure_ascii=False)[:1400]}"
            )
        body = "\n".join(payload_parts)[: int(budget.get("body_budget") or 2500) * 6]
        run_row = self.repo.refresh_counters(run_id) or run
        coverage = float(run_row.get("coverage") or 0)
        total_chapters = int((run.get("stats") or {}).get("chapter_count") or 0)
        covered = sum(int(b["chapter_end"]) - int(b["chapter_start"]) + 1 for b in self._completed_batches(run_id))
        covered = min(covered, total_chapters) if total_chapters else covered
        user = prompts.L3_USER_TEMPLATE.format(
            total_chapters=total_chapters, covered_chapters=covered,
            coverage=f"{coverage:.1%}", body=body,
        )
        import hashlib

        digest = hashlib.sha256(user.encode("utf-8")).hexdigest()
        summary_id = self.repo.upsert_summary(
            run_id, level=3, group_index=0, chapter_start=1, chapter_end=total_chapters,
            batch_start=0, batch_end=0, input_hash=digest,
            prompt_version=PROMPT_VERSION, model_fingerprint=self.fingerprint,
        )
        existing = self.repo.summary_by_key(run_id, 3, 0) or {}
        if existing.get("status") == "completed" and existing.get("input_hash") == digest:
            report = lf_schema.normalize_l3(existing.get("result") or {})
        else:
            self.repo.mark_summary(summary_id, "running")
            report, errors = None, []
            prompt_tokens = self.counter.count(prompts.L3_SYSTEM) + self.counter.count(user)
            for cap in (5000, 6500, 3000):
                try:
                    raw, _, _, _, _ = self._call(
                        system=prompts.L3_SYSTEM, user=user,
                        max_tokens=self._max_out_for(budget, prompt_tokens, cap=cap),
                        temperature=float(run.get("temperature") or 0.2), kind="l3",
                    )
                except Exception as exc:  # noqa: BLE001
                    errors.append(str(exc)[:300])
                    if looks_like_endpoint_error(str(exc)):
                        self._refresh_endpoint()
                    continue
                report = lf_schema.normalize_l3(raw)
                break
            if report is None:
                report = self._l3_fallback(stages, total_chapters=total_chapters, coverage=coverage,
                                           errors=errors)
                run_log.log_event("warn", "L3 模型输出不可用，已用阶段汇总直接成文",
                                  run_id=run_id, errors=errors[:2])
            self.repo.mark_summary(summary_id, "completed", result=report)

        report["coveragePercent"] = round(coverage * 100, 2)
        report["coveredChapters"] = covered
        report["totalChapters"] = total_chapters
        report["batchCount"] = len(self._completed_batches(run_id))
        report["model"] = run.get("model")
        report["endpoint"] = self.endpoint.get("root")
        report["report_md"] = self._render_report_md(run, report, stages)
        self.repo.merge_stats(run_id, {"l3": report, "report_md": report["report_md"]})

    def _l3_fallback(self, stages: list[dict[str, Any]], *, total_chapters: int,
                     coverage: float, errors: list[str]) -> dict[str, Any]:
        report = {
            "level": 3, "coverage": {"chapters": f"已覆盖 {total_chapters} 章",
                                     "ratio": f"{coverage:.1%}", "gaps": "见阶段区间"},
            "genre": "", "premise": "", "mainNarrative": "", "structure": "",
            "forming": "", "castRoles": [], "characters": [], "worldRules": [], "causality": [],
            "style": [], "methods": [], "commonFixes": [],
            "adultPolicy": {"hasAdult": "", "tiers": [], "positions": []},
            "contradictions": [], "uncertainties": ["L3 汇总模型输出不可用，本报告由阶段汇总合并"],
            "coverageNote": "由阶段汇总直接合并，未经模型二次综合",
            "l3Degraded": True, "l3Errors": errors[:3],
        }
        for stage in stages:
            result = stage.get("result") or {}
            dim = result.get("dimension")
            if dim == "events":
                report["causality"] = [f"第{i.get('chapter')}章：{i.get('event')}"
                                       for i in (result.get("items") or [])][:40]
            elif dim == "characters":
                report["characters"] = [{"name": i.get("name"), "identity": "", "motive": "",
                                         "function": i.get("role"), "arc": i.get("change")}
                                        for i in (result.get("items") or [])][:12]
            elif dim == "world":
                report["worldRules"] = [{"rule": i.get("rule"), "limit": i.get("limit"),
                                         "narrativeUse": i.get("change")}
                                        for i in (result.get("items") or [])][:8]
            elif dim == "style":
                report["style"] = [{"aspect": i.get("aspect"), "finding": i.get("finding"),
                                    "stability": i.get("stability")}
                                   for i in (result.get("items") or [])][:8]
            elif dim == "methods":
                report["methods"] = [{"name": i.get("name"), "how": i.get("how"), "transfer": ""}
                                     for i in (result.get("items") or [])][:12]
        return report

    def _render_report_md(self, run: dict[str, Any], report: dict[str, Any],
                          stages: list[dict[str, Any]]) -> str:
        lines = [f"# 长篇文学分析报告 · run #{run.get('id')}",
                 f"> 覆盖率 {report.get('coveragePercent')}%（{report.get('coveredChapters')}/"
                 f"{report.get('totalChapters')} 章）· 批次 {report.get('batchCount')} · "
                 f"模型 {report.get('model')} · 端点 {report.get('endpoint')}", ""]
        for key, title in (("genre", "题材"), ("premise", "前提"), ("mainNarrative", "主要叙事"),
                           ("forming", "复写判断"), ("structure", "结构")):
            lines.append(f"- {title}：{report.get(key) or '材料不足'}")
        if report.get("castRoles"):
            lines.append("\n## 结构角色")
            lines += [f"- {c.get('name')}（{c.get('role')}）：{c.get('why')}" for c in report["castRoles"]]
        if report.get("characters"):
            lines.append("\n## 人物")
            lines += [f"- {c.get('name')}：{c.get('identity')}｜{c.get('motive')}｜{c.get('arc')}"
                      for c in report["characters"]]
        if report.get("commonFixes"):
            lines.append("\n## 通用修法")
            lines += [f"- {i.get('original')} → {i.get('fix')}（{i.get('where')}）"
                      for i in report["commonFixes"]]
        if report.get("causality"):
            lines.append("\n## 因果链")
            lines += [f"{n}. {x}" for n, x in enumerate(report["causality"], start=1)]
        lines.append("")
        return "\n".join(lines)
