from __future__ import annotations

import json
import logging
import threading
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from sqlalchemy import text

from app.api.dependencies import get_app_settings, get_repository
from app.clients.llm_client import build_llm_client
from app.config import Settings
from app.db.longform_repo import LongformRepo
from app.db.postgres import PostgresRepository
from app.prompts import longform as prompts
from app.services import run_log
from app.services.longform import export as lf_export
from app.services.longform import pipeline as lf_pipeline
from app.services.longform.pipeline import discover_endpoints
from app.services.longform.tokens import (
    TokenCounter,
    model_fingerprint,
    probe_runtime,
    usable_prompt_budget,
)

logger = logging.getLogger(__name__)
router = APIRouter(tags=["longform"])

# 端点探测缓存：每次探测都要打真实请求，页面 5 秒一刷会把模型打死
_RUNTIME_CACHE: dict[str, Any] = {"at": 0.0, "value": None}
_RUNTIME_TTL = 300.0


def cached_runtime(settings) -> dict[str, Any]:
    import time as _time

    now = _time.time()
    if _RUNTIME_CACHE["value"] is None or now - _RUNTIME_CACHE["at"] > _RUNTIME_TTL:
        _RUNTIME_CACHE["value"] = probe_runtime(settings.llm_base_url)
        _RUNTIME_CACHE["at"] = now
    return _RUNTIME_CACHE["value"]


def build_longform_client(settings: Settings) -> Any:
    """长篇分析可以单独指一个端点；没指就复用主 LLM。"""

    base = (getattr(settings, "longan_llm_base_url", "") or "").strip()
    if base:
        override = settings.model_copy(update={
            "llm_base_url": base,
            "llm_model": (getattr(settings, "longan_llm_model", "") or settings.llm_model),
            "llm_api_key": getattr(settings, "longan_llm_api_key", settings.llm_api_key),
        })
        return build_llm_client(override)
    return build_llm_client(settings)


def _pipeline(engine: Any, settings: Settings) -> lf_pipeline.LongformPipeline:
    client = build_longform_client(settings)
    return lf_pipeline.LongformPipeline(
        engine=engine, settings=settings, llm_client=client,
        repo=LongformRepo(engine),
    )


def _start_thread(run_id: int, engine: Any, settings: Settings) -> None:
    if lf_pipeline.is_running(run_id):
        return

    def _target() -> None:
        pipeline = _pipeline(engine, settings)
        try:
            pipeline.run(run_id)
        finally:
            try:
                pipeline.llm.close()
            except Exception:  # noqa: BLE001
                pass

    thread = threading.Thread(target=_target, name=f"longform-run-{run_id}", daemon=True)
    lf_pipeline.register_thread(run_id, thread)
    thread.start()


def _payload(engine: Any, run: dict[str, Any]) -> dict[str, Any]:
    repo = LongformRepo(engine)
    batches = repo.list_batches(int(run["id"]))
    summaries = repo.list_summaries(int(run["id"]), 2) + repo.list_summaries(int(run["id"]), 3)
    return {
        "run": run,
        "batches": batches,
        "summaries": summaries,
        "coverage": run.get("coverage"),
        "stats": run.get("stats") or {},
    }


@router.get("/longform/model")
def longform_model(settings: Settings = Depends(get_app_settings)) -> dict[str, Any]:
    """读取 llama.cpp 真实运行参数（不假设宣传上下文等于可用上下文）。"""

    runtime = cached_runtime(settings)
    summary = runtime.get("summary") or {}
    budget = usable_prompt_budget(
        int(summary.get("n_ctx") or 0),
        max_input_tokens=int(getattr(settings, "longan_max_input_tokens", 4096)),
        max_output_tokens=int(getattr(settings, "longan_max_output_tokens", 2000)),
        safety_margin=float(getattr(settings, "longan_safety_margin", 0.15)),
    )
    counter = TokenCounter(settings.llm_base_url)
    sample = "统计口径校验：这一段中文用来确认 /tokenize 可用。"
    sample_tokens = counter.count(sample)
    return {
        "runtime": runtime,
        "budget": budget,
        "fingerprint": model_fingerprint(summary),
        "tokenizer": counter.info(),
        "token_sample": {"text": sample, "tokens": sample_tokens},
        "endpoints": [
            {k: v for k, v in item.items() if k != "models"}
            for item in discover_endpoints(settings)
        ],
        "configured": {
            "llm_base_url": settings.llm_base_url,
            "llm_model": settings.llm_model,
            "longan_llm_base_url": getattr(settings, "longan_llm_base_url", ""),
        },
    }


@router.get("/books/{book_id}/longform")
def book_longform(
    book_id: int,
    repository: PostgresRepository = Depends(get_repository),
) -> dict[str, Any]:
    run = LongformRepo(repository.engine).latest_run(book_id)
    if run is None:
        raise HTTPException(404, "这本书还没有长篇分析任务")
    return _payload(repository.engine, run)


@router.post("/books/{book_id}/longform/start")
def start_longform(
    book_id: int,
    force: bool = Query(default=False),
    max_input_tokens: int | None = Query(default=None, ge=512, le=200000),
    max_output_tokens: int | None = Query(default=None, ge=256, le=32000),
    repository: PostgresRepository = Depends(get_repository),
    settings: Settings = Depends(get_app_settings),
) -> dict[str, Any]:
    repo = LongformRepo(repository.engine)
    book = repository.get_book(book_id)
    if book is None:
        raise HTTPException(404, "book not found")
    with repository.engine.connect() as connection:
        chapters = connection.execute(
            text("select count(*) from chapters where book_id = :id"), {"id": book_id},
        ).scalar_one()
    if not int(chapters or 0):
        raise HTTPException(409, "这本书还没有章节文本，先完成索引再分析")

    latest = repo.latest_run(book_id)
    if latest is not None and latest.get("status") in {"running", "paused"} and not force:
        if lf_pipeline.is_running(int(latest["id"])):
            return {"run": latest, "started": False, "reason": "已有任务在跑"}

    # 探测抖动（模型忙时 /props 超时）不能改变缓存键：
    # 拿不到 model_path 就沿用这本书上一次 run 的模型指纹。
    def _stable_model(summary: dict, latest_run: dict | None) -> tuple[str, str]:
        if summary.get("model_path"):
            return (
                str(summary.get("model_alias") or settings.llm_model),
                model_fingerprint(summary),
            )
        if latest_run and latest_run.get("model_fingerprint"):
            return (str(latest_run.get("model") or settings.llm_model),
                    str(latest_run["model_fingerprint"]))
        return (settings.llm_model, model_fingerprint({"model_path": settings.llm_model}))

    runtime = probe_runtime(settings.llm_base_url)
    summary = runtime.get("summary") or {}
    ctx_size = int(summary.get("n_ctx") or 0)
    in_tokens = int(max_input_tokens or getattr(settings, "longan_max_input_tokens", 4096))
    out_tokens = int(max_output_tokens or getattr(settings, "longan_max_output_tokens", 2000))
    margin = float(getattr(settings, "longan_safety_margin", 0.15))
    budget = usable_prompt_budget(
        ctx_size, max_input_tokens=in_tokens,
        max_output_tokens=out_tokens, safety_margin=margin,
    )
    if budget["max_prompt"] < 512:
        raise HTTPException(
            409,
            f"当前上下文 {ctx_size} 装不下输入 {in_tokens} + 输出 {out_tokens} + 余量；"
            "请调低 max_input_tokens / max_output_tokens，或重启 llama-server 加大 -c",
        )

    model_name, fingerprint = _stable_model(summary, latest)
    run_id = repo.create_run(
        book_id=book_id,
        version=int(book.get("current_version") or 1),
        source_hash=str(book.get("source_sha256") or ""),
        source_path=str(book.get("source_path") or ""),
        line_source="source_file",
        model=model_name,
        model_fingerprint=fingerprint,
        prompt_version=prompts.current.PROMPT_VERSION,
        ctx_size=ctx_size,
        max_input_tokens=in_tokens,
        max_output_tokens=out_tokens,
        safety_margin=margin,
        temperature=float(getattr(settings, "longan_temperature", 0.25)),
    )
    repo.merge_stats(run_id, {
        "budget": budget,
        "runtime": summary,
        "unsupported": runtime.get("unsupported"),
    })
    _start_thread(run_id, repository.engine, settings)
    run_log.log_event("info", f"长篇分析已启动 · run {run_id}", book_id=book_id, run_id=run_id)
    return {"run": repo.get_run(run_id), "started": True, "budget": budget}


@router.get("/longform/runs/{run_id}")
def get_run(
    run_id: int,
    repository: PostgresRepository = Depends(get_repository),
) -> dict[str, Any]:
    repo = LongformRepo(repository.engine)
    run = repo.get_run(run_id)
    if run is None:
        raise HTTPException(404, "run not found")
    payload = _payload(repository.engine, run)
    payload["running"] = lf_pipeline.is_running(run_id)
    return payload


@router.post("/longform/runs/{run_id}/pause")
def pause_run(run_id: int, repository: PostgresRepository = Depends(get_repository)) -> dict[str, Any]:
    repo = LongformRepo(repository.engine)
    if repo.get_run(run_id) is None:
        raise HTTPException(404, "run not found")
    repo.set_status(run_id, "paused", stage="paused")
    return {"run_id": run_id, "status": "paused"}


@router.post("/longform/runs/{run_id}/resume")
def resume_run(
    run_id: int,
    repository: PostgresRepository = Depends(get_repository),
    settings: Settings = Depends(get_app_settings),
) -> dict[str, Any]:
    repo = LongformRepo(repository.engine)
    run = repo.get_run(run_id)
    if run is None:
        raise HTTPException(404, "run not found")
    recovered = repo.reset_running(run_id)
    with repository.engine.begin() as connection:
        connection.execute(
            text("update longform_summaries set status = 'pending', updated_at = now() "
                 "where run_id = :id and status = 'running'"),
            {"id": run_id},
        )
    repo.set_status(run_id, "running", stage=run.get("stage") or "map")
    _start_thread(run_id, repository.engine, settings)
    return {"run_id": run_id, "status": "running", "recovered": recovered,
            "running": lf_pipeline.is_running(run_id)}


@router.post("/longform/runs/{run_id}/cancel")
def cancel_run(run_id: int, repository: PostgresRepository = Depends(get_repository)) -> dict[str, Any]:
    repo = LongformRepo(repository.engine)
    if repo.get_run(run_id) is None:
        raise HTTPException(404, "run not found")
    repo.set_status(run_id, "cancelled", stage="cancelled", finished=False)
    return {"run_id": run_id, "status": "cancelled"}


@router.post("/longform/runs/{run_id}/retry-failed")
def retry_failed(
    run_id: int,
    repository: PostgresRepository = Depends(get_repository),
    settings: Settings = Depends(get_app_settings),
) -> dict[str, Any]:
    repo = LongformRepo(repository.engine)
    if repo.get_run(run_id) is None:
        raise HTTPException(404, "run not found")
    with repository.engine.begin() as connection:
        result = connection.execute(
            text("update longform_batches set status = 'pending', error = '', attempts = 0, "
                 "updated_at = now() where run_id = :id and status = 'failed' returning id"),
            {"id": run_id},
        ).scalars().all()
    repo.set_status(run_id, "running", stage="map")
    _start_thread(run_id, repository.engine, settings)
    return {"run_id": run_id, "requeued": len(result)}


@router.get("/longform/runs/{run_id}/report.md", response_class=PlainTextResponse)
def get_report(run_id: int, repository: PostgresRepository = Depends(get_repository)) -> PlainTextResponse:
    run = LongformRepo(repository.engine).get_run(run_id)
    if run is None:
        raise HTTPException(404, "run not found")
    report_md = (run.get("stats") or {}).get("report_md")
    if not report_md:
        raise HTTPException(409, "这本书的报告还没生成（全书汇总未完成）")
    return PlainTextResponse(
        report_md, media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="longform-{run_id}.md"'},
    )


@router.get("/longform/runs/{run_id}/progress.json")
def get_progress(run_id: int, repository: PostgresRepository = Depends(get_repository)) -> JSONResponse:
    repo = LongformRepo(repository.engine)
    run = repo.get_run(run_id)
    if run is None:
        raise HTTPException(404, "run not found")
    payload = lf_export.progress_payload(
        run, repo.list_batches(run_id),
        repo.list_summaries(run_id, 2) + repo.list_summaries(run_id, 3),
    )
    return JSONResponse(payload)


@router.get("/longform/runs/{run_id}/search")
def search_evidence(
    run_id: int,
    q: str = Query(min_length=1, max_length=60),
    limit: int = Query(default=20, ge=1, le=100),
    repository: PostgresRepository = Depends(get_repository),
) -> dict[str, Any]:
    """证据复核：在本书章节正文里做全文检索（辅助功能，不替代全文分析）。"""

    repo = LongformRepo(repository.engine)
    run = repo.get_run(run_id)
    if run is None:
        raise HTTPException(404, "run not found")
    with repository.engine.connect() as connection:
        rows = connection.execute(
            text(
                "select chapter_index, title, raw_text from chapters "
                "where book_id = :id and raw_text like :needle "
                "order by chapter_index limit :limit"
            ),
            {"id": int(run["book_id"]), "needle": f"%{q}%", "limit": limit},
        ).mappings().all()
    hits = []
    for row in rows:
        body = str(row["raw_text"])
        position = body.find(q)
        start = max(0, position - 60)
        hits.append({
            "chapter": int(row["chapter_index"]),
            "title": row["title"],
            "excerpt": body[start:position + len(q) + 60].replace("\n", " "),
        })
    return {"query": q, "engine": "postgres_like", "count": len(hits), "hits": hits}


def _export_target(settings: Settings, run_id: int) -> Path:
    return Path(settings.data_converted_dir) / "longform" / f"run-{run_id}"


@router.post("/longform/runs/{run_id}/export")
def export_ytx(
    run_id: int,
    repository: PostgresRepository = Depends(get_repository),
    settings: Settings = Depends(get_app_settings),
) -> dict[str, Any]:
    repo = LongformRepo(repository.engine)
    run = repo.get_run(run_id)
    if run is None:
        raise HTTPException(404, "run not found")
    if run.get("status") != "completed":
        raise HTTPException(409, "分析还没完成，导出会缺内容")
    report = (run.get("stats") or {}).get("l3")
    if not report:
        raise HTTPException(409, "全书汇总还没落盘，无法导出")

    existing = (run.get("stats") or {}).get("export") or {}
    if existing.get("status") == "completed":
        return dict(existing)

    def _target() -> None:
        client = build_longform_client(settings)
        try:
            book = repository.get_book(int(run["book_id"])) or {}
            evidence_pool = []
            for batch in repo.list_batches(run_id):
                if batch.get("status") != "completed" or not batch.get("result"):
                    continue
                for item in (batch["result"] or {}).get("evidence") or []:
                    if item.get("verified"):
                        evidence_pool.append(item)
            analysis = lf_export.build_style_analysis(
                llm=client, report=report, book=book, run=run,
                evidence_pool=evidence_pool,
            )
            analysis_id = analysis.pop("_analysisId")
            style_assets = lf_export.build_style_assets(analysis, report)
            methods = lf_export.build_method_assets(
                llm=client, report=report, analysis_id=analysis_id, run=run,
            )
            files: dict[str, str] = {
                lf_export.STYLE_FILE: json.dumps(analysis, ensure_ascii=False, indent=2),
                lf_export.STYLE_MD: lf_export.render_style_md(analysis),
                lf_export.STYLE_ASSETS: json.dumps(style_assets, ensure_ascii=False, indent=2),
                lf_export.METHOD_ASSETS: json.dumps(methods, ensure_ascii=False, indent=2),
                lf_export.METHOD_REPORT: lf_export.render_method_md(methods, book.get("title") or ""),
                lf_export.README: lf_export.render_readme(analysis, run, report),
                lf_export.PROGRESS: json.dumps(
                    lf_export.progress_payload(
                        run, repo.list_batches(run_id),
                        repo.list_summaries(run_id, 2) + repo.list_summaries(run_id, 3),
                    ),
                    ensure_ascii=False, indent=2,
                ),
            }
            meta = lf_export.write_bundle(out_dir=_export_target(settings, run_id), files=files)
            repo.merge_stats(run_id, {"export": {
                "status": "completed",
                "analysisId": analysis_id,
                "methodAssets": len(methods),
                "zip": meta["zip"],
                "files": meta["files"],
                "builtAt": time_now(),
            }})
            run_log.log_event("info", f"YTX 拆书资产已导出 · {len(methods)} 条方法资产", run_id=run_id)
        except Exception as exc:  # noqa: BLE001
            logger.exception("longform_export_failed")
            repo.merge_stats(run_id, {"export": {"status": "failed", "error": str(exc)[:800]}})
        finally:
            try:
                client.close()
            except Exception:  # noqa: BLE001
                pass

    repo.merge_stats(run_id, {"export": {"status": "running"}})
    thread = threading.Thread(target=_target, name=f"longform-export-{run_id}", daemon=True)
    thread.start()
    return {"run_id": run_id, "status": "running"}


def time_now() -> str:
    import time

    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


@router.get("/longform/runs/{run_id}/export.zip")
def download_export(
    run_id: int,
    repository: PostgresRepository = Depends(get_repository),
    settings: Settings = Depends(get_app_settings),
) -> FileResponse:
    run = LongformRepo(repository.engine).get_run(run_id)
    if run is None:
        raise HTTPException(404, "run not found")
    zip_path = _export_target(settings, run_id) / "ytx-decompose.zip"
    if not zip_path.is_file():
        raise HTTPException(409, "还没有导出包，先点「导出 YTX」")
    return FileResponse(
        zip_path, media_type="application/zip",
        filename=f"ytx-decompose-{run_id}.zip",
    )


@router.get("/longform/runs/{run_id}/export/files")
def list_export_files(
    run_id: int,
    repository: PostgresRepository = Depends(get_repository),
) -> dict[str, Any]:
    run = LongformRepo(repository.engine).get_run(run_id)
    if run is None:
        raise HTTPException(404, "run not found")
    return {"run_id": run_id, "export": (run.get("stats") or {}).get("export") or {}}