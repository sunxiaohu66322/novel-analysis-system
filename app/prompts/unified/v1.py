from __future__ import annotations

"""统一拆书提示词库（与 YTX Hermes 拆书工作台同源）。

数据文件 library.json 由 20261207 的生成脚本产出；两套系统共用同一份
阶段 id、维度枚举与输出契约，改文案只改数据文件，不动代码。
"""

import json
from pathlib import Path

PROMPT_VERSION = "V6.0"

_LIB_PATH = Path(__file__).with_name("library.json")
_LIBRARY = json.loads(_LIB_PATH.read_text("utf-8"))

STAGES = {stage["id"]: stage for stage in _LIBRARY["stages"]}
DIMS = _LIBRARY["dimensions"]


def list_stages() -> list[dict]:
    return [
        {
            "id": stage["id"],
            "step": stage["step"],
            "name": stage["name"],
            "mode": stage["mode"],
            "input": stage["input"],
            "output": stage["output"],
            "note": stage["note"],
            "selectionKind": stage.get("selectionKind"),
            "options": stage.get("options") or [],
        }
        for stage in _LIBRARY["stages"]
    ]


def render(stage_id: str, book_title: str = "", selection: list[str] | None = None) -> dict:
    stage = STAGES.get(stage_id)
    if stage is None:
        raise KeyError(stage_id)
    picked = [item for item in (selection or []) if item]
    if not picked and stage.get("options"):
        picked = stage["options"][:1]
    list_text = "\n".join(f"{index + 1}. {item}" for index, item in enumerate(picked))
    title = f"《{book_title}》" if book_title.strip() else "（把书名填在这里，并把原文/文件贴过来）"
    text = stage["prompt"]
    text = text.replace("{{BOOK_TITLE}}", title)
    text = text.replace("{{SELECTION}}", list_text or "（按模板清单选择）")
    text = text.replace("{{AXES}}", "\n".join(f"- {axis}" for axis in DIMS["axes"]))
    text = text.replace("{{FLESH_CATS}}", " / ".join(DIMS["fleshCategories"]))
    return {
        "id": stage["id"],
        "step": stage["step"],
        "name": stage["name"],
        "libraryVersion": _LIBRARY["libraryVersion"],
        "selection": picked,
        "prompt": text.rstrip() + "\n\n" + _LIBRARY["contract"] + "\n",
    }
