"""长篇分析 · 大纲 / 细纲 / 外部生成 API 复写包。

产物（全部落在 data/converted/longform/run-{id}/ 下，原子写）：
    outline.json / outline.md          全书大纲（幕/卷 + 节奏 + 情节线 + 伏笔 + 逐章事件表）
    beats/第NNNN章.json / .md          逐章细纲（节拍表）
    beats.json                         全部细纲合集
    rewrite-pack.json                  交给外部生成 API 的复写包（全局指令 + 逐章 prompt）
    rewrite-pack.md                    人读版
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from sqlalchemy import text

from app.services.longform import schema as lf_schema


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# ------------------------------------------------------------------ 落盘

def save(converted_dir: str | Path, root: str, name: str, payload: Any) -> dict[str, Any]:
    """<converted_dir>/longform/<root>/<name>，临时文件 + 原子替换。"""

    base = Path(converted_dir) / "longform" / Path(root)
    base.mkdir(parents=True, exist_ok=True)
    target = base / name
    text_content = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False, indent=2)
    temporary = target.with_name(target.name + ".tmp")
    temporary.write_text(text_content, encoding="utf-8")
    temporary.replace(target)
    return {"path": str(target), "bytes": len(text_content.encode("utf-8"))}


def load(converted_dir: str | Path, root: str, name: str) -> dict[str, Any] | None:
    target = Path(converted_dir) / "longform" / Path(root) / name
    if not target.is_file():
        return None
    try:
        value = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


# ------------------------------------------------------------------ 拼装

def chapter_index(batches: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[int]]:
    """把各批次的 chapterSummaries 拼成连续的章节表，并列出缺失章节。"""

    by_chapter: dict[int, dict[str, Any]] = {}
    covered: set[int] = set()
    for batch in batches:
        if batch.get("status") != "completed" or not batch.get("result"):
            continue
        start = int(batch.get("chapter_start") or 0)
        end = int(batch.get("chapter_end") or 0)
        for chapter in range(start, end + 1):
            if chapter > 0:
                covered.add(chapter)
        for item in (batch["result"] or {}).get("chapterSummaries") or []:
            number = int(item.get("chapter") or 0)
            if number <= 0:
                continue
            if number not in by_chapter:
                record = dict(item)
                record["batchId"] = batch.get("batch_index")
                record["lineRange"] = [batch.get("start_line"), batch.get("end_line")]
                by_chapter[number] = record
                continue
            existing = by_chapter[number]
            seen = {beat.get("quote") or beat.get("title") for beat in existing.get("beats") or []}
            for beat in item.get("beats") or []:
                key = beat.get("quote") or beat.get("title")
                if not key or key in seen:
                    continue
                existing.setdefault("beats", []).append(beat)
                seen.add(key)
            existing["events"] = (existing.get("events") or []) + [
                event for event in (item.get("events") or []) if event not in (existing.get("events") or [])
            ]
    chapters = [by_chapter[number] for number in sorted(by_chapter)]
    missing = sorted(number for number in covered if number not in by_chapter)
    return chapters, missing


def chapter_digest(chapters: list[dict[str, Any]], *, max_chars: int = 6000) -> str:
    """给大纲层用的紧凑逐章事件表（不含 beats，省 token）。"""

    lines = [
        f"第{item.get('chapter')}章《{item.get('title') or ''}》[{item.get('function') or ''}] "
        f"人物：{'、'.join((item.get('persons') or [])[:5])}｜事件：{'；'.join((item.get('events') or [])[:4])}"
        for item in chapters
    ]
    return "\n".join(lines)[:max_chars]


def stage_context(chapters: list[dict[str, Any]], chapter: int, span: int = 2) -> str:
    picked = [
        f"第{item.get('chapter')}章：{'；'.join((item.get('events') or [])[:3])}"
        for item in chapters
        if 0 < abs(int(item.get("chapter") or 0) - chapter) <= span
    ]
    return "\n".join(picked) or "（无相邻章节材料）"


# ------------------------------------------------------------------ Markdown

def _report_brief(report: dict[str, Any] | None, *, limit: int = 1200) -> str:
    """L3 报告压成大纲层能读的短材料。"""

    report = report or {}
    parts = []
    for key, label in (("genre", "题材"), ("premise", "前提"), ("mainNarrative", "主要叙事"),
                       ("forming", "复写判断"), ("structure", "结构")):
        if report.get(key):
            parts.append(f"{label}：{str(report[key])[:200]}")
    roles = [f"{c.get('name')}（{c.get('role')}）" for c in (report.get("castRoles") or [])[:6]]
    if roles:
        parts.append("结构角色：" + "、".join(roles))
    fixes = [str(i.get("fix") or "") for i in (report.get("commonFixes") or [])[:4] if i.get("fix")]
    if fixes:
        parts.append("通用修法：" + "；".join(fixes)[:300])
    return "\n".join(parts)[:limit] or "（材料不足）"


def render_outline_md(outline: dict[str, Any], *, book_title: str, run: dict[str, Any]) -> str:
    lines = [f"# 《{book_title}》全书大纲\n"]
    lines.append(f"> run #{run.get('id')} · 覆盖率 {run.get('coverage')} · 模型 {run.get('model')} · "
                 f"提示词 {run.get('prompt_version')}\n")
    if outline.get("degraded"):
        lines.append("> 本大纲由逐章事件表兜底拼装，未经大纲层模型细化。\n")
    lines.append("## 一、一句话故事\n")
    lines.append(outline.get("logline") or "材料不足")
    lines.append("\n## 二、核心要素\n")
    for label, key in (("篇幅", "targetLength"), ("主角目标", "protagonistGoal"),
                       ("核心冲突", "centralConflict"), ("失败代价", "stakes"),
                       ("结局局面", "endState")):
        lines.append(f"- {label}：{outline.get(key) or '材料不足'}")
    lines.append("\n## 三、幕 / 卷结构\n")
    for part in outline.get("parts") or []:
        chapter_range = part.get("chapterRange") or [0, 0]
        lines.append(f"### 第{part.get('part')}幕 {part.get('name')}"
                     f"（第{chapter_range[0]}—{chapter_range[1]}章）\n")
        for label, key in (("概要", "summary"), ("核心冲突", "coreConflict"), ("本幕目标", "goal"),
                           ("阻碍", "obstacle"), ("转折", "turn"), ("高潮", "climax"),
                           ("结果", "outcome"), ("接下一幕", "hookToNext")):
            lines.append(f"- {label}：{part.get(key) or '材料不足'}")
        if part.get("beats"):
            lines.append("- 关键节拍：")
            lines.extend(f"  - {beat}" for beat in part["beats"])
        lines.append("")
    if outline.get("pacing"):
        lines.append("## 四、节奏与钩子\n")
        lines.append("| 章节 | 速度 | 原因 | 章末钩子类型 |\n|:--|:--|:--|:--|")
        for item in outline["pacing"]:
            chapter_range = item.get("chapterRange") or [0, 0]
            lines.append(f"| {chapter_range[0]}—{chapter_range[1]} | {item.get('speed') or ''} "
                         f"| {item.get('reason') or ''} | {item.get('hookType') or ''} |")
        lines.append("")
    if outline.get("plotLines"):
        lines.append("## 五、情节线\n")
        for item in outline["plotLines"]:
            lines.append(f"- **{item.get('name')}**（{item.get('type')}｜{item.get('chapters')}）："
                         f"{item.get('stages')}")
        lines.append("")
    if outline.get("foreshadowPlan"):
        lines.append("## 六、伏笔计划\n")
        lines.append("| 埋设 | 回收 | 效果 |\n|:--|:--|:--|")
        for item in outline["foreshadowPlan"]:
            lines.append(f"| {item.get('plant')} | {item.get('payoff')} | {item.get('effect')} |")
        lines.append("")
    if outline.get("chapterEvents"):
        lines.append("## 七、逐章事件表\n")
        lines.append("| 章 | 功能 | 事件 |\n|--:|:--|:--|")
        for item in outline["chapterEvents"]:
            lines.append(f"| {item.get('chapter')} | {item.get('function')} | {item.get('event')} |")
        lines.append("")
    if outline.get("notes"):
        lines.append("## 八、复写硬约束\n")
        lines.extend(f"- {item}" for item in outline["notes"])
    return "\n".join(lines) + "\n"


def render_beats_md(beats: dict[str, Any]) -> str:
    lines = [f"# 第{beats.get('chapter')}章《{beats.get('title') or ''}》细纲\n"]
    if beats.get("degraded"):
        lines.append("> 本章细纲由逐章档案直接改写，未经细纲层模型扩写。\n")
    for label, key in (("本章目标", "chapterGoal"), ("核心冲突", "conflict"), ("视角", "pov"),
                       ("时间", "time"), ("地点", "place"), ("目标字数", "wordBudget")):
        lines.append(f"- {label}：{beats.get(key) or '材料不足'}")
    lines.append(f"- 人物：{'、'.join(beats.get('persons') or []) or '材料不足'}")
    lines.append("\n## 节拍表\n")
    lines.append("| # | 目标 | 人物 | 地点 | 进入状态 | 动作 | 阻碍 | 转折 | 情绪 | 字数 | 原句锚点 |")
    lines.append("|--:|:--|:--|:--|:--|:--|:--|:--|:--|--:|:--|")
    for beat in beats.get("beats") or []:
        lines.append(
            f"| {beat.get('seq')} | {beat.get('goal')} | {'、'.join(beat.get('who') or [])} "
            f"| {beat.get('where')} | {beat.get('entryState')} | {beat.get('action')} "
            f"| {beat.get('obstacle')} | {beat.get('turn')} | {beat.get('emotion')} "
            f"| {beat.get('lineBudget')} | {beat.get('quoteAnchor')} |"
        )
    if beats.get("infoRevealed"):
        lines.append("\n## 释放的信息\n")
        lines.extend(f"{index}. {item}" for index, item in enumerate(beats["infoRevealed"], start=1))
    if beats.get("sceneList"):
        lines.append("\n## 场景清单\n")
        for item in beats["sceneList"]:
            lines.append(f"- {item.get('place')}（{'、'.join(item.get('persons') or [])}）：{item.get('function')}")
    lines.append(f"\n## 章末钩子\n\n{beats.get('hook') or '材料不足'}\n")
    lines.append(f"## 文风要求\n\n{beats.get('styleHint') or '材料不足'}\n")
    if beats.get("mustNotChange"):
        lines.append("## 不许改的硬事实\n")
        lines.extend(f"- {item}" for item in beats["mustNotChange"])
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------ 复写包

REWRITE_SYSTEM_TEMPLATE = """你是 WriterX 复写引擎。你的任务：按下方「第{chapter}章细纲」写出一章正文。

硬约束（违反即不合格）：
1. 人称与视角：{pov}。
2. 文风：{style_hint}。
3. 篇幅：约 {word_budget} 字，允许 ±15%。
4. 逐节拍推进，不得合并、跳过或调换节拍顺序；每个节拍写到它要求的动作、阻碍、转折与情绪落点。
5. 人物名、关系、时间、地点、世界规则不得改动：{forbidden}
6. 不得照抄原文句子；原句锚点只用来对齐语气，连续照抄不得超过 12 字。
7. 章末必须落到「{hook}」这一钩子。
8. 涉及成人段落时按原文的含蓄程度处理，不升级、不细化。"""


def build_rewrite_pack(*, book: dict[str, Any], run: dict[str, Any],
                       outline: dict[str, Any], beats_list: list[dict[str, Any]],
                       style: dict[str, Any]) -> dict[str, Any]:
    """按 prompts.current 的复写模板拼每章 system/prompt。

    模板占位符（v3）：{chapter} {pov} {style_hint} {word_budget} {word_floor} {forbidden} {hook}
    节拍里带 writeHere 的段落在 prompt 里标【展开】，并给出该段字数。
    """

    from app.prompts.longform import current as prompts

    template = getattr(prompts, "REWRITE_SYSTEM_TEMPLATE", "")
    features = (style or {}).get("features") or {}
    style_summary = "；".join(
        part for part in (
            features.get("overall"), features.get("sentence"), features.get("dialogue"),
            features.get("psychology"), features.get("rhythm"),
        ) if part
    ) or "（文风结论缺失，请先导出文风资产）"
    global_prompt = (
        f"你在复写《{book.get('title') or ''}》的同构新作。\n"
        f"一句话故事：{outline.get('logline') or ''}\n"
        f"核心冲突：{outline.get('centralConflict') or ''}\n"
        f"主角目标：{outline.get('protagonistGoal') or ''}\n"
        f"文风要求：{style_summary}\n"
        "规则：按章写，每章按细纲节拍推进；不得照抄原文长句；人物、关系、规则不得改动；"
        "每章结尾必须落到该章指定的钩子；标了【展开】的段落按细纲给的字数写足。"
    )
    blocks: list[dict[str, Any]] = []
    for beats in beats_list:
        chapter = int(beats.get("chapter") or 0)
        beat_lines = []
        for beat in beats.get("beats") or []:
            line = (
                f"{beat.get('seq')}. 【目标】{beat.get('goal') or '—'}"
                f"｜【人物】{'、'.join(beat.get('who') or []) or '—'}"
                f"｜【地点】{beat.get('where') or '—'}"
                f"｜【动作】{beat.get('action') or '—'}"
                f"｜【阻碍】{beat.get('obstacle') or '无'}"
                f"｜【转折】{beat.get('turn') or '无'}"
                f"｜【情绪】{beat.get('emotion') or '—'}"
                f"｜约 {beat.get('lineBudget') or '?'} 字"
                f"｜语气锚点：{beat.get('quoteAnchor') or '无'}"
            )
            if beat.get("writeHere"):
                line += f"\n   【展开】{beat.get('writeHere')}（本段务必写足 {beat.get('lineBudget') or 300} 字）"
            beat_lines.append(line)
        word_budget = int(beats.get("wordBudget") or 0) or 1600
        word_floor = max(800, int(word_budget * 0.85))
        prompt = (
            f"第{chapter}章《{beats.get('title') or ''}》\n"
            f"本章目标：{beats.get('chapterGoal') or ''}\n"
            f"核心冲突：{beats.get('conflict') or ''}\n"
            f"时间地点：{beats.get('time') or ''} / {beats.get('place') or ''}\n"
            f"人物：{'、'.join(beats.get('persons') or [])}\n"
            f"释放的信息：{'；'.join(beats.get('infoRevealed') or []) or '无'}\n"
            "节拍表：\n" + "\n".join(beat_lines) + "\n"
            f"章末钩子：{beats.get('hook') or ''}\n"
            f"目标字数：{word_budget}（下限 {word_floor}）"
        )
        system_prompt = template.format(
            chapter=chapter,
            pov=beats.get("pov") or "第三人称限知",
            style_hint=beats.get("styleHint") or style_summary,
            word_budget=word_budget,
            word_floor=word_floor,
            forbidden="；".join(beats.get("mustNotChange") or []) or "人名、关系、时间、规则",
            hook=beats.get("hook") or "",
        ) if template else global_prompt
        blocks.append({
            "chapter": chapter,
            "title": beats.get("title") or "",
            "system": system_prompt,
            "prompt": prompt,
            "wordBudget": word_budget,
            "beats": len(beats.get("beats") or []),
            # 标记为"散文模式"：复写器直接要正文，不套 JSON
            "source": "beats",
        })
    return {
        "schemaVersion": 1,
        "bookTitle": book.get("title") or "",
        "runId": run.get("id"),
        "generatedAt": _now_iso(),
        "model": run.get("model"),
        "promptVersion": run.get("prompt_version"),
        "targetApi": "任何 OpenAI 兼容的 /v1/chat/completions",
        "globalPrompt": global_prompt,
        "styleSummary": style_summary,
        "chapters": blocks,
        "usage": (
            "逐章调用：把每章 system 作为 system、prompt 作为 user，一次生成一章正文；"
            "生成后核对：节拍数、章末钩子、字数下限。"
        ),
    }


def render_rewrite_md(pack: dict[str, Any]) -> str:
    lines = [f"# 《{pack.get('bookTitle')}》复写包\n"]
    lines.append(f"> run #{pack.get('runId')} · 章节 {len(pack.get('chapters') or [])} · "
                 f"目标接口：{pack.get('targetApi')}\n")
    lines.append("## 全局指令（system）\n")
    lines.append("```text")
    lines.append(pack.get("globalPrompt") or "")
    lines.append("```\n")
    for block in pack.get("chapters") or []:
        lines.append(f"## 第{block['chapter']}章《{block.get('title') or ''}》"
                     f"（{block.get('beats')} 个节拍 / {block.get('wordBudget')} 字）\n")
        lines.append("**system**\n")
        lines.append("```text")
        lines.append(block.get("system") or "")
        lines.append("```\n")
        lines.append("**user**\n")
        lines.append("```text")
        lines.append(block.get("prompt") or "")
        lines.append("```\n")
    return "\n".join(lines)


# ------------------------------------------------------------------ 服务

class OutlineService:
    def __init__(self, *, repo: Any, pipeline: Any) -> None:
        from app.prompts import longform as prompts_pkg

        self.repo = repo
        self.pipeline = pipeline
        self.prompts = prompts_pkg.current
        self.converted_dir = pipeline.settings.data_converted_dir

    # ---------- helpers
    def _book(self, book_id: int) -> dict[str, Any]:
        with self.pipeline.engine.connect() as connection:
            row = connection.execute(
                text("select id, title, author, current_version, source_sha256 from books where id = :id"),
                {"id": book_id},
            ).mappings().first()
        return dict(row) if row else {}

    def _call(self, run: dict[str, Any], *, system: str, user: str, cap: int) -> dict[str, Any]:
        budget = self.pipeline._budget(run)
        prompt_tokens = self.pipeline.counter.count(system) + self.pipeline.counter.count(user)
        max_out = self.pipeline._max_out_for(budget, prompt_tokens, cap=cap)
        raw, _, _, _, _ = self.pipeline._call(
            system=system, user=user, max_tokens=max_out,
            temperature=float(run.get("temperature") or 0.25),
        )
        return raw

    def chapters(self, run_id: int) -> tuple[list[dict[str, Any]], list[int]]:
        batches = [b for b in self.repo.list_batches(run_id) if b.get("status") == "completed"]
        return chapter_index(batches)

    # ---------- 大纲
    def build_outline(self, run_id: int) -> dict[str, Any]:
        run = self.repo.get_run(run_id) or {}
        book = self._book(int(run.get("book_id") or 0))
        chapters, missing = self.chapters(run_id)
        if not chapters:
            raise ValueError(
                "这本书没有逐章档案。批次结果里没有 chapterSummaries（多为 v1 提示词跑出来的旧 run），"
                "用 v2 提示词重跑一次即可；已完成的批次会因提示词版本变化自动重算。"
            )
        stats = run.get("stats") or {}
        report = stats.get("l3") or {}
        total = int(stats.get("chapter_count") or len(chapters))
        outline: dict[str, Any] | None = None
        error = ""
        try:
            # 模板占位符：{total_chapters} {covered_chapters} {report_brief} {events}
            # （曾因只传了 body，缺 report_brief 直接 KeyError，大纲必然兜底）
            events = "\n".join(
                f"第{item.get('chapter')}章《{item.get('title') or ''}》[{item.get('function') or ''}]"
                f"｜人:{'、'.join((item.get('persons') or [])[:5])}"
                f"｜事:{'；'.join((item.get('events') or [])[:4])}"
                for item in chapters
            )
            raw = self._call(
                run,
                system=self.prompts.OUTLINE_SYSTEM,
                user=self.prompts.OUTLINE_USER_TEMPLATE.format(
                    total_chapters=total, covered_chapters=len(chapters),
                    report_brief=_report_brief(report),
                    events=events[: int(self.pipeline._budget(run).get("max_prompt") or 6000) * 3],
                ),
                cap=5000,
            )
            candidate = lf_schema.normalize_outline(raw, total_chapters=total)
            outline = candidate if candidate.get("parts") else None
        except Exception as exc:  # noqa: BLE001
            error = str(exc)[:400]
        if outline is None:
            outline = lf_schema.assemble_outline_fallback(
                chapters, report=report, total_chapters=total)
            if error:
                outline["error"] = error
        outline["chapterEvents"] = [
            {"chapter": int(item.get("chapter") or 0),
             "function": item.get("function") or "",
             "event": "；".join((item.get("events") or [])[:3])}
            for item in chapters
        ]
        data = {
            "schemaVersion": 1,
            "bookTitle": book.get("title") or "",
            "runId": run_id,
            "sourceHash": run.get("source_hash"),
            "model": run.get("model"),
            "promptVersion": run.get("prompt_version"),
            "generatedAt": _now_iso(),
            "coverage": {"totalChapters": total, "chaptersWithProfile": len(chapters),
                         "missingChapters": missing},
            "outline": outline,
        }
        saved = save(self.converted_dir, f"run-{run_id}", "outline.json", data)
        save(self.converted_dir, f"run-{run_id}", "outline.md",
             render_outline_md(outline, book_title=book.get("title") or "", run=run))
        data["path"] = saved["path"]
        return data

    # ---------- 细纲（逐章）
    def build_beats(self, run_id: int, *, chapters_filter: list[int] | None = None) -> dict[str, Any]:
        run = self.repo.get_run(run_id) or {}
        book = self._book(int(run.get("book_id") or 0))
        chapters, _ = self.chapters(run_id)
        if not chapters:
            raise ValueError("这本书没有逐章档案；用 v2 提示词重跑批次后再生成细纲。")
        outline_payload = load(self.converted_dir, f"run-{run_id}", "outline.json") or {}
        outline = outline_payload.get("outline") or {}
        report = (run.get("stats") or {}).get("l3") or {}
        style_hint = "；".join(
            str(item.get("finding") or "") for item in (report.get("style") or [])[:3]
        )[:200]
        results: list[dict[str, Any]] = []
        for chapter in chapters:
            number = int(chapter.get("chapter") or 0)
            if chapters_filter and number not in chapters_filter:
                continue
            outline_brief = "\n".join(
                f"第{item.get('chapter')}章[{item.get('function')}]{item.get('event')}"
                for item in (outline.get("chapterEvents") or [])
                if 0 < abs(int(item.get("chapter") or 0) - number) <= 2
            )
            profile = dict(chapter)
            profile.pop("batchId", None)
            degraded = False
            try:
                raw = self._call(
                    run,
                    system=self.prompts.BEATS_SYSTEM,
                    user=self.prompts.BEATS_USER_TEMPLATE.format(
                        chapter=number,
                        title=chapter.get("title") or "",
                        chapter_profile=json.dumps(profile, ensure_ascii=False)[:5000],
                        stage_context=(stage_context(chapters, number) + "\n" + outline_brief)[:1600],
                    ),
                    cap=2600,
                )
                beats = lf_schema.normalize_beats(raw, chapter=chapter)
                if not beats.get("beats"):
                    raise ValueError("模型没有返回节拍表")
            except Exception as exc:  # noqa: BLE001 - 单章失败走兜底
                beats = lf_schema.beats_from_chapter(chapter)
                beats["error"] = str(exc)[:200]
                degraded = True
            if not beats.get("styleHint"):
                beats["styleHint"] = style_hint
            save(self.converted_dir, f"run-{run_id}/beats", f"第{number:04d}章.md",
                 render_beats_md(beats))
            saved = save(self.converted_dir, f"run-{run_id}/beats", f"第{number:04d}章.json",
                         {"schemaVersion": 1, "runId": run_id, "beats": beats})
            results.append({"chapter": number, "beats": beats, "path": saved["path"],
                            "degraded": degraded})
        bundle = {
            "schemaVersion": 1,
            "bookTitle": book.get("title") or "",
            "runId": run_id,
            "sourceHash": run.get("source_hash"),
            "model": run.get("model"),
            "promptVersion": run.get("prompt_version"),
            "generatedAt": _now_iso(),
            "chapterCount": len(results),
            "chapters": [item["beats"] for item in results],
        }
        saved = save(self.converted_dir, f"run-{run_id}", "beats.json", bundle)
        return {
            "runId": run_id,
            "chapterCount": len(results),
            "degradedChapters": [item["chapter"] for item in results if item["degraded"]],
            "files": [{"chapter": item["chapter"], "path": item["path"]} for item in results],
            "path": saved["path"],
        }

    # ---------- 复写包
    def build_rewrite_pack(self, run_id: int) -> dict[str, Any]:
        run = self.repo.get_run(run_id) or {}
        book = self._book(int(run.get("book_id") or 0))
        export_meta = (run.get("stats") or {}).get("export") or {}
        style_path = Path(export_meta.get("zip") or "").parent / "style-analysis.json"
        style: dict[str, Any] = {}
        if style_path.is_file():
            try:
                style = json.loads(style_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                style = {}
        outline_payload = load(self.converted_dir, f"run-{run_id}", "outline.json")
        beats_payload = load(self.converted_dir, f"run-{run_id}", "beats.json")
        if not outline_payload:
            outline_payload = self.build_outline(run_id)
        if not beats_payload:
            self.build_beats(run_id)
            beats_payload = load(self.converted_dir, f"run-{run_id}", "beats.json")
        pack = build_rewrite_pack(
            book=book, run=run,
            outline=(outline_payload or {}).get("outline") or {},
            beats_list=(beats_payload or {}).get("chapters") or [],
            style=style,
        )
        save(self.converted_dir, f"run-{run_id}", "rewrite-pack.json", pack)
        save(self.converted_dir, f"run-{run_id}", "rewrite-pack.md", render_rewrite_md(pack))
        return pack

    # ---------- 状态
    def status(self, run_id: int) -> dict[str, Any]:
        chapters, missing = self.chapters(run_id)
        outline = load(self.converted_dir, f"run-{run_id}", "outline.json")
        beats = load(self.converted_dir, f"run-{run_id}", "beats.json")
        pack = load(self.converted_dir, f"run-{run_id}", "rewrite-pack.json")
        beats_dir = Path(self.converted_dir) / "longform" / f"run-{run_id}" / "beats"
        files = sorted(path.name for path in beats_dir.glob("*.json")) if beats_dir.is_dir() else []
        return {
            "runId": run_id,
            "chaptersWithProfile": len(chapters),
            "missingChapters": missing,
            "outline": {
                "exists": outline is not None,
                "parts": len(((outline or {}).get("outline") or {}).get("parts") or []),
                "degraded": bool(((outline or {}).get("outline") or {}).get("degraded")),
                "generatedAt": (outline or {}).get("generatedAt"),
            },
            "beats": {
                "exists": beats is not None,
                "files": len(files),
                "chapters": len((beats or {}).get("chapters") or []),
            },
            "rewritePack": {
                "exists": pack is not None,
                "chapters": len((pack or {}).get("chapters") or []),
                "generatedAt": (pack or {}).get("generatedAt"),
            },
        }