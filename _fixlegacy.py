#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""让旧的单条进度条退成兜底：/progress/live 一有数据就隐藏，服务不可用才显示。

原因：旧条读 index_jobs.done_items，而 annotate 没接进度回调 → 恒为 0/196，
会和新的真实条（109/196）同时出现在页面上，自相矛盾。
"""
import io, sys

P = "/home/dev/novel-rag/dashboard/index.html"
src = io.open(P, encoding="utf-8").read()

# 1) 在 loadLiveProgress 里加显隐控制
OLD = "  box.innerHTML=blocks.length?blocks.join('')"
NEW = """  // 新数据可用 → 收起旧的单条进度条（它读 done_items，annotate 阶段恒为 0）
  setLegacyProgress(false);
  box.innerHTML=blocks.length?blocks.join('')"""
if OLD not in src:
    print("FAIL 1"); sys.exit(1)
src = src.replace(OLD, NEW, 1)

# 2) 失败分支里恢复旧条
OLD = """  catch(e){ box.innerHTML='<div class="prow"><div class="pname"><b>进度服务未响应</b></div>'
    +'<div class="pbar-mini q"><span style="width:100%"></span></div><div class="pmeta">看 WSL /tmp/progress_proxy.log</div></div>'; return; }"""
NEW = """  catch(e){ setLegacyProgress(true);
    box.innerHTML='<div class="prow"><div class="pname"><b>进度服务未响应</b></div>'
    +'<div class="pbar-mini q"><span style="width:100%"></span></div><div class="pmeta">看 WSL /tmp/progress_proxy.log</div></div>'; return; }"""
if OLD not in src:
    print("FAIL 2"); sys.exit(1)
src = src.replace(OLD, NEW, 1)

# 3) 定义 setLegacyProgress（插在 loadLiveProgress 之前）
OLD = "async function loadLiveProgress(){"
NEW = """function setLegacyProgress(show){
  // 旧条 = 标题行 + 那根 .pbar；新条接管后就不再显示，避免两个百分比打架
  var t=document.getElementById('progress-title');
  if(t&&t.parentElement)t.parentElement.style.display=show?'':'none';
  var wrap=document.getElementById('progress-wrap');
  var bar=wrap?wrap.querySelector(':scope > .pbar'):null;
  if(bar)bar.style.display=show?'':'none';
}

async function loadLiveProgress(){"""
if OLD not in src:
    print("FAIL 3"); sys.exit(1)
src = src.replace(OLD, NEW, 1)

io.open(P, "w", encoding="utf-8").write(src)
print("OK legacy 条退为兜底")
