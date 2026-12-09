from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import text

from app.api.dependencies import get_app_settings, get_repository
from app.config import Settings
from app.db.postgres import PostgresRepository

router = APIRouter(tags=["library"])

#: 按 book_id 关联的派生数据。删除一本书 = 这些表里的行 + Qdrant 集合 + 落盘文件。
DERIVED_TABLES: tuple[str, ...] = (
    "scenes",
    "chapters",
    "index_jobs",
    "run_logs",
    "book_distillations",
    "intimacy_profiles",
    "longform_runs",
    "token_map",
)


def _count(connection, sql: str, params: dict[str, Any]) -> int:
    try:
        return int(connection.execute(text(sql), params).scalar() or 0)
    except Exception:  # noqa: BLE001 - 统计失败不该让整页报错
        return 0


def _qdrant_root(settings: Settings) -> str:
    return str(settings.qdrant_url).rstrip("/")


def _qdrant_collections(settings: Settings, book_id: int) -> list[dict[str, Any]]:
    """这本书所有版本的向量集合（命名规则 scenes_book_<id>_v<版本>）。"""

    prefix = f"scenes_book_{book_id}_"
    out: list[dict[str, Any]] = []
    try:
        with httpx.Client(timeout=8.0) as client:
            resp = client.get(f"{_qdrant_root(settings)}/collections")
            resp.raise_for_status()
            names = [c.get("name") for c in (resp.json().get("result") or {}).get("collections") or []]
            for name in names:
                if not name or not str(name).startswith(prefix):
                    continue
                points = None
                try:
                    info = client.get(f"{_qdrant_root(settings)}/collections/{name}")
                    if info.status_code == 200:
                        points = (info.json().get("result") or {}).get("points_count")
                except Exception:  # noqa: BLE001
                    pass
                out.append({"name": name, "points": points})
    except Exception:  # noqa: BLE001
        pass
    return out


def _file_info(path: str | None) -> dict[str, Any]:
    if not path:
        return {"path": None, "exists": False, "bytes": 0}
    try:
        p = Path(path)
        exists = p.is_file()
        return {"path": str(p), "exists": exists, "bytes": p.stat().st_size if exists else 0}
    except OSError:
        return {"path": str(path), "exists": False, "bytes": 0}


def _under(path: Path, roots: list[Path]) -> bool:
    try:
        resolved = path.resolve()
    except OSError:
        return False
    for root in roots:
        try:
            resolved.relative_to(root.resolve())
            return True
        except Exception:  # noqa: BLE001
            continue
    return False


@router.get("/library/books")
def library_books(
    settings: Settings = Depends(get_app_settings),
    repository: PostgresRepository = Depends(get_repository),
) -> dict[str, Any]:
    """资料总览：每本书连带多少派生数据、多少向量、多少字节。

    主人要的是「这本书连同它的分析资料一起删」——先让这些数字看得见。
    """

    with repository.engine.connect() as connection:
        rows = [
            dict(row._mapping)
            for row in connection.execute(
                text(
                    "select id, title, author, status, current_version, total_chapters, "
                    "total_scenes, selected_scenes, discarded_scenes, source_path, "
                    "source_format, converted_path, created_at, updated_at "
                    "from books order by id"
                )
            ).all()
        ]
        books: list[dict[str, Any]] = []
        for row in rows:
            book_id = int(row["id"])
            counts = {
                table: _count(connection, f"select count(*) from {table} where book_id = :b", {"b": book_id})
                for table in DERIVED_TABLES
            }
            counts["technique_cards"] = _count(
                connection, "select count(*) from technique_cards where source_book_id = :b", {"b": book_id}
            )
            files = {
                "source": _file_info(row.get("source_path")),
                "converted": _file_info(row.get("converted_path")),
            }
            collections = _qdrant_collections(settings, book_id)
            row["counts"] = counts
            row["files"] = files
            row["qdrant"] = collections
            row["bytes"] = sum(int(f.get("bytes") or 0) for f in files.values())
            row["points"] = sum(int(c.get("points") or 0) for c in collections)
            row["created_at"] = str(row.get("created_at")) if row.get("created_at") else None
            row["updated_at"] = str(row.get("updated_at")) if row.get("updated_at") else None
            books.append(row)
    return {"count": len(books), "books": books}


@router.delete("/library/books/{book_id}")
def delete_book(
    book_id: int,
    purge_files: bool = Query(True, description="是否同时删掉源文件与转换稿"),
    settings: Settings = Depends(get_app_settings),
    repository: PostgresRepository = Depends(get_repository),
) -> dict[str, Any]:
    """删除一本书及其全部分析资料（PostgreSQL 行 + Qdrant 集合 + 落盘文件）。

    顺序：先删向量集合（可重跑），再删数据库行（同一事务），最后删文件。
    文件只删 data 目录里的，别的一律不碰。
    """

    with repository.engine.connect() as connection:
        row = connection.execute(
            text("select id, title, source_path, converted_path from books where id = :b"),
            {"b": book_id},
        ).first()
    if row is None:
        raise HTTPException(status_code=404, detail=f"没有 id={book_id} 的书")
    book = dict(row._mapping)

    removed: dict[str, Any] = {
        "book_id": book_id,
        "title": book.get("title"),
        "collections": [],
        "rows": {},
        "files": [],
        "skipped_files": [],
    }

    # ① 向量集合
    for item in _qdrant_collections(settings, book_id):
        name = item.get("name")
        try:
            with httpx.Client(timeout=15.0) as client:
                resp = client.delete(f"{_qdrant_root(settings)}/collections/{name}")
                resp.raise_for_status()
            removed["collections"].append({"name": name, "points": item.get("points"), "ok": True})
        except Exception as exc:  # noqa: BLE001
            removed["collections"].append({"name": name, "ok": False, "error": f"{type(exc).__name__}: {exc}"[:160]})

    # ② 数据库行（子表先删；长篇小说散表按 run_id 连带）
    with repository.engine.begin() as connection:
        params = {"b": book_id}
        for table in DERIVED_TABLES:
            try:
                result = connection.execute(text(f"delete from {table} where book_id = :b"), params)
                removed["rows"][table] = result.rowcount or 0
            except Exception as exc:  # noqa: BLE001
                removed["rows"][table] = f"error: {type(exc).__name__}: {exc}"[:120]
        for table in ("longform_summaries", "longform_batches"):
            try:
                result = connection.execute(
                    text(
                        f"delete from {table} where run_id in "
                        "(select id from longform_runs where book_id = :b)"
                    ),
                    params,
                )
                removed["rows"][table] = result.rowcount or 0
            except Exception as exc:  # noqa: BLE001
                removed["rows"][table] = f"error: {type(exc).__name__}: {exc}"[:120]
        try:
            result = connection.execute(
                text("delete from technique_cards where source_book_id = :b"), params
            )
            removed["rows"]["technique_cards"] = result.rowcount or 0
        except Exception as exc:  # noqa: BLE001
            removed["rows"]["technique_cards"] = f"error: {type(exc).__name__}: {exc}"[:120]
        result = connection.execute(text("delete from books where id = :b"), params)
        removed["rows"]["books"] = result.rowcount or 0

    # ③ 文件（只删 data 目录内的）
    if purge_files:
        roots = [
            Path(str(getattr(settings, "data_books_dir", "./data/books"))),
            Path(str(getattr(settings, "data_converted_dir", "./data/converted"))),
        ]
        for kind in ("source_path", "converted_path"):
            raw = book.get(kind)
            if not raw:
                continue
            path = Path(str(raw))
            if not _under(path, roots):
                removed["skipped_files"].append({"path": str(path), "why": "不在数据目录内，未删除"})
                continue
            try:
                if path.is_file():
                    size = path.stat().st_size
                    path.unlink()
                    removed["files"].append({"path": str(path), "bytes": size, "ok": True})
                else:
                    removed["files"].append({"path": str(path), "ok": True, "note": "文件本就不存在"})
            except OSError as exc:
                removed["files"].append({"path": str(path), "ok": False, "error": str(exc)[:160]})

    return {"ok": True, **removed}
