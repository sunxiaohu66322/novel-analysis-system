#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""index.html 的进度区改成：每本书一组，组内分阶段各一条小进度条。

现在的 pRow 只画一条总百分比，看不出"标注到哪一步、向量化到哪一步"。
改成阶段条：切章节 / 筛选 / 深度标注 / 向量化，各一条，谁在跑谁高亮。
"""
import io, sys

P = "/home/dev/novel-rag/dashboard/index.html"
src = io.open(P, encoding="utf-8").read()

OLD_START = "async function loadLiveProgress(){"
OLD_END = "loadLiveProgress();setInterval(loadLiveProgress,3000);"

i = src.find(OLD_START)
j = src.find(OLD_END)
if i < 0 or j < 0:
    print("FAIL 定位失败", i, j); sys.exit(1)

NEW = r'''async function loadLiveProgress(){
  var box=document.getElementById('progress-rows');
  if(!box)return;
  var d;
  try{ d=await (await fetch(LIVE_URL,{cache:'no-store'})).json(); }
  catch(e){ box.innerHTML='<div class="prow"><div class="pname"><b>进度服务未响应</b></div>'
    +'<div class="pbar-mini q"><span style="width:100%"></span></div><div class="pmeta">看 WSL /tmp/progress_proxy.log</div></div>'; return; }

  var blocks=[];

  // ---- 索引流水线：每本书一组，组内分阶段 ----
  (d.books||[]).forEach(function(b){
    if(!b.stage&&!b.job_status)return;
    var st=b.stages||{}, a=st.annotate||{}, e=st.embed||{}, se=st.select||{};
    var lines=[];
    var stage=b.stage||'';
    // 只显示到当前阶段为止，已完成的一行带绿色
    lines.push(pRow({label:'切分章节',done:se.total||0,total:se.total||0,
      badge:'',doneFlag:(se.total||0)>0&&stage!=='split'}));
    lines.push(pRow({label:'质量筛+评估',done:se.done||0,total:se.total||0,
      badge:'',doneFlag:stage!=='evaluate'&&stage!=='screen'&&(se.done||0)>0}));
    lines.push(pRow({label:'深度标注',done:a.done||0,total:a.total||0,
      badge:stage==='annotate'?'进行中':'',
      extra:(a.failed?'失败'+a.failed:'')+(a.pending?' 待'+(a.pending):''),
      eta:stage==='annotate'?b.eta_seconds:null,
      doneFlag:stage!=='annotate'&&(a.total||0)>0&&(a.done||0)>=(a.total||0)}));
    lines.push(pRow({label:'向量化',done:e.done||0,total:e.total||0,
      badge:['embed','store','sync'].indexOf(stage)>=0?'进行中':'',
      doneFlag:['embed','store','sync'].indexOf(stage)<0&&(e.total||0)>0&&(e.done||0)>=(e.total||0)}));

    blocks.push('<div class="pgroup">#'+b.id+' '+pesc((b.title||'').slice(0,30))
      +(b.job_status?' · '+pesc(b.job_status):'')
      +(b.elapsed_seconds?' · 已跑'+pFmtSec(b.elapsed_seconds):'')
      +(b.note?' · <span style="color:#8a8478">'+pesc(b.note)+'</span>':'')
      +'</div>'+lines.join(''));
  });

  // ---- 长篇分析 ----
  var lfLines=[];
  (d.longform||[]).forEach(function(l){
    if(l.status==='ready')return;
    var bad=l.idle_seconds!=null&&l.idle_seconds>900;
    lfLines.push(pRow({label:'#'+l.book_id+' '+(l.title||'').slice(0,22),
      badge:'长篇·'+(l.stage||''),done:l.done||0,total:l.total||0,
      extra:(l.failed?'失败批'+l.failed+' ':'')+(bad?'已停'+pFmtSec(l.idle_seconds):'运行中'),
      eta:null,stalled:bad,
      doneFlag:l.total>0&&l.done>=l.total}));
  });
  if(lfLines.length)blocks.push('<div class="pgroup">长篇分析</div>'+lfLines.join(''));

  // ---- 全书蒸馏 ----
  var dsLines=[];
  (d.distill||[]).forEach(function(x){
    if(x.status==='ready')return;
    dsLines.push(pRow({label:'#'+x.book_id+' '+(x.title||'').slice(0,22),
      badge:'蒸馏'+(x.stage?'·'+x.stage:''),done:x.done||0,total:x.total||0,
      extra:x.status==='failed'?'失败':'',
      doneFlag:x.total>0&&x.done>=x.total}));
  });
  if(dsLines.length)blocks.push('<div class="pgroup">全书蒸馏</div>'+dsLines.join(''));

  box.innerHTML=blocks.length?blocks.join('')
    :'<div class="prow"><div class="pname"><b style="font-weight:400;color:#8a8478">暂无运行中的任务</b></div>'
     +'<div class="pbar-mini"><span style="width:0"></span></div><div class="pmeta"></div></div>';
}
'''

src = src[:i] + NEW + src[j:]
io.open(P, "w", encoding="utf-8").write(src)
print("OK 重写 loadLiveProgress")
