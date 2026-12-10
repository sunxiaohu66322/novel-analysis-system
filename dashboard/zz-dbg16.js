const fs = require('fs');
const dir = '/home/dev/novel-rag/dashboard/';
const html = fs.readFileSync(dir + 'longform.html', 'utf8');
const pageJs = html.match(/<script>([\s\S]*?)<\/script>/)[1];
const src = fs.readFileSync(dir + 'aa-lf-smoke.js', 'utf8');
const feedSrc = src.slice(src.indexOf('const feed = {'), src.indexOf('\n};', src.indexOf('const feed = {')) + 3);
const start = src.indexOf('const appendLog = [];');
const end = src.indexOf('vm.createContext(sandbox);');
const fakeDom = src.slice(start, end);

const run = 'const vm = require("vm");\n' + feedSrc + '\n' + fakeDom +
  '\nvm.createContext(sandbox);\n' +
  'try { vm.runInContext(pageJs, sandbox, {filename:"lf"}); } catch(e){ console.log("BOOT", e.stack.split("\\n").slice(0,4).join(" | ")); }\n' +
  'global.setTimeout(async () => {\n' +
  '  const n = (id) => document.getElementById(id);\n' +
  '  console.log("tab after boot:", JSON.stringify(sandbox.lfTab));\n' +
  '  await sandbox.loadBooks();\n' +
  '  console.log("after loadBooks runId=", JSON.stringify(sandbox.runId), "status=", JSON.stringify(n("structure-status")._text));\n' +
  '  await new Promise((r) => global.setTimeout(r, 600));\n' +
  '  console.log("later status=", JSON.stringify(n("structure-status")._text), "outlineLen=", n("outline-body").innerHTML.length, "cardsLen=", n("cards-body").innerHTML.length);\n' +
  '  console.log("fetchlog=", JSON.stringify(log));\n' +
  '}, 400);\n' +
  'const pageJs = ' + JSON.stringify(pageJs) + ';\n';
fs.writeFileSync('/tmp/t9run.js', run);
console.log('written', run.length);