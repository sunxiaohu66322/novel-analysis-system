// 运行时冒烟：用 VM 跑页面脚本（假 DOM + 假 fetch），断言没有隐式全局错误、标签切换与各区块渲染正常
const fs = require('fs');
const vm = require('vm');
const html = fs.readFileSync(process.argv[2], 'utf8');
const js = html.match(/<script>([\s\S]*?)<\/script>/)[1];

const feed = {
  '/api/v1/books': [{ id: 7, title: '测试书', current_version: 1 }],
  '/api/v1/longform/model': { runtime: { summary: {}, unsupported: [] }, budget: {}, tokenizer: { mode: 'x' }, token_sample: { tokens: 1 } },
  '/api/v1/books/7/longform': {
    run: { id: 11, status: 'completed', stage: 'done', model: 'm', total_batches: 2, completed_batches: 2, coverage: 1, elapsed_ms: 1000 },
    stats: {}, batches: [], summaries: [],
  },
  '/api/v1/longform/runs/11/outline': {
    runId: 11, chaptersWithProfile: 3, missingChapters: [4],
    outline: { exists: true, parts: 2, degraded: false, generatedAt: '2026-12-10' },
    beats: { exists: true, files: 2, chapters: 2 },
    rewritePack: { exists: true, chapters: 2, generatedAt: '2026-12-10' },
    running: { outline: false, beats: false },
  },
  '/api/v1/longform/runs/11/outline.md': '# 全书大纲\n\n## 第一幕\n\n| 章 | 功能 |\n| --- | --- |\n| 1 | 起 |\n\n- 事件一\n- 事件二\n',
  '/api/v1/longform/runs/11/beats.json': { chapters: [{ chapter: 1, title: '开门' }, { chapter: 2, title: '冲突' }] },
  '/api/v1/longform/runs/11/beats/1.md': '### 第1章 开门\n\n- 节拍A\n',
  '/api/v1/longform/runs/11/rewrite-pack.md': '# 复写包\n\n## 全局指令\n\n- 保持人称\n',
  '/api/v1/longform/runs/11/chapters.json': { chapters: [{ chapter: 1, title: '开门', function: '起', events: ['a'], beats: [1, 2] }] },
  '/api/v1/longform/runs/11/cards': { count: 2, cards: [
    { name: '张三', role: '主角', identity: '书生', missingSections: 1, pendingSections: 0 },
    { name: '李四', role: '配角', identity: '掌柜', missingSections: 0, pendingSections: 2 },
  ] },
  '/api/v1/longform/runs/11/cards/张三.md': '## 张三\n\n身份：书生\n',
  '/api/v1/longform/runs/11/rewrite': { status: 'running', total: 5, done: 2 },
};

const makeNode = (id) => {
  const node = {
    id, children: [], style: {}, attrs: {}, _html: '',
    classList: {
      _s: new Set(),
      add(...c) { c.forEach((x) => this._s.add(x)); },
      remove(...c) { c.forEach((x) => this._s.delete(x)); },
      toggle(c, on) { if (on === undefined) on = !this._s.has(c); if (on) this._s.add(c); else this._s.delete(c); return on; },
      contains(c) { return this._s.has(c); },
    },
    append(...kids) { this.children.push(...kids); },
    remove() {},
    setAttribute(k, v) { this.attrs[k] = v; },
    getAttribute(k) { return this.attrs[k]; },
    get textContent() { return this._text || ''; },
    set textContent(v) { this._text = String(v); this._html = ''; },
    get innerHTML() { return this._html; },
    set innerHTML(v) { this._html = String(v); },
    querySelector() { return makeNode('q'); },
    querySelectorAll() { return []; },
    appendChild(){}, onchange: null, onclick: null, disabled: false, value: '',
  };
  return node;
};

const nodes = new Map();
const store = new Map();
const document = {
  getElementById(id) { if (!nodes.has(id)) { if (!store.has(id)) store.set(id, false); nodes.set(id, makeNode(id)); } return nodes.get(id); },
  createElement(tag) { const n = makeNode('$' + tag); n.tagName = tag; return n; },
  querySelector(sel) {
    const m = /data-tab="([^"]+)"/.exec(sel);
    if (m) { const n = document.getElementById('tabbtn-' + m[1]); return n; }
    return makeNode('sel:' + sel);
  },
  querySelectorAll(sel) {
    if (sel === '.lf-tab') return ['outline', 'beats', 'pack', 'cards'].map((t) => document.getElementById('tabbtn-' + t));
    return [];
  },
};

const calls = [];
const fetch = async (url, options) => {
  const path = String(url).replace(/^https?:\/\/[^/]+/, '').split('?')[0];
  calls.push((options && options.method ? options.method + ' ' : 'GET ') + path);
  if (path.startsWith('http://127.0.0.1:8010') || /:8010/.test(String(url))) throw new Error('no live');
  if (Object.prototype.hasOwnProperty.call(feed, path)) {
    const body = feed[path];
    if (typeof body === 'string') return { ok: true, status: 200, text: async () => body, json: async () => JSON.parse(body) };
    return { ok: true, status: 200, text: async () => JSON.stringify(body), json: async () => body };
  }
  return { ok: false, status: 409, text: async () => '{"detail":"还没有生成"}', json: async () => ({ detail: '还没有生成' }) };
};

const errors = [];
const sandbox = {
  document, fetch, console, setTimeout: (fn) => { return 1; }, setInterval: () => 1, clearInterval: () => {},
  localStorage: { getItem: () => null, setItem: () => {} },
  navigator: { clipboard: { writeText: async () => {} } },
  location: { protocol: 'http:', hostname: '127.0.0.1' },
  Math, JSON, Date, Number, String, Array, Object, Set, Map, Promise, RegExp, Error, isNaN,
  encodeURIComponent, decodeURIComponent, parseInt, parseFloat, Boolean,
};
sandbox.window = sandbox;
vm.createContext(sandbox);

const sleep = (ms) => new Promise((r) => setTimeout_real(r, ms));
const setTimeout_real = global.setTimeout;

(async () => {
  try { vm.runInContext(js, sandbox, { filename: 'longform.html' }); }
  catch (err) { errors.push('boot: ' + err.message); }

  await sleep(150);
  const ids = (n) => document.getElementById(n);
  const check = [];
  const statusText = ids('structure-status').textContent;
  check.push(['structure-status 有内容', statusText.includes('大纲') || statusText.includes('逐章')]);
  check.push(['outline 渲染了标题/表格', /<table>|第一幕/.test(ids('outline-body').innerHTML)]);
  check.push(['下载 MD href 指向 outline.md', String(ids('lf-dl-md').href).endsWith('/longform/runs/11/outline.md')]);

  // 切到细纲
  ids('tabbtn-beats').onclick();
  await sleep(80);
  check.push(['细纲下拉有 2 章', ids('beats-chapter').innerHTML.includes('第1章') && ids('beats-chapter').innerHTML.includes('第2章')]);
  ids('beats-chapter').value = '1';
  await ids('beats-chapter').onchange();
  await sleep(60);
  check.push(['细纲正文渲染', /第1章/.test(ids('beats-body').innerHTML)]);
  check.push(['下载 MD 指向 beats/1.md', String(ids('lf-dl-md').href).endsWith('/beats/1.md')]);

  // 复写包
  ids('tabbtn-pack').onclick();
  await sleep(60);
  check.push(['复写包正文渲染', /复写包/.test(ids('pack-body').innerHTML)]);

  // 人物卡
  ids('tabbtn-cards').onclick();
  await sleep(80);
  check.push(['人物卡表格', /张三/.test(ids('cards-body').innerHTML) && /李四/.test(ids('cards-body').innerHTML)]);
  check.push(['全部下载 MD', String(ids('cards-all-md').href).endsWith('/cards.md')]);

  // 复写与成书
  await ids('btn-rewrite').onclick();
  await sleep(50);
  check.push(['复写进度 2/5', /2\/5/.test(ids('book-count').textContent)]);
  await ids('btn-assemble').onclick();
  await sleep(50);
  check.push(['装配失败不抛（hint 有内容）', ids('book-hint').textContent.length > 0]);

  const failed = check.filter((c) => !c[1]);
  check.forEach((c) => console.log((c[1] ? 'ok   ' : 'FAIL ') + c[0]));
  console.log('term errors:', errors.length ? errors : 'none');
  const statusErr = ids('status').textContent;
  console.log('status bar:', statusErr);
  console.log(failed.length || errors.length ? 'SMOKE_FAIL' : 'SMOKE_PASS');
})();
