// ---------------------------------------------------------------- 事件绑定
function lfPickTabFromStorage() {
  let saved = '';
  try { saved = localStorage.getItem('longform-tab') || ''; } catch (e) {}
  return LF_TABS.includes(saved) ? saved : 'outline';
}

document.querySelectorAll('.lf-tab').forEach((button) => {
  button.onclick = () => switchTab(button.getAttribute('data-tab'));
});

$('btn-outline').onclick = async () => {
  if (!runId) { setStatus('先选一本书。', true); return; }
  $('btn-outline').disabled = true;
  try {
    await getJson(`/longform/runs/${runId}/outline`, { method: 'POST' });
    safeSet('structure-status', '大纲生成中…');
    await waitJob('outline', null, null);
    await loadStructure();
  } catch (err) {
    setStatus('大纲生成失败：' + err.message, true);
  } finally {
    $('btn-outline').disabled = false;
  }
};

$('btn-beats').onclick = async () => {
  if (!runId) { setStatus('先选一本书。', true); return; }
  const wanted = parseChapters($('beats-filter').value);
  $('btn-beats').disabled = true;
  try {
    const query = wanted.length ? `?chapters=${wanted.join(',')}` : '';
    await getJson(`/longform/runs/${runId}/beats${query}`, { method: 'POST' });
    safeSet('structure-status', `细纲生成中…（${wanted.length ? wanted.length + ' 章' : '全部章节'}，每章一次模型调用）`);
    await waitJob('beats', null, (s) => {
      const beats = (s && s.beats) || {};
      safeSet('structure-status', `细纲生成中… 已完成 ${beats.files || beats.chapters || 0} 章`);
    });
    await loadStructure();
  } catch (err) {
    setStatus('细纲生成失败：' + err.message, true);
  } finally {
    $('btn-beats').disabled = false;
  }
};

$('btn-pack').onclick = async () => {
  if (!runId) { setStatus('先选一本书。', true); return; }
  $('btn-pack').disabled = true;
  try {
    const pack = await getJson(`/longform/runs/${runId}/rewrite-pack`, { method: 'POST' });
    safeSet('structure-status', `复写包已生成：${pack.chapters || 0} 章`);
    await loadStructure();
  } catch (err) {
    setStatus('复写包生成失败：' + err.message, true);
  } finally {
    $('btn-pack').disabled = false;
  }
};

$('pack-copy').onclick = async () => {
  if (!runId) { setStatus('先选一本书。', true); return; }
  try {
    const pack = await getJson(`/longform/runs/${runId}/rewrite-pack.json`);
    await navigator.clipboard.writeText(pack.globalPrompt || '');
    setStatus('全局指令已复制，可粘到任意生成 API 的 system。');
  } catch (err) {
    setStatus('复制失败：' + err.message, true);
  }
};

$('btn-cards').onclick = async () => {
  if (!runId) { setStatus('先选一本书。', true); return; }
  try { await lfLoadCards(); } catch (err) { setStatus('人物卡读取失败：' + err.message, true); }
};

$('btn-events').onclick = () => { loadChapterEvents(); };

$('beats-chapter').onchange = async () => {
  lfSyncDownloadLinks();
  try { await lfLoadBeats(); } catch (err) { setStatus('读取细纲失败：' + err.message, true); }
};

$('btn-rewrite').onclick = async () => {
  if (!runId) { setStatus('先选一本书。', true); return; }
  const wanted = parseChapters($('rewrite-chapters').value);
  $('btn-rewrite').disabled = true;
  try {
    const query = wanted.length ? `?chapters=${wanted.join(',')}` : '';
    const payload = await getJson(`/longform/runs/${runId}/rewrite${query}`, { method: 'POST' });
    safeSet('book-hint', `已提交复写：${wanted.length ? wanted.length + ' 章' : '全书'}`);
    renderBookState(payload);
    startBookPolling();
    setStatus('复写任务已提交，进度每 5 秒刷新一次。');
  } catch (err) {
    setStatus('复写提交失败：' + err.message, true);
    safeSet('book-hint', '复写接口暂不可用：' + err.message);
  } finally {
    $('btn-rewrite').disabled = false;
  }
};

$('btn-assemble').onclick = async () => {
  if (!runId) { setStatus('先选一本书。', true); return; }
  $('btn-assemble').disabled = true;
  try {
    await getJson(`/longform/runs/${runId}/assemble`, { method: 'POST' });
    safeSet('book-hint', '装配进行中，完成后出现 MD / TXT 下载。');
    startBookPolling();
    setTimeout(() => { refreshBook(); }, 1500);
  } catch (err) {
    setStatus('装配失败：' + err.message, true);
    safeSet('book-hint', '装配接口暂不可用：' + err.message);
  } finally {
    $('btn-assemble').disabled = false;
  }
};

// 选书 / 切 run 后刷新结构区（整块 try，单块失败不影响其它）
async function selectBookWithStructure(bookId) {
  try { await selectBook(bookId); } catch (err) { setStatus('选书失败：' + err.message, true); }
  lfStatus = null;
  beatsList = [];
  cardsList = [];
  try { await loadStructure(); } catch (err) { setStatus('结构区刷新失败：' + err.message, true); }
  try { await loadChapterEvents(); } catch (err) {}
  try { await refreshBook(); } catch (err) {}
}

switchTab(lfPickTabFromStorage());
