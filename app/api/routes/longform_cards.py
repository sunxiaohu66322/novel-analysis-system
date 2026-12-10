"""长篇分析 · 人物卡 / 接口槽位 / 流水线包（后台任务 + 查询）。

路由挂在 /api/v1 下：
    GET  /longform/runs/{id}/cards            卡片状态与元数据
    POST /longform/runs/{id}/cards            生成（后台线程；可用 ?chapters= 限制范围）
    GET  /longform/runs/{id}/cards.json       全部卡（JSON）
    GET  /longform/runs/{id}/cards.md         全部卡（MD 合集，可直接下载）
    GET  /longform/runs/{id}/cards/{name}.md  单张卡
    POST /longform/runs/{id}/cards/export     导出到 WriterX 作品目录（files|api）
    GET  /longform/runs/{id}/slots            接口槽位（刀口）清单
    GET  /longform/runs/{id}/slots.json|.md   同上，下载版
    GET  /longform/runs/{id}/pipeline.json|.md 复写流水线包
    GET  /longform/runs/{id}/model-log        模型调用日志（诊断用）
"""

from __future__ import annotations

import json
import logging
import threading
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy import text

from app.api.dependencies import get_app_settings, get_repository
from app.api.routes.longform import build_longform_client
from app.config import Settings
from app.db.longform_repo import LongformRepo
from app.db.postgres import PostgresRepository
from app.services import run_log
from app.services.longform import character_cards, model_log
from app.services.longform import pipeline_spec
from app.services.longform import schema as lf_schema
from app.services.longform import outline_service as osvc
from app.services.longform import pipeline as lf_pipeline

logger = logging.getLogger(__name__)
router = APIRouter(tags=["longform-cards"])

_JOBS: dict[str, threading.Thread] = {}
_LOCK = threading.Lock()


def _busy(run_id: int, kind: str) -> bool:
    with _LOCK:
        thread = _JOBS.get(f"{kind}:{run_id}")
        return bool(thread and thread.is_alive())


def _spawn(run_id: int, kind: str, engine: Any, settings: Settings, worker) -> None:
    def _target() -> None:
        client = build_longform_client(settings)
        try:
            pipeline = lf_pipeline.LongformPipeline(
                engine=engine, settings=settings, llm_client=client, repo=LongformRepo(engine))
            worker(osvc.OutlineService(repo=pipeline.repo, pipeline=pipeline), pipeline)
        except Exception:  # noqa: BLE001
            logger.exception("longform_cards_job_failed", extra={"run_id": run_id, "kind": kind})
            run_log.log_event("error", f"人物卡/槽位任务失败：{kind}", run_id=run_id)
        finally:
            try:
                client.close()
            except Exception:  # noqa: BLE001
                pass

    with _LOCK:
        _JOBS[f"{kind}:{run_id}"] = threading.Thread(
            target=_target, name=f"longform-{kind}-{run_id}", daemon=True)
        _JOBS[f"{kind}:{run_id}"].start()


def _run_or_404(repository: PostgresRepository, run_id: int) -> dict[str, Any]:
    run = LongformRepo(repository.engine).get_run(run_id)
    if run is None:
        raise HTTPException(404, "run not found")
    return run


def _book(repository: PostgresRepository, book_id: int) -> dict[str, Any]:
    with repository.engine.connect() as connection:
        row = connection.execute(
            text("select id, title, author, current_version from books where id = :id"),
            {"id": book_id},
        ).mappings().first()
    return dict(row) if row else {}


def _cards_dir(settings: Settings, run_id: int) -> Path:
    return Path(settings.data_converted_dir) / "longform" / f"run-{run_id}" / "cards"


def _load_cards(settings: Settings, run_id: int) -> list[dict[str, Any]]:
    path = _cards_dir(settings, run_id) / "cards.json"
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return []
    return data.get("cards") or []


def _save_cards(settings: Settings, run_id: int, payload: dict[str, Any]) -> None:
    target = _cards_dir(settings, run_id)
    target.mkdir(parents=True, exist_ok=True)
    path = target / "cards.json"
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)
    for card in payload.get("cards") or []:
        name = character_cards.safe_card_name(card.get("name") or "")
        file_path = target / character_cards.card_filename(name)
        file_path.write_text(character_cards.ensure_title(name, card.get("md") or ""), encoding="utf-8")


# ------------------------------------------------------------------ 人物卡

def _card_candidates(service: osvc.OutlineService, run_id: int) -> list[dict[str, Any]]:
    chapters, _ = service.chapters(run_id)
    roster: dict[str, dict[str, Any]] = {}
    for chapter in chapters:
        for name in chapter.get("persons") or []:
            record = roster.setdefault(name, {"name": name, "chapters": [], "quotes": [], "roles": []})
            record["chapters"].append(int(chapter.get("chapter") or 0))
            for beat in chapter.get("beats") or []:
                if beat.get("quote") and len(record["quotes"]) < 6:
                    record["quotes"].append(beat["quote"])
    report = (service.pipeline.repo.get_run(run_id) or {}).get("stats") or {}
    l3 = report.get("l3") or {}
    roles = {item.get("name"): item.get("role") for item in (l3.get("castRoles") or [])}
    characters = {item.get("name"): item for item in (l3.get("characters") or [])}
    out = []
    for name, record in roster.items():
        info = characters.get(name) or {}
        out.append({
            "name": name,
            "role": roles.get(name) or ("主角" if not roles and len(record["chapters"]) > len(chapters) * 0.5 else ""),
            "identity": info.get("identity") or "",
            "motive": info.get("motive") or "",
            "chapters": sorted(set(record["chapters"]))[:40],
            "quotes": record["quotes"][:4],
        })
    out.sort(key=lambda item: -len(item["chapters"]))
    return out


@router.get("/longform/runs/{run_id}/cards")
def cards_status(
    run_id: int,
    repository: PostgresRepository = Depends(get_repository),
    settings: Settings = Depends(get_app_settings),
) -> dict[str, Any]:
    _run_or_404(repository, run_id)
    cards = _load_cards(settings, run_id)
    metas = [character_cards.card_meta(card) for card in cards]
    return {
        "runId": run_id,
        "count": len(cards),
        "cards": metas,
        "missingSections": sum(1 for m in metas if m["missingSections"]),
        "pending": sum(m["pending"] for m in metas),
        "running": _busy(run_id, "cards"),
        "dir": str(_cards_dir(settings, run_id)),
    }


@router.post("/longform/runs/{run_id}/cards")
def generate_cards(
    run_id: int,
    limit: int = Query(default=8, ge=1, le=30),
    names: str = Query(default="", description="逗号分隔的人物名；留空按出场频次取前 N 位"),
    repository: PostgresRepository = Depends(get_repository),
    settings: Settings = Depends(get_app_settings),
) -> dict[str, Any]:
    run = _run_or_404(repository, run_id)
    if _busy(run_id, "cards"):
        return {"run_id": run_id, "status": "running"}

    def worker(service: osvc.OutlineService, pipeline: lf_pipeline.LongformPipeline) -> None:
        book = _book(repository, int(run["book_id"]))
        candidates = _card_candidates(service, run_id)
        wanted = {n.strip() for n in names.split(",") if n.strip()}
        picked = [c for c in candidates if c["name"] in wanted] if wanted else candidates[:limit]
        l3 = ((pipeline.repo.get_run(run_id) or {}).get("stats") or {}).get("l3") or {}
        style_hint = "；".join(str(s.get("finding") or "") for s in (l3.get("style") or [])[:3])[:200]
        cards = []
        for item in picked:
            profile = {
                "name": item["name"], "role": item["role"], "identity": item["identity"],
                "motive": item["motive"], "chapters": item["chapters"],
            }
            prompt = prompts_card_user(
                structure=prompts_card_structure(),
                style_hint=style_hint,
                outline_role=f"{item['role'] or '角色'}，出现在第 {'、'.join(map(str, item['chapters'][:12]))} 章",
                profile=json.dumps(profile, ensure_ascii=False),
                quotes="\n".join(f"- {q}" for q in item["quotes"]) or "（无）",
            )
            try:
                raw, *_ = pipeline._call(
                    system=prompts_card_system(), user=prompt,
                    max_tokens=pipeline._max_out_for(pipeline._budget(run), 3000, cap=6000),
                    temperature=0.3, kind="card",
                )
                text_value = raw.get("card") if isinstance(raw, dict) else None
                card = lf_schema.normalize_card(text_value or json.dumps(raw, ensure_ascii=False),
                                                name=item["name"], role=item["role"] or "",
                                                identity=item["identity"] or "")
            except Exception as exc:  # noqa: BLE001
                fallback = lf_schema.card_from_profile(profile)
                fallback["error"] = str(exc)[:200]
                card = fallback
            cards.append(card)
        payload = {
            "schemaVersion": 1, "runId": run_id, "bookTitle": book.get("title") or "",
            "generatedAt": model_log.stamp(), "cards": cards,
        }
        merged = {c["name"]: c for c in _load_cards(settings, run_id)}
        merged.update({c["name"]: c for c in cards})
        payload["cards"] = list(merged.values())
        _save_cards(settings, run_id, payload)
        run_log.log_event("info", f"人物卡已生成 {len(cards)} 张", run_id=run_id)

    _spawn(run_id, "cards", repository.engine, settings, worker)
    return {"run_id": run_id, "status": "running"}


def prompts_card_system() -> str:
    from app.prompts.longform import current as prompts

    return prompts.CARD_SYSTEM


def prompts_card_structure() -> str:
    from app.prompts.longform import current as prompts

    return getattr(prompts, "CARD_STRUCTURE", "")


def prompts_card_user(**kwargs: str) -> str:
    from app.prompts.longform import current as prompts

    return prompts.CARD_USER_TEMPLATE.format(**kwargs)


@router.get("/longform/runs/{run_id}/cards.json")
def cards_json(
    run_id: int,
    repository: PostgresRepository = Depends(get_repository),
    settings: Settings = Depends(get_app_settings),
) -> JSONResponse:
    run = _run_or_404(repository, run_id)
    cards = _load_cards(settings, run_id)
    if not cards:
        raise HTTPException(409, "还没有人物卡，先 POST 生成")
    return JSONResponse({"schemaVersion": 1, "runId": run_id,
                         "bookTitle": _book(repository, int(run["book_id"])).get("title"),
                         "cards": cards})


@router.get("/longform/runs/{run_id}/cards.md", response_class=PlainTextResponse)
def cards_md(
    run_id: int,
    repository: PostgresRepository = Depends(get_repository),
    settings: Settings = Depends(get_app_settings),
) -> PlainTextResponse:
    _run_or_404(repository, run_id)
    cards = _load_cards(settings, run_id)
    if not cards:
        raise HTTPException(409, "还没有人物卡，先 POST 生成")
    return PlainTextResponse(character_cards.render_cards_md(cards),
                             media_type="text/markdown; charset=utf-8")


@router.get("/longform/runs/{run_id}/cards/{name}.md", response_class=PlainTextResponse)
def card_md(
    run_id: int,
    name: str,
    repository: PostgresRepository = Depends(get_repository),
    settings: Settings = Depends(get_app_settings),
) -> PlainTextResponse:
    _run_or_404(repository, run_id)
    path = _cards_dir(settings, run_id) / character_cards.card_filename(name)
    if not path.is_file():
        raise HTTPException(404, "这张卡还没有生成")
    return PlainTextResponse(path.read_text(encoding="utf-8"),
                             media_type="text/markdown; charset=utf-8")


class ExportCardsRequest(BaseModel):
    book_dir: str = Field(min_length=1, description="WriterX 作品目录绝对路径")
    mode: str = Field(default="files", pattern="^(files|api)$")
    base_url: str = "http://127.0.0.1:3876"


@router.post("/longform/runs/{run_id}/cards/export")
def export_cards(
    run_id: int,
    payload: ExportCardsRequest,
    repository: PostgresRepository = Depends(get_repository),
    settings: Settings = Depends(get_app_settings),
) -> dict[str, Any]:
    _run_or_404(repository, run_id)
    cards = _load_cards(settings, run_id)
    if not cards:
        raise HTTPException(409, "还没有人物卡，先 POST 生成")
    book_dir = Path(payload.book_dir)
    if not book_dir.is_dir():
        raise HTTPException(422, f"作品目录不存在：{book_dir}")
    if payload.mode == "api":
        result = character_cards.try_plugin_save(cards, base_url=payload.base_url,
                                                 book_dir=str(book_dir))
    else:
        result = character_cards.write_cards(book_dir, cards)
    run_log.log_event("info", f"人物卡已导出到 {payload.book_dir}（{payload.mode}）", run_id=run_id)
    return {"run_id": run_id, "mode": payload.mode, **result}


# ------------------------------------------------------------------ 接口槽位

def _load_slots(settings: Settings, run_id: int) -> dict[str, Any] | None:
    path = Path(settings.data_converted_dir) / "longform" / f"run-{run_id}" / "slots.json"
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None


def _build_slots(service: osvc.OutlineService, run_id: int) -> dict[str, Any]:
    chapters, _ = service.chapters(run_id)
    data = []
    for chapter in chapters:
        entries = []
        for slot in chapter.get("slots") or []:
            entries.append({"source": "l1", **slot})
        for index, beat in enumerate(chapter.get("beats") or []):
            text_value = str(beat.get("quote") or "")
            if any(k in text_value for k in ("夜晚", "窗", "灯", "呼吸", "肌肤")) and not entries:
                entries.append({
                    "source": "heuristic", "type": "疑似刀口", "where": f"第{index + 1}个节拍",
                    "original": text_value[:40], "writeHere": "原文可能一笔带过，复写可在此展开",
                    "length": 0,
                })
        if entries:
            data.append({"chapter": int(chapter.get("chapter") or 0),
                         "title": chapter.get("title") or "",
                         "adultNote": chapter.get("adultNote") or "",
                         "slots": entries})
    from collections import Counter

    types = Counter(item["type"] for row in data for item in row["slots"])
    return {
        "schemaVersion": 1, "runId": run_id, "generatedAt": model_log.stamp(),
        "summary": {"chapters": len(data), "slots": sum(len(r["slots"]) for r in data),
                    "byType": dict(types)},
        "chapters": data,
    }


@router.get("/longform/runs/{run_id}/slots")
def slots_json_api(
    run_id: int,
    repository: PostgresRepository = Depends(get_repository),
    settings: Settings = Depends(get_app_settings),
) -> dict[str, Any]:
    _run_or_404(repository, run_id)
    return _load_slots(settings, run_id) or {"runId": run_id, "generated": False,
                                              "hint": "调用 GET /slots.json 生成一次"}


@router.get("/longform/runs/{run_id}/slots.json")
def slots_json(
    run_id: int,
    repository: PostgresRepository = Depends(get_repository),
    settings: Settings = Depends(get_app_settings),
) -> JSONResponse:
    _run_or_404(repository, run_id)
    cached = _load_slots(settings, run_id)
    if cached:
        return JSONResponse(cached)
    client = build_longform_client(settings)
    try:
        pipeline = lf_pipeline.LongformPipeline(engine=repository.engine, settings=settings,
                                               llm_client=client, repo=LongformRepo(repository.engine))
        data = _build_slots(osvc.OutlineService(repo=pipeline.repo, pipeline=pipeline), run_id)
    finally:
        client.close()
    target = Path(settings.data_converted_dir) / "longform" / f"run-{run_id}" / "slots.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return JSONResponse(data)


@router.get("/longform/runs/{run_id}/slots.md", response_class=PlainTextResponse)
def slots_md(
    run_id: int,
    repository: PostgresRepository = Depends(get_repository),
    settings: Settings = Depends(get_app_settings),
) -> PlainTextResponse:
    data = slots_json(run_id, repository, settings)
    body = json.loads(bytes(data.body).decode("utf-8"))
    lines = [f"# run #{run_id} 接口槽位（刀口）", "",
             f"- 章数 {body['summary']['chapters']} · 槽位 {body['summary']['slots']} · "
             f"类型 {body['summary']['byType']}", ""]
    for row in body["chapters"]:
        lines.append(f"## 第{row['chapter']}章 {row.get('title') or ''}（{row.get('adultNote') or '无标注'}）")
        for slot in row["slots"]:
            lines.append(f"- [{slot.get('type')}] {slot.get('where')}：原文 {slot.get('original')} → "
                         f"写入 {slot.get('writeHere')}（约 {slot.get('length')} 字）")
        lines.append("")
    return PlainTextResponse("\n".join(lines), media_type="text/markdown; charset=utf-8")


# ------------------------------------------------------------------ 流水线包

def _pipeline_payload(repository: PostgresRepository, settings: Settings, run_id: int) -> dict[str, Any]:
    run = _run_or_404(repository, run_id)
    client = build_longform_client(settings)
    try:
        pipeline = lf_pipeline.LongformPipeline(engine=repository.engine, settings=settings,
                                               llm_client=client, repo=LongformRepo(repository.engine))
        service = osvc.OutlineService(repo=pipeline.repo, pipeline=pipeline)
        outline = osvc.load(settings.data_converted_dir, f"run-{run_id}", "outline.json") or {}
        beats = osvc.load(settings.data_converted_dir, f"run-{run_id}", "beats.json") or {}
        chapters, _ = service.chapters(run_id)
        beats_by_chapter = {int(b.get("chapter") or 0): b for b in (beats.get("chapters") or [])}
        beat_items = [
            {"chapter": number, "beats": beats_by_chapter.get(number) or {},
             "context": osvc.stage_context(chapters, number), "cardRef": []}
            for number in sorted(beats_by_chapter)
        ]
        export_meta = (run.get("stats") or {}).get("export") or {}
        style_path = Path(export_meta.get("zip") or "").parent / "style-analysis.json"
        style = {}
        if style_path.is_file():
            try:
                style = json.loads(style_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                style = {}
        payload = pipeline_spec.assemble(
            book=_book(repository, int(run["book_id"])), run=run,
            report=(run.get("stats") or {}).get("l3") or {}, style=style,
            outline=(outline or {}).get("outline") or {}, beats=beat_items,
            cards=_load_cards(settings, run_id),
        )
        saved = pipeline_spec.save(settings.data_converted_dir, run_id, payload)
    finally:
        client.close()
    return {"payload": payload, "saved": saved}


@router.get("/longform/runs/{run_id}/pipeline.json")
def pipeline_json(
    run_id: int,
    repository: PostgresRepository = Depends(get_repository),
    settings: Settings = Depends(get_app_settings),
) -> JSONResponse:
    return JSONResponse(_pipeline_payload(repository, settings, run_id)["payload"])


@router.get("/longform/runs/{run_id}/pipeline.md", response_class=PlainTextResponse,
            response_model=None)
def pipeline_md(
    run_id: int,
    repository: PostgresRepository = Depends(get_repository),
    settings: Settings = Depends(get_app_settings),
) -> Any:
    result = _pipeline_payload(repository, settings, run_id)
    path = Path(result["saved"]["md"])
    if path.is_file():
        return FileResponse(path, media_type="text/markdown; charset=utf-8",
                            filename=f"pipeline-{run_id}.md")
    return PlainTextResponse(pipeline_spec.render_md(result["payload"]),
                             media_type="text/markdown; charset=utf-8")


# ------------------------------------------------------------------ 模型日志

@router.get("/longform/model-log")
def model_log_tail(
    limit: int = Query(default=80, ge=1, le=500),
    settings: Settings = Depends(get_app_settings),
) -> dict[str, Any]:
    entries = model_log.tail(settings.data_converted_dir, limit=limit)
    return {
        "summary": model_log.summarize(entries),
        "slowest": model_log.slowest(entries),
        "entries": entries,
        "configured": {"base_url": settings.llm_base_url, "model": settings.llm_model,
                       "timeout": settings.llm_timeout_seconds},
    }