from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from fastapi import APIRouter, Depends
from sqlalchemy import text

from app.api.dependencies import get_app_settings, get_repository
from app.config import Settings
from app.db.postgres import PostgresRepository

router = APIRouter(tags=["system"])

LOCK_FILE = Path("F:/Users/Administrator/.magnitude/llm.lock.json")

# ── 本机模型管理台（9100）与推理底座（8080）──────────────────────────────
# 容器里访问 Windows 侧服务走 host.docker.internal（compose 已把它钉到 WSL 网关）。
# 以前这里写死 7990 控制台；那台机器一停，「底座控制」整片状态和按钮就全是错的。
LOCAL_CONSOLE = os.environ.get("LOCAL_CONSOLE_BASE", "http://host.docker.internal:9100").rstrip("/")
STRATA_ROOT = os.environ.get("STRATA_ROOT", "http://host.docker.internal:8080").rstrip("/")
OLLAMA_ROOT = os.environ.get("OLLAMA_ROOT", "http://host.docker.internal:11434").rstrip("/")

#: 9100 后端名 → 页面显示名 + 角色
BASE_META: dict[str, dict[str, str]] = {
    "strata": {"label": "Strata 底座（主模型）", "role": "chat"},
    "magnitude": {"label": "Magnitude 底座", "role": "chat"},
    "llamacpp": {"label": "llama.cpp 底座", "role": "chat"},
    "comfyui": {"label": "ComfyUI（画图/换脸）", "role": "image"},
    "huanlian": {"label": "换脸台", "role": "image"},
    "stt": {"label": "STT 转写", "role": "asr"},
    "freevideo": {"label": "FreeVideo", "role": "video"},
}

#: 模型 id → 人看得懂的名字（页头显示用）
MODEL_LABELS: dict[str, str] = {
    "qwen3.6-35b-a3b-custom-joyfox-qwen3-6-35b-a3b-rp-aggressive": "JoyFox Qwen3.6-35B-A3B（RP）",
}


def _magnitude_root(base_url: str) -> str:
    """`http://host:10100/inference/v1` -> `http://host:10100`."""

    parsed = urlparse(base_url)
    if not parsed.scheme or not parsed.netloc:
        return ""
    return f"{parsed.scheme}://{parsed.netloc}"


def _lock_state() -> dict[str, Any]:
    try:
        raw = LOCK_FILE.read_text(encoding="utf-8")
        data = json.loads(raw)
    except FileNotFoundError:
        return {"locked": False, "owner": None}
    except (OSError, ValueError):
        return {"locked": True, "owner": "unreadable", "raw": True}

    since = data.get("since")
    age = None
    if isinstance(since, (int, float)):
        age = round(time.time() - since, 1)
    return {
        "locked": True,
        "owner": data.get("owner"),
        "pid": data.get("pid"),
        "note": data.get("note"),
        "age_seconds": age,
    }


def _console_get(path: str, timeout: float = 30.0) -> Any:
    with httpx.Client(timeout=timeout) as client:
        response = client.get(f"{LOCAL_CONSOLE}{path}")
        response.raise_for_status()
        return response.json()


def _probe_health(root: str, api_key: str = "") -> dict[str, Any]:
    """问推理底座自己的 /health。

    Strata 回 {"status":"ok","max_context":131072,"model":...,"service":"strata"}；
    Magnitude 回 {"service":"magnitude-acn","state":{"_tag":"Ready"}}。
    两种都认，别再按某一种的字段名去判死另一种。
    """

    out: dict[str, Any] = {"root": root, "reachable": False}
    if not root:
        out["error"] = "LLM_BASE_URL 未配置或格式不对"
        return out
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    try:
        with httpx.Client(timeout=10.0, headers=headers) as client:
            health = client.get(f"{root}/health")
            health.raise_for_status()
            body = health.json() or {}
    except Exception as exc:  # noqa: BLE001 - 状态查询永远不许抛
        out["error"] = f"{type(exc).__name__}: {exc}"[:240]
        return out

    if str(body.get("status") or "").lower() == "ok":
        models: list[str] = []
        try:
            with httpx.Client(timeout=8.0, headers=headers) as client:
                resp = client.get(f"{root}/v1/models")
                if resp.status_code == 200:
                    models = [item.get("id") for item in (resp.json().get("data") or [])]
        except Exception:  # noqa: BLE001
            pass
        out.update({
            "reachable": True,
            "service": body.get("service") or "strata",
            "state": "Ready" if body.get("loaded", True) else "Loading",
            "max_context": body.get("max_context"),
            "model": body.get("model"),
            "available_models": models,
        })
        return out

    state = body.get("state") or {}
    hardware = state.get("hardware") if isinstance(state, dict) else {}
    out.update({
        "reachable": True,
        "service": body.get("service"),
        "version": body.get("version"),
        "pid": body.get("pid"),
        "state": state.get("_tag") if isinstance(state, dict) else str(state),
        "gpu": (hardware or {}).get("gpuName"),
        "max_context": body.get("max_context"),
    })
    try:
        with httpx.Client(timeout=8.0, headers=headers) as client:
            models_resp = client.get(f"{root}/inference/v1/models")
            if models_resp.status_code == 200:
                data = models_resp.json().get("data") or []
                out["available_models"] = [item.get("id") for item in data[:8]]
    except Exception:  # noqa: BLE001
        pass
    return out


def _ollama_status() -> dict[str, Any]:
    try:
        with httpx.Client(timeout=6.0) as client:
            tags = client.get(f"{OLLAMA_ROOT}/api/tags")
            tags.raise_for_status()
            models = [m.get("name") for m in (tags.json().get("models") or [])]
        return {"reachable": True, "root": OLLAMA_ROOT, "models": models}
    except Exception as exc:  # noqa: BLE001
        return {
            "reachable": False,
            "root": OLLAMA_ROOT,
            "error": f"{type(exc).__name__}: {exc}"[:200],
        }


def _model_label(model: str | None, ctx: int | None) -> str:
    name = MODEL_LABELS.get(str(model or ""), str(model or "未配置"))
    if isinstance(ctx, int) and ctx > 0:
        return f"{name} · {ctx // 1024}K"
    return name


@router.get("/system/backend/status")
def backend_status(settings: Settings = Depends(get_app_settings)) -> dict[str, Any]:
    """底座总览：模型管理台（9100）里的每一行 + Ollama 嵌入服务。

    页面顶部「底座控制」只认这一个接口 —— 不再直连 7990 控制台。
    """

    bases: list[dict[str, Any]] = []
    console_error: str | None = None
    try:
        rows = (_console_get("/api/models/all?remote=0") or {}).get("rows") or []
        for row in rows:
            backend = str(row.get("backend") or "").lower()
            if not backend:
                continue
            meta = BASE_META.get(backend, {"label": str(row.get("name") or backend), "role": "other"})
            # 2026-12-06 主人要求：本页只列「书籍流水线真正会用到」的底座。
            # STT / ComfyUI / 换脸台 / FreeVideo 与拆书无关，不进这张表。
            if meta["role"] not in {"chat", "embed"}:
                continue
            running = str(row.get("status") or "") == "running"
            bases.append({
                "key": backend,
                "label": meta["label"],
                "name": row.get("name") or backend,
                "role": meta["role"],
                "running": running,
                "status": row.get("status"),
                "port": row.get("port"),
                "ctx": row.get("ctx"),
                "note": row.get("note") or "",
                "actions": list(row.get("actions") or []),
                "source": "console",
            })
    except Exception as exc:  # noqa: BLE001
        console_error = f"模型管理台（{LOCAL_CONSOLE}）不可用：{exc}"[:240]

    ollama = _ollama_status()
    bases.append({
        "key": "ollama",
        "label": "Ollama（向量嵌入）",
        "name": "、".join(ollama.get("models") or []) or "Ollama",
        "role": "embed",
        "running": bool(ollama.get("reachable")),
        "status": "running" if ollama.get("reachable") else "idle",
        "port": 11434,
        "ctx": None,
        "note": "嵌入模型 nomic-embed-text（768 维）· 由 Windows 侧常驻进程管理",
        "actions": [],
        "source": "direct",
        "error": ollama.get("error"),
    })

    main_probe = _probe_health(_magnitude_root(settings.llm_base_url) or STRATA_ROOT)
    return {
        "ok": console_error is None and bool(bases),
        "console": LOCAL_CONSOLE,
        "error": console_error,
        "bases": bases,
        "main_model": {
            "reachable": main_probe.get("reachable"),
            "service": main_probe.get("service"),
            "state": main_probe.get("state"),
            "model": main_probe.get("model"),
            "max_context": main_probe.get("max_context"),
            "label": _model_label(main_probe.get("model"), main_probe.get("max_context")),
            "error": main_probe.get("error"),
        },
    }


@router.post("/system/backend/{name}/{action}")
def backend_control(name: str, action: str) -> dict[str, Any]:
    """手动启动/停止底座。name 用 9100 的后端名（strata|magnitude|comfyui|...）。"""

    target = str(name or "").lower()
    act = str(action or "").lower()
    if act not in {"start", "stop", "restart"}:
        return {"ok": False, "error": "只支持 start|stop|restart"}
    if target == "ollama":
        return {
            "ok": False,
            "error": "Ollama 由 Windows 侧常驻进程管理：请在宿主机执行 ollama serve（本页面只读它的状态）",
        }
    try:
        with httpx.Client(timeout=900.0) as client:
            response = client.post(
                f"{LOCAL_CONSOLE}/api/models/act",
                json={"backend": target, "key": target, "action": act},
            )
            response.raise_for_status()
            data = response.json() or {}
        return {
            "ok": bool(data.get("ok")),
            "backend": target,
            "action": act,
            "message": data.get("说明") or data.get("error") or "",
            "detail": data,
        }
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"模型管理台不可用：{exc}"[:240]}


@router.get("/logs/recent")
def recent_logs(
    limit: int = 120,
    level: str | None = None,
    book_id: int | None = None,
    repository: PostgresRepository = Depends(get_repository),
) -> dict[str, Any]:
    """全局最近日志：不选书也能看到整条流水线在干什么。"""

    from app.services import run_log

    limit = max(1, min(int(limit or 120), 1000))
    rows = run_log.list_logs(repository.engine, level=level, limit=limit, book_id=book_id)
    return {"count": len(rows), "logs": rows}


@router.get("/pipeline/active")
def active_pipeline(
    repository: PostgresRepository = Depends(get_repository),
) -> dict[str, Any]:
    """每本书现在走到哪一步、走到百分之几。页面顶部进度条用这个。"""

    with repository.engine.connect() as connection:
        rows = connection.execute(
            text(
                "select b.id, b.title, b.status, b.pipeline_note, "
                "b.current_version, b.total_chapters, b.total_scenes, "
                "b.selected_scenes, b.discarded_scenes, b.updated_at, "
                "(select j.id from index_jobs j where j.book_id = b.id "
                " and j.status in ('running','leased','queued','retrying') "
                " order by j.id desc limit 1) as job_id, "
                "(select j.stage from index_jobs j where j.book_id = b.id "
                " and j.status in ('running','leased','queued','retrying') "
                " order by j.id desc limit 1) as job_stage, "
                "(select j.status from index_jobs j where j.book_id = b.id "
                " and j.status in ('running','leased','queued','retrying') "
                " order by j.id desc limit 1) as job_status, "
                "(select j.done_items from index_jobs j where j.book_id = b.id "
                " and j.status in ('running','leased','queued','retrying') "
                " order by j.id desc limit 1) as job_done, "
                "(select j.total_items from index_jobs j where j.book_id = b.id "
                " and j.status in ('running','leased','queued','retrying') "
                " order by j.id desc limit 1) as job_total, "
                "(select round(extract(epoch from (now() - j.started_at))::numeric, 0) "
                " from index_jobs j where j.book_id = b.id "
                " and j.status in ('running','leased','queued','retrying') "
                " order by j.id desc limit 1) as job_elapsed_seconds, "
                "(select round(extract(epoch from (now() - j.heartbeat_at))::numeric, 0) "
                " from index_jobs j where j.book_id = b.id "
                " and j.status in ('running','leased','queued','retrying') "
                " order by j.id desc limit 1) as job_heartbeat_ago "
                "from books b order by b.id"
            )
        ).all()
        # annotate / embed 这些阶段不往 index_jobs.done_items 写字：annotate_book()
        # 没接进度回调，done_items 永远是 0，只靠 job_done 页面就永远卡在 0%。
        # 真进度只能从 scenes 的状态列反推：annotated + failed_permanent = 已处理，
        # reference_status='selected' = 应处理总数。
        scene_rows = connection.execute(
            text(
                "select book_id, "
                "count(*) filter (where reference_status = 'selected') as sel, "
                "count(*) filter (where annotate_status = 'annotated') as ann_done, "
                "count(*) filter (where annotate_status = 'failed_permanent') as ann_fail, "
                "count(*) filter (where annotate_status = 'running') as ann_running, "
                "count(*) filter (where annotate_status = 'pending') as ann_pending, "
                "count(*) filter (where index_status = 'indexed') as idx_done, "
                "count(*) as total_scenes "
                "from scenes group by book_id"
            )
        ).all()

    scene_stats = {int(r._mapping["book_id"]): dict(r._mapping) for r in scene_rows}

    books: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for row in rows:
        item = dict(row._mapping)
        total = item.get("job_total") or 0
        done = item.get("job_done") or 0
        ss = scene_stats.get(int(item["id"])) or {}
        sel = int(ss.get("sel") or 0)
        stage = str(item.get("job_stage") or "")
        # 按阶段把 done/total 换成 scenes 里的真实计数
        if stage == "annotate" and sel:
            total = sel
            done = int(ss.get("ann_done") or 0) + int(ss.get("ann_fail") or 0)
        elif stage in {"embed", "store", "sync"} and sel:
            total = sel
            done = int(ss.get("idx_done") or 0)
        item["job_done"], item["job_total"] = done, total
        item["percent"] = round(min(100.0, done * 100.0 / total), 1) if total else None
        # 每本书每个阶段的开关式进度，页面按书显示
        item["stages"] = {
            "select": {"done": sel, "total": int(ss.get("total_scenes") or 0)},
            "annotate": {
                "done": int(ss.get("ann_done") or 0) + int(ss.get("ann_fail") or 0),
                "total": sel,
                "failed": int(ss.get("ann_fail") or 0),
                "running": int(ss.get("ann_running") or 0),
                "pending": int(ss.get("ann_pending") or 0),
            },
            "embed": {"done": int(ss.get("idx_done") or 0), "total": sel},
        }
        if isinstance(item.get("updated_at"), object) and item.get("updated_at") is not None:
            item["updated_at"] = str(item["updated_at"])
        books.append(item)
        if current is None and str(item.get("job_status") or "") in {"running", "leased"}:
            current = {
                "book_id": item["id"],
                "title": item["title"],
                "stage": item.get("job_stage"),
                "status": item.get("job_status"),
                "done": done,
                "total": total,
                "percent": item["percent"],
                "elapsed_seconds": item.get("job_elapsed_seconds"),
                "heartbeat_ago": item.get("job_heartbeat_ago"),
                "note": item.get("pipeline_note"),
                "stages": item.get("stages"),
            }
    # 索引之外还有两条长活：全书蒸馏、长篇分析。它们不写 index_jobs，
    # 不接进来页面就永远显示「没有任务」，而机器其实在跑两小时。
    extra: dict[str, Any] = {}
    lf = ds = None
    try:
        with repository.engine.connect() as connection:
            lf = connection.execute(text(
                "select lr.id, lr.book_id, b.title, lr.status, lr.stage, "
                "lr.total_batches, lr.completed_batches, lr.failed_batches, "
                "round(extract(epoch from (now() - lr.updated_at))::numeric, 0) as idle_seconds "
                "from longform_runs lr join books b on b.id = lr.book_id "
                "where lr.status in ('running','queued','paused','recovered') "
                "order by lr.id desc limit 1"
            )).first()
            ds = connection.execute(text(
                "select d.book_id, b.title from book_distillations d "
                "join books b on b.id = d.book_id where d.status = 'running' "
                "order by d.id desc limit 1"
            )).first()
    except Exception:  # noqa: BLE001
        lf = ds = None

    if lf is not None:
        row = dict(lf._mapping)
        total = int(row.get("total_batches") or 0)
        done = int(row.get("completed_batches") or 0)
        info = {
            "run_id": row["id"], "book_id": row["book_id"], "title": row["title"],
            "status": row["status"], "stage": row["stage"], "done": done, "total": total,
            "failed": int(row.get("failed_batches") or 0),
            "percent": round(min(100.0, done * 100.0 / total), 1) if total else None,
            "idle_seconds": row.get("idle_seconds"),
        }
        extra["longform"] = info
        if current is None and str(row.get("status")) in {"running", "recovered", "queued", "paused"}:
            current = {
                "kind": "longform",
                "book_id": row["book_id"], "title": row["title"],
                "stage": f"longform:{row['stage']}",
                "status": row["status"], "done": done, "total": total,
                "percent": info["percent"],
                "elapsed_seconds": None,
                "heartbeat_ago": row.get("idle_seconds"),
                "failed": info["failed"],
                "note": f"长篇分析 · 失败批次 {info['failed']}",
            }
    if ds is not None and current is None:
        row = dict(ds._mapping)
        current = {
            "kind": "distill", "book_id": row["book_id"], "title": row["title"],
            "stage": "distill", "status": "running", "done": 0, "total": 0,
            "percent": None, "heartbeat_ago": None, "note": "全书蒸馏进行中",
        }
    if current is not None:
        current.setdefault("kind", "index")

    return {"books": books, "current": current, "longform": extra.get("longform"),
            "server_time": time.time()}


@router.get("/system/status")
def system_status(
    settings: Settings = Depends(get_app_settings),
    repository: PostgresRepository = Depends(get_repository),
) -> dict[str, Any]:
    """一处看全：模型底座、队列锁、数据库、向量库。页面顶部状态条用这个。"""

    dependencies: dict[str, Any] = {}
    try:
        with repository.engine.connect() as connection:
            connection.exec_driver_sql("select 1")
        dependencies["postgres"] = {"status": "ok"}
    except Exception as exc:  # noqa: BLE001
        dependencies["postgres"] = {"status": "error", "error": str(exc)[:160]}

    try:
        import httpx as _httpx

        with _httpx.Client(timeout=4.0) as client:
            client.get(f"{settings.qdrant_url}/collections").raise_for_status()
        dependencies["qdrant"] = {"status": "ok"}
    except Exception as exc:  # noqa: BLE001
        dependencies["qdrant"] = {"status": "error", "error": str(exc)[:160]}

    probe = _probe_health(
        _magnitude_root(settings.llm_base_url) or settings.llm_base_url,
        settings.llm_api_key.get_secret_value() if settings.llm_api_key else "",
    )
    fallback_url = (getattr(settings, "llm_fallback_base_url", "") or "").strip()
    fallback: dict[str, Any] = {"configured": bool(fallback_url), "root": fallback_url}
    if fallback_url:
        root = fallback_url.split("/v1")[0].rstrip("/")
        try:
            with httpx.Client(timeout=4.0) as client:
                fallback["reachable"] = (
                    client.get(f"{root}/v1/models").status_code == 200
                )
        except Exception:  # noqa: BLE001
            fallback["reachable"] = False

    model_matches = None
    if probe.get("available_models"):
        model_matches = settings.llm_model in probe["available_models"]

    ctx = probe.get("max_context")
    llm = {
        "adapter": settings.llm_adapter,
        "base_url": settings.llm_base_url,
        "model": settings.llm_model,
        "model_label": _model_label(probe.get("model") or settings.llm_model, ctx),
        "disable_thinking": bool(getattr(settings, "llm_disable_thinking", False)),
        "model_in_catalog": model_matches,
        "distill_base_url": settings.distill_llm_base_url or settings.llm_base_url,
        "distill_model": settings.distill_llm_model or settings.llm_model,
    }

    ready = bool(probe.get("reachable"))
    available = ready or bool(fallback.get("reachable"))
    return {
        "ok": available and model_matches is not False,
        "llm": llm,
        "base": {
            "reachable": probe.get("reachable"),
            "service": probe.get("service"),
            "state": probe.get("state"),
            "model": probe.get("model"),
            "max_context": ctx,
            "label": _model_label(probe.get("model") or settings.llm_model, ctx),
            "error": probe.get("error"),
        },
        # 兼容老字段名（前端老代码还在读 magnitude.*）
        "magnitude": probe,
        "fallback": fallback,
        "queue": _lock_state(),
        "dependencies": dependencies,
    }
