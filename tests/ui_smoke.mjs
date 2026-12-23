// End-to-end check of the web page: starts the tool on a fake home folder, loads the page in
// jsdom, uses the filters, selects, reviews and moves files to the (fake) Trash.
// Needs jsdom:  npm install --no-save jsdom   then   node tests/ui_smoke.mjs
import { spawn, execFileSync } from "node:child_process";
import { mkdtempSync, existsSync, readdirSync, writeFileSync, utimesSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";
import { JSDOM, VirtualConsole } from "jsdom";

const here = dirname(fileURLToPath(import.meta.url));
const tool = join(here, "..", "unstuffy.py");
const tmp = mkdtempSync(join(tmpdir(), "maccleanup-ui-"));
const home = join(tmp, "Users", "tester");
execFileSync("mkdir", ["-p", home]);
execFileSync("python3", [join(here, "make_fake_home.py"), home]);
// one old file, for the "more than a year ago" filter
const old = join(home, "Downloads", "design-assets.zip");
const twoYears = Date.now() / 1000 - 2 * 365 * 86400;
utimesSync(old, twoYears, twoYears);
const conf = join(tmp, "conf.json");
writeFileSync(conf, JSON.stringify({ min_size_mb: { video: 1, audio: 1, image: 1, image_batch: 1, archive: 1, model: 1, leftover: 1,
  render: 4, big_folder: 5, app_cache: 1 } }));

const start = () => spawn("python3", [tool, "--home", home, "--config", conf, "--no-browser", "--trash-method", "manual",
  "--no-docker", "--no-ollama-cli"], { stdio: ["ignore", "pipe", "inherit"], env: cleanEnv() });
const started = (p) => new Promise((res, rej) => {
  let buf = "";
  p.stdout.on("data", (d) => { buf += d; const m = buf.match(/Open: (\S+)/); if (m) res([m[1], buf]); });
  setTimeout(() => rej(new Error("tool did not start")), 10000);
});
let proc = start();
const [url, banner] = await started(proc);
assert.match(banner, /Keep this Terminal window open while you use the page/);
const base = new URL(url);
function cleanEnv() { // tool locations from this machine must not leak into the fake home
  const e = { ...process.env };
  for (const k of ["OLLAMA_MODELS", "HF_HOME", "HF_HUB_CACHE", "XDG_CACHE_HOME", "XDG_DATA_HOME", "CARGO_HOME", "RUSTUP_HOME"]) delete e[k];
  return e;
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const alerts = [];

const pageErrors = [];
const vc = new VirtualConsole();
vc.on("jsdomError", (e) => pageErrors.push(e.message || String(e)));
try {
  const html = await (await fetch(url)).text();
  const dom = new JSDOM(html, {
    url, runScripts: "dangerously", pretendToBeVisual: true, virtualConsole: vc,
    beforeParse(w) {
      w.fetch = (u, o) => fetch(new URL(u, base), o);
      w.alert = (m) => alerts.push(m);
      w.confirm = () => { alerts.push("confirm"); return true; };
      w.HTMLElement.prototype.scrollIntoView = () => {}; w.scrollTo = () => {};
    },
  });
  const w = dom.window, d = w.document, $ = (id) => d.getElementById(id);
  const until = async (fn, what) => { for (let k = 0; k < 100; k++) { if (fn()) return; await sleep(100); } throw new Error("timed out: " + what + " " + JSON.stringify(w.eval("({m:S&&S.scan_mode,sc:S&&S.scanning,id:S&&S.scan_id,page,LOST,home:$('homeView').hidden,res:$('resultsView').hidden,toast:$('toast').textContent})"))); };
  const change = (el) => el.dispatchEvent(new w.Event("change", { bubbles: true }));
  const input = (el) => el.dispatchEvent(new w.Event("input", { bubbles: true }));

  const ids = (sel = "#cats .itembox") => new Set([...d.querySelectorAll(sel)].map((b) => b.dataset.id));
  const box = (c) => d.querySelector(`.catbox[data-c="${c}"]`);
  const sec = (c) => d.getElementById("cat-" + c);
  const idle = () => { const S = w.eval("S"); return S && !S.scanning && !$("resultsView").hidden; };
  const pick = (name, value) => { const r = d.querySelector(`input[name=${name}][value=${value}]`); r.checked = true; change(r); };
  const scanTo = async (ws, depth, label) => { // from Home: a workspace card's Quick or Full, or all four
    const want = ws === "all" ? depth : `ws:${ws}:${depth}`, before = w.eval("S.scan_id");
    if ($("homeView").hidden) $("newScanBtn").click();
    const b = d.querySelector(`#homeView [data-scan="${want}"]`); assert.ok(b, want); b.click();
    await until(() => { const S = w.eval("S"); return S && S.scan_id > before && !S.scanning && S.scan_mode === want && idle(); }, label);
  };
  const tick = (text) => { const b = [...d.querySelectorAll("#cats .itembox")].find((x) => x.closest("tr").textContent.includes(text)); assert.ok(b, text); b.checked = true; change(b); };
  const yes = async () => { await until(() => $("askModal").style.display === "flex", "question in the page"); $("askYes").click(); };
  const done = () => until(() => /^Done/.test($("mTitle").textContent), "action done");

  // opens on Home: what it does, four workspaces with Quick and Full, and nothing is scanned
  await until(() => !$("homeView").hidden && d.querySelectorAll("#homeView .wsc").length === 4, "home rendered");
  await sleep(600);
  assert.deepEqual(pageErrors, []);
  assert.equal(w.eval("S.scan_mode"), null, "nothing is scanned until a workspace is picked");
  assert.equal(w.eval("S.scanning"), false);
  assert.ok($("resultsView").hidden && $("scanView").hidden && $("wsSeg").hidden);
  assert.match(d.querySelector("#homeView h1").textContent, /Let your Mac breathe/);
  assert.match($("homeView").textContent, /Nothing is moved or deleted until you see a preview and confirm it/);
  assert.deepEqual([...d.querySelectorAll("#homeView .wsc h3")].map((e) => e.textContent), ["AI", "Creator", "Developer", "General"]);
  for (const k of ["ai", "creator", "developer", "general"]) for (const dp of ["quick", "full"]) assert.ok(d.querySelector(`#homeView .ws-${k} [data-scan="ws:${k}:${dp}"]`), k + " " + dp);
  assert.match($("homeView").textContent, /Not scanned yet/);
  assert.match($("roText").textContent, /Read-only until you confirm an action/);
  // full scan of all four, then the results
  d.querySelector('#homeView [data-scan="full"]').click();
  await until(() => !$("resultsView").hidden && d.querySelectorAll("#overview .card").length >= 4, "overview rendered");
  assert.deepEqual(pageErrors, []);
  assert.ok($("homeView").hidden && $("scanView").hidden);
  assert.equal(d.querySelector("input[name=ws]:checked").value, "all");
  assert.deepEqual([...d.querySelectorAll("#wsSeg span")].map((e) => e.textContent), ["All four", "AI", "Creator", "Developer", "General"]);
  const bar = [...d.querySelectorAll(".subbar button")];
  assert.equal(bar.length, 5, "three tabs, Filters and New scan: " + bar.map((b) => b.textContent).join(", "));
  assert.ok($("filters").hidden, "filters collapsed until wanted");
  assert.ok($("selbar").hidden, "no selection bar until something is selected");
  assert.ok(d.querySelectorAll("#overview > .grid > .col > .card").length <= 4, "a few charts up front");
  assert.ok(d.querySelector("#moreCharts"), "the rest under More charts");
  // Home again keeps the results one click away, with each workspace's last total
  $("newScanBtn").click();
  assert.ok(!$("homeView").hidden && $("resultsView").hidden);
  assert.match($("homeView").textContent, /The results of your full scan of all four workspaces are still open/);
  assert.match(d.querySelector("#homeView .ws-ai .last").textContent, /Last scan: .* found, today/);
  d.querySelector('#homeView [data-page="results"]').click();
  assert.ok(!$("resultsView").hidden);

  // a summary with one card per workspace; picking one shows that workspace without a new scan
  const fy = d.querySelector("#overview .foryou");
  assert.match($("bigFig").textContent, /found across four workspaces$/);
  assert.match(fy.textContent, /hasn't changed in 6 months or more/);
  assert.match(fy.textContent, /has unknown use: it's never suggested/);
  const wsc = [...fy.querySelectorAll(".wscard")];
  assert.deepEqual(wsc.map((c) => c.querySelector(".hd").textContent), ["AI", "Creator", "Developer", "General"]);
  assert.match(wsc[0].textContent, /identical across apps/);
  const free = [...fy.querySelectorAll(".fy-list li")];
  assert.ok(free.length >= 2 && free.length <= 3, "two or three things to free first");
  free[0].querySelector("[data-select]").click();
  assert.ok(+$("selCount").textContent > 0);
  $("clearBtn").click();
  const scansBefore = w.eval("S.scan_id");
  d.querySelector("#overview .wscard[data-ws=ai]").click();
  assert.equal(d.querySelector("input[name=ws]:checked").value, "ai");
  assert.equal(w.eval("S.scan_id"), scansBefore, "switching workspace doesn't rescan");
  let cards = [...d.querySelectorAll("#overview .card h3")].map((e) => e.textContent);
  assert.deepEqual(cards.slice(0, 3), ["Your models", "Same model file in several apps", "Same model, different files"]);
  assert.match($("bigFig").textContent, /found in AI$/);
  assert.equal(d.body.className, "ws-ai", "the page takes the workspace's colour");
  // one total: the headline figure, the workspace card and the scan's own figure agree
  const bigNum = () => $("bigFig").firstChild.textContent.trim();
  const allCards = {};
  pick("ws", "all");
  for (const c of d.querySelectorAll("#overview .wscard")) allCards[c.dataset.ws] = c.querySelector("b").textContent;
  assert.equal(bigNum(), w.eval("human(S.profile.total)"), "page and scan count the same total");
  for (const k of ["ai", "creator", "developer", "general"]) {
    pick("ws", k);
    assert.equal(bigNum(), allCards[k], k + ": headline = workspace card");
    assert.equal(w.eval(`human(S.profile.ws.${k})`), bigNum(), k + ": page and scan agree");
  }
  pick("ws", "ai");
  // identical model files count as duplicates: no misleading zero
  assert.notEqual($("dupFact").querySelector(".n").textContent, "0 B");
  assert.match($("dupFact").textContent, /set of model files kept in more than one app/);
  $("tabItems").click();
  assert.ok(w.eval("shown().every(i=>i.ws==='ai')"), "only AI items shown");
  assert.ok(sec("same"), "identical model files section");
  assert.match(sec("same").textContent, /never merged/);
  assert.match($("cats").textContent, /a variant, not a duplicate/);
  // Merge on a set: a preview, locked until the Merge check passes on a Mac
  sec("same").querySelector("[data-merge]").click();
  await until(() => $("modal").style.display === "flex", "merge preview");
  assert.match($("mTitle").textContent, /^Preview: Merge 1 item/);
  assert.match($("mBody").textContent, /becomes a clone at the same path/);
  assert.match($("mBody").textContent, /Merge is locked/);
  assert.ok($("mGo").disabled, "can't confirm a locked merge");
  $("mCancel").click();
  await sleep(300);
  // unknown use: marked, never suggested, removable only after a warning
  tick("ggml-base.en.bin");
  assert.ok(d.querySelector("#cats tr.sel .chip.unk"), "unknown use chip");
  $("remBtn").click();
  await until(() => $("modal").style.display === "flex", "remove preview");
  assert.equal($("ackRow").style.display, "flex");
  $("mGo").click();
  assert.match($("toast").textContent, /unknown use/, "a message in the page, not a browser alert");
  $("ackBox").checked = true; $("mGo").click();
  await done();
  $("mCancel").click();
  await sleep(300);
  pick("ws", "all");
  $("tabOverview").click();
  cards = [...d.querySelectorAll("#overview > .grid > .col > .card h3")].map((e) => e.textContent);
  for (const c of ["Space by kind", "When it piled up", "Largest items"]) assert.ok(cards.includes(c), c);
  // models card: apps, same model in two apps, file dates said plainly
  const mc = [...d.querySelectorAll("#overview .card")].find((c) => c.querySelector("h3").textContent === "Your models");
  assert.match(mc.textContent, /also in /);
  assert.match(mc.textContent, /don't record when a model was last used/);
  const ot = [...d.querySelectorAll("#overview .card")].find((c) => c.querySelector("h3").textContent === "Over time");
  assert.match(ot.textContent, /first quick scan of all four workspaces|first full scan of all four workspaces/);
  // summary picture: totals only, never a file name or a folder
  $("shareBtn").click();
  assert.equal($("shareModal").style.display, "flex");
  const svg = w.eval("summarySvg(S.profile,{name:S.app_name,date:'today',dups:1})");
  assert.match(svg, /found that could be cleaned up/);
  assert.ok(!svg.includes(home) && !svg.includes("/Users") && !svg.includes("~/"), "no paths in the picture");
  for (const n of w.eval("S.items.map(i=>i.name)")) assert.ok(n.length < 4 || !svg.includes(n), "no item names: " + n);
  $("shareClose").click();
  assert.equal(d.title, "Unstuffy · Let your Mac breathe.");
  assert.ok(d.querySelectorAll("#overview svg rect[data-tip]").length > 0, "stacked columns drawn");
  d.querySelector("[data-bucket=week]").click();
  assert.match($("overview").textContent, /last 16 weeks/);
  // insights: computed advice with "Select these"
  $("tabInsights").click();
  const ins = [...d.querySelectorAll("#insightsView .ins h3")].map((e) => e.textContent);
  assert.ok(ins.length >= 8, ins.join(" | "));
  const selBtn = [...d.querySelectorAll("#insightsView [data-select]")].find((b) => /identical files/.test(b.closest(".ins").textContent));
  selBtn.click();
  assert.equal($("selCount").textContent, "5");
  assert.ok(!$("selbar").hidden, "selection bar shows once something is selected");
  $("clearBtn").click();
  assert.ok($("selbar").hidden);

  // Items: one Duplicates group holds identical files and repeated downloads
  $("tabItems").click();
  await until(() => d.querySelectorAll("#cats .itembox").length > 10, "items rendered");
  const total = +$("grand").textContent.match(/· (\d+) items/)[1];
  const dup = sec("Duplicates");
  const heads = () => [...sec("Duplicates").querySelectorAll(".sethead")];
  assert.equal(heads().length, 7, heads().map((h) => h.querySelector("b").textContent).join(" | "));
  assert.match(dup.textContent, /found by comparing the files byte for byte/);
  assert.match(dup.textContent, /Keep this one/);
  assert.match(sec("Duplicates").querySelector("h2").textContent, /up to /);
  assert.equal([...dup.querySelectorAll(".itembox")].filter((b) => b.checked).length, 0, "nothing preselected");
  const setHead = (re) => heads().find((h) => re.test(h.querySelector("b").textContent));
  const selNames = () => [...sec("Duplicates").querySelectorAll("tr.sel td:nth-child(2) > div:first-child")].map((e) => e.textContent).sort();
  heads().filter((h) => /^starter-pack\.zip$/.test(h.querySelector("b").textContent)).find((h) => /some copies differ/.test(h.textContent)).querySelector("[data-keep=first]").click();
  assert.deepEqual(selNames(), ["starter-pack (1).zip", "starter-pack (2).zip"]);
  // Remove shows a preview: nothing moves until Confirm
  $("remBtn").click();
  await until(() => $("modal").style.display === "flex", "remove preview");
  assert.match($("mTitle").textContent, /^Preview: Remove 2 items/);
  assert.match($("mIntro").textContent, /Nothing has changed yet/);
  assert.match($("mBody").textContent, /until you empty the Trash/);
  assert.ok(existsSync(join(home, "Documents", "packs", "starter-pack (1).zip")), "preview moved nothing");
  $("mCancel").click();
  await sleep(300);
  $("clearBtn").click();
  // Analyse explains an item and offers its actions
  d.querySelector(`#cats [data-analyse]`) && [...d.querySelectorAll("#cats tr")].find((r) => r.textContent.includes("recording.wav")).querySelector("[data-analyse]").click();
  await until(() => $("anModal").style.display === "flex", "analyse");
  assert.match($("anBody").textContent, /Used byyour file/);
  assert.match($("anBody").textContent, /Gone for good unless you have a backup/);
  // Protect from Analyse: never suggested; Remove is off; undo from History
  $("anBody").querySelector("[data-act=protect]").click();
  await until(() => w.eval("(S.protect||[]).length") === 1, "protected");
  await until(() => d.querySelector("#cats .chip.prot"), "protected chip");
  tick("recording.wav");
  assert.ok($("remBtn").disabled, "Remove off for a protected item");
  assert.equal($("protBtn").textContent, "Unprotect");
  $("clearBtn").click();
  $("histBtn").click();
  assert.match($("histBody").textContent, /Protected ~\/Downloads\/recording\.wav/);
  $("histBody").querySelector("[data-undo]").click();
  await yes();
  await until(() => w.eval("(S.protect||[]).length") === 0, "unprotected");
  $("histClose").click();

  // filters, then remove two files for real, and undo it from History
  $("filterBtn").click();
  const mp3 = [...d.querySelectorAll(".typebox")].find((b) => b.value === "mp3");
  mp3.checked = true; change(mp3);
  assert.equal(ids().size, 3, "three mp3 files shown");
  assert.equal($("filterBtn").textContent, "Filters (1)");
  $("q").value = "interview*"; input($("q"));
  assert.equal(ids().size, 2);
  $("selShown").click();
  assert.equal($("selCount").textContent, "2");
  $("remBtn").click();
  await until(() => $("modal").style.display === "flex", "remove preview");
  assert.equal($("mGo").textContent, "Confirm remove");
  $("mGo").click();
  await done();
  assert.match($("mTitle").textContent, /Done: 2 items/);
  assert.match($("mIntro").textContent, /undo it from More → History and undo until you empty the Trash/);
  const trash = readdirSync(join(home, ".Trash"));
  assert.ok(trash.includes("interview-part1.mp3") && trash.includes("interview-part1 copy.mp3"), trash.join(","));
  $("mCancel").click();
  await until(() => ids().size === 0, "list refreshed");
  $("histBtn").click();
  assert.match($("histBody").textContent, /Removed 2 items/);
  $("histBody").querySelector("[data-undo]").click();
  await yes();
  await until(() => existsSync(join(home, "Downloads", "interview-part1.mp3")), "put back from the Trash");
  assert.ok(existsSync(join(home, "Desktop", "interview-part1 copy.mp3")));
  $("histClose").click();
  $("clearFilters").click();

  // archive: pick a folder the first time; the folder path is kept inside it
  tick("Ollama-darwin.dmg");
  $("archBtn").click();
  await until(() => $("modal").style.display === "flex", "archive folder");
  assert.match($("mTitle").textContent, /choose a folder/);
  $("dest").value = "~/Archive"; $("destApply").click();
  await until(() => /^Preview: Archive 1 item/.test($("mTitle").textContent), "archive preview");
  assert.match($("mBody").textContent, /moving them frees no space there/);
  $("mGo").click();
  await done();
  assert.ok(existsSync(join(home, "Archive", "Downloads", "Ollama-darwin.dmg")));
  $("mCancel").click();
  await sleep(300);
  $("clearBtn").click();
  // permanent delete: chosen in the preview, with its own warning
  tick("recording.wav");
  $("remBtn").click();
  await until(() => $("modal").style.display === "flex", "remove preview");
  $("permBox").checked = true; change($("permBox"));
  await until(() => $("mGo").textContent === "Delete permanently", "permanent plan");
  assert.match($("mBody").textContent, /can't be undone/);
  $("mGo").click();
  await yes();
  await done();
  assert.ok(!existsSync(join(home, "Downloads", "recording.wav")));
  $("mCancel").click();
  await sleep(300);

  // a second full scan: growth and the space freed since the first one
  await scanTo("all", "full", "second full scan");
  $("tabOverview").click();
  const ot2 = [...d.querySelectorAll("#overview .card")].find((c) => c.querySelector("h3").textContent === "Over time");
  assert.match(ot2.querySelector(".sub").textContent, /^(Up|Down) .* since .* freed with Unstuffy/);
  $("tabItems").click();

  // quick scan: duplicates are "not checked", with a way to check them from the results
  await scanTo("all", "quick", "quick scan");
  assert.equal($("overview").style.display, "", "a new scan opens on the Overview");
  $("tabItems").click();
  assert.ok(![...d.querySelectorAll("#cats section h2")].some((h) => /Audio|Videos/.test(h.textContent)));
  assert.match(sec("Duplicates").textContent, /didn't compare files/);
  sec("Duplicates").querySelector("[data-scan]").click();
  await until(() => { const S = w.eval("S"); return S && !S.scanning && S.scan_mode === "dups-quick" && idle(); }, "duplicate scan");
  $("tabItems").click();
  assert.match($("status").textContent, /Quick duplicate scan finished/);
  const dheads = [...d.querySelectorAll("#cats section h2")].map((h) => h.textContent);
  assert.ok(dheads.length === 1 && /Duplicates/.test(dheads[0]), dheads.join(" | "));

  // one workspace at a time
  await scanTo("creator", "quick", "creator scan");
  assert.equal(w.eval("S.scan_mode"), "ws:creator:quick");
  assert.ok(w.eval("S.items.length>0&&S.items.every(i=>i.ws==='creator')"));
  assert.match($("status").textContent, /Quick scan of Creator finished/);

  // one workspace's results carry its name, not the four tabs
  assert.ok($("wsSeg").hidden && !$("wsTitle").hidden);
  assert.match($("wsTitle").textContent, /Creator/);

  // a scan shows a progress page with Stop; Stop keeps partial results
  $("newScanBtn").click();
  d.querySelector('#homeView [data-scan="full"]').click();
  await until(() => !$("scanView").hidden && $("stopBtn"), "full scan running");
  assert.match($("scanView").textContent, /Scanning all four workspaces · Full/);
  assert.match($("scanView").textContent, /Nothing on your Mac is changed while scanning/);
  assert.ok($("homeView").hidden && $("resultsView").hidden);
  $("stopBtn").click();
  await until(idle, "stopped");
  assert.match($("status").textContent, /stopped|finished/);

  // one-area scan from Home
  $("newScanBtn").click();
  $("areaPick").value = "audio"; change($("areaPick"));
  await until(() => { const S = w.eval("S"); return S && !S.scanning && S.scan_mode === "area:audio" && idle(); }, "area scan");
  $("tabItems").click();
  const aheads = [...d.querySelectorAll("#cats section h2")].map((h) => h.textContent);
  assert.ok(/Audio/.test(aheads[0]), aheads.join(" | "));
  assert.deepEqual(pageErrors, []);

  // on battery, a full scan offers the quick one first
  $("newScanBtn").click();
  w.eval("S.on_battery=true");
  d.querySelector('#homeView [data-scan="ws:general:full"]').click();
  await until(() => $("askModal").style.display === "flex", "battery question");
  assert.match($("askText").textContent, /on battery/);
  assert.equal($("askNo").textContent, "Full scan");
  $("askYes").click();
  await until(() => { const S = w.eval("S"); return S && !S.scanning && S.scan_mode === "ws:general:quick" && idle(); }, "quick scan instead on battery");
  // the tool stops while the page is open: one clear screen, no browser alerts, and it reconnects
  $("newScanBtn").click();
  proc.kill(); await new Promise((r) => proc.on("exit", r));
  d.querySelector('#homeView [data-scan="ws:ai:quick"]').click();
  await until(() => !$("lostView").hidden, "stopped screen");
  assert.match($("lostView").textContent, /isn't running/);
  assert.match($("lostView").textContent, /python3 .*unstuffy\.py/);
  assert.match($("lostView").textContent, /reconnects by itself/);
  proc = start(); await started(proc);
  await until(() => $("lostView").hidden, "reconnected after a restart");
  await until(() => /running again/.test($("toast").textContent), "running again message");
  assert.match($("homeView").textContent, /is ready to open/, "the last scan opens again");
  d.querySelector('#homeView [data-page="results"]').click();
  assert.ok(!$("resultsView").hidden && w.eval("S.items.length") > 0);
  // an error inside the tool answers with a readable message, also in the page
  const bad = await fetch(new URL("/api/analyse?t=" + base.searchParams.get("t"), base), { method: "POST", headers: { "X-Token": base.searchParams.get("t"), "Content-Type": "application/json" }, body: '{"id": "x"}' });
  assert.equal(bad.status, 400);
  assert.match((await bad.json()).error, /./);
  assert.deepEqual(alerts, [], "no browser alerts or confirms");
  assert.deepEqual(pageErrors, []);

  console.log(`ui smoke test passed (${total} items: Home with no scan until you pick one, a stopped-tool screen that reconnects, messages in the page, workspaces, progress page and Stop, previews before every change, Merge locked until checked, unknown use, Protect, Analyse, Remove, Archive, permanent, history and undo, filters, quick, duplicate, workspace and one-area scans, one Duplicates group, info-only groups, personal summary, page order, models and media cards, history, summary picture)`);
  w.close();
} finally {
  proc.kill();
  rmSync(tmp, { recursive: true, force: true });
}
