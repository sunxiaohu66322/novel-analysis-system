"""结构化研究结果的归一化与校验。

模型输出必须能被逐条核对：字段缺失要能指出、超长要截断、
编造的证据无法在这里被识别——证据核对靠 evidence 与原文的字符串比对，
那一步在 pipeline 的 `verify_evidence` 里做（对不上就标 unsupported，不删）。
"""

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


def _clip_value(raw: Any, keys: tuple[str, ...], limits: dict[str, int]) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {}
    out: dict[str, Any] = {}
    for key in keys:
        if key in raw:
            out[key] = _as_str(raw.get(key), limits.get(key, 160))
    return out


def normalize_l1(raw: dict[str, Any], *, batch: dict[str, Any]) -> dict[str, Any]:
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
        "contradictions": [_as_str(item, 200) for item in _as_list(raw.get("contradictions"), 8)],
        "uncertainties": [_as_str(item, 160) for item in _as_list(raw.get("uncertainties"), 8)],
    }


def normalize_l3(raw: dict[str, Any]) -> dict[str, Any]:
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