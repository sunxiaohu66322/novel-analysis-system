const fs = require('fs');
const vm = require('vm');
const dir = '/home/dev/novel-rag/dashboard/';
const html = fs.readFileSync(dir + 'longform.html', 'utf8');
const pageJs = html.match(/<script>([\s\S]*?)<\/script>/)[1];
const src = fs.readFileSync(dir + 'aa-lf-smoke.js', 'utf8');
let head = src.slice(0, src.indexOf('vm.createContext(sandbox);'));
// 去掉前两行依赖（fs/vm 已在本脚本）
head = head.split('\n').slice(4).join('\n');

const run = 'const vm = require("vm");\nconst pageJs = ' + JSON.stringify(pageJs) + ';\n' + head + `
vm.createContext(sandbox);
vm.runInContext(pageJs, sandbox, {filename:"lf"});
global.setTimeout(async () => {
  const n = (id) => document.getElementById(id);
  console.log('after boot: status=', JSON.stringify(n('structure-status')._text), 'tab=', JSON.stringify(sandbox.lfTab));
  await sandbox.loadStructure();
  console.log('manual1: status=', JSON.stringify(n('structure-status')._text), 'outlineLen=', n('outline-body').innerHTML.length);
  await sandbox.loadStructure();
  console.log('manual2: status=', JSON.stringify(n('structure-status')._text), 'outlineLen=', n('outline-body').innerHTML.length);
}, 500);
`;
fs.writeFileSync('/tmp/t7run.js', run);
console.log('written', run.length);
