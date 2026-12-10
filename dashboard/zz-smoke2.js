const fs = require('fs');
const dir = '/home/dev/novel-rag/dashboard/';
const html = fs.readFileSync(dir + 'longform.html', 'utf8');
const pageJs = html.match(/<script>([\s\S]*?)<\/script>/)[1];
const src = fs.readFileSync(dir + 'aa-lf-smoke.js', 'utf8');
const feedSrc = src.slice(src.indexOf('const feed = {'), src.indexOf('\n};', src.indexOf('const feed = {')) + 3);
const start = src.indexOf('const appendLog = [];');
const end = src.indexOf('vm.createContext(sandbox);');
let fakeDom = src.slice(start, end).replace(/setTimeout: \(\) => 1,/, "setTimeout: (fn) => global.setTimeout(fn, 0),");

const probe = [
  '(async () => {',
  '  const len = (id) => (document.getElementById(id).innerHTML || "").length;',
  '  const txt = (id) => document.getElementById(id)._text;',
  '  const href = (id) => document.getElementById(id).href;',
  '  let pass = 0, fail = 0;',
  '  const ok = (name, cond) => { cond ? pass++ : fail++; console.log((cond ? "ok   " : "FAIL ") + name); };',
  '  await loadStructure();',
  '  ok("结构摘要", (txt("structure-status") || "").includes("大纲") && (txt("structure-status") || "").includes("逐章"));',
  '  ok("大纲渲染标题+表格", /<table>/.test(document.getElementById("outline-body").innerHTML) && /第一幕/.test(document.getElementById("outline-body").innerHTML));',
  '  ok("下载MD→outline.md", String(href("lf-dl-md")).endsWith("/longform/runs/11/outline.md"));',
  '  switchTab("beats");',
  '  await new Promise((r) => waitLater(r, 200));',
  '  const selHtml = document.getElementById("beats-chapter").innerHTML || "";',
  '  ok("细纲下拉含两章", selHtml.includes("第1章") && selHtml.includes("第2章"));',
  '  document.getElementById("beats-chapter").value = "1";',
  '  await document.getElementById("beats-chapter").onchange();',
  '  await new Promise((r) => waitLater(r, 150));',
  '  ok("细纲正文渲染", /第1章/.test(document.getElementById("beats-body").innerHTML));',
  '  ok("下载MD→beats/1.md", String(href("lf-dl-md")).endsWith("/beats/1.md"));',
  '  switchTab("pack");',
  '  await new Promise((r) => waitLater(r, 200));',
  '  ok("复写包渲染", /复写包/.test(document.getElementById("pack-body").innerHTML));',
  '  switchTab("cards");',
  '  await new Promise((r) => waitLater(r, 250));',
  '  ok("人物卡表格", /张三/.test(document.getElementById("cards-body").innerHTML) && /李四/.test(document.getElementById("cards-body").innerHTML));',
  '  ok("全部下载MD→cards.md", String(href("cards-all-md")).endsWith("/cards.md"));',
  '  await document.getElementById("btn-rewrite").onclick();',
  '  ok("复写进度2/5", /2\\/5/.test(txt("book-count")));',
  '  await document.getElementById("btn-assemble").onclick();',
  '  await new Promise((r) => waitLater(r, 100));',
  '  ok("装配失败不抛且hint有内容", (txt("book-hint") || "").length > 0);',
  '  ok("状态栏有最新消息", (txt("status") || "").length > 0);',
  '  console.log("RESULT pass=" + pass + " fail=" + fail);',
  '  console.log(fail ? "SMOKE_FAIL" : "SMOKE_PASS");',
  '})();',
].join('\n');

const run = 'const vm = require("vm");\nconst pageJs = ' + JSON.stringify(pageJs) + ';\n' + feedSrc + '\n' + fakeDom +
  '\nconst waitLater = (fn) => realTimeout(fn, 0);\n' +
  'vm.createContext(sandbox);\n' +
  'try { vm.runInContext(pageJs, sandbox, {filename:"lf"}); } catch(e){ console.log("BOOT", e.stack.split("\\n").slice(0,4).join(" | ")); }\n' +
  'const probe = ' + JSON.stringify(probe) + ';\n' +
  'global.setTimeout(() => { try { vm.runInContext(probe, sandbox, {filename:"probe"}); } catch (e) { console.log("PROBE ERR", e.message, (e.stack||"").split("\\n").slice(0,3).join(" | ")); } }, 600);\n';
fs.writeFileSync('/tmp/smoke2run.js', run);
console.log('written', run.length);