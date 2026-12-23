// Tests the Overview numbers: kinds, nesting, stale space, duplicates, weekly/monthly buckets, growth.
// Run: node tests/test_analytics.mjs
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";
import assert from "node:assert/strict";

const src = readFileSync(join(dirname(fileURLToPath(import.meta.url)), "..", "unstuffy.py"), "utf8");
const cut = (a, b) => src.slice(src.indexOf(a), src.indexOf(b));
const line = (start) => src.slice(src.indexOf(start), src.indexOf("\n", src.indexOf(start)));
const code = line("const esc=") + "\n" + line("function human(") + "\n" +
  cut("/*FILTERS-START*/", "/*FILTERS-END*/") + cut("/*ANALYTICS-START*/", "/*ANALYTICS-END*/");
const api = new Function("S", code + "\nreturn {analyze, markNested, buckets, growth, kindOf, weekOf, monthKey, KINDS, placeOf, modelRows, creatorStats, historyStats, summarySvg, isDraft};");
const A_ = api({ home: "/Users/x" });

const DAY = 86400;
const now = new Date(2026, 11, 21, 12).getTime() / 1000; // 21 Dec 2026, local time
const wk = (daysAgo) => String(A_.weekOf(now - daysAgo * DAY));
const mk = (daysAgo) => A_.monthKey(new Date((now - daysAgo * DAY) * 1000));
let id = 0;
const item = (category, name, path, size, daysAgo, extra = {}) => ({
  id: ++id, category, name, path, size, size_h: "", deletable: true, kind: "file",
  type: path.split(".").pop(), modified: now - daysAgo * DAY, dup_group: null,
  hist: { w: { [wk(daysAgo)]: size }, m: { [mk(daysAgo)]: size } }, ...extra,
});

const items = [
  item("Ollama models", "llama3.2:3b", "/Users/x/.ollama/models/manifests/a", 2e9, 300, { kind: "ollama", type: "ollama model" }),
  item("Audio", "a.mp3", "/Users/x/Downloads/a.mp3", 30e6, 3, { dup_group: 1 }),
  item("Audio", "a copy.mp3", "/Users/x/Desktop/a copy.mp3", 30e6, 2, { dup_group: 1 }),
  item("Videos", "talk.mp4", "/Users/x/Documents/workshop/out/talk.mp4", 500e6, 40),
  item("Rendered output folders", "out in workshop", "/Users/x/Documents/workshop/out", 600e6, 40, { kind: "dir", type: "folder" }),
  item("Package caches", "pip cache", "/Users/x/Library/Caches/pip", 100e6, 10, { kind: "dir", type: "folder" }),
  item("Project leftovers", "node_modules in app", "/Users/x/Documents/app/node_modules", 200e6, 400, { kind: "dir", type: "folder" }),
  item("Docker & containers", "Docker.raw", "/Users/x/Library/Containers/com.docker.docker/Data/vms/0/data/Docker.raw", 9e9, 1, { deletable: false, kind: "info" }),
  item("Docker & containers", "ubuntu:latest", "docker image abc", 80e6, 0, { kind: "docker", type: "docker image", hist: null }),
];
A_.markNested(items);
assert.equal(items[3].nested, true, "file inside a listed output folder is nested");
assert.equal(items[4].nested, false);

const A = A_.analyze(items, now);
// totals: not the info-only Docker.raw, not the mp4 inside the output folder
assert.equal(A.total, 2e9 + 30e6 * 2 + 600e6 + 100e6 + 200e6 + 80e6);
assert.equal(A.count, 7);
assert.equal(A.byKind[0].size, 2e9);                // Models
assert.equal(A.byKind[2].size, 60e6);               // Audio
assert.equal(A.byKind[1].size, 0);                  // Video (nested mp4 not counted twice)
assert.equal(A.byKind[7].size, 600e6);              // Rendered outputs
assert.equal(A.byKind[5].size, 100e6 + 80e6);       // Caches & build tools (pip + docker image)
assert.equal(A.byKind[6].size, 200e6);              // Project leftovers
assert.equal(A.redownload, 2e9 + 180e6 + 200e6);
assert.equal(A.stale, 2e9 + 200e6);                 // 300 and 400 days old
assert.equal(A.undated, 80e6);                      // docker image has no dates
assert.equal(A.dupSets.length, 1);
assert.equal(A.dupReclaim, 30e6);
assert.equal(A.largest[0].name, "llama3.2:3b");
assert.equal(A.largest.length, 7);
assert.equal(A.places["~/Downloads"], 30e6);
assert.equal(A.places["~/Library/Caches"], 100e6);
assert.equal(A.places["~/.ollama"], 2e9);
assert.deepEqual(Object.keys(A.types).sort(), ["mp3"]);  // folders and models excluded
// ages count in calendar weeks (21 Dec 2026 is a Monday): the mp3s (2-3 days ago) and the
// pip cache (10 days) fall in "1 to 4 weeks ago", the output folder in "1 to 3 months"
assert.equal(A.ages[0], 0);
assert.equal(A.ages[1], 60e6 + 100e6);
assert.equal(A.ages[2], 600e6);
assert.equal(A.ages[5], 200e6);                     // 1-2 years: node_modules (400 days)
assert.equal(A.ages.reduce((a, b) => a + b, 0) + A.undated, A.total);

// weekly: 16 buckets ending this week; monthly: 12 buckets ending this month
const W = A_.buckets(A, "week", now);
assert.equal(W.length, 16);
assert.equal(W[15].parts[2], 0, "nothing changed this week");
assert.equal(W[14].parts[2], 60e6, "last week's audio");
const M = A_.buckets(A, "month", now);
assert.equal(M.length, 12);
const inWindow = M.reduce((a, b) => a + b.parts.reduce((x, y) => x + y, 0), 0);
assert.equal(inWindow, A.total - A.undated - 200e6, "everything but the 400-day-old leftovers");

// growth: cumulative, ends at the dated total, never goes down
const G = A_.growth(A, now);
assert.equal(G.pts.length, 24);
assert.equal(G.pts[23].v, A.total - A.undated);
assert.ok(G.pts.every((p, k) => k === 0 || p.v >= G.pts[k - 1].v));
assert.equal(G.start, 0);

// filters and analytics agree: an empty list gives zeros, not errors
const E = A_.analyze([], now);
assert.equal(E.total, 0);
assert.equal(A_.buckets(E, "month", now).length, 12);

// Repeated downloads: a zip listed under Archives and again as a copy is counted once;
// a copy not listed anywhere else is counted, under its own kind.
const C = "Repeated downloads & copies";
const cs = (order) => ({ copyset: { id: 1, order, status: "mixed" } });
const copies = [
  item("Archives & installers", "pack (1).zip", "/Users/x/Downloads/pack (1).zip", 70e6, 5),
  item(C, "pack.zip", "/Users/x/Downloads/pack.zip", 70e6, 9, cs(0)),
  item(C, "pack (1).zip", "/Users/x/Downloads/pack (1).zip", 70e6, 5, cs(1)),
  item(C, "clip (1).mp4", "/Users/x/Downloads/clip (1).mp4", 5e6, 5, cs(1)),
  item(C, "pack 2", "/Users/x/Downloads/pack 2", 1e6, 5, { kind: "dir", type: "folder", ...cs(2) }),
];
A_.markNested(copies);
assert.deepEqual(copies.map((i) => !!i.nested), [false, false, true, false, false]);
const AC = A_.analyze(copies, now);
assert.equal(AC.total, 70e6 * 2 + 5e6 + 1e6);
assert.equal(AC.byKind[1].size, 5e6);               // a copied video counts as video
assert.equal(AC.byKind[4].size, 70e6 * 2 + 1e6);    // archives, installers & copies
assert.equal(A_.kindOf(copies[4]), 4);
assert.equal(A_.kindOf({ category: "Duplicate files", type: "mp4" }), 1);   // found by the duplicate check
assert.equal(A_.kindOf({ category: "Duplicate files", type: "pdf" }), 4);

// Models: grouped by model across apps
const MR = [
  { id: 1, name: "qwen3:8b", app: "Ollama", model: "Qwen 3 8B", size: 5e9, modified: now, deletable: true },
  { id: 2, name: "mlx-community/Qwen3-8B-4bit", app: "MLX", model: "Qwen 3 8B", size: 4e9, modified: now, deletable: true },
  { id: 3, name: "whisper", app: "Hugging Face", model: null, size: 3e9, modified: now, deletable: true },
  { id: 4, name: "notes.txt", app: null, size: 1, deletable: true },
];
const rows = A_.modelRows(MR);
assert.deepEqual(rows.map((r) => r.id), [1, 2, 3]);
assert.deepEqual(rows[0].also, ["MLX"]);
assert.deepEqual(rows[2].also, []);

// Media: by project, finished or work in progress, audio takes
const H0 = "/Users/x";
const med = [
  item("Videos", "launch-final.mp4", `${H0}/Documents/workshop/launch-final.mp4`, 900e6, 3),
  item("Videos", "launch v2.mp4", `${H0}/Documents/workshop/launch v2.mp4`, 800e6, 4),
  item("Rendered output folders", "renders in workshop", `${H0}/Documents/workshop/renders`, 500e6, 5, { kind: "dir", type: "folder" }),
  item("Audio", "take-1.wav", `${H0}/Music/voice/take-1.wav`, 40e6, 2),
  item("Audio", "take-2.wav", `${H0}/Music/voice/take-2.wav`, 40e6, 2),
  item("Ollama models", "llama", `${H0}/.ollama/x`, 4e9, 2, { kind: "ollama", type: "ollama model" }),
];
A_.markNested(med);
const CS = A_.creatorStats(med, H0);
assert.equal(CS.total, 900e6 + 800e6 + 500e6 + 80e6);
assert.equal(CS.projects[0].label, "~/Documents/workshop");
assert.equal(CS.finals, 900e6);
assert.equal(CS.drafts, 800e6 + 500e6 + 80e6);
assert.deepEqual(CS.takes.map((t) => [t.count, t.size]), [[2, 80e6]]);
assert.equal(A_.isDraft({ category: "Videos", name: "final.mp4", path: "/a/exports/final.mp4" }), true);
assert.equal(A_.isDraft({ category: "Videos", name: "contest.mp4", path: "/a/b/contest.mp4" }), false);

// History: growth since the last scan of the same kind, and space freed
const hist = [
  { t: 1, kind: "scan", mode: "full", total: 100 }, { t: 2, kind: "scan", mode: "quick", total: 10 },
  { t: 3, kind: "freed", bytes: 30 }, { t: 4, kind: "scan", mode: "full", total: 80 },
];
const HS = A_.historyStats(hist, "full");
assert.equal(HS.delta, -20);
assert.equal(HS.freed, 30);
assert.equal(A_.historyStats(hist, "dups-quick").delta, null);

// The summary picture holds totals only
const svg = A_.summarySvg({ total: 5e9, untouched: 1e9, by_kind: { models: 3e9, media: 1e9, dev: 9e8, other: 1e8 } },
  { name: "Unstuffy", date: "22 Dec 2026", dups: 2e8, freed: 0 });
assert.match(svg, /^<svg/);
assert.match(svg, /5\.0 GB/);
assert.ok(!/\/Users|~\//.test(svg));

console.log("analytics tests passed (59 checks)");
