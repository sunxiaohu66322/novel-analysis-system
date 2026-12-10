const fs = require('fs');
const path = '/home/dev/novel-rag/dashboard/aa-lf-smoke.js';
let s = fs.readFileSync(path, 'utf8');
const anchor = 'const nodes = new Map();';
if (!s.includes("document.getElementById('book').tagName = 'select';")) {
  s = s.replace(anchor, anchor + "\ndocument.getElementById('book').tagName = 'select';\ndocument.getElementById('beats-chapter').tagName = 'select';", 1);
}
fs.writeFileSync(path, s);
console.log('shimmed tagName for selects:', s.includes("tagName = 'select';"));