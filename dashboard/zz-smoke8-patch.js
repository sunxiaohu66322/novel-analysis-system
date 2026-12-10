const fs = require('fs');
const p = '/home/dev/novel-rag/dashboard/zz-smoke8.js';
let s = fs.readFileSync(p, 'utf8');
const anchor = "  console.log('DBG sel='";
if (!s.includes('DBG2 beatsList')) {
  s = s.replace(anchor, "  console.log('DBG2 beatsList=', JSON.stringify(beatsList), 'cardsLen=', (cardsList && cardsList.length));\n" + anchor, 1);
}
fs.writeFileSync(p, s);
console.log('ok', s.includes('DBG2 beatsList'));