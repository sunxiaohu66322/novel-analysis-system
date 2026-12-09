from __future__ import annotations

import logging
from typing import Any

from app.clients.llm_client import JsonLLMClient, LLMRequestOptions
from app.config import Settings
from app.db import distillation_repo as repo
from app.services import run_log
from app.services.style_fingerprint import build_fingerprint, fingerprint_notes
from app.utils.text import bounded_sample

logger = logging.getLogger(__name__)

PROMPT_VERSION = "distill-v1"

"""Whole-book distillation ("小说蒸馏").

Hierarchy (map -> reduce), the shape used by BookNLP-style pipelines and by
long-document summarisation work such as BooookScore:

    chapter text  ->  chapter profile      (one LLM call per chapter)
    chapter profiles -> characters/relations (one call)
    profiles + fingerprint -> book structure, techniques, recipe (one call)
    everything -> Markdown report

Each stage is persisted, so a failed run can be re-driven from the last saved
stage without re-billing the finished chapters.
"""

CHAPTER_SYSTEM = """你是中文网络小说资深编辑与写作教练，任务是"拆书"：把一章正文拆成可供写作者直接借用的结构化档案。
只输出一个 JSON 对象，不要解释，不要代码块，不要任何 JSON 之外的字。
字段必须齐全；没有的内容用空字符串或空数组，不要编造原文里不存在的情节。"""

CHARACTER_SYSTEM = """你是中文小说的人物编辑，任务是从各章档案中整理出全书人物卡片与人物关系。
只输出一个 JSON 对象，不要解释，不要代码块。
人物只能来自给定材料，不要新增；证据字段引用章号，不要编造原文。"""

SYNTHESIS_SYSTEM = """你是中文网络小说的结构编辑与写作教练。任务是把全书章级档案与统计数据汇总成"可复用的写作配方"。
只输出一个 JSON 对象，不要解释，不要代码块。
判断必须能被材料支持；无法判断就写"材料不足"。不要写空话套话。"""


def _clip(text: str, settings: Settings) -> str:
    limit = int(getattr(settings, "distill_max_input_chars", 8000) or 8000)
    if len(text) <= limit:
        return text
    return bounded_sample(
        text,
        head_chars=limit // 3,
        middle_chars=limit // 3,
        tail_chars=limit - (limit // 3) * 2,
        max_chars=limit,
    )


def _as_list(value: Any, limit: int = 12) -> list[Any]:
    if isinstance(value, str):
        value = [value] if value.strip() else []
    if not isinstance(value, list):
        return []
    out = [item for item in value if item not in (None, "", [], {})]
    return out[:limit]


def _as_str(value: Any, limit: int = 400) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        value = "；".join(str(item) for item in value if item)
    return str(value).strip()[:limit]


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def sample_profiles(profiles: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    """Keep the reduce stage inside the model context.

    A 100+ chapter book would otherwise feed every chapter summary into the
    character and synthesis calls. When the book is longer than `limit`, take
    an even stride so beginning / middle / end all stay represented; the full
    per-chapter profiles remain stored for retrieval.
    """

    if len(profiles) <= limit:
        return profiles
    stride = len(profiles) / float(limit)
    picked = [profiles[int(index * stride)] for index in range(limit)]
    # always keep the last chapter: the payoff usually lives there
    if picked[-1] is not profiles[-1]:
        picked[-1] = profiles[-1]
    return picked


def _normalize_chapter_profile(raw: dict[str, Any], chapter: dict[str, Any]) -> dict[str, Any]:
    techniques: list[dict[str, str]] = []
    for item in _as_list(raw.get("techniques"), 8):
        if isinstance(item, dict):
            techniques.append({
                "name": _as_str(item.get("name"), 40),
                "evidence": _as_str(item.get("evidence"), 160),
                "effect": _as_str(item.get("effect") or item.get("why"), 120),
            })
        elif isinstance(item, str):
            techniques.append({"name": _as_str(item, 40), "evidence": "", "effect": ""})
    curve = [_as_int(v, 0) for v in _as_list(raw.get("emotion_curve"), 6)]
    return {
        "chapter_index": _as_int(chapter.get("chapter_index")),
        "title": _as_str(chapter.get("title"), 120),
        "chars": _as_int(chapter.get("char_count")),
        "summary": _as_str(raw.get("summary"), 600),
        "function": _as_str(raw.get("function"), 40),
        "conflict": _as_str(raw.get("conflict"), 200),
        "hook": _as_str(raw.get("hook"), 200),
        "pov": _as_str(raw.get("pov"), 40),
        "emotion_curve": curve,
        "characters": [_as_str(name, 40) for name in _as_list(raw.get("characters"), 15)],
        "techniques": techniques,
        "golden_lines": [_as_str(line, 200) for line in _as_list(raw.get("golden_lines"), 5)],
    }


class BookDistiller:
    def __init__(
        self,
        *,
        engine: Any,
        llm_client: JsonLLMClient,
        settings: Settings,
    ) -> None:
        self.engine = engine
        self.llm = llm_client
        self.settings = settings

    # ------------------------------------------------------------------ LLM

    def _call(self, *, system: str, user: str, max_tokens: int) -> dict[str, Any]:
        options = LLMRequestOptions(
            model=None,
            temperature=0.3,
            max_tokens=max_tokens,
            reasoning_effort=None,
            timeout_seconds=float(self.settings.llm_timeout_seconds),
            max_retries=1,
            json_response_format=True,
        )
        return self.llm.request_json_with_options(
            system_prompt=system, user_prompt=user, options=options,
        )

    # --------------------------------------------------------------- stages

    def _profile_chapter(self, chapter: dict[str, Any]) -> dict[str, Any]:
        text = _clip(str(chapter.get("raw_text") or ""), self.settings)
        user = (
            f"第 {chapter.get('chapter_index')} 章《{chapter.get('title')}》，"
            f"正文 {chapter.get('char_count')} 字。\n\n"
            "请输出如下 JSON 结构：\n"
            '{"summary": "本章事件摘要，150字内",\n'
            ' "function": "开篇/推进/转折/高潮/收束/铺垫/过渡 之一",\n'
            ' "conflict": "本章核心冲突一句话",\n'
            ' "hook": "章末钩子或留下的悬念；没有就空字符串",\n'
            ' "pov": "第一人称/第三人称限知/第三人称全知/混合",\n'
            ' "emotion_curve": [开头强度, 中段强度, 结尾强度]，0-10 整数三个,\n'
            ' "characters": ["本章出场且有戏的人物"],\n'
            ' "techniques": [{"name": "技法名（不超过8字，如 以行动代替说明 / 感官逆序 / 冷开场)", "evidence": "原文短句，20字内", "effect": "这个技法在本章起什么作用，30字内"}],\n'
            ' "golden_lines": ["本章最值得借用的句子或句法，最多3条，各30字内"]}\n\n'
            f"正文：\n{text}"
        )
        return self._call(system=CHAPTER_SYSTEM, user=user, max_tokens=1400)

    def _build_characters(self, profiles: list[dict[str, Any],]) -> dict[str, Any]:
        roster: dict[str, int] = {}
        for profile in profiles:
            for name in profile.get("characters", []):
                roster[name] = roster.get(name, 0) + 1
        ranked = sorted(roster.items(), key=lambda item: -item[1])[:20]
        evidence = "\n".join(
            f"第{p['chapter_index']}章《{p['title']}》：{p['summary'][:180]}"
            f"｜冲突：{p['conflict'][:60]}｜出场：{'、'.join(p.get('characters', [])[:8])}"
            for p in profiles
        )
        user = (
            f"全书章节数：{len(profiles)}\n"
            f"人物出场频次（章数）：{', '.join(f'{name}×{count}' for name, count in ranked)}\n\n"
            "输出要精简：人物最多 10 个，关系最多 15 条，每个字段一行短句。\n"
            "请输出如下 JSON：\n"
            '{"characters": [{"name": "姓名", "aliases": ["别名/称谓"], '
            '"role": "主角/对手/助力者/导师/受害者/旁观者", '
            '"goal": "他要什么，20字内", "arc": "全书弧线：从X到Y，40字内", '
            '"voice": "说话方式与口头禅，30字内", "first_chapter": 1, "key_chapters": [1,3]}],\n'
            ' "relations": [{"source": "甲", "target": "乙", "type": "父子/敌对/利用/救赎", '
            '"tension": "关系张力一句话", "turning_chapter": 3}]}\n\n'
            f"各章档案：\n{evidence}"
        )
        return self._call(system=CHARACTER_SYSTEM, user=user, max_tokens=3000)

    def _synthesise(
        self,
        profiles: list[dict[str, Any]],
        fingerprint: dict[str, Any],
        characters: dict[str, Any],
        notes: list[str],
    ) -> dict[str, Any]:
        chapter_table = "\n".join(
            f"第{p['chapter_index']}章 {p['chars']}字 功能={p['function']} "
            f"冲突={p['conflict'][:40]} 钩子={p['hook'][:30]}"
            for p in profiles
        )
        technique_names: dict[str, int] = {}
        for profile in profiles:
            for item in profile.get("techniques", []):
                name = item.get("name") or ""
                if name:
                    technique_names[name] = technique_names.get(name, 0) + 1
        techniques_line = "、".join(
            f"{name}×{count}" for name, count in sorted(technique_names.items(), key=lambda kv: -kv[1])[:20]
        ) or "（章级未提取到）"
        names = "、".join(c.get("name", "") for c in characters.get("characters", [])[:12])

        user = (
            "全书统计指纹：\n"
            f"{chr(10).join(notes)}\n\n"
            f"章节结构表：\n{chapter_table}\n\n"
            f"章级技法频次：{techniques_line}\n"
            f"主要人物：{names}\n\n"
            "请输出如下 JSON：\n"
            '{"genre": "题材与子类型", "premise": "一句话前提", "theme": "主题与母题",\n'
            ' "structure": "整体结构判断（如 三幕/双线/环形/递进式揭秘），60字内",\n'
            ' "pacing": "节奏判断：哪里快、哪里慢、为什么",\n'
            ' "narrative_devices": ["叙事手法，如 冷开场、倒叙、双视角"],\n'
            ' "motifs": ["反复出现的意象/物件/母题"],\n'
            ' "strengths": ["这本书真正做得好的地方，带证据"],\n'
            ' "weaknesses": ["明显短板，带证据；没有就写材料不足"],\n'
            ' "techniques": [{"name": "技法名", "how": "怎么用，40字内", "example_chapter": 1, '
            '"reusable": "写作者怎么迁移到自己作品，40字内"}],\n'
            ' "recipe": {"voice_rules": ["句式与叙述规则，可直接照做"], '
            '"scene_template": ["场景搭建步骤"], "dialogue_rules": ["对话写法"], '
            '"hook_rules": ["章末钩子写法"], "taboo": ["写这类文时最容易犯的错"]},\n'
            ' "imitation_prompt": "一段可直接粘贴给AI的模仿指令，150字内，包含人称、句长、对话比、节奏与禁忌"}\n'
        )
        return self._call(system=SYNTHESIS_SYSTEM, user=user, max_tokens=2600)

    # ------------------------------------------------------------------ run

    def run(self, *, book_id: int, version: int, run_id: int) -> None:
        run_log.set_context(book_id=book_id, stage="distill")
        try:
            repo.mark_running_target(self.engine, run_id)
            chapters = repo.list_chapters(self.engine, book_id)
            if not chapters:
                raise ValueError("这本书还没有章节文本，先完成索引再蒸馏")

            run_log.log_event("info", f"全书蒸馏开始：{len(chapters)} 章", run_id=run_id)

            repo.set_progress(self.engine, run_id, stage="fingerprint", current=0,
                              total=len(chapters) + 2)
            book = repo.get_book(self.engine, book_id) or {}
            fingerprint = build_fingerprint(
                chapters, selected_scenes=_as_int(book.get("selected_scenes")),
            )
            notes = fingerprint_notes(fingerprint)
            repo.save_partial(self.engine, run_id, fingerprint={
                "metrics": fingerprint, "notes": notes,
            })

            profiles: list[dict[str, Any]] = []
            previous = repo.get_run(self.engine, run_id) or {}
            saved = previous.get("chapter_profiles") or []
            if isinstance(saved, list) and len(saved) == len(chapters):
                profiles = [p for p in saved if isinstance(p, dict)]
                logger.info("book_distillation_resume_chapters", extra={
                    "book_id": book_id, "chapters": len(profiles),
                })
            for index, chapter in enumerate(chapters, start=len(profiles) + 1):
                if len(profiles) >= len(chapters):
                    break
                repo.set_progress(self.engine, run_id, stage=f"chapter:{index}",
                                  current=index - 1, total=len(chapters) + 2)
                raw = self._profile_chapter(chapter)
                profile = _normalize_chapter_profile(raw, chapter)
                profiles.append(profile)
                repo.save_partial(self.engine, run_id, chapter_profiles=profiles)
                run_log.log_event(
                    "info",
                    f"章级档案 {len(profiles)}/{len(chapters)} · 第{profile.get('chapter_index')}章",
                    chapter_index=profile.get("chapter_index"),
                )

            run_log.log_event("info", "开始整理人物与关系")
            repo.set_progress(self.engine, run_id, stage="characters",
                              current=len(chapters), total=len(chapters) + 2)
            characters: list[dict[str, Any]] = []
            relations: list[dict[str, Any]] = []
            aggregate_notes: list[str] = []
            try:
                characters_raw = self._build_characters(
                    sample_profiles(profiles, 40)
                )
            except Exception as exc:  # noqa: BLE001 - keep the chapter work
                logger.warning("book_distillation_characters_failed", extra={
                    "book_id": book_id, "error": str(exc)[:200],
                })
                characters_raw = {}
                aggregate_notes.append(f"人物与关系一层的模型调用失败：{str(exc)[:120]}")
            for item in _as_list(characters_raw.get("characters"), 20):
                if not isinstance(item, dict):
                    continue
                characters.append({
                    "name": _as_str(item.get("name"), 40),
                    "aliases": [_as_str(v, 20) for v in _as_list(item.get("aliases"), 6)],
                    "role": _as_str(item.get("role"), 30),
                    "goal": _as_str(item.get("goal"), 80),
                    "arc": _as_str(item.get("arc"), 160),
                    "voice": _as_str(item.get("voice"), 120),
                    "first_chapter": _as_int(item.get("first_chapter")),
                    "key_chapters": [_as_int(v) for v in _as_list(item.get("key_chapters"), 10)],
                })
            relations = []
            for item in _as_list(characters_raw.get("relations"), 30):
                if not isinstance(item, dict):
                    continue
                relations.append({
                    "source": _as_str(item.get("source"), 40),
                    "target": _as_str(item.get("target"), 40),
                    "type": _as_str(item.get("type"), 40),
                    "tension": _as_str(item.get("tension"), 160),
                    "turning_chapter": _as_int(item.get("turning_chapter")),
                })
            repo.save_partial(self.engine, run_id,
                              characters=characters, relations=relations)

            run_log.log_event("info", "开始全书综合")
            repo.set_progress(self.engine, run_id, stage="synthesis",
                              current=len(chapters) + 1, total=len(chapters) + 2)
            try:
                synthesis = self._synthesise(
                    sample_profiles(profiles, 40), fingerprint,
                    {"characters": characters, "relations": relations}, notes,
                )
            except Exception as exc:  # noqa: BLE001 - salvage a partial report
                logger.warning("book_distillation_synthesis_failed", extra={
                    "book_id": book_id, "error": str(exc)[:200],
                })
                synthesis = {}
                aggregate_notes.append(f"全书综合一层的模型调用失败：{str(exc)[:120]}")
            structure = {
                "genre": _as_str(synthesis.get("genre"), 60),
                "premise": _as_str(synthesis.get("premise"), 200),
                "theme": _as_str(synthesis.get("theme"), 200),
                "structure": _as_str(synthesis.get("structure"), 200),
                "pacing": _as_str(synthesis.get("pacing"), 300),
                "narrative_devices": [_as_str(v, 40) for v in _as_list(synthesis.get("narrative_devices"), 10)],
                "motifs": [_as_str(v, 40) for v in _as_list(synthesis.get("motifs"), 10)],
                "strengths": [_as_str(v, 200) for v in _as_list(synthesis.get("strengths"), 6)],
                "weaknesses": [_as_str(v, 200) for v in _as_list(synthesis.get("weaknesses"), 6)],
            }
            techniques = []
            for item in _as_list(synthesis.get("techniques"), 20):
                if not isinstance(item, dict):
                    continue
                techniques.append({
                    "name": _as_str(item.get("name"), 40),
                    "how": _as_str(item.get("how"), 160),
                    "example_chapter": _as_int(item.get("example_chapter")),
                    "reusable": _as_str(item.get("reusable"), 160),
                })
            raw_recipe = synthesis.get("recipe") or {}
            recipe = {
                "voice_rules": [_as_str(v, 120) for v in _as_list(raw_recipe.get("voice_rules"), 10)],
                "scene_template": [_as_str(v, 120) for v in _as_list(raw_recipe.get("scene_template"), 10)],
                "dialogue_rules": [_as_str(v, 120) for v in _as_list(raw_recipe.get("dialogue_rules"), 10)],
                "hook_rules": [_as_str(v, 120) for v in _as_list(raw_recipe.get("hook_rules"), 10)],
                "taboo": [_as_str(v, 120) for v in _as_list(raw_recipe.get("taboo"), 10)],
                "imitation_prompt": _as_str(synthesis.get("imitation_prompt"), 600),
            }
            repo.save_partial(self.engine, run_id, structure=structure,
                              techniques=techniques, recipe=recipe)

            if aggregate_notes:
                structure["notes"] = aggregate_notes
            report = render_report(
                book=book, version=version,
                fingerprint=fingerprint, notes=notes,
                profiles=profiles, characters=characters, relations=relations,
                structure=structure, techniques=techniques, recipe=recipe,
                model=self.llm.model,
            )
            repo.save_partial(self.engine, run_id, report_md=report)
            repo.set_progress(self.engine, run_id, stage="done",
                              current=len(chapters) + 2, total=len(chapters) + 2)
            run_log.log_event("info", "全书蒸馏完成")
            repo.finish_run(self.engine, run_id, status="ready")
            logger.info("book_distillation_ready", extra={
                "book_id": book_id, "version": version, "chapters": len(chapters),
            })
        except Exception as exc:  # noqa: BLE001 - the run row must record the failure
            logger.exception("book_distillation_failed", extra={"book_id": book_id})
            repo.finish_run(self.engine, run_id, status="failed", error=str(exc)[:800])


# ---------------------------------------------------------------- reporting

def _bullets(items: Any, empty: str = "材料不足") -> str:
    if not isinstance(items, list) or not items:
        return f"- {empty}\n"
    return "".join(f"- {item}\n" for item in items)


def render_report(
    *,
    book: dict[str, Any],
    version: int,
    fingerprint: dict[str, Any],
    notes: list[str],
    profiles: list[dict[str, Any]],
    characters: list[dict[str, Any]],
    relations: list[dict[str, Any]],
    structure: dict[str, Any],
    techniques: list[dict[str, Any]],
    recipe: dict[str, Any],
    model: str,
) -> str:
    book_info = fingerprint.get("book", {})
    sentence = fingerprint.get("sentence", {})
    dialogue = fingerprint.get("dialogue", {})
    paragraph = fingerprint.get("paragraph", {})
    lexical = fingerprint.get("lexical", {})
    punctuation = fingerprint.get("punctuation_per_1000", {})

    lines: list[str] = []
    lines.append(f"# 《{book.get('title') or ''}》全书蒸馏报告\n")
    lines.append(
        f"> 版本 v{version} · 模型 {model} · 章节 {book_info.get('chapters')} · "
        f"字数 {book_info.get('chars')} · 入选场景 {book_info.get('selected_scenes')}\n"
    )

    lines.append("\n## 一、这本书是什么\n")
    lines.append(f"- **题材**：{structure.get('genre') or '材料不足'}")
    lines.append(f"- **前提**：{structure.get('premise') or '材料不足'}")
    lines.append(f"- **主题**：{structure.get('theme') or '材料不足'}")
    lines.append(f"- **结构**：{structure.get('structure') or '材料不足'}")
    lines.append(f"- **节奏**：{structure.get('pacing') or '材料不足'}")
    lines.append(f"- **叙事手法**：{'、'.join(structure.get('narrative_devices') or []) or '材料不足'}")
    lines.append(f"- **核心意象**：{'、'.join(structure.get('motifs') or []) or '材料不足'}\n")

    lines.append("\n## 二、文风指纹（数字是从正文算出来的，不是模型说的）\n")
    lines.append("| 指标 | 数值 |\n|:--|--:|")
    lines.append(f"| 平均句长 | {sentence.get('avg_len')} 字 |")
    lines.append(f"| 句中位数 | {sentence.get('median_len')} 字 |")
    lines.append(f"| 最长句 | {sentence.get('max_len')} 字 |")
    lines.append(f"| 对话占比 | {float(dialogue.get('ratio') or 0):.1%} |")
    lines.append(f"| 对话轮次 | {dialogue.get('turns')} |")
    lines.append(f"| 平均段长 | {paragraph.get('avg_len')} 字 |")
    lines.append(f"| 段落数 | {paragraph.get('count')} |")
    lines.append(f"| 汉字种类 | {lexical.get('unique_cjk')} |")
    lines.append(f"| 用字丰富度 | {float(lexical.get('richness') or 0):.3f} |")
    lines.append(f"| 逗号/千字 | {punctuation.get('comma')} |")
    lines.append(f"| 句号/千字 | {punctuation.get('period')} |")
    lines.append(f"| 感叹/千字 | {punctuation.get('exclaim')} |")
    lines.append(f"| 破折号/千字 | {punctuation.get('dash')} |")
    lines.append(f"| 省略号/千字 | {punctuation.get('ellipsis')} |")
    lines.append("\n**判读**\n")
    lines.append(_bullets(notes))
    distribution = sentence.get("distribution") or {}
    if distribution:
        lines.append("\n**句长分布**\n")
        lines.append("| 区间 | 句数 |\n|:--|--:|")
        for label, count in distribution.items():
            lines.append(f"| {label} | {count} |")

    lines.append("\n## 三、章节结构曲线\n")
    lines.append("| 章 | 标题 | 字数 | 功能 | 冲突 | 章末钩子 |\n|--:|:--|--:|:--|:--|:--|")
    for profile in profiles:
        lines.append(
            f"| {profile.get('chapter_index')} | {profile.get('title')} | {profile.get('chars')} "
            f"| {profile.get('function')} | {profile.get('conflict')} | {profile.get('hook')} |"
        )

    lines.append("\n## 四、人物\n")
    if characters:
        lines.append("| 人物 | 角色 | 目标 | 弧线 | 说话方式 |\n|:--|:--|:--|:--|:--|")
        for card in characters:
            lines.append(
                f"| {card.get('name')} | {card.get('role')} | {card.get('goal')} "
                f"| {card.get('arc')} | {card.get('voice')} |"
            )
    else:
        lines.append("材料不足")
    if relations:
        lines.append("\n**关系网**\n")
        lines.append("| 甲 | 乙 | 类型 | 张力 | 转折章 |\n|:--|:--|:--|:--|--:|")
        for relation in relations:
            lines.append(
                f"| {relation.get('source')} | {relation.get('target')} | {relation.get('type')} "
                f"| {relation.get('tension')} | {relation.get('turning_chapter')} |"
            )

    lines.append("\n## 五、可复用技法\n")
    if techniques:
        for index, item in enumerate(techniques, start=1):
            lines.append(
                f"{index}. **{item.get('name')}** — {item.get('how')}"
                f"（示例：第 {item.get('example_chapter')} 章）\n"
                f"   - 怎么迁移：{item.get('reusable')}"
            )
    else:
        lines.append("材料不足")

    lines.append("\n## 六、写作配方\n")
    lines.append("**句式与叙述**\n")
    lines.append(_bullets(recipe.get("voice_rules")))
    lines.append("\n**场景搭建**\n")
    lines.append(_bullets(recipe.get("scene_template")))
    lines.append("\n**对话**\n")
    lines.append(_bullets(recipe.get("dialogue_rules")))
    lines.append("\n**章末钩子**\n")
    lines.append(_bullets(recipe.get("hook_rules")))
    lines.append("\n**禁忌**\n")
    lines.append(_bullets(recipe.get("taboo")))

    lines.append("\n## 七、模仿提示词（可直接粘贴）\n")
    lines.append("```text")
    lines.append(recipe.get("imitation_prompt") or "材料不足")
    lines.append("```")

    lines.append("\n## 八、这本书的优点与短板\n")
    lines.append("**优点**\n")
    lines.append(_bullets(structure.get("strengths")))
    lines.append("\n**短板**\n")
    lines.append(_bullets(structure.get("weaknesses")))
    lines.append("")
    return "\n".join(lines)
