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

const appendLog = [];
const makeNode = (id) => {
  const node = {
    id, children: [], style: {}, attrs: {}, _html: '', _text: '',
    classList: {
      _s: new Set(),
      add(...c) { c.forEach((x) => this._s.add(x)); },
      remove(...c) { c.forEach((x) => this._s.delete(x)); },
      toggle(c, on) { if (on === undefined) on = !this._s.has(c); if (on) this._s.add(c); else this._s.delete(c); return on; },
      contains(c) { return this._s.has(c); },
    },
    append(...kids) { this.children.push(...kids);
      if (this.tagName === "select" && !this.value) {
        const first = kids.find((k) => k && k.value !== undefined && k.value !== "");
        if (first) { this.value = String(first.value); appendLog.push(["select-default", this.id, this.value]); }
      }
    },
    get options() {
      if (!this._options) {
        const self = this;
        self._options = { get length() {
          const n = (self.innerHTML || "").split("<option").length - 1; return n;
        } };
      }
      return this._options;
    },
    remove() {},
    setAttribute(k, v) { this.attrs[k] = v; },
    getAttribute(k) { return this.attrs[k]; },
    get href() { return this._href || ''; },
    set href(v) { this._href = String(v); },
    get value() { return this._value === undefined ? '' : String(this._value); },
    set value(v) { this._value = String(v); },
    get title() { return this._title || ''; },
    set title(v) { this._title = String(v); },
    get textContent() { return this._text; },
    set textContent(v) { this._text = String(v); this._html = ''; },
    get innerHTML() { return this._html; },
    set innerHTML(v) { this._html = String(v); this._text = ''; },
    querySelector(sel) { return makeNode('q:' + sel); },
    qsa2() { return []; },
    appendChild() {}, onchange: null, onclick: null, disabled: false, title: '',
  };
  return node;
};

const nodes = new Map();
const document = {
  getElementById(id) { if (!nodes.has(id)) nodes.set(id, makeNode(id)); return nodes.get(id); },
  createElement(tag) { const n = makeNode('$' + tag); n.tagName = tag; return n; },
  querySelector(sel) {
    const m = /data-tab="([^"]+)"/.exec(sel);
    return m ? document.getElementById('tabbtn-' + m[1]) : makeNode('sel:' + sel);
  },
  querySelectorAll(sel) {
    if (sel === '.lf-tab') return ['outline', 'beats', 'pack', 'cards'].map((t) => document.getElementById('tabbtn-' + t));
    return [];
  },
};

document.getElementById('book').tagName = 'select';
document.getElementById('beats-chapter').tagName = 'select';

const log = [];
const fakeFetch = async (url, options) => {
  global.setTimeout(function () { if (fakeFetch.boom) throw fakeFetch.boom; }, 0);
  const p = String(url).replace(/^https?:\/\/[^/]+/, '').split('?')[0];
  log.push((options && options.method ? options.method + ' ' : 'GET ') + p);
  if (String(url).indexOf(':8010') !== -1) throw new Error('live down');
  if (Object.prototype.hasOwnProperty.call(feed, p)) {
    const body = feed[p];
    if (typeof body === 'string') return { ok: true, status: 200, text: async () => body, json: async () => JSON.parse(body) };
    return { ok: true, status: 200, text: async () => JSON.stringify(body), json: async () => body };
  }
  return { ok: false, status: 409, text: async () => '{"detail":"no"}', json: async () => ({ detail: 'no' }) };
};

const errors = [];
const sandbox = {
  document, fetch: fakeFetch, console, process,
  setTimeout: () => 1, setInterval: () => 1, clearInterval: () => {}, clearTimeout: () => {},
  localStorage: { getItem: () => null, setItem: () => {} },
  navigator: { clipboard: { writeText: async () => {} } },
  location: { protocol: 'http:', hostname: '127.0.0.1' },
  Math, JSON, Date, Number, String, Array, Object, Set, Map, Promise, RegExp, Error, isNaN,
  encodeURIComponent, decodeURIComponent, parseInt, parseFloat, Boolean,
};
sandbox.window = sandbox;
vm.createContext(sandbox);

const rt = global.setTimeout;
const sleep = (ms) => new Promise((r) => rt(r, ms));

(async () => {
  try { vm.runInContext(js, sandbox, { filename: 'longform.html' }); } catch (err) { errors.push('boot: ' + err.message); console.log('BOOTERR', err.stack.split('\n').slice(0,3).join(' | ')); }

  console.log('ST before', JSON.stringify(document.getElementById('structure-status')._text));
  process.on('unhandledRejection', (e) => { console.log('UNHANDLED', e && e.message, e && e.stack && e.stack.split('\n').slice(0,3).join(' | ')); });
  sandbox.loadModel(); await sandbox.loadBooks(); await sleep(400); if (0) console.log("APPENDLOG", JSON.stringify(appendLog.slice(0,5)));console.log("SYSBAR", document.getElementById("sysbar").textContent, "BOOKHTML", document.getElementById("book").innerHTML.length);console.log("TRACE", JSON.stringify(log.slice(0,6)), JSON.stringify(document.getElementById("book").value), JSON.stringify(sandbox.runId));
  console.log('ST after', JSON.stringify(document.getElementById('structure-status')._text));
  try { const r = await sandbox.getJson('/longform/runs/11/outline'); console.log('DIRECT STATUS OK', Object.keys(r).join(',')); } catch (e) { console.log('DIRECT ERR', e.message); }
  try { await sandbox.loadStructure(); console.log('MANUAL loadStructure OK'); } catch (e) { console.log('MANUAL ERR', e.message, (e.stack||'').split('\n').slice(0,3).join(' | ')); }
  const node = (n) => document.getElementById(n);
  const check = [];

  check.push(['structure-status 有内容', node('structure-status').textContent.includes('大纲') && node('structure-status').textContent.includes('逐章')]);
  check.push(['outline 渲染了标题与表格', /<table>/.test(node('outline-body').innerHTML) && /第一幕/.test(node('outline-body').innerHTML)]);
  check.push(['下载 MD → outline.md', String(node('lf-dl-md').href).endsWith('/longform/runs/11/outline.md')]);

  node('tabbtn-beats').onclick();
  await sleep(150);
  check.push(['细纲下拉 2 章', node('beats-chapter').innerHTML.includes('第1章') && node('beats-chapter').innerHTML.includes('第2章')]);
  node('beats-chapter').value = '1';
  await node('beats-chapter').onchange();
  await sleep(100);
  check.push(['细纲正文渲染', /第1章/.test(node('beats-body').innerHTML)]);
  check.push(['下载 MD → beats/1.md', String(node('lf-dl-md').href).endsWith('/beats/1.md')]);

  node('tabbtn-pack').onclick();
  await sleep(100);
  check.push(['复写包正文渲染', /复写包/.test(node('pack-body').innerHTML)]);

  node('tabbtn-cards').onclick();
  await sleep(150);
  check.push(['人物卡表格', /张三/.test(node('cards-body').innerHTML) && /李四/.test(node('cards-body').innerHTML)]);
  check.push(['全部下载 MD → cards.md', String(node('cards-all-md').href).endsWith('/cards.md')]);

  await node('btn-rewrite').onclick();
  await sleep(100);
  check.push(['复写进度 2/5', /2\/5/.test(node('book-count').textContent)]);
  await node('btn-assemble').onclick();
  await sleep(100);
  check.push(['装配失败不抛、hint 有内容', node('book-hint').textContent.length > 0]);
  check.push(['状态栏有最新消息', node('status').textContent.length > 0]);

  const failed = check.filter((c) => !c[1]);
  check.forEach((c) => console.log((c[1] ? 'ok   ' : 'FAIL ') + c[0]));
  console.log('term errors:', errors.length ? errors : 'none');
  console.log('status bar:', node('status').textContent);
  console.log('fetch calls:', log.length);
  console.log(failed.length || errors.length ? 'SMOKE_FAIL' : 'SMOKE_PASS');
})();
