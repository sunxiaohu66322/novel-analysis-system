from __future__ import annotations

import json
import logging
import re
import subprocess
import threading
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

import httpx
from pydantic import ValidationError

from app.config import Settings, get_settings
from app.services import run_log
from app.utils.errors import StorageError

logger = logging.getLogger(__name__)


class TruncatedOutputError(StorageError):
    """模型写到 max_tokens 就停了（finish_reason=length），JSON 必然不闭合。

    这是可恢复的错误：上层放大 max_tokens 或拆小输入即可，不该当成模型故障。
    """

# 单卡单实例：Magnitude 收到两个并发 chat 请求会直接把模型实例打死
# （日志：model_instance_stopped → exit code 1）。
# 全进程只允许一个请求在飞，后来的排队等。
_GLOBAL_LLM_LOCK = threading.Lock()

# 短请求（场景边界判断等）先试短系统提示，模型对短指令的跟随率明显更高
SHORT_SYSTEM = "只输出一个 JSON 对象，不要解释，不要 Markdown。格式见用户消息。"

_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL | re.IGNORECASE)
_JSON_OBJECT_RE = re.compile(r"\{.*\}", re.DOTALL)


@dataclass(frozen=True)
class LLMRequestOptions:
    """Per-call overrides for latency-sensitive LLM work.

    Query parsing must not inherit the long defaults used by annotation:
    it sets a short timeout, no retries, bounded output and low reasoning.
    """

    model: str | None = None
    temperature: float | None = None
    max_tokens: int | None = None
    reasoning_effort: str | None = None
    timeout_seconds: float | None = None
    max_retries: int | None = None
    json_response_format: bool = False


def extract_json_object(content: str) -> dict[str, Any]:
    """Extract a JSON object from plain text or a Markdown fenced response."""

    candidates: list[str] = []
    fenced = _JSON_FENCE_RE.findall(content)
    candidates.extend(item.strip() for item in fenced)
    candidates.append(content.strip())

    object_match = _JSON_OBJECT_RE.search(content)
    if object_match:
        candidates.append(object_match.group(0))

    for candidate in candidates:
        if not candidate:
            continue
        try:
            value = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            return value
    raise StorageError("LLM response does not contain a valid JSON object")


class JsonLLMClient(ABC):
    model: str

    def close(self) -> None:
        """Release adapter-owned resources when present."""

    @abstractmethod
    def request_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
    ) -> dict[str, Any]:
        raise NotImplementedError

    def request_json_with_options(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        options: LLMRequestOptions | None = None,
    ) -> dict[str, Any]:
        """Adapters that support per-call knobs override this method."""

        return self.request_json(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
        )

    def request_typed(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        response_model: type[Any],
        max_tokens: int | None = None,
    ) -> Any:
        raw = self.request_json_with_options(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            options=LLMRequestOptions(max_tokens=max_tokens) if max_tokens else None,
        )
        try:
            return response_model.model_validate(raw)
        except ValidationError as exc:
            raise StorageError(f"LLM response validation failed: {exc}") from exc


class OpenAICompatibleClient(JsonLLMClient):
    def __init__(
        self,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
        model: str | None = None,
        timeout_seconds: float | None = None,
        client: httpx.Client | None = None,
        settings: Settings | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.base_url = (base_url or self.settings.llm_base_url).rstrip("/")
        if not self.base_url:
            raise ValueError("LLM_BASE_URL is not configured")
        self.api_key = api_key or self.settings.llm_api_key.get_secret_value()
        self.model = model or self.settings.llm_model
        if not self.model:
            raise ValueError("LLM_MODEL is not configured")
        self._owns_client = client is None
        self.max_retries = max(0, self.settings.llm_max_retries)
        self.retry_backoff_seconds = max(
            0.0,
            self.settings.llm_retry_backoff_seconds,
        )
        self.client = client or httpx.Client(
            timeout=timeout_seconds or self.settings.llm_timeout_seconds
        )

    def close(self) -> None:
        if self._owns_client:
            self.client.close()

    def _chat_endpoint(self) -> str:
        if self.base_url.endswith("/v1"):
            return f"{self.base_url}/chat/completions"
        return f"{self.base_url}/v1/chat/completions"

    def request_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
    ) -> dict[str, Any]:
        return self.request_json_with_options(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            options=None,
        )

    def _health_root(self) -> str:
        base = (self.base_url or "").rstrip("/")
        return base.split("/inference")[0].split("/v1")[0].rstrip("/")

    def _wait_ready(self) -> None:
        """后端冷启动时等它就绪，而不是立刻报错。"""

        if not getattr(self.settings, "llm_wait_ready", True):
            return
        root = self._health_root()
        if not root:
            return
        deadline = time.monotonic() + float(
            getattr(self.settings, "llm_ready_timeout_seconds", 240)
        )
        logged = False
        while time.monotonic() < deadline:
            try:
                if httpx.get(f"{root}/health", timeout=3.0).status_code == 200:
                    if logged:
                        run_log.log_event("info", "模型底座已就绪，继续执行")
                    return
            except Exception:  # noqa: BLE001
                pass
            if not logged:
                run_log.log_event("warn", "模型底座未就绪，等待加载…", endpoint=root)
                logged = True
            time.sleep(5)

    def request_json_with_options(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        options: LLMRequestOptions | None = None,
    ) -> dict[str, Any]:
        # 全局串行：并发两个 chat 请求会把 Magnitude 的模型实例打死
        acquired = _GLOBAL_LLM_LOCK.acquire(timeout=1800)
        try:
            return self._request_json_locked(
                system_prompt=system_prompt, user_prompt=user_prompt, options=options,
            )
        finally:
            if acquired:
                _GLOBAL_LLM_LOCK.release()

    def _request_json_locked(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        options: LLMRequestOptions | None = None,
    ) -> dict[str, Any]:
        options = options or LLMRequestOptions()
        self._wait_ready()
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        payload: dict[str, Any] = {
            "model": options.model or self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": (
                options.temperature
                if options.temperature is not None else 0.2
            ),
        }
        # llama.cpp 在缺省 max_tokens 时会一直生成到上下文上限（实测一次
        # 场景切分烧掉 6k+ token 还没停）。所有调用都必须有输出上限：
        # 显式传了用显式的，没传用全局默认（LLM_DEFAULT_MAX_TOKENS，缺省 1200）。
        payload["max_tokens"] = int(
            options.max_tokens
            or getattr(self.settings, "llm_default_max_tokens", 1200)
            or 1200
        )
        if options.reasoning_effort and not getattr(self.settings, "llm_disable_thinking", False):
            payload["reasoning_effort"] = options.reasoning_effort
        if getattr(self.settings, "llm_disable_thinking", False):
            # Magnitude 上 `reasoning_effort` 与 `chat_template_kwargs` 里的思考控制
            # 互斥（同时传直接 400）。只保留 chat_template_kwargs，
            # 否则 Qwen3.x 会把 max_tokens 全烧在 reasoning_content 里、content 返回 null。
            payload["chat_template_kwargs"] = {"enable_thinking": False}
        if options.json_response_format:
            payload["response_format"] = {"type": "json_object"}
        started = time.monotonic()
        max_retries = (
            options.max_retries
            if options.max_retries is not None else self.max_retries
        )
        for attempt in range(max_retries + 2):
            post_kwargs: dict[str, Any] = {"json": payload}
            if options.timeout_seconds is not None:
                post_kwargs["timeout"] = options.timeout_seconds
            try:
                response = self.client.post(
                    self._chat_endpoint(),
                    headers=headers,
                    **post_kwargs,
                )
                response.raise_for_status()
            except httpx.HTTPStatusError as exc:
                status_code = exc.response.status_code
                if status_code == 409:
                    # Magnitude 的 "model_instance_stopped"：实例被显存撑死，
                    # 不是队列冲突。重试也不会好，直接给出可读原因。
                    raise StorageError(
                        "模型实例已崩溃（409）：显存不足，Magnitude 停止了该模型。"
                        "请换用更小的量化/模型，或降低上下文。"
                    ) from exc
                # 网关（Strata / LiteLLM 等）在 json_object 模式下遇到
                # finish_reason=length 会回 502/503 structured_output_failed。
                # 这类失败换成普通文本模式再试一次，JSON 由 extract_json_object 从正文里取。
                if payload.get("response_format") and status_code in {400, 422, 500, 502, 503}:
                    payload.pop("response_format", None)
                    logger.warning("structured_fallback", extra={"status": status_code})
                    continue
                retryable = status_code in {408, 429} or status_code >= 500
                if not retryable or attempt >= max_retries:
                    raise StorageError(f"LLM request failed: {exc}") from exc
            except httpx.TransportError as exc:
                if attempt >= max_retries:
                    raise StorageError(f"LLM request failed: {exc}") from exc
            else:
                try:
                    body = response.json()
                    message = body["choices"][0]["message"]
                    content = message.get("content")
                except (ValueError, KeyError, IndexError, TypeError) as exc:
                    error = StorageError(f"LLM response parsing failed: {exc}")
                else:
                    if not isinstance(content, str) or not content.strip():
                        # 兼容"只想不答"：有些推理模型把 JSON 写在 reasoning_content 里，
                        # 即使关了思考也可能因为没有 chat template 支持而回退到这里。
                        reasoning = message.get("reasoning_content") or ""
                        if isinstance(reasoning, str) and "{" in reasoning:
                            content = reasoning
                    finish_reason = (body["choices"][0] or {}).get("finish_reason")
                    if not isinstance(content, str) or not content.strip():
                        error = StorageError("LLM returned a non-text response")
                    elif finish_reason == "length":
                        # 明确告诉上层：是写满了，不是模型乱答
                        error = TruncatedOutputError(
                            f"output truncated at max_tokens={payload.get('max_tokens')}: "
                            f"finish_reason=length, content_chars={len(content)}"
                        )
                    else:
                        try:
                            result = extract_json_object(content)
                        except StorageError as exc:
                            error = exc
                        else:
                            run_log.log_event(
                                "info",
                                f"模型返回成功 · {self.model.split(':')[-1][:28]}",
                                elapsed_ms=int((time.monotonic() - started) * 1000),
                                endpoint=self._chat_endpoint(),
                                prompt_chars=len(user_prompt),
                                content_chars=len(content),
                            )
                            return result
                if attempt >= max_retries:
                    run_log.log_event(
                        "error",
                        f"模型调用失败 · {self.model.split(':')[-1][:28]}",
                        elapsed_ms=int((time.monotonic() - started) * 1000),
                        endpoint=self._chat_endpoint(),
                        attempt=attempt + 1,
                        error=str(error)[:400],
                    )
                    raise error
            if self.retry_backoff_seconds:
                time.sleep(self.retry_backoff_seconds * (2**attempt))
        raise StorageError("LLM request failed after retries")  # pragma: no cover


class CodexExecClient(JsonLLMClient):
    """Adapter that asks a local Codex CLI process for one JSON response."""

    def __init__(
        self,
        *,
        executable: str | None = None,
        model: str | None = None,
        timeout_seconds: int | None = None,
        settings: Settings | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.executable = executable or self.settings.codex_exec_path
        self.model = model or self.settings.llm_model or "codex-default"
        self.timeout_seconds = (
            timeout_seconds or self.settings.codex_exec_timeout_seconds
        )

    def request_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
    ) -> dict[str, Any]:
        prompt = (
            f"{system_prompt.strip()}\n\n"
            "只输出一个合法 JSON 对象，不要输出 Markdown 代码围栏或额外解释。\n\n"
            f"{user_prompt.strip()}"
        )
        command = [
            self.executable,
            "exec",
            "--skip-git-repo-check",
            "--sandbox",
            "read-only",
            "-",
        ]
        try:
            completed = subprocess.run(
                command,
                input=prompt,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=self.timeout_seconds,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise StorageError(
                f"codex exec timed out after {self.timeout_seconds}s"
            ) from exc
        except OSError as exc:
            raise StorageError(f"cannot start codex exec: {exc}") from exc

        if completed.returncode != 0:
            message = (completed.stderr or completed.stdout or "").strip()
            raise StorageError(
                f"codex exec failed with exit code {completed.returncode}: "
                f"{message[-1000:]}"
            )
        return extract_json_object(completed.stdout)


class FallbackJsonClient(JsonLLMClient):
    """主模型不可用时自动落到备用端点。

    Magnitude（10100）在本机会跑几分钟后自行退出，重启期间请求必然失败。
    有备用 llama.cpp（8081）时，一次调用先试主端点，失败再试备用，
    这样索引 / 蒸馏不会因为底座抖动而整本作废。
    """

    def __init__(self, primary: JsonLLMClient, secondary: JsonLLMClient) -> None:
        self.primary = primary
        self.secondary = secondary
        self.model = getattr(primary, "model", "")
        self._primary_dead_until = 0.0

    def _primary_alive(self) -> bool:
        """2 秒探活。主端点挂的时候不要先等满它的 180 秒超时再回落。"""

        now = time.time()
        if self._primary_dead_until and now < self._primary_dead_until:
            return False
        base = str(getattr(self.primary, "base_url", "") or "")
        root = base.split("/inference")[0].split("/v1")[0].rstrip("/")
        if not root:
            return True
        try:
            with httpx.Client(timeout=2.0) as probe:
                ok = probe.get(f"{root}/health").status_code == 200
        except Exception:  # noqa: BLE001
            ok = False
        if not ok:
            self._primary_dead_until = now + 60
        return ok

    def close(self) -> None:
        for client in (self.primary, self.secondary):
            try:
                client.close()
            except Exception:  # noqa: BLE001
                pass

    def request_json(self, *, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        return self.request_json_with_options(
            system_prompt=system_prompt, user_prompt=user_prompt, options=None,
        )

    def request_json_with_options(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        options: LLMRequestOptions | None = None,
    ) -> dict[str, Any]:
        if not self._primary_alive():
            return self.secondary.request_json_with_options(
                system_prompt=system_prompt, user_prompt=user_prompt, options=options,
            )
        try:
            return self.primary.request_json_with_options(
                system_prompt=system_prompt, user_prompt=user_prompt, options=options,
            )
        except Exception as exc:  # noqa: BLE001 - 主端点任何失败都该落到备用
            logger.warning("llm_primary_failed_falling_back", extra={"error": str(exc)[:200]})
            self._primary_dead_until = time.time() + 60
            return self.secondary.request_json_with_options(
                system_prompt=system_prompt, user_prompt=user_prompt, options=options,
            )


def build_llm_client(settings: Settings | None = None) -> JsonLLMClient:
    settings = settings or get_settings()
    if settings.llm_adapter == "openai_compatible":
        primary = OpenAICompatibleClient(settings=settings)
        fallback_url = (getattr(settings, "llm_fallback_base_url", "") or "").strip()
        if fallback_url:
            fallback_settings = settings.model_copy(update={
                "llm_base_url": fallback_url,
                "llm_model": (getattr(settings, "llm_fallback_model", "") or settings.llm_model),
                "llm_api_key": getattr(settings, "llm_fallback_api_key", settings.llm_api_key),
            })
            return FallbackJsonClient(primary, OpenAICompatibleClient(settings=fallback_settings))
        return primary
    if settings.llm_adapter == "codex_exec":
        return CodexExecClient(settings=settings)
    raise ValueError(f"unsupported LLM_ADAPTER: {settings.llm_adapter}")


