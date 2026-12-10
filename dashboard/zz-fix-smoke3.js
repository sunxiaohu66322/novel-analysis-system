const fs = require('fs');
const path = '/home/dev/novel-rag/dashboard/aa-lf-smoke.js';
let s = fs.readFileSync(path, 'utf8');
const marker = "process.on('unhandledRejection'";
if (!s.includes("console.log('ST', JSON.stringify(sandbox.getJson ? 'hasGetJson' : null));")) {
  s = s.replace(marker, "console.log('ST before', JSON.stringify(document.getElementById('structure-status')._text));\n  " + marker, 1);
  s = s.replace("  const node = (n) => document.getElementById(n);",
    "  console.log('ST after', JSON.stringify(document.getElementById('structure-status')._text));\n  try { const r = await sandbox.getJson('/longform/runs/11/outline'); console.log('DIRECT STATUS OK', Object.keys(r).join(',')); } catch (e) { console.log('DIRECT ERR', e.message); }\n  try { await sandbox.loadStructure(); console.log('MANUAL loadStructure OK'); } catch (e) { console.log('MANUAL ERR', e.message, (e.stack||'').split('\\n').slice(0,3).join(' | ')); }\n  const node = (n) => document.getElementById(n);", 1);
}
fs.writeFileSync(path, s);
console.log('patched');