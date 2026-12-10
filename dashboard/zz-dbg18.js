const fs = require('fs');
let r = fs.readFileSync('/tmp/t10run.js', 'utf8');
r = r.replace(/JSON\.stringify\(sandbox\.lfTab\)/g, 'JSON.stringify(lfTab)');
r = r.replace(/n\("outline-body"\)\.innerHTML\.length/g, '(document.getElementById("outline-body").innerHTML || "").length');
r = r.replace(/n\('outline-body'\)\.innerHTML\.length/g, '(document.getElementById("outline-body").innerHTML || "").length');
fs.writeFileSync('/tmp/t10run.js', r);
console.log('fixed, sandbox refs:', (r.match(/sandbox\./g) || []).length);