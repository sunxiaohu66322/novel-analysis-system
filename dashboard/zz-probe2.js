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
  document.getElementById('book').value = '7';
  await selectBookWithStructure('7');
  const H = (id) => document.getElementById(id).innerHTML || '';
  const T = (id) => document.getElementById(id)._text || '';
  console.log('runId=', runId, 'status=', JSON.stringify(T('structure-status')));
  console.log('outline=', H('outline-body').slice(0, 60).replace(/\\n/g, ' '));
  console.log('beatsSelect=', (document.getElementById('beats-chapter').innerHTML || '').length);
  switchTab('beats'); await __wait(400);
  console.log('after beats tab, select=', (document.getElementById('beats-chapter').innerHTML || '').slice(0, 60));
  console.log('beatsBody=', H('beats-body').slice(0, 40));
  switchTab('pack'); await __wait(400);
  console.log('packBody=', H('pack-body').slice(0, 40));
  switchTab('cards'); await __wait(500);
  console.log('cardsBody=', H('cards-body').slice(0, 80));
})();
`;

const prelude = 'const vm = require("vm");\nconst pageJs = ' + JSON.stringify(pageJs) + ';\n' + feedSrc + '\n' + fakeDom +
  '\nvm.createContext(sandbox);\n' +
  'try { vm.runInContext(pageJs, sandbox, {filename:"lf"}); } catch(e){ console.log("BOOT", e.stack.split("\\n").slice(0,4).join(" | ")); }\n' +
  'vm.runInContext(decodeURIComponent("' + encodeURIComponent(body) + '"), sandbox, {filename:"probe"});\n' +
  'setTimeout(() => process.exit(0), 5000);\n';
fs.writeFileSync('/tmp/probe2run.js', prelude);
console.log('written', prelude.length);