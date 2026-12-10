const fs = require('fs');
const dir = '/home/dev/novel-rag/dashboard/';
const html = fs.readFileSync(dir + 'longform.html', 'utf8');
const pageJs = html.match(/<script>([\s\S]*?)<\/script>/)[1];
const src = fs.readFileSync(dir + 'aa-lf-smoke.js', 'utf8');
const feedSrc = src.slice(src.indexOf('const feed = {'), src.indexOf('\n};', src.indexOf('const feed = {')) + 3);
const start = src.indexOf('const appendLog = [];');
const end = src.indexOf('vm.createContext(sandbox);');
let fakeDom = src.slice(start, end);

// 修正模拟 DOM 的两个偏差（真实浏览器里都存在）：
// 1) textContent getter 把 _html 也算进去（innerHTML 赋值后 textContent 应包含其中文本）
fakeDom = fakeDom.replace(
  'get textContent() { return this._text; },',
  'get textContent() { return this._text || (this._html || "").replace(/<[^>]*>/g, ""); },'
);
// 2) 沙箱里的 setTimeout 要真的排程（clearInterval 用的 startPolling 不该跑，但 setTimeout 会被 refreshBook 用到）
fakeDom = fakeDom.replace('setTimeout: () => 1,', 'setTimeout: (fn) => global.setTimeout(fn, 0),');
fakeDom += '\nsandbox.__wait = (ms) => new Promise((r) => setTimeout(r, ms));\n';

const body = `
(async () => {
  const H = (id) => document.getElementById(id).innerHTML || '';
  const Ht = (id) => document.getElementById(id).textContent || '';
  const T = (id) => document.getElementById(id)._text || '';
  const F = (id) => document.getElementById(id).href;
  let pass = 0, fail = 0;
  const ok = (name, cond) => { cond ? pass++ : fail++; console.log((cond ? 'ok   ' : 'FAIL ') + name); };

  document.getElementById('book').value = '7';
  await selectBookWithStructure('7');

  ok('结构摘要', T('structure-status').includes('大纲') && T('structure-status').includes('逐章'));
  ok('大纲渲染标题块', H('outline-body').includes('display:grid'));
  ok('大纲渲染表格', H('outline-body').includes('<table>'));
  ok('大纲正文含第一幕', H('outline-body').includes('第一幕'));
  ok('下载MD→outline.md', String(F('lf-dl-md')).endsWith('/longform/runs/11/outline.md'));

  switchTab('beats'); await __wait(300);
  ok('细纲下拉：选项数=2', (H('beats-chapter').match(/<option/g) || []).length === 3);
  ok('细纲下拉含章标题', H('beats-chapter').includes('开门'));
  document.getElementById('beats-chapter').value = '1';
  await document.getElementById('beats-chapter').onchange();
  await __wait(200);
  ok('细纲正文渲染', H('beats-body').includes('第1章'));
  ok('下载MD→beats/1.md', String(F('lf-dl-md')).endsWith('/beats/1.md'));

  switchTab('pack'); await __wait(300);
  ok('复写包渲染', H('pack-body').includes('复写包'));
  ok('下载MD→rewrite-pack.md', String(F('lf-dl-md')).endsWith('/rewrite-pack.md'));

  switchTab('cards'); await __wait(400);
  ok('人物卡表格有行', H('cards-body').includes('<table>') && (H('cards-body').match(/<tr>/g) || []).length === 3);
  ok('人物卡名字', H('cards-body').includes('张三') && H('cards-body').includes('李四'));
  ok('全部下载MD→cards.md', String(F('cards-all-md')).endsWith('/cards.md'));

  await document.getElementById('btn-rewrite').onclick();
  ok('复写进度 2/5', /2\\/5/.test(Ht('book-count')));
  await document.getElementById('btn-assemble').onclick();
  await __wait(150);
  ok('装配接口 404 时给出提示不抛', Ht('book-hint').length > 0);
  ok('状态栏有文案', Ht('status').length > 0);
  ok('一个接口失败不影响其它区块', H('outline-body').length > 0);

  console.log('RESULT pass=' + pass + ' fail=' + fail);
  console.log(fail ? 'SMOKE_FAIL' : 'SMOKE_PASS');
})();
`;

const prelude = 'const vm = require("vm");\nconst pageJs = ' + JSON.stringify(pageJs) + ';\n' + feedSrc + '\n' + fakeDom +
  '\nvm.createContext(sandbox);\n' +
  'try { vm.runInContext(pageJs, sandbox, {filename:"lf"}); } catch(e){ console.log("BOOT", e.stack.split("\\n").slice(0,4).join(" | ")); process.exit(1); }\n' +
  'vm.runInContext(decodeURIComponent("' + encodeURIComponent(body) + '"), sandbox, {filename:"probe"});\n' +
  'setTimeout(() => process.exit(0), 8000);\n';
fs.writeFileSync('/tmp/smoke9run.js', prelude);
console.log('written', prelude.length);