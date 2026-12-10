"""长篇分析 · 结构化结果的归一化与校验（v3：分维度阶段汇总 + 大纲 + 细纲 + 人物卡）。"""

from __future__ import annotations

from typing import Any

L1_KEYS = (
    "coverage",
    "narrativeThemes",
    "characterFunctions",
    "worldRules",
    "styleFindings",
    "methodFindings",
    "evidence",
    "uncertainties",
    "chapterSummaries",
)

DIMENSIONS = ("themes", "characters", "world", "style", "methods", "events")


def _as_list(value: Any, limit: int) -> list[Any]:
    if isinstance(value, str):
        value = [value] if value.strip() else []
    if isinstance(value, dict):
        value = [value]
    if not isinstance(value, list):
        return []
    out = [item for item in value if item not in (None, "", [], {})]
    return out[:limit]


def _as_str(value: Any, limit: int = 400) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        value = "；".join(str(item) for item in value if item)
    if isinstance(value, dict):
        value = "；".join(f"{k}:{v}" for k, v in value.items() if v)
    return str(value).strip()[:limit]


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def _as_str_list(value: Any, limit: int, item_limit: int = 40) -> list[str]:
    return [_as_str(item, item_limit) for item in _as_list(value, limit)]


def _clip_value(raw: Any, keys: tuple[str, ...], limits: dict[str, int]) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {}
    out: dict[str, Any] = {}
    for key in keys:
        if key in raw:
            out[key] = _as_str(raw.get(key), limits.get(key, 160))
    return out


def _range(value: Any) -> list[int]:
    if isinstance(value, (list, tuple)) and len(value) == 2:
        return [_as_int(value[0]), _as_int(value[1])]
    return [0, 0]


# ------------------------------------------------------------ 逐章档案

def normalize_chapter(raw: Any, *, batch: dict[str, Any]) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    chapter = _as_int(raw.get("chapter"))
    if chapter <= 0:
        return None
    beats: list[dict[str, Any]] = []
    for index, item in enumerate(_as_list(raw.get("beats"), 14), start=1):
        if not isinstance(item, dict):
            continue
        beats.append({
            "seq": _as_int(item.get("seq"), index),
            "title": _as_str(item.get("title"), 30),
            "who": _as_str_list(item.get("who"), 8, 20),
            "where": _as_str(item.get("where"), 40),
            "goal": _as_str(item.get("goal"), 60),
            "obstacle": _as_str(item.get("obstacle"), 60),
            "conflict": _as_str(item.get("conflict"), 80),
            "turn": _as_str(item.get("turn"), 80),
            "action": _as_str_list(item.get("action"), 4, 60),
            "info": _as_str_list(item.get("info"), 4, 80),
            "emotion": _as_str(item.get("emotion"), 30),
            "hook": _as_str(item.get("hook"), 60),
            "quote": _as_str(item.get("quote"), 60),
            "line": _as_int(item.get("line")),
        })
    foreshadow = raw.get("foreshadow") if isinstance(raw.get("foreshadow"), dict) else {}
    slots: list[dict[str, Any]] = []
    for item in _as_list(raw.get("slots"), 6):
        if not isinstance(item, dict):
            continue
        slots.append({
            "type": _as_str(item.get("type"), 20),
            "where": _as_str(item.get("where"), 40),
            "original": _as_str(item.get("original"), 80),
            "writeHere": _as_str(item.get("writeHere"), 100),
            "length": _as_int(item.get("length")),
        })
    return {
        "chapter": chapter,
        "title": _as_str(raw.get("title"), 80),
        "function": _as_str(raw.get("function"), 20),
        "pov": _as_str(raw.get("pov"), 30),
        "time": _as_str(raw.get("time"), 40),
        "place": _as_str_list(raw.get("place"), 4, 40),
        "persons": _as_str_list(raw.get("persons"), 8, 30),
        "events": _as_str_list(raw.get("events"), 6, 60),
        "beats": beats,
        "props": _as_str_list(raw.get("props"), 4, 30),
        "foreshadow": {
            "plant": _as_str_list(foreshadow.get("plant"), 4, 60),
            "payoff": _as_str_list(foreshadow.get("payoff"), 4, 60),
        },
        "slots": slots,
        "adultNote": _as_str(raw.get("adultNote"), 40),
        "batchId": int(batch.get("batch_index") or 0),
    }


def normalize_l1(raw: dict[str, Any], *, batch: dict[str, Any]) -> dict[str, Any]:
    chapters = [
        item for item in (
            normalize_chapter(raw_item, batch=batch)
            for raw_item in _as_list(raw.get("chapterSummaries"), 40)
        ) if item
    ]
    result: dict[str, Any] = {
        "batchId": int(batch.get("batch_index") or 0),
        "chapterRange": [int(batch.get("chapter_start") or 0), int(batch.get("chapter_end") or 0)],
        "lineRange": [int(batch.get("start_line") or 0), int(batch.get("end_line") or 0)],
        "coverage": _clip_value(
            raw.get("coverage"), ("chapters", "lines", "note"),
            {"chapters": 60, "lines": 40, "note": 200},
        ),
        "narrativeThemes": [
            _clip_value(item, ("theme", "kind", "evidence"), {"theme": 60, "kind": 20, "evidence": 60})
            for item in _as_list(raw.get("narrativeThemes"), 8) if isinstance(item, dict)
        ],
        "characterFunctions": [
            _clip_value(item, ("name", "role", "identity", "motive", "function", "speech", "flaw", "quote", "evidence"),
                        {"name": 30, "role": 20, "identity": 160, "motive": 120, "function": 120,
                         "speech": 60, "flaw": 60, "quote": 60, "evidence": 60})
            for item in _as_list(raw.get("characterFunctions"), 10) if isinstance(item, dict)
        ],
        "worldRules": [
            _clip_value(item, ("rule", "limit", "evidence"), {"rule": 120, "limit": 120, "evidence": 60})
            for item in _as_list(raw.get("worldRules"), 8) if isinstance(item, dict)
        ],
        "styleFindings": [
            _clip_value(item, ("aspect", "finding", "example"), {"aspect": 30, "finding": 160, "example": 60})
            for item in _as_list(raw.get("styleFindings"), 10) if isinstance(item, dict)
        ],
        "methodFindings": [
            _clip_value(item, ("name", "how", "when", "evidence"), {"name": 40, "how": 160, "when": 80, "evidence": 60})
            for item in _as_list(raw.get("methodFindings"), 8) if isinstance(item, dict)
        ],
        "evidence": [
            _clip_value(item, ("excerpt", "location", "supports"), {"excerpt": 80, "location": 60, "supports": 80})
            for item in _as_list(raw.get("evidence"), 14) if isinstance(item, dict)
        ],
        "uncertainties": [_as_str(item, 160) for item in _as_list(raw.get("uncertainties"), 6)],
        "chapterSummaries": chapters,
    }
    if not result["coverage"]:
        result["coverage"] = {
            "chapters": f"第{result['chapterRange'][0]}—{result['chapterRange'][1]}章",
            "lines": f"{result['lineRange'][0]}-{result['lineRange'][1]}",
            "note": "模型未填写覆盖说明，按切分记录补记",
        }
    return result


def missing_keys(raw: dict[str, Any]) -> list[str]:
    return [key for key in L1_KEYS if key not in raw]


# ------------------------------------------------------------ 分维度阶段汇总

def normalize_dimension(raw: dict[str, Any], *, dimension: str, group: dict[str, Any]) -> dict[str, Any]:
    chapter_range = _range(raw.get("chapterRange")) if "chapterRange" in raw else [
        int(group.get("chapter_start") or 0), int(group.get("chapter_end") or 0),
    ]
    items: list[dict[str, Any]] = []
    limits = {
        "themes": ("theme", "status", "kind", "evidence"),
        "characters": ("name", "role", "change", "status", "speech", "conflicts", "evidence"),
        "world": ("rule", "limit", "change", "evidence"),
        "style": ("aspect", "finding", "stability", "example"),
        "methods": ("name", "how", "trigger", "evidence"),
        "events": ("chapter", "function", "event", "time", "hook"),
    }.get(dimension, ("name", "finding", "evidence"))
    for item in _as_list(raw.get("items"), 80):
        if not isinstance(item, dict):
            continue
        if dimension == "events":
            chapter = _as_int(item.get("chapter"))
            if chapter <= 0:
                continue
            items.append({
                "chapter": chapter,
                "function": _as_str(item.get("function"), 20),
                "event": _as_str(item.get("event"), 80),
                "time": _as_str(item.get("time"), 40),
                "hook": _as_str(item.get("hook"), 60),
            })
            continue
        items.append({key: _as_str(item.get(key, ""), 160) for key in limits})
    if dimension == "events":
        items.sort(key=lambda x: x["chapter"])
        # 只保留本阶段的章号，防止模型把邻章塞进来
        start, end = chapter_range
        items = [i for i in items if start <= i["chapter"] <= end] or items
    return {
        "level": 2,
        "dimension": dimension,
        "group": int(group.get("group_index") or 0),
        "chapterRange": chapter_range,
        "batchRange": [int(group.get("batch_start") or 0), int(group.get("batch_end") or 0)],
        "summary": _as_str(raw.get("summary"), 400),
        "items": items[:80],
        "conflicts": [_as_str(x, 200) for x in _as_list(raw.get("conflicts"), 6)],
        "uncertainties": [_as_str(x, 160) for x in _as_list(raw.get("uncertainties"), 6)],
    }


# ------------------------------------------------------------ L3 全书

def normalize_l3(raw: dict[str, Any]) -> dict[str, Any]:
    return {
        "level": 3,
        "coverage": _clip_value(raw.get("coverage"), ("chapters", "ratio", "gaps"),
                               {"chapters": 80, "ratio": 20, "gaps": 200}),
        "genre": _as_str(raw.get("genre"), 80),
        "premise": _as_str(raw.get("premise"), 240),
        "mainNarrative": _as_str(raw.get("mainNarrative"), 400),
        "sideNarratives": [_as_str(x, 120) for x in _as_list(raw.get("sideNarratives"), 6)],
        "background": [_as_str(x, 120) for x in _as_list(raw.get("background"), 6)],
        "structure": _as_str(raw.get("structure"), 300),
        "forming": _as_str(raw.get("forming"), 300),
        "castRoles": [
            _clip_value(item, ("name", "role", "why"), {"name": 30, "role": 20, "why": 120})
            for item in _as_list(raw.get("castRoles"), 10) if isinstance(item, dict)
        ],
        "characters": [
            _clip_value(item, ("name", "identity", "motive", "function", "arc"),
                        {"name": 30, "identity": 160, "motive": 120, "function": 120, "arc": 160})
            for item in _as_list(raw.get("characters"), 14) if isinstance(item, dict)
        ],
        "worldRules": [
            _clip_value(item, ("rule", "limit", "narrativeUse"),
                        {"rule": 120, "limit": 120, "narrativeUse": 120})
            for item in _as_list(raw.get("worldRules"), 10) if isinstance(item, dict)
        ],
        "causality": [_as_str(x, 200) for x in _as_list(raw.get("causality"), 12)],
        "style": [
            _clip_value(item, ("aspect", "finding", "stability"), {"aspect": 30, "finding": 200, "stability": 20})
            for item in _as_list(raw.get("style"), 10) if isinstance(item, dict)
        ],
        "methods": [
            _clip_value(item, ("name", "how", "transfer"), {"name": 40, "how": 200, "transfer": 200})
            for item in _as_list(raw.get("methods"), 14) if isinstance(item, dict)
        ],
        "commonFixes": [
            _clip_value(item, ("original", "problem", "fix", "where"),
                        {"original": 80, "problem": 120, "fix": 160, "where": 80})
            for item in _as_list(raw.get("commonFixes"), 10) if isinstance(item, dict)
        ],
        "adultPolicy": {
            "hasAdult": _as_str((raw.get("adultPolicy") or {}).get("hasAdult"), 10),
            "tiers": [_as_str(x, 60) for x in _as_list((raw.get("adultPolicy") or {}).get("tiers"), 3)],
            "positions": [_as_str(x, 80) for x in _as_list((raw.get("adultPolicy") or {}).get("positions"), 6)],
        },
        "contradictions": [_as_str(x, 240) for x in _as_list(raw.get("contradictions"), 10)],
        "uncertainties": [_as_str(x, 160) for x in _as_list(raw.get("uncertainties"), 10)],
        "coverageNote": _as_str(raw.get("coverageNote"), 400),
    }


# ------------------------------------------------------------ 大纲 / 细纲

def normalize_outline(raw: dict[str, Any], *, total_chapters: int) -> dict[str, Any]:
    parts: list[dict[str, Any]] = []
    for item in _as_list(raw.get("parts"), 10):
        if not isinstance(item, dict):
            continue
        start, end = _range(item.get("chapterRange"))
        if start <= 0 or end < start:
            continue
        parts.append({
            "part": _as_int(item.get("part"), len(parts) + 1),
            "name": _as_str(item.get("name"), 40),
            "chapterRange": [start, min(end, total_chapters or end)],
            "summary": _as_str(item.get("summary"), 300),
            "coreConflict": _as_str(item.get("coreConflict"), 160),
            "goal": _as_str(item.get("goal"), 160),
            "obstacle": _as_str(item.get("obstacle"), 160),
            "turn": _as_str(item.get("turn"), 160),
            "climax": _as_str(item.get("climax"), 200),
            "outcome": _as_str(item.get("outcome"), 200),
            "beats": _as_str_list(item.get("beats"), 8, 100),
            "hookToNext": _as_str(item.get("hookToNext"), 100),
        })
    parts.sort(key=lambda p: p["chapterRange"][0])

    pacing = [{
        "chapterRange": _range(item.get("chapterRange")),
        "speed": _as_str(item.get("speed"), 10),
        "reason": _as_str(item.get("reason"), 160),
        "hookType": _as_str(item.get("hookType"), 40),
    } for item in _as_list(raw.get("pacing"), 8) if isinstance(item, dict)]

    plot_lines = [{
        "name": _as_str(item.get("name"), 40),
        "type": _as_str(item.get("type"), 20),
        "chapters": _as_str(item.get("chapters"), 80),
        "stages": _as_str(item.get("stages"), 200),
    } for item in _as_list(raw.get("plotLines"), 8) if isinstance(item, dict)]

    foreshadow = [{
        "plant": _as_str(item.get("plant"), 120),
        "payoff": _as_str(item.get("payoff"), 80),
        "effect": _as_str(item.get("effect"), 120),
    } for item in _as_list(raw.get("foreshadowPlan"), 12) if isinstance(item, dict)]

    chapter_plan = [{
        "chapter": _as_int(item.get("chapter")),
        "func": _as_str(item.get("func"), 20),
        "handoff": _as_str(item.get("handoff"), 60),
        "mustKeep": _as_str_list(item.get("mustKeep"), 4, 60),
    } for item in _as_list(raw.get("chapterPlan"), 400) if isinstance(item, dict)
                and _as_int(item.get("chapter")) > 0]

    interface = [{
        "chapterRange": _range(item.get("chapterRange")),
        "where": _as_str(item.get("where"), 40),
        "type": _as_str(item.get("type"), 20),
        "original": _as_str(item.get("original"), 100),
        "writeHere": _as_str(item.get("writeHere"), 160),
        "length": _as_int(item.get("length")),
    } for item in _as_list(raw.get("interface"), 14) if isinstance(item, dict)]

    return {
        "logline": _as_str(raw.get("logline"), 160),
        "targetLength": _as_str(raw.get("targetLength"), 120),
        "protagonistGoal": _as_str(raw.get("protagonistGoal"), 200),
        "centralConflict": _as_str(raw.get("centralConflict"), 200),
        "stakes": _as_str(raw.get("stakes"), 160),
        "parts": parts,
        "pacing": pacing,
        "plotLines": plot_lines,
        "foreshadowPlan": foreshadow,
        "chapterPlan": chapter_plan,
        "interface": interface,
        "endState": _as_str(raw.get("endState"), 300),
        "notes": _as_str_list(raw.get("notes"), 8, 160),
    }


def normalize_beats(raw: dict[str, Any], *, chapter: dict[str, Any]) -> dict[str, Any]:
    number = _as_int(raw.get("chapter"), int(chapter.get("chapter") or 0))
    beats: list[dict[str, Any]] = []
    for index, item in enumerate(_as_list(raw.get("beats"), 14), start=1):
        if not isinstance(item, dict):
            continue
        beats.append({
            "seq": _as_int(item.get("seq"), index),
            "goal": _as_str(item.get("goal"), 80),
            "who": _as_str_list(item.get("who"), 8, 20),
            "where": _as_str(item.get("where"), 40),
            "entryState": _as_str(item.get("entryState"), 120),
            "action": _as_str(item.get("action"), 160),
            "obstacle": _as_str(item.get("obstacle"), 100),
            "turn": _as_str(item.get("turn"), 100),
            "emotion": _as_str(item.get("emotion"), 30),
            "lineBudget": _as_int(item.get("lineBudget")),
            "quoteAnchor": _as_str(item.get("quoteAnchor"), 60),
            "writeHere": _as_str(item.get("writeHere"), 120),
        })
    scenes = [{
        "place": _as_str(item.get("place"), 40),
        "persons": _as_str_list(item.get("persons"), 8, 20),
        "function": _as_str(item.get("function"), 80),
    } for item in _as_list(raw.get("sceneList"), 10) if isinstance(item, dict)]
    places = chapter.get("place") or []
    return {
        "chapter": number,
        "title": _as_str(raw.get("title") or chapter.get("title"), 80),
        "chapterGoal": _as_str(raw.get("chapterGoal"), 160),
        "conflict": _as_str(raw.get("conflict"), 160),
        "pov": _as_str(raw.get("pov") or chapter.get("pov"), 30),
        "time": _as_str(raw.get("time") or chapter.get("time"), 40),
        "place": _as_str(raw.get("place") or (places[0] if places else ""), 60),
        "persons": _as_str_list(raw.get("persons") or chapter.get("persons"), 10, 20),
        "beats": beats,
        "sceneList": scenes,
        "infoRevealed": _as_str_list(raw.get("infoRevealed"), 6, 100),
        "hook": _as_str(raw.get("hook"), 100),
        "styleHint": _as_str(raw.get("styleHint"), 120),
        "mustNotChange": _as_str_list(raw.get("mustNotChange"), 6, 100),
        "wordBudget": _as_int(raw.get("wordBudget")) or _as_int(chapter.get("char_count")),
    }


def beats_from_chapter(chapter: dict[str, Any]) -> dict[str, Any]:
    """细纲兜底：直接把逐章档案改写成细纲结构（不调用模型，不新增事实）。"""

    beats = [{
        "seq": item.get("seq") or index + 1,
        "goal": item.get("goal") or "",
        "who": item.get("who") or [],
        "where": item.get("where") or "",
        "entryState": item.get("turn") or "",
        "action": "；".join(item.get("action") or []) or item.get("title") or "",
        "obstacle": item.get("obstacle") or "",
        "turn": item.get("turn") or "",
        "emotion": item.get("emotion") or "",
        "lineBudget": 0,
        "quoteAnchor": item.get("quote") or "",
        "writeHere": "；".join(
            f"{slot.get('type')}:{slot.get('writeHere')}" for slot in chapter.get("slots") or []
        ),
    } for index, item in enumerate(chapter.get("beats") or [])]
    places = chapter.get("place") or []
    return {
        "chapter": int(chapter.get("chapter") or 0),
        "title": chapter.get("title") or "",
        "chapterGoal": "；".join(chapter.get("events") or []),
        "conflict": (chapter.get("beats") or [{}])[0].get("conflict") if chapter.get("beats") else "",
        "pov": chapter.get("pov") or "",
        "time": chapter.get("time") or "",
        "place": places[0] if places else "",
        "persons": chapter.get("persons") or [],
        "beats": beats,
        "sceneList": [],
        "infoRevealed": [],
        "hook": "",
        "styleHint": "",
        "mustNotChange": (chapter.get("props") or [])[:6],
        "wordBudget": int(chapter.get("char_count") or 0),
        "degraded": True,
    }


def assemble_outline_fallback(chapter_profiles: list[dict[str, Any]], *,
                              report: dict[str, Any], total_chapters: int) -> dict[str, Any]:
    events = [{
        "chapter": int(item.get("chapter") or 0),
        "function": str(item.get("function") or ""),
        "event": "；".join((item.get("events") or [])[:3]),
        "time": str(item.get("time") or ""),
        "hook": "",
    } for item in chapter_profiles if int(item.get("chapter") or 0) > 0]
    events.sort(key=lambda x: x["chapter"])
    return {
        "logline": report.get("premise") or "",
        "targetLength": f"{total_chapters} 章",
        "protagonistGoal": (report.get("protagonist") or {}).get("arc") or "",
        "centralConflict": report.get("structure") or "",
        "stakes": "",
        "parts": [],
        "pacing": [],
        "plotLines": [],
        "foreshadowPlan": [],
        "chapterPlan": events,
        "interface": [],
        "endState": "",
        "notes": ["本大纲由逐章事件表兜底拼装，未经大纲层模型细化"],
        "degraded": True,
    }


# ------------------------------------------------------------ 人物卡

CARD_SECTION_KEYS = (
    "一、基础", "二、人格核心", "三、优点", "四、缺点与盲区",
    "五、生活习惯与兴趣", "六、说话方式", "七、关系逻辑", "八、待定",
    "九、生日与星象", "十、性格骨肉",
)


def normalize_card(raw: str, *, name: str, role: str, identity: str) -> dict[str, Any]:
    text = raw if isinstance(raw, str) else _as_str((raw or {}).get("card") if isinstance(raw, dict) else "")
    text = text.strip()
    # 去掉模型可能套的代码围栏
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    if not text.startswith("# "):
        text = f"# {name}\n\n{text}"
    found = [key for key in CARD_SECTION_KEYS if f"## {key}" in text]
    return {
        "name": name,
        "role": role,
        "identity": identity,
        "md": text,
        "sections": found,
        "missingSections": [key for key in CARD_SECTION_KEYS if key not in found],
        "degraded": len(found) < 6,
    }


def card_from_profile(profile: dict[str, Any]) -> dict[str, Any]:
    """模型不可用时的最小卡：只搬运档案里已有的事实，缺的节明确写"材料不足"。"""

    name = profile.get("name") or ""
    lines = [
        f"# {name}",
        "",
        f"> 编号 `CHAR-[待作者确认]-0001`｜{profile.get('role') or ''}",
        "> **本卡是真源**，改人物改这里。`设定/人物库.md` 是本目录的汇总索引，不手改。",
        "> 由拆书档案直接生成，缺项写「材料不足」，不做补全。",
        "",
        "## 一、基础",
        "",
        f"- 身份：{profile.get('identity') or '材料不足'}",
        f"- 人物功能：{profile.get('function') or '材料不足'}",
        f"- 年龄：材料不足",
        "",
        "## 二、人格核心",
        "",
        f"**{profile.get('motive') or '材料不足'}**",
        "",
        f"- 外在：材料不足",
        f"- 内在：{profile.get('motive') or '材料不足'}",
        "- 核心欲望：材料不足",
        "- 深层恐惧：材料不足",
        "- 人格矛盾：材料不足",
        "- 行为边界：材料不足",
        f"- 处事：{profile.get('flaw') or '材料不足'}",
        "",
        "## 三、优点",
        "",
        "材料不足",
        "",
        "## 四、缺点与盲区",
        "",
        f"- {profile.get('flaw') or '材料不足'}",
        "",
        "## 五、生活习惯与兴趣（建议）",
        "",
        "材料不足",
        "",
        "## 六、说话方式",
        "",
        f"- {profile.get('speech') or '材料不足'}",
        f"- 示例台词：「{profile.get('quote') or '材料不足'}」",
        "",
        "## 七、关系逻辑",
        "",
        "材料不足",
        "",
        "## 八、待定",
        "",
        "材料不足",
        "",
        "## 九、生日与星象",
        "",
        "材料不足（本卡由档案直接生成，未做出生参数设计）",
        "",
        "## 十、性格骨肉（系统补全 · 可删改）",
        "",
        "材料不足（需模型补全）",
    ]
    text = "\n".join(lines)
    return {
        "name": name, "role": profile.get("role") or "", "identity": profile.get("identity") or "",
        "md": text, "sections": [key for key in CARD_SECTION_KEYS if f"## {key}" in text],
        "missingSections": [], "degraded": True,
    }


# ------------------------------------------------------------ YTX 导出

def normalize_style(raw: dict[str, Any]) -> dict[str, Any]:
    features = raw.get("features") if isinstance(raw.get("features"), dict) else {}
    fields = ("overall", "sentence", "paragraph", "dialogue", "psychology",
              "environment", "narration", "rhythm", "perspective", "preference")
    out = {key: _as_str(features.get(key), 240) for key in fields}
    out["forbidden"] = [_as_str(x, 120) for x in _as_list(features.get("forbidden"), 6)]
    return {
        "features": out,
        "conclusions": [_as_str(x, 160) for x in _as_list(raw.get("conclusions"), 12)],
        "evidence": [_clip_value(x, ("excerpt", "location", "note"), {"excerpt": 80, "location": 60, "note": 80})
                     for x in _as_list(raw.get("evidence"), 12) if isinstance(x, dict)],
        "samples": [_clip_value(x, ("excerpt", "location", "note"), {"excerpt": 80, "location": 60, "note": 80})
                    for x in _as_list(raw.get("samples"), 10) if isinstance(x, dict)],
    }


def normalize_methods(raw: dict[str, Any], *, allowed: tuple[str, ...]) -> list[dict[str, Any]]:
    assets = []
    for item in _as_list(raw.get("assets"), len(allowed)):
        if not isinstance(item, dict):
            continue
        dimension = _as_str(item.get("dimension"), 40)
        if dimension not in allowed:
            continue
        assets.append({
            "dimension": dimension,
            "title": _as_str(item.get("title"), 60),
            "observation": _as_str(item.get("observation"), 300),
            "mechanism": _as_str(item.get("mechanism"), 240),
            "transferable": _as_str(item.get("transferable"), 300),
            "applicability": _as_str(item.get("applicability"), 120),
            "limitations": _as_str(item.get("limitations"), 200),
            "evidence": [_clip_value(ev, ("excerpt", "location", "why"), {"excerpt": 80, "location": 60, "why": 80})
                         for ev in _as_list(item.get("evidence"), 3) if isinstance(ev, dict)],
            "guidance": _as_str(item.get("guidance"), 200),
        })
    return assets