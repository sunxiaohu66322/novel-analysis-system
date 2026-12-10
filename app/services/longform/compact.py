# L2/L3 共用：把逐批次的研究结果压成"还能读、还带证据"的材料。
import json
from typing import Any, Iterable


def compact_chapters(chapters: list[dict[str, Any]], *, max_chars: int = 4200) -> str:
    lines = []
    for c in chapters:
        lines.append(
            f"第{c.get('chapter')}章《{c.get('title') or ''}》[{c.get('function') or ''}]"
            f"{('｜' + c['time']) if c.get('time') else ''}"
            f"｜人:{'、'.join((c.get('persons') or [])[:6])}"
            f"｜地:{'、'.join((c.get('place') or [])[:3])}"
            f"｜事:{'；'.join((c.get('events') or [])[:5])}"
        )
    text = "\n".join(lines)
    return text[:max_chars]


def compact_batch(point: dict[str, Any], *, max_chars: int = 900) -> str:
    parts = [
        f"[批{point.get('batchId')}] {point.get('coverage', {}).get('chapters', '')}",
        "题材:" + "；".join(f"{t.get('theme')}({t.get('kind')})" for t in (point.get("narrativeThemes") or [])[:4]),
        "人物:" + "；".join(
            f"{c.get('name')}-{c.get('function')}" for c in (point.get("characterFunctions") or [])[:5]
        ),
        "规则:" + "；".join(r.get("rule", "") for r in (point.get("worldRules") or [])[:4]),
        "文风:" + "；".join(s.get("finding", "") for s in (point.get("styleFindings") or [])[:4]),
        "方法:" + "；".join(m.get("name", "") for m in (point.get("methodFindings") or [])[:4]),
        "证据:" + "；".join(e.get("excerpt", "") for e in (point.get("evidence") or [])[:4]),
    ]
    return "｜".join(p for p in parts if p and not p.endswith(":"))[:max_chars]


def render_points(points: Iterable[dict[str, Any]], *, budget_chars: int) -> str:
    out = []
    size = 0
    for point in points:
        block = compact_batch(point)
        if size + len(block) > budget_chars:
            out.append("…（后续批次材料已截断，本层按已读部分归纳）")
            break
        out.append(block)
        size += len(block)
    return "\n".join(out)


def render_stage(stage: dict[str, Any], *, family: str) -> str:
    """阶段汇总的紧凑版：每个维度一行。"""

    def names(items: list[dict[str, Any]], key: str, limit: int = 8) -> str:
        return "；".join(str(i.get(key) or "") for i in (items or [])[:limit] if i.get(key))

    base = (
        f"第{stage.get('chapter_start')}—{stage.get('chapter_end')}章｜"
        f"叙事:{stage.get('narrative', '')}"
    )
    if family == "characters":
        body = "；".join(
            f"{c.get('name')}:{c.get('change')}" for c in (stage.get("characters") or [])[:10]
        )
    elif family == "events":
        body = "；".join(
            f"第{c.get('chapter')}章{c.get('function')}:{c.get('event')}"
            for c in (stage.get("chapterEvents") or [])
        )
    elif family == "world":
        body = "；".join(f"{r.get('rule')}:{r.get('change')}" for r in (stage.get("rules") or [])[:8])
    elif family == "style":
        body = "；".join(f"{s.get('aspect')}:{s.get('finding')}" for s in (stage.get("style") or [])[:8])
    elif family == "methods":
        body = "；".join(f"{m.get('name')}:{m.get('how')}" for m in (stage.get("methods") or [])[:8])
    elif family == "themes":
        body = names(stage.get("themes") or [], "theme")
    else:
        body = ""
    return (base + "｜" + body)[:1200]


def json_text(value: Any, *, limit: int = 1500) -> str:
    return json.dumps(value, ensure_ascii=False)[:limit]