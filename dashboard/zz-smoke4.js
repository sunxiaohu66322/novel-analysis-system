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
fakeDom += '\nconst setTimeoutL = setTimeout;\n';

const steps = [
  ['await loadStructure();',
   'ok("结构摘要有内容", txt("structure-status").includes("大纲") && txt("structure-status").includes("逐章"));',
   'ok("大纲渲染标题+表格", /<table>/.test(html("outline-body")) && /第一幕/.test(html("outline-body")));',
   'ok("下载MD→outline.md", String(hf("lf-dl-md")).endsWith("/longform/runs/11/outline.md"));'].join('\n'),
  ['switchTab("beats"); await wait(400);',
   'ok("细纲下拉含两章", (document.getElementById("beats-chapter").innerHTML||"").indexOf("第1章")>=0 && (document.getElementById("beats-chapter").innerHTML||"").indexOf("第2章")>=0);',
   'document.getElementById("beats-chapter").value = "1"; await document.getElementById("beats-chapter").onchange(); await wait(300);',
   'ok("细纲正文渲染", html("beats-body").indexOf("第1章")>=0);',
   'ok("下载MD→beats/1.md", String(hf("lf-dl-md")).endsWith("/beats/1.md"));'].join('\n'),
  ['switchTab("pack"); await wait(400);',
   'ok("复写包渲染", html("pack-body").indexOf("复写包")>=0);',
   'switchTab("cards"); await wait(500);',
   'ok("人物卡表格", html("cards-body").indexOf("张三")>=0 && html("cards-body").indexOf("李四")>=0);',
   'ok("全部下载MD→cards.md", String(hf("cards-all-md")).endsWith("/cards.md"));'].join('\n'),
  ['await document.getElementById("btn-rewrite").onclick();',
   'ok("复写进度2/5", /2\\/5/.test(txt("book-count")));',
   'await document.getElementById("btn-assemble").onclick(); await wait(200);',
   'ok("装配失败不抛且hint有内容", txt("book-hint").length>0);',
   'ok("状态栏有最新消息", txt("status").length>0);'].join('\n'),
];

// 每一步单独跑一遍（新进程环境），避免一个 await 卡住整条链
let idx = 0;
const prelude = [
  'const vm = require("vm");',
  'const pageJs = ' + JSON.stringify(pageJs) + ';',
  feedSrc,
  fakeDom,
  'vm.createContext(sandbox);',
  'try { vm.runInContext(pageJs, sandbox, {filename:"lf"}); } catch(e){ console.log("BOOT", e.stack.split("\\n").slice(0,4).join(" | ")); }',
  'const H = (id) => document.getElementById(id).innerHTML || "";',
  'const T = (id) => document.getElementById(id)._text || "";',
  'const F = (id) => document.getElementById(id).href;',
  'const Hh = H, Tt = T, Ff = F;',
  'let pass = 0, fail = 0;',
  'const ok = (name, cond) => { cond ? pass++ : fail++; console.log((cond ? "ok   " : "FAIL ") + name); };',
  'const html = H, txt = T, hf = F;',
  'const wait = (ms) => new Promise((r) => setTimeoutL(r, ms));',
  '(async () => {',
].join('\n');

const tail = '\n  console.log("STEP pass=" + pass + " fail=" + fail);\n})();\n';
for (const block of steps) {
  fs.writeFileSync('/tmp/step' + idx + '.js', prelude + '\n' + block + tail.replace('const wait', 'const wait2')).replace('const wait = (ms)', '') );
  idx += 1;
}
const runner = steps.map((_, i) => 'file=/tmp/step' + i + '.js; echo "--- step' + i + '"; node $file; sleep 0.2').join('\n');
fs.writeFileSync('/tmp/runall.sh', runner);
console.log('wrote', idx, 'steps');