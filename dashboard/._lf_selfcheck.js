// 自检：① 抽出所有被调用的裸函数名 ② 对照文件里的 function 声明 / const|let|var 赋值 / class
// ③ 检查每个 $(...) / document.getElementById(...) 的 id 在 HTML 里真实存在
const fs = require('fs');
const path = process.argv[2];
const html = fs.readFileSync(path, 'utf8');

const scriptMatch = html.match(/<script>([\s\S]*?)<\/script>/);
const js = scriptMatch[1].replace(/<\/script>/, '');
const bodyHtml = html.slice(0, html.indexOf('<script>'));

// ---- 1) 隐式全局：被调用但没有任何定义
const declared = new Set();
for (const m of js.matchAll(/function\s+([A-Za-z_$][\w$]*)\s*\(/g)) declared.add(m[1]);
for (const m of js.matchAll(/(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=/g)) declared.add(m[1]);
for (const m of js.matchAll(/(?:const|let|var)\s*\{[\s\S]{0,200}?\}\s*=\s*(?:await\s+)?[A-Za-z_$][\w$.]*\s*\(/g)) {
  // 解构声明：把其中的名字也当作已声明
  for (const name of m[0].matchAll(/([A-Za-z_$][\w$]*)[,}\s]/g)) declared.add(name[1]);
}
for (const m of js.matchAll(/class\s+([A-Za-z_$][\w$]*)/g)) declared.add(m[1]);

const BUILTINS = new Set([
  'fetch', 'setTimeout', 'setInterval', 'clearInterval', 'clearTimeout', 'console', 'document',
  'window', 'location', 'localStorage', 'navigator', 'JSON', 'Math', 'Number', 'String', 'Array',
  'Object', 'Date', 'encodeURIComponent', 'decodeURIComponent', 'parseInt', 'parseFloat', 'Boolean',
  'isNaN', 'Promise', 'Set', 'Map', 'RegExp', 'Error', 'alert', 'confirm', 'Promise', 'await', 'if',
  'for', 'while', 'switch', 'catch', 'return', 'typeof', 'new', 'in', 'of', 'do', 'else', 'try',
  'function', 'async', 'void', 'delete', 'yield', 'super', 'this', 'require', 'setImmediate',
  'queueMicrotask', 'structuredClone', 'Intl', 'URL', 'URLSearchParams', 'AbortController',
]);

const calls = new Set();
for (const m of js.matchAll(/([A-Za-z_$][\w$]*)\s*\(/g)) {
  const name = m[1];
  const before = js.slice(Math.max(0, m.index - 12), m.index);
  if (/[.\w$]\s*$/.test(before)) continue;            // obj.method( 跳过
  if (/function\s+$/.test(before)) continue;          // 声明
  if (/\b(?:if|for|while|switch|catch)\s*$/i.test(before)) continue;
  calls.add(name);
}
const implicit = [...calls].filter((n) => !declared.has(n) && !BUILTINS.has(n));

// ---- 2) 被调用但声明更靠后的（TDZ 风险）：调用位置必须先于定义
const defIndex = new Map();
for (const m of js.matchAll(/function\s+([A-Za-z_$][\w$]*)\s*\(/g)) {
  if (!defIndex.has(m[1])) defIndex.set(m[1], m.index);
}
const orderIssues = [];
for (const [name, idx] of defIndex) {
  const firstUse = js.search(new RegExp('\\b' + name.replace(/\$/g, '\\$') + '\\s*\\('));
  if (firstUse !== -1 && firstUse < idx) {
    // function 声明有提升；只有 const/let/var 赋值定义的才怕提前
    const constDef = new RegExp('(?:const|let|var)\\s+' + name.replace(/\$/g, '\\$') + '\\s*=').test(js);
    if (constDef) orderIssues.push(`${name} (定义在 ${idx}, 首次调用 ${firstUse})`);
  }
}

// ---- 3) DOM id 存在性
const ids = new Set([...bodyHtml.matchAll(/id="([^"]+)"/g)].map((m) => m[1]));
const idRefs = new Set();
for (const m of js.matchAll(/\$\('([^']+)'\)/g)) idRefs.add(m[1]);
for (const m of js.matchAll(/getElementById\('([^']+)'\)/g)) idRefs.add(m[1]);
// safeSet/show/lfSetHref 的字符串参数
for (const m of js.matchAll(/(?:safeSet|lshow|show|lsetText)\w*\('([^']+)'/g)) idRefs.add(m[1]);
const missingIds = [...idRefs].filter((id) => !ids.has(id));

console.log('declared functions:', [...declared].filter((n) => /^lf|^load|^show|^render|^refresh|^start|^wait|^parse|^escape|^safe|^switch|^book|^bookProgress|^beatsChapter|^control|^card|^getJson|^setStatus|^select|^loadStructure/.test(n)).join(', '));
console.log('implicit-global calls:', implicit.length ? implicit : 'none');
console.log('definition-order (TDZ) issues:', orderIssues.length ? orderIssues : 'none');
console.log('missing DOM ids:', missingIds.length ? missingIds : 'none');
console.log(implicit.length || orderIssues.length || missingIds.length ? 'SELF_CHECK_FAIL' : 'SELF_CHECK_PASS');
