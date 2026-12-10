"""WriterX Hermes 人物库对接。

真实契约（2026-12-10 从 `dsh-client-ui-character-cards` 源码核对，不是猜的）：

- 插件前缀 `/writerx-character-cards`，挂在 WriterX 自己的 webServer 上（不是独立端口）。
- 读：`GET /api/books?dir=`、`GET /api/list?dir=<作品目录>`、`GET /api/read?dir=&name=`
- 写：`POST /api/save` `{dir, name, text, mode: create|patch, sections?}`
  写入位置 `设定/人物库/<名字>.md`，要求卡里有 `# 名字` 一级标题；patch 模式按 `## ` 标题整节替换。
- 索引：`设定/人物库.md` 由插件汇总，不手改。
- 卡结构（作者模板 03_完整人物卡生成.md V3.2）：一基础 / 二人格核心 / 三优点 / 四缺点与盲区 /
  五生活习惯与兴趣 / 六说话方式 / 七关系逻辑 / 八待定 / 九生日与星象 / 十性格骨肉。

本模块只负责：生成符合该结构的卡文件、给「导出到 WriterX」提供两种落地方式
（有插件 API 走 API，没有就走文件系统：只写进指定作品目录，不覆盖已有卡）。
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

DEFAULT_PREFIX = "/writerx-character-cards"

SECTION_ORDER = (
    "一、基础",
    "二、人格核心",
    "三、优点",
    "四、缺点与盲区",
    "五、生活习惯与兴趣",
    "六、说话方式",
    "七、关系逻辑",
    "八、待定",
    "九、生日与星象",
    "十、性格骨肉",
)

_FORBIDDEN_NAMES = re.compile(r'[\\/:*?"<>|]')


def safe_card_name(raw: str) -> str:
    name = str(raw or "").strip()
    if not name:
        raise ValueError("人物名不能为空")
    if _FORBIDDEN_NAMES.search(name) or ".." in name:
        raise ValueError(f"人物名含非法字符：{name}")
    return name


def card_filename(name: str) -> str:
    return f"{safe_card_name(name)}.md"


def has_title(text: str) -> bool:
    return bool(re.search(r"^#\s+\S", text, re.M))


def ensure_title(name: str, text: str) -> str:
    """插件拒绝写入没有 `# 名字` 的卡；缺了就补在最上面。"""

    if has_title(text):
        return text
    return f"# {name}\n\n{text.lstrip()}"


def split_sections(text: str) -> tuple[str, list[tuple[str, str]]]:
    """切成 (头部, [(二级标题, 正文)])，用于 patch 模式与人读展示。"""

    lines = text.splitlines()
    head: list[str] = []
    sections: list[tuple[str, list[str]]] = []
    current: list[str] | None = None
    current_title = ""
    for line in lines:
        if line.startswith("## "):
            if current is not None:
                sections.append((current_title, current))
            current_title = line[3:].strip()
            current = []
            continue
        if current is None:
            head.append(line)
        else:
            current.append(line)
    if current is not None:
        sections.append((current_title, current))
    return "\n".join(head), [(title, "\n".join(body).strip()) for title, body in sections]


def build_index_row(name: str, profile: dict[str, Any]) -> str:
    identity = (profile.get("identity") or "")[:40]
    return f"| **{name}** | {identity} | — | — | 设定/人物库/{card_filename(name)} |"


def render_cards_md(cards: list[dict[str, Any]]) -> str:
    """给页面/下载用的人物卡合集（一张卡一章）。"""

    parts = []
    for card in cards:
        parts.append(f"<!-- 人物卡：{card.get('name')} -->\n\n{card.get('md') or ''}\n\n---\n")
    return "\n".join(parts)


def write_cards(directory: Path, cards: list[dict[str, Any]]) -> dict[str, Any]:
    """把卡落到 `<作品>/设定/人物库/`，不覆盖已有卡（已有就写 .new 副本）。"""

    target = Path(directory) / "设定" / "人物库"
    target.mkdir(parents=True, exist_ok=True)
    written: list[str] = []
    skipped: list[str] = []
    for card in cards:
        name = safe_card_name(card.get("name") or "")
        text = ensure_title(name, card.get("md") or "")
        path = target / card_filename(name)
        if path.exists():
            path = target / f"{name}.new.md"
            skipped.append(f"{name}（已存在，写成 {path.name}）")
        path.write_text(text, encoding="utf-8")
        written.append(str(path))
    return {"dir": str(target), "written": written, "skipped": skipped, "count": len(written)}


def try_plugin_save(cards: list[dict[str, Any]], *, base_url: str, book_dir: str,
                    timeout: float = 20.0) -> dict[str, Any]:
    """WriterX 启动时需要它的 webServer 在同一进程里；有 API 就走 API，没有明确报错。"""

    import httpx

    results = []
    root = base_url.rstrip("/") + DEFAULT_PREFIX
    with httpx.Client(timeout=timeout) as client:
        for card in cards:
            name = safe_card_name(card.get("name") or "")
            text = ensure_title(name, card.get("md") or "")
            payload = {"dir": book_dir, "name": name, "text": text, "mode": "create"}
            try:
                response = client.post(f"{root}/api/save", json=payload)
                ok = response.status_code == 200
                body = response.text[:200]
            except Exception as exc:  # noqa: BLE001
                ok, body = False, f"{type(exc).__name__}: {exc}"[:200]
            results.append({"name": name, "ok": ok, "detail": body})
    return {"endpoint": root, "results": results}


def card_meta(card: dict[str, Any]) -> dict[str, Any]:
    """给前端表格用：名字、角色、标签、节数、是否含待确认项。"""

    text = card.get("md") or ""
    _, sections = split_sections(text)
    pending = text.count("[待作者确认]")
    suggestions = text.count("[创作建议]")
    return {
        "name": card.get("name"),
        "role": card.get("role"),
        "identity": (card.get("identity") or "")[:60],
        "sections": len(sections),
        "missingSections": [
            s for s in SECTION_ORDER
            if not any(title.replace("（建议）", "").strip() == s for title, _ in sections)
        ],
        "pending": pending,
        "suggestions": suggestions,
        "chars": len(text),
        "file": card_filename(card.get("name") or ""),
        "degraded": bool(card.get("degraded")),
        "writtenAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }


def compact_profile(profile: dict[str, Any]) -> str:
    return json.dumps(profile, ensure_ascii=False)[:2600]
