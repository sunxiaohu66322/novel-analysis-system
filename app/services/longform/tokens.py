"""llama.cpp 运行时能力读取与真实 Token 计数。

原则：不假设"宣传上下文 = 实际可用上下文"。
- `/props` 给 n_ctx、total_slots、model_path、build_info、chat_template_caps；
- `/slots` 给单槽 n_ctx 与当前处理状态；
- `/tokenize` 是唯一可信的 Token 口径，不用中文字数估算；
三个接口都不支持时，明确标记 degraded，并按实测比例回退估算（不得谎报为精确值）。
"""

from __future__ import annotations

import hashlib
import math
import threading
import time
from typing import Any

import httpx

# 实测：Qwen3.6 RP 的 BPE 在中文正文上约 0.58 token/汉字、ASCII 约 0.28 token/字符。
_CJK_PER_TOKEN = 0.63
_ASCII_PER_TOKEN = 0.30


def llama_root(base_url: str) -> str:
    """把 OpenAI 兼容地址还原成 llama.cpp 服务根地址。"""

    root = (base_url or "").strip()
    for suffix in ("/v1/chat/completions", "/chat/completions", "/v1", "/inference"):
        if root.endswith(suffix):
            root = root[: -len(suffix)]
            break
    return root.rstrip("/")


def estimate_tokens(text: str) -> int:
    """按实测比例估算 Token。

    _CJK_PER_TOKEN / _ASCII_PER_TOKEN 的单位是"每个 Token 对应多少字符"，
    所以 Token 数 = 字符数 x 该比例。旧版写成了除法，把中文高估了约 3 倍
    （实测 839 字正文被估成 1882 tok，实际约 490 tok），导致批次被切成
    应有大小的 1/3，批次数翻数倍，每批都要重付一次完整的 JSON 输出开销。
    """

    cjk = sum(1 for char in text if "\u3400" <= char <= "\u9fff" or "\uf900" <= char <= "\uffef")
    other = max(0, len(text) - cjk)
    return max(1, math.ceil(cjk * _CJK_PER_TOKEN + other * _ASCII_PER_TOKEN))


class TokenCounter:
    """线程安全的 /tokenize 计数器，带进程内缓存。"""

    def __init__(
        self,
        base_url: str,
        *,
        timeout: float = 45.0,
        prefer_remote: bool = True,
    ) -> None:
        self.root = llama_root(base_url)
        self.timeout = timeout
        self.prefer_remote = prefer_remote
        self._cache: dict[str, int] = {}
        self._lock = threading.Lock()
        self.remote_ok = False
        self.remote_error = ""
        self.calls = 0
        self._dead = False
        self._dead_at = 0.0

    # ------------------------------------------------------------------
    def count(self, text: str) -> int:
        if not text:
            return 0
        key = hashlib.sha1(text.encode("utf-8")).hexdigest()
        with self._lock:
            cached = self._cache.get(key)
        if cached is not None:
            return cached
        if self.prefer_remote and self.root and not self._dead:
            try:
                value = self._remote(text)
                with self._lock:
                    self.remote_ok = True
                    self.calls += 1
                    self._cache[key] = value
                return value
            except Exception as exc:  # noqa: BLE001 - 回退估算，但要记录原因
                with self._lock:
                    self.remote_ok = False
                    self.remote_error = str(exc)[:200]
                    self._dead = True
                    self._dead_at = time.time()
        value = estimate_tokens(text)
        with self._lock:
            self._cache[key] = value
        return value

    def _remote(self, text: str) -> int:
        with httpx.Client(timeout=self.timeout) as client:
            response = client.post(f"{self.root}/tokenize", json={"content": text})
            response.raise_for_status()
            payload = response.json()
        tokens = payload.get("tokens")
        if not isinstance(tokens, list):
            raise ValueError("unexpected /tokenize payload")
        return len(tokens)

    def info(self) -> dict[str, Any]:
        with self._lock:
            return {
                "root": self.root,
                "mode": "llama.cpp /tokenize" if self.remote_ok else "estimate",
                "remote_ok": self.remote_ok,
                "remote_error": self.remote_error,
                "cached_entries": len(self._cache),
            }


def probe_runtime(base_url: str, *, timeout: float = 8.0) -> dict[str, Any]:
    """读取 llama.cpp 运行状态。不支持的项目明确标 unavailable。"""

    root = llama_root(base_url)
    result: dict[str, Any] = {
        "endpoint": root,
        "probed_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "props": None,
        "slots": None,
        "tokenize": None,
        "health": None,
        "unsupported": [],
    }
    with httpx.Client(timeout=timeout) as client:
        try:
            result["health"] = client.get(f"{root}/health").status_code
        except Exception as exc:  # noqa: BLE001
            result["health"] = f"error: {exc}"[:160]
        try:
            response = client.get(f"{root}/props")
            response.raise_for_status()
            props = response.json()
        except Exception as exc:  # noqa: BLE001
            result["unsupported"].append(f"/props: {exc}"[:160])
            props = {}
        result["props"] = props
        try:
            response = client.get(f"{root}/slots")
            response.raise_for_status()
            result["slots"] = response.json()
        except Exception as exc:  # noqa: BLE001
            result["unsupported"].append(f"/slots: {exc}"[:160])
        try:
            response = client.post(f"{root}/tokenize", json={"content": "统计口径校验：你好，世界。"})
            response.raise_for_status()
            result["tokenize"] = len(response.json().get("tokens") or [])
        except Exception as exc:  # noqa: BLE001
            result["unsupported"].append(f"/tokenize: {exc}"[:160])

    settings_block = props.get("default_generation_settings") or {}
    slots = result["slots"] or []
    slot_ctx = int(slots[0].get("n_ctx") or 0) if slots else 0
    n_ctx = int(props.get("n_ctx") or settings_block.get("n_ctx") or slot_ctx or 0)
    caps = props.get("chat_template_caps") or {}
    result["summary"] = {
        "model_alias": props.get("model_alias") or "",
        "model_path": props.get("model_path") or "",
        "model_ftype": props.get("model_ftype") or "",
        "build_info": props.get("build_info") or "",
        "n_ctx": n_ctx,
        "slot_ctx": slot_ctx,
        "total_slots": int(props.get("total_slots") or len(slots) or 0),
        "parallel": int(props.get("total_slots") or len(slots) or 0),
        "supports_system_role": bool(caps.get("supports_system_role")),
        "supports_reasoning_effort": bool(caps.get("supports_reasoning_effort")),
        "chat_format": (settings_block.get("params") or {}).get("chat_format", ""),
        "reasoning_format": (settings_block.get("params") or {}).get("reasoning_format", ""),
        # llama.cpp 的 HTTP 接口不暴露 GPU 卸载层数 / 显存峰值 / KV 类型：
        "gpu_offload": "unavailable (llama.cpp HTTP 接口不暴露 n_gpu_layers)",
        "kv_cache_type": "unavailable (仅启动参数已知，接口不返回)",
        "vram_peak": "unavailable (需 nvidia-smi 外部采样)",
    }
    return result


def model_fingerprint(summary: dict[str, Any]) -> str:
    """缓存键里的模型指纹：换模型 / 换量化 / 换上下文都会变。"""

    parts = [
        str(summary.get("model_path") or ""),
        str(summary.get("build_info") or ""),
        str(summary.get("n_ctx") or ""),
        str(summary.get("model_ftype") or ""),
    ]
    return hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()[:16]


def usable_prompt_budget(
    n_ctx: int,
    *,
    max_input_tokens: int,
    max_output_tokens: int,
    safety_margin: float,
    overhead_tokens: int = 900,
) -> dict[str, int]:
    """按上下文、输出预留与安全余量算出本批可用的正文 Token 预算。"""

    if n_ctx <= 0:
        return {
            "n_ctx": 0, "max_prompt": max_input_tokens,
            "body_budget": max(256, max_input_tokens - overhead_tokens),
            "safe_total": 0,
        }
    safe_total = int(n_ctx * (1.0 - max(0.0, min(0.4, safety_margin))))
    max_prompt = min(max_input_tokens, safe_total - max_output_tokens - overhead_tokens)
    return {
        "n_ctx": n_ctx,
        "safe_total": safe_total,
        "max_prompt": max_prompt,
        "body_budget": max(256, int(max_prompt * 0.95)),
        "output_reserve": max_output_tokens,
    }


MANIFEST_CANDIDATES = ("src/list.json", "manifest.json", "index.json", "modules.json", "files.json")


def read_manifest(root: str, *, timeout: float = 10.0) -> dict | None:
    """尝试读取小说的 manifest（成书装配先看有没有清单）。"""

    for name in MANIFEST_CANDIDATES:
        try:
            with httpx.Client(timeout=timeout) as client:
                response = client.get(f"{root}/{name}")
            if response.status_code == 200:
                data = response.json()
                if isinstance(data, dict):
                    data.setdefault("_source", f"/{name}")
                    return data
        except Exception:  # noqa: BLE001 - 清单只是锦上添花
            continue
    return None
