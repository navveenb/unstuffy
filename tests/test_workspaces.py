"""Workspaces, Analyse, Protect, plans, Merge, history and undo, and the command line."""
import contextlib
import io
import json
import os
import shutil
import sys
import threading
import time
import unittest
import unittest.mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import unstuffy as mc  # noqa: E402
from test_unstuffy import FakeHomeCase, small_config, SMALL  # noqa: E402

MB = 1000 * 1000


def fake_clone(src, dst):
    """Stands in for APFS cloning on test machines: a plain copy with the same bytes."""
    if os.path.lexists(dst):
        raise FileExistsError(dst)
    shutil.copyfile(src, dst)


class WorkspaceTests(FakeHomeCase):
    def H(self, *p):
        return os.path.join(self.home, *p)

    def scan(self, mode="full", **kw):
        cfg = small_config(self.home, sysroot=self.sys, **kw)
        sc = mc.Scanner(cfg, mode=mode)
        sc.scan()
        return cfg, sc

    def test_every_category_has_a_workspace(self):
        self.assertEqual(set(mc.CATEGORIES), set(mc.CAT_WS))

    def test_workspace_scans_keep_their_own_items(self):
        for ws in mc.WS_KEYS:
            for depth in ("quick", "full"):
                _, sc = self.scan(f"ws:{ws}:{depth}")
                self.assertTrue(sc.items, (ws, depth))
                self.assertEqual({mc.ws_of(i) for i in sc.items}, {ws}, (ws, depth))
        _, sc = self.scan("ws:creator:quick")
        self.assertTrue(any(i.name == "recording.wav" for i in sc.items))   # Downloads is a usual folder
        with self.assertRaises(ValueError):
            mc.Scanner(small_config(self.home), mode="ws:ai:deep")

    def test_identical_model_files_across_apps_and_variants(self):
        _, sc = self.scan("ws:ai:quick")
        same = [i for i in sc.items if i.category == mc.MODEL_SAME]
        self.assertEqual(sorted(i.extra["app"] for i in same), ["LM Studio", "Ollama"])
        self.assertEqual({i.extra["mset"] for i in same}, {1})
        olla = next(i for i in same if i.extra["app"] == "Ollama")
        self.assertFalse(olla.deletable)      # an Ollama blob is removed through its model
        self.assertIn("merge", mc.allowed_actions(olla))
        # the same Qwen model in three apps as different files: variants, never merged
        self.assertEqual(len(sc.variants), 1)
        self.assertEqual(sc.variants[0]["apps"], ["LM Studio", "MLX", "Ollama"])
        # Llama 3.2 3B is the same file in two apps: identical, so not called a variant
        self.assertFalse(any("Llama" in v["model"] for v in sc.variants))
        self.assertIn("identical across apps", sc.profile["ws_head"]["ai"])

    def test_totals_agree_everywhere(self):
        """The headline, the workspace figures and the Found total are one number."""
        for mode in ["full", "quick"] + [f"ws:{w}:{d}" for w in mc.WS_KEYS for d in ("quick", "full")]:
            _, sc = self.scan(mode)
            pr = sc.profile
            counted = mc.counted(sc.items)
            self.assertEqual(pr["total"], sum(i.size for i in counted), mode)
            self.assertEqual(pr["total"], sum(pr["ws"].values()), mode)
            self.assertEqual(pr["total"], sum(pr["by_kind"].values()), mode)
            if sc.ws:
                self.assertEqual(pr["ws"][sc.ws], pr["total"], mode)
            # each file once: no path counted twice, nothing inside a counted folder
            mains = [i.main for i in counted]
            self.assertEqual(len(mains), len(set(mains)), mode)

    def test_identical_model_files_are_counted_as_duplicates(self):
        _, sc = self.scan("ws:ai:quick")
        sm = sc.profile["same"]
        self.assertEqual(sm["model_sets"], 1)
        blob = next(i for i in sc.items if i.category == mc.MODEL_SAME)
        self.assertEqual(sm["model_free"], blob.size)       # one extra copy
        self.assertEqual(sm["files_checked"], "not_checked")  # an AI quick scan doesn't compare other files
        self.assertEqual(sm["total"], sm["model_free"] + sm["file_free"])
        _, sc = self.scan("full")
        sm = sc.profile["same"]
        self.assertEqual(sm["files_checked"], "done")
        self.assertGreaterEqual(sm["model_sets"], 1)
        self.assertGreater(sm["total"], sm["model_free"])

    def test_copies_inside_app_or_project_folders_are_never_suggested(self):
        """An app may keep its own copy of a file (a job folder, a project's footage). Only
        extra copies in Downloads and Desktop are suggested; the keeper is outside them."""
        data = os.urandom(1500 * 1000)
        job = self.H("Documents", "ExampleEditor", "jobs", "job-17")
        for p in (self.H("Downloads", "take-04.wav"), os.path.join(job, "take-04.wav"),
                  self.H("Documents", "radio-show", "take-04.wav")):
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "wb") as f:
                f.write(data)
        cfg, sc = self.scan("dups-full")
        dset = [i for i in sc.items if i.dup_group and i.name == "take-04.wav"]
        self.assertEqual(len(dset), 3)
        role = {os.path.relpath(i.main, self.home): i.extra.get("dup_role") for i in dset}
        self.assertEqual(role["Downloads/take-04.wav"], "safe")
        self.assertEqual(list(role.values()).count("keep"), 1)
        self.assertNotEqual(role["Downloads/take-04.wav"], "keep")
        self.assertIn("project", role.values())
        ins = {x["id"]: x for x in sc.insights}["duplicates"]
        by = {i.id: i for i in sc.items}
        self.assertTrue(all(by[i].extra.get("dup_role") == "safe" for i in ins["item_ids"]))
        self.assertTrue(any("inside app or project folders" in l for l in ins["lines"]))
        ff = next((x for x in sc.profile["free_first"] if x["key"] == "duplicates"), None)
        if ff:
            self.assertTrue(all(by[i].extra.get("dup_role") == "safe" for i in ff["item_ids"]))
        # one count everywhere: the insight's size is what the profile reports for files
        self.assertEqual(ins["size"], sc.profile["same"]["file_free"])
        # removing a copy inside a project folder comes with a warning in the preview
        proj = next(i for i in dset if i.extra.get("dup_role") == "project")
        plan = mc.make_plan(cfg, "remove", [proj], sc.items)
        self.assertIn("inside app or project folders", plan["risks"][0])

    def test_downloads_advice_selects_only_installers(self):
        for n, ext in (("tool", ".dmg"), ("notes", ".pdf"), ("photo", ".jpg")):
            p = self.H("Downloads", n + ext)
            with open(p, "wb") as f:
                f.write(os.urandom(1200 * 1000))
        _, sc = self.scan("full")
        ins = {x["id"]: x for x in sc.insights}["downloads"]
        by = {i.id: i for i in sc.items}
        self.assertTrue(ins["item_ids"])
        self.assertTrue(all(by[i].main.endswith((".dmg", ".pkg", ".iso", ".xip")) for i in ins["item_ids"]))
        self.assertEqual(ins["size"], sum(by[i].size for i in ins["item_ids"]))

    def test_a_model_folder_with_only_settings_is_marked_partial(self):
        _, sc = self.scan("ws:ai:quick")
        part = next(i for i in sc.items if "Big-Chat-30B" in i.name)
        self.assertTrue(part.extra.get("partial"))
        self.assertTrue(part.to_json()["partial"])
        whole = next(i for i in sc.items if "Llama-3.2-1B-4bit" in i.name)
        self.assertFalse(whole.extra.get("partial"))

    def test_hidden_parts_of_the_page_stay_hidden(self):
        """The page's own styles must never show an element marked hidden (the workspace tabs
        showed on Home and after a one-workspace scan)."""
        self.assertIn("[hidden]{display:none!important}", mc.PAGE)

    def test_file_checks_are_kept_between_launches_only_for_unchanged_files(self):
        """A second launch skips reading unchanged files, reads a changed one again, and a
        saved check alone never puts a copy in a preview."""
        data = os.urandom(2 * 1000 * 1000)
        for p in (self.H("Downloads", "clip.mov"), self.H("Desktop", "clip.mov")):
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "wb") as f:
                f.write(data)
        cfg, first = self.scan("dups-full")
        self.assertGreater(first.stats["bytes_read"], 2 * 1000 * 1000)
        self.assertEqual(first.stats["bytes_reused"], 0)
        path = mc.checks_path(cfg)
        self.assertTrue(os.path.isfile(path))
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
        cfg, second = self.scan("dups-full")       # a new Scanner: like a new launch
        self.assertGreater(second.stats["bytes_reused"], 2 * 1000 * 1000)
        self.assertLess(second.stats["bytes_read"], first.stats["bytes_read"])
        clips = [i for i in second.items if i.dup_group and i.name == "clip.mov"]
        self.assertEqual(len(clips), 2)
        self.assertTrue(all(i.extra.get("checked_earlier") for i in clips))
        # the files are read again before a preview: still identical, so the copy goes in
        plan = mc.make_plan(cfg, "remove", [clips[1]], second.items)
        self.assertEqual(len(plan["entries"]), 1)
        # one copy changes behind the scan's back but keeps its size and date: the preview
        # reads it again and leaves it out
        other = clips[0].main
        st = os.stat(other)
        with open(other, "r+b") as f:
            f.write(b"x")
        os.utime(other, ns=(st.st_atime_ns, st.st_mtime_ns))
        plan = mc.make_plan(cfg, "remove", [clips[1]], second.items)
        self.assertEqual(plan["entries"], [])
        self.assertIn("no longer identical", plan["blocked"][0]["why"])
        # a changed file is read again on the next scan, even with its old date back
        cfg, third = self.scan("dups-full")
        self.assertFalse([i for i in third.items if i.dup_group and i.name == "clip.mov"])
        # forget: the next scan reads everything again
        mc.forget_checks(cfg)
        self.assertFalse(os.path.exists(path))
        cfg, fourth = self.scan("dups-full")
        self.assertEqual(fourth.stats["bytes_reused"], 0)
        # switched off: nothing is kept
        os.unlink(path)
        cfg = small_config(self.home, sysroot=self.sys, keep_checks=False)
        mc.Scanner(cfg, mode="dups-full").scan()
        self.assertFalse(os.path.exists(path))

    def test_scans_run_at_low_priority_and_report_their_work(self):
        _, sc = self.scan("ws:creator:quick")
        self.assertIn(sc.stats["priority"], ("background", "low"))
        self.assertGreaterEqual(sc.stats["took_s"], 0)
        out = []
        mc.print_scan(sc, out.append)
        self.assertTrue(out[1].startswith("  Took "), out[:2])
        cfg = small_config(self.home, sysroot=self.sys, low_priority=False)
        sc = mc.Scanner(cfg, mode="ws:creator:quick")
        sc.scan()
        self.assertEqual(sc.stats["priority"], "normal")

    def test_battery_is_asked_at_most_once_a_minute(self):
        mc._battery.update(t=0.0, v=None)
        calls = []
        real = mc.subprocess.run

        def fake(cmd, **kw):
            calls.append(cmd)
            return unittest.mock.Mock(stdout="Now drawing from 'Battery Power'\n")
        with unittest.mock.patch.object(mc.sys, "platform", "darwin"), \
                unittest.mock.patch.object(mc.shutil, "which", return_value="/usr/bin/pmset"), \
                unittest.mock.patch.object(mc.subprocess, "run", fake):
            self.assertTrue(mc.on_battery())
            self.assertTrue(mc.on_battery())
        self.assertEqual(len(calls), 1)
        self.assertIs(mc.subprocess.run, real)
        mc._battery.update(t=0.0, v=None)

    def test_the_page_stays_light_while_a_scan_runs(self):
        cfg = small_config(self.home, sysroot=self.sys)
        app = mc.App(cfg, mc.Deleter(cfg, "manual", True))
        app.scanning = True
        st = app.state()
        self.assertEqual(st["items"], [])
        self.assertNotIn("history", st)       # files aren't read again on every progress poll
        self.assertIn("progress", st)
        app.scanning = False
        self.assertIn("on_battery", app.state())
        self.assertIn("Forget file checks", mc.PAGE)
        self.assertIn("visibilitychange", mc.PAGE)

    def test_versions_are_grouped_for_review_not_as_duplicates(self):
        d = self.H("Movies", "launch")
        os.makedirs(d)
        for n, name in enumerate(["launch-video final.mp4", "launch-video final v2.mov",
                                  "launch-video export 1080p.mp4", "other.mp4"]):
            with open(os.path.join(d, name), "wb") as fh:
                fh.write(os.urandom(2 * MB + n))
        _, sc = self.scan("ws:creator:full")
        self.assertEqual(len(sc.versions), 1)
        v = sc.versions[0]
        self.assertEqual(v["name"], "launch video")
        names = sorted(i.name for i in sc.items if i.extra.get("vgroup") == v["n"])
        self.assertEqual(names, ["launch-video export 1080p.mp4", "launch-video final v2.mov",
                                 "launch-video final.mp4"])
        for i in sc.items:
            if i.extra.get("vgroup"):
                self.assertIsNone(i.dup_group)
                self.assertNotIn("merge", mc.allowed_actions(i))
        self.assertEqual(mc.version_stem("Intro take 2 (1).wav"), "intro")

    def test_unknown_use_is_never_suggested_but_can_be_removed_with_a_warning(self):
        cfg, sc = self.scan("full")
        unknown = [i for i in sc.items if mc.use_of(i) is None]
        self.assertTrue(any(i.name == "ggml-base.en.bin" for i in unknown))
        picked = {iid for x in sc.profile["free_first"] for iid in x["item_ids"]}
        self.assertFalse(picked & {i.id for i in unknown})
        loose = next(i for i in unknown if i.name == "ggml-base.en.bin")
        self.assertNotIn("merge", mc.allowed_actions(loose))
        plan = mc.make_plan(cfg, "remove", [loose], sc.items)
        self.assertTrue(plan["needs_ack"])
        with self.assertRaises(ValueError):
            mc.apply_plan(cfg, plan, mc.Deleter(cfg, "manual"))
        self.assertTrue(os.path.exists(loose.main))
        res = mc.apply_plan(cfg, plan, mc.Deleter(cfg, "manual"), ack_unknown=True)
        self.assertTrue(res["ok"], res)
        self.assertFalse(os.path.exists(loose.main))

    def test_protect_blocks_actions_and_suggestions(self):
        cfg = small_config(self.home, sysroot=self.sys)
        mc.protect_action(cfg, "~/Downloads")
        _, sc = self.scan("full")
        wav = next(i for i in sc.items if i.name == "recording.wav")
        self.assertTrue(wav.extra["protected"])
        self.assertEqual(mc.allowed_actions(wav), ["analyse", "protect"])
        plan = mc.make_plan(cfg, "remove", [wav], sc.items)
        self.assertEqual(plan["entries"], [])
        self.assertEqual(plan["blocked"][0]["why"], "protected")
        picked = {iid for x in sc.profile["free_first"] for iid in x["item_ids"]}
        self.assertNotIn(wav.id, picked)
        act = mc.read_actions(cfg)[-1]
        self.assertEqual(act["action"], "protect")
        mc.undo_action(cfg, act["id"])
        self.assertEqual(mc.read_protect(cfg), [])

    def test_analyse_explains_use_related_and_cost(self):
        _, sc = self.scan("ws:ai:quick")
        olla = next(i for i in sc.items if i.name == "llama3.2:3b")
        r = mc.analyse_item(olla, sc.items, self.home)
        self.assertEqual(r["used_by"], "Ollama")
        self.assertEqual(r["get_back"], "Download again, " + mc.human(olla.size))
        self.assertTrue(any("set m1" in x["why"] for x in r["related"]))
        qwen = next(i for i in sc.items if i.name == "qwen3:8b")
        r = mc.analyse_item(qwen, sc.items, self.home)
        self.assertTrue(any("different file" in x["why"] for x in r["related"]))

    def test_merge_stays_locked_until_its_check_passes(self):
        cfg, sc = self.scan("ws:ai:quick")
        same = [i for i in sc.items if i.category == mc.MODEL_SAME]
        plan = mc.make_plan(cfg, "merge", same, sc.items)
        self.assertTrue(plan["locked"])
        with self.assertRaises(ValueError):
            mc.apply_plan(cfg, plan, mc.Deleter(cfg), clone=fake_clone)
        if sys.platform != "darwin":
            r = mc.merge_check(cfg)          # real cloning isn't available here
            self.assertFalse(r["passed"])
            self.assertFalse(mc.merge_status(cfg)["ready"])

    def test_merge_check_merge_and_undo_with_a_stand_in_clone(self):
        cfg, sc = self.scan("ws:ai:quick")
        r = mc.merge_check(cfg, clone=fake_clone, size=2 * MB, space_check=False)
        self.assertTrue(r["passed"], r)
        self.assertEqual([c["check"] for c in r["checks"]],
                         ["make a clone", "contents identical", "permissions kept", "dates kept",
                          "original untouched", "copies stay independent", "undo works"])
        self.assertFalse([p for p in os.listdir(mc.state_path(cfg, "")) if p.startswith("merge-check-")])
        self.assertTrue(mc.merge_status(cfg)["ready"])
        same = [i for i in sc.items if i.category == mc.MODEL_SAME]
        lm = next(i for i in same if i.extra["app"] == "LM Studio")
        os.chmod(lm.main, 0o640)
        before = os.stat(lm.main)
        plan = mc.make_plan(cfg, "merge", [lm], sc.items)
        self.assertEqual(plan["locked"], "")
        self.assertEqual(plan["keep"]["app"], "Ollama")  # the oldest copy is kept
        self.assertEqual(len(plan["entries"]), 1)
        res = mc.apply_plan(cfg, plan, mc.Deleter(cfg), clone=fake_clone)
        self.assertTrue(res["ok"], res)
        after = os.stat(lm.main)
        self.assertNotEqual(after.st_ino, before.st_ino)               # replaced in one step
        self.assertEqual((after.st_mode & 0o777, after.st_mtime_ns), (0o640, before.st_mtime_ns))
        self.assertEqual(mc.full_hash(lm.main), plan["keep"]["hash"])
        self.assertFalse([f for f in os.listdir(os.path.dirname(lm.main)) if f.startswith(".")])
        act = mc.read_actions(cfg)[-1]
        self.assertEqual((act["action"], act["undo_kind"]), ("merge", "yes"))
        u = mc.undo_action(cfg, act["id"])
        self.assertTrue(u["ok"], u)
        self.assertEqual(mc.full_hash(lm.main), plan["keep"]["hash"])

    def test_merge_refuses_different_disks_links_and_changed_files(self):
        cfg, sc = self.scan("ws:ai:quick")
        mc.merge_check(cfg, clone=fake_clone, size=MB, space_check=False)
        same = [i for i in sc.items if i.category == mc.MODEL_SAME]
        lm = next(i for i in same if i.extra["app"] == "LM Studio")
        plan = mc.make_plan(cfg, "merge", [lm], sc.items)
        with open(lm.main, "ab") as fh:   # changed after the preview
            fh.write(b"x")
        res = mc.apply_plan(cfg, plan, mc.Deleter(cfg), clone=fake_clone)
        self.assertFalse(res["ok"])
        self.assertEqual(res["skipped"][0]["why"], "changed since the preview")
        self.assertIsNone(res["action"])
        # a hard link to the file kept is already shared: nothing to merge
        olla = next(i for i in same if i.extra["app"] == "Ollama")
        shutil.copyfile(olla.main, lm.main)
        cfg, sc = self.scan("ws:ai:quick")
        same = [i for i in sc.items if i.category == mc.MODEL_SAME]
        keep = min(same, key=lambda i: (i.modified or 0, i.main))
        other = next(i for i in same if i is not keep)
        os.unlink(other.main)
        os.link(keep.main, other.main)
        plan = mc.make_plan(cfg, "merge", same, same)
        self.assertEqual(plan["entries"], [])
        self.assertIn("hard link", plan["blocked"][0]["why"])
        with self.assertRaises(ValueError):
            mc.make_plan(cfg, "merge", [i for i in sc.items if i.kind == "ollama"][:1], sc.items)

    def test_plans_go_stale(self):
        cfg, sc = self.scan("full")
        wav = next(i for i in sc.items if i.name == "recording.wav")
        plan = mc.make_plan(cfg, "remove", [wav], sc.items)
        plan["t"] -= 7 * 3600
        with self.assertRaises(ValueError):
            mc.apply_plan(cfg, plan, mc.Deleter(cfg, "manual"))
        self.assertTrue(os.path.exists(wav.main))


class CommunityScannerTests(FakeHomeCase):
    def test_a_scanner_finds_unstuffy_measures_and_owns_the_actions(self):
        folder = os.path.join(self.tmp, "scanners")
        os.makedirs(folder)
        shutil.copy(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                 "examples", "scanners", "comfyui.py"), folder)
        with open(os.path.join(folder, "broken.py"), "w") as fh:
            fh.write("WORKSPACE = 'nowhere'\n")
        ckpt = os.path.join(self.home, "ComfyUI", "models", "checkpoints")
        os.makedirs(ckpt)
        with open(os.path.join(ckpt, "sdxl.safetensors"), "wb") as fh:
            fh.write(os.urandom(3 * MB))
        cfg = small_config(self.home, sysroot=self.sys, scanner_folders=[folder])
        sc = mc.Scanner(cfg, mode="ws:ai:quick")
        sc.scan()
        it = next(i for i in sc.items if i.category == "ComfyUI models")
        self.assertEqual((it.name, mc.ws_of(it), mc.use_of(it)), ("ComfyUI checkpoints", "ai", "ComfyUI"))
        self.assertGreaterEqual(it.size, 3 * MB)        # measured by Unstuffy, not the scanner
        self.assertEqual(mc.restore_cost(it), "Download again from the model sites")
        self.assertIn("remove", mc.allowed_actions(it))
        self.assertTrue(any("broken.py" in e for e in sc.errors))
        sc = mc.Scanner(cfg, mode="ws:creator:quick")   # another workspace: not run
        sc.scan()
        self.assertFalse(any(i.category == "ComfyUI models" for i in sc.items))


class CommandLineTests(FakeHomeCase):
    def run_cli(self, *args):
        conf = os.path.join(self.tmp, "conf.json")
        if not os.path.exists(conf):
            with open(conf, "w") as fh:
                json.dump({"min_size_mb": SMALL}, fh)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = mc.main(list(args) + ["--home", self.home, "--sysroot", self.sys, "--config", conf,
                                       "--no-docker", "--no-ollama-cli", "--trash-method", "manual"])
        return rc, out.getvalue(), err.getvalue()

    def test_scan_json_matches_the_page(self):
        rc, out, _ = self.run_cli("scan", "--workspace", "ai", "--json")
        self.assertEqual(rc, 0)
        d = json.loads(out)
        self.assertEqual((d["workspace"], d["read_only"]), ("ai", True))
        self.assertTrue(all(i["ws"] == "ai" for i in d["items"]))
        self.assertTrue(any(i["mset"] for i in d["items"]))
        self.assertTrue(d["variants"])

    def test_readable_scan_plan_apply_history_and_undo(self):
        rc, out, _ = self.run_cli("scan", "--workspace", "creator")
        self.assertEqual(rc, 0)
        self.assertIn("Creator workspace · quick · read-only scan · nothing changed", out)
        last = mc.read_json(os.path.join(self.home, ".config", "unstuffy", "last-scan.json"), {})
        wav = next(r for r in last["items"] if r["name"] == "recording.wav")
        rc, out, _ = self.run_cli("analyse", str(wav["id"]))
        self.assertIn("Used by   your file", out)
        rc, out, _ = self.run_cli("remove", str(wav["id"]))
        self.assertIn("Plan p1 · Remove · nothing changed yet", out)
        self.assertIn("Run: unstuffy apply p1", out)
        self.assertTrue(os.path.exists(wav["main"]))
        # apply asks for a typed yes; with no terminal, nothing changes
        rc, out, _ = self.run_cli("apply", "p1")
        self.assertEqual(rc, 1)
        self.assertIn("Nothing changed.", out)
        self.assertTrue(os.path.exists(wav["main"]))
        with unittest.mock.patch.object(sys.stdin, "isatty", return_value=True), \
                unittest.mock.patch("builtins.input", return_value="yes"):
            rc, out, _ = self.run_cli("apply", "p1")
        self.assertEqual(rc, 0, out)
        self.assertIn("Logged as a1; undo with: unstuffy undo a1", out)
        self.assertFalse(os.path.exists(wav["main"]))
        rc, out, _ = self.run_cli("history")
        self.assertIn("Removed 1 item", out)
        rc, out, _ = self.run_cli("undo", "a1")
        self.assertEqual(rc, 0, out)
        self.assertTrue(os.path.exists(wav["main"]))
        rc, out, _ = self.run_cli("undo", "a1")
        self.assertEqual(rc, 1)

    def test_command_line_totals_and_duplicates(self):
        rc, out, _ = self.run_cli("scan", "--workspace", "ai")
        self.assertEqual(rc, 0)
        last = mc.read_json(os.path.join(self.home, ".config", "unstuffy", "last-scan.json"), {})
        found = out.split("Found ", 1)[1].split(",", 1)[0]
        ws_line = next(l for l in out.splitlines() if l.strip().startswith("AI "))
        self.assertIn(found, ws_line)                        # workspace line and Found agree
        line = next(l for l in out.splitlines() if "Identical copies:" in l)
        self.assertNotIn(" 0 B", line)
        self.assertIn("1 set of model files kept in more than one app", line)
        self.assertIn("other files not compared in this scan", line)
        self.assertIn("the Found figure counts it once", out)
        self.assertTrue(last["items"])

    def test_the_page_opens_on_home_without_scanning(self):
        import argparse
        ns = lambda **k: argparse.Namespace(**{"dups": False, "area": None, "workspace": None, "full": False,
                                               "quick": False, "scan": False, "all": False, **k})
        self.assertIsNone(mc.open_mode(ns()))                      # plain 'unstuffy' and 'unstuffy open'
        self.assertEqual(mc.open_mode(ns(workspace="ai")), "ws:ai:quick")
        self.assertEqual(mc.open_mode(ns(workspace="creator", full=True)), "ws:creator:full")
        self.assertEqual(mc.open_mode(ns(scan=True)), "quick")
        self.assertEqual(mc.open_mode(ns(full=True)), "full")
        self.assertEqual(mc.open_mode(ns(dups=True)), "dups-quick")
        cfg = mc.Config(home=self.home)
        app = mc.App(cfg, mc.Deleter(cfg, "manual", True))
        st = app.state()
        self.assertFalse(st["scanning"])
        self.assertIsNone(st["scan_mode"])
        self.assertEqual(st["items"], [])
        self.assertEqual((st["denied"], st["docker"]), ([], None))

    def test_folders_macos_refused_are_named(self):
        d = os.path.join(self.home, "Documents")
        os.makedirs(d, exist_ok=True)
        with unittest.mock.patch("os.listdir", side_effect=PermissionError(1, "Operation not permitted")):
            self.assertIn("Documents", mc.denied_folders(self.home))
        self.assertNotIn("Documents", mc.denied_folders(self.home))

    def _server(self, app):
        import http.client
        from http.server import ThreadingHTTPServer
        port_ref = [0]
        srv = ThreadingHTTPServer(("127.0.0.1", 0), mc.make_handler(app, "k" * 32, port_ref))
        port_ref[0] = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)

        def call(path, body=None):
            c = http.client.HTTPConnection("127.0.0.1", port_ref[0], timeout=10)
            h = {"Host": f"127.0.0.1:{port_ref[0]}", "X-Token": "k" * 32, "Content-Type": "application/json"}
            c.request("POST" if body is not None else "GET", path + "?t=" + "k" * 32,
                      json.dumps(body) if body is not None else None, h)
            r = c.getresponse()
            return r.status, json.loads(r.read() or b"{}")
        return call

    def test_every_request_answers_even_when_something_breaks(self):
        cfg = mc.Config(home=self.home)
        mc.setup_log(cfg)
        app = mc.App(cfg, mc.Deleter(cfg, "manual", True))
        call = self._server(app)
        self.assertEqual(call("/api/ping")[1]["ok"], True)
        with unittest.mock.patch.object(mc.App, "analyse", side_effect=RuntimeError("disk went away")), \
                contextlib.redirect_stderr(io.StringIO()) as err:
            code, body = call("/api/analyse", {"id": 1})
        self.assertEqual(code, 500)
        self.assertIn("Something went wrong inside", body["error"])
        self.assertIn("disk went away", body["error"])
        self.assertIn("unstuffy.log", body["error"])
        self.assertIn("disk went away", err.getvalue())
        for h in mc.LOG.handlers:
            h.flush()
        log = open(os.path.join(self.home, ".config", "unstuffy", "unstuffy.log")).read()
        self.assertIn("RuntimeError: disk went away", log)
        self.assertEqual(call("/api/ping")[0], 200, "the tool keeps running")
        self.assertEqual(call("/api/analyse", {"id": 999})[0], 400)
        self.assertEqual(call("/api/nothing", {})[0], 404)

    def test_the_last_scan_opens_again_after_a_restart(self):
        cfg = mc.Config(home=self.home, docker=False, ollama_cli=False)
        app = mc.App(cfg, mc.Deleter(cfg, "manual", True))
        app.start_scan("ws:ai:quick")
        for _ in range(400):
            if not app.scanning:
                break
            time.sleep(0.05)
        before = app.state()
        again = mc.App(cfg, mc.Deleter(cfg, "manual", True))
        self.assertTrue(again.restore_last())
        after = again.state()
        self.assertEqual(after["scan_mode"], "ws:ai:quick")
        self.assertTrue(after["restored"])
        self.maxDiff = None
        self.assertEqual(json.loads(json.dumps(after["items"])), json.loads(json.dumps(before["items"])))
        self.assertEqual(after["profile"], before["profile"])
        # a scan by another version isn't reopened
        path = os.path.join(self.home, ".config", "unstuffy", "last-scan.json")
        d = mc.read_json(path, {}); d["version"] = "0.0"; mc.write_json(path, d)
        self.assertFalse(mc.App(cfg, mc.Deleter(cfg, "manual", True)).restore_last())

    def test_the_page_key_and_port_are_kept_privately_for_a_reconnect(self):
        cfg = mc.Config(home=self.home)
        mc.write_session(cfg, 50123, "t" * 32)
        self.assertEqual(mc.read_session(cfg)["port"], 50123)
        path = os.path.join(self.home, ".config", "unstuffy", "session.json")
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
        d = mc.read_json(path, {}); d["t"] -= 8 * mc.DAY; mc.write_json(path, d)
        self.assertEqual(mc.read_session(cfg), {})

    def test_merge_plan_from_the_command_line_is_locked_here(self):
        self.run_cli("scan", "--workspace", "ai")
        rc, out, _ = self.run_cli("merge", "m1")
        self.assertEqual(rc, 0)
        self.assertIn("Keep    ~/.ollama/models/blobs/", out)
        self.assertIn("Locked:", out)
        self.assertNotIn("Run: unstuffy apply", out)
        rc, _, err = self.run_cli("merge", "42")
        self.assertEqual(rc, 1)
        self.assertIn("isn't in the last scan", err)


if __name__ == "__main__":
    import unittest.mock  # noqa: F401
    unittest.main()
