"""长篇分析 · 结构化结果的归一化与校验（v2 起含逐章档案 / 大纲 / 细纲）。"""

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
        "adultNote": _as_str(raw.get("adultNote"), 80),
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
            raw.get("coverage"),
            ("chapters", "lines", "note"),
            {"chapters": 60, "lines": 40, "note": 200},
        ),
        "narrativeThemes": [
            _clip_value(item, ("theme", "kind", "evidence"), {"theme": 60, "kind": 20, "evidence": 60})
            for item in _as_list(raw.get("narrativeThemes"), 8)
            if isinstance(item, dict)
        ],
        "characterFunctions": [
            _clip_value(
                item,
                ("name", "identity", "motive", "function", "evidence"),
                {"name": 30, "identity": 160, "motive": 120, "function": 120, "evidence": 60},
            )
            for item in _as_list(raw.get("characterFunctions"), 10)
            if isinstance(item, dict)
        ],
        "worldRules": [
            _clip_value(item, ("rule", "limit", "evidence"), {"rule": 120, "limit": 120, "evidence": 60})
            for item in _as_list(raw.get("worldRules"), 8)
            if isinstance(item, dict)
        ],
        "styleFindings": [
            _clip_value(item, ("aspect", "finding", "example"), {"aspect": 30, "finding": 160, "example": 60})
            for item in _as_list(raw.get("styleFindings"), 10)
            if isinstance(item, dict)
        ],
        "methodFindings": [
            _clip_value(item, ("name", "how", "when", "evidence"), {"name": 40, "how": 160, "when": 80, "evidence": 60})
            for item in _as_list(raw.get("methodFindings"), 8)
            if isinstance(item, dict)
        ],
        "evidence": [
            _clip_value(item, ("excerpt", "location", "supports"), {"excerpt": 80, "location": 60, "supports": 80})
            for item in _as_list(raw.get("evidence"), 14)
            if isinstance(item, dict)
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


def normalize_l2(raw: dict[str, Any], *, group: dict[str, Any]) -> dict[str, Any]:
    return {
        "level": 2,
        "group": int(group.get("group_index") or 0),
        "batchRange": [int(group.get("batch_start") or 0), int(group.get("batch_end") or 0)],
        "chapterRange": [int(group.get("chapter_start") or 0), int(group.get("chapter_end") or 0)],
        "stageRange": _as_str(raw.get("stageRange"), 60),
        "narrative": _as_str(raw.get("narrative"), 400),
        "themes": [
            _clip_value(item, ("theme", "status", "evidence"), {"theme": 60, "status": 20, "evidence": 80})
            for item in _as_list(raw.get("themes"), 10) if isinstance(item, dict)
        ],
        "characters": [
            _clip_value(item, ("name", "change", "conflicts", "source"), {"name": 30, "change": 160, "conflicts": 120, "source": 60})
            for item in _as_list(raw.get("characters"), 12) if isinstance(item, dict)
        ],
        "rules": [
            _clip_value(item, ("rule", "change"), {"rule": 120, "change": 120})
            for item in _as_list(raw.get("rules"), 8) if isinstance(item, dict)
        ],
        "style": [
            _clip_value(item, ("aspect", "finding", "stability"), {"aspect": 30, "finding": 160, "stability": 20})
            for item in _as_list(raw.get("style"), 8) if isinstance(item, dict)
        ],
        "methods": [
            _clip_value(item, ("name", "how", "source"), {"name": 40, "how": 160, "source": 60})
            for item in _as_list(raw.get("methods"), 10) if isinstance(item, dict)
        ],
        "chapterEvents": [
            {"chapter": _as_int(item.get("chapter")),
             "function": _as_str(item.get("function"), 20),
             "event": _as_str(item.get("event"), 80)}
            for item in _as_list(raw.get("chapterEvents"), 80) if isinstance(item, dict)
        ],
        "contradictions": [_as_str(item, 200) for item in _as_list(raw.get("contradictions"), 8)],
        "uncertainties": [_as_str(item, 160) for item in _as_list(raw.get("uncertainties"), 8)],
    }


def normalize_l3(raw: dict[str, Any]) -> dict[str, Any]:
    outline: list[dict[str, Any]] = []
    for item in _as_list(raw.get("outline"), 10):
        if not isinstance(item, dict):
            continue
        chapter_range = item.get("chapterRange")
        if not isinstance(chapter_range, (list, tuple)) or len(chapter_range) != 2:
            chapter_range = [0, 0]
        outline.append({
            "part": _as_int(item.get("part"), len(outline) + 1),
            "name": _as_str(item.get("name"), 40),
            "chapterRange": [_as_int(chapter_range[0]), _as_int(chapter_range[1])],
            "coreConflict": _as_str(item.get("coreConflict"), 120),
            "goal": _as_str(item.get("goal"), 80),
            "turn": _as_str(item.get("turn"), 120),
            "funeral": _as_str(item.get("funeral") or item.get("outcome"), 120),
            "beats": _as_str_list(item.get("beats"), 6, 80),
            "hooks": _as_str(item.get("hooks"), 80),
        })
    return {
        "level": 3,
        "coverage": _clip_value(
            raw.get("coverage"),
            ("chapters", "ratio", "gaps"),
            {"chapters": 80, "ratio": 20, "gaps": 200},
        ),
        "genre": _as_str(raw.get("genre"), 80),
        "premise": _as_str(raw.get("premise"), 240),
        "mainNarrative": _as_str(raw.get("mainNarrative"), 400),
        "sideNarratives": [_as_str(item, 120) for item in _as_list(raw.get("sideNarratives"), 6)],
        "background": [_as_str(item, 120) for item in _as_list(raw.get("background"), 6)],
        "structure": _as_str(raw.get("structure"), 300),
        "outline": outline,
        "protagonist": _clip_value(raw.get("protagonist"), ("identity", "arc"), {"identity": 300, "arc": 300}),
        "characters": [
            _clip_value(item, ("name", "identity", "motive", "function", "arc"),
                        {"name": 30, "identity": 160, "motive": 120, "function": 120, "arc": 160})
            for item in _as_list(raw.get("characters"), 12) if isinstance(item, dict)
        ],
        "worldRules": [
            _clip_value(item, ("rule", "limit", "narrativeUse"), {"rule": 120, "limit": 120, "narrativeUse": 120})
            for item in _as_list(raw.get("worldRules"), 10) if isinstance(item, dict)
        ],
        "causality": [_as_str(item, 200) for item in _as_list(raw.get("causality"), 12)],
        "style": [
            _clip_value(item, ("aspect", "finding", "stability"), {"aspect": 30, "finding": 200, "stability": 20})
            for item in _as_list(raw.get("style"), 10) if isinstance(item, dict)
        ],
        "methods": [
            _clip_value(item, ("name", "how", "transfer"), {"name": 40, "how": 200, "transfer": 200})
            for item in _as_list(raw.get("methods"), 14) if isinstance(item, dict)
        ],
        "contradictions": [_as_str(item, 240) for item in _as_list(raw.get("contradictions"), 10)],
        "uncertainties": [_as_str(item, 160) for item in _as_list(raw.get("uncertainties"), 10)],
        "coverageNote": _as_str(raw.get("coverageNote"), 400),
    }


# ------------------------------------------------------------ 大纲 / 细纲

def normalize_outline(raw: dict[str, Any], *, total_chapters: int) -> dict[str, Any]:
    parts: list[dict[str, Any]] = []
    for item in _as_list(raw.get("parts"), 10):
        if not isinstance(item, dict):
            continue
        chapter_range = item.get("chapterRange")
        if not isinstance(chapter_range, (list, tuple)) or len(chapter_range) != 2:
            chapter_range = [0, 0]
        start, end = _as_int(chapter_range[0]), _as_int(chapter_range[1])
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
    parts.sort(key=lambda part: part["chapterRange"][0])

    pacing: list[dict[str, Any]] = []
    for item in _as_list(raw.get("pacing"), 8):
        if not isinstance(item, dict):
            continue
        chapter_range = item.get("chapterRange")
        if not isinstance(chapter_range, (list, tuple)) or len(chapter_range) != 2:
            continue
        pacing.append({
            "chapterRange": [_as_int(chapter_range[0]), _as_int(chapter_range[1])],
            "speed": _as_str(item.get("speed"), 10),
            "reason": _as_str(item.get("reason"), 160),
            "hookType": _as_str(item.get("hookType"), 40),
        })

    plot_lines: list[dict[str, Any]] = []
    for item in _as_list(raw.get("plotLines"), 8):
        if not isinstance(item, dict):
            continue
        plot_lines.append({
            "name": _as_str(item.get("name"), 40),
            "type": _as_str(item.get("type"), 20),
            "chapters": _as_str(item.get("chapters"), 80),
            "stages": _as_str(item.get("stages"), 200),
        })

    foreshadow: list[dict[str, Any]] = []
    for item in _as_list(raw.get("foreshadowPlan"), 12):
        if not isinstance(item, dict):
            continue
        foreshadow.append({
            "plant": _as_str(item.get("plant"), 120),
            "payoff": _as_str(item.get("payoff"), 80),
            "effect": _as_str(item.get("effect"), 120),
        })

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
        "endState": _as_str(raw.get("endState"), 300),
        "notes": _as_str_list(raw.get("notes"), 8, 160),
    }


def normalize_beats(raw: dict[str, Any], *, chapter: dict[str, Any]) -> dict[str, Any]:
    chapter_no = _as_int(raw.get("chapter"), int(chapter.get("chapter") or 0))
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
        })
    scenes: list[dict[str, Any]] = []
    for item in _as_list(raw.get("sceneList"), 8):
        if not isinstance(item, dict):
            continue
        scenes.append({
            "place": _as_str(item.get("place"), 40),
            "persons": _as_str_list(item.get("persons"), 8, 20),
            "function": _as_str(item.get("function"), 80),
        })
    places = chapter.get("place") or []
    return {
        "chapter": chapter_no,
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
    """细纲兜底：直接把 L1 逐章档案改写成细纲结构（不调用模型，不新增事实）。"""

    beats: list[dict[str, Any]] = []
    for item in chapter.get("beats") or []:
        beats.append({
            "seq": item.get("seq") or len(beats) + 1,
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
        })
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
    """模型大纲不可用时的确定性兜底：用 L3 的 outline + 逐章事件拼出可用结构。"""

    chapter_events = [
        {"chapter": int(item.get("chapter") or 0),
         "function": str(item.get("function") or ""),
         "event": str(item.get("event") or "")}
        for item in chapter_profiles
        if int(item.get("chapter") or 0) > 0
    ]
    chapter_events.sort(key=lambda item: item["chapter"])
    parts = []
    for item in (report.get("outline") or []):
        if not isinstance(item, dict):
            continue
        parts.append({
            "part": item.get("part"),
            "name": item.get("name") or "",
            "chapterRange": item.get("chapterRange") or [0, 0],
            "summary": "",
            "coreConflict": item.get("coreConflict") or "",
            "goal": item.get("goal") or "",
            "obstacle": "",
            "turn": item.get("turn") or "",
            "climax": "",
            "outcome": item.get("funeral") or "",
            "beats": item.get("beats") or [],
            "hookToNext": item.get("hooks") or "",
        })
    return {
        "logline": report.get("premise") or "",
        "targetLength": f"{total_chapters} 章",
        "protagonistGoal": (report.get("protagonist") or {}).get("arc") or "",
        "centralConflict": report.get("structure") or "",
        "stakes": "",
        "parts": parts,
        "pacing": [],
        "plotLines": [],
        "foreshadowPlan": [],
        "endState": "",
        "notes": ["本大纲由逐章事件表兜底拼装，未经大纲层模型细化"],
        "chapterEvents": chapter_events,
        "degraded": True,
    }


def normalize_style(raw: dict[str, Any]) -> dict[str, Any]:
    features = raw.get("features") if isinstance(raw.get("features"), dict) else {}
    fields = ("overall", "sentence", "paragraph", "dialogue", "psychology",
              "environment", "narration", "rhythm", "perspective", "preference")
    out_features = {key: _as_str(features.get(key), 240) for key in fields}
    out_features["forbidden"] = [_as_str(item, 120) for item in _as_list(features.get("forbidden"), 6)]
    return {
        "features": out_features,
        "conclusions": [_as_str(item, 160) for item in _as_list(raw.get("conclusions"), 12)],
        "evidence": [
            _clip_value(item, ("excerpt", "location", "note"), {"excerpt": 80, "location": 60, "note": 80})
            for item in _as_list(raw.get("evidence"), 12) if isinstance(item, dict)
        ],
        "samples": [
            _clip_value(item, ("excerpt", "location", "note"), {"excerpt": 80, "location": 60, "note": 80})
            for item in _as_list(raw.get("samples"), 10) if isinstance(item, dict)
        ],
    }


def normalize_methods(raw: dict[str, Any], *, allowed: tuple[str, ...]) -> list[dict[str, Any]]:
    assets: list[dict[str, Any]] = []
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
            "evidence": [
                _clip_value(ev, ("excerpt", "location", "why"), {"excerpt": 80, "location": 60, "why": 80})
                for ev in _as_list(item.get("evidence"), 3) if isinstance(ev, dict)
            ],
            "guidance": _as_str(item.get("guidance"), 200),
        })
    return assets