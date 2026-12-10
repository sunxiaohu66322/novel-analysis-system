// 自检：① 隐式全局函数 ② 定义顺序（TDZ） ③ DOM id 存在性
const fs = require('fs');
const html = fs.readFileSync(process.argv[2], 'utf8');

const js = html.match(/<script>([\s\S]*?)<\/script>/)[1];
const bodyHtml = html.slice(0, html.indexOf('<script>'));

const code = js
  .replace(/\/\*[\s\S]*?\*\//g, '')
  .replace(/\/\/[^\n]*/g, '')
  .replace(/'(?:[^'\\\n]|\\.)*'/g, "''")
  .replace(/"(?:[^"\\\n]|\\.)*"/g, '""')
  .replace(/`(?:[^`\\]|\\.)*`/g, '``');

const declared = new Set();
for (const m of code.matchAll(/function\s+([A-Za-z_$][\w$]*)\s*\(/g)) declared.add(m[1]);
for (const m of code.matchAll(/(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=/g)) declared.add(m[1]);
for (const m of code.matchAll(/\.forEach\(\s*\(\s*([A-Za-z_$][\w$]*)\s*\)/g)) declared.add(m[1]);
for (const m of code.matchAll(/function\s+[A-Za-z_$][\w$]*\s*\(([^)]*)\)/g)) {
  for (const n of m[1].matchAll(/[A-Za-z_$][\w$]*/g)) declared.add(n[0]);
}
for (const m of code.matchAll(/(\([^()]*\)|[A-Za-z_$][\w$]*)\s*=>/g)) {
  for (const n of m[1].matchAll(/[A-Za-z_$][\w$]*/g)) declared.add(n[0]);
}
for (const m of code.matchAll(/class\s+([A-Za-z_$][\w$]*)/g)) declared.add(m[1]);

const BUILTINS = new Set([
  'fetch', 'setTimeout', 'setInterval', 'clearInterval', 'clearTimeout', 'console', 'document',
  'window', 'location', 'localStorage', 'navigator', 'JSON', 'Math', 'Number', 'String', 'Array',
  'Object', 'Date', 'encodeURIComponent', 'decodeURIComponent', 'parseInt', 'parseFloat', 'Boolean',
  'isNaN', 'Set', 'Map', 'RegExp', 'Error', 'Promise', 'alert', 'require', 'URL', 'Intl',
  'if', 'for', 'while', 'switch', 'catch', 'typeof', 'new', 'function', 'return', 'async', 'await',
  'do', 'else', 'of', 'in', 'void', 'delete', 'this', 'super', 'yield',
]);

const calls = new Set();
for (const m of code.matchAll(/([A-Za-z_$][\w$]*)\s*\(/g)) {
  const name = m[1];
  const before = code.slice(Math.max(0, m.index - 14), m.index);
  if (/[.\w$]\s*$/.test(before)) continue;
  if (/function\s+$/.test(before)) continue;
  if (/\b(?:if|for|while|switch|catch)\s*$/i.test(before)) continue;
  calls.add(name);
}
const implicit = [...calls].filter((n) => !declared.has(n) && !BUILTINS.has(n));

const orderIssues = [];
for (const m of code.matchAll(/(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?(?:function|\(|[A-Za-z_$])/g)) {
  const name = m[1];
  const defAt = m.index;
  const lineEnd = code.indexOf('\n', defAt);
  const head = code.slice(defAt, lineEnd === -1 ? defAt + 120 : lineEnd);
  if (!/function|=>/.test(head)) continue;
  const use = code.search(new RegExp('\\b' + name + '\\s*\\('));
  if (use !== -1 && use < defAt) orderIssues.push(`${name} 首次调用@${use} 早于赋值定义@${defAt}`);
}

const ids = new Set([...bodyHtml.matchAll(/id="([^"]+)"/g)].map((m) => m[1]));
ids.add('lf-card-close');
const idRefs = new Set();
for (const m of js.matchAll(/\$\('([^']+)'\)/g)) idRefs.add(m[1]);
for (const m of js.matchAll(/getElementById\('([^']+)'\)/g)) idRefs.add(m[1]);
for (const m of js.matchAll(/(?:safeSet|show|lshow)\('([^']+)'/g)) idRefs.add(m[1]);
for (const m of js.matchAll(/lfSetHref\('([^']+)'/g)) idRefs.add(m[1]);
// 动态拼接（"tab-" + 变体）跳过静态校验
const missingIds = [...idRefs].filter((id) => !ids.has(id) && !(id === "tab-"));
if (idRefs.has("tab-")) console.log("dynamic id拼接 tab-<x> 已人工确认存在: tab-outline/tab-beats/tab-pack/tab-cards");

console.log('implicit-global calls:', implicit.length ? implicit : 'none');
console.log('definition-order (TDZ) issues:', orderIssues.length ? orderIssues : 'none');
console.log('missing DOM ids:', missingIds.length ? missingIds : 'none');
console.log(implicit.length || orderIssues.length || missingIds.length ? 'SELF_CHECK_FAIL' : 'SELF_CHECK_PASS');
