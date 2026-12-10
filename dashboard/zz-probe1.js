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
  process.on('unhandledRejection', (e) => console.log('UNHANDLED', e && e.message));
  const html = (id) => document.getElementById(id).innerHTML || "";
  const txt = (id) => document.getElementById(id)._text || "";
  const wait = __wait;
  console.log('--- before: runId=', runId, 'tab=', lfTab);
  try { await loadBooks(); } catch (e) { console.log("LOADBOOKS ERR", e.message); } console.log("bookValue=", JSON.stringify(document.getElementById("book").value)); console.log(\"--- after loadBooks runId=\", runId); await loadStructure();
  console.log('--- after loadStructure: status=', JSON.stringify(txt('structure-status')), 'outlineLen=', html('outline-body').length, 'tab=', lfTab, 'cardsLen=', html('cards-body').length);
  try { await lfLoadOutline(); console.log('--- direct lfLoadOutline ok, len=', html('outline-body').length, JSON.stringify(html('outline-body').slice(0, 80))); } catch (e) { console.log('--- direct lfLoadOutline ERR', e.message); }
  console.log('--- fetchlog=', JSON.stringify(log));
})();
`;

const prelude = 'const vm = require("vm");\nconst pageJs = ' + JSON.stringify(pageJs) + ';\n' + feedSrc + '\n' + fakeDom +
  '\nvm.createContext(sandbox);\n' +
  'try { vm.runInContext(pageJs, sandbox, {filename:"lf"}); } catch(e){ console.log("BOOT", e.stack.split("\\n").slice(0,4).join(" | ")); }\n' +
  'vm.runInContext(decodeURIComponent("' + encodeURIComponent(body) + '"), sandbox, {filename:"probe"});\n' +
  'setTimeout(() => process.exit(0), 5000);\n';
fs.writeFileSync('/tmp/probe1run.js', prelude);
console.log('written', prelude.length);