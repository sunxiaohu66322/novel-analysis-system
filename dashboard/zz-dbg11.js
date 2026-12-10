const fs = require('fs');
const vm = require('vm');
const path = '/home/dev/novel-rag/dashboard/';
const html = fs.readFileSync(path + 'longform.html', 'utf8');
const js = html.match(/<script>([\s\S]*?)<\/script>/)[1];
const src = fs.readFileSync(path + 'aa-lf-smoke.js', 'utf8');
const head = src.slice(0, src.indexOf('vm.createContext(sandbox);'));

const spy = js
  .replace('async function loadBooks() {', 'async function loadBooks() { console.log("LOADBOOKS START");')
  .replace("  select.innerHTML = '';", "  select.innerHTML = ''; console.log('SEL tag=', select.tagName, 'value=', JSON.stringify(select.value));")
  .replace('    select.append(option);', "    console.log('BEFORE APPEND', select.tagName, JSON.stringify(select.value)); select.append(option); console.log('AFTER APPEND', JSON.stringify(select.value));");

const run = head + '\nvm.createContext(sandbox);\n' +
  'try { vm.runInContext(spyJs, sandbox, {filename:"lf"}); } catch(e){ console.log("BOOT", e.stack.split("\\n").slice(0,5).join(" | ")); }\n' +
  'global.setTimeout(()=>{}, 500);\n';

fs.writeFileSync('/tmp/dbg11run.js', run + '\nconst spyJs = ' + JSON.stringify(spy) + ';\n');