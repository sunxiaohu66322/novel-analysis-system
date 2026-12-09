from __future__ import annotations

import json
import logging
from collections import defaultdict
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from app.services.schema import MappedAnnotation, SceneAnnotation
from app.utils.errors import NovelRagError

logger = logging.getLogger(__name__)


class TagMappingError(NovelRagError):
    pass


# 模型常见越界写法 -> 词表规范键。只影响"归一到哪"，不改变合法值集合。
_ALIASES: dict[str, dict[str, str]] = {
    "narrative_func": {
        "foreshadow": "foreshadowing",
        "setup": "foreshadowing",
        "climax": "climax",
        "turning_point": "turn",
        "transition": "transition",
        "exposition": "exposition",
        "resolution": "ending",
        "hook": "hook",
    },
}


class TagVocabulary:
    """Maps display expressions to canonical tags by namespace."""

    def __init__(self, rows: Iterable[Mapping[str, Any]]) -> None:
        self._mapping: dict[str, dict[str, str]] = defaultdict(dict)
        self.canonical: dict[str, set[str]] = defaultdict(set)
        self.rows = [dict(row) for row in rows]
        for row in self.rows:
            namespace = str(row["namespace"])
            canonical = str(row["canonical_key"])
            display = str(row["display_name"])
            if row.get("status", "active") != "active":
                continue
            self._mapping[namespace][display] = canonical
            self._mapping[namespace][canonical] = canonical
            self.canonical[namespace].add(canonical)

    @classmethod
    def from_json(cls, path: Path) -> "TagVocabulary":
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(payload, list):
            raise TagMappingError("tag vocabulary JSON must be a list")
        return cls(payload)

    def map_name(self, namespace: str, value: str) -> str | None:
        return self._mapping.get(namespace, {}).get(value.strip())

    def map_fuzzy(self, namespace: str, value: str) -> str | None:
        """词表外值的就近归一。

        模型偶尔会造词（实测 "foreshadow" 不在 narrative_func 词表里）。
        直接抛错会把整本书判死：295 条里 1 条越界 -> book.status=failed
        -> 蒸馏和长篇分析全停。0.34% 不该放大成 100% 失败。

        顺序：完全匹配 -> 小写/去空格匹配 -> 包含匹配 -> 别名表。
        """
        raw = str(value or "").strip()
        if not raw:
            return None
        exact = self.map_name(namespace, raw)
        if exact:
            return exact
        table = self._mapping.get(namespace, {})
        if not table:
            return None
        low = raw.lower().replace(" ", "_")
        for k, v in table.items():
            if k.lower().replace(" ", "_") == low:
                return v
        # 别名：模型常用的近义写法 -> 词表里的规范键
        alias = _ALIASES.get(namespace, {})
        if low in alias:
            return table.get(alias[low])
        # 包含关系：谁包含谁（至少 4 个字符，避免 "a" 命中一切）
        for k, v in table.items():
            kl = k.lower().replace(" ", "_")
            if len(kl) >= 4 and (kl in low or low in kl):
                return v
        return None

    def map_many(self, namespace: str, values: Iterable[str]) -> list[str]:
        result: list[str] = []
        for value in values:
            canonical = self.map_name(namespace, value)
            if canonical and canonical not in result:
                result.append(canonical)
        return result

    def map_many_fuzzy(self, namespace: str, values: Iterable[str]) -> list[str]:
        """map_many 的宽松版：越界值先归一，归不了就丢弃（多值字段丢一个不致命）。"""
        result: list[str] = []
        for value in values:
            canonical = self.map_fuzzy(namespace, value)
            if canonical and canonical not in result:
                result.append(canonical)
        return result

    def display_values(self, values: Iterable[str]) -> list[str]:
        result: list[str] = []
        for value in values:
            normalized = str(value).strip()
            if normalized and normalized not in result:
                result.append(normalized)
        return result

    def prompts_for(self, namespace: str) -> list[str]:
        values = [
            str(row["canonical_key"])
            for row in self.rows
            if row["namespace"] == namespace and row.get("status", "active") == "active"
        ]
        return sorted(set(values))

    def map_annotation(self, annotation: SceneAnnotation) -> MappedAnnotation:
        narrative_func = self.map_fuzzy("narrative_func", annotation.narrative_func)
        if not narrative_func:
            # 兜底：拿词表里第一个合法值，把原值留在 meta_json 里。
            # 宁可有一条标注的叙事功能不够准，也不要让整本书因为 1/295 停摆。
            pool = sorted(self.canonical.get("narrative_func") or ())
            narrative_func = pool[0] if pool else "other"
            logger.warning(
                "narrative_func 越界已兜底: raw=%r -> %r",
                annotation.narrative_func, narrative_func,
            )

        return MappedAnnotation(
            summary=annotation.summary.strip(),
            style_summary=annotation.style_summary.strip(),
            usage_hint=annotation.usage_hint.strip(),
            scene_type=self.map_many_fuzzy("scene_type", annotation.scene_type),
            scene_type_display=self.display_values(annotation.scene_type),
            technique=self.map_many_fuzzy("technique", annotation.technique),
            technique_display=self.display_values(annotation.technique),
            style_tags=self.map_many_fuzzy("style", annotation.style_tags),
            style_tags_display=self.display_values(annotation.style_tags),
            emotion_tags=self.map_many_fuzzy("emotion", annotation.emotion_tags),
            emotion_tags_display=self.display_values(annotation.emotion_tags),
            key_images=self.map_many_fuzzy("image", annotation.key_images),
            key_images_display=self.display_values(annotation.key_images),
            narrative_func=narrative_func,
            meta_json=annotation.model_dump(),
        )
