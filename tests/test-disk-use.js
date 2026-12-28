// SpyTower's disk hours and totals (omve.js), with the real texts. Run: node tests/test-disk-use.js
"use strict";
const assert = require("node:assert"), fs = require("node:fs"), path = require("node:path");
const WWW = path.join(__dirname, "../plugin/openmediavault-omve/usr/share/openmediavault-omve/www");
const js = fs.readFileSync(path.join(WWW, "omve.js"), "utf8");
const part = (from, to) => js.slice(js.indexOf(from), js.indexOf(to));   // only the functions under test

// The page's functions in one language.
function load(lang) {
  const texts = JSON.parse(fs.readFileSync(path.join(WWW, `lang/${lang}.json`), "utf8"));
  const code = `const LANG = ${JSON.stringify(lang)}, TEXT = ${JSON.stringify(texts)};`
    + part("// Text of a key", "function applyTexts") + part("const num =", "// Create an element")
    + part("// A number with its unit", "// Hours; the meaning on hover") + part("// Bytes in decimal", "// Total read / written");
  return new Function(code + "return { yearsDays, hoursLines, total };")();
}
const plain = (s) => s.replace(/[\u00a0\u202f]/g, " ");
const es = load("es");
const lines = (d) => es.hoursLines(d).map(plain);

assert.deepStrictEqual(lines({ hours: 25209, spinHours: 12294, busyMinutes: null }),
  ["Encendido: 1050 días (2 años y 320 días)", "Motor girando: 12.294 h (1 año y 147 días)"]);
assert.deepStrictEqual(lines({ hours: 391, spinHours: null, busyMinutes: 975 }), ["Encendido: 16 días", "Leyendo o escribiendo: 16 h"]);
assert.deepStrictEqual(lines({ hours: 5 }), ["Encendido: 0 días"]);
assert.strictEqual(plain(es.yearsDays(365 * 24)), "1 año");
assert.strictEqual(plain(es.yearsDays(366 * 24)), "1 año y 1 día");
assert.strictEqual(plain(es.total(55740552238080)), "55,7 TB");
assert.strictEqual(plain(es.total(859709177344)), "860 GB");
assert.strictEqual(plain(load("en").yearsDays(25209)), "2 years and 320 days");
for (const l of ["pt", "fr", "de", "it"]) assert.match(load(l).hoursLines({ hours: 25209, spinHours: 9000 }).join(), /320.*375|320.*10/);
console.log("ok   disk use");
