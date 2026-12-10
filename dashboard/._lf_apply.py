import io, sys, re

base = '/home/dev/novel-rag/dashboard/'
p = base + 'longform.html'
raw = open(p, 'rb').read().decode('utf-8')
html = raw

# 1) 样式：在 .lp-head 规则之后插入标签页样式
css_anchor = ".lp-head span:last-child{color:#6b665c;font-variant-numeric:tabular-nums;white-space:nowrap}\n"
css_add = css_anchor + """.lf-tabs{display:flex;gap:6px;align-items:center;flex-wrap:wrap;border-bottom:1px solid var(--line);margin:12px 0 10px;padding-bottom:8px}
.lf-tab{border:1px solid var(--line);background:#fff;color:var(--quiet);padding:6px 14px;font-size:13px}
.lf-tab:hover{border-color:var(--red);color:var(--ink)}
.lf-tab.active{background:var(--red);border-color:var(--red);color:#fff;font-weight:700}
.lf-tab-body{min-height:40px}
.lf-doc{border:1px solid var(--line);background:#fff;padding:14px 16px;max-height:560px;overflow:auto;font-size:14px;line-height:1.75}
.lf-doc b{font-weight:700}
.lf-sub{margin-top:16px;border-top:1px dashed var(--line);padding-top:12px}
.lf-doc table{font-size:12px}
"""
assert css_anchor in html
html = html.replace(css_anchor, css_add, 1)

# 2) 主面板 + 新面板：整段替换旧的 structure-panel
start = html.index('  <div class="panel" id="structure-panel">')
end = html.index('</main>', start)
old = html[start:end]
assert 'outline-body' in old and 'events-body' in old and 'beats-body' in old, old[:200]
block = open(base + '._lf_block.html', 'rb').read().decode('utf-8')
html = html[:start] + block.lstrip('\n') + '\n' + html[end:]

# 3) JS：从「大纲 / 细纲 / 复写包」分隔线开始，到 loadModel(); loadBooks(); ... 之前整段替换
js_start_marker = '// ---------------------------------------------------------------- 大纲 / 细纲 / 复写包'
js = html.index(js_start_marker)
tail_marker = 'loadModel();\nloadBooks();\nloadChapterEvents();\n'
js_end = html.index(tail_marker, js)
lead = open(base + '._lf_script.js', 'rb').read().decode('utf-8')
bind = open(base + '._lf_bind.js', 'rb').read().decode('utf-8')
html = html[:js] + lead + '\n' + bind + '\n' + html[js_end:]

open(p, 'wb').write(html.encode('utf-8'))
print('written', len(html), 'bytes; css+html+js replaced')
