const fs = require('fs');
const dir = '/home/dev/novel-rag/dashboard/';
const html = fs.readFileSync(dir + 'longform.html', 'utf8');
const pageJs = html.match(/<script>([\s\S]*?)<\/script>/)[1];
const src = fs.readFileSync(dir + 'aa-lf-smoke.js', 'utf8');
const feedSrc = src.slice(src.indexOf('const feed = {'), src.indexOf('\n};', src.indexOf('const feed = {')) + 3);
const start = src.indexOf('const appendLog = [];');
const end = src.indexOf('vm.createContext(sandbox);');
let fakeDom = src.slice(start, end);
fakeDom = fakeDom.replace('setTimeout: () => 1,', 'setTimeout: (fn) => global.setTimeout(fn, 0),');
fakeDom += '\nsandbox.__wait = (ms) => new Promise((r) => setTimeout(r, ms));\n';

const body = `
(async () => {
  const H = (id) => document.getElementById(id).innerHTML || '';
  const T = (id) => document.getElementById(id)._text || '';
  const F = (id) => document.getElementById(id).href;
  let pass = 0, fail = 0;
  const ok = (name, cond) => { cond ? pass++ : fail++; console.log((cond ? 'ok   ' : 'FAIL ') + name); };

  try { const d = await getJson('/longform/runs/11/beats.json'); console.log('DBG2 beats=', JSON.stringify(d)); const c = await getJson('/longform/runs/11/cards'); console.log('DBG2 cards=', JSON.stringify(c).slice(0,120)); } catch(e) { console.log('DBG2 ERR', e.message); }
  await selectBookWithStructure('7');

  ok('结构摘要', T('structure-status').includes('大纲') && T('structure-status').includes('逐章'));
  ok('大纲渲染（有标题块）', H('outline-body').includes('display:grid'));
  ok('大纲含表格', H('outline-body').includes('<table>'));
  ok('下载MD→outline.md', String(F('lf-dl-md')).endsWith('/longform/runs/11/outline.md'));

  switchTab('beats'); await __wait(300);
  console.log('DBG2 beatsList=', JSON.stringify(beatsList), 'cardsLen=', (cardsList && cardsList.length));
  try { const firstOpt = document.createElement('option'); firstOpt.value = 'x'; document.getElementById('beats-chapter').append(firstOpt); } catch(e) { console.log('APPEND ERR', e.message); }
  console.log('DBG sel=', JSON.stringify(H('beats-chapter')), 'tab=', lfTab);
  ok('细纲下拉含两章', H('beats-chapter').includes('第1章') && H('beats-chapter').includes('第2章'));
  document.getElementById('beats-chapter').value = '1';
  await document.getElementById('beats-chapter').onchange();
  await __wait(200);
  ok('细纲正文渲染', H('beats-body').includes('display:grid'));
  ok('下载MD→beats/1.md', String(F('lf-dl-md')).endsWith('/beats/1.md'));

  switchTab('pack'); await __wait(300);
  ok('复写包渲染', H('pack-body').includes('display:grid') && H('pack-body').includes('<table>') === false || H('pack-body').includes('display:grid'));
  ok('下载MD→rewrite-pack.md', String(F('lf-dl-md')).endsWith('/rewrite-pack.md'));

  switchTab('cards'); await __wait(400);
  console.log('DBG cards=', JSON.stringify(H('cards-body').slice(0,300)));
  ok('人物卡表格', H('cards-body').includes('<table>') && H('cards-body').includes('张三') && H('cards-body').includes('李四'));
  ok('全部下载MD→cards.md', String(F('cards-all-md')).endsWith('/cards.md'));

  await document.getElementById('btn-rewrite').onclick();
  ok('复写进度2/5', /2\\/5/.test(T('book-count')));
  await document.getElementById('btn-assemble').onclick();
  await __wait(150);
  ok('装配失败不抛且hint有内容', T('book-hint').length > 0);
  ok('状态栏有最新消息', T('status').length > 0);
  ok('一个接口失败不影响大纲区块', H('outline-body').length > 0);

  console.log('RESULT pass=' + pass + ' fail=' + fail);
  console.log(fail ? 'SMOKE_FAIL' : 'SMOKE_PASS');
})();
`;

const prelude = 'const vm = require("vm");\nconst pageJs = ' + JSON.stringify(pageJs) + ';\n' + feedSrc + '\n' + fakeDom +
  '\nvm.createContext(sandbox);\n' +
  'try { vm.runInContext(pageJs, sandbox, {filename:"lf"}); } catch(e){ console.log("BOOT", e.stack.split("\\n").slice(0,4).join(" | ")); process.exit(1); }\n' +
  'vm.runInContext(decodeURIComponent("' + encodeURIComponent(body) + '"), sandbox, {filename:"probe"});\n' +
  'setTimeout(() => process.exit(0), 8000);\n';
fs.writeFileSync('/tmp/smoke8run.js', prelude);
console.log('written', prelude.length);