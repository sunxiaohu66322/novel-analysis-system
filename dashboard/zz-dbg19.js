const fs = require('fs');
const dir = '/home/dev/novel-rag/dashboard/';
const html = fs.readFileSync(dir + 'longform.html', 'utf8');
const pageJs = html.match(/<script>([\s\S]*?)<\/script>/)[1];
const src = fs.readFileSync(dir + 'aa-lf-smoke.js', 'utf8');
const feedSrc = src.slice(src.indexOf('const feed = {'), src.indexOf('\n};', src.indexOf('const feed = {')) + 3);
const start = src.indexOf('const appendLog = [];');
const end = src.indexOf('vm.createContext(sandbox);');
const fakeDom = src.slice(start, end);

const probe = [
  '(async () => {',
  '  const len = (id) => (document.getElementById(id).innerHTML || "").length;',
  '  const txt = (id) => document.getElementById(id)._text;',
  '  console.log("PROBE start runId=", runId, "tab=", lfTab);',
  '  await loadStructure();',
  '  console.log("PROBE after1 status=", JSON.stringify(txt("structure-status")), "outlineLen=", len("outline-body"), "cardsLen=", len("cards-body"));',
  '  await loadStructure();',
  '  console.log("PROBE after2 status=", JSON.stringify(txt("structure-status")), "outlineLen=", len("outline-body"));',
  '})();',
].join('\n');

const run = 'const vm = require("vm");\nconst pageJs = ' + JSON.stringify(pageJs) + ';\n' + feedSrc + '\n' + fakeDom +
  '\nvm.createContext(sandbox);\n' +
  'try { vm.runInContext(pageJs, sandbox, {filename:"lf"}); } catch(e){ console.log("BOOT", e.stack.split("\\n").slice(0,4).join(" | ")); }\n' +
  'const probe = ' + JSON.stringify(probe) + ';\n' +
  'global.setTimeout(() => { try { vm.runInContext(probe, sandbox, {filename:"probe"}); } catch (e) { console.log("PROBE ERR", e.message); } }, 500);\n';
fs.writeFileSync('/tmp/t11run.js', run);
console.log('written', run.length);