const fs = require('fs');
const path = '/home/dev/novel-rag/dashboard/aa-lf-smoke.js';
let s = fs.readFileSync(path, 'utf8');
// 把误插在 nodes 声明前的两行搬到最后（const document 定义之后）
const bad = "\ndocument.getElementById('book').tagName = 'select';\ndocument.getElementById('beats-chapter').tagName = 'select';";
if (s.includes(bad)) {
  s = s.replace(bad, '');
  const marker = 'const log = [];';
  s = s.replace(marker, "document.getElementById('book').tagName = 'select';\ndocument.getElementById('beats-chapter').tagName = 'select';\n\n" + marker, 1);
}
fs.writeFileSync(path, s);
console.log('ok');