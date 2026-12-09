#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""给 8000 dashboard 三页加真实进度：index / distill / longform。
数据源统一 /progress/live（直连 Postgres 反推真实进度）。
"""
import io
import sys
from pathlib import Path

BASE = Path("/home/dev/novel-rag/dashboard")

CSS = """
.plist{display:grid;gap:6px;margin-top:2px}
.prow{display:grid;grid-template-columns:minmax(120px,230px) minmax(0,1fr) max-content;gap:9px;align-items:center;font-size:12px}
.prow .pname{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:#25231f}
.prow .pname b{font-weight:700}
.prow .pname i{font-style:normal;color:#8a8478;font-size:11px}
.pbar-mini{position:relative;height:9px;background:#e9e3d8;border:1px solid #d8d0c2;overflow:hidden}
.pbar-mini>span{position:absolute;left:0;top:0;bottom:0;background:#b8342a;width:0;transition:width .5s}
.pbar-mini.q>span{background:repeating-linear-gradient(135deg,#d9a58c,#d9a58c 6px,#efe0d6 6px,#efe0d6 12px)}
.pbar-mini.done>span{background:#5d7a55}
.prow .pmeta{font-size:11.5px;color:#6b665c;white-space:nowrap;font-variant-numeric:tabular-nums}
.prow.stalled .pmeta{color:#b8342a;font-weight:700}
.prow .pbadge{display:inline-block;padding:0 5px;border:1px solid #d8d0c2;background:#f7f4ed;font-size:10.5px;margin-right:4px;color:#6b665c}
"""

JS_BLOCK = r"""
/* ===== 真实进度 ===== */
var LIVE_URL = location.protocol+'//'+location.hostname+':8010/live';
var P_STAGES = {prepare:'准备/转码',split:'切分章节',screen:'质量全筛',evaluate:'参考价值评估',
  annotate:'深度标注',embed:'向量化',store:'写入向量库',sync:'一致性校验'};
function pesc(s){return String(s==null?'':s).replace(/[&<>"']/g,function(c){
  return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c];});}
function pFmtSec(s){if(s==null||isNaN(s))return '';s=Math.max(0,Math.round(s));
  if(s<60)return s+'s';var m=Math.floor(s/60),h=Math.floor(m/60);
  if(h>0)return h+'h'+String(m%60).padStart(2,'0')+'m';
  return m+'m'+String(s%60).padStart(2,'0')+'s';}
function pRow(o){
  var known=o.total>0, pct=known?Math.min(100,o.done*100/o.total):100;
  var cls='pbar-mini'+(known?'':' q')+(o.doneFlag?' done':'');
  var right=known?(o.done+'/'+o.total+' · '+(pct<10?pct.toFixed(1):Math.round(pct))+'%'):'进行中';
  return '<div class="prow'+(o.stalled?' stalled':'')+'">'
    +'<div class="pname">'+(o.badge?'<span class="pbadge">'+pesc(o.badge)+'</span>':'')
    +'<b>'+pesc(o.label)+'</b>'+(o.sub?' <i>'+pesc(o.sub)+'</i>':'')+'</div>'
    +'<div class="'+cls+'"><span style="width:'+pct+'%"></span></div>'
    +'<div class="pmeta">'+pesc(right)
    +(o.eta?' · 余 '+pFmtSec(o.eta):'')+(o.extra?' · '+pesc(o.extra):'')+'</div></div>';
}
async function loadLiveProgress(){
  var box=document.getElementById('progress-rows');
  if(!box)return;
  var d;
  try{ d=await (await fetch(LIVE_URL,{cache:'no-store'})).json(); }
  catch(e){ box.innerHTML='<div class="prow"><div class="pname"><b>进度服务未响应</b></div>'
    +'<div class="pbar-mini q"><span style="width:100%"></span></div><div class="pmeta">看 WSL /tmp/progress_proxy.log</div></div>'; return; }
  var rows=[];
  (d.books||[]).forEach(function(b){
    if(!b.stage&&!b.job_status)return;
    var st=b.stages||{}, a=st.annotate||{};
    rows.push(pRow({label:'#'+b.id+' '+(b.title||'').slice(0,26),
      badge:P_STAGES[b.stage]||b.stage, sub:b.eta_seconds?'ETA '+pFmtSec(b.eta_seconds):'',
      done:b.percent==null?0:b.percent, total:b.percent==null?0:100,
      extra:(a.failed?'失败'+a.failed:'')+(a.pending?' 待'+a.pending:''),
      stalled:b.percent===0&&b.elapsed_seconds>600}));
  });
  (d.longform||[]).forEach(function(l){
    if(l.status==='ready')return;
    var bad=l.idle_seconds!=null&&l.idle_seconds>900;
    rows.push(pRow({label:'#'+l.book_id+' '+(l.title||'').slice(0,22),badge:'长篇'+(l.stage||''),
      done:l.done||0,total:l.total||0,
      extra:(l.failed?'失败批'+l.failed:'')+(bad?' 已停'+pFmtSec(l.idle_seconds):''),
      stalled:bad,doneFlag:l.total>0&&l.done>=l.total}));
  });
  (d.distill||[]).forEach(function(x){
    if(x.status==='ready')return;
    rows.push(pRow({label:'#'+x.book_id+' '+(x.title||'').slice(0,22),badge:'蒸馏'+(x.stage?'·'+x.stage:''),
      done:x.done||0,total:x.total||0,extra:x.status==='failed'?'失败':'',
      doneFlag:x.total>0&&x.done>=x.total}));
  });
  box.innerHTML=rows.length?rows.join(''):'<div class="prow"><div class="pname"><b style="font-weight:400;color:#8a8478">暂无运行中的任务</b></div><div class="pbar-mini"><span style="width:0"></span></div><div class="pmeta"></div></div>';
}
loadLiveProgress();setInterval(loadLiveProgress,3000);
"""

PAGE_CSS = """
.lp-mini{position:relative;height:8px;background:#e9e3d8;border:1px solid #d8d0c2;overflow:hidden}
.lp-mini>span{position:absolute;left:0;top:0;bottom:0;background:#b8342a;width:0;transition:width .5s}
.lp-mini.q>span{background:repeating-linear-gradient(135deg,#d9a58c,#d9a58c 6px,#efe0d6 6px,#efe0d6 12px)}
.lp-row{margin:8px 0}
.lp-head{display:flex;justify-content:space-between;font-size:12px;margin-bottom:3px;gap:10px}
.lp-head span:last-child{color:#6b665c;font-variant-numeric:tabular-nums;white-space:nowrap}
"""

LIVE_JS = r"""
/* ===== 真实进度 ===== */
var LIVE_URL = location.protocol+'//'+location.hostname+':8010/live';
function pFmtSec(s){if(s==null||isNaN(s))return '';s=Math.max(0,Math.round(s));
  if(s<60)return s+'s';var m=Math.floor(s/60),h=Math.floor(m/60);
  if(h>0)return h+'h'+String(m%60).padStart(2,'0')+'m';
  return m+'m'+String(s%60).padStart(2,'0')+'s';}
async function loadLive(){
  var box=document.getElementById('live-list');
  if(!box)return;
  var d;
  try{ d=await (await fetch(LIVE_URL,{cache:'no-store'})).json(); }
  catch(e){ box.innerHTML='<div class="small" style="color:#b8342a">进度服务未响应</div>'; return; }
  var out=[];
  function push(label,done,total,note,doneFlag){
    var known=total>0,w=known?Math.min(100,done*100/total):100;
    out.push('<div class="lp-row"><div class="lp-head"><span>'+label+'</span><span>'
      +(known?(done+'/'+total+' · '+Math.round(w)+'%'):'进行中')+(note?' · '+note:'')
      +'</span></div><div class="lp-mini'+(known?'':' q')+'"><span style="width:'+w+'%"></span></div></div>');
  }
  (d.books||[]).forEach(function(b){
    if(!b.stage&&!b.job_status)return;
    var st=b.stages||{},a=st.annotate||{},e=st.embed||{};
    push('#'+b.id+' 深度标注',a.done||0,a.total||0,
      (a.failed?'失败'+a.failed:'')+(b.eta_seconds?' 余'+pFmtSec(b.eta_seconds):''));
    push('#'+b.id+' 向量化',e.done||0,e.total||0,'');
  });
  (d.longform||[]).forEach(function(l){
    if(l.status==='ready')return;
    var bad=l.idle_seconds!=null&&l.idle_seconds>900;
    push('#'+l.book_id+' 长篇分析·'+String(l.stage||''),l.done||0,l.total||0,
      (l.failed?'失败批'+l.failed+'; ':'')+(bad?'已停'+pFmtSec(l.idle_seconds):'运行中'));
  });
  (d.distill||[]).forEach(function(x){
    if(x.status==='ready')return;
    push('#'+x.book_id+' 全书蒸馏'+(x.stage?'·'+x.stage:''),x.done||0,x.total||0,
      x.status==='failed'?'失败':'');
  });
  box.innerHTML=out.length?out.join(''):'<div class="small" style="color:#8a8478">当前没有运行中的任务</div>';
}
loadLive();setInterval(loadLive,3000);
"""

MOUNT = '<div id="live-list" style="margin:0 0 10px;padding:10px 12px;border:1px solid #d8d0c2;background:#fff"></div>'


def patch_index():
    p = BASE / "index.html"
    src = io.open(p, encoding="utf-8").read()
    orig = src
    if ".pbar-mini" not in src:
        i = src.find("</style>")
        if i < 0:
            print("!! index 无 </style>"); return False
        src = src[:i] + CSS + src[i:]
    if 'id="progress-rows"' not in src:
        anchor = '<div class="pbar"><div id="progress-bar"></div><div id="progress-indeterminate" class="hidden"></div></div>'
        if anchor not in src:
            print("!! index 无 pbar 锚点"); return False
        src = src.replace(anchor, anchor + '\n    <div id="progress-rows" class="plist"></div>', 1)
    if "loadLiveProgress" not in src:
        j = src.rfind("</script>")
        if j < 0:
            print("!! index 无 </script>"); return False
        src = src[:j] + JS_BLOCK + src[j:]
    if src != orig:
        io.open(p, "w", encoding="utf-8").write(src); print("OK index.html")
    else:
        print("SKIP index.html")
    return True


def patch_page(name):
    p = BASE / name
    if not p.exists():
        print("!! 缺", name); return False
    src = io.open(p, encoding="utf-8").read()
    orig = src
    if ".lp-mini" not in src:
        i = src.find("</style>")
        if i > 0:
            src = src[:i] + PAGE_CSS + src[i:]
    if 'id="live-list"' not in src:
        placed = False
        for cand in ('<div class="bar">', '<body>'):
            k = src.find(cand)
            if k >= 0:
                if cand == '<body>':
                    ins = k + len('<body>')
                    src = src[:ins] + '\n' + MOUNT + src[ins:]
                else:
                    src = src[:k] + MOUNT + '\n' + src[k:]
                placed = True
                break
        if not placed:
            print("!! 找不到挂载点", name); return False
    if "loadLive()" not in src:
        j = src.rfind("</script>")
        if j < 0:
            print("!! 无 </script>", name); return False
        src = src[:j] + LIVE_JS + src[j:]
    if src != orig:
        io.open(p, "w", encoding="utf-8").write(src); print("OK", name)
    else:
        print("SKIP", name)
    return True


if __name__ == "__main__":
    ok = patch_index()
    ok = patch_page("distill.html") and ok
    ok = patch_page("longform.html") and ok
    sys.exit(0 if ok else 1)
