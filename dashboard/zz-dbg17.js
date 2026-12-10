const fs = require('fs');
const dir = '/home/dev/novel-rag/dashboard/';
const html = fs.readFileSync(dir + 'longform.html', 'utf8');
const pageJs = html.match(/<script>([\s\S]*?)<\/script>/)[1];
const src = fs.readFileSync(dir + 'aa-lf-smoke.js', 'utf8');
const feedSrc = src.slice(src.indexOf('const feed = {'), src.indexOf('\n};', src.indexOf('const feed = {')) + 3);
const start = src.indexOf('const appendLog = [];');
const end = src.indexOf('vm.createContext(sandbox);');
const fakeDom = src.slice(start, end);

const probe = `
(async () => {
  const n = (id) => document.getElementById(id);
  console.log('PROBE start runId=', JSON.stringify(sandbox.runId));
  await sandbox.loadStructure();
  console.log('PROBE after loadStructure status=', JSON.stringify(n('structure-status')._text), 'outlineLen=', n('outline-body').innerHTML.length, 'tab=', JSON.stringify(sandbox.lfTab));
})();
`;

const run = 'const vm = require("vm");\nconst pageJs = ' + JSON.stringify(pageJs) + ';\n' + feedSrc + '\n' + fakeDom +
  '\nvm.createContext(sandbox);\n' +
  'try { vm.runInContext(pageJs, sandbox, {filename:"lf"}); } catch(e){ console.log("BOOT", e.stack.split("\\n").slice(0,4).join(" | ")); }\n' +
  'const probe = ' + JSON.stringify(probe) + ';\n' +
  'global.setTimeout(() => { vm.runInContext(probe, sandbox, {filename:"probe"}); }, 500);\n' +
  'global.setTimeout(() => { console.log("final status=", JSON.stringify(document.getElementById("structure-status")._text)); }, 1500);\n';
fs.writeFileSync('/tmp/t10run.js', run);
console.log('written', run.length);