// 用可注入的 escapeHtml 判断渲染器逻辑本身对不对（不受模拟 DOM 的 textContent 限制）
const fs = require('fs');
const vm = require('vm');
const html = fs.readFileSync('/home/dev/novel-rag/dashboard/longform.html', 'utf8');
const pageJs = html.match(/<script>([\s\S]*?)<\/script>/)[1];

const ctx = {
  console, Math, JSON, Date, Number, String, Array, Object, Set, Map, Promise, RegExp, Error, isNaN,
  encodeURIComponent, decodeURIComponent, parseInt, parseFloat, Boolean, fetch: async () => ({ ok: false }),
  setTimeout, setInterval, clearInterval, localStorage: { getItem: () => null, setItem: () => {} },
  navigator: { clipboard: { writeText: async () => {} } }, location: { protocol: 'http:', hostname: 'x' },
};
// 最小可用的假 document：createElement 里 textContent→innerHTML 做真转义
const mkEl = () => {
  const el = {
    style: {}, attrs: {}, classList: { add() {}, remove() {}, toggle() {}, contains: () => false },
    children: [], append(...k) { this.children.push(...k); }, remove() {},
    setAttribute(k, v) { this.attrs[k] = v; }, getAttribute(k) { return this.attrs[k]; },
    _text: '', _html: '', value: '', href: '', title: '', disabled: false,
    get textContent() { return this._text; }, set textContent(v) { this._text = String(v); },
    get innerHTML() { return this._html; }, set innerHTML(v) { this._html = String(v); },
    querySelector: () => mkEl(), querySelectorAll: () => [],
  };
  return el;
};
ctx.document = {
  createElement: (tag) => {
    const el = mkEl();
    el.tagName = tag;
    // 复刻浏览器行为：textContent 会被 innerHTML 读成转义后的 HTML
    Object.defineProperty(el, 'textContent', {
      get() { return this._text || (this._html || '').replace(/<[^>]*>/g, ''); },
      set(v) {
        this._text = String(v);
        this._html = this._text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
      },
    });
    return el;
  },
  getElementById: () => mkEl(), querySelector: () => mkEl(), querySelectorAll: () => [],
};
vm.createContext(ctx);
vm.runInContext(pageJs.slice(0, pageJs.indexOf('// ---------------------------------------------------------------- 大纲 / 细纲')) +
  '\nlfMd = function (src) { return ""; };', ctx, { filename: 'prelude' });

const escSrc = pageJs.match(/function escapeHtml\(value\) \{[\s\S]*?\n\}\n/)[0];
const lfMdSrc = pageJs.match(/function lfMd\(src\) \{[\s\S]*?\n\}\n/)[0];
vm.runInContext(escSrc + lfMdSrc + '\nthis.__lfMd = lfMd;', ctx, { filename: 'lfMd' });

const md = [
  '# 全书大纲',
  '',
  '## 第一幕',
  '',
  '| 章 | 功能 |',
  '| --- | --- |',
  '| 1 | 起 |',
  '',
  '- 事件一',
  '- 事件二',
  '',
  '### 小节',
  '普通段落',
].join('\n');
const out = ctx.__lfMd(md);
const checks = [
  ['有标题块', out.includes('display:grid')],
  ['含「全书大纲」', out.includes('全书大纲')],
  ['含「第一幕」', out.includes('第一幕')],
  ['表格转 <table>', out.includes('<table>')],
  ['表格行含「起」', out.includes('>起<')],
  ['列表项渲染', out.includes('事件一') && out.includes('· ')],
  ['三级标题', out.includes('小节')],
  ['段落', out.includes('普通段落')],
];
let fail = 0;
for (const [n, c] of checks) { if (!c) fail++; console.log((c ? 'ok   ' : 'FAIL ') + n); }
console.log('escape test:', JSON.stringify(ctx.__lfMd('<script>alert(1)</script>')).includes('&lt;script&gt;') ? 'ok   转义生效' : 'FAIL 转义缺失');
console.log(fail ? 'MD_FAIL' : 'MD_PASS');
