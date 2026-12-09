#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""范本观察台 · 全流程编排器（容器外，零侵入）

为什么放在容器外
────────────────────────────────────────────────────────────────
容器里的 AutoPipeline 已经能自动跑「索引 → 全书蒸馏 → 亲密戏研究」，
但它的尾巴断在蒸馏之后：长篇文学分析要人自己去 ⑦ 页点「开始分析」。
而容器 CMD 没有 --reload，改后端必须 docker restart —— 会杀掉正在跑的
book 7 深度标注（一条 81 秒，已跑 3 小时）。所以这个编排器跑在 WSL 宿主上，
只通过 HTTP 调 8000 的公开接口，容器一行代码都不用动。

它补的那一段
────────────────────────────────────────────────────────────────
    books.status == ready（索引已完成）
        → 蒸馏 ready？没有就 POST /distill 起一个
        → 蒸馏 ready → POST /longform/start（这一步以前要人手点）
        → 长篇分析 completed → 记一笔，不再重复起

排队与并发
────────────────────────────────────────────────────────────────
单卡单槽，两个 LLM 任务同时跑只会互相拖死。所以：
  · 同时只允许一个蒸馏 / 一个长篇分析在跑（全局锁，不是按书）
  · 有任何 LLM 任务在跑时，其他书只写 note，不排队轰炸
  · 失败的书不进重试循环，只记 note 等人看

用法
────────────────────────────────────────────────────────────────
    python3 auto_orchestrator.py --once        # 只跑一轮（排查用）
    python3 auto_orchestrator.py --daemon      # 后台常驻
    python3 auto_orchestrator.py --status      # 看当前状态
    python3 auto_orchestrator.py --stop        # 停

日志：D:\\DSH_Cache\\logs\\auto-orchestrator.log
状态：D:\\DSH_Cache\\logs\\auto-orchestrator.state.json
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import heal_failed  # noqa: E402

API = os.environ.get("RAG_API", "http://127.0.0.1:8000/api/v1")
PROGRESS = os.environ.get("RAG_PROGRESS", "http://127.0.0.1:8010/live")
LOG = Path(os.environ.get("ORCH_LOG", r"D:\DSH_Cache\logs\auto-orchestrator.log"))
STATE = Path(os.environ.get("ORCH_STATE", r"D:\DSH_Cache\logs\auto-orchestrator.state.json"))
PIDFILE = Path(r"D:\DSH_Cache\logs\auto-orchestrator.pid")

POLL = int(os.environ.get("ORCH_POLL", "45"))       # 秒
TIMEOUT = 30

# 索引阶段的状态 —— 这些状态下什么都不做，等它自己跑完
INDEX_STATES = {"pending", "converting", "splitting", "screening",
                "evaluating", "annotating", "embedding", "indexing"}


# --------------------------------------------------------------------- 日志

def log(msg: str) -> None:
    line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    print(line, flush=True)
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


# ------------------------------------------------------------------- HTTP

def req(method: str, path: str, body: dict | None = None,
        base: str | None = None) -> tuple[int, dict | list | None]:
    """返回 (status, json)。网络错误返回 (0, None)，不抛异常。"""
    url = (base or API).rstrip("/") + path
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(url, data=data, method=method)
    if data:
        r.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(r, timeout=TIMEOUT) as resp:
            raw = resp.read().decode(errors="replace")
            return resp.status, (json.loads(raw) if raw.strip().startswith(("{", "[")) else None)
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode(errors="replace"))
        except Exception:                                   # noqa: BLE001
            return e.code, None
    except Exception:                                       # noqa: BLE001
        return 0, None


def get_json(path: str, base: str | None = None):
    st, body = req("GET", path, base=base)
    return body if st == 200 else None


# ---------------------------------------------------------------- 状态快照

def snapshot() -> dict:
    """一次拿全：书列表 + 进度服务里的 distill / longform。"""
    books = get_json("/books") or []
    live = get_json("", base=PROGRESS) or {}
    return {
        "books": books,
        "live_books": {int(b["id"]): b for b in (live.get("books") or [])},
        "distill": live.get("distill") or [],
        "longform": live.get("longform") or [],
    }


def model_busy(snap: dict) -> bool:
    """单卡单槽：有任何 LLM 任务在跑，别的就排队等着。

    判据用进度服务（只读、有 CORS），拿不到就保守认为不忙 —— 因为
    8000 自己的 /pipeline/active 在旧的 done_items 上是 0，会误判。
    """
    # 索引 / 标注 / 向量化 同样占卡，不能只看 distill / longform
    for b in snap["books"]:
        if str(b.get("status") or "") in INDEX_STATES:
            return True
    for b in snap["live_books"].values():
        if b.get("job_status") in ("running", "leased", "retrying"):
            return True
        st = (b.get("stages") or {}).get("annotate") or {}
        if int(st.get("running") or 0) > 0:
            return True
    for d in snap["distill"]:
        if d.get("status") in ("running", "pending"):
            return True
    for lf in snap["longform"]:
        # paused 不算忙：它不占卡，只是账面上停着。算成忙会让所有书永久卡死。
        if lf.get("status") == "running":
            return True
    return False


# ------------------------------------------------------------------- 动作

def latest_distill(snap: dict, book_id: int) -> dict | None:
    """逐书查真实接口。

    不能用进度服务里的 distill 列表：它只返回「当前活跃」的蒸馏，已完成的
    书不在里面 -> 会被当成"还没蒸馏" -> 每轮重复起一次，白烧几小时模型时间。
    """
    body = get_json(f"/books/{book_id}/distillation")
    if not isinstance(body, dict):
        return None
    return body.get("distillation") or body.get("run") or (
        body if body.get("status") else None)


def latest_longform(snap: dict, book_id: int) -> dict | None:
    """同上。书中没有长篇分析时接口 404 -> get_json 返回 None。"""
    body = get_json(f"/books/{book_id}/longform")
    if not isinstance(body, dict):
        return None
    return body.get("run") or (body if body.get("status") else None)


def note(book_id: int, text: str) -> None:
    """只往进度服务的状态文件里记，不写库（写库要走容器内的 AutoPipeline）。"""
    st = load_state()
    st.setdefault("notes", {})[str(book_id)] = {
        "text": text[:200], "at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    save_state(st)


def start_distill(book_id: int) -> bool:
    st, body = req("POST", f"/books/{book_id}/distill")
    if st in (200, 201, 202):
        log(f"# {book_id} 蒸馏已启动 → {(body or {}).get('run_id') or body}")
        return True
    log(f"# {book_id} 蒸馏启动失败 HTTP {st}：{str(body)[:200]}")
    return False


def start_longform(book_id: int) -> bool:
    st, body = req("POST", f"/books/{book_id}/longform/start")
    if st in (200, 201, 202):
        started = (body or {}).get("started")
        run = (body or {}).get("run") or {}
        log(f"# {book_id} 长篇分析 {'已启动' if started else '未启动'}"
            f" run={run.get('id')} reason={(body or {}).get('reason')}")
        return bool(started)
    log(f"# {book_id} 长篇分析启动失败 HTTP {st}：{str(body)[:200]}")
    return False


# --------------------------------------------- 空闲时自动重启让补丁生效

IDLE_ROUNDS = 8          # 连续多少轮空闲才动手（45s × 8 ≈ 6 分钟）
RESTART_GAP = 86400      # 24 小时内最多自动重启一次


def fully_idle() -> tuple[bool, str]:
    """实时查：此刻有没有任何 LLM 任务在跑/排队。"""
    try:
        snap = snapshot()
    except Exception as e:                                  # noqa: BLE001
        return False, f"查不到状态：{type(e).__name__}"
    if index_busy(snap):
        return False, "有索引/标注在跑"
    if distill_busy(snap):
        return False, "有蒸馏在跑"
    if running_longforms(snap):
        return False, "有长篇分析在跑"
    # 书的中间态也算忙
    for b in snap["books"]:
        if str(b.get("status") or "") in INDEX_STATES:
            return False, f"#{b.get('id')} 处于 {b.get('status')}"
    return True, "空闲"


def maybe_restart_for_patch() -> None:
    """空闲到一定程度就重启容器，让 tagger 补丁生效。"""
    ok, why = tagger_patch_live()
    if ok:
        return

    st = load_state()
    idle_n = int(st.get("_idle_rounds") or 0)
    clean, detail = fully_idle()
    if not clean:
        if idle_n:
            st["_idle_rounds"] = 0
            save_state(st)
        return

    idle_n += 1
    st["_idle_rounds"] = idle_n
    save_state(st)
    if idle_n < IDLE_ROUNDS:
        log(f"待重启（{idle_n}/{IDLE_ROUNDS} 轮空闲）：{why}")
        return

    last = float(st.get("_last_restart") or 0)
    if time.time() - last < RESTART_GAP:
        return

    # 最后一道实时复查 —— 上一轮判断到现在可能过了 45 秒
    clean2, detail2 = fully_idle()
    if not clean2:
        st["_idle_rounds"] = 0
        save_state(st)
        log(f"取消重启：{detail2}")
        return

    st["_last_restart"] = time.time()
    st["_idle_rounds"] = 0
    save_state(st)
    log(f"系统已空闲 {IDLE_ROUNDS} 轮（{detail}），重启容器让 tagger 补丁生效")
    r = subprocess.run(["docker", "restart", "novel-rag-app-1"],
                       capture_output=True, text=True, timeout=180)
    if r.returncode == 0:
        log("容器已重启，补丁应已生效；下一轮会复活 book 4 的瞬时失败")
    else:
        log(f"容器重启失败：{r.stderr.strip()[:150]}")


# --------------------------------------------------------- 全局并发调度

def run_id_of(lf: dict) -> int | None:
    """进度服务返回 run_id，持久层返回 id，两边都认。"""
    for k in ("run_id", "id"):
        v = lf.get(k)
        if v is not None:
            try:
                return int(v)
            except (TypeError, ValueError):
                continue
    return None


def running_longforms(snap: dict) -> list[dict]:
    """真正在跑的 longform（paused 不算）。"""
    out = []
    for lf in snap["longform"]:
        if lf.get("status") == "running":
            out.append(lf)
    return out


def index_busy(snap: dict) -> bool:
    """有没有索引/标注在跑。"""
    for b in snap["books"]:
        if str(b.get("status") or "") in INDEX_STATES:
            return True
    for b in snap["live_books"].values():
        if b.get("job_status") in ("running", "leased", "retrying"):
            return True
    return False


def distill_busy(snap: dict) -> bool:
    for d in snap["distill"]:
        if d.get("status") in ("running", "pending"):
            return True
    # 逐书查也行，但这里只作优先级判断，用快照够了
    return False


def govern(snap: dict) -> list[str]:
    """单槽调度：只留优先级最高的消费者，其余 longform 暂停。

    返回本轮的调度动作（写日志用）。
    """
    acts: list[str] = []
    runs = running_longforms(snap)
    if not runs:
        return acts

    top = "index" if index_busy(snap) else (
        "distill" if distill_busy(snap) else "longform")

    if top != "longform":
        # 上层的活更靠前，longform 全部让路
        for lf in runs:
            rid = run_id_of(lf)
            if rid is None:
                log(f"调度跳过：拿不到 run id（{lf.get('title')}）")
                continue
            st, _ = req("POST", f"/longform/runs/{rid}/pause")
            if st in (200, 201, 202):
                log(f"让路：长篇 run {rid}（book #{lf.get('book_id')}）"
                    f"暂停，把卡让给 {top}")
                acts.append(f"yield-longform#{rid}")
        return acts

    # 没有上层任务 → 只留一个 longform 跑，其余暂停（单槽）
    runs.sort(key=lambda x: int(run_id_of(x) or 0))
    keep = runs[0]
    for lf in runs[1:]:
        rid = run_id_of(lf)
        if rid is None:
            continue
        st, _ = req("POST", f"/longform/runs/{rid}/pause")
        if st in (200, 201, 202):
            log(f"排队：长篇 run {rid}（book #{lf.get('book_id')}）暂停，"
                f"等 run {keep.get('id')} 跑完")
            acts.append(f"queue-longform#{rid}")
    return acts


# ------------------------------------------------------- 补丁生效 / 自愈

# 关键补丁：容器启动时间必须晚于文件 mtime，才说明改动进了内存
_PATCHED = Path("/home/dev/novel-rag/app/services/tagger.py")


def container_started_at() -> float:
    """容器 StartedAt 的 epoch；拿不到返回 0。"""
    import datetime as _dt
    r = subprocess.run(
        ["docker", "inspect", "novel-rag-app-1",
         "--format", "{{.State.StartedAt}}"],
        capture_output=True, text=True, timeout=30)
    if r.returncode != 0 or not r.stdout.strip():
        return 0.0
    raw = r.stdout.strip()
    try:
        # 2026-12-08T05:12:34.123456789Z
        iso = raw.replace("Z", "+00:00")
        if "." in iso:
            head, tail = iso.split(".", 1)
            frac = tail
            tz = ""
            for i, ch in enumerate(frac):
                if ch in "+-":
                    frac, tz = frac[:i], frac[i:]
                    break
            else:
                frac, tz = frac, ""
            iso = f"{head}.{frac[:6]}{tz}"
        return _dt.datetime.fromisoformat(iso).timestamp()
    except Exception:                                       # noqa: BLE001
        return 0.0


def tagger_patch_live() -> tuple[bool, str]:
    """tagmapper 补丁是否已经在容器里生效。"""
    try:
        cstart = container_started_at()
        pmtime = _PATCHED.stat().st_mtime
    except OSError:
        return False, "拿不到时间戳"
    if cstart <= 0:
        return False, "拿不到容器启动时间"
    if cstart >= pmtime:
        return True, "已生效"
    gap = int((pmtime - cstart) / 60)
    return False, f"补丁比容器新 {gap} 分钟，需重启容器才生效"


def try_heal(busy: bool) -> None:
    """有闸门地复活瞬时错误。"""
    if busy:
        return                                          # 忙的时候复活只会排队空转
    ok, why = tagger_patch_live()
    if not ok:
        st = load_state()
        if st.get("_heal_skip") != why:
            log(f"跳过自愈：{why}")
            st["_heal_skip"] = why
            save_state(st)
        return
    st = load_state()
    st.pop("_heal_skip", None)
    save_state(st)
    try:
        cands = heal_failed.find_healable()
    except Exception as e:                                  # noqa: BLE001
        log(f"自愈扫描失败：{type(e).__name__}: {str(e)[:120]}")
        return
    now = time.time()
    hst = heal_failed.load_heal()
    for c in cands:
        last = float(hst.get(str(c["id"]), 0) or 0)
        if now - last < heal_failed.COOLDOWN:
            continue
        try:
            hst[str(c["id"])] = now
            heal_failed.save_heal(hst)
            left = heal_failed.heal_book(c["id"])
            log(f"# {c['id']} 自愈：{c['failed']} 条瞬时失败已复活 → "
                f"pending {left} 条，书退回 pending")
        except Exception as e:                              # noqa: BLE001
            log(f"# {c['id']} 自愈失败：{type(e).__name__}: {str(e)[:120]}")


# ------------------------------------------------------------------- 一轮

def tick() -> None:
    snap = snapshot()
    if not snap["books"]:
        log("拿不到书列表（8000 没响应？），本轮跳过")
        return

    busy = model_busy(snap)
    st = load_state()
    acts: list[str] = []

    # 先调度：把不该跑的暂停掉，后面看到的才是真实可用的槽位
    try:
        acts.extend(govern(snap))
    except Exception as e:                                  # noqa: BLE001
        log(f"调度出错：{type(e).__name__}: {str(e)[:120]}")

    for b in snap["books"]:
        bid = int(b["id"])
        status = str(b.get("status") or "")
        title = str(b.get("title") or "")[:28]

        # 1) 索引还在跑 → 什么都不做
        if status in INDEX_STATES:
            continue
        # 2) 索引失败 → 只记一笔，不进重试循环（容器内 AutoPipeline 管重试）
        if status == "failed":
            note(bid, "索引失败，等容器内流水线重试或人工处理")
            continue
        # 3) 还没到 ready（version 0）→ 等
        if status != "ready" or int(b.get("current_version") or 0) <= 0:
            continue

        # ---- 到这里：索引完成，开始补尾巴 ----

        # 4) 蒸馏归容器的 AutoPipeline 管，这里只看不碰
        #    （两边都起 = 抢同一本书，蒸馏是串行的，会报 only one at a time）
        d = latest_distill(snap, bid)
        if d is None:
            note(bid, "等容器内 AutoPipeline 起蒸馏")
            continue
        if d.get("status") in ("running", "pending"):
            continue                                  # 等它跑完
        if d.get("status") == "failed":
            note(bid, f"蒸馏失败（{d.get('stage')}），等容器内重试或人工处理")
            continue
        if d.get("status") != "ready":
            continue

        # 5) 蒸馏 ready → 长篇分析（原来要人手点的那一步）
        lf = latest_longform(snap, bid)
        if lf is not None and lf.get("status") == "running":
            continue
        if lf is not None and lf.get("status") == "paused":
            # 全自动 = 没人点继续，这里替人点。
            # 但必须让路：索引/蒸馏还在跑就不恢复，否则又是抢卡。
            if index_busy(snap) or distill_busy(snap):
                note(bid, "长篇分析已暂停，等索引/蒸馏跑完再自动继续")
                continue
            rid = run_id_of(lf)
            if rid is None:
                note(bid, "长篇分析状态异常（拿不到 run id）")
                continue
            st, body = req("POST", f"/longform/runs/{rid}/resume")
            if st in (200, 201, 202):
                log(f"# {bid} {title} 恢复暂停的长篇分析 run {rid}")
                acts.append(f"resume-longform#{bid}")
            else:
                log(f"# {bid} 恢复失败 HTTP {st}：{str(body)[:120]}")
            continue
        if lf is not None and lf.get("status") == "completed":
            continue                                  # 已经做过了，不重复起
        if busy:
            note(bid, "长篇分析排队中（模型正在跑别的任务）")
            continue
        log(f"# {bid} {title} 蒸馏完成，自动起长篇分析")
        if start_longform(bid):
            acts.append(f"longform#{bid}")
            busy = True

    # 自愈放在动作之后：先把正常的推起来，再收拾历史失败
    try_heal(model_busy(snap) if not acts else True)
    # 补丁要重启才生效；等系统真空闲了再动，不打断任何任务
    try:
        maybe_restart_for_patch()
    except Exception as e:                                  # noqa: BLE001
        log(f"自动重启检查出错：{type(e).__name__}: {str(e)[:120]}")

    if acts:
        st = load_state()
        st["last_actions"] = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "acts": acts}
        save_state(st)
        log(f"本轮动作：{', '.join(acts)}")
    else:
        log(f"本轮无动作（模型{'忙' if busy else '空闲'}，{len(snap['books'])} 本书）")


# ------------------------------------------------------------------- 状态

def load_state() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except Exception:                                       # noqa: BLE001
        return {}


def save_state(st: dict) -> None:
    try:
        STATE.parent.mkdir(parents=True, exist_ok=True)
        STATE.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass


# ------------------------------------------------------------------- 主入口

def show_status() -> int:
    snap = snapshot()
    if not snap["books"]:
        print("8000 没响应")
        return 1
    print(f"模型：{'忙' if model_busy(snap) else '空闲'}")
    print(f"{'id':>3} {'状态':<10} {'版本':>3} {'蒸馏':<8} {'长篇分析':<10} 标题")
    for b in sorted(snap["books"], key=lambda x: x["id"]):
        bid = int(b["id"])
        d = latest_distill(snap, bid)
        lf = latest_longform(snap, bid)
        print(f"{bid:>3} {str(b.get('status'))[:10]:<10} "
              f"{int(b.get('current_version') or 0):>3} "
              f"{str((d or {}).get('status') or '-'):<8} "
              f"{str((lf or {}).get('status') or '-'):<10} "
              f"{str(b.get('title'))[:26]}")
    st = load_state()
    if st.get("notes"):
        print("\n最近记录：")
        for k, v in sorted(st["notes"].items(), key=lambda x: -x[1].get("at", "").__len__())[:6]:
            print(f"  #{k} {v.get('at')} {v.get('text')}")
    return 0


def daemon() -> int:
    if PIDFILE.exists():
        try:
            old = int(PIDFILE.read_text().strip())
            os.kill(old, 0)
            print(f"守护已在运行 PID {old}")
            return 1
        except (OSError, ValueError):
            PIDFILE.unlink(missing_ok=True)
    PIDFILE.parent.mkdir(parents=True, exist_ok=True)
    PIDFILE.write_text(str(os.getpid()))
    log(f"编排器启动（PID {os.getpid()}，每 {POLL}s 一轮）")

    stop = {"flag": False}

    def on_sig(*_: object) -> None:
        stop["flag"] = True

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, on_sig)
        except (ValueError, OSError):
            pass

    try:
        while not stop["flag"]:
            try:
                tick()
            except Exception as e:                          # noqa: BLE001
                log(f"本轮出错：{type(e).__name__}: {str(e)[:180]}")
            for _ in range(POLL):
                if stop["flag"]:
                    break
                time.sleep(1)
    finally:
        PIDFILE.unlink(missing_ok=True)
        log("编排器退出")
    return 0


def stop_daemon() -> int:
    if not PIDFILE.exists():
        print("没在跑")
        return 0
    try:
        pid = int(PIDFILE.read_text().strip())
        os.kill(pid, signal.SIGTERM)
        print(f"已通知 PID {pid} 退出")
        PIDFILE.unlink(missing_ok=True)
        return 0
    except (OSError, ValueError) as e:
        PIDFILE.unlink(missing_ok=True)
        print(f"停止失败：{e}")
        return 1


def main() -> int:
    a = sys.argv[1:]
    if not a or a[0] in ("--status", "status"):
        return show_status()
    if a[0] == "--once":
        tick()
        return 0
    if a[0] in ("--daemon", "daemon"):
        return daemon()
    if a[0] == "--stop":
        return stop_daemon()
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
