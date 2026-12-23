// Tests the page's filter rules (name, type, size, date) and checks the page script parses.
// Run: node tests/test_filters.mjs
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";
import assert from "node:assert/strict";

const src = readFileSync(join(dirname(fileURLToPath(import.meta.url)), "..", "unstuffy.py"), "utf8");
const page = src.slice(src.indexOf('PAGE = r"""') + 11, src.indexOf('"""', src.indexOf('PAGE = r"""') + 11));
const script = page.slice(page.indexOf("<script>") + 8, page.lastIndexOf("</script>"));
new Function(script); // throws on a syntax error

const block = script.slice(script.indexOf("/*FILTERS-START*/"), script.indexOf("/*FILTERS-END*/"));
const { makeNameTest, passes } = new Function(block + "\nreturn {makeNameTest, passes};")();

const DAY = 86400, now = 1_800_000_000;
const it = (name, path, type, size, modDaysAgo, openDaysAgo) => ({
  name, path, type, size,
  modified: modDaysAgo == null ? null : now - modDaysAgo * DAY,
  opened: openDaysAgo == null ? null : now - openDaysAgo * DAY,
});
const items = [
  it("interview-part1.mp3", "/Users/x/Downloads/interview-part1.mp3", "mp3", 30e6, 3, 2),
  it("full-demo.mp4", "/Users/x/Documents/workshop/out/full-demo.mp4", "mp4", 900e6, 40, 40),
  it("thumb.jpg", "/Users/x/Desktop/thumb.jpg", "jpg", 2e6, 400, null),
  it("node_modules in webapp", "/Users/x/Documents/GitHub/webapp/node_modules", "folder", 250e6, 200, 10),
  it("llama3.2:3b", "/Users/x/.ollama/models/manifests/x", "ollama model", 2e9, 100, null),
];
const run = (F) => items.filter((i) => passes(i, { types: new Set(), minBytes: 0, datePreset: "any", ...F }, now)).map((i) => i.name);

// no filters: everything
assert.equal(run({}).length, 5);
// name contains (name or path), case-insensitive, several terms with commas
assert.deepEqual(run({ nameTest: makeNameTest("interview") }), ["interview-part1.mp3"]);
assert.deepEqual(run({ nameTest: makeNameTest("GITHUB") }), ["node_modules in webapp"]);
assert.deepEqual(run({ nameTest: makeNameTest("interview, llama") }), ["interview-part1.mp3", "llama3.2:3b"]);
// wildcards
assert.deepEqual(run({ nameTest: makeNameTest("*.mp4") }), ["full-demo.mp4"]);
assert.deepEqual(run({ nameTest: makeNameTest("interview*") }), ["interview-part1.mp3"]);
assert.deepEqual(run({ nameTest: makeNameTest("thumb.???") }), ["thumb.jpg"]);
assert.equal(makeNameTest("  "), null);
// regex characters in a plain search are literal
assert.deepEqual(run({ nameTest: makeNameTest("llama3.2:3b") }), ["llama3.2:3b"]);
assert.deepEqual(run({ nameTest: makeNameTest("(") }), []);
assert.equal(makeNameTest("a(b*.mp4")({ name: "a(bX.mp4", path: "/a(bX.mp4" }), true);
assert.equal(makeNameTest("a(b*.mp4")({ name: "a(bXYmp4", path: "/z" }), false);
// type
assert.deepEqual(run({ types: new Set(["mp4", "jpg"]) }), ["full-demo.mp4", "thumb.jpg"]);
// size at least
assert.deepEqual(run({ minBytes: 500e6 }), ["full-demo.mp4", "llama3.2:3b"]);
// date presets on "changed"
assert.deepEqual(run({ datePreset: "last7" }), ["interview-part1.mp3"]);
assert.deepEqual(run({ datePreset: "last30" }), ["interview-part1.mp3"]);
assert.deepEqual(run({ datePreset: "older30" }), ["full-demo.mp4", "thumb.jpg", "node_modules in webapp", "llama3.2:3b"]);
assert.deepEqual(run({ datePreset: "older180" }), ["thumb.jpg", "node_modules in webapp"]);
assert.deepEqual(run({ datePreset: "older365" }), ["thumb.jpg"]);
// date presets on "last opened": items with no opened date drop out
assert.deepEqual(run({ datePreset: "older30", dateField: "opened" }), ["full-demo.mp4"]);
// custom range (local dates, end day inclusive)
const day = (d) => { const t = new Date((now - d * DAY) * 1000); return `${t.getFullYear()}-${String(t.getMonth() + 1).padStart(2, "0")}-${String(t.getDate()).padStart(2, "0")}`; };
assert.deepEqual(run({ datePreset: "range", from: day(45), to: day(3) }), ["interview-part1.mp3", "full-demo.mp4"]);
assert.deepEqual(run({ datePreset: "range", from: day(150) }), ["interview-part1.mp3", "full-demo.mp4", "llama3.2:3b"]);
assert.deepEqual(run({ datePreset: "range", to: day(300) }), ["thumb.jpg"]);
// combined: type + size + date
assert.deepEqual(run({ types: new Set(["mp3", "mp4"]), minBytes: 10e6, datePreset: "older30" }), ["full-demo.mp4"]);

console.log("filter tests passed (29 checks)");
