"""Tests for unstuffy. Run:  python3 -m unittest discover -s tests -v
Everything runs inside a throwaway fake home folder; nothing on your real disk is touched."""
import csv
import io
import json
import os
import shutil
import stat
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import unstuffy as mc  # noqa: E402
import make_fake_home  # noqa: E402

MB = mc.MB


GB = 1000 * MB
SMALL = {"video": 1, "audio": 1, "image": 1, "image_batch": 1, "archive": 1, "model": 1,
         "leftover": 1, "render": 4, "big_folder": 5, "app_cache": 1}


def small_config(home, extra_roots=(), **kw):
    args = dict(mins=SMALL, docker=False, ollama_cli=False)
    args.update(kw)
    return mc.Config(home, extra_roots, **args)


class FakeHomeCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="maccleanup-")
        self.home = os.path.join(self.tmp, "Users", "tester")
        self.sys = os.path.join(self.tmp, "sysroot")
        os.makedirs(self.home)
        make_fake_home.build(self.home)
        make_fake_home.build_sysroot(self.sys)
        self._env = {k: os.environ.pop(k) for k in
                     ("OLLAMA_MODELS", "HF_HOME", "HF_HUB_CACHE", "XDG_CACHE_HOME",
                      "XDG_DATA_HOME", "CARGO_HOME", "RUSTUP_HOME") if k in os.environ}

    def tearDown(self):
        os.environ.update(self._env)
        for d, dirs, files in os.walk(self.tmp):
            for x in dirs + files:
                try:
                    os.chmod(os.path.join(d, x), 0o700, follow_symlinks=False)
                except (OSError, NotImplementedError):
                    pass
        shutil.rmtree(self.tmp, ignore_errors=True)

    def scan(self, mode="full", **kw):
        kw.setdefault("sysroot", self.sys)
        cfg = small_config(self.home, **kw)
        self.scanner = mc.Scanner(cfg, mode=mode)
        return cfg, self.scanner.scan()

    def H(self, *p):
        return os.path.join(self.home, *p)


class ScanTests(FakeHomeCase):
    def test_finds_every_kind(self):
        _, items = self.scan()
        names = {i.name for i in items}
        cats = {i.category for i in items}
        for expected in ["llama3.2:3b", "qwen3:8b", "mlx-community/Llama-3.2-1B-4bit",
                         "openai/whisper-large-v3", "lmstudio-community/Qwen3-8B-GGUF",
                         "Whisper model base.pt", "pip cache", "uv cache", "npm cache",
                         "Go module cache", "DerivedData MyApp",
                         "Docker Desktop disk image (Docker.raw)", "pyenv Python 3.12.4",
                         "Node v20.17.0 (nvm)", "conda env whisper (miniforge3)",
                         "Rust stable-aarch64-apple-darwin", "Maven repository",
                         "VS Code workspace storage", "Cursor cached data", "VS Code extensions",
                         "App cache: com.example.videoapp", "Logs: app.log", "Simulator devices (1)",
                         "Trash (1 file)", "iPhone or iPad backup 00008110", ".git in webapp",
                         ".weirdtool (other files)", "Colima virtual machines",
                         "screen-recording.mov", "poster.jpg",
                         "node_modules in webapp", ".venv in webapp", "build in webapp",
                         "target in rusty", "out in demo-app", "interview-part1.mp3",
                         "interview-part1 copy.mp3", "recording.wav", "design-assets.zip",
                         "Ollama-darwin.dmg", "25 png images in thumbnails",
                         "en_US-ryan-medium.onnx", "ggml-base.en.bin", "Model folder mlx_model"]:
            self.assertIn(expected, names)
        self.assertEqual(len(cats), len(mc.CATEGORIES), set(mc.CATEGORIES) - cats)
        by = {i.name: i for i in items}
        self.assertEqual(by["recording.wav"].category, "Audio")
        self.assertEqual(by["screen-recording.mov"].category, "Videos")
        self.assertEqual(by["poster.jpg"].category, "Images")
        for info in ("iPhone or iPad backup 00008110", ".git in webapp", "Trash (1 file)",
                     ".weirdtool (other files)", "Simulator devices (1)"):
            self.assertFalse(by[info].deletable, info)

    def test_never_lists_ignored_things(self):
        _, items = self.scan()
        paths = [p for i in items for p in i.paths]
        joined = "\n".join(paths)
        self.assertNotIn("SomeApp", joined)            # ~/Library, not a known cache
        self.assertNotIn("Some.app", joined)           # app bundles are not entered
        self.assertNotIn("link-to-outside", joined)    # symlinks are not followed
        self.assertNotIn("outside-home-big", joined)
        self.assertNotIn(os.path.join(".git", "objects", "pack.mp4"), joined)
        self.assertNotIn("my-own-notes", joined)       # 'build' without a project file
        self.assertNotIn("small.mp3", joined)          # below the size threshold
        self.assertNotIn(os.path.join("node_modules", "big.mp4"),
                         "\n".join(i.main for i in items if i.category == "Videos"))
        self.assertFalse(any(i.main.startswith(self.H("miniforge3", "bin")) for i in items))
        self.assertFalse(any("tiny" in i.main for i in items))  # small node_modules hidden

    def test_ollama_sizes_and_orphans(self):
        _, items = self.scan()
        by = {i.name: i for i in items}
        llama = by["llama3.2:3b"]
        # frees only its own 3 MB layer + config, not the 2 MB layer shared with qwen3
        self.assertGreaterEqual(llama.size, 3 * MB)
        self.assertLess(llama.size, 4 * MB)
        self.assertTrue(any("shares" in n for n in llama.notes))
        self.assertEqual(llama.method, "ollama")
        orphan = [i for i in items if i.name.startswith("Unused Ollama files")]
        self.assertEqual(len(orphan), 1)
        self.assertEqual(len(orphan[0].paths), 1)

    def test_hf_counts_blobs_once_and_flags_mlx(self):
        _, items = self.scan()
        it = next(i for i in items if i.name == "mlx-community/Llama-3.2-1B-4bit")
        self.assertLess(it.size, 4 * MB)  # symlinked snapshot not counted twice
        self.assertIn("MLX model", it.notes)

    def test_docker_raw_is_info_only_and_uses_real_disk_size(self):
        _, items = self.scan()
        it = next(i for i in items if i.name.startswith("Docker Desktop disk image"))
        self.assertFalse(it.deletable)
        self.assertLess(it.size, 50 * MB)  # sparse 1 GB file, ~1 MB really used

    def test_duplicates(self):
        _, items = self.scan()
        a = next(i for i in items if i.name == "interview-part1.mp3")
        b = next(i for i in items if i.name == "interview-part1 copy.mp3")
        c = next(i for i in items if i.name == "same-size-different.mp3")
        self.assertIsNotNone(a.dup_group)
        self.assertEqual(a.dup_group, b.dup_group)
        self.assertIsNone(c.dup_group)

    def test_piper_and_types(self):
        _, items = self.scan()
        by = {i.name: i for i in items}
        self.assertIn("Piper voice model", by["en_US-ryan-medium.onnx"].notes)
        self.assertEqual(by["interview-part1.mp3"].type_label(), "mp3")
        self.assertEqual(by["25 png images in thumbnails"].type_label(), "png")
        self.assertEqual(by["node_modules in webapp"].type_label(), "folder")
        self.assertEqual(by["llama3.2:3b"].type_label(), "ollama model")

    def test_env_overrides(self):
        moved = self.H("ext", "ollama")
        shutil.move(self.H(".ollama", "models"), moved)
        os.environ["OLLAMA_MODELS"] = moved
        try:
            _, items = self.scan()
        finally:
            del os.environ["OLLAMA_MODELS"]
        self.assertIn("qwen3:8b", {i.name for i in items})

    def test_config_exclude_scan_folders_extra_caches(self):
        extra = os.path.join(self.tmp, "Volumes", "External", "Renders")
        make_fake_home.blob(os.path.join(extra, "final.mov"), 2 * MB)
        make_fake_home.blob(self.H("ComfyUI", "models", "sd.safetensors"), 2 * MB)
        cfg = small_config(self.home, extra_roots=[extra],
                           exclude=["~/Downloads"],
                           extra_caches=[{"name": "ComfyUI models", "path": "~/ComfyUI/models",
                                          "category": "Other AI models & caches"}])
        items = mc.Scanner(cfg).scan()
        names = {i.name for i in items}
        self.assertIn("final.mov", names)
        self.assertIn("ComfyUI models", names)
        self.assertFalse(any(i.main.startswith(self.H("Downloads")) for i in items))
        self.assertNotIn("recording.wav", names)

    def test_default_folders_off(self):
        _, items = self.scan(default_folders=False)
        self.assertFalse(any(i.category == "Large audio & video" for i in items))
        self.assertIn("pip cache", {i.name for i in items})

    def test_quick_scan_skips_folders(self):
        _, items = self.scan(mode="quick")
        cats = {i.category for i in items}
        self.assertIn("Ollama models", cats)
        self.assertIn("Language versions", cats)
        for c in ("Videos", "Audio", "Images", "Project leftovers", "Archives & installers"):
            self.assertNotIn(c, cats)
        ids = {x["id"] for x in self.scanner.insights}
        self.assertIn("same-model", ids)
        self.assertNotIn("layout", ids)

    def test_area_scans(self):
        expect = {
            "models": {"Ollama models", "LM Studio models", "Other AI models & caches"},
            "mlx": {"Hugging Face / MLX models"},
            "docker": {"Docker & containers"},
            "xcode": {"Xcode & simulators"},
            "caches": {"Package caches", "Editors & app caches"},
            "python": {"Language versions"},
            "conda": {"Language versions", "Package caches"},
            "node": {"Language versions", "Package caches"},
            "projects": {"Project leftovers"},
            "videos": {"Videos", "Rendered output folders"},
            "audio": {"Audio"},
            "images": {"Images"},
        }
        self.assertEqual(set(expect), set(mc.AREAS))
        for area, cats in expect.items():
            _, items = self.scan(mode=f"area:{area}")
            got = {i.category for i in items}
            self.assertTrue(items, area)
            self.assertLessEqual(got, cats, area)
        _, items = self.scan(mode="area:python")
        self.assertTrue(all("Python" in i.name for i in items))
        _, items = self.scan(mode="area:conda")
        self.assertEqual({i.name for i in items}, {"conda env whisper (miniforge3)", "conda packages (miniforge3)"})
        _, items = self.scan(mode="area:node")
        self.assertIn("npm cache", {i.name for i in items})
        self.assertNotIn("pip cache", {i.name for i in items})
        _, items = self.scan(mode="area:audio")
        self.assertEqual(sum(1 for i in items if i.dup_group), 2)
        with self.assertRaises(ValueError):
            mc.Scanner(small_config(self.home), mode="area:nope")

    def fake_tool(self, name, script):
        bindir = os.path.join(self.tmp, "bin-" + name)
        os.makedirs(bindir, exist_ok=True)
        p = os.path.join(bindir, name)
        with open(p, "w") as f:
            f.write("#!/bin/sh\n" + script + "\n")
        os.chmod(p, 0o755)
        return bindir

    def scan_with_path(self, bindir, **kw):
        old = os.environ["PATH"]
        os.environ["PATH"] = bindir + os.pathsep + old
        try:
            with mock.patch.object(mc, "GB", 1):  # the fake Docker.raw counts as big
                return self.scan(**kw)
        finally:
            os.environ["PATH"] = old

    def test_docker_not_running_is_explained(self):
        b = self.fake_tool("docker", 'echo "Cannot connect to the Docker daemon at unix:///x. '
                                     'Is the docker daemon running?" >&2; exit 1')
        _, items = self.scan_with_path(b, mode="area:docker", docker=True)
        row = next(i for i in items if i.name == "Docker images: not listed")
        self.assertFalse(row.deletable)
        self.assertIn("Docker isn't running", row.notes[0])
        self.assertIn("docker rmi IMAGE_ID", row.notes[1])
        ins = {x["id"]: x for x in self.scanner.insights}
        self.assertIn("docker system prune -a", ins["docker"]["commands"])
        self.assertIn("Docker isn't running", " ".join(ins["docker"]["lines"]))

    def test_docker_images_listed_when_running(self):
        b = self.fake_tool("docker", 'case "$1" in image) echo \'{"ID":"abc123","Repository":"ubuntu",'
                                     '"Tag":"latest","Size":"78.1MB","CreatedSince":"2 weeks ago"}\';; '
                                     'rmi) echo "Deleted: $2";; esac')
        cfg, items = self.scan_with_path(b, mode="area:docker", docker=True)
        img = next(i for i in items if i.kind == "docker")
        self.assertEqual((img.name, img.size), ("ubuntu:latest", 78100000))
        self.assertFalse(any(i.name.startswith("Docker images:") for i in items))
        old = os.environ["PATH"]
        os.environ["PATH"] = b + os.pathsep + old
        try:
            r = mc.Deleter(cfg, "manual", False).delete([img], "trash")[0]
        finally:
            os.environ["PATH"] = old
        self.assertTrue(r["ok"], r)
        self.assertIn("docker rmi", r["how"])

    def test_insights(self):
        _, items = self.scan()
        ins = {x["id"]: x for x in self.scanner.insights}
        for k in ("same-model", "same-file", "pythons", "nodes", "containers", "model-apps",
                  "stale-projects", "caches", "media-spread", "downloads", "duplicates",
                  "report-only", "layout"):
            self.assertIn(k, ins)
        same = " ".join(ins["same-model"]["lines"])
        self.assertIn("Llama 3.2 3B", same)
        self.assertIn("Qwen 3 8B", same)
        sf = " ".join(ins["same-file"]["lines"])
        self.assertIn("Llama-3.2-3B-Instruct-Q4_K_M.gguf", sf)
        self.assertNotIn("Qwen3-8B-Q4_K_M.gguf", sf)
        self.assertIn("python.org installers: 3.11", ins["pythons"]["lines"])
        self.assertIn("Homebrew: python@3.12", ins["pythons"]["lines"])
        self.assertIn("Docker Desktop", ins["containers"]["title"])
        self.assertIn("rusty", ins["stale-projects"]["lines"][0])
        self.assertNotIn("webapp", " ".join(ins["stale-projects"]["lines"]))
        self.assertIn("pip cache purge", ins["caches"]["commands"])
        by = {i.id: i for i in items}
        for x in ins.values():
            for i in x["item_ids"]:
                self.assertIn(i, by)
        # the interview copy, the second identical starter-pack zip, the spec backup, and the
        # identical same-folder copies of invoice and notes
        self.assertEqual(len(ins["duplicates"]["item_ids"]), 5)

    def test_model_key(self):
        k = mc.model_key
        self.assertEqual(k("llama3.2:3b"), ("llama3.2", "3b"))
        self.assertEqual(k("mlx-community/Llama-3.2-3B-Instruct-4bit"), ("llama3.2", "3b"))
        self.assertEqual(k("lmstudio-community/Qwen3-30B-A3B-GGUF"), ("qwen3", "30b"))
        self.assertEqual(k("qwen3:30b"), ("qwen3", "30b"))
        self.assertEqual(k("gemma-3-27b-it-GGUF"), ("gemma3", "27b"))
        self.assertIsNone(k("nomic-embed-text:latest"))

    def test_csv_export(self):
        _, items = self.scan()
        rows = list(csv.DictReader(io.StringIO(mc.inventory_csv(items))))
        self.assertEqual(len(rows), len(items))
        self.assertIn("size_bytes", rows[0])


class CopiesTests(FakeHomeCase):
    def test_name_patterns(self):
        g = lambda names: {k[0] + k[1]: [m[0] for m in v]
                           for k, v in mc.group_copies([(n, False) for n in names]).items()}
        self.assertEqual(g(["pack.zip", "pack (1).zip", "pack (2).zip", "pack(3).zip"]),
                         {"pack.zip": ["pack.zip", "pack (1).zip", "pack (2).zip", "pack(3).zip"]})
        self.assertEqual(g(["a (1).zip", "a (2).zip"]), {"a.zip": ["a (1).zip", "a (2).zip"]})
        self.assertEqual({k: sorted(v) for k, v in g(["n.txt", "n copy.txt", "n copy 2.txt", "n 2.txt"]).items()},
                         {"n.txt": sorted(["n.txt", "n copy.txt", "n 2.txt", "n copy 2.txt"])})
        self.assertEqual(g(["x.tar.gz", "x (1).tar.gz"]), {"x.tar.gz": ["x.tar.gz", "x (1).tar.gz"]})
        self.assertEqual(g(["pack.zip", "pack (1) (1).zip"]), {"pack.zip": ["pack.zip", "pack (1) (1).zip"]})
        self.assertEqual(g(["img.png", "img-1.png"]), {"img.png": ["img.png", "img-1.png"]})
        # ordinary names that only look numbered: no group
        self.assertEqual(g(["Chapter 1.pdf", "Chapter 2.pdf"]), {})
        self.assertEqual(g(["report.pdf", "report 2026.pdf"]), {})
        self.assertEqual(g(["img-1.png", "img-2.png"]), {})
        self.assertEqual(g(["pack (1).zip"]), {})
        self.assertEqual(g(["pack.zip", "pack (1).tar"]), {})       # different extension
        # a folder and a file of the same name are kept apart
        self.assertEqual(mc.group_copies([("pack", True), ("pack (1).zip", False)]), {})
        self.assertEqual(list(mc.group_copies([("pack", True), ("pack 2", True)])), [("pack", "", True)])

    def sets(self, items):
        out = {}
        for i in items:
            if i.category == mc.COPIES:
                cs = i.extra["copyset"]
                out.setdefault((cs["label"], cs["is_dir"]), []).append(i)
        return out

    def test_scan_finds_sets_and_compares_contents(self):
        cfg, items = self.scan()
        sets = self.sets(items)
        self.assertEqual(set(sets), {("starter-pack.zip", False), ("starter-pack", True),
                                     ("notes.txt", False), ("invoice.pdf", False)})
        z = sorted(sets[("starter-pack.zip", False)], key=lambda i: i.extra["copyset"]["order"])
        self.assertEqual([i.name for i in z], ["starter-pack.zip", "starter-pack (1).zip", "starter-pack (2).zip"])
        self.assertEqual(z[0].extra["copyset"]["status"], "mixed")
        self.assertEqual([i.extra["copyset"]["same"] for i in z], [True, True, False])
        self.assertIn("original", z[0].notes)
        self.assertTrue(z[2].notes[0].startswith("different contents"))
        f = sorted(sets[("starter-pack", True)], key=lambda i: i.extra["copyset"]["order"])
        self.assertEqual([i.name for i in f], ["starter-pack", "starter-pack 2", "starter-pack 3"])
        self.assertEqual([i.extra["copyset"]["same"] for i in f], [True, True, False])
        self.assertTrue(all(i.kind == "dir" for i in f))
        n = sets[("notes.txt", False)]
        self.assertEqual(n[0].extra["copyset"]["status"], "identical")
        self.assertTrue(all(i.size > 0 for i in n))  # tiny files are not hidden by size limits
        inv = sets[("invoice.pdf", False)]
        self.assertFalse(inv[0].extra["copyset"]["has_original"])
        self.assertEqual(inv[0].extra["copyset"]["status"], "identical")
        # nothing about the copies changes what else is listed; the zip is also an archive
        arch = [i for i in items if i.category == "Archives & installers" and "starter-pack" in i.name]
        self.assertEqual(len(arch), 3)
        # copies never pair with their own listing in another group as "duplicates"
        self.assertTrue(all(i.dup_group is None for i in items if i.category == mc.COPIES))
        self.assertEqual({i.dup_group for i in arch if i.dup_group} and len({i.dup_group for i in arch if i.dup_group}), 1)
        j = [i.to_json() for i in items if i.category == mc.COPIES]
        self.assertTrue(all(x["copyset"]["id"] for x in j))
        ins = next(x for x in self.scanner.insights if x["id"] == "copies")
        picked = {i.name for i in items if i.id in ins["item_ids"]}
        self.assertEqual(picked, {"notes copy.txt", "invoice (2).pdf"})  # identical sets only

    def test_quick_scan_skips_and_duplicate_scan_finds_copies(self):
        _, items = self.scan(mode="quick")
        self.assertFalse(any(i.category == mc.COPIES for i in items))
        _, items = self.scan(mode="dups-quick")
        self.assertTrue(items)
        self.assertLessEqual({i.category for i in items}, mc.DUP_SCAN_CATS)
        self.assertEqual(len(self.sets(items)), 4)

    def test_same_path_selected_twice_is_handled_once(self):
        cfg, items = self.scan()
        p = self.H("Documents", "packs", "starter-pack (1).zip")
        both = [i for i in items if i.main == p]
        self.assertEqual({i.category for i in both}, {mc.COPIES, "Archives & installers"})
        d = mc.Deleter(cfg, trash_method="manual")
        res = d.delete(both, "trash")
        self.assertTrue(all(r["ok"] for r in res), res)
        self.assertIn("same file or folder as another selected item", [r["how"] for r in res])
        self.assertFalse(os.path.exists(p))
        self.assertEqual([n for n in os.listdir(self.H(".Trash")) if n.startswith("starter")],
                         ["starter-pack (1).zip"])
        # the same for a move
        q = self.H("Documents", "packs", "starter-pack (2).zip")
        both = [i for i in items if i.main == q]
        res = d.move(both, self.H("Archive"))
        self.assertTrue(all(r["ok"] for r in res), res)
        self.assertEqual(os.listdir(self.H("Archive")), ["starter-pack (2).zip"])

    def test_keep_one_folder_copy(self):
        cfg, items = self.scan()
        f = sorted([i for i in items if i.category == mc.COPIES and i.kind == "dir"],
                   key=lambda i: i.extra["copyset"]["order"])
        res = mc.Deleter(cfg, trash_method="manual").delete(f[1:], "trash")
        self.assertTrue(all(r["ok"] for r in res), res)
        self.assertTrue(os.path.isdir(f[0].main))
        self.assertFalse(os.path.exists(f[1].main) or os.path.exists(f[2].main))


class DuplicateScanTests(FakeHomeCase):
    def dup_sets(self, items):
        sets = {}
        for i in items:
            if i.dup_group:
                sets.setdefault(i.dup_group, set()).add(os.path.relpath(i.main, self.home))
        return sorted(sorted(v) for v in sets.values())

    def test_three_states(self):
        self.scan(mode="quick")
        self.assertEqual(self.scanner.dup_status, "not_checked")
        self.assertTrue(any(x["id"] == "dups-not-checked" for x in self.scanner.insights))
        self.scan(mode="full")
        self.assertEqual(self.scanner.dup_status, "done")
        self.scan(mode="area:audio")
        self.assertEqual((self.scanner.dup_status, self.scanner.dup_scope), ("done", "audio"))
        self.scan(mode="area:python")
        self.assertEqual(self.scanner.dup_status, "not_checked")

    def test_duplicate_scan_on_its_own(self):
        _, items = self.scan(mode="dups")
        self.assertEqual(self.scanner.dup_status, "done")
        self.assertTrue(items)
        self.assertTrue(all(i.dup_group or i.category == mc.COPIES for i in items))
        sets = self.dup_sets(items)
        self.assertIn(["Desktop/spec-backup.pdf", "Documents/papers/spec.pdf"], sets)  # or the hard link
        flat = [p for g in sets for p in g]
        self.assertNotIn("Documents/papers/data-a.bin", flat)      # same size, differ inside
        self.assertFalse({"Documents/papers/spec.pdf", "Documents/papers/spec-hardlink.pdf"} <= set(flat))
        self.assertIn(["Desktop/interview-part1 copy.mp3", "Downloads/interview-part1.mp3"], sets)
        spec = next(i for i in items if i.main.endswith("spec-backup.pdf"))
        self.assertEqual(spec.category, mc.DUPS)
        # the near-twins match on the samples, so only the full read tells them apart
        a, b = self.H("Documents", "papers", "data-a.bin"), self.H("Documents", "papers", "data-b.bin")
        self.assertEqual(mc.sample_hash(a, 2 * MB), mc.sample_hash(b, 2 * MB))
        self.assertNotEqual(mc.full_hash(a), mc.full_hash(b))
        # quick scan finds the same sets in full scan
        _, full = self.scan(mode="full")
        self.assertEqual(self.dup_sets(full), sets)

    def test_quick_duplicate_scan_looks_in_the_usual_folders(self):
        data = os.urandom(2 * MB)
        for p in (("Downloads", "dataset.csv"), ("Projects", "a", "dataset.csv"), ("Projects", "b", "dataset.csv")):
            os.makedirs(self.H(*p[:-1]), exist_ok=True)
            with open(self.H(*p), "wb") as f:
                f.write(data)
        _, items = self.scan(mode="dups-quick")
        self.assertEqual(self.scanner.dup_scope, "your usual folders")
        quick = [p for g in self.dup_sets(items) for p in g]
        self.assertNotIn("Projects/a/dataset.csv", quick)
        _, items = self.scan(mode="dups-full")
        full = [p for g in self.dup_sets(items) for p in g]
        self.assertIn("Projects/a/dataset.csv", full)
        self.assertIn("Downloads/dataset.csv", full)

    def test_hashes_are_reused_on_the_next_scan(self):
        cache = {}
        cfg = small_config(self.home, sysroot=self.sys)
        sc = mc.Scanner(cfg, mode="dups", hash_cache=cache)
        sc.scan()
        self.assertGreater(sc.stats["bytes_read"], 0)
        sc2 = mc.Scanner(cfg, mode="dups", hash_cache=cache)
        sc2.scan()
        self.assertEqual(sc2.stats["bytes_read"], 0)
        self.assertEqual(self.dup_sets(sc.items), self.dup_sets(sc2.items))
        # a changed file is read again
        with open(self.H("Desktop", "spec-backup.pdf"), "ab") as f:
            f.write(b"x")
        sc3 = mc.Scanner(cfg, mode="dups", hash_cache=cache)
        sc3.scan()
        self.assertNotIn(["Desktop/spec-backup.pdf", "Documents/papers/spec.pdf"], self.dup_sets(sc3.items))

    def test_stop_while_reading_a_large_file_keeps_confirmed_sets(self):
        big = os.urandom(40 * MB)
        for n in ("a", "b"):
            with open(self.H("Movies", f"big-{n}.mov"), "wb") as f:
                f.write(big)
        cfg = small_config(self.home, sysroot=self.sys)
        sc = mc.Scanner(cfg, mode="dups")
        real = mc.note_read
        seen = {"n": 0}

        def stop_after(n):   # stop while the second 40 MB file is being read
            real(n)
            seen["n"] += n
            if seen["n"] > 60 * MB:
                sc.stop_event.set()
        with mock.patch.object(mc, "note_read", stop_after):
            t = time.time()
            items = sc.scan()
        self.assertTrue(sc.stopped)
        self.assertEqual(sc.dup_status, "partial")
        self.assertLess(seen["n"], 90 * MB, "stopped within a block, not after the file")
        self.assertFalse(any("big-" in i.main for i in items if i.dup_group))  # not confirmed: not listed
        self.assertTrue(any(i.category == mc.COPIES for i in items))         # found before: kept
        self.assertTrue(any(x["id"] == "dups-partial" for x in sc.insights) or
                        any("stopped" in x["title"] for x in sc.insights))
        self.assertLess(time.time() - t, 30)

    def test_stop_before_the_walk_checks_nothing(self):
        cfg = small_config(self.home, sysroot=self.sys)
        sc = mc.Scanner(cfg, mode="full")
        sc.stop_event.set()
        self.assertEqual(sc.scan(), [])
        self.assertTrue(sc.stopped)
        self.assertEqual(sc.dup_status, "not_checked")


class ProfileAndHistoryTests(FakeHomeCase):
    def test_profile_counts_each_piece_once_and_picks_what_to_free(self):
        _, items = self.scan()
        pr = self.scanner.profile
        self.assertEqual(set(pr["by_kind"]), {"models", "media", "dev", "other"})
        self.assertEqual(pr["total"], sum(pr["by_kind"].values()))
        self.assertEqual(pr["total"], sum(i.size for i in mc.counted(items)))
        # counted once: the zip is listed under Archives, Duplicates and repeated downloads
        paths = [i.main for i in mc.counted(items)]
        self.assertEqual(len(paths), len(set(paths)))
        self.assertIn(pr["lean"], ("models", "media", "both", "dev"))
        self.assertTrue(1 <= len(pr["free_first"]) <= 3)
        by = {i.id: i for i in items}
        for x in pr["free_first"]:
            self.assertGreater(x["size"], 0)
            self.assertTrue(all(by[i].deletable for i in x["item_ids"]))
        sizes = [x["size"] for x in pr["free_first"]]
        self.assertEqual(sizes, sorted(sizes, reverse=True))
        self.assertGreater(pr["untouched"], 0)  # the stale project

    def test_lean(self):
        cfg = small_config(self.home, sysroot=self.sys)
        sc = mc.Scanner(cfg, mode="quick")
        sc.items = [mc.Item("Ollama models", "a", ["/x/a"], 9 * GB, kind="ollama"),
                    mc.Item("Videos", "b.mp4", ["/x/b.mp4"], 1 * GB, kind="file")]
        self.assertEqual(mc.build_profile(sc)["lean"], "models")
        sc.items[1].size = 20 * GB
        self.assertEqual(mc.build_profile(sc)["lean"], "media")
        sc.items[1].size = 8 * GB
        self.assertEqual(mc.build_profile(sc)["lean"], "both")

    def test_history_kept_locally_and_cleared(self):
        cfg = small_config(self.home, sysroot=self.sys)
        app = mc.App(cfg, mc.Deleter(cfg, "manual", True))
        for mode in ("full", "full", "area:audio", "ws:ai:quick"):
            app.start_scan(mode)
            for _ in range(400):
                if not app.scanning:
                    break
                time.sleep(0.05)
        h = mc.read_history(cfg)
        # one-area scans aren't kept; workspace scans are, for the Home page's last totals
        self.assertEqual([e["mode"] for e in h], ["full", "full", "ws:ai:quick"])
        self.assertEqual(set(h[0]), {"t", "kind", "mode", "total", "by_kind", "untouched", "ws"})
        self.assertEqual(set(h[0]["ws"]), set(mc.WS_KEYS))
        self.assertEqual(h[2]["ws"]["ai"], h[2]["total"])
        raw = open(cfg.history_path()).read()
        self.assertNotIn(self.home, raw)  # totals only: no paths or names
        self.assertNotIn("interview", raw)
        # removing for real records the space freed
        app.start_scan("full")
        while app.scanning:
            time.sleep(0.05)
        wav = next(i for i in app.items if i.name == "recording.wav")
        plan = app.plan("remove", [wav.id], app.scan_id)
        app.apply(plan["id"])
        freed = [e for e in mc.read_history(cfg) if e["kind"] == "freed"]
        self.assertEqual(freed[-1]["bytes"], wav.size)
        self.assertTrue(mc.clear_history(cfg))
        self.assertFalse(os.path.exists(cfg.history_path()))
        self.assertEqual(mc.read_history(cfg), [])

    def test_history_can_be_switched_off(self):
        cfg = small_config(self.home, sysroot=self.sys, history=False)
        app = mc.App(cfg, mc.Deleter(cfg, "manual", True))
        app.start_scan("quick")
        while app.scanning:
            time.sleep(0.05)
        self.assertFalse(os.path.exists(cfg.history_path()))
        self.assertFalse(app.state()["history_on"])

    def test_settings_history_and_log_carry_over_from_the_old_name(self):
        old = self.H(".config", "mac-cleanup")
        os.makedirs(old)
        for fn, text in (("config.json", '{"keep_history": true}'), ("history.json", '[{"t": 1, "kind": "freed", "bytes": 5}]')):
            with open(os.path.join(old, fn), "w") as f:
                f.write(text)
        with open(self.H("mac-cleanup-log.csv"), "w") as f:
            f.write("time,mode\n")
        done = mc.carry_over_old_files(self.home)
        self.assertEqual(sorted(done), ["config.json", "history.json", "unstuffy-log.csv"])
        self.assertEqual(mc.read_history(small_config(self.home))[0]["bytes"], 5)
        self.assertTrue(os.path.exists(os.path.join(old, "config.json")), "old files are left in place")
        # once only: newer files under the new name are never overwritten
        with open(self.H(".config", "unstuffy", "history.json"), "w") as f:
            f.write("[]")
        self.assertEqual(mc.carry_over_old_files(self.home), [])
        self.assertEqual(mc.read_history(small_config(self.home)), [])

    def test_name_lives_in_one_place(self):
        self.assertEqual((mc.APP_NAME, mc.APP_TAGLINE), ("Unstuffy", "Let your Mac breathe."))
        self.assertNotIn("Unstuffy", mc.PAGE)
        self.assertIn("{{APP_NAME}}", mc.PAGE)
        self.assertEqual(mc.App(small_config(self.home), mc.Deleter(small_config(self.home))).state()["app_name"], mc.APP_NAME)


class DeleteTests(FakeHomeCase):
    def deleter(self, cfg, dry=False):
        return mc.Deleter(cfg, trash_method="manual", dry_run=dry)

    def test_move_to_trash_and_name_clash(self):
        cfg, items = self.scan()
        it = next(i for i in items if i.name == "recording.wav")
        res = self.deleter(cfg).delete([it], "trash")[0]
        self.assertTrue(res["ok"], res)
        self.assertFalse(os.path.exists(it.main))
        self.assertTrue(os.path.exists(self.H(".Trash", "recording.wav")))
        # a second file with the same name gets a new name in the Trash
        make_fake_home.blob(self.H("Downloads", "recording.wav"), 2 * MB)
        cfg, items = self.scan()
        it = next(i for i in items if i.name == "recording.wav")
        self.assertTrue(self.deleter(cfg).delete([it], "trash")[0]["ok"])
        self.assertEqual(len([n for n in os.listdir(self.H(".Trash")) if n.startswith("recording")]), 2)

    def test_dry_run_deletes_nothing(self):
        cfg, items = self.scan()
        sel = [i for i in items if i.deletable]
        res = self.deleter(cfg, dry=True).delete(sel, "permanent")
        self.assertTrue(all(r["ok"] for r in res))
        for i in sel:
            for p in i.paths:
                self.assertTrue(os.path.lexists(p), p)
        self.assertEqual(os.listdir(self.H(".Trash")), ["old-render.mp4"])

    def test_protected_outside_and_library_refused(self):
        cfg, _ = self.scan()
        d = self.deleter(cfg)
        bad = [
            mc.Item("Project leftovers", "home", [self.home], 1),
            mc.Item("Project leftovers", "Documents", [self.H("Documents")], 1),
            mc.Item("Project leftovers", "outside", [os.path.join(self.tmp, "Users", "outside-home-big.mp4")], 1),
            mc.Item("Large audio & video", "lib", [self.H("Library", "Application Support", "SomeApp", "intro.mp4")], 1),
        ]
        for n, it in enumerate(bad):
            it.id = n
        res = d.delete(bad, "permanent")
        self.assertTrue(all(not r["ok"] for r in res), res)
        self.assertTrue(os.path.exists(self.H("Documents")))
        self.assertTrue(os.path.exists(self.H("Library", "Application Support", "SomeApp", "intro.mp4")))

    def test_permanent_delete_read_only_go_cache(self):
        cfg, items = self.scan()
        it = next(i for i in items if i.name == "Go module cache")
        res = self.deleter(cfg).delete([it], "permanent")[0]
        self.assertTrue(res["ok"], res)
        self.assertFalse(os.path.exists(it.main))

    def test_parent_and_child_selected(self):
        cfg, items = self.scan()
        parent = mc.Item("Project leftovers", "webapp", [self.H("Documents", "GitHub", "webapp")], 1)
        parent.id = 999
        child = next(i for i in items if i.name == "node_modules in webapp")
        res = {r["id"]: r for r in self.deleter(cfg).delete([child, parent], "trash")}
        self.assertTrue(res[999]["ok"])
        self.assertIn("parent", res[child.id]["how"])

    def test_image_batch_removes_only_images(self):
        cfg, items = self.scan()
        it = next(i for i in items if i.name == "25 png images in thumbnails")
        self.assertTrue(self.deleter(cfg).delete([it], "trash")[0]["ok"])
        left = os.listdir(self.H("Desktop", "thumbnails"))
        self.assertEqual(left, ["keep-me.txt"])

    def test_ollama_without_cli_keeps_shared_layer(self):
        cfg, items = self.scan()
        llama = next(i for i in items if i.name == "llama3.2:3b")
        res = self.deleter(cfg).delete([llama], "trash")[0]
        self.assertTrue(res["ok"], res)
        cfg, items = self.scan()
        names = {i.name for i in items}
        self.assertNotIn("llama3.2:3b", names)
        qwen = next(i for i in items if i.name == "qwen3:8b")
        self.assertGreaterEqual(qwen.size, 6 * MB)  # shared layer still there and now its own
        self.assertTrue(os.path.exists(self.H(".ollama", "models", "blobs", "sha256-" + "a" * 64)))

    def test_ollama_uses_cli_when_present(self):
        bindir = os.path.join(self.tmp, "bin")
        os.makedirs(bindir)
        log = os.path.join(self.tmp, "ollama.log")
        fake = os.path.join(bindir, "ollama")
        with open(fake, "w") as f:
            f.write(f'#!/bin/sh\necho "$@" >> "{log}"\n')
        os.chmod(fake, 0o755)
        old = os.environ["PATH"]
        os.environ["PATH"] = bindir + os.pathsep + old
        try:
            cfg, items = self.scan(ollama_cli=True)
            qwen = next(i for i in items if i.name == "qwen3:8b")
            res = self.deleter(cfg).delete([qwen], "trash")[0]
        finally:
            os.environ["PATH"] = old
        self.assertTrue(res["ok"], res)
        self.assertEqual(open(log).read().strip(), "rm qwen3:8b")

    def test_move_files_groups_and_folders(self):
        cfg, items = self.scan()
        by = {i.name: i for i in items}
        sel = [by["interview-part1.mp3"], by["25 png images in thumbnails"], by["out in demo-app"]]
        dest = "~/Media/demo"
        res = self.deleter(cfg, dry=True).move(sel, dest)
        self.assertTrue(all(r["ok"] and r["how"].startswith("dry run") for r in res), res)
        self.assertFalse(os.path.exists(self.H("Media")))
        res = self.deleter(cfg).move(sel, dest)
        self.assertTrue(all(r["ok"] for r in res), res)
        self.assertTrue(os.path.isfile(self.H("Media", "demo", "interview-part1.mp3")))
        self.assertEqual(len(os.listdir(self.H("Media", "demo", "thumbnails"))), 25)
        self.assertEqual(os.listdir(self.H("Desktop", "thumbnails")), ["keep-me.txt"])
        self.assertTrue(os.path.isfile(self.H("Media", "demo", "out", "full-demo.mp4")))
        # same name again gets a new name, never overwrites
        make_fake_home.blob(self.H("Downloads", "interview-part1.mp3"), 2 * MB)
        cfg, items = self.scan()
        it = next(i for i in items if i.name == "interview-part1.mp3" and "Downloads" in i.main)
        self.assertTrue(self.deleter(cfg).move([it], dest)[0]["ok"])
        self.assertTrue(os.path.isfile(self.H("Media", "demo", "interview-part1 2.mp3")))

    def test_move_refuses_bad_destinations_and_kinds(self):
        cfg, items = self.scan()
        by = {i.name: i for i in items}
        wav = by["recording.wav"]
        for dest in (os.path.join(self.tmp, "elsewhere"), "~/Library/Stuff", "~/.Trash/x"):
            r = self.deleter(cfg).move([wav], dest)[0]
            self.assertFalse(r["ok"], dest)
        r = self.deleter(cfg).move([by["out in demo-app"]], "~/Documents/demo-app/out/inner")[0]
        self.assertFalse(r["ok"])
        r = self.deleter(cfg).move([by["llama3.2:3b"]], "~/Media")[0]
        self.assertFalse(r["ok"])
        self.assertIn("can't be moved", r["detail"])
        self.assertTrue(os.path.exists(wav.main))

    def test_info_items_are_never_removed(self):
        cfg, items = self.scan()
        backup = next(i for i in items if i.name.startswith("iPhone or iPad backup"))
        res = self.deleter(cfg).delete([backup], "permanent")[0]
        self.assertFalse(res["ok"])
        self.assertTrue(os.path.exists(backup.main))

    def test_trash_never_falls_back_to_delete(self):
        # if the move into the Trash fails, the file must stay where it is
        cfg, items = self.scan()
        it = next(i for i in items if i.name == "design-assets.zip")
        with mock.patch.object(mc.os, "rename", side_effect=PermissionError("Operation not permitted")):
            res = self.deleter(cfg).delete([it], "trash")[0]
        self.assertFalse(res["ok"])
        self.assertIn("Nothing was deleted", res["detail"])
        self.assertTrue(os.path.exists(it.main))


class ServerTests(FakeHomeCase):
    def setUp(self):
        super().setUp()
        cfg = small_config(self.home, sysroot=self.sys)
        self.app = mc.App(cfg, mc.Deleter(cfg, "manual", True))  # starts in dry run
        self.token = "test-token"
        self.port_ref = [0]
        self.server = mc.ThreadingHTTPServer(("127.0.0.1", 0),
                                             mc.make_handler(self.app, self.token, self.port_ref))
        self.port_ref[0] = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.app.start_scan("full")
        for _ in range(200):
            if not self.app.scanning:
                break
            threading.Event().wait(0.05)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        super().tearDown()

    def req(self, path, body=None, token=True, headers=None, host=None):
        url = f"http://127.0.0.1:{self.port_ref[0]}{path}"
        h = {"Content-Type": "application/json"}
        if token:
            h["X-Token"] = self.token
        if host:
            h["Host"] = host
        h.update(headers or {})
        data = json.dumps(body).encode() if body is not None else None
        r = urllib.request.Request(url, data=data, headers=h, method="POST" if body is not None else "GET")
        try:
            with urllib.request.urlopen(r) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def wait(self):
        for _ in range(400):
            if not self.app.scanning:
                return
            time.sleep(0.05)
        self.fail("scan did not finish")

    def test_stop_and_switch_scans(self):
        slow = threading.Event()

        def slow_hidden(sc_self):   # a step that takes as long as it is allowed to
            for _ in range(600):
                mc.check_stop()
                time.sleep(0.05)
        with mock.patch.object(mc.Scanner, "scan_hidden_folders", slow_hidden):
            first = self.app.start_scan("full")
            time.sleep(0.5)
            st = json.loads(self.req("/api/state")[1])
            self.assertTrue(st["scanning"])
            self.assertIsNotNone(st["progress"])
            self.assertGreater(st["progress"]["files"], 0)
            # starting another scan replaces the running one
            code, body = self.req("/api/scan", {"mode": "quick"})
            second = json.loads(body)["scan_id"]
            self.assertEqual(second, first + 1)
            self.wait()
            time.sleep(0.6)  # the replaced scan's thread has ended; its results must not land
            st = json.loads(self.req("/api/state")[1])
            self.assertEqual((st["scan_mode"], st["scan_id"], st["partial"]), ("quick", second, False))
            self.assertFalse(any(i["category"] in ("Audio", "Videos") for i in st["items"]))
            self.assertEqual(st["dup_status"], "not_checked")
            # Stop keeps what was found and labels it partial
            self.req("/api/scan", {"mode": "full"})
            time.sleep(0.8)
            t = time.time()
            self.assertEqual(json.loads(self.req("/api/stop", {})[1]), {"ok": True})
            self.wait()
            self.assertLess(time.time() - t, 3)
            st = json.loads(self.req("/api/state")[1])
            self.assertTrue(st["partial"])
            self.assertIn("stopped", st["message"])
            self.assertTrue(any(i["category"] == "Audio" for i in st["items"]))
            self.assertEqual(st["dup_status"], "partial")
            # a selection made on an older scan is refused
            ids = [i["id"] for i in st["items"] if i["deletable"]][:1]
            code, _ = self.req("/api/plan", {"ids": ids, "action": "remove",
                                             "scan_id": st["scan_id"] - 1})
            self.assertEqual(code, 409)
            code, _ = self.req("/api/plan", {"ids": ids, "action": "remove",
                                             "scan_id": st["scan_id"]})
            self.assertEqual(code, 200)

    def test_page_needs_token_and_local_host(self):
        self.assertEqual(self.req("/", token=False)[0], 403)
        self.assertEqual(self.req(f"/?t={self.token}", token=False)[0], 200)
        self.assertEqual(self.req("/api/state", host="evil.example:80")[0], 403)

    def test_post_guards(self):
        self.assertEqual(self.req(f"/api/apply?t={self.token}", {"plan": "p1"}, token=False)[0], 403)
        self.assertEqual(self.req("/api/apply", {"plan": "p1"},
                                  headers={"Origin": "https://evil.example"})[0], 403)
        self.assertEqual(self.req("/api/apply", {"plan": "p1"})[0], 400)  # no confirm
        self.assertEqual(self.req("/api/undo", {"action": "a1"})[0], 400)  # no confirm
        self.assertEqual(self.req("/api/apply", {"plan": "nope", "confirm": "yes"})[0], 400)

    def test_read_only_until_a_preview_is_confirmed(self):
        st = json.loads(self.req("/api/state")[1])
        self.assertNotIn("dry_run", st)
        ids = [i["id"] for i in st["items"] if i["deletable"]]
        code, body = self.req("/api/plan", {"ids": ids, "action": "remove", "scan_id": st["scan_id"]})
        plan = json.loads(body)
        self.assertEqual(code, 200)
        self.assertTrue(plan["entries"])
        self.assertTrue(plan["needs_ack"])   # some items have unknown use
        self.assertEqual(os.listdir(self.H(".Trash")), ["old-render.mp4"])
        self.assertTrue(os.path.exists(self.H("Downloads", "recording.wav")))
        self.assertFalse(os.path.exists(self.H("unstuffy-log.csv")))
        # unknown-use items need an extra yes
        code, body = self.req("/api/apply", {"plan": plan["id"], "confirm": "yes"})
        self.assertEqual(code, 400)
        self.assertIn("unknown use", json.loads(body)["error"])
        self.assertTrue(os.path.exists(self.H("Downloads", "recording.wav")))

    def test_read_only_lock_holds(self):
        st = json.loads(self.req("/api/state")[1])
        wav = next(i for i in st["items"] if i["name"] == "recording.wav")
        plan = json.loads(self.req("/api/plan", {"ids": [wav["id"]], "action": "remove",
                                                 "scan_id": st["scan_id"]})[1])
        self.app.locked = True
        code, body = self.req("/api/apply", {"plan": plan["id"], "confirm": "yes"})
        self.assertEqual(code, 400)
        self.assertIn("read-only", json.loads(body)["error"])
        self.assertTrue(os.path.exists(self.H("Downloads", "recording.wav")))

    def wait(self):
        for _ in range(200):
            if not self.app.scanning:
                return
            threading.Event().wait(0.05)

    def test_quick_and_full_scan_and_archive_api(self):
        self.assertEqual(self.req("/api/scan", {"mode": "quick"})[0], 200)
        self.wait()
        st = json.loads(self.req("/api/state")[1])
        self.assertEqual(st["scan_mode"], "quick")
        self.assertFalse(any(i["category"] == "Audio" for i in st["items"]))
        self.assertTrue(st["insights"])
        self.assertEqual(self.req("/api/scan", {"mode": "sideways"})[0], 400)
        self.assertEqual(self.req("/api/scan", {"mode": "ws:nope:quick"})[0], 400)
        self.req("/api/scan", {"mode": "area:videos"})
        self.wait()
        st = json.loads(self.req("/api/state")[1])
        self.assertEqual(st["scan_mode"], "area:videos")
        self.assertEqual({i["category"] for i in st["items"]}, {"Videos", "Rendered output folders"})
        self.assertEqual(len(st["areas"]), 12)
        self.req("/api/scan", {"mode": "full"})
        self.wait()
        st = json.loads(self.req("/api/state")[1])
        self.assertEqual(st["scan_mode"], "full")
        wav = next(i for i in st["items"] if i["name"] == "recording.wav")
        self.assertIn("archive", wav["actions"])
        self.assertEqual(self.req("/api/plan", {"ids": [wav["id"]], "action": "archive", "dest": ""})[0], 400)
        plan = json.loads(self.req("/api/plan", {"ids": [wav["id"]], "action": "archive",
                                                 "dest": "~/Media/audio"})[1])
        self.assertEqual(plan["savings"], 0)  # same disk: moving frees nothing
        self.assertTrue(any("same disk" in r for r in plan["risks"]))
        self.assertFalse(os.path.exists(self.H("Media")))
        res = json.loads(self.req("/api/apply", {"plan": plan["id"], "confirm": "yes"})[1])
        self.assertTrue(res["ok"], res)
        dest = self.H("Media", "audio", "Downloads", "recording.wav")
        self.assertTrue(os.path.isfile(dest))
        self.assertFalse(os.path.exists(self.H("Downloads", "recording.wav")))
        # the same plan can't run twice
        self.assertEqual(self.req("/api/apply", {"plan": plan["id"], "confirm": "yes"})[0], 400)
        res = json.loads(self.req("/api/undo", {"action": res["action"], "confirm": "yes"})[1])
        self.assertTrue(res["ok"], res)
        self.assertTrue(os.path.isfile(self.H("Downloads", "recording.wav")))
        self.assertFalse(os.path.exists(dest))

    def test_items_carry_dates_for_charts(self):
        st = json.loads(self.req("/api/state")[1])
        nm = next(i for i in st["items"] if i["name"] == "node_modules in webapp")
        self.assertTrue(nm["hist"]["w"] and nm["hist"]["m"])
        self.assertEqual(sum(nm["hist"]["w"].values()), nm["size"])
        group = next(i for i in st["items"] if i["name"] == "25 png images in thumbnails")
        self.assertEqual(group["category"], "Images")
        self.assertEqual(sum(group["hist"]["m"].values()), group["size"])

    def test_state_csv_remove_and_undo_flow(self):
        code, body = self.req("/api/state")
        st = json.loads(body)
        self.assertEqual(code, 200)
        self.assertFalse(st["scanning"])
        wav = next(i for i in st["items"] if i["name"] == "recording.wav")
        self.assertEqual((wav["type"], wav["ws"], wav["use"]), ("wav", "creator", "your file"))
        code, body = self.req("/api/inventory.csv")
        self.assertEqual(code, 200)
        self.assertIn(b"recording.wav", body)
        plan = json.loads(self.req("/api/plan", {"ids": [wav["id"]], "action": "remove",
                                                 "scan_id": st["scan_id"]})[1])
        self.assertEqual(plan["reversible"], "yes, until you empty the Trash")
        code, body = self.req("/api/apply", {"plan": plan["id"], "confirm": "yes"},
                              headers={"Origin": f"http://127.0.0.1:{self.port_ref[0]}"})
        res = json.loads(body)
        self.assertTrue(res["ok"], res)
        self.assertTrue(os.path.exists(self.H(".Trash", "recording.wav")))
        st = json.loads(self.req("/api/state")[1])
        self.assertNotIn("recording.wav", {i["name"] for i in st["items"]})
        self.assertTrue(os.path.exists(self.H("unstuffy-log.csv")))
        self.assertEqual(st["actions"][-1]["undo_kind"], "until the Trash is emptied")
        res = json.loads(self.req("/api/undo", {"action": st["actions"][-1]["id"], "confirm": "yes"})[1])
        self.assertTrue(res["ok"], res)
        self.assertTrue(os.path.isfile(self.H("Downloads", "recording.wav")))
        self.assertFalse(os.path.exists(self.H(".Trash", "recording.wav")))
        st = json.loads(self.req("/api/state")[1])
        self.assertTrue(st["actions"][-1]["undone"])


class CliTests(FakeHomeCase):
    def test_csv_and_list(self):
        out = os.path.join(self.tmp, "inv.csv")
        conf = os.path.join(self.tmp, "conf.json")
        with open(conf, "w") as f:
            json.dump({"min_size_mb": SMALL}, f)
        rc = mc.main(["--home", self.home, "--config", conf, "--csv", out, "--list",
                      "--no-docker", "--no-ollama-cli"])
        self.assertEqual(rc, 0)
        rows = list(csv.DictReader(open(out)))
        self.assertTrue(any(r["name"] == "recording.wav" for r in rows))

    def test_bad_config(self):
        conf = os.path.join(self.tmp, "bad.json")
        open(conf, "w").write("[1,2]")
        self.assertEqual(mc.main(["--home", self.home, "--config", conf, "--list"]), 2)


if __name__ == "__main__":
    unittest.main()
