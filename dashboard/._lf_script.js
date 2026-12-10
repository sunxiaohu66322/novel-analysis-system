// ---------------------------------------------------------------- 大纲 / 细纲 / 复写包 / 人物卡 / 复写与成书
// 约定：本段所有函数都用 function 声明（有提升），底部统一挂事件、在 loadStructure 之后调用。
let structureTimer = null;
let lfTab = 'outline';
let lfStatus = null;
let beatsList = [];
let cardsList = [];
let rewriteTimer = null;

const LF_TABS = ['outline', 'beats', 'pack', 'cards'];
const LF_MD = {
  outline: (id) => `/longform/runs/${id}/outline.md`,
  beats: (id) => (beatsChapter() ? `/longform/runs/${id}/beats/${beatsChapter()}.md` : `/longform/runs/${id}/beats.json`),
  pack: (id) => `/longform/runs/${id}/rewrite-pack.md`,
  cards: (id) => `/longform/runs/${id}/cards.md`,
};
const LF_JSON = {
  outline: (id) => `/longform/runs/${id}/outline.json`,
  beats: (id) => `/longform/runs/${id}/beats.json`,
  pack: (id) => `/longform/runs/${id}/rewrite-pack.json`,
  cards: (id) => `/longform/runs/${id}/cards.json`,
};

function show(id, visible) {
  const node = $(id);
  if (!node) return;
  node.classList.toggle('hidden', !visible);
}

function escapeHtml(value) {
  const node = document.createElement('div');
  node.textContent = String(value == null ? '' : value);
  return node.innerHTML;
}

function safeSet(id, text) {
  const node = $(id);
  if (node) node.textContent = String(text == null ? '' : text);
}

function parseChapters(spec) {
  const out = new Set();
  for (const part of String(spec || '').split(',')) {
    const item = part.trim();
    if (!item) continue;
    const range = item.split('-').map((x) => Number(x.trim()));
    if (range.length === 2 && range[0] > 0 && range[1] >= range[0]) {
      for (let c = range[0]; c <= range[1]; c += 1) out.add(c);
    } else if (Number(item) > 0) {
      out.add(Number(item));
    }
  }
  return [...out].sort((a, b) => a - b);
}

function beatsChapter() {
  const node = $('beats-chapter');
  return node ? String(node.value || '') : '';
}

// 带状态码的文本抓取：409/404 不抛红，交给调用者按「暂未生成」处理
async function lfText(url) {
  const response = await fetch(api + url, { cache: 'no-store' });
  const text = await response.text();
  return { ok: response.ok, status: response.status, text: text || '' };
}

// 20 行出头的极简 markdown 渲染：标题 / 表格 / 列表 / 分隔线 / 段落
function lfMd(src) {
  const lines = String(src == null ? '' : src).replace(/\r\n?/g, '\n').split('\n');
  const heads = ['300px 1fr', '200px 1fr', '150px 1fr', '130px 1fr', '110px 1fr'];
  const out = [];
  let cells = null;
  const closeTable = () => {
    if (!cells) return;
    out.push('<div style="overflow:auto"><table><tbody>' + cells.join('') + '</tbody></table></div>');
    cells = null;
  };
  for (const raw of lines) {
    const line = raw.replace(/\s+$/, '');
    if (/^\s*\|.*\|\s*$/.test(line)) {
      const items = line.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map((x) => x.trim());
      if (items.every((x) => /^:?-{2,}:?$/.test(x))) continue;
      if (!cells) cells = [];
      cells.push('<tr>' + items.map((x) => '<td>' + escapeHtml(x) + '</td>').join('') + '</tr>');
      continue;
    }
    closeTable();
    if (!line.trim()) continue;
    const h = line.match(/^(#{1,6})\s+(.*)$/);
    if (h) {
      const level = Math.min(h[1].length, 5);
      const size = heads[level - 1] || heads[4];
      out.push('<div style="display:grid;grid-template-columns:' + size
        + ';gap:14px;margin:16px 0 6px;border-bottom:1px solid var(--line);padding-bottom:4px">'
        + '<span style="color:var(--quiet);font-size:12px">' + escapeHtml(h[1]) + '</span>'
        + '<b style="font-family:var(--serif);font-size:' + (level === 1 ? 18 : 15) + 'px">'
        + escapeHtml(h[2]) + '</b></div>');
      continue;
    }
    if (/^\s*([-*+]|\d+\.)\s+/.test(line)) {
      const ordered = /^\s*\d+\./.test(line);
      out.push('<div style="margin:2px 0 2px 6px">' + (ordered ? '' : '· ')
        + escapeHtml(line.replace(/^\s*([-*+]|\d+\.)\s+/, '')) + '</div>');
      continue;
    }
    if (/^>\s?/.test(line)) {
      out.push('<div style="border-left:3px solid var(--line);padding-left:10px;color:var(--quiet)">'
        + escapeHtml(line.replace(/^>\s?/, '')) + '</div>');
      continue;
    }
    if (/^\s*(---|\*\*\*|___)\s*$/.test(line)) {
      out.push('<hr style="border:0;border-top:1px solid var(--line);margin:14px 0">');
      continue;
    }
    out.push('<div style="margin:5px 0">' + escapeHtml(line) + '</div>');
  }
  closeTable();
  return out.join('') || '<div class="hint">（空）</div>';
}

function lfSetHref(id, href, visible) {
  const node = $(id);
  if (!node) return;
  if (href) {
    node.href = api + href;
    node.setAttribute('download', '');
    node.classList.remove('hidden');
  } else {
    node.classList.add('hidden');
  }
  if (visible === false) node.classList.add('hidden');
}

function lfSyncDownloadLinks() {
  const tab = lfTab;
  const md = runId ? LF_MD[tab](runId) : '';
  const json = runId ? LF_JSON[tab](runId) : '';
  lfSetHref('lf-dl-md', md);
  lfSetHref('lf-dl-json', json);
  if (tab === 'beats' && !beatsChapter()) {
    const node = $('lf-dl-md');
    if (node) node.title = '还没选章：下载的是细纲合集 JSON';
  }
}

function switchTab(tab) {
  lfTab = LF_TABS.includes(tab) ? tab : 'outline';
  for (const name of LF_TABS) {
    const button = document.querySelector(`.lf-tab[data-tab="${name}"]`);
    if (button) button.classList.toggle('active', name === lfTab);
    show('tab-' + name, name === lfTab);
  }
  lfSyncDownloadLinks();
  try { localStorage.setItem('longform-tab', lfTab); } catch (e) {}
  lfHydrate();
}

// 只刷新当前标签，失败只影响这一块
async function lfHydrate() {
  if (!runId) return;
  try {
    if (lfTab === 'outline') await lfLoadOutline();
    else if (lfTab === 'beats') await lfLoadBeats();
    else if (lfTab === 'pack') await lfLoadPack();
    else if (lfTab === 'cards') await lfLoadCards();
  } catch (err) {
    setStatus('读取失败：' + err.message, true);
  }
}

async function lfLoadOutline() {
  const box = $('outline-body');
  if (!runId) { if (box) box.textContent = '还没有 run：先开始分析。'; return; }
  try {
    const res = await lfText(LF_MD.outline(runId));
    if (!res.ok) {
      if (box) box.innerHTML = '<div class="hint">大纲还没有生成（HTTP ' + res.status + '）。点「生成全书大纲」，或在细纲页先把分析跑完。</div>';
      safeSet('outline-hint', '');
      return;
    }
    if (box) box.innerHTML = lfMd(res.text);
    const fromStatus = lfStatus && lfStatus.outline ? lfStatus.outline : {};
    safeSet('outline-hint', fromStatus.generatedAt ? '生成于 ' + fromStatus.generatedAt : '');
  } catch (err) {
    if (box) box.innerHTML = '<div class="hint">大纲读取失败：' + escapeHtml(err.message) + '</div>';
  }
}

async function lfLoadBeatsList() {
  const select = $('beats-chapter');
  if (!select || !runId) return;
  const status = lfStatus && lfStatus.beats ? lfStatus.beats : {};
  let chapters = [];
  if (status.exists || (status.files || 0) > 0) {
    try {
      const data = await getJson(`/longform/runs/${runId}/beats.json`);
      chapters = data.chapters || [];
    } catch (e) { chapters = []; }
  }
  beatsList = chapters;
  const current = select.value;
  select.innerHTML = '<option value="">（选择章）</option>';
  for (const item of chapters) {
    const option = document.createElement('option');
    option.value = item.chapter;
    option.textContent = `第${item.chapter}章 ${item.title || ''}`;
    select.append(option);
  }
  if (current && chapters.some((c) => String(c.chapter) === String(current))) select.value = current;
  safeSet('beats-hint', chapters.length ? `共 ${chapters.length} 章有细纲` : '还没有细纲');
}

async function lfLoadBeats() {
  const box = $('beats-body');
  if (!runId) { if (box) box.textContent = '还没有 run：先开始分析。'; return; }
  await lfLoadBeatsList();
  const chapter = beatsChapter();
  if (!chapter) {
    if (box) box.textContent = beatsList.length
      ? '选一个章号看该章细纲；上方「下载 MD」在未选章时导出细纲合集 JSON。'
      : '还没有细纲：点「生成逐章细纲」（每章一次模型调用，可用右侧输入框只生成部分章）。';
    lfSyncDownloadLinks();
    return;
  }
  try {
    const res = await lfText(`/longform/runs/${runId}/beats/${chapter}.md`);
    if (box) {
      box.innerHTML = res.ok
        ? lfMd(res.text)
        : '<div class="hint">第 ' + escapeHtml(chapter) + ' 章的细纲还没有生成（HTTP ' + res.status + '）。</div>';
    }
  } catch (err) {
    if (box) box.innerHTML = '<div class="hint">细纲读取失败：' + escapeHtml(err.message) + '</div>';
  }
  lfSyncDownloadLinks();
}

async function lfLoadPack() {
  const box = $('pack-body');
  if (!runId) { if (box) box.textContent = '还没有 run：先开始分析。'; return; }
  try {
    const res = await lfText(LF_MD.pack(runId));
    if (box) {
      box.innerHTML = res.ok
        ? lfMd(res.text)
        : '<div class="hint">复写包还没有生成（HTTP ' + res.status + '）。点「生成复写包」。</div>';
    }
    const status = lfStatus && lfStatus.rewritePack ? lfStatus.rewritePack : {};
    safeSet('pack-hint', status.chapters ? `覆盖 ${status.chapters} 章` : '');
  } catch (err) {
    if (box) box.innerHTML = '<div class="hint">复写包读取失败：' + escapeHtml(err.message) + '</div>';
  }
}

async function lfLoadCards() {
  const box = $('cards-body');
  if (!runId) { if (box) box.innerHTML = '<div class="hint">还没有 run：先开始分析。</div>'; return; }
  let state = null;
  try {
    state = await getJson(`/longform/runs/${runId}/cards`);
  } catch (err) {
    if (box) box.innerHTML = '<div class="hint">人物卡暂未生成（接口返回：' + escapeHtml(err.message) + '）。</div>';
    setStatus('人物卡状态不可用：' + err.message, true);
    return;
  }
  const cards = (state && (state.cards || state.people || state.items)) || [];
  cardsList = Array.isArray(cards) ? cards : [];
  const running = !!(state && (state.running || state.job));
  const count = state ? (state.count ?? state.total ?? cardsList.length) : 0;
  if (!cardsList.length) {
    if (box) box.innerHTML = '<div class="hint">'
      + (running ? '人物卡正在生成…' : '还没有人物卡：' + escapeHtml((state && (state.message || state.detail)) || '接口已就绪但没有数据'))
      + '</div>';
  } else {
    const rows = cardsList.map((c) => {
      const name = String((c && (c.name || c.character || c.role_name)) || '');
      const role = String((c && (c.role || c.roles)) || '');
      const identity = String((c && (c.identity || c.identities || c.summary)) || '');
      const missing = c && (c.missingSections ?? c.missing_sections ?? (Array.isArray(c.missing) ? c.missing.length : c.missing));
      const pending = c && (c.pendingSections ?? c.pending_sections ?? (Array.isArray(c.pending) ? c.pending.length : c.pending));
      return '<tr><td><b>' + escapeHtml(name) + '</b></td><td>' + escapeHtml(role)
        + '</td><td>' + escapeHtml(identity) + '</td><td class="num">'
        + escapeHtml(missing ?? 0) + '</td><td class="num">' + escapeHtml(pending ?? 0)
        + '</td><td><button class="plain lf-card-view" type="button" data-name="' + escapeHtml(name)
        + '" style="padding:3px 9px">看</button> <a class="plain" style="padding:3px 9px;text-decoration:none;color:inherit" download href="'
        + api + '/longform/runs/' + runId + '/cards/' + encodeURIComponent(name) + '.md">下载 MD</a></td></tr>';
    }).join('');
    if (box) box.innerHTML = '<table><thead><tr><th>名字</th><th>角色</th><th>身份</th>'
      + '<th>缺节数</th><th>待确认数</th><th>操作</th></tr></thead><tbody>' + rows + '</tbody></table>';
  }
  lfSetHref('cards-all-md', cardsList.length ? LF_MD.cards(runId) : '');
  safeSet('cards-hint', cardsList.length ? `共 ${cardsList.length} 人${running ? ' · 仍在生成' : ''}` : (count ? String(count) : ''));
  // 卡片被点开时看单卡
  document.querySelectorAll('.lf-card-view').forEach((button) => {
    button.onclick = () => lfViewCard(button.getAttribute('data-name'));
  });
}

async function lfViewCard(name) {
  if (!runId || !name) return;
  const box = $('cards-body');
  try {
    const res = await lfText(`/longform/runs/${runId}/cards/${encodeURIComponent(name)}.md`);
    if (!res.ok) {
      setStatus(`人物卡「${name}」暂未生成（HTTP ${res.status}）。`, true);
      return;
    }
    const holder = document.createElement('div');
    holder.className = 'lf-doc';
    holder.style.marginTop = '12px';
    holder.innerHTML = '<div class="row" style="margin-bottom:6px"><b>' + escapeHtml(name)
      + '</b><button class="plain" type="button" id="lf-card-close" style="padding:3px 10px">收起</button></div>'
      + lfMd(res.text);
    if (box) box.append(holder);
    const close = $('lf-card-close');
    if (close) close.onclick = () => holder.remove();
  } catch (err) {
    setStatus('读取人物卡失败：' + err.message, true);
  }
}

async function loadChapterEvents() {
  const box = $('events-body');
  if (!runId) { if (box) box.innerHTML = ''; return; }
  if (box) box.innerHTML = '<div class="hint" style="padding:6px 0">读取中…</div>';
  try {
    const data = await getJson(`/longform/runs/${runId}/chapters.json`);
    const chapters = data.chapters || [];
    if (!chapters.length) {
      if (box) box.innerHTML = '<div class="hint" style="padding:6px 0">还没有逐章档案。</div>';
      return;
    }
    const head = '<div class="hint" style="padding:6px 0">逐章事件表（共 ' + chapters.length
      + ' 章，可对照大纲与细纲）</div><table><thead><tr><th>章</th><th>标题</th><th>功能</th>'
      + '<th>时间</th><th>地点</th><th>人物</th><th>事件</th><th>节拍</th></tr></thead><tbody>';
    const rows = chapters.map((c) => {
      const chips = (c.events || []).map((e) => '<div>· ' + escapeHtml(e) + '</div>').join('');
      return '<tr><td class="num">' + c.chapter + '</td><td>' + escapeHtml(c.title || '')
        + '</td><td>' + escapeHtml(c.function || '') + '</td><td>' + escapeHtml(c.time || '')
        + '</td><td>' + escapeHtml((c.place || []).join('、')) + '</td><td>'
        + escapeHtml((c.persons || []).join('、')) + '</td><td style="min-width:240px">' + chips
        + '</td><td class="num">' + ((c.beats || []).length) + '</td></tr>';
    }).join('');
    if (box) box.innerHTML = head + rows + '</tbody></table>';
    show('events-body', true);
  } catch (err) {
    if (box) box.innerHTML = '<div class="hint" style="padding:6px 0">逐章档案不可用：'
      + escapeHtml(err.message) + '</div>';
    show('events-body', true);
  }
}

async function loadStructure() {
  if (!runId) {
    safeSet('structure-status', '还没有 run：先在上面开始分析。');
    lfSyncDownloadLinks();
    return;
  }
  try {
    const s = await getJson(`/longform/runs/${runId}/outline`);
    lfStatus = s || {};
    const outline = lfStatus.outline || {};
    const beats = lfStatus.beats || {};
    const pack = lfStatus.rewritePack || {};
    const running = lfStatus.running || {};
    const bits = [
      `逐章档案 ${lfStatus.chaptersWithProfile || 0} 章`,
      outline.exists ? `大纲 ${outline.parts} 幕${outline.degraded ? '（兜底）' : ''}` : '暂无大纲',
      beats.exists ? `细纲 ${beats.files || beats.chapters || 0} 章` : '暂无细纲',
      pack.exists ? `复写包 ${pack.chapters || 0} 章` : '暂无复写包',
    ];
    if (running.outline || running.beats) bits.push('正在生成…');
    if ((lfStatus.missingChapters || []).length) bits.push(`缺章 ${lfStatus.missingChapters.length}`);
    safeSet('structure-status', bits.join(' · '));
    lfSyncDownloadLinks();
    await lfHydrate();
    await loadChapterEvents();
  } catch (err) {
    safeSet('structure-status', '读取失败：' + err.message);
    setStatus('大纲状态读取失败：' + err.message, true);
  }
}

async function waitJob(kind, doneCheck, onTick) {
  const started = Date.now();
  while (Date.now() - started < 4 * 60 * 60 * 1000) {
    await new Promise((r) => setTimeout(r, 4000));
    const s = await getJson(`/longform/runs/${runId}/outline`);
    if (onTick) onTick(s);
    const running = s.running || {};
    if (!running[kind]) return s;
  }
  throw new Error('等待超时');
}

// ---------------------------------------------------------------- 复写与成书
function bookProgress(state) {
  const total = Number((state && (state.total ?? state.totalChapters ?? state.chapters_total)) || 0);
  const done = Number(state && (state.done ?? state.completed ?? state.chaptersDone
    ?? (Array.isArray(state.chapters) ? state.chapters.filter((c) => c && (c.status === 'done' || c.done)).length : 0)) || 0);
  const failed = Number((state && (state.failed ?? state.chaptersFailed)) || 0);
  const status = String((state && (state.status || state.state)) || '');
  return { total, done, failed, status };
}

function renderBookState(state) {
  const info = bookProgress(state);
  const row = $('book-progress-row');
  if (row) row.classList.toggle('hidden', !info.total && !info.status);
  const percent = info.total ? Math.min(100, Math.round((100 * info.done) / info.total)) : (info.status === 'completed' ? 100 : 0);
  const bar = $('book-bar');
  if (bar) bar.style.width = percent + '%';
  safeSet('book-count', `${info.done}/${info.total || '—'} 章${info.failed ? ' · 失败 ' + info.failed : ''}`
    + (info.status ? ' · ' + info.status : ''));
  safeSet('book-status', info.status
    ? `复写状态：${info.status} · 已完成 ${info.done}/${info.total || '?'} 章`
    : '生成本书正文用复写包驱动外部生成 API，装配成书把正文拼成 MD / TXT。');
  const finished = info.status === 'completed' || (info.total > 0 && info.done >= info.total);
  lfSetHref('book-md', runId && finished ? `/longform/runs/${runId}/book.md` : '');
  lfSetHref('book-txt', runId && finished ? `/longform/runs/${runId}/book.txt` : '');
  return finished;
}

async function refreshBook() {
  const idNow = runId;
  if (!idNow) { safeSet('book-status', '还没有 run：先开始分析。'); return; }
  let state = null;
  try {
    state = await getJson(`/longform/runs/${idNow}/rewrite`);
  } catch (err) {
    safeSet('book-hint', '复写状态暂不可用：' + err.message);
    if (rewriteTimer) { clearInterval(rewriteTimer); rewriteTimer = null; }
    return;
  }
  if (idNow !== runId) return;
  const finished = renderBookState(state);
  if (finished && rewriteTimer) { clearInterval(rewriteTimer); rewriteTimer = null; }
}

function startBookPolling() {
  if (!rewriteTimer) rewriteTimer = setInterval(() => { refreshBook(); }, 5000);
}
