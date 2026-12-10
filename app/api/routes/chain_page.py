"""总控页：一次跑完整条链（索引 → 分析 → 大纲 → 细纲 → 人物卡），也可单独重跑某一步。

页面 /chain，接口 /api/v1/longform/chain、/api/v1/books/{id}/chain。
"""

from pathlib import Path

from fastapi.responses import FileResponse

from app.api.dependencies import get_app_settings, get_repository
from app.db.longform_repo import LongformRepo
from app.db.postgres import PostgresRepository
from app.services import run_log
from app.services.longform_chain import ChainService
from app.services.longform import pipeline as lf_pipeline
from app.api.routes.longform import build_longform_client
from fastapi import APIRouter, Depends, HTTPException

from app.config import Settings

router = APIRouter(tags=["chain-page"])


@router.get("/chain", include_in_schema=False)
def chain_page() -> FileResponse:
    # main.py 用的是 parents[1]/dashboard；路由文件多一层 api/routes，同样要用 parents[3]
    return FileResponse(
        Path(__file__).resolve().parents[3] / "dashboard" / "chain.html",
        headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
    )


@router.post("/books/{book_id}/chain/step/{step}")
def rerun_step(
    book_id: int,
    step: str,
    repository: PostgresRepository = Depends(get_repository),
    settings: Settings = Depends(get_app_settings),
) -> dict:
    """单独重跑某一步：analysis / outline / beats / cards。"""

    latest = ChainService(repository=repository, settings=settings).latest(book_id)
    if latest is None or not latest.get("run_id"):
        raise HTTPException(409, "这条书还没有跑过一键流程，没有可重跑的 run")
    run_id = int(latest["run_id"])
    if step == "analysis":
        repo = LongformRepo(repository.engine)
        client = build_longform_client(settings)
        try:
            pipeline = lf_pipeline.LongformPipeline(
                engine=repository.engine, settings=settings, llm_client=client, repo=repo)
            from app.api.routes.longform import _start_thread
            
            repo.set_status(run_id, "running", stage="map")
            _start_thread(run_id, repository.engine, settings)
            return {"run_id": run_id, "step": step, "status": "running"}
        finally:
            client.close()
    if step == "cards":
        import httpx

        resp = httpx.post(f"http://127.0.0.1:8000/api/v1/longform/runs/{run_id}/cards?limit=8", timeout=30)
        return {"run_id": run_id, "step": step, "status": resp.status_code}
    if step in {"outline", "beats"}:
        import httpx

        resp = httpx.post(f"http://127.0.0.1:8000/api/v1/longform/runs/{run_id}/{step}", timeout=30)
        return {"run_id": run_id, "step": step, "status": resp.status_code}
    raise HTTPException(422, f"未知步骤：{step}")
