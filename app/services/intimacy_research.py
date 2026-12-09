from __future__ import annotations

import hashlib
import logging
import re
from typing import Any, Iterable

from app.clients.llm_client import JsonLLMClient, LLMRequestOptions
from app.config import Settings
from app.db import intimacy_repo as repo
from app.db import technique_repo
from app.prompts.intimacy import v1 as prompt
from app.services.style_fingerprint import chapter_metrics
from app.utils.text import bounded_sample

logger = logging.getLogger(__name__)

"""成人亲密性爱系 · 场景研究引擎（V3.0 阶段 I3 / I4）。

与文戏的关系：文戏走章级档案 + 全书综合；武戏走这里，单独成研究单位，
每条结论都落 evidence，可回溯到具体句子。

流程：
    场景 → 候选粗筛（词面） → 十二轨精读（模型） → 程序指标（Python）
         → 场景研究档案落库 → 候选技法卡（draft，待人工验证升级）

粗筛故意放宽：漏掉一场戏的代价高于多看一场。模型判定不是亲密戏时，
档案标记 status='skipped' 直接丢弃，不写库。
"""

# 词面粗筛。宁宽勿窄：只用来决定"要不要送去精读"，不做任何过滤判定。
_INTIMACY_HINTS = (
    "吻", "唇", "舌", "颈", "锁骨", "胸", "乳", "腰", "腹", "臀", "腿", "大腿",
    "肌肤", "体温", "呼吸", "喘", "呻吟", "颤", "湿", "汗", "热", "烫",
    "脱", "解开", "扣子", "拉链", "衣", "裙", "内衣", "裸", "赤裸", "光",
    "压", "抱", "搂", "贴", "摩", "蹭", "抚", "揉", "捏", "咬", "吮",
    "床", "被", "枕", "浴室", "淋浴", "沙发", "车里", "洗手台", "镜",
    "进", "入", "顶", "深处", "里面", "下面", "那里", "私处", "腿间",
    "高潮", "失神", "空白", "抖", "抓紧", "指甲", "腰窝", "肚子",
)

_SENTENCE = re.compile(r"[^。！？!?…]+[。！？!?…]+|[^。！？!?…]+$")


def looks_like_intimacy(text: str, *, min_hits: int = 6) -> tuple[bool, list[str]]:
    """Cheap lexical prefilter. Returns (is_candidate, hit_terms)."""

    hits = [word for word in _INTIMACY_HINTS if word in text]
    # 短场景少量命中就够；长场景按密度看
    density_gate = min_hits if len(text) < 1500 else max(min_hits, len(text) // 400)
    return (len(hits) >= density_gate), hits


def _clip(text: str, settings: Settings) -> str:
    limit = int(getattr(settings, "distill_max_input_chars", 8000) or 8000)
    if len(text) <= limit:
        return text
    return bounded_sample(
        text,
        head_chars=limit // 2,
        middle_chars=0,
        tail_chars=limit - limit // 2,
        max_chars=limit,
    )


def _as_list(value: Any, limit: int = 12) -> list[Any]:
    if isinstance(value, str):
        value = [value] if value.strip() else []
    if not isinstance(value, list):
        return []
    return [item for item in value if item not in (None, "", [], {})][:limit]


def _as_str(value: Any, limit: int = 800) -> str:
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


def _slug(name: str, scene_id: int | None) -> str:
    digest = hashlib.sha1(f"{name}|{scene_id}".encode("utf-8")).hexdigest()[:8]
    ascii_part = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:24]
    return f"intimacy-{ascii_part or 'device'}-{digest}"


def _sentence_quotes(text: str, limit: int = 40) -> list[str]:
    return [s.strip() for s in _SENTENCE.findall(text) if 6 <= len(s.strip()) <= limit]


class IntimacyResearcher:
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

    def _call(self, *, system: str, user: str, max_tokens: int = 2600) -> dict[str, Any]:
        options = LLMRequestOptions(
            model=None,
            temperature=0.25,
            max_tokens=max_tokens,
            reasoning_effort=None,
            timeout_seconds=float(self.settings.llm_timeout_seconds),
            max_retries=1,
            json_response_format=True,
        )
        return self.llm.request_json_with_options(
            system_prompt=system, user_prompt=user, options=options,
        )

    # --------------------------------------------------------------- per scene

    def research_scene(
        self,
        scene: dict[str, Any],
        *,
        book_title: str,
        known_characters: Iterable[str] | None = None,
    ) -> dict[str, Any] | None:
        text = str(scene.get("text") or "")
        if not text.strip():
            return None

        metrics = chapter_metrics(text)
        metrics["intimacy_hit_terms"] = len(looks_like_intimacy(text)[1])

        raw = self._call(
            system=prompt.SYSTEM_PROMPT,
            user=prompt.build_user_prompt(
                scene_text=_clip(text, self.settings),
                book_title=book_title,
                chapter_index=_as_int(scene.get("chapter_start_index")),
                scene_index=_as_int(scene.get("scene_index_in_book")),
                metrics=metrics,
                known_characters=list(known_characters or []),
            ),
        )

        types = [t for t in _as_list(raw.get("intimacy_types"), 6) if t in prompt.INTIMACY_TYPES]
        if not types:
            # 模型认为不是亲密戏：不落库，避免噪声档案
            logger.info("intimacy_skipped_not_intimacy", extra={"scene_id": scene.get("id")})
            return None

        tracks = raw.get("tracks") or {}
        if not isinstance(tracks, dict):
            tracks = {}
        tracks = {k: _as_str(v, 900) for k, v in tracks.items() if _as_str(v, 900)}

        chapter_id = _as_int(scene.get("chapter_id"))
        scene_id = _as_int(scene.get("id"))
        sentences = _sentence_quotes(text)

        devices: list[dict[str, Any]] = []
        evidence: list[dict[str, Any]] = []
        for item in _as_list(raw.get("devices"), 8):
            if not isinstance(item, dict):
                continue
            quote = _as_str(item.get("evidence"), 60)
            # 引文必须逐字出现在原文，否则这条发现不成立（宁可丢掉）
            if not quote or quote not in text:
                if quote:
                    logger.warning("intimacy_device_bad_quote", extra={
                        "scene_id": scene_id, "quote": quote[:40],
                    })
                continue
            track = _as_str(item.get("track"), 30)
            devices.append({
                "name": _as_str(item.get("name"), 40),
                "track": track,
                "problem": _as_str(item.get("problem"), 120),
                "mechanism": _as_str(item.get("mechanism"), 400),
                "trigger": _as_str(item.get("trigger"), 200),
                "contraindication": _as_str(item.get("contraindication"), 200),
                "evidence": quote,
                "confidence": _as_str(item.get("confidence"), 20) or "inferred",
            })
            evidence.append({
                "chapter_id": chapter_id,
                "scene_id": scene_id,
                "chapter_index": _as_int(scene.get("chapter_start_index")),
                "quote": quote,
                "track": track,
            })
            # 引文兜底：若给的短引在原文找不到位置，补一条同轨句子避免空证据
            if not sentences:
                break

        payload = {
            "book_id": _as_int(scene.get("book_id")),
            "scene_id": scene_id,
            "chapter_start_index": _as_int(scene.get("chapter_start_index")),
            "chapter_end_index": _as_int(scene.get("chapter_end_index")),
            "intimacy_types": types,
            "explicitness": max(0, min(5, _as_int(raw.get("explicitness")))),
            "char_count": len(text),
            "tracks": tracks,
            "devices": devices,
            "evidence": evidence,
            "metrics": metrics,
            "source_type": "model",
            "source_model": getattr(self.llm, "model", "") or "",
            "prompt_version": prompt.PROMPT_VERSION,
            "content_hash": repo.content_hash(
                text, prompt.PROMPT_VERSION, getattr(self.llm, "model", "") or "",
            ),
            "status": "ready",
        }
        payload["_raw_tail"] = _as_str(raw.get("metrics_comment"), 300)
        return payload

    # ------------------------------------------------------------------- run

    def run(
        self,
        *,
        book_id: int,
        limit: int | None = None,
        promote_cards: bool = True,
        known_characters: Iterable[str] | None = None,
    ) -> dict[str, Any]:
        """Scan one book's scenes for intimacy research.

        Idempotent: the same scene text + prompt version + model produces the
        same content_hash, so re-running updates the row instead of duplicating.
        """

        book = repo_book(self.engine, book_id) or {}
        book_title = str(book.get("title") or f"book-{book_id}")
        scenes = repo.list_candidate_scenes(self.engine, book_id)

        stats = {"scenes": len(scenes), "candidates": 0, "researched": 0,
                 "skipped": 0, "failed": 0, "devices": 0, "cards": 0}
        done = 0
        for scene in scenes:
            text = str(scene.get("text") or "")
            flagged = bool(scene.get("intimacy_flags"))
            is_candidate, _hits = looks_like_intimacy(text)
            if not (flagged or is_candidate):
                continue
            stats["candidates"] += 1
            if limit is not None and done >= limit:
                break
            done += 1
            try:
                payload = self.research_scene(
                    scene, book_title=book_title, known_characters=known_characters,
                )
            except Exception as exc:  # noqa: BLE001 - one bad scene must not kill the scan
                stats["failed"] += 1
                logger.warning("intimacy_scene_failed", extra={
                    "scene_id": scene.get("id"), "error": str(exc)[:200],
                })
                continue
            if payload is None:
                stats["skipped"] += 1
                continue
            stats["researched"] += 1
            stats["devices"] += len(payload["devices"])
            repo.save_profile(self.engine, payload)
            if promote_cards and payload["devices"]:
                stats["cards"] += self._promote(payload, book_id=book_id)

        logger.info("intimacy_scan_done", extra={"book_id": book_id, **stats})
        return stats

    # ---------------------------------------------------------- card promotion

    def _promote(self, payload: dict[str, Any], *, book_id: int) -> int:
        """Turn validated devices into draft technique cards.

        Cards land as `draft` with source_type='model' — that column is what
        keeps automated discoveries distinguishable from the hand-written seed
        cards, which was the exact gap the V2 report papered over.
        """

        inserted = 0
        for device in payload["devices"]:
            if not device.get("evidence"):
                continue
            locations = [{
                "chapter_id": ev["chapter_id"],
                "scene_id": ev["scene_id"],
                "quote": ev["quote"],
            } for ev in payload["evidence"] if ev.get("quote") == device["evidence"]]
            if not locations:
                continue
            card = {
                "technique_id": _slug(device["name"], payload.get("scene_id")),
                "technique_name": device["name"],
                "target_department": "intimacy",
                "layer": "scene",
                "scene_types": payload.get("intimacy_types") or [],
                "source_book_id": book_id,
                "source_book_ids": [book_id],
                "source_version": None,
                "source_type": "model",
                "source_model": payload.get("source_model") or "",
                "prompt_version": payload.get("prompt_version") or "",
                "evidence_locations": locations,
                "problem_to_solve": device.get("problem") or "",
                "narrative_purpose": device.get("trigger") or "",
                "mechanism": device.get("mechanism") or "",
                "trigger_conditions": [device["trigger"]] if device.get("trigger") else [],
                "contraindications": (
                    [device["contraindication"]] if device.get("contraindication") else []
                ),
                "confidence": "observed",
                "inference_confidence": (
                    "inferred" if device.get("confidence") == "inferred" else "observed"
                ),
                "validation_status": "draft",
            }
            try:
                technique_repo.upsert_card(self.engine, card)
                inserted += 1
            except Exception as exc:  # noqa: BLE001 - a bad quote must not abort the book
                logger.warning("intimacy_card_rejected", extra={
                    "technique": device["name"], "error": str(exc)[:200],
                })
        return inserted


def repo_book(engine: Any, book_id: int) -> dict[str, Any] | None:
    from sqlalchemy import text

    with engine.connect() as connection:
        row = connection.execute(
            text("select id, title, author from books where id = :book_id"),
            {"book_id": book_id},
        ).first()
    return dict(row._mapping) if row else None
