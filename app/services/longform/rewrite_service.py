"""长篇分析 · 复写器 + 成书装配。

输入：data/converted/longform/run-{id}/rewrite-pack.json
    {globalPrompt, chapters:[{chapter,title,system,prompt,wordBudget,beats}]}
    章块也可能带 source（原书这一章的原文）。有 source 时走「散文模式」：
    模型直接写纯文本正文，不要求 JSON —— 两三千字的正文塞进 JSON 字段极易被
    max_tokens 截断或把引号写坏，解析一失败整章就白跑。

产物（全部落在 data/converted/longform/run-{id}/ 下，一律原子写）：
    rewrite/第NNNN章.md        逐章正文
    rewrite/progress.json      逐章进度（已完成 / 总章数 / 失败章）
    book.md                    整本（Markdown：# 书名 + ## 第N章 标题 + 正文）
    book.txt                   整本（纯文本，章节之间空两行）
    book.json                  成书统计

设计约束：
- 逐章串行，不并发打模型（与 LongformPipeline 的单任务串行一致）；
- 单章失败不中断整轮，失败章号记进 failures，稍后重跑该章即可；
- 复写包里的 system 用 v2/v3 的模板格式；若模板占位符对不上（例如换了参数名），
  退回用 pack.globalPrompt 当 system，保证旧包也能跑；
- 长度只统计非空白字符，低于该章 wordBudget 的 60% 标 short: true，不重试。
"""

from __future__ import annotations

import json
import logging
import re
import time
from pathlib import Path
from typing import Any

import httpx

from app.clients.llm_client import LLMRequestOptions
from app.services import run_log

logger = logging.getLogger(__name__)

# 正文短于目标字数的这个比例就标 short（不重试，只标记）
SHORT_RATIO = 0.6


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def non_space_chars(text: str) -> int:
    """正文字数：只算非空白字符。"""

    return sum(1 for char in text if not char.isspace())


def atomic_write_text(target: Path, content: str) -> None:
    """临时文件 + Path.replace，避免半截文件被下游读到。"""

    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".tmp")
    temporary.write_text(content, encoding="utf-8")
    temporary.replace(target)


def import_rewrite_template() -> str:
    """取当前生效版本的复写系统模板；没有就退回 v2 的（占位符一致）。"""

    try:
        from app.prompts.longform import current as prompts

        template = getattr(prompts, "REWRITE_SYSTEM_TEMPLATE", "")
        if template:
            return str(template)
    except Exception:  # noqa: BLE001 - 模板取不到不影响用包里的 system
        logger.warning("rewrite_template_import_failed", exc_info=True)
    try:
        from app.prompts.longform import v2

        return str(getattr(v2, "REWRITE_SYSTEM_TEMPLATE", ""))
    except Exception:  # noqa: BLE001
        return ""


def extract_body(payload: dict[str, Any]) -> str:
    """从模型返回里抽正文：优先 body，其次 text / content / chapterText，最后正文段落。"""

    if not isinstance(payload, dict):
        text = str(payload or "")
        return text.strip()
    for key in ("body", "text", "content", "chapterText", "novel", "prose"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
        if isinstance(value, list):
            joined = "\n\n".join(str(item).strip() for item in value if str(item).strip())
            if joined:
                return joined
    # 兜底：把顶层里最长的那个字符串当正文
    candidates = [value for value in payload.values() if isinstance(value, str)]
    if candidates:
        return max(candidates, key=len).strip()
    return ""


def _pick_title(payload: dict[str, Any], fallback: str) -> str:
    for key in ("title", "chapterTitle"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return fallback


def _strip_heading(body: str, chapter: int) -> str:
    """模型有时会把「第N章 标题」写进正文首行；装配时会再补一次标题，这里去掉。"""

    lines = body.split("\n")
    for index, line in enumerate(lines[:3]):
        stripped = line.strip()
        if not stripped:
            continue
        if re.match(rf"^#*\s*第\s*{chapter}\s*章", stripped) or stripped.startswith("#"):
            return "\n".join(lines[index + 1:]).lstrip("\n").strip()
        break
    return body.strip()


def parse_chapter_spec(spec: str) -> list[int]:
    """'1,2,5-7' → [1,2,5,6,7]；空串 → 空列表。"""

    wanted: set[int] = set()
    for piece in (spec or "").replace("，", ",").split(","):
        piece = piece.strip()
        if not piece:
            continue
        match = re.fullmatch(r"(\d+)\s*[-~—]\s*(\d+)", piece)
        if match:
            start, end = int(match.group(1)), int(match.group(2))
            if start > end:
                start, end = end, start
            wanted.update(range(start, end + 1))
            continue
        wanted.add(int(piece))
    return sorted(number for number in wanted if number > 0)


class RewriteService:
    def __init__(self, repo: Any = None, pipeline: Any = None, settings: Any = None) -> None:
        self.repo = repo if repo is not None else getattr(pipeline, "repo", None)
        self.pipeline = pipeline
        self.settings = settings if settings is not None else getattr(pipeline, "settings", None)
        if self.settings is None:
            raise ValueError("RewriteService 需要 settings（data_converted_dir 的来源）")

    # ---------------------------------------------------------------- 路径
    def base_dir(self, run_id: int) -> Path:
        return Path(self.settings.data_converted_dir) / "longform" / f"run-{run_id}"

    def rewrite_dir(self, run_id: int) -> Path:
        return self.base_dir(run_id) / "rewrite"

    def chapter_path(self, run_id: int, chapter: int) -> Path:
        return self.rewrite_dir(run_id) / f"第{int(chapter):04d}章.md"

    # ---------------------------------------------------------------- 复写包
    def load_pack(self, run_id: int) -> dict[str, Any] | None:
        path = self.base_dir(run_id) / "rewrite-pack.json"
        if not path.is_file():
            return None
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            logger.warning("rewrite_pack_unreadable", extra={"run_id": run_id})
            return None
        return payload if isinstance(payload, dict) else None

    def _blocks(self, pack: dict[str, Any]) -> list[dict[str, Any]]:
        blocks = pack.get("chapters") or []
        return [block for block in blocks if isinstance(block, dict) and int(block.get("chapter") or 0) > 0]

    def _find_block(self, pack: dict[str, Any], chapter: int) -> dict[str, Any] | None:
        for block in self._blocks(pack):
            if int(block.get("chapter") or 0) == int(chapter):
                return block
        return None

    def _headroom(self, run: dict[str, Any]) -> int:
        """单章输出额度上限：受上下文预算和模型输出上限共同限制。"""

        cap = 8000
        try:
            budget = self.pipeline._budget(run) if self.pipeline is not None else {}
            safe_total = int(budget.get("safe_total") or 0)
            # 留出提示词占位：单章正文提示词通常在 1k—3k token，这里按 2000 兜底
            if safe_total:
                cap = min(cap, max(1024, safe_total - 2000))
        except Exception:  # noqa: BLE001 - 预算算不出来就用保守值
            cap = 8000
        return max(1024, cap)

    def _system_for(self, pack: dict[str, Any], block: dict[str, Any]) -> str:
        """复写包的 system；占位符对不上时按模板重渲染，再不行用 globalPrompt。"""

        system = str(block.get("system") or "").strip()
        global_prompt = str(pack.get("globalPrompt") or "").strip()
        chapter = int(block.get("chapter") or 0)
        word_budget = block.get("wordBudget") or 0
        try:
            word_budget_int = int(word_budget)
        except (TypeError, ValueError):
            word_budget_int = 0
        if not system:
            template = import_rewrite_template()
            if template:
                try:
                    system = template.format(
                        chapter=chapter,
                        pov="第三人称限知",
                        style_hint=pack.get("styleSummary") or "沿用原书的叙述语感",
                        word_budget=word_budget_int or "",
                        word_floor=int(word_budget_int * SHORT_RATIO) if word_budget_int else "",
                        forbidden="人名、关系、时间、规则",
                        hook="",
                    )
                except (KeyError, IndexError, ValueError):
                    system = ""
        if system and global_prompt:
            # 复写包的 usage 写明 globalPrompt 与章节 system 二选一，这里合并成一份更稳：
            # 全局指令在后面，章节硬约束在前，避免章节约束被长文淹没。
            return f"{system}\n\n【全局复写指令】\n{global_prompt}"
        return system or global_prompt

    def _prose_mode(self, block: dict[str, Any], pack: dict[str, Any]) -> bool:
        """有本章原文（source）就跑散文模式；没有就沿用 JSON 模式，兼容旧复写包。"""

        source = block.get("source")
        if isinstance(source, str):
            return bool(source.strip())
        if isinstance(source, list):
            return any(str(item).strip() for item in source)
        return False

    def _prose_endpoint(self, client: Any) -> tuple[str, dict[str, str], str]:
        """从 pipeline 的 client 里取 (chat 端点, 请求头, 模型名)。

        散文模式绕开 JsonLLMClient.request_json_with_options —— 它会强制
        extract_json_object，纯正文必然解析失败且异常里不带原文。这里复用同一份
        配置（endpoint / key / model / proxy），只是不再要求 JSON。
        """

        base_url = str(getattr(client, "base_url", "") or "").rstrip("/")
        if not base_url:
            primary = getattr(client, "primary", None)
            base_url = str(getattr(primary, "base_url", "") or "").rstrip("/")
            client = primary or client
        if not base_url:
            raise RuntimeError("LLM client 没有 base_url，散文模式无法调用")
        endpoint = base_url + ("/chat/completions" if base_url.endswith("/v1")
                               else "/v1/chat/completions")
        headers = {"Content-Type": "application/json"}
        api_key = str(getattr(client, "api_key", "") or "")
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        model = str(getattr(client, "model", "") or
                    getattr(self.settings, "llm_model", "") or "")
        return endpoint, headers, model

    def _call_plain(self, *, system: str, user: str, max_tokens: int,
                    temperature: float) -> tuple[str, int, int, float, int]:
        """散文调用：直接 POST /chat/completions，不要 response_format，返回正文纯文本。

        返回形状与 LongformPipeline._call 的五元组对齐，调用点不需要分支处理。
        """

        client = getattr(self.pipeline, "llm", None)
        if client is None:
            raise RuntimeError("pipeline 没有可用的 LLM client，散文模式无法调用")
        endpoint, headers, model = self._prose_endpoint(client)
        if not model:
            raise RuntimeError("没有配置模型名（LLM_MODEL），散文模式无法调用")
        payload: dict[str, Any] = {
            "model": model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": temperature,
            "max_tokens": int(max_tokens),
        }
        if getattr(self.settings, "llm_disable_thinking", False):
            payload["chat_template_kwargs"] = {"enable_thinking": False}

        counter = getattr(self.pipeline, "counter", None)
        prompt_tokens = 0
        if counter is not None:
            try:
                prompt_tokens = counter.count(system) + counter.count(user)
            except Exception:  # noqa: BLE001 - 计数失败不影响生成
                prompt_tokens = 0
        timeout = float(getattr(self.settings, "llm_timeout_seconds", 900) or 900)
        http = getattr(client, "client", None)
        started = time.monotonic()
        if isinstance(http, httpx.Client):
            response = http.post(endpoint, headers=headers, json=payload, timeout=timeout)
        else:
            with httpx.Client(timeout=timeout) as temp:
                response = temp.post(endpoint, headers=headers, json=payload)
        response.raise_for_status()
        elapsed = time.monotonic() - started
        try:
            body = response.json()
            message = body["choices"][0]["message"]
            text = message.get("content") or ""
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise RuntimeError(f"散文响应解析失败：{exc}") from exc
        if not isinstance(text, str):
            text = ""
        if not text.strip():
            # 与 llm_client 同款兜底：有些模型把正文落在 reasoning_content
            reasoning = message.get("reasoning_content") or ""
            if isinstance(reasoning, str):
                text = reasoning.strip()
        if not text.strip():
            raise RuntimeError("模型没有返回正文（content 为空）")
        completion_tokens = 0
        if counter is not None:
            try:
                completion_tokens = counter.count(text)
            except Exception:  # noqa: BLE001
                completion_tokens = 0
        tps = completion_tokens / elapsed if elapsed > 0 else 0.0
        return text.strip(), prompt_tokens, completion_tokens, tps, int(elapsed * 1000)

    # ---------------------------------------------------------------- 单章
    def render_chapter(self, run_id: int, chapter: int) -> dict[str, Any]:
        """复写一章并落盘。返回 {chapter, path, chars, model, elapsed_ms, ok, short, ...}。"""

        chapter = int(chapter)
        pack = self.load_pack(run_id)
        if pack is None:
            return {
                "chapter": chapter, "path": "", "chars": 0, "model": "",
                "elapsed_ms": 0, "ok": False,
                "error": "还没有复写包（rewrite-pack.json），先生成复写包",
            }
        block = self._find_block(pack, chapter)
        if block is None:
            return {
                "chapter": chapter, "path": "", "chars": 0, "model": "",
                "elapsed_ms": 0, "ok": False,
                "error": f"复写包里没有第{chapter}章",
            }
        run = (self.repo.get_run(run_id) if self.repo is not None else None) or {}
        model_name = str(
            run.get("model") or pack.get("model")
            or getattr(self.settings, "llm_model", "") or ""
        )
        system = self._system_for(pack, block)
        user = str(block.get("prompt") or "")
        temperature = float(run.get("temperature") or 0.85)
        budget = self._headroom(run)

        prose = self._prose_mode(block, pack)
        started = time.monotonic()
        elapsed_ms = 0
        try:
            if prose:
                plain, _p_tokens, _c_tokens, _tps, elapsed_ms = self._call_plain(
                    system=system, user=user, max_tokens=budget, temperature=temperature,
                )
                raw = {"body": plain, "title": ""}
            else:
                raw, _p_tokens, _c_tokens, _tps, elapsed_ms = self.pipeline._call(
                    system=system, user=user, max_tokens=budget, temperature=temperature,
                )
        except Exception as exc:  # noqa: BLE001 - 单章失败不中断整轮
            elapsed = int((time.monotonic() - started) * 1000)
            logger.warning("rewrite_chapter_failed", extra={"run_id": run_id, "chapter": chapter})
            run_log.log_event(
                "error", f"复写第{chapter}章失败：{str(exc)[:200]}", run_id=run_id,
            )
            return {
                "chapter": chapter, "path": "", "chars": 0, "model": model_name,
                "elapsed_ms": elapsed, "ok": False, "error": str(exc)[:500],
            }

        body = _strip_heading(extract_body(raw), chapter)
        if not body:
            return {
                "chapter": chapter, "path": "", "chars": 0, "model": model_name,
                "elapsed_ms": elapsed_ms, "ok": False,
                "error": "模型没有返回正文（body/text 皆空）",
            }
        title = _pick_title(raw, str(block.get("title") or ""))
        chars = non_space_chars(body)
        target = int(block.get("wordBudget") or 0)
        short = bool(target) and chars < int(target * SHORT_RATIO)
        heading = f"# 第{chapter}章 {title}".rstrip()
        text_block = f"{heading}\n\n{body}\n"
        path = self.chapter_path(run_id, chapter)
        atomic_write_text(path, text_block)
        run_log.log_event(
            "info", f"复写第{chapter}章完成（{chars} 字{'，偏短' if short else ''}）",
            run_id=run_id, elapsed_ms=elapsed_ms,
        )
        return {
            "chapter": chapter,
            "title": title,
            "path": str(path),
            "chars": chars,
            "wordBudget": target,
            "short": short,
            "model": model_name,
            "elapsed_ms": elapsed_ms,
            "ok": True,
        }

    # ---------------------------------------------------------------- 逐章
    def render_all(self, run_id: int, chapters: list[int] | None) -> dict[str, Any]:
        """按章号顺序逐章复写；进度逐章落盘，失败不中断。"""

        pack = self.load_pack(run_id)
        available = [int(block.get("chapter") or 0) for block in (pack or {}).get("chapters") or []
                     if isinstance(block, dict)]
        available = sorted(number for number in available if number > 0)
        wanted = sorted({int(number) for number in chapters}) if chapters else list(available)
        total = len(wanted)
        progress_path = self.rewrite_dir(run_id) / "progress.json"
        state: dict[str, Any] = {
            "runId": run_id,
            "total": total,
            "requested": wanted,
            "done": [],
            "failures": [],
            "short": [],
            "startedAt": _now_iso(),
            "updatedAt": _now_iso(),
            "finished": False,
        }
        atomic_write_text(progress_path, json.dumps(state, ensure_ascii=False, indent=2))

        results: list[dict[str, Any]] = []
        failures: list[int] = []
        shorts: list[int] = []
        for number in wanted:
            result = self.render_chapter(run_id, number)
            results.append(result)
            if result.get("ok"):
                state["done"].append(number)
                if result.get("short"):
                    shorts.append(number)
            else:
                failures.append(number)
                state["failures"].append({
                    "chapter": number,
                    "error": str(result.get("error") or "")[:300],
                })
            state["short"] = shorts
            state["updatedAt"] = _now_iso()
            atomic_write_text(progress_path, json.dumps(state, ensure_ascii=False, indent=2))

        state["finished"] = True
        state["finishedAt"] = _now_iso()
        state["updatedAt"] = state["finishedAt"]
        atomic_write_text(progress_path, json.dumps(state, ensure_ascii=False, indent=2))
        return {
            "runId": run_id,
            "total": total,
            "rendered": len(state["done"]),
            "failures": failures,
            "shortChapters": shorts,
            "progressPath": str(progress_path),
            "chapters": results,
            "finished": True,
        }

    def progress(self, run_id: int) -> dict[str, Any]:
        """进度：优先读 progress.json，否则按磁盘上的章文件推算。"""

        path = self.rewrite_dir(run_id) / "progress.json"
        state: dict[str, Any] = {}
        if path.is_file():
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
                state = loaded if isinstance(loaded, dict) else {}
            except (OSError, json.JSONDecodeError):
                state = {}
        on_disk = self.rendered_chapters(run_id)
        if not state:
            state = {
                "runId": run_id,
                "total": len(on_disk),
                "requested": on_disk,
                "done": on_disk,
                "failures": [],
                "short": [],
                "finished": bool(on_disk),
            }
        state["renderedOnDisk"] = on_disk
        state["rendered"] = len(on_disk)
        return state

    # ---------------------------------------------------------------- 成书
    def rendered_chapters(self, run_id: int) -> list[int]:
        base = self.rewrite_dir(run_id)
        if not base.is_dir():
            return []
        numbers: list[int] = []
        for path in base.glob("第*章.md"):
            match = re.fullmatch(r"第(\d+)章\.md", path.name)
            if match:
                numbers.append(int(match.group(1)))
        return sorted(numbers)

    def _read_chapter(self, run_id: int, chapter: int) -> tuple[str, str]:
        """返回 (title, body)；首行是「# 第N章 标题」就抽出来当标题。"""

        path = self.chapter_path(run_id, chapter)
        text_block = path.read_text(encoding="utf-8") if path.is_file() else ""
        lines = text_block.split("\n")
        title = ""
        if lines:
            first = lines[0].strip().lstrip("#").strip()
            match = re.match(rf"^第\s*{chapter}\s*章\s*(.*)$", first)
            if match:
                title = match.group(1).strip()
                lines = lines[1:]
        return title, "\n".join(lines).strip()

    def assemble(self, run_id: int) -> dict[str, Any]:
        """把 rewrite/第*.md 按章号拼成 book.md / book.txt，并写 book.json。不调模型。"""

        pack = self.load_pack(run_id) or {}
        run = (self.repo.get_run(run_id) if self.repo is not None else None) or {}
        numbers = self.rendered_chapters(run_id)
        if not numbers:
            return {
                "runId": run_id, "chapters": 0, "chars": 0,
                "ok": False, "error": "还没有任何复写后的章节（rewrite/第NNNN章.md）",
            }
        book_title = (
            str(pack.get("bookTitle") or "").strip()
            or str(run.get("book_title") or "").strip()
            or f"run-{run_id}"
        )
        packed_titles = {
            int(block.get("chapter") or 0): str(block.get("title") or "")
            for block in self._blocks(pack)
        }
        md_parts: list[str] = [f"# {book_title}\n"]
        txt_parts: list[str] = [book_title]
        per_chapter: list[dict[str, Any]] = []
        short: list[int] = []
        total_chars = 0
        for number in numbers:
            title, body = self._read_chapter(run_id, number)
            title = title or packed_titles.get(number) or ""
            heading = f"## 第{number}章 {title}".rstrip()
            md_parts.append(f"{heading}\n\n{body}\n")
            txt_parts.append(f"{heading}\n\n{body}")
            chars = non_space_chars(body)
            total_chars += chars
            budget = 0
            block = self._find_block(pack, number) if pack else None
            if block:
                try:
                    budget = int(block.get("wordBudget") or 0)
                except (TypeError, ValueError):
                    budget = 0
            is_short = bool(budget) and chars < int(budget * SHORT_RATIO)
            if is_short:
                short.append(number)
            per_chapter.append({
                "chapter": number, "title": title, "chars": chars,
                "wordBudget": budget, "short": is_short,
            })

        base = self.base_dir(run_id)
        md_path = base / "book.md"
        txt_path = base / "book.txt"
        json_path = base / "book.json"
        atomic_write_text(md_path, "\n".join(md_parts).rstrip() + "\n")
        # 纯文本：章节之间空两行
        atomic_write_text(txt_path, "\n\n\n".join(txt_parts).rstrip() + "\n")
        stats = {
            "runId": run_id,
            "bookTitle": book_title,
            "chapters": len(numbers),
            "chars": total_chars,
            "avgCharsPerChapter": round(total_chars / len(numbers)) if numbers else 0,
            "shortChapters": short,
            "generatedAt": _now_iso(),
            "chapterNumbers": numbers,
            "perChapter": per_chapter,
            "files": {"md": str(md_path), "txt": str(txt_path)},
        }
        atomic_write_text(json_path, json.dumps(stats, ensure_ascii=False, indent=2))
        run_log.log_event(
            "info", f"成书装配完成：{len(numbers)} 章 / {total_chars} 字",
            run_id=run_id,
        )
        return {
            "runId": run_id,
            "ok": True,
            "bookTitle": book_title,
            "chapters": len(numbers),
            "chars": total_chars,
            "avgCharsPerChapter": stats["avgCharsPerChapter"],
            "shortChapters": short,
            "generatedAt": stats["generatedAt"],
            "md": str(md_path),
            "txt": str(txt_path),
            "json": str(json_path),
        }