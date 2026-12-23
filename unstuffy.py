#!/usr/bin/env python3
"""
Unstuffy. Let your Mac breathe.

Discover. Understand. Optimise. See what fills your Mac by workspace (AI, Creator,
Developer, General), understand what each thing is and what it costs to get back,
then Analyse, Merge, Archive, Remove or Protect, always after a preview.

Run:   python3 unstuffy.py            (opens a page at http://127.0.0.1:<port>)
       python3 unstuffy.py scan -w ai (the same steps in Terminal; -h for all commands)

Read-only until you confirm a preview. Python 3.9+ standard library only.
"""

import argparse
import csv
import errno
import hashlib
import importlib.util
import io
import json
import logging
import logging.handlers
import os
import re
import secrets
import shutil
import stat
import subprocess
import sys
import threading
import time
import traceback
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from html import escape as html_escape
from urllib.parse import urlparse, parse_qs

VERSION = "1.8.0"
# The tool's name, in one place. The page, the log, the history file and the settings folder
# all take it from here (the README and pyproject.toml name it too).
APP_NAME = "Unstuffy"
APP_SLUG = "unstuffy"
APP_TAGLINE = "Let your Mac breathe."
OLD_SLUGS = ("mac-cleanup",)  # earlier names: their settings, history and log are carried over
MB = 1000 * 1000
GB = 1000 * MB
DAY = 86400

# ---------------------------------------------------------------------------
# File kinds
# ---------------------------------------------------------------------------
AUDIO_EXT = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".aif", ".aiff", ".ogg", ".opus", ".caf"}
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi", ".mpg", ".mpeg", ".prores"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".heic", ".bmp", ".gif", ".exr"}
ARCHIVE_EXT = {".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".zst", ".7z", ".rar",
               ".dmg", ".pkg", ".iso"}
MODEL_EXT = {".gguf", ".safetensors", ".onnx", ".pt", ".pth", ".ckpt", ".mlmodel", ".ggml"}
MEDIA_EXT = AUDIO_EXT | VIDEO_EXT

# Folders never entered while walking your folders.
SKIP_DIR_NAMES = {".git", ".hg", ".svn", ".Trash", ".Trashes", ".Spotlight-V100",
                  ".fseventsd", "__pycache__", ".DocumentRevisions-V100"}
# macOS packages/bundles: treated as single documents, never entered.
BUNDLE_EXT = {".app", ".photoslibrary", ".musiclibrary", ".tvlibrary", ".fcpbundle",
              ".logicx", ".imovielibrary", ".band", ".framework", ".xcarchive",
              ".bundle", ".plugin", ".kext", ".pages", ".numbers", ".key", ".rtfd",
              ".sparsebundle", ".mlpackage", ".xcodeproj", ".xcworkspace", ".playground"}
RENDER_DIR_NAMES = {"out", "output", "outputs", "render", "renders", "export", "exports",
                    "final", "rendered"}
BUILD_MARKERS = {"package.json", "pyproject.toml", "setup.py", "setup.cfg",
                 "CMakeLists.txt", "Cargo.toml", "build.gradle", "pom.xml", "Package.swift"}
LEFTOVER_NAMES = {
    "node_modules": "Node packages (re-install with npm/pnpm/yarn install)",
    ".next": "Next.js build cache", ".nuxt": "Nuxt build cache", ".turbo": "Turborepo cache",
    ".parcel-cache": "Parcel cache", ".svelte-kit": "SvelteKit build output",
    ".pytest_cache": "pytest cache", ".mypy_cache": "mypy cache", ".ruff_cache": "Ruff cache",
    ".tox": "tox environments", ".gradle": "Gradle project cache",
}

MODEL_SAME = "Same model file in several places"
CATEGORIES = [
    "Ollama models",
    "Hugging Face / MLX models",
    "LM Studio models",
    "Other AI models & caches",
    MODEL_SAME,
    "Docker & containers",
    "Package caches",
    "Language versions",
    "Xcode & simulators",
    "Editors & app caches",
    "Project leftovers",
    "Rendered output folders",
    "Videos",
    "Audio",
    "Images",
    "Archives & installers",
    "Duplicate files",
    "Repeated downloads & copies",
    "Report only",
]
COPIES = "Repeated downloads & copies"
DUPS = "Duplicate files"
DUP_MODES = ("dups-quick", "dups-full")
QUICK_DUP_FOLDERS = ("Downloads", "Desktop", "Documents", "Movies", "Music", "Pictures")
# What a duplicate scan keeps: identical files and repeated downloads.
DUP_SCAN_CATS = {"Videos", "Audio", "Images", "Archives & installers", "Other AI models & caches",
                 DUPS, COPIES}
NODE_CACHES = {"npm cache", "Yarn cache", "pnpm store", "Bun cache", "nvm download cache",
               "node-gyp headers"}
# One-area scans: key -> (label, steps, keep(item))
AREAS = {
    "models": ("AI models (Ollama, LM Studio, others)", ["ollama", "lmstudio", "other_ai"],
               lambda i: i.category in ("Ollama models", "LM Studio models", "Other AI models & caches")),
    "mlx": ("MLX and Hugging Face", ["huggingface"],
            lambda i: i.category == "Hugging Face / MLX models"),
    "docker": ("Docker and containers", ["containers"], lambda i: i.category == "Docker & containers"),
    "xcode": ("Xcode and simulators", ["xcode"], lambda i: i.category == "Xcode & simulators"),
    "caches": ("Package, editor and app caches", ["package_caches", "editors", "extra_caches"],
               lambda i: i.category in ("Package caches", "Editors & app caches")),
    "python": ("Python versions", ["language_versions"],
               lambda i: i.category == "Language versions" and i.name.startswith(("uv Python", "pyenv Python"))),
    "conda": ("Conda environments and packages", ["language_versions", "package_caches"],
              lambda i: i.name.startswith(("conda env", "conda packages"))),
    "node": ("Node versions and caches", ["language_versions", "package_caches"],
             lambda i: (i.category == "Language versions" and i.name.startswith("Node ")) or i.name in NODE_CACHES),
    "projects": ("Project leftovers", ["folders"], lambda i: i.category == "Project leftovers"),
    "videos": ("Videos", ["folders", "duplicates"],
               lambda i: i.category in ("Videos", "Rendered output folders")),
    "audio": ("Audio", ["folders", "duplicates"], lambda i: i.category == "Audio"),
    "images": ("Images", ["folders", "duplicates"], lambda i: i.category == "Images"),
}
QUICK_NOTE = ("Quick scan looks at AI models, containers, package caches, language versions, "
              "Xcode, editor and app caches. Run a full scan to add your folders, media, "
              "project leftovers, repeated downloads and duplicates.")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def human(n):
    if n is None:
        return ""
    for unit, size in (("TB", 1000 * GB), ("GB", GB), ("MB", MB), ("KB", 1000)):
        if n >= size:
            return f"{n / size:.1f} {unit}"
    return f"{n} B"


def disk_bytes(st):
    """Bytes actually used on disk (handles sparse files like Docker.raw)."""
    blocks = getattr(st, "st_blocks", None)
    if blocks is not None:
        return blocks * 512
    return st.st_size


def is_within(path, parent):
    path = os.path.abspath(path)
    parent = os.path.abspath(parent)
    return path == parent or path.startswith(parent.rstrip(os.sep) + os.sep)


class Hist:
    """Bytes by week and by month of each file's last change, for the charts."""
    __slots__ = ("w", "m", "_months")

    def __init__(self):
        self.w = {}   # week number (weeks since Mon 5 Jan 1970) -> bytes
        self.m = {}   # "YYYY-MM" -> bytes
        self._months = {}

    def add(self, t, b):
        if not t or b <= 0:
            return
        day = int(t // 86400)
        wk = (day - 4) // 7
        self.w[wk] = self.w.get(wk, 0) + b
        mon = self._months.get(day)
        if mon is None:
            mon = time.strftime("%Y-%m", time.localtime(t))
            self._months[day] = mon
        self.m[mon] = self.m.get(mon, 0) + b

    def to_json(self):
        return {"w": self.w, "m": self.m}


class Stopped(Exception):
    """Raised inside a scan when its Stop was pressed or another scan replaced it."""


_tls = threading.local()  # per scan thread: .stop (threading.Event), .stats (dict)


def check_stop():
    ev = getattr(_tls, "stop", None)
    if ev is not None and ev.is_set():
        raise Stopped()


def note_reuse(n):
    st = getattr(_tls, "stats", None)
    if st is not None:
        st["bytes_reused"] = st.get("bytes_reused", 0) + n


def note_read(n):
    st = getattr(_tls, "stats", None)
    if st is not None:
        st["bytes_read"] = st.get("bytes_read", 0) + n


def dir_stats(path, cancel=None, hist=None, skip_names=(), limit=None, skip_paths=None):
    """(bytes on disk, newest mtime, newest atime, file count) without following links.
    Hard-linked files are counted once. Fills hist (a Hist) when given. Folders named in
    skip_names are not entered. Stops after `limit` files when given."""
    total = 0
    newest = 0.0
    opened = 0.0
    count = 0
    seen = set()
    stack = [path]
    while stack:
        if cancel and cancel():
            break
        check_stop()
        d = stack.pop()
        try:
            with os.scandir(d) as it:
                for e in it:
                    if count & 1023 == 1023:
                        check_stop()
                    try:
                        st = e.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if stat.S_ISDIR(st.st_mode):
                        if e.name not in skip_names and not (
                                skip_paths and os.path.abspath(e.path) in skip_paths):
                            stack.append(e.path)
                        continue
                    if st.st_nlink > 1:
                        key = (st.st_dev, st.st_ino)
                        if key in seen:
                            continue
                        seen.add(key)
                    b = disk_bytes(st)
                    total += b
                    count += 1
                    newest = max(newest, st.st_mtime)
                    opened = max(opened, st.st_atime)
                    if hist is not None:
                        hist.add(st.st_mtime, b)
                    if limit and count >= limit:
                        return total, newest, opened, count
        except OSError:
            continue
    return total, newest, opened, count


def run(cmd, timeout=60):
    """Run a command; a scan's Stop ends it early."""
    try:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    except (OSError, subprocess.SubprocessError) as ex:
        return 127, "", str(ex)
    end = time.time() + timeout
    while True:
        try:
            out, err = p.communicate(timeout=0.25)
            return p.returncode, out, err
        except subprocess.TimeoutExpired:
            pass
        ev = getattr(_tls, "stop", None)
        if time.time() > end or (ev is not None and ev.is_set()):
            p.kill()
            try:
                p.communicate(timeout=2)
            except subprocess.SubprocessError:
                pass
            check_stop()
            return 124, "", "timed out"


def parse_human_size(s):
    m = re.match(r"\s*([\d.]+)\s*([KMGT]?B)", s or "", re.I)
    if not m:
        return 0
    mult = {"B": 1, "KB": 1000, "MB": MB, "GB": GB, "TB": 1000 * GB}[m.group(2).upper()]
    return int(float(m.group(1)) * mult)


def find_tool(name, home):
    """A command-line tool on PATH, or where its Mac app usually puts it (a page started from
    Terminal may not see the app's own folder on PATH)."""
    found = shutil.which(name)
    if found:
        return found
    spots = {
        "docker": ["/usr/local/bin/docker", "/opt/homebrew/bin/docker",
                   os.path.join(home, ".docker", "bin", "docker"),
                   "/Applications/Docker.app/Contents/Resources/bin/docker"],
        "ollama": ["/usr/local/bin/ollama", "/opt/homebrew/bin/ollama",
                   "/Applications/Ollama.app/Contents/Resources/ollama"],
    }.get(name, [])
    for p in spots:
        if os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    return None


DOCKER_COMMANDS = ["docker system df -v", "docker rmi IMAGE_ID", "docker image prune -a",
                   "docker system prune -a"]


def listdirs(path):
    try:
        return sorted((e for e in os.scandir(path) if e.is_dir(follow_symlinks=False)),
                      key=lambda e: e.name)
    except OSError:
        return []


# ---------------------------------------------------------------------------
# Inventory
# ---------------------------------------------------------------------------
class Item:
    __slots__ = ("id", "category", "name", "paths", "size", "modified", "opened", "kind",
                 "deletable", "method", "notes", "dup_group", "extra", "known", "main")

    def __init__(self, category, name, paths, size, modified=None, opened=None, kind="dir",
                 deletable=True, method="trash", notes=None, extra=None, known=False,
                 main=None):
        self.id = None
        self.category = category
        self.name = name
        self.paths = list(paths)
        self.main = main or (self.paths[0] if self.paths else "")
        self.size = int(size or 0)
        self.modified = modified or None
        self.opened = opened or None
        self.kind = kind
        self.deletable = deletable
        self.method = method if deletable else None
        self.notes = list(notes or [])
        self.dup_group = None
        self.extra = extra or {}
        self.known = known  # came from a known tool location (allowed inside ~/Library)

    @property
    def movable(self):
        return self.deletable and self.kind in ("file", "group", "dir")

    def to_json(self):
        return {
            "id": self.id, "category": self.category, "name": self.name, "path": self.main,
            "count": len(self.paths), "size": self.size, "size_h": human(self.size),
            "modified": self.modified, "opened": self.opened, "kind": self.kind,
            "deletable": self.deletable, "movable": self.movable, "method": self.method,
            "notes": self.notes, "dup_group": self.dup_group, "type": self.type_label(),
            "hist": self.extra["hist"].to_json() if "hist" in self.extra else None,
            "copyset": self.extra.get("copyset"),
            "in_group": bool(self.extra.get("in_group")),
            "app": runtime_of(self) or (self.extra.get("app") if self.category == MODEL_SAME else None),
            "model": model_label(self),
            "ws": ws_of(self), "use": use_of(self), "protected": bool(self.extra.get("protected")),
            "mset": self.extra.get("mset"), "vgroup": self.extra.get("vgroup"),
            "variant": self.extra.get("variant"), "actions": allowed_actions(self),
            "partial": bool(self.extra.get("partial")), "dup_role": self.extra.get("dup_role"),
        }

    def type_label(self):
        if self.kind == "dir":
            return "folder"
        if self.kind == "ollama":
            return "ollama model"
        if self.kind == "docker":
            return "docker image"
        if self.kind == "info":
            return "info"
        if self.kind == "group" and self.extra.get("ext"):
            return self.extra["ext"]
        if self.kind == "group":
            return "files"
        ext = os.path.splitext(self.main)[1].lower().lstrip(".")
        return ext or "file"


DEFAULT_MIN_MB = {"video": 10, "audio": 1, "image": 5, "image_batch": 10, "archive": 50,
                  "model": 20, "leftover": 5, "render": 100, "big_folder": 500, "app_cache": 100,
                  "dup": 1}


class Config:
    def __init__(self, home, extra_roots=(), mins=None, docker=True, ollama_cli=True,
                 default_folders=True, exclude=(), extra_caches=(), sysroot="/", history=True,
                 archive_folder=None, scanner_folders=(), keep_checks=True, low_priority=True):
        self.home = os.path.abspath(home)
        self.keep_checks = keep_checks      # remember file checks between launches
        self.low_priority = low_priority    # scans run in the background so the Mac stays usable
        self.archive_folder = archive_folder
        self.scanner_folders = [self.expand(p) for p in scanner_folders]
        self.history = history
        self.extra_roots = [self.expand(p) for p in extra_roots]
        self.default_folders = default_folders
        self.exclude = [self.expand(p) for p in exclude]
        self.extra_caches = list(extra_caches)
        m = dict(DEFAULT_MIN_MB)
        for k, v in (mins or {}).items():
            if k == "media":  # older name: both audio and video
                m["video"] = m["audio"] = float(v)
            elif k in m:
                m[k] = float(v)
        self.min = {k: v * MB for k, v in m.items()}
        self.docker = docker
        self.ollama_cli = ollama_cli
        self.sysroot = os.path.abspath(sysroot)

    def H(self, *parts):
        return os.path.join(self.home, *parts)

    def history_path(self):
        return self.H(".config", APP_SLUG, "history.json")

    def S(self, *parts):
        """A path outside the home folder (read-only checks such as other Python installs)."""
        return os.path.join(self.sysroot, *[p.lstrip("/") for p in parts])

    def expand(self, p):
        p = str(p)
        if p == "~" or p.startswith("~/"):
            p = self.home + p[1:]
        return os.path.abspath(os.path.expandvars(p))

    def excluded(self, path):
        return any(is_within(path, x) for x in self.exclude)

    @property
    def allowed_roots(self):
        return [self.home] + self.extra_roots

    def walk_roots(self):
        """Full scan: every top-level folder in home (except Library and hidden folders),
        plus added folders. With default_folders off: only the added folders."""
        roots = []
        if self.default_folders:
            try:
                entries = sorted(os.scandir(self.home), key=lambda e: e.name.lower())
            except OSError:
                entries = []
            for e in entries:
                if e.name.startswith(".") or e.name in ("Library", "Applications"):
                    continue
                if e.is_dir(follow_symlinks=False):
                    roots.append(e.path)
        seen = {os.path.realpath(r) for r in roots}
        for p in self.extra_roots:
            if os.path.isdir(p) and os.path.realpath(p) not in seen:
                seen.add(os.path.realpath(p))
                roots.append(p)
        # drop roots that sit inside another root, so nothing is listed twice
        real = [(r, os.path.realpath(r)) for r in roots]
        return [r for r, rr in real
                if not any(o != rr and is_within(rr, o) for _, o in real)]

    def protected(self):
        """Paths that must never be deleted or moved themselves."""
        prot = {self.home, self.H("Library"), self.H(".cache"), self.H(".ollama"),
                self.H(".local"), self.H(".local", "share"), self.H(".config"),
                self.H(".cargo"), self.H(".npm"), self.H("go"), self.H(".lmstudio"),
                self.H(".nvm"), self.H(".pyenv"), self.H(".rustup"), self.H(".m2"),
                self.H(".vscode"), self.H(".cursor"), self.H(".ssh"), self.H(".gnupg"),
                self.H("Library", "Caches"), self.H("Library", "Developer"),
                self.H("Library", "Application Support"), self.H("Library", "Containers"),
                self.H("Library", "Logs"), self.H("Library", "Mobile Documents"),
                self.H("Library", "CloudStorage")}
        for n in ("Desktop", "Documents", "Downloads", "Movies", "Music", "Pictures",
                  "Public", "Applications", "Developer", "Projects", "projects", "code",
                  "Code", "src", "dev", "GitHub", "github", "repos", "workspace", "git",
                  "Sites", ".Trash"):
            prot.add(self.H(n))
        prot.update(self.extra_roots)
        prot.update({"/", "/System", "/Library", "/Applications", "/Users", "/usr", "/bin",
                     "/sbin", "/private", "/etc", "/var", "/opt", "/Volumes"})
        return {os.path.abspath(p) for p in prot}


class Scanner:
    def __init__(self, cfg, progress=None, mode="full", hash_cache=None, stop_event=None):
        self.cfg = cfg
        if mode.startswith("area:") and mode[5:] not in AREAS:
            raise ValueError("unknown area")
        if mode == "dups":
            mode = "dups-full"
        if not valid_mode(mode):
            raise ValueError("unknown scan mode")
        ws = parse_ws_mode(mode)
        self.ws, self.ws_depth = ws if ws else (None, None)
        self.ws_steps = WS_STEPS[self.ws][self.ws_depth == "full"] if self.ws else None
        self.hash_cache = load_checks(cfg) if hash_cache is None else hash_cache
        self.stop_event = stop_event or threading.Event()
        self.stopped = False
        # live progress, read by the page while the scan runs
        self.stats = {"step": "", "folders": 0, "files": 0, "dup_files": 0, "dup_files_done": 0,
                      "bytes_read": 0, "bytes_reused": 0, "bytes_to_compare": 0, "sets": 0, "copy_sets": 0,
                      "recent_sets": [], "priority": "normal", "cpu_s": 0.0, "took_s": 0.0}
        self.collect_dups = mode in ("full",) + DUP_MODES or bool(self.ws_steps and "duplicates" in self.ws_steps)
        self.dup_pool = []      # (path, stat) of every file big enough to check for duplicates
        self.dup_sets = 0
        self.dup_status = "not_checked"   # not_checked | partial | done
        self.denied = []
        self.dup_scope = ""
        self.profile = None
        self.mode = mode
        self.area = AREAS[mode[5:]] if mode.startswith("area:") else None
        self.items = []
        self.claimed = set()   # folders already listed as a known location; walker skips them
        self.progress = progress or (lambda msg: None)
        self.errors = []
        self.ollama_blobs = {}  # blob size -> model names (for "same weights twice")
        self.model_files = []   # (path, app, label) of model weight files kept by apps
        self.model_sets = 0
        self.versions = []      # Creator: likely versions of the same piece
        self.variants = []      # AI: the same model in two apps as different files
        self.projects = {}      # project folder -> [leftover items]
        self.docker_status = None
        self.copy_sets = 0
        self.insights = []

    # -- utilities ---------------------------------------------------------
    def add(self, item):
        self.items.append(item)
        return item

    def want(self, category):
        """In a one-area or duplicate scan, skip costly checks for groups it doesn't show."""
        if self.mode in DUP_MODES:
            return category in DUP_SCAN_CATS
        if self.ws:
            return CAT_WS.get(category) == self.ws or (
                category in (DUPS, COPIES) and self.ws in ("creator", "general"))
        if not self.area:
            return True
        return self.area[2](Item(category, "", [], 0))

    def claim(self, path):
        self.claimed.add(os.path.abspath(path))

    def add_dir(self, category, name, path, notes=None, known=True, min_size=1, kind="dir",
                deletable=True, extra=None):
        if not os.path.isdir(path) or os.path.islink(path):
            return None
        self.claim(path)
        h = Hist()
        size, mod, opened, _ = dir_stats(path, hist=h)
        if size < min_size:
            return None
        ex = dict(extra or {})
        ex["hist"] = h
        return self.add(Item(category, name, [path], size, mod, opened, kind=kind,
                             notes=notes, known=known, deletable=deletable, extra=ex))

    def add_file(self, category, name, path, notes=None, known=True, deletable=True):
        try:
            st = os.stat(path, follow_symlinks=False)
        except OSError:
            return None
        if not stat.S_ISREG(st.st_mode):
            return None
        return self.add(Item(category, name, [path], disk_bytes(st), st.st_mtime, st.st_atime,
                             kind="file", notes=notes, known=known, deletable=deletable))

    def add_children(self, category, parent, label_fn=None, notes=None, min_size=1,
                     deletable=True, skip_claimed=False):
        if not os.path.isdir(parent):
            return
        self.claim(parent)
        try:
            entries = sorted(os.scandir(parent), key=lambda e: e.name)
        except OSError:
            return
        for e in entries:
            if e.name.startswith(".") or (skip_claimed and os.path.abspath(e.path) in self.claimed):
                continue
            try:
                st = e.stat(follow_symlinks=False)
            except OSError:
                continue
            if stat.S_ISLNK(st.st_mode):
                continue
            name = label_fn(e.name) if label_fn else e.name
            if stat.S_ISDIR(st.st_mode):
                self.add_dir(category, name, e.path, notes=notes, min_size=min_size,
                             kind="dir" if deletable else "info", deletable=deletable)
            elif disk_bytes(st) >= min_size:
                self.add(Item(category, name, [e.path], disk_bytes(st), st.st_mtime,
                              st.st_atime, kind="file" if deletable else "info", notes=notes,
                              known=True, deletable=deletable))

    def info(self, name, path, size, notes, modified=None, category="Report only"):
        return self.add(Item(category, name, [path] if path else [], size, modified, None,
                             kind="info", deletable=False, notes=notes, known=True,
                             main=path or ""))

    # -- scan ----------------------------------------------------------------
    def scan(self):
        named = {
            "ollama": ("Ollama models", self.scan_ollama),
            "huggingface": ("Hugging Face and MLX models", self.scan_huggingface),
            "lmstudio": ("LM Studio models", self.scan_lmstudio),
            "other_ai": ("other AI model caches", self.scan_other_ai),
            "containers": ("Docker and other container tools", self.scan_containers),
            "package_caches": ("package caches", self.scan_package_caches),
            "language_versions": ("Python, Node and Rust versions", self.scan_language_versions),
            "xcode": ("Xcode", self.scan_xcode),
            "editors": ("editor and app caches", self.scan_editors_and_app_caches),
            "extra_caches": ("your extra cache folders", self.scan_extra_caches),
            "folders": ("your folders", self.scan_folders),
            "duplicates": ("duplicates", self.find_duplicates),
            "report_only": ("Trash, backups and snapshots", self.scan_report_only),
            "hidden": ("other big hidden folders", self.scan_hidden_folders),
            "model_files": ("model files kept in more than one place", self.find_model_copies),
            "community": ("community scanners", self.scan_community),
        }
        _tls.stop = self.stop_event
        _tls.stats = self.stats
        if self.cfg.low_priority:
            self.stats["priority"] = lower_priority()
        t0, c0 = time.time(), time.process_time()
        try:
            self._scan_steps(named)
        except Stopped:
            self.stopped = True
            if self.dup_status == "done":
                self.dup_status = "partial"
        if self.area:
            self.items = [i for i in self.items if self.area[2](i)]
        elif self.ws:
            self.items = [i for i in self.items if ws_of(i) == self.ws]
        elif self.mode in DUP_MODES:
            self.items = [i for i in self.items if i.dup_group or i.category == COPIES]
        self.stats["step"] = "finishing"
        self.fill_hists()
        out = self.finish()
        reused = getattr(self.hash_cache, "reused", set())
        for it in self.items:
            if it.main in reused and (it.dup_group or it.extra.get("mset") or
                                      (it.extra.get("copyset") or {}).get("status") == "identical"):
                it.extra["checked_earlier"] = True
        save_checks(self.cfg, self.hash_cache)
        self.stats["cpu_s"] = round(time.process_time() - c0, 2)
        self.stats["took_s"] = round(time.time() - t0, 2)
        return out

    def _scan_steps(self, named):
        if self.ws:
            if "duplicates" in self.ws_steps:
                self.dup_scope = "your folders" if self.ws_depth == "full" else "your usual folders"
            for k in self.ws_steps:
                self.run_step(*named[k])
            self.run_step(*named["community"])
            return
        if self.mode in DUP_MODES:
            self.dup_scope = ("your usual folders" if self.mode == "dups-quick" else "your folders")
            self.run_step("your folders", self.scan_folders)
            self.run_step("duplicates", self.find_duplicates)
            return
        if self.area:
            label, keys, keep = self.area
            if "duplicates" in keys or self.mode == "area:copies":
                self.dup_scope = label.lower()
            for k in keys:
                if k == "duplicates":
                    self.items = [i for i in self.items if keep(i)]
                self.run_step(*named[k])
            if self.mode == "area:copies":
                self.dup_status = "done"
            return
        steps = [
            ("Ollama models", self.scan_ollama),
            ("Hugging Face and MLX models", self.scan_huggingface),
            ("LM Studio models", self.scan_lmstudio),
            ("other AI model caches", self.scan_other_ai),
            ("model files kept in more than one place", self.find_model_copies),
            ("Docker and other container tools", self.scan_containers),
            ("package caches", self.scan_package_caches),
            ("Python, Node and Rust versions", self.scan_language_versions),
            ("Xcode", self.scan_xcode),
            ("editor and app caches", self.scan_editors_and_app_caches),
            ("your extra cache folders", self.scan_extra_caches),
            ("Trash, backups and snapshots", self.scan_report_only),
            ("community scanners", self.scan_community),
        ]
        if self.mode == "full":
            self.dup_scope = "your folders"
            steps += [
                ("your folders", self.scan_folders),
                ("other big hidden folders", self.scan_hidden_folders),
                ("duplicates", self.find_duplicates),
            ]
        for label, fn in steps:
            self.run_step(label, fn)

    def run_step(self, label, fn):
        check_stop()
        if self.dup_scope and label in ("your folders", "duplicates") and self.dup_status == "not_checked":
            self.dup_status = "partial"   # until the comparison finishes
        self.stats["step"] = label
        self.progress(f"Scanning {label}…")
        try:
            fn()
        except Stopped:
            raise
        except Exception as ex:  # keep going; report at the end
            self.errors.append(f"{label}: {ex}")

    def finish(self):
        self.items = [i for i in self.items
                      if not (i.main and os.path.isabs(i.main) and self.cfg.excluded(i.main))]
        self.items.sort(key=lambda i: (CATEGORIES.index(i.category), -i.size))
        for n, it in enumerate(self.items, 1):
            it.id = n
        mark_protected(self.items, read_protect(self.cfg))
        for it in self.items:
            if it.category == "Hugging Face / MLX models" and it.extra.get("repo_kind") == "models" \
                    and it.kind == "dir" and not has_weights(it.main):
                it.extra["partial"] = True
                it.notes.append("settings only: no model weights in this folder (a partial or "
                                "cancelled download)")
        mark_dup_roles(self.cfg, self.items)
        try:
            self.versions = find_versions(self.items)
            self.variants = find_variants(self.items)
        except Exception as ex:
            self.errors.append(f"versions and variants: {ex}")
        try:
            self.insights = build_insights(self)
        except Exception as ex:
            self.errors.append(f"insights: {ex}")
        try:
            self.profile = build_profile(self)
        except Exception as ex:
            self.errors.append(f"summary: {ex}")
        self.denied = denied_folders(self.cfg.home)
        return self.items

    # Ollama ------------------------------------------------------------------
    def ollama_dir(self):
        env = os.environ.get("OLLAMA_MODELS")
        if not env and sys.platform == "darwin" and self.cfg.home == os.path.expanduser("~"):
            code, out, _ = run(["launchctl", "getenv", "OLLAMA_MODELS"], timeout=5)
            env = out.strip() if code == 0 else ""
        return os.path.expanduser(env) if env else self.cfg.H(".ollama", "models")

    def scan_ollama(self):
        root = self.ollama_dir()
        man_root = os.path.join(root, "manifests")
        blob_root = os.path.join(root, "blobs")
        if not os.path.isdir(man_root):
            return
        self.claim(root)
        models = []
        refcount = {}
        for d, _, files in os.walk(man_root):
            for f in files:
                p = os.path.join(d, f)
                try:
                    with open(p) as fh:
                        m = json.load(fh)
                except (OSError, ValueError):
                    continue
                rel = os.path.relpath(p, man_root).split(os.sep)
                if len(rel) < 4:
                    continue
                host, ns, model, tag = rel[0], rel[1], "/".join(rel[2:-1]), rel[-1]
                if host == "registry.ollama.ai":
                    name = f"{model}:{tag}" if ns == "library" else f"{ns}/{model}:{tag}"
                else:
                    name = f"{host}/{ns}/{model}:{tag}"
                digests = []
                for layer in ([m.get("config")] if m.get("config") else []) + m.get("layers", []):
                    dg = (layer or {}).get("digest")
                    if dg:
                        digests.append(dg.replace(":", "-"))
                digests = list(dict.fromkeys(digests))
                for dg in digests:
                    refcount[dg] = refcount.get(dg, 0) + 1
                models.append((name, p, digests))
        have_cli = self.cfg.ollama_cli and find_tool("ollama", self.cfg.home) is not None
        referenced = set(refcount)
        for name, manifest, digests in models:
            total = 0
            own = 0
            newest = 0.0
            paths = [manifest]
            for dg in digests:
                bp = os.path.join(blob_root, dg)
                try:
                    st = os.stat(bp, follow_symlinks=False)
                except OSError:
                    continue
                b = disk_bytes(st)
                total += b
                newest = max(newest, st.st_mtime)
                if st.st_size >= self.cfg.min["model"]:
                    self.ollama_blobs.setdefault(st.st_size, []).append(name)
                    self.model_files.append((bp, "Ollama", name))
                if refcount.get(dg, 0) == 1:
                    own += b
                    paths.append(bp)
            notes = []
            if own < total:
                notes.append(f"shares {human(total - own)} with other models; frees {human(own)}")
            notes.append("removed with 'ollama rm'" if have_cli else
                         "Ollama app not found: files go to the Trash (quit Ollama first)")
            try:
                newest = max(newest, os.stat(manifest).st_mtime)
            except OSError:
                pass
            self.add(Item("Ollama models", name, paths, own, newest, None, kind="ollama",
                          method="ollama", notes=notes, known=True, main=manifest,
                          extra={"model": name, "total": total}))
        orphans = []
        size = 0
        newest = 0.0
        if os.path.isdir(blob_root):
            for e in os.scandir(blob_root):
                if e.name in referenced:
                    continue
                try:
                    st = e.stat(follow_symlinks=False)
                except OSError:
                    continue
                if stat.S_ISREG(st.st_mode):
                    orphans.append(e.path)
                    size += disk_bytes(st)
                    newest = max(newest, st.st_mtime)
        if orphans and size > 0:
            self.add(Item("Ollama models", f"Unused Ollama files ({len(orphans)})", orphans,
                          size, newest, None, kind="group",
                          notes=["no installed model uses these (often unfinished downloads)"],
                          known=True, main=blob_root))

    # Hugging Face / MLX ---------------------------------------------------------
    def hf_dir(self):
        if os.environ.get("HF_HUB_CACHE"):
            return os.path.expanduser(os.environ["HF_HUB_CACHE"])
        if os.environ.get("HF_HOME"):
            return os.path.join(os.path.expanduser(os.environ["HF_HOME"]), "hub")
        return self.cfg.H(".cache", "huggingface", "hub")

    def scan_huggingface(self):
        hub = self.hf_dir()
        if os.path.isdir(hub):
            self.claim(hub)
            for e in listdirs(hub):
                if "--" not in e.name:
                    continue
                kind, _, rest = e.name.partition("--")
                repo = rest.replace("--", "/")
                notes = []
                if repo.lower().startswith("mlx-community/") or "mlx" in repo.lower():
                    notes.append("MLX model")
                label = {"models": "", "datasets": "dataset: ", "spaces": "space: "}.get(kind, "")
                notes.append("re-downloads on next use")
                self.add_dir("Hugging Face / MLX models", label + repo, e.path, notes=notes,
                             extra={"repo": repo, "repo_kind": kind})
        base = os.path.dirname(hub)
        for sub, label in (("datasets", "Hugging Face datasets cache"),
                           ("xet", "Hugging Face download cache (xet)")):
            self.add_dir("Hugging Face / MLX models", label, os.path.join(base, sub),
                         notes=["re-downloads on next use"])

    # LM Studio -------------------------------------------------------------------
    def scan_lmstudio(self):
        for models in (self.cfg.H(".lmstudio", "models"), self.cfg.H(".cache", "lm-studio", "models")):
            if not os.path.isdir(models):
                continue
            self.claim(models)
            for pub in listdirs(models):
                if pub.name.startswith("."):
                    continue
                for m in listdirs(pub.path):
                    self.add_dir("LM Studio models", f"{pub.name}/{m.name}", m.path,
                                 notes=["delete from LM Studio's My Models also works"])

    # Other AI ----------------------------------------------------------------------
    def scan_other_ai(self):
        H = self.cfg.H
        cat = "Other AI models & caches"
        self.add_children(cat, H(".cache", "whisper"), lambda n: f"Whisper model {n}",
                          notes=["openai-whisper re-downloads on next use"])
        self.add_dir(cat, "PyTorch Hub cache", H(".cache", "torch"),
                     notes=["re-downloads on next use"])
        self.add_dir(cat, "llama.cpp download cache", H("Library", "Caches", "llama.cpp"))
        gpt4all = H("Library", "Application Support", "nomic.ai", "GPT4All")
        if os.path.isdir(gpt4all):
            self.claim(gpt4all)
            for e in os.scandir(gpt4all):
                if e.is_file(follow_symlinks=False) and e.name.endswith(".gguf"):
                    self.add_file(cat, f"GPT4All {e.name}", e.path)

    # Docker and other container tools ---------------------------------------------------
    def scan_containers(self):
        H = self.cfg.H
        cat = "Docker & containers"
        for name, path, note in (
            ("Docker Desktop disk image (Docker.raw)",
             H("Library", "Containers", "com.docker.docker", "Data", "vms", "0", "data", "Docker.raw"),
             "info only: shrink it from Docker Desktop (Troubleshoot > Clean / Purge data) or by removing images"),
            ("OrbStack disk image (data.img)",
             H("Library", "Group Containers", "HUAQ24HBR6.dev.orbstack", "data", "data.img"),
             "info only: shrinks by itself when you remove containers and images in OrbStack"),
        ):
            try:
                st = os.stat(path, follow_symlinks=False)
            except OSError:
                continue
            self.info(name, path, disk_bytes(st), [note], st.st_mtime, category=cat)
        for name, path, note in (("Colima virtual machines", H(".colima"), "remove with 'colima delete'"),
                                 ("Podman machines", H(".local", "share", "containers", "podman"),
                                  "remove with 'podman machine rm'")):
            if os.path.isdir(path):
                self.claim(path)
                size, mod, _, _ = dir_stats(path)
                if size:
                    self.info(name, path, size, ["info only: " + note], mod, category=cat)
        has_desktop = any(i.name.startswith(("Docker Desktop", "OrbStack")) for i in self.items)
        docker = find_tool("docker", self.cfg.home) if self.cfg.docker else None
        why = None
        if not self.cfg.docker:
            why = "the Docker check is turned off"
        elif not docker:
            why = "the docker command wasn't found"
        else:
            code, out, err = run([docker, "image", "ls", "--format", "{{json .}}"], timeout=20)
            if code != 0:
                text = (err or out or "").strip()
                if re.search(r"cannot connect|is the docker daemon running|daemon", text, re.I):
                    why = "Docker isn't running (start Docker Desktop, then scan again)"
                else:
                    why = "the docker command failed: " + (text.splitlines()[-1][:160] if text else f"exit {code}")
        self.docker_status = why
        if why:
            if has_desktop or docker:
                self.info("Docker images: not listed", "", 0,
                          [f"couldn't list images because {why}",
                           "remove images yourself in Terminal: " + "; ".join(DOCKER_COMMANDS[:2]),
                           "prune commands can't be undone"], category=cat)
            return
        n_images = 0
        for line in out.splitlines():
            try:
                img = json.loads(line)
            except ValueError:
                continue
            repo = img.get("Repository", "<none>")
            tag = img.get("Tag", "<none>")
            name = f"{repo}:{tag}" if repo != "<none>" else f"untagged image {img.get('ID', '')}"
            n_images += 1
            self.add(Item(cat, name, [], parse_human_size(img.get("Size")), None, None,
                          kind="docker", method="docker", main=f"docker image {img.get('ID', '')}",
                          notes=[f"created {img.get('CreatedSince', '?')}",
                                 "size can include layers shared with other images"],
                          extra={"image_id": img.get("ID", "")}, known=True))
        if n_images == 0:
            self.info("Docker images: none", "", 0, ["Docker is running and has no images"],
                      category=cat)

    # Package caches -----------------------------------------------------------------------
    def xdg(self):
        H = self.cfg.H
        cache = os.path.expanduser(os.environ.get("XDG_CACHE_HOME", "")) or H(".cache")
        data = os.path.expanduser(os.environ.get("XDG_DATA_HOME", "")) or H(".local", "share")
        return cache, data

    def conda_bases(self):
        H = self.cfg.H
        return [H(n) for n in ("miniforge3", "miniconda3", "anaconda3", "mambaforge")] + \
               [H("opt", "anaconda3"), H("opt", "miniconda3")]

    def scan_package_caches(self):
        H = self.cfg.H
        cat = "Package caches"
        xdg_cache, _ = self.xdg()
        cargo = os.path.expanduser(os.environ.get("CARGO_HOME", "")) or H(".cargo")
        regen = "safe to delete: re-downloaded when needed"
        entries = [
            ("pip cache", H("Library", "Caches", "pip"), regen),
            ("pip cache (~/.cache)", os.path.join(xdg_cache, "pip"), regen),
            ("uv cache", os.path.join(xdg_cache, "uv"), regen),
            ("npm cache", H(".npm", "_cacache"), regen),
            ("Yarn cache", H("Library", "Caches", "Yarn"), regen),
            ("pnpm store", H("Library", "pnpm", "store"), regen),
            ("Bun cache", H(".bun", "install", "cache"), regen),
            ("nvm download cache", H(".nvm", ".cache"), regen),
            ("node-gyp headers", H("Library", "Caches", "node-gyp"), regen),
            ("Cargo registry downloads", os.path.join(cargo, "registry", "cache"), regen),
            ("Cargo registry sources", os.path.join(cargo, "registry", "src"), regen),
            ("Cargo git checkouts", os.path.join(cargo, "git"), regen),
            ("Homebrew downloads", H("Library", "Caches", "Homebrew"), regen),
            ("Go build cache", H("Library", "Caches", "go-build"), regen),
            ("Go module cache", H("go", "pkg", "mod"), regen),
            ("Gradle caches", H(".gradle", "caches"), regen),
            ("Gradle wrapper downloads", H(".gradle", "wrapper", "dists"), regen),
            ("Maven repository", H(".m2", "repository"), regen),
            ("CocoaPods cache", H("Library", "Caches", "CocoaPods"), regen),
            ("Playwright browsers", H("Library", "Caches", "ms-playwright"), regen),
            ("Puppeteer browsers", H(".cache", "puppeteer"), regen),
        ]
        for base in self.conda_bases():
            if os.path.isdir(base):
                self.claim(base)  # a conda install: only its pkgs and envs are listed
            entries.append((f"conda packages ({os.path.basename(base)})", os.path.join(base, "pkgs"),
                            "conda re-downloads packages"))
        for name, path, note in entries:
            self.add_dir(cat, name, path, notes=[note], min_size=MB)

    # Language versions --------------------------------------------------------------------
    def scan_language_versions(self):
        H = self.cfg.H
        cat = "Language versions"
        _, xdg_data = self.xdg()
        self.add_children(cat, os.path.join(xdg_data, "uv", "python"),
                          lambda n: f"uv Python {n}",
                          notes=["virtual environments built on it stop working until rebuilt"],
                          min_size=MB)
        self.add_children(cat, H(".pyenv", "versions"), lambda n: f"pyenv Python {n}",
                          notes=["or 'pyenv uninstall'; projects pinned to it stop working"],
                          min_size=MB)
        for base in self.conda_bases():
            self.add_children(cat, os.path.join(base, "envs"),
                              lambda n, b=os.path.basename(base): f"conda env {n} ({b})",
                              notes=["or 'conda env remove -n <name>'"], min_size=MB)
        self.add_children(cat, H(".nvm", "versions", "node"), lambda n: f"Node {n} (nvm)",
                          notes=["or 'nvm uninstall'; global npm tools for it go too"],
                          min_size=MB)
        rustup = os.path.expanduser(os.environ.get("RUSTUP_HOME", "")) or H(".rustup")
        self.add_children(cat, os.path.join(rustup, "toolchains"), lambda n: f"Rust {n}",
                          notes=["or 'rustup toolchain uninstall'"], min_size=MB)

    # Extra caches from the config file ---------------------------------------------------------
    def scan_extra_caches(self):
        for c in self.cfg.extra_caches:
            path = self.cfg.expand(c.get("path", ""))
            cat = c.get("category", "Package caches")
            if cat not in CATEGORIES:
                cat = "Package caches"
            self.add_dir(cat, c.get("name") or os.path.basename(path), path,
                         notes=[c.get("note", "added in your config file")], min_size=1)

    # Xcode ------------------------------------------------------------------------------------
    def scan_xcode(self):
        H = self.cfg.H
        cat = "Xcode & simulators"
        dev = H("Library", "Developer")
        xcode = os.path.join(dev, "Xcode")
        self.add_children(cat, os.path.join(xcode, "DerivedData"),
                          lambda n: f"DerivedData {re.sub(r'-[a-z]{20,}$', '', n)}",
                          notes=["Xcode rebuilds it"], min_size=MB)
        self.add_children(cat, os.path.join(xcode, "Archives"), lambda n: f"Archives {n}",
                          notes=["old app builds; keep the ones you may need to resubmit"],
                          min_size=MB)
        for d in listdirs(xcode):
            if d.name.endswith("DeviceSupport"):
                self.add_children(cat, d.path, lambda n, k=d.name: f"{k} {n}",
                                  notes=["recreated when a device with that version connects"],
                                  min_size=MB)
        self.add_dir(cat, "Simulator caches", os.path.join(dev, "CoreSimulator", "Caches"),
                     notes=["safe to delete"], min_size=MB)
        devices = os.path.join(dev, "CoreSimulator", "Devices")
        if os.path.isdir(devices):
            self.claim(devices)
            size, mod, _, _ = dir_stats(devices)
            n = len(listdirs(devices))
            if size >= MB:
                self.info(f"Simulator devices ({n})", devices, size,
                          ["info only: remove old ones with 'xcrun simctl delete unavailable' "
                           "or in Xcode > Window > Devices and Simulators"], mod, category=cat)

    # Editors and app caches -----------------------------------------------------------------
    def scan_editors_and_app_caches(self):
        H = self.cfg.H
        cat = "Editors & app caches"
        close = "quit the editor first"
        for app, label in (("Code", "VS Code"), ("Cursor", "Cursor")):
            base = H("Library", "Application Support", app)
            self.add_dir(cat, f"{label} workspace storage", os.path.join(base, "User", "workspaceStorage"),
                         notes=["saved state for every folder you ever opened; " + close], min_size=MB)
            self.add_dir(cat, f"{label} cached data", os.path.join(base, "CachedData"),
                         notes=["rebuilt by the editor; " + close], min_size=MB)
            self.add_dir(cat, f"{label} cached extension downloads",
                         os.path.join(base, "CachedExtensionVSIXs"), notes=["safe to delete"], min_size=MB)
        self.add_dir(cat, "VS Code extensions", H(".vscode", "extensions"),
                     notes=["removes all extensions; uninstall single ones in the editor instead"],
                     min_size=MB)
        self.add_dir(cat, "Cursor extensions", H(".cursor", "extensions"),
                     notes=["removes all extensions; uninstall single ones in the editor instead"],
                     min_size=MB)
        caches = H("Library", "Caches")
        for e in listdirs(caches):
            if os.path.abspath(e.path) in self.claimed:
                continue
            self.add_dir(cat, f"App cache: {e.name}", e.path,
                         notes=["apps rebuild their caches; quit the app first"],
                         min_size=self.cfg.min["app_cache"])
        self.add_children(cat, H("Library", "Logs"), lambda n: f"Logs: {n}",
                          notes=["old app logs; safe to delete"], min_size=self.cfg.min["app_cache"])

    # Report only ------------------------------------------------------------------------------
    def scan_report_only(self):
        H = self.cfg.H
        trash = H(".Trash")
        if os.path.isdir(trash):
            self.claim(trash)
            size, mod, _, n = dir_stats(trash)
            if size:
                self.info(f"Trash ({n} file{'s' if n != 1 else ''})", trash, size,
                          ["already deleted; empty the Trash in Finder to free the space"], mod)
        backups = H("Library", "Application Support", "MobileSync", "Backup")
        if os.path.isdir(backups):
            self.claim(backups)
            for d in listdirs(backups):
                size, mod, _, _ = dir_stats(d.path)
                if size:
                    self.info(f"iPhone or iPad backup {d.name[:8]}", d.path, size,
                              ["manage in Finder: select the device, then Manage Backups; "
                               "a deleted backup can't be recovered"], mod)
        if sys.platform == "darwin" and self.cfg.home == os.path.expanduser("~"):
            code, out, _ = run(["tmutil", "listlocalsnapshots", "/"], timeout=15)
            snaps = [ln for ln in out.splitlines() if "com.apple.TimeMachine" in ln] if code == 0 else []
            if snaps:
                self.info(f"Time Machine local snapshots ({len(snaps)})", "", 0,
                          ["macOS removes these by itself when space runs low; "
                           "size isn't reported without admin rights"])
            if shutil.which("brew"):
                code, out, _ = run(["brew", "cleanup", "-n"], timeout=120)
                m = re.search(r"free approximately ([\d.]+\s*[KMGT]?B)", out or "")
                if code == 0 and m:
                    self.info("Homebrew old versions and downloads", "", parse_human_size(m.group(1)),
                              ["remove with 'brew cleanup' in Terminal"])

    # Your folders ---------------------------------------------------------------------------------
    def folder_roots(self):
        roots = self.cfg.walk_roots()
        if self.mode == "dups-quick" or (self.ws and self.ws_depth == "quick"):   # the folders where downloads and copies usually pile up
            usual = {os.path.realpath(self.cfg.H(n)) for n in QUICK_DUP_FOLDERS}
            extra = {os.path.realpath(p) for p in self.cfg.extra_roots}
            roots = [r for r in roots if os.path.realpath(r) in usual | extra]
        return roots

    def scan_folders(self):
        lib = os.path.abspath(self.cfg.H("Library"))
        for root in self.folder_roots():
            self.progress(f"Scanning {root}…")
            self.walk(root, lib)
        if self.want("Project leftovers"):
            self.check_projects()

    def walk(self, root, lib):
        cfg = self.cfg
        stack = [root]
        st_ = self.stats
        while stack:
            check_stop()
            d = stack.pop()
            ad = os.path.abspath(d)
            if ad in self.claimed or is_within(ad, lib) or cfg.excluded(ad):
                continue
            try:
                entries = list(os.scandir(d))
            except OSError:
                continue
            st_["folders"] += 1
            st_["files"] += len(entries)
            names = {e.name for e in entries}
            if self.want(COPIES):
                try:
                    self.find_copies(d, entries)
                except Exception as ex:
                    self.errors.append(f"repeated downloads in {d}: {ex}")
            images = {}  # ext -> [[(path, size, mtime)], bytes]
            for e in entries:
                try:
                    st = e.stat(follow_symlinks=False)
                except OSError:
                    continue
                if stat.S_ISLNK(st.st_mode):
                    continue
                name = e.name
                low = name.lower()
                ext = os.path.splitext(low)[1]
                if stat.S_ISDIR(st.st_mode):
                    if name == ".git":
                        if self.want("Report only"):
                            self.check_git(e.path, d)
                        continue
                    if name in SKIP_DIR_NAMES or ext in BUNDLE_EXT:
                        continue
                    if os.path.abspath(e.path) in self.claimed:
                        continue
                    if name == "node_modules" and os.path.basename(d) == "lib":
                        continue  # globally installed npm tools (e.g. ~/.nvm/.../lib/node_modules)
                    kind = self.leftover_kind(e.path, name, names)
                    if kind and not self.want("Project leftovers"):
                        continue
                    if kind:
                        it = self.add_dir("Project leftovers", f"{name} in {os.path.basename(d)}",
                                          e.path, notes=[kind], known=False,
                                          min_size=cfg.min["leftover"])
                        if it:
                            self.projects.setdefault(d, []).append(it)
                        continue
                    if self.is_model_folder(e.path):
                        if not self.want("Other AI models & caches"):
                            continue
                        self.add_dir("Other AI models & caches", f"Model folder {name}", e.path,
                                     notes=["downloaded or converted model weights"],
                                     known=False, min_size=cfg.min["model"])
                        continue
                    if low in RENDER_DIR_NAMES and self.want("Rendered output folders"):
                        self.check_render_dir(e.path, d)
                    stack.append(e.path)
                    continue
                if not stat.S_ISREG(st.st_mode):
                    continue
                if self.collect_dups and st.st_size >= cfg.min["dup"]:
                    self.dup_pool.append((e.path, st))
                size = disk_bytes(st)
                if ext in VIDEO_EXT and size >= cfg.min["video"]:
                    self.add(Item("Videos", name, [e.path], size, st.st_mtime, st.st_atime,
                                  kind="file"))
                elif ext in AUDIO_EXT and size >= cfg.min["audio"]:
                    self.add(Item("Audio", name, [e.path], size, st.st_mtime, st.st_atime,
                                  kind="file"))
                elif ext in ARCHIVE_EXT and size >= cfg.min["archive"]:
                    note = "installer / disk image" if ext in {".dmg", ".pkg", ".iso"} else "archive"
                    self.add(Item("Archives & installers", name, [e.path], size, st.st_mtime,
                                  st.st_atime, kind="file", notes=[note]))
                elif self.is_model_file(name, ext) and size >= cfg.min["model"]:
                    note = "model weights"
                    if ext == ".onnx" and (name + ".json") in names:
                        note = "Piper voice model"
                    elif low.startswith("ggml-"):
                        note = "whisper.cpp / ggml model"
                    self.add(Item("Other AI models & caches", name, [e.path], size,
                                  st.st_mtime, st.st_atime, kind="file", notes=[note]))
                elif ext in IMAGE_EXT:
                    g = images.setdefault(ext, [[], 0])
                    g[0].append((e.path, size, st.st_mtime, st.st_atime))
                    g[1] += size
            for ext, (files, nbytes) in sorted(images.items()):
                label = ext.lstrip(".")
                if len(files) >= 5 and nbytes >= cfg.min["image_batch"]:
                    self.add(Item("Images", f"{len(files)} {label} images in {os.path.basename(d) or d}",
                                  sorted(f[0] for f in files), nbytes, max(f[2] for f in files), None,
                                  kind="group", main=d, extra={"ext": label},
                                  notes=[f"the .{label} files directly in this folder, "
                                         "not other files or subfolders"]))
                else:
                    for p, size, mt, at in files:
                        if size >= cfg.min["image"]:
                            self.add(Item("Images", os.path.basename(p), [p], size, mt, at,
                                          kind="file"))

    # Repeated downloads and copies ------------------------------------------------------------
    def find_copies(self, d, entries):
        """Group files and folders in one folder that are repeated downloads or copies of
        each other: 'pack.zip', 'pack (1).zip', 'pack (2).zip', 'notes copy.txt', 'notes 2.txt'."""
        cands = []
        for e in entries:
            name = e.name
            if name.startswith(".") or name in SKIP_DIR_NAMES:
                continue
            try:
                st = e.stat(follow_symlinks=False)
            except OSError:
                continue
            if stat.S_ISLNK(st.st_mode):
                continue
            is_dir = stat.S_ISDIR(st.st_mode)
            if not is_dir and not stat.S_ISREG(st.st_mode):
                continue
            if is_dir and os.path.abspath(e.path) in self.claimed:
                continue
            cands.append((e, st, is_dir))
        sets = group_copies([(e.name, is_dir) for e, st, is_dir in cands])
        if not sets:
            return
        by_name = {e.name: (e, st, is_dir) for e, st, is_dir in cands}
        for (base, ext, is_dir), members in sets.items():
            self.add_copy_set(d, base, ext, is_dir, [(m, by_name[m[0]]) for m in members])

    def add_copy_set(self, d, base, ext, is_dir, members):
        # members: [((name, index), (entry, stat, is_dir))]; index 0 = the unnumbered original
        rows = []
        for (name, index), (e, st, _) in members:
            if is_dir:
                h = Hist()
                size, mod, opened, _n = dir_stats(e.path, hist=h, limit=200000)
                extra = {"hist": h}
            else:
                size, mod, opened, extra = disk_bytes(st), st.st_mtime, st.st_atime, {}
            added = getattr(st, "st_birthtime", None) or st.st_mtime
            rows.append({"name": name, "index": index, "path": e.path, "size": size, "mod": mod,
                         "opened": opened, "added": added, "extra": extra,
                         "bytes": st.st_size if not is_dir else None})
        rows.sort(key=lambda r: (r["index"], r["added"]))
        has_original = rows[0]["index"] == 0
        ref = rows[0]
        memo = {}
        same_flags = []
        for r in rows[1:]:
            self.stats["step"] = f"comparing copies of {base + ext}"
            same_flags.append(same_contents(ref["path"], r["path"], is_dir, self.hash_cache, memo))
        if all(f is True for f in same_flags):
            status = "identical"
        elif not any(same_flags):
            status = "different"
        elif all(same_flags):
            status = "likely"
        else:
            status = "mixed"
        self.copy_sets += 1
        set_id = self.copy_sets
        label = base + ext
        st_ = self.stats
        st_["copy_sets"] = set_id
        st_["recent_sets"] = (st_["recent_sets"] + [f"{label} ({len(rows)} {'folders' if is_dir else 'files'}, "
                                                    f"{'identical' if status == 'identical' else 'contents differ' if status in ('different', 'mixed') else 'likely identical'})"])[-5:]
        newest = max(rows, key=lambda r: (r["added"], r["index"]))
        for k, r in enumerate(rows):
            notes = []
            if k == 0:
                notes.append("original" if has_original else "first copy (the original is not here)")
            elif same_flags[k - 1] == "likely":
                notes.append("same file names and sizes as " + ("the original" if has_original else ref["name"])
                             + " (too big to compare every byte)")
            elif same_flags[k - 1]:
                notes.append("same contents as " + ("the original" if has_original else ref["name"]))
            else:
                notes.append("different contents from " + ("the original" if has_original else ref["name"])
                             + ": may be a newer version, check before removing")
            if r is newest:
                notes.append("newest")
            ex = dict(r["extra"])
            ex["copyset"] = {"id": set_id, "label": label, "status": status, "count": len(rows),
                             "has_original": has_original, "folder": d, "is_dir": is_dir,
                             "role": "original" if k == 0 and has_original else ("first" if k == 0 else "copy"),
                             "same": True if k == 0 else same_flags[k - 1],
                             "added": r["added"], "order": k}
            self.add(Item(COPIES, r["name"], [r["path"]], r["size"], r["mod"], r["opened"],
                          kind="dir" if is_dir else "file", notes=notes, extra=ex))

    def check_git(self, path, parent):
        size, mod, _, _ = dir_stats(path)
        if size >= self.cfg.min["big_folder"]:
            self.info(f".git in {os.path.basename(parent)}", path, size,
                      ["project history; don't delete it. 'git gc' or 'git lfs prune' in the "
                       "project can shrink it"], mod)

    def check_projects(self):
        """Newest change of each project's own files, leaving out leftovers and .git."""
        skip = {"node_modules", ".venv", "venv", "env", "target", "build", "dist", ".git",
                ".next", ".nuxt", ".turbo", "__pycache__", ".build", ".gradle"}
        for proj, its in self.projects.items():
            _, newest, _, _ = dir_stats(proj, skip_names=skip | {os.path.basename(i.main) for i in its},
                                        limit=20000)
            for it in its:
                it.extra["project"] = proj
                it.extra["project_newest"] = newest

    @staticmethod
    def is_model_file(name, ext):
        if ext in MODEL_EXT:
            return True
        return ext == ".bin" and name.lower().startswith("ggml-")

    @staticmethod
    def leftover_kind(path, name, sibling_names):
        if name in LEFTOVER_NAMES:
            if name == ".gradle" and not ({"build.gradle", "build.gradle.kts", "settings.gradle"} & sibling_names):
                return None
            return LEFTOVER_NAMES[name]
        if os.path.isfile(os.path.join(path, "pyvenv.cfg")):
            return "Python virtual environment (recreate from requirements)"
        if name == "target" and "Cargo.toml" in sibling_names:
            return "Rust build output (cargo rebuilds it)"
        if name in ("build", "dist") and BUILD_MARKERS & sibling_names:
            return "build output (rebuilt by your build)"
        if name == ".build" and "Package.swift" in sibling_names:
            return "Swift build output"
        if name == "DerivedData":
            return "Xcode build output"
        return None

    @staticmethod
    def is_model_folder(path):
        try:
            names = os.listdir(path)
        except OSError:
            return False
        if "config.json" not in names:
            return False
        return any(n.endswith((".safetensors", ".gguf", ".npz")) or
                   (n.endswith(".bin") and n.startswith(("pytorch_model", "model")))
                   for n in names)

    def check_render_dir(self, path, parent):
        h = Hist()
        size, mod, opened, count = dir_stats(path, hist=h)
        media = 0
        for d, _, files in os.walk(path):
            for f in files:
                if os.path.splitext(f)[1].lower() in MEDIA_EXT | IMAGE_EXT:
                    try:
                        media += disk_bytes(os.stat(os.path.join(d, f), follow_symlinks=False))
                    except OSError:
                        pass
        if media >= self.cfg.min["render"]:
            self.add(Item("Rendered output folders",
                          f"{os.path.basename(path)} in {os.path.basename(parent)}", [path],
                          size, mod, opened, kind="dir", extra={"hist": h},
                          notes=[f"{count} files, {human(media)} of it audio/video/images",
                                 "may hold finished videos: check before deleting"]))

    def scan_hidden_folders(self):
        """Top-level hidden folders in home that no other check covered."""
        for e in listdirs(self.cfg.home):
            if not e.name.startswith(".") or e.name in (".Trash",):
                continue
            ap = os.path.abspath(e.path)
            if ap in self.claimed:
                continue
            size, mod, _, _ = dir_stats(ap, skip_paths=self.claimed)
            if size >= self.cfg.min["big_folder"]:
                self.info(f"{e.name} (other files)", ap, size,
                          ["a hidden folder this tool doesn't know; check what made it before "
                           "removing anything"], mod)

    def fill_hists(self):
        for it in self.items:
            if "hist" in it.extra or it.kind in ("docker", "info"):
                continue
            h = Hist()
            for p in it.paths:
                try:
                    st = os.stat(p, follow_symlinks=False)
                except OSError:
                    continue
                if stat.S_ISREG(st.st_mode):
                    h.add(st.st_mtime, disk_bytes(st))
            it.extra["hist"] = h

    # Duplicates ------------------------------------------------------------------------------------
    def find_duplicates(self):
        """Identical files, checked in three passes so most files are read only a little:
        1. same size (no reading), 2. three 64 KB samples (start, middle, end), 3. the whole
        file, only for files whose samples still match. Hard links to one file count once.
        Sets are confirmed by full contents before they are listed; when the scan is
        stopped part way, the sets confirmed so far stay."""
        st_ = self.stats
        st_["step"] = "comparing files of the same size"
        if self.collect_dups:
            cands = list(self.dup_pool)
        else:  # one-area scan: compare that area's files
            cands = []
            for it in self.items:
                if it.kind == "file" and len(it.paths) == 1 and it.category != COPIES:
                    try:
                        cands.append((it.paths[0], os.stat(it.paths[0], follow_symlinks=False)))
                    except OSError:
                        pass
        seen_ino, by_size = set(), {}
        for p, st in cands:
            key = (st.st_dev, st.st_ino)
            if key in seen_ino:
                continue   # another name for a file already counted (a hard link)
            seen_ino.add(key)
            by_size.setdefault(st.st_size, []).append((p, st))
        groups = sorted(((sz, g) for sz, g in by_size.items() if len(g) > 1 and sz > 0),
                        key=lambda x: -x[0] * len(x[1]))
        st_["dup_read_start"] = st_["bytes_read"]
        st_["dup_files"] = sum(len(g) for _, g in groups)
        st_["bytes_to_compare"] = sum(sz * len(g) for sz, g in groups)
        by_path = {}
        for it in self.items:
            if it.kind == "file" and len(it.paths) == 1 and it.category != COPIES:
                by_path[it.paths[0]] = it
        in_group = {}
        for it in self.items:
            if it.kind == "group":
                for p in it.paths:
                    in_group[p] = it
        for sz, g in groups:
            check_stop()
            subs = [g]
            if sz > SAMPLE_MIN:
                by_sample = {}
                for p, st in g:
                    h = cached_hash(self.hash_cache, "sample", p, st)
                    if h:
                        by_sample.setdefault(h, []).append((p, st))
                subs = [x for x in by_sample.values() if len(x) > 1]
                st_["bytes_to_compare"] -= sz * (len(g) - sum(len(x) for x in subs))
            for sub in subs:
                by_full = {}
                for p, st in sub:
                    st_["step"] = "reading " + os.path.basename(p)
                    h = cached_hash(self.hash_cache, "full", p, st)
                    if h:
                        by_full.setdefault(h, []).append((p, st))
                for same in by_full.values():
                    if len(same) > 1:
                        self.add_dup_set(same, by_path, in_group)
            st_["dup_files_done"] += len(g)
        self.dup_status = "done"
        st_["step"] = "duplicates checked"

    def add_dup_set(self, same, by_path, in_group):
        self.dup_sets += 1
        n = self.dup_sets
        same.sort(key=lambda x: x[1].st_mtime)
        its = []
        for p, st in same:
            it = by_path.get(p)
            if it is None:
                it = self.add(Item(DUPS, os.path.basename(p), [p], disk_bytes(st), st.st_mtime,
                                   st.st_atime, kind="file"))
                g = in_group.get(p)
                if g is not None:
                    it.extra["in_group"] = True
                    it.notes.append(f"also part of {g.name}; counted once")
                by_path[p] = it
            its.append(it)
        for k, it in enumerate(its):
            it.dup_group = n
            note = f"duplicate set {n}: {len(its)} identical copies"
            if k == 0:
                note += "; oldest copy"
            it.notes.append(note)
        st_ = self.stats
        st_["sets"] = n
        st_["recent_sets"] = (st_["recent_sets"] + [f"{its[0].name} ({len(its)} copies, {human(its[0].size)} each)"])[-5:]

    # Community scanners -----------------------------------------------------------------------
    def scan_community(self):
        """Run the scanners in the folders named in the settings file. A scanner only finds
        and describes: it returns paths, and Unstuffy measures them and owns every action."""
        for mod in load_scanners(self.cfg, self.errors):
            if self.ws and mod.WORKSPACE != self.ws:
                continue
            check_stop()
            try:
                found = list(mod.scan(ScanContext(self.cfg)) or [])
            except Exception as ex:
                self.errors.append(f"scanner {mod.NAME}: {ex}")
                continue
            for r in found[:2000]:
                if not isinstance(r, dict) or not r.get("path"):
                    continue
                path = os.path.abspath(self.cfg.expand(r["path"]))
                if not any(is_within(path, root) for root in self.cfg.allowed_roots):
                    self.errors.append(f"scanner {mod.NAME}: {path} is outside your home folder; skipped")
                    continue
                notes = [str(n) for n in (r.get("notes") or [])][:5] + [f"found by the {mod.NAME} scanner"]
                extra = {"plugin": mod.NAME, "use": r.get("use"), "get_back": r.get("get_back")}
                name = str(r.get("name") or os.path.basename(path))
                if os.path.isdir(path):
                    self.add_dir(mod.CATEGORY, name, path, notes=notes, extra=extra)
                else:
                    it = self.add_file(mod.CATEGORY, name, path, notes=notes)
                    if it:
                        it.extra.update(extra)

    # The same model file in more than one place ------------------------------------------------
    def model_candidates(self):
        """Model weight files kept by Ollama, Hugging Face (and MLX), LM Studio, plus loose
        model files found in your folders: (path, app, label)."""
        out = {}
        for p, app, label in self.model_files:
            out.setdefault(p, (app, label))
        mn = self.cfg.min["model"]
        hub = self.hf_dir()
        for e in listdirs(hub):
            if not e.name.startswith("models--"):
                continue
            repo = e.name[len("models--"):].replace("--", "/")
            app = "MLX" if "mlx" in repo.lower() else "Hugging Face"
            try:
                blobs = list(os.scandir(os.path.join(e.path, "blobs")))
            except OSError:
                continue
            for b in blobs:
                try:
                    st = b.stat(follow_symlinks=False)
                except OSError:
                    continue
                if stat.S_ISREG(st.st_mode) and st.st_size >= mn:
                    out.setdefault(b.path, (app, repo))
        for root in (self.cfg.H(".lmstudio", "models"), self.cfg.H(".cache", "lm-studio", "models")):
            for pub in listdirs(root):
                for m in listdirs(pub.path):
                    for d, _, files in os.walk(m.path):
                        for f in files:
                            if os.path.splitext(f)[1].lower() not in MODEL_EXT:
                                continue
                            fp = os.path.join(d, f)
                            try:
                                st = os.stat(fp, follow_symlinks=False)
                            except OSError:
                                continue
                            if stat.S_ISREG(st.st_mode) and st.st_size >= mn:
                                out.setdefault(fp, ("LM Studio", f"{pub.name}/{m.name}"))
        for it in self.items:
            if it.category == "Other AI models & caches" and it.kind == "file" and not it.known:
                out.setdefault(it.main, ("Loose file", it.name))
        return out

    def find_model_copies(self):
        """Byte-for-byte identical model files in two or more places (for example the same
        GGUF in Ollama and LM Studio). Report only: nothing is changed. Hard links to one
        file count once. Different formats or quantisations are never matched here."""
        cands = self.model_candidates()
        by_size, seen = {}, set()
        for p, (app, label) in cands.items():
            try:
                st = os.stat(p, follow_symlinks=False)
            except OSError:
                continue
            key = (st.st_dev, st.st_ino)
            if key in seen:
                continue
            seen.add(key)
            by_size.setdefault(st.st_size, []).append((p, st, app, label))
        for sz, g in sorted(by_size.items(), key=lambda x: -x[0]):
            if len(g) < 2:
                continue
            check_stop()
            by_sample = {}
            for row in g:
                h = cached_hash(self.hash_cache, "sample", row[0], row[1])
                if h:
                    by_sample.setdefault(h, []).append(row)
            for sub in by_sample.values():
                if len(sub) < 2:
                    continue
                by_full = {}
                for row in sub:
                    self.stats["step"] = "reading " + os.path.basename(row[0])
                    h = cached_hash(self.hash_cache, "full", row[0], row[1])
                    if h:
                        by_full.setdefault(h, []).append(row)
                for same in by_full.values():
                    if len(same) > 1:
                        self.add_model_set(same)

    def add_model_set(self, same):
        self.model_sets += 1
        n = self.model_sets
        same.sort(key=lambda r: (r[1].st_mtime, r[0]))
        apps = sorted({r[2] for r in same})
        one_disk = len({r[1].st_dev for r in same}) == 1
        for k, (p, st, app, label) in enumerate(same):
            others = [r[2] for j, r in enumerate(same) if j != k]
            notes = [f"identical to the file in {', '.join(sorted(set(others)))}"]
            if not one_disk:
                notes.append("on different disks: can't be merged, only removed")
            deletable = app in ("LM Studio", "Loose file")
            if not deletable:
                notes.append(f"to remove it, remove the {app} model itself")
            self.add(Item(MODEL_SAME, f"{label} · {app}", [p], disk_bytes(st), st.st_mtime,
                          st.st_atime, kind="file", known=app != "Loose file",
                          deletable=deletable, notes=notes,
                          extra={"mset": n, "app": app, "model": label, "apps": apps}))


# ---------------------------------------------------------------------------
# Insights: advice computed from the scan
# ---------------------------------------------------------------------------
MODEL_SIZE_RE = re.compile(r"(?<![\d.])(\d+(?:\.\d+)?)b(?![a-z])")


def model_key(name):
    """A loose identity for a model across apps, e.g. 'llama3.2:3b' and
    'mlx-community/Llama-3.2-3B-Instruct-4bit' -> ('llama3.2', '3b')."""
    s = name.lower().split("/")[-1]
    s = re.sub(r"\.(gguf|safetensors)$", "", s)
    s = re.sub(r"^(meta-|models--)", "", s)
    s = re.sub(r"(?<=[a-z])[-_ ](?=\d)", "", s)
    fam = re.match(r"[a-z]+\d*(?:\.\d+)?", s)
    size = MODEL_SIZE_RE.search(s)
    if not fam or not size:
        return None
    return fam.group(0), size.group(1) + "b"


def pretty_model(key):
    fam, size = key
    m = re.match(r"([a-z]+)(.*)", fam)
    return f"{m.group(1).capitalize()} {m.group(2)} {size.upper()}".replace("  ", " ")


def runtime_of(it):
    if it.category == "Ollama models" and it.kind == "ollama":
        return "Ollama"
    if it.category == "LM Studio models":
        return "LM Studio"
    if it.category == "Hugging Face / MLX models" and it.extra.get("repo_kind") == "models":
        return "MLX" if "MLX model" in it.notes else "Hugging Face"
    if it.category == "Other AI models & caches" and it.main.lower().endswith(".gguf"):
        return "GGUF file"
    return None


def place_short(path, home):
    home = home.rstrip("/")
    return "~" + path[len(home):] if path == home or path.startswith(home + "/") else path


def ago_words(t, now):
    days = (now - t) / 86400
    if days < 60:
        return f"{int(days)} days ago"
    if days < 730:
        return f"{int(days / 30)} months ago"
    return f"{days / 365:.1f} years ago"


def glob_dirs(pattern_dir, prefix):
    out = []
    for e in listdirs(pattern_dir):
        if e.name.startswith(prefix):
            out.append(e.path)
    return out


def build_insights(sc):
    cfg = sc.cfg
    H, S = cfg.H, cfg.S
    items = sc.items
    now = time.time()
    out = []

    def add(id_, title, lines, size=0, item_ids=(), commands=(), tone="tip"):
        out.append({"id": id_, "title": title, "lines": list(lines), "size": int(size),
                    "size_h": human(size) if size else "", "item_ids": list(item_ids),
                    "commands": list(commands), "tone": tone})

    # 1. The same model kept by several apps -------------------------------------------------
    groups = {}
    for it in items:
        rt = runtime_of(it)
        if not rt:
            continue
        key = model_key(it.extra.get("repo") or it.name)
        if key:
            groups.setdefault(key, []).append((rt, it))
    multi = {k: v for k, v in groups.items() if len({rt for rt, _ in v}) > 1}
    if multi:
        lines, ids, save = [], [], 0
        for key, v in sorted(multi.items(), key=lambda kv: -sum(i.size for _, i in kv[1])):
            parts = ", ".join(f"{rt} {human(i.size)}" for rt, i in sorted(v, key=lambda x: -x[1].size))
            lines.append(f"{pretty_model(key)}: {parts}")
            ids += [i.id for _, i in v]
            save += sum(i.size for _, i in v) - max(i.size for _, i in v)
        lines.append("Keep each model in the app you use most. MLX copies are for MLX tools; "
                     "GGUF copies are for Ollama, LM Studio and llama.cpp.")
        add("same-model", f"{len(multi)} model{'s' if len(multi) > 1 else ''} downloaded in more "
            "than one app", lines, save, ids, tone="save")

    # 2. The very same weights file twice (byte-identical size) -------------------------------
    same = []
    for it in items:
        if runtime_of(it) not in ("LM Studio", "GGUF file") and not it.name.startswith("GPT4All"):
            continue
        files = it.paths if it.kind == "file" else [
            os.path.join(d, f) for d, _, fs in os.walk(it.main) for f in fs if f.endswith(".gguf")]
        for f in files:
            try:
                sz = os.stat(f).st_size
            except OSError:
                continue
            k1 = model_key(os.path.basename(f))
            names = [n for n in sc.ollama_blobs.get(sz, [])
                     if not (k1 and model_key(n) and model_key(n) != k1)]
            if names:
                same.append((it, os.path.basename(f), sz, names))
    if same:
        add("same-file", "The same model file stored twice",
            [f"{fn} ({human(sz)}) matches Ollama's {', '.join(sorted(set(ms)))} to the byte"
             for _, fn, sz, ms in same] +
            ["Ollama keeps its own copy of every model it imports, so the GGUF file outside Ollama "
             "can go if you only run it in Ollama."],
            sum(sz for _, _, sz, _ in same), [it.id for it, *_ in same], tone="save")

    # 3. Duplicate tools ------------------------------------------------------------------------
    def item_names(prefix):
        return [i for i in items if i.category == "Language versions" and i.name.startswith(prefix)]

    py = []
    for label, its in (("uv", item_names("uv Python")), ("pyenv", item_names("pyenv Python"))):
        if its:
            py.append(f"{label}: {len(its)} version{'s' if len(its) > 1 else ''} ({human(sum(i.size for i in its))})")
    conda = [b for b in sc.conda_bases() + [S("opt", "anaconda3"), S("opt", "miniconda3")]
             if os.path.isdir(os.path.join(b, "bin"))]
    if conda:
        py.append("conda: " + ", ".join(c.replace(cfg.home, "~") for c in conda))
    brew_py = glob_dirs(S("opt", "homebrew", "Cellar"), "python@") + glob_dirs(S("usr", "local", "Cellar"), "python@")
    if brew_py:
        py.append("Homebrew: " + ", ".join(os.path.basename(p) for p in brew_py))
    fw = [d.name for d in listdirs(S("Library", "Frameworks", "Python.framework", "Versions"))
          if d.name != "Current"]
    if fw:
        py.append("python.org installers: " + ", ".join(fw))
    n_py = len(item_names("uv Python")) + len(item_names("pyenv Python")) + len(conda) + len(brew_py) + len(fw)
    if n_py >= 3 and len(py) >= 2:
        add("pythons", f"{n_py} Python installs from {len(py)} different tools", py + [
            "Pick one tool to manage Python versions (uv or pyenv, for example) and remove "
            "versions no project uses. Projects' virtual environments point at a specific install."],
            sum(i.size for i in item_names("uv Python") + item_names("pyenv Python")),
            [i.id for i in item_names("uv Python") + item_names("pyenv Python")])

    node = []
    nvm = item_names("Node ")
    if nvm:
        node.append(f"nvm: {len(nvm)} versions ({human(sum(i.size for i in nvm))})")
    brew_node = glob_dirs(S("opt", "homebrew", "Cellar"), "node") + glob_dirs(S("usr", "local", "Cellar"), "node")
    if brew_node:
        node.append("Homebrew: " + ", ".join(os.path.basename(p) for p in brew_node))
    volta = listdirs(H(".volta", "tools", "image", "node"))
    if volta:
        node.append(f"Volta: {len(volta)} versions")
    n_node = len(nvm) + len(brew_node) + len(volta)
    if n_node >= 3:
        add("nodes", f"{n_node} Node.js installs", node + [
            "Keep one version manager and the versions your projects need ('.nvmrc' or "
            "'engines' in package.json say which)."], sum(i.size for i in nvm), [i.id for i in nvm])

    cont = []
    if os.path.isdir(S("Applications", "Docker.app")) or any(i.name.startswith("Docker Desktop") for i in items):
        cont.append("Docker Desktop")
    if os.path.isdir(S("Applications", "OrbStack.app")) or any(i.name.startswith("OrbStack") for i in items):
        cont.append("OrbStack")
    if os.path.isdir(H(".colima")):
        cont.append("Colima")
    if os.path.isdir(H(".local", "share", "containers", "podman")):
        cont.append("Podman")
    if len(cont) > 1:
        csize = sum(i.size for i in items if i.category == "Docker & containers" and i.kind == "info")
        add("containers", f"{len(cont)} container tools: {', '.join(cont)}",
            ["Each keeps its own virtual disk with its own copies of images.",
             "Using one of them, and removing the others' images and disks, saves the most."],
            csize, tone="tip")

    disk = [i for i in items if i.category == "Docker & containers" and i.kind == "info"
            and i.name.startswith(("Docker Desktop disk", "OrbStack disk"))]
    images = [i for i in items if i.kind == "docker"]
    if disk and sum(i.size for i in disk) >= GB:
        lines = [f"{i.name}: {human(i.size)} on disk" for i in disk]
        if images:
            lines.append(f"{len(images)} image{'s' if len(images) != 1 else ''} listed in Docker & containers; "
                         "tick the ones you don't need and they're removed with 'docker rmi'.")
        elif sc.docker_status:
            lines.append(f"Images weren't listed because {sc.docker_status}.")
        lines += ["The disk file only shrinks when images, containers or build cache inside it are removed. "
                  "Docker Desktop must be running for these commands, and the prune commands can't be undone. "
                  "Docker says it can take a few minutes for the space to come back."]
        add("docker", "Docker's disk and how to shrink it", lines, sum(i.size for i in disk),
            [i.id for i in images], DOCKER_COMMANDS, tone="tip")

    apps = sorted({runtime_of(i) for i in items if runtime_of(i)} - {"GGUF file"})
    if len(apps) >= 3:
        add("model-apps", f"Models kept by {len(apps)} apps: {', '.join(apps)}",
            ["Each app downloads and stores its own copy. One shared models folder "
             "(see the folder layout below) keeps them in one place you can check."])

    # 4. Projects you haven't touched ---------------------------------------------------------
    stale = {}
    for it in items:
        t = it.extra.get("project_newest")
        if it.category == "Project leftovers" and t and now - t > 180 * 86400:
            stale.setdefault(it.extra["project"], []).append(it)
    if stale:
        lines = []
        for proj, its in sorted(stale.items(), key=lambda kv: -sum(i.size for i in kv[1])):
            t = its[0].extra["project_newest"]
            lines.append(f"{os.path.basename(proj)}: {', '.join(os.path.basename(i.main) + ' ' + human(i.size) for i in its)}"
                         f", last change {ago_words(t, now)}")
        allits = [i for its in stale.values() for i in its]
        n = len(stale)
        add("stale-projects", f"{n} project{'s' if n > 1 else ''} unchanged for 6+ months still "
            f"{'hold their' if n > 1 else 'holds its'} packages", lines + [
                "These folders are rebuilt with one install command when you come back to the project."],
            sum(i.size for i in allits), [i.id for i in allits], tone="save")

    # 5. Caches that grow back ------------------------------------------------------------------
    prune = {"pip cache": "pip cache purge", "uv cache": "uv cache clean",
             "npm cache": "npm cache clean --force", "Homebrew downloads": "brew cleanup",
             "Yarn cache": "yarn cache clean", "pnpm store": "pnpm store prune",
             "Go build cache": "go clean -cache", "Go module cache": "go clean -modcache"}
    caches = [i for i in items if i.category == "Package caches"]
    if caches:
        cmds = sorted({prune[i.name] for i in caches if i.name in prune})
        if any(i.name.startswith("conda packages") for i in caches):
            cmds.append("conda clean --all")
        add("caches", f"Package caches: {human(sum(i.size for i in caches))} that grows back",
            ["They refill as you install packages, so clearing them every few months is enough.",
             "Each tool's own command cleans it safely:"], sum(i.size for i in caches),
            [i.id for i in caches], cmds)

    # 6. Media in many places + Downloads -----------------------------------------------------------
    def place(p):
        rel = os.path.relpath(p, cfg.home)
        if rel.startswith(".."):
            return p
        segs = rel.split(os.sep)
        return "~/" + "/".join(segs[:2]) if len(segs) > 2 else "~/" + segs[0]

    media = {}
    for it in items:
        if it.category in ("Videos", "Audio", "Images", "Rendered output folders"):
            media.setdefault(it.category, {}).setdefault(place(it.main), 0)
            media[it.category][place(it.main)] += it.size
    spread = []
    for cat in ("Videos", "Audio", "Images"):
        places = media.get(cat, {})
        if len(places) >= 3:
            top = sorted(places.items(), key=lambda kv: -kv[1])[:4]
            spread.append(f"{cat}: {human(sum(places.values()))} in {len(places)} folders "
                          f"({', '.join(p for p, _ in top)}{'…' if len(places) > 4 else ''})")
    downloads = [i for i in items if i.deletable and is_within(i.main, H("Downloads"))]
    installers = [i for i in items if i.category == "Archives & installers"
                  and i.main.lower().endswith((".dmg", ".pkg", ".iso", ".xip"))]
    if spread:
        add("media-spread", "Your media is spread over many folders", spread + [
            "Use Move on the Items tab to gather each project's finished videos, audio and "
            "images into one folder (see the layout below)."], tone="tip")
    if downloads:
        dl_inst = [i for i in installers if is_within(i.main, H("Downloads")) and i.deletable]
        add("downloads", f"Downloads holds {human(sum(i.size for i in downloads))} in {len(downloads)} items",
            [f"Installers (.dmg, .pkg, .iso, .xip): {human(sum(i.size for i in dl_inst))} in "
             f"{len(dl_inst)} file{'s' if len(dl_inst) != 1 else ''}; once an app is installed "
             "you rarely need its installer. 'Select these' picks only these." if dl_inst else "No installers found.",
             "The rest can include files you want to keep, so none of it is suggested as a whole.",
             "Treat Downloads as an inbox: move what you keep somewhere else, then clear the rest."],
            sum(i.size for i in dl_inst), [i.id for i in dl_inst], tone="save" if dl_inst else "info")

    # 7. Identical files ------------------------------------------------------------------------------
    sets, extra, safe, project = dup_summary(items)
    partial = sc.dup_status == "partial"
    if sets:
        big = sorted(sets.values(), key=lambda v: -(sum(i.size for i in v) - max(i.size for i in v)))
        pdirs = sorted({place_short(os.path.dirname(i.main), cfg.home) for i in project})
        add("duplicates", f"{len(sets)} set{'s' if len(sets) > 1 else ''} of identical files"
            + (" so far (scan stopped early)" if partial else ""),
            [f"{v[0].name}: {len(v)} copies of {human(v[0].size)}" for v in big[:6]] +
            (["The scan was stopped before every file was compared, so there may be more."] if partial else []) +
            ["Up to this much: copies on the same APFS disk may already share space."] +
            ([f"'Select these' picks {len(safe)} extra cop{'y' if len(safe) == 1 else 'ies'} in Downloads, "
              "Desktop or next to the copy that stays."] if safe else []) +
            ([f"{len(project)} other cop{'y is' if len(project) == 1 else 'ies are'} inside app or project "
              f"folders ({', '.join(pdirs[:2])}{'…' if len(pdirs) > 2 else ''}). They aren't selected: an app may "
              "expect them there. Check them yourself, or use Merge, which keeps every path working."] if project else []),
            extra, [i.id for i in safe], tone="save")
    elif sc.dup_status == "not_checked":
        add("dups-not-checked", "Duplicates weren't checked in this scan",
            ["This scan didn't compare files, so it can't say whether you have duplicates.",
             "Scan duplicates checks your folders for identical files and repeated downloads; "
             "it doesn't need a full scan first."], tone="info")
    elif partial:
        add("dups-partial", "No identical files found before the scan was stopped",
            ["The scan was stopped before every file was compared. Scan duplicates again to finish."],
            tone="info")

    # 7b. Repeated downloads and copies ------------------------------------------------------------
    csets = {}
    for it in items:
        cs = it.extra.get("copyset")
        if cs:
            csets.setdefault(cs["id"], []).append(it)
    if csets:
        ident = [v for v in csets.values() if v[0].extra["copyset"]["status"] == "identical"]
        differ = len(csets) - len(ident)
        extra_ident = [i for v in ident for i in sorted(v, key=lambda x: x.extra["copyset"]["order"])[1:]]
        lines = []
        for v in sorted(csets.values(), key=lambda v: -sum(i.size for i in v))[:6]:
            cs = v[0].extra["copyset"]
            word = {"identical": "all identical", "different": "contents differ",
                    "mixed": "some differ"}[cs["status"]]
            lines.append(f"{cs['label']} in {place_short(cs['folder'], sc.cfg.home)}: "
                         f"{len(v)} copies, {human(sum(i.size for i in v))}, {word}")
        if differ:
            lines.append(f"{differ} set{'s' if differ > 1 else ''} hold different contents: a later "
                         "download may be a newer version, so compare before removing.")
        if extra_ident:
            lines.append("'Select these' picks the extra copies in the identical sets only and keeps "
                         "the original (or first copy) of each.")
        lines.append("On the Items tab, each set has buttons to keep the newest or the original "
                     "and select the rest.")
        add("copies", f"{len(csets)} set{'s' if len(csets) > 1 else ''} of repeated downloads and copies",
            lines, sum(i.size for i in extra_ident), [i.id for i in extra_ident],
            tone="save" if extra_ident else "tip")

    # 8. Space only you (or macOS) can free --------------------------------------------------------------
    infos = [i for i in items if i.kind == "info" and i.category == "Report only"]
    if infos:
        add("report-only", "Space this tool shows but doesn't remove",
            [f"{i.name}: {human(i.size) if i.size else 'size not reported'}. {i.notes[0] if i.notes else ''}"
             for i in sorted(infos, key=lambda x: -x.size)], sum(i.size for i in infos), tone="info")

    # 9. A folder layout that keeps this from piling up again -------------------------------------------
    if sc.mode == "full":
        model_places = sorted({runtime_of(i) for i in items if runtime_of(i)})
        mtotal = sum(i.size for i in items if runtime_of(i))
        lines = [
            "~/Developer/<project>/: code only. node_modules, .venv and build output live inside "
            "each project and can be removed when a project goes quiet.",
            "~/Media/<project>/video, audio, images/: finished outputs, one place per project. "
            "Drafts and renders go in <project>/renders and get cleared after publishing.",
            f"~/Models/: one home for models{f' (now {human(mtotal)} across {len(model_places)} apps)' if model_places else ''}. "
            "Set HF_HOME=~/Models/huggingface for Hugging Face and MLX, OLLAMA_MODELS=~/Models/ollama "
            "for Ollama (for the Mac app: launchctl setenv, then restart it), and point LM Studio's "
            "models folder at ~/Models/lmstudio in My Models.",
            "~/Downloads/: an inbox only. Move what you keep, delete the rest weekly.",
            "~/Archive/<year>/: finished projects you want to keep but not see every day.",
        ]
        add("layout", "A folder layout that keeps this tidy", lines, tone="info",
            commands=["mkdir -p ~/Developer ~/Media ~/Models ~/Archive"])
    return out


# ---------------------------------------------------------------------------
# A personal summary: what this Mac's space is mostly, and the best things to free first
# ---------------------------------------------------------------------------
MODEL_CATS = {"Ollama models", "Hugging Face / MLX models", "LM Studio models", "Other AI models & caches"}
MEDIA_CATS = {"Videos", "Audio", "Images", "Rendered output folders"}
MEDIA_TYPES = {e.lstrip(".") for e in VIDEO_EXT | AUDIO_EXT | IMAGE_EXT}


def kind_of(it):
    """models | media | dev (caches, tools, leftovers) | other (archives, plain duplicates)."""
    if it.category in MODEL_CATS:
        return "models"
    if it.category in MEDIA_CATS:
        return "media"
    if it.category in (DUPS, COPIES):
        return "media" if it.type_label() in MEDIA_TYPES else "other"
    if it.category == "Archives & installers":
        return "other"
    return "dev"


PRIVATE_FOLDERS = ("Desktop", "Documents", "Downloads", "Movies", "Music", "Pictures")
INBOX_FOLDERS = ("Downloads", "Desktop", ".Trash")
WEIGHT_EXT = (".safetensors", ".bin", ".gguf", ".npz", ".pt", ".pth", ".ckpt", ".onnx", ".h5",
              ".msgpack", ".mlmodel", ".tflite", ".pb")


def has_weights(path, limit=20000):
    """Whether a Hugging Face model folder holds weights. A folder whose snapshot lists only
    settings files (config.json, tokenizer files) and has no big blob is a partial or cancelled
    download, however big the model's name says it is. Without a snapshot we can't tell, so
    the answer is yes."""
    snaps = os.path.join(path, "snapshots")
    if not os.path.isdir(snaps):
        return True
    n, seen = 0, False
    for d, dirs, files in os.walk(path):
        for f in files:
            n += 1
            if n > limit or f.lower().endswith(WEIGHT_EXT):
                return True
            if d.startswith(snaps):
                seen = True
            try:
                if os.lstat(os.path.join(d, f)).st_size >= 20 * MB:
                    return True
            except OSError:
                pass
    return not seen


def in_inbox(cfg, path):
    return any(is_within(path, cfg.H(f)) for f in INBOX_FOLDERS)


def mark_dup_roles(cfg, items):
    """For each set of identical files, pick the copy to keep and say which extra copies are
    safe to suggest. Keep the oldest copy outside Downloads and Desktop (where an app or a
    project may use it); suggest only extra copies in Downloads, Desktop or the keeper's own
    folder. Copies inside other folders (an app's job folders, a project's footage) are left
    for the person to decide: an app may expect them there."""
    sets = {}
    for it in items:
        it.extra.pop("dup_role", None)
        if it.dup_group:
            sets.setdefault(it.dup_group, []).append(it)
    for members in sets.values():
        if len(members) < 2:
            continue
        members.sort(key=lambda i: (i.modified or 0, i.main))
        outside = [i for i in members if not in_inbox(cfg, i.main)]
        keep = outside[0] if outside else members[0]
        keep.extra["dup_role"] = "keep"
        kdir = os.path.dirname(keep.main)
        for i in members:
            if i is keep:
                continue
            i.extra["dup_role"] = "safe" if (in_inbox(cfg, i.main) or os.path.dirname(i.main) == kdir) else "project"
    names = {}
    for it in items:
        cs = it.extra.get("copyset")
        if cs and cs.get("status") == "identical":
            names.setdefault(cs["id"], []).append(it)
    for members in names.values():   # same-folder copies: (1), (2)... beside the first one
        if len(members) < 2 or any(i.extra.get("dup_role") for i in members):
            continue
        members.sort(key=lambda i: i.extra["copyset"].get("order", 0))
        members[0].extra["dup_role"] = "keep"
        for i in members[1:]:
            i.extra["dup_role"] = "safe"


def dup_summary(items):
    """One count of identical files for the page, the insights and the command line: sets of
    two or more, and what keeping one copy of each could free (up to: copies on APFS may already
    share space)."""
    sets, names = {}, {}
    for it in items:
        if it.dup_group:
            sets.setdefault(it.dup_group, []).append(it)
        cs = it.extra.get("copyset")
        if cs and cs.get("status") == "identical":
            names.setdefault("n%s" % cs["id"], []).append(it)
    covered = [{i.main for i in v} for v in names.values() if len(v) >= 2]
    sets = {k: v for k, v in sets.items()
            if len(v) >= 2 and not any({i.main for i in v} <= c for c in covered)}
    sets.update({k: v for k, v in names.items() if len(v) >= 2})
    extra = sum(sum(i.size for i in v) - max(i.size for i in v) for v in sets.values())
    safe = [i for v in sets.values() for i in v if i.extra.get("dup_role") == "safe"]
    project = [i for v in sets.values() for i in v if i.extra.get("dup_role") == "project"]
    return sets, extra, safe, project


def denied_folders(home):
    """Usual folders that macOS didn't let this scan read (they need Full Disk Access or a
    one-time Allow for the app running Unstuffy). They were skipped, so their files are missing."""
    out = []
    for name in PRIVATE_FOLDERS:
        p = os.path.join(home, name)
        if os.path.isdir(p):
            try:
                os.listdir(p)
            except PermissionError:
                out.append(name)
            except OSError:
                pass
    return out


def counted(items):
    """Removable items, each piece of disk once: nothing inside a listed folder, no second
    listing of the same path (repeated downloads and duplicates that are also listed elsewhere)."""
    dirs = sorted({i.main.rstrip("/") + "/" for i in items if i.kind == "dir" and i.deletable})
    seen, out = set(), []
    for it in sorted(items, key=lambda i: i.category in (DUPS, COPIES)):
        if not it.deletable or it.main in seen or it.extra.get("in_group"):
            continue
        if any(it.main.startswith(d) and it.main + "/" != d for d in dirs):
            continue
        seen.add(it.main)
        out.append(it)
    return out


def build_profile(sc, now=None):
    now = now or time.time()
    its = counted(sc.items)
    by = {"models": 0, "media": 0, "dev": 0, "other": 0}
    for it in its:
        by[kind_of(it)] += it.size
    total = sum(by.values())
    old = sum(i.size for i in its if i.modified and now - i.modified > 180 * DAY)
    m, md = by["models"], by["media"]
    if not total:
        lean = "none"
    elif m and m >= 1.5 * md and m >= by["dev"] * 0.5:
        lean = "models"
    elif md and md >= 1.5 * m and md >= by["dev"] * 0.5:
        lean = "media"
    elif (m or md) and m + md >= 0.25 * by["dev"]:
        lean = "both"
    else:
        lean = "dev"
    ids_of = {x["id"]: x for x in sc.insights}
    picks = []

    def pick(key, title, why, chosen):
        chosen = [i for i in chosen if i.deletable and not i.extra.get("protected") and use_of(i)]
        size = sum(i.size for i in counted(chosen))
        if size > 0:
            picks.append({"key": key, "title": title, "why": why, "size": size, "size_h": human(size),
                          "item_ids": [i.id for i in chosen]})
    by_id = {i.id: i for i in sc.items}
    for key, title, why in (
            ("duplicates", "Extra copies of identical files",
             "Only copies in Downloads, Desktop or beside the copy that stays. Copies inside app "
             "or project folders aren't included."),
            ("same-model", "The same model kept in two apps",
             "Keep it in the app you use most; the other copy can be downloaded again."),
            ("stale-projects", "Packages in projects you haven't touched for 6 months",
             "node_modules, .venv and build output come back with one install command.")):
        if key in ids_of:
            pick(key, title, why, [by_id[i] for i in ids_of[key]["item_ids"] if i in by_id])
    pick("caches", "Package caches", "pip, uv, npm, Homebrew and others download these again when needed.",
         [i for i in sc.items if i.category == "Package caches"])
    pick("old-models", "Models not changed in 6 months",
         "By file date: apps don't record when a model was last used. They can be downloaded again.",
         [i for i in sc.items if i.category in MODEL_CATS and i.modified and now - i.modified > 180 * DAY])
    pick("old-renders", "Render and export folders older than a month",
         "Check they hold nothing you still need before removing them.",
         [i for i in sc.items if i.category == "Rendered output folders" and i.modified and now - i.modified > 30 * DAY])
    picks.sort(key=lambda x: -x["size"])
    ws = {k: 0 for k in WS_KEYS}
    for it in its:
        ws[ws_of(it)] += it.size
    heads = workspace_headlines(sc, its, now)
    order = sorted((k for k in WS_KEYS if ws[k]), key=lambda k: -ws[k])
    return {"lean": lean, "by_kind": by, "total": total, "untouched": old,
            "free_first": picks[:3], "ws": ws, "ws_head": heads,
            "suggest_ws": order[0] if order else None, "same": same_summary(sc)}


def same_summary(sc):
    """What keeping one copy of each identical file would free: model files kept in several
    apps and other identical files, counted the same way on the page and in the command line."""
    msets = {}
    for it in sc.items:
        if it.extra.get("mset"):
            msets.setdefault(it.extra["mset"], []).append(it)
    m = sum(sum(i.size for i in sorted(v, key=lambda i: -i.size)[1:]) for v in msets.values())
    dsets, d, _, _ = dup_summary(sc.items)
    return {"model_sets": len(msets), "model_free": m, "file_sets": len(dsets), "file_free": d,
            "files_checked": sc.dup_status, "total": m + d}


def workspace_headlines(sc, its, now):
    """One finding worth a look in each workspace."""
    out = {}
    msets = {}
    for it in sc.items:
        if it.extra.get("mset"):
            msets.setdefault(it.extra["mset"], []).append(it)
    same = sum(sum(i.size for i in m[1:]) for m in msets.values())
    if same:
        out["ai"] = f"{human(same)} identical across apps"
    elif sc.variants:
        out["ai"] = f"{len(sc.variants)} model{'s' if len(sc.variants) != 1 else ''} kept in two apps as different files"
    old_models = sum(i.size for i in its if ws_of(i) == "ai" and i.modified and now - i.modified > 180 * DAY)
    if "ai" not in out and old_models:
        out["ai"] = f"{human(old_models)} of models unchanged for 6 months"
    if sc.versions:
        out["creator"] = f"{len(sc.versions)} version group{'s' if len(sc.versions) != 1 else ''} to review"
    else:
        old_media = sum(i.size for i in its if ws_of(i) == "creator" and i.modified and now - i.modified > 180 * DAY)
        if old_media:
            out["creator"] = f"{human(old_media)} unchanged for 6 months"
    gone = [i for i in its if i.category == "Language versions" and "project folder is gone" in " ".join(i.notes)]
    stale = sum(i.size for i in its if i.category == "Project leftovers" and i.modified and now - i.modified > 180 * DAY)
    caches = sum(i.size for i in its if i.category == "Package caches")
    if gone:
        out["developer"] = f"{len(gone)} environments whose project is gone"
    elif stale:
        out["developer"] = f"{human(stale)} in projects untouched for 6 months"
    elif caches:
        out["developer"] = f"{human(caches)} of package caches"
    inst = sum(i.size for i in its if i.category == "Archives & installers" and "installer" in " ".join(i.notes))
    dups = sum(i.size for i in its if i.dup_group and i.category == DUPS)
    if inst:
        out["general"] = f"{human(inst)} of installers"
    elif dups:
        out["general"] = f"{human(dups)} in duplicate copies"
    unknown = sum(i.size for i in sc.items if use_of(i) is None and i.size)
    if unknown:
        out["unknown"] = human(unknown)
    return out


def model_label(it):
    if not runtime_of(it):
        return None
    k = model_key(it.extra.get("model") or it.name)
    return pretty_model(k) if k else None


# ---------------------------------------------------------------------------
# Scan history: a small local file so the page can show growth and space freed
# ---------------------------------------------------------------------------
HISTORY_MAX = 200


def read_history(cfg):
    if not cfg.history:
        return []
    try:
        with open(cfg.history_path()) as fh:
            h = json.load(fh)
        return [e for e in h if isinstance(e, dict)][-HISTORY_MAX:] if isinstance(h, list) else []
    except (OSError, ValueError):
        return []


def add_history(cfg, entry):
    if not cfg.history:
        return
    h = read_history(cfg) + [entry]
    p = cfg.history_path()
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        tmp = p + ".tmp"
        with open(tmp, "w") as fh:
            json.dump(h[-HISTORY_MAX:], fh)
        os.replace(tmp, p)
    except OSError:
        pass


def clear_history(cfg):
    try:
        os.remove(cfg.history_path())
        return True
    except FileNotFoundError:
        return True
    except OSError:
        return False


# ---------------------------------------------------------------------------
# Repeated downloads and copies: name patterns and content checks
# ---------------------------------------------------------------------------
# Browsers and Finder add these when a name is taken. "Strong" endings are almost never part
# of a real name, so they group even when the unnumbered original is gone. "Weak" endings
# ("report 2", "pack-2") are also ordinary names ("Chapter 2", "report-2026"), so they group
# only when the unnumbered original sits in the same folder.
STRONG_COPY_RES = [re.compile(r"^(.+?) ?\((\d{1,3})\)$"),       # pack (1)  pack(1)  (Chrome, Firefox)
                   re.compile(r"^(.+?) copy(?: (\d{1,3}))?$")]     # pack copy  pack copy 2  (Finder)
WEAK_COPY_RES = [(re.compile(r"^(.+?) (\d{1,2})$"), 2, 50),        # pack 2  (Finder, newer macOS)
                 (re.compile(r"^(.+?)-(\d{1,2})$"), 1, 20)]        # pack-1  (some browsers)
DOUBLE_EXT = (".tar.gz", ".tar.bz2", ".tar.xz", ".tar.zst")


def split_ext(name, is_dir):
    if is_dir:
        return name, ""
    low = name.lower()
    for dx in DOUBLE_EXT:
        if low.endswith(dx) and len(name) > len(dx):
            return name[:-len(dx)], name[-len(dx):]
    stem, ext = os.path.splitext(name)
    return (stem, ext) if stem else (name, "")


def copy_marker(stem):
    """('pack', n, strong) when stem ends in a copy marker, else None. n counts from 1."""
    for rx in STRONG_COPY_RES:
        m = rx.match(stem)
        if m and m.group(1).strip():
            n = int(m.group(2)) if m.group(2) else 1
            return m.group(1), n, True
    for rx, lo, hi in WEAK_COPY_RES:
        m = rx.match(stem)
        if m and m.group(1).strip() and lo <= int(m.group(2)) <= hi:
            return m.group(1), int(m.group(2)), False
    return None


def group_copies(entries):
    """entries: [(name, is_dir)] in one folder. Returns {(base, ext, is_dir): [(name, index)]}
    with index 0 for the unnumbered original; only sets of two or more."""
    present = {}
    for name, is_dir in entries:
        stem, ext = split_ext(name, is_dir)
        present[(stem.lower(), ext.lower(), is_dir)] = name
    sets = {}
    for name, is_dir in entries:
        stem, ext = split_ext(name, is_dir)
        base, index, seen = stem, 0, 0
        while seen < 4:  # "pack (1) (1)" reduces to "pack"
            mk = copy_marker(base)
            if not mk or mk[1] < 1:
                break
            if not mk[2] and (mk[0].lower(), ext.lower(), is_dir) not in present:
                break  # weak ending and no original: an ordinary name like "Chapter 2"
            base, seen = mk[0], seen + 1
            index = index or mk[1]
        if seen == 0:
            continue
        key = (base.lower(), ext.lower(), is_dir)
        sets.setdefault(key, {"base": base, "ext": ext, "members": []})["members"].append((name, index))
    out = {}
    for key, g in sets.items():
        orig = present.get(key)
        members = list(g["members"])
        if orig:
            members.append((orig, 0))
            base = split_ext(orig, key[2])[0]
        else:
            base = g["base"]
        if len(members) >= 2:
            out[(base, g["ext"] if not orig else split_ext(orig, key[2])[1], key[2])] = sorted(members, key=lambda m: m[1])
    return out


def same_contents(a, b, is_dir, cache=None, memo=None, max_bytes=GB):
    """Do two files, or two folders, hold the same contents? True, False, or "likely" for
    folders too big to read in full whose file names, sizes and samples all match.
    Cheap checks come first: size (or each folder's names and sizes), then small samples,
    and contents are read in full only when those match."""
    memo = {} if memo is None else memo

    def sig(p, level):
        k = (p, level)
        if k not in memo:
            memo[k] = content_signature(p, is_dir, level, cache)
        return memo[k]
    for level in (0, 1):
        x = sig(a, level)
        if x is None or x != sig(b, level):
            return False
    if is_dir and sum(r[1] for r in sig(a, 0) if r[1] > 0) > max_bytes:
        return "likely"
    x = sig(a, 2)
    return x is not None and x == sig(b, 2)


def content_signature(path, is_dir, level=2, cache=None, max_files=200000):
    """Level 0: size (folders: every file's relative path and size). Level 1: plus small
    samples. Level 2: plus full contents. None when it can't be read."""
    if not is_dir:
        try:
            st = os.stat(path)
        except OSError:
            return None
        if level == 0 or st.st_size == 0 or (level == 1 and st.st_size <= SAMPLE_MIN):
            return (st.st_size,)
        h = cached_hash(cache, "sample" if level == 1 else "full", path, st)
        return (st.st_size, h) if h is not None else None
    rows = []
    for root, dirs, files in os.walk(path):
        check_stop()
        dirs.sort()
        for f in sorted(files):
            fp = os.path.join(root, f)
            try:
                st = os.stat(fp, follow_symlinks=False)
            except OSError:
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            row = [os.path.relpath(fp, path), st.st_size]
            if level == 2 and st.st_size > 0:
                row.append(cached_hash(cache, "full", fp, st))
            elif level == 1 and st.st_size > SAMPLE_MIN:  # small files: a sample would be the whole file
                row.append(cached_hash(cache, "sample", fp, st))
            rows.append(row)
            if len(rows) > max_files:
                return None  # too many files to compare
        for dn in dirs:  # empty folders count too
            dp = os.path.join(root, dn)
            try:
                if not os.listdir(dp):
                    rows.append([os.path.relpath(dp, path) + "/", -1])
            except OSError:
                pass
    return tuple(tuple(r) for r in sorted(rows))


SAMPLE_MIN = 3 * 64 * 1024  # files this small are compared in full straight away


def sample_hash(path, size, chunk=64 * 1024):
    """Hash of three small pieces (start, middle, end). Only used to rule files out:
    files are never called identical from this alone."""
    try:
        h = hashlib.blake2b(digest_size=16)
        with open(path, "rb") as f:
            for off in sorted({0, max(0, size // 2 - chunk // 2), max(0, size - chunk)}):
                f.seek(off)
                b = f.read(chunk)
                note_read(len(b))
                h.update(b)
        return h.hexdigest()
    except OSError:
        return None


def full_hash(path):
    try:
        h = hashlib.blake2b(digest_size=20)
        with open(path, "rb") as f:
            while True:
                check_stop()
                block = f.read(4 * 1024 * 1024)
                if not block:
                    break
                note_read(len(block))
                h.update(block)
        return h.hexdigest()
    except OSError:
        return None


def cached_hash(cache, kind, path, st=None):
    """kind 'sample' or 'full'. Reuses an earlier hash while path, size, change times and inode
    all match. ctime changes whenever a file's contents or details change, and no app can set
    it back, so a file edited and given its old date again is read again."""
    try:
        st = st or os.stat(path)
    except OSError:
        return None
    key = (kind, path, st.st_size, st.st_mtime_ns, st.st_ino, getattr(st, "st_ctime_ns", 0))
    if cache is not None:
        v = cache.get(key)
        if v is not None:
            stored = getattr(cache, "stored", None)
            if stored is not None:
                cache[key] = cache.pop(key)     # most recently used last: kept when the file is trimmed
                if key in stored:
                    cache.reused.add(path)
                    note_reuse(st.st_size if kind == "full" else min(st.st_size, 3 * 64 * 1024))
            return v
    v = sample_hash(path, st.st_size) if kind == "sample" else full_hash(path)
    if cache is not None and v is not None:
        cache[key] = v
    return v


CHECKS_FILE = "file-checks.json"
CHECKS_MAX = 50000


class FileChecks(dict):
    """File hashes, kept between launches in ~/.config/unstuffy/file-checks.json so a new scan
    doesn't read big unchanged files again. A stored check is reused only while the file's
    path, size, change times and inode all match. It only helps find duplicates: before any
    remove, archive or merge of a duplicate, the files are read again."""

    def __init__(self):
        super().__init__()
        self.stored = set()    # keys that came from disk (an earlier launch)
        self.reused = set()    # paths whose stored check was used in this run


def checks_path(cfg):
    return state_path(cfg, CHECKS_FILE)


def load_checks(cfg):
    fc = FileChecks()
    if not cfg.keep_checks:
        return fc
    raw = read_json(checks_path(cfg), {})
    if raw.get("format") != 1:
        return fc
    for e in raw.get("checks", []):
        try:
            kind, path, size, mt, ino, ct, h = e
        except (TypeError, ValueError):
            continue
        if kind in ("sample", "full") and isinstance(path, str) and isinstance(h, str):
            key = (kind, path, int(size), int(mt), int(ino), int(ct))
            fc[key] = h
            fc.stored.add(key)
    return fc


def save_checks(cfg, fc):
    """Keep the newest checks, readable only by you."""
    if not cfg.keep_checks or not isinstance(fc, FileChecks):
        return
    rows = [[k[0], k[1], k[2], k[3], k[4], k[5], v] for k, v in list(fc.items())[-CHECKS_MAX:]]
    p = checks_path(cfg)
    try:
        write_json(p, {"format": 1, "checks": rows})
        os.chmod(p, 0o600)
    except OSError as ex:
        LOG.warning("couldn't save file checks: %s", ex)


def forget_checks(cfg, fc=None):
    try:
        os.unlink(checks_path(cfg))
    except FileNotFoundError:
        pass
    if fc is not None:
        fc.clear()
        fc.stored.clear()
        fc.reused.clear()


def checks_summary(cfg):
    try:
        size = os.path.getsize(checks_path(cfg))
    except OSError:
        return {"on": cfg.keep_checks, "files": 0, "size_h": ""}
    n = len(read_json(checks_path(cfg), {}).get("checks", []))
    return {"on": cfg.keep_checks, "files": n, "size_h": human(size)}


def work_note(stats):
    """How much file content a scan read, and how much it skipped because a file was unchanged
    since an earlier scan. Empty when nothing was compared."""
    r, u = stats.get("bytes_read", 0), stats.get("bytes_reused", 0)
    if not r and not u:
        return ""
    return f" · read {human(r)} of file contents" + (f", skipped {human(u)} unchanged since an earlier scan" if u else "")


def lower_priority():
    """Run the calling thread in the background, so a long scan doesn't slow the Mac down.
    On macOS this is the same background mode Time Machine and Spotlight use: lower CPU
    priority and throttled disk reads while you're using the Mac."""
    if sys.platform == "darwin":
        try:
            import ctypes
            import ctypes.util
            libc = ctypes.CDLL(ctypes.util.find_library("c"), use_errno=True)
            if libc.setpriority(3, 0, 0x1000) == 0:   # PRIO_DARWIN_THREAD, this thread, PRIO_DARWIN_BG
                return "background"
        except Exception:
            pass
    try:
        if sys.platform.startswith("linux"):
            os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), 10)   # this thread only
        else:
            os.nice(10)
        return "low"
    except (AttributeError, OSError):
        return "normal"


_battery = {"t": 0.0, "v": None}


def on_battery():
    """True when a Mac runs on battery, False on power, None when it can't be told.
    Asked at most once a minute."""
    now = time.time()
    if now - _battery["t"] < 60:
        return _battery["v"]
    v = None
    if sys.platform == "darwin" and shutil.which("pmset"):
        try:
            out = subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True, timeout=3).stdout
            if "Battery Power" in out:
                v = True
            elif "AC Power" in out:
                v = False
        except (OSError, subprocess.SubprocessError):
            pass
    _battery.update(t=now, v=v)
    return v


class Deleter:
    def __init__(self, cfg, trash_method="auto", dry_run=False):
        self.cfg = cfg
        self.trash_method = trash_method
        self.dry_run = dry_run
        self.protected = cfg.protected()

    def check(self, item, path):
        """Return None if path may be removed, else the reason it may not."""
        ap = os.path.abspath(path)
        if ap in self.protected:
            return "protected folder"
        if self.cfg.excluded(ap):
            return "excluded in your config file"
        if not any(is_within(ap, r) and ap != os.path.abspath(r) for r in self.cfg.allowed_roots):
            return "outside your home folder and added folders"
        if is_within(ap, self.cfg.H("Library")) and not item.known:
            return "inside ~/Library and not a known cache"
        if not os.path.lexists(ap):
            return "already gone"
        return None

    def delete(self, items, mode):
        """mode: 'trash' or 'permanent'. Returns list of result dicts."""
        results = []
        done_dirs = []
        done_paths = set()
        for it in sorted(items, key=lambda i: len(i.main)):
            r = {"id": it.id, "name": it.name, "size": it.size, "ok": False, "how": "",
                 "detail": ""}
            results.append(r)
            if not it.deletable:
                r["detail"] = "not deletable from here"
                continue
            if it.main and any(is_within(it.main, d) for d in done_dirs) and it.kind != "docker":
                r.update(ok=True, how="removed with its parent folder")
                continue
            if it.kind in ("file", "dir") and it.main in done_paths:
                r.update(ok=True, how=("dry run: " if self.dry_run else "") + "same file or folder as another selected item")
                continue
            try:
                if it.method == "docker":
                    self.delete_docker(it, r)
                elif it.method == "ollama":
                    self.delete_ollama(it, r, mode)
                else:
                    self.delete_paths(it, it.paths, r, mode)
            except Exception as ex:
                r["ok"] = False
                r["detail"] = f"error: {ex}"
            if r["ok"] and it.kind == "dir":
                done_dirs.append(it.main)
            if r["ok"] and it.kind in ("file", "dir"):
                done_paths.add(it.main)
        return results

    def delete_paths(self, item, paths, r, mode):
        problems = []
        removed = 0
        for p in paths:
            why = self.check(item, p)
            if why == "already gone":
                continue
            if why:
                problems.append(f"{p}: {why}")
                continue
            if self.dry_run:
                removed += 1
                continue
            try:
                if mode == "permanent":
                    remove_permanently(p)
                    how = "deleted permanently"
                else:
                    how = move_to_trash(p, self.cfg.home, self.trash_method)
                r["how"] = how
                removed += 1
            except Exception as ex:
                problems.append(f"{os.path.basename(p)}: {ex}")
        if self.dry_run:
            r["how"] = "dry run: would " + ("delete permanently" if mode == "permanent"
                                             else "move to Trash")
        r["ok"] = not problems
        if problems:
            r["detail"] = "; ".join(problems[:5]) + (" …" if len(problems) > 5 else "")
        elif removed == 0 and not self.dry_run:
            r["how"] = r["how"] or "already gone"

    def check_dest(self, dest, sources):
        """Return None if dest is a fine folder to move into, else why not."""
        ad = os.path.abspath(dest)
        if not any(is_within(ad, r) for r in self.cfg.allowed_roots):
            return "the folder must be inside your home folder or a folder you added"
        if is_within(ad, self.cfg.H("Library")) or is_within(ad, self.cfg.H(".Trash")):
            return "pick a folder outside ~/Library and the Trash"
        if self.cfg.excluded(ad):
            return "that folder is excluded in your config file"
        for s_ in sources:
            if is_within(ad, s_):
                return "the folder is inside one of the items being moved"
        if os.path.exists(ad) and not os.path.isdir(ad):
            return "that path is a file, not a folder"
        return None

    def move(self, items, dest):
        dest = self.cfg.expand(dest)
        results = []
        why = self.check_dest(dest, [p for it in items for p in it.paths])
        done_dirs = []
        done_paths = set()
        for it in sorted(items, key=lambda i: len(i.main)):
            r = {"id": it.id, "name": it.name, "size": it.size, "ok": False, "how": "", "detail": ""}
            results.append(r)
            if why:
                r["detail"] = why
                continue
            if not it.movable:
                r["detail"] = "this kind of item can't be moved (only files and folders)"
                continue
            if any(is_within(it.main, d) for d in done_dirs):
                r.update(ok=True, how="moved with its parent folder")
                continue
            if it.main in done_paths:
                r.update(ok=True, how=("dry run: " if self.dry_run else "") + "same file or folder as another selected item")
                continue
            target_dir = os.path.join(dest, os.path.basename(it.main)) if it.kind == "group" else dest
            problems, moved_to = [], []
            for p in it.paths:
                bad = self.check(it, p)
                if bad == "already gone":
                    continue
                if bad:
                    problems.append(f"{p}: {bad}")
                    continue
                target = unique_path(os.path.join(target_dir, os.path.basename(p.rstrip(os.sep))))
                if self.dry_run:
                    moved_to.append(target)
                    continue
                try:
                    os.makedirs(target_dir, exist_ok=True)
                    try:
                        os.rename(p, target)
                    except OSError:
                        shutil.move(p, target)  # another disk: copy, then remove the original
                    moved_to.append(target)
                except Exception as ex:
                    problems.append(f"{os.path.basename(p)}: {ex}")
            short = moved_to[0].replace(self.cfg.home, "~") if moved_to else target_dir.replace(self.cfg.home, "~")
            extra = f" and {len(moved_to) - 1} more" if len(moved_to) > 1 else ""
            r["how"] = ("dry run: would move to " if self.dry_run else "moved to ") + short + extra
            r["ok"] = not problems
            if problems:
                r["detail"] = "; ".join(problems[:5])
            else:
                done_paths.add(it.main)
                if it.kind == "dir":
                    done_dirs.append(it.main)
        return results

    def delete_ollama(self, item, r, mode):
        model = item.extra.get("model")
        if self.dry_run:
            r.update(ok=True, how=f"dry run: would run 'ollama rm {model}'")
            return
        ollama = find_tool("ollama", self.cfg.home) if self.cfg.ollama_cli else None
        if ollama:
            code, out, err = run([ollama, "rm", model], timeout=120)
            if code == 0:
                r.update(ok=True, how="removed with 'ollama rm'")
                return
            r["detail"] = f"'ollama rm' failed ({(err or out).strip()[:200]}); "
            if "connect" not in (err + out).lower():
                return
            r["detail"] += "Ollama isn't running, so moving its files instead. "
        self.delete_paths(item, item.paths, r, mode)
        if r["ok"]:
            r["how"] = (r["how"] or "") + " (Ollama files)"

    def delete_docker(self, item, r):
        img = item.extra.get("image_id")
        if self.dry_run:
            r.update(ok=True, how=f"dry run: would run 'docker rmi {img}'")
            return
        docker = find_tool("docker", self.cfg.home)
        if not docker:
            r["detail"] = "the docker command wasn't found"
            return
        code, out, err = run([docker, "rmi", img], timeout=300)
        if code == 0:
            r.update(ok=True, how="removed with 'docker rmi'")
        else:
            r["detail"] = (err or out).strip()[:300]


def unique_path(p):
    if not os.path.lexists(p):
        return p
    stem, ext = os.path.splitext(p)
    for n in range(2, 10000):
        cand = f"{stem} {n}{ext}"
        if not os.path.lexists(cand):
            return cand
    return f"{stem} {secrets.token_hex(3)}{ext}"


def remove_permanently(path):
    if os.path.islink(path) or not os.path.isdir(path):
        os.unlink(path)
        return

    def onerror(func, p, exc):
        try:
            os.chmod(os.path.dirname(p), 0o700)
            os.chmod(p, 0o700)
            func(p)
        except OSError:
            raise
    try:
        shutil.rmtree(path, onexc=lambda f, p, e: onerror(f, p, e))
    except TypeError:  # Python < 3.12
        shutil.rmtree(path, onerror=onerror)


def move_to_trash(path, home, method="auto"):
    """Move to the macOS Trash. Tries, in order: the built-in 'trash' command
    (macOS 15+), Finder via AppleScript (supports Put Back), then a plain move
    into ~/.Trash. Never falls back to permanent deletion."""
    path = os.path.abspath(path)
    errors = []
    mac = sys.platform == "darwin"
    if method in ("auto", "trash-cmd") and mac and os.path.exists("/usr/bin/trash"):
        code, out, err = run(["/usr/bin/trash", path], timeout=600)
        if not os.path.lexists(path):
            return "moved to Trash"
        errors.append(f"trash command: {(err or out).strip()[:120] or code}")
    if method in ("auto", "finder") and mac and shutil.which("osascript"):
        script = ['osascript', '-e', 'on run argv',
                  '-e', 'set f to (POSIX file (item 1 of argv)) as alias',
                  '-e', 'tell application "Finder" to delete f',
                  '-e', 'end run', path]
        code, out, err = run(script, timeout=600)
        if not os.path.lexists(path):
            return "moved to Trash (Put Back works)"
        errors.append(f"Finder: {(err or out).strip()[:120] or code}")
    if method in ("auto", "manual"):
        trash = trash_dir_for(path, home)
        os.makedirs(trash, exist_ok=True)
        base = os.path.basename(path.rstrip(os.sep))
        dest = os.path.join(trash, base)
        if os.path.lexists(dest):
            stem, ext = os.path.splitext(base)
            dest = os.path.join(trash, f"{stem} {datetime.now().strftime('%H.%M.%S')}"
                                       f"-{secrets.token_hex(2)}{ext}")
        try:
            os.rename(path, dest)
            return "moved to Trash"
        except OSError as ex:
            errors.append(f"move into Trash: {ex}")
    raise OSError("could not move to Trash (" + "; ".join(errors) + "). Nothing was deleted.")


def trash_dir_for(path, home):
    home_trash = os.path.join(home, ".Trash")
    try:
        if os.stat(path, follow_symlinks=False).st_dev == os.stat(home).st_dev:
            return home_trash
    except OSError:
        return home_trash
    # other volume: /Volumes/<name>/.Trashes/<uid>
    parts = os.path.abspath(path).split(os.sep)
    if len(parts) > 2 and parts[1] == "Volumes":
        return os.path.join(os.sep, "Volumes", parts[2], ".Trashes", str(os.getuid()))
    return home_trash


# ---------------------------------------------------------------------------
# Workspaces: AI, Creator, Developer, General
# ---------------------------------------------------------------------------
WORKSPACES = [
    ("ai", "AI", "Models, datasets, checkpoints and caches."),
    ("creator", "Creator", "Videos, images, audio, exports and editing assets."),
    ("developer", "Developer", "Packages, environments, containers and build artifacts."),
    ("general", "General", "Large files, downloads, duplicates and system storage."),
]
WS_KEYS = [w[0] for w in WORKSPACES]
WS_NAME = {k: n for k, n, _ in WORKSPACES}
CAT_WS = {
    "Ollama models": "ai", "Hugging Face / MLX models": "ai", "LM Studio models": "ai",
    "Other AI models & caches": "ai", MODEL_SAME: "ai",
    "Rendered output folders": "creator", "Videos": "creator", "Audio": "creator", "Images": "creator",
    "Docker & containers": "developer", "Package caches": "developer",
    "Language versions": "developer", "Xcode & simulators": "developer",
    "Project leftovers": "developer",
    "Editors & app caches": "general", "Archives & installers": "general", DUPS: "general",
    COPIES: "general", "Report only": "general",
}
# What Discover runs for one workspace: (quick steps, full steps)
WS_STEPS = {
    "ai": (["ollama", "huggingface", "lmstudio", "other_ai", "model_files"],
           ["ollama", "huggingface", "lmstudio", "other_ai", "folders", "model_files", "duplicates"]),
    "creator": (["folders"], ["folders", "duplicates"]),
    "developer": (["containers", "package_caches", "language_versions", "xcode", "extra_caches"],
                  ["containers", "package_caches", "language_versions", "xcode", "extra_caches",
                   "folders"]),
    "general": (["editors", "report_only", "folders"],
                ["editors", "report_only", "folders", "hidden", "duplicates"]),
}


def ws_of(it):
    if it.category in (DUPS, COPIES) and it.type_label() in MEDIA_TYPES:
        return "creator"
    return CAT_WS.get(it.category, "general")


def parse_ws_mode(mode):
    """'ws:ai:quick' -> ('ai', 'quick'); anything else -> None."""
    if not mode.startswith("ws:"):
        return None
    parts = mode.split(":")
    if len(parts) != 3 or parts[1] not in WS_KEYS or parts[2] not in ("quick", "full"):
        raise ValueError("unknown workspace scan")
    return parts[1], parts[2]


class ScanContext:
    """What a community scanner gets: where the home folder is, and read-only helpers."""
    def __init__(self, cfg):
        self.home = cfg.home
        self.H = cfg.H
        self.listdirs = listdirs

    def size_of(self, path):
        return dir_stats(path)[0] if os.path.isdir(path) else os.stat(path).st_size


_SCANNER_CACHE = {}


def load_scanners(cfg, errors=None):
    """Load each *.py file in the folders the settings file names under "scanners". Only
    those folders are read, so only code you put there runs. A scanner names its WORKSPACE
    (ai, creator, developer or general), a CATEGORY for its rows and a scan(ctx) function."""
    mods = []
    for folder in cfg.scanner_folders:
        try:
            files = sorted(f for f in os.listdir(folder) if f.endswith(".py") and not f.startswith("_"))
        except OSError:
            if errors is not None:
                errors.append(f"scanner folder {folder} can't be read")
            continue
        for f in files:
            path = os.path.join(folder, f)
            key = (path, os.stat(path).st_mtime_ns)
            mod = _SCANNER_CACHE.get(key)
            if mod is None:
                try:
                    spec = importlib.util.spec_from_file_location("unstuffy_scanner_" + f[:-3], path)
                    mod = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(mod)
                    mod.NAME = str(getattr(mod, "NAME", f[:-3]))
                    if getattr(mod, "WORKSPACE", None) not in WS_KEYS or not callable(getattr(mod, "scan", None)) \
                            or not isinstance(getattr(mod, "CATEGORY", None), str):
                        raise ValueError("needs WORKSPACE (ai, creator, developer or general), CATEGORY and scan(ctx)")
                    if mod.CATEGORY in CAT_WS and CAT_WS[mod.CATEGORY] != mod.WORKSPACE:
                        raise ValueError(f"category '{mod.CATEGORY}' already belongs to another workspace")
                except Exception as ex:
                    if errors is not None:
                        errors.append(f"scanner {f}: {ex}")
                    continue
                _SCANNER_CACHE[key] = mod
            if mod.CATEGORY not in CATEGORIES:
                CATEGORIES.insert(CATEGORIES.index("Report only"), mod.CATEGORY)
            CAT_WS[mod.CATEGORY] = mod.WORKSPACE
            mods.append(mod)
    return mods


def valid_mode(mode):
    if mode in ("quick", "full") + DUP_MODES:
        return True
    if mode.startswith("area:"):
        return mode[5:] in AREAS
    try:
        return parse_ws_mode(mode) is not None
    except ValueError:
        return False


DEV_USE = {"Docker & containers": "Docker", "Package caches": "package manager cache",
           "Language versions": "language tool", "Xcode & simulators": "Xcode",
           "Editors & app caches": "app cache"}


def use_of(it):
    """What the item belongs to (an app, a tool, a project, your own files), or None when
    that can't be told. Unknown items are never suggested, and Merge is never offered."""
    c = it.category
    if it.extra.get("plugin"):
        return it.extra.get("use") or None
    if c == MODEL_SAME:
        return it.extra.get("app") if it.extra.get("app") != "Loose file" else None
    if c in MODEL_CATS:
        if c == "Other AI models & caches":
            return "AI app cache" if it.known else None
        return runtime_of(it) or {"Ollama models": "Ollama", "LM Studio models": "LM Studio"}.get(c, "Hugging Face")
    if c == "Project leftovers":
        return "project " + os.path.basename(os.path.dirname(it.main))
    if c in DEV_USE:
        return DEV_USE[c]
    if c == "Report only":
        return None if it.name.endswith("(other files)") else "macOS"
    return "your file"


def restore_cost(it):
    c = it.category
    if it.extra.get("plugin"):
        return it.extra.get("get_back") or "Unknown: the scanner didn't say"
    if c in ("Ollama models", "LM Studio models", "Hugging Face / MLX models") or (c == MODEL_SAME):
        return f"Download again, {human(it.size)}"
    if c == "Other AI models & caches":
        return "Download again from where it came from" if it.known else "Unknown: check where it came from"
    if c == "Package caches":
        return "Downloads again when a tool needs it"
    if c == "Project leftovers":
        return "Rebuilt by the project's install or build command"
    if c == "Xcode & simulators":
        return "Rebuilt by Xcode, or downloaded again"
    if c == "Docker & containers":
        return "Pull or build the image again"
    if c == "Language versions":
        return "Install again with its tool"
    if c == "Editors & app caches":
        return "The app rebuilds it"
    if c in (DUPS, COPIES) and (it.dup_group or it.extra.get("copyset")):
        return "Another copy stays, as long as you keep one"
    if c == "Report only":
        return "Shown for information only"
    return "Gone for good unless you have a backup (the Trash keeps it until emptied)"


# ---------------------------------------------------------------------------
# Creator: likely versions of the same piece ("please review", never duplicates)
# ---------------------------------------------------------------------------
VERSION_WORDS = re.compile(
    r"(?:^|(?<=[\s_\-.]))(final|v\d+|ver\s?\d+|version\s?\d+|mastered|master|levell?ed|edit(?:ed)?|"
    r"exports?|exported|renders?|rendered|draft|copy|new|old|\d{3,4}p|4k|hd|mix|take\s?\d+|alt|"
    r"\(\d+\))(?=$|[\s_\-.])", re.I)


def version_stem(name):
    stem = os.path.splitext(name)[0].lower()
    prev = None
    while prev != stem:
        prev = stem
        stem = VERSION_WORDS.sub(" ", stem)
    return re.sub(r"[^a-z0-9]+", " ", stem).strip()


def find_versions(items):
    """Group video and audio files in one folder whose names differ only by words such as
    final, v2, export or 1080p. Returns [{n, name, folder, ids}] and marks the items."""
    groups = {}
    for it in items:
        if it.kind != "file" or it.category not in ("Videos", "Audio"):
            continue
        stem = version_stem(os.path.basename(it.main))
        if not stem:
            continue
        key = (os.path.dirname(it.main), it.category, stem)
        groups.setdefault(key, []).append(it)
    out = []
    for (folder, cat, stem), its in sorted(groups.items()):
        if len(its) < 2 or len({os.path.basename(i.main) for i in its}) < 2:
            continue
        if its[0].dup_group and all(i.dup_group == its[0].dup_group for i in its):
            continue  # all identical: shown as duplicates instead
        n = len(out) + 1
        for i in its:
            i.extra["vgroup"] = n
            i.notes.append(f"possible version of {stem}: please review, not a duplicate")
        out.append({"n": n, "name": stem, "folder": folder, "ids": [i.id for i in its],
                    "size": sum(i.size for i in its)})
    return out


def find_variants(items):
    """The same model in two or more apps as different files (another format or
    quantisation). These are never merged; Remove is the action that helps."""
    by_key = {}
    for it in items:
        if it.category not in ("Ollama models", "LM Studio models", "Hugging Face / MLX models"):
            continue
        rt = runtime_of(it)
        k = model_key(it.extra.get("model") or it.name) if rt else None
        if k:
            by_key.setdefault(k, []).append(it)
    msets = {}
    for it in items:
        if it.category == MODEL_SAME:
            msets.setdefault(it.extra["mset"], []).append(it.main)

    def sets_in(it):
        return {n for n, ps in msets.items() for p in ps
                if p in it.paths or is_within(p, it.main)}
    out = []
    for k, its in sorted(by_key.items()):
        if len({runtime_of(i) for i in its}) < 2:
            continue
        shared = set.intersection(*[sets_in(i) for i in its])
        if shared:
            continue  # the same file: shown as identical model files
        n = len(out) + 1
        for i in its:
            others = sorted({runtime_of(j) for j in its if runtime_of(j) != runtime_of(i)})
            i.extra["variant"] = n
            i.notes.append(f"also in {', '.join(others)} as a different file: a variant, not a duplicate")
        out.append({"n": n, "model": pretty_model(k), "ids": [i.id for i in its],
                    "apps": sorted({runtime_of(i) for i in its}), "size": sum(i.size for i in its)})
    return out


# ---------------------------------------------------------------------------
# Small local files kept by the tool
# ---------------------------------------------------------------------------
def state_path(cfg, name):
    return cfg.H(".config", APP_SLUG, name)


def read_json(path, default):
    try:
        with open(path) as fh:
            v = json.load(fh)
        return v if isinstance(v, type(default)) else default
    except (OSError, ValueError):
        return default


def write_json(path, value):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(value, fh, indent=1)
    os.replace(tmp, path)


def read_protect(cfg):
    return [p for p in read_json(state_path(cfg, "protect.json"), []) if isinstance(p, str)]


def set_protect(cfg, path, on=True):
    path = cfg.expand(path)
    cur = read_protect(cfg)
    if on and path not in cur:
        cur.append(path)
    if not on:
        cur = [p for p in cur if p != path]
    write_json(state_path(cfg, "protect.json"), cur)
    return cur


def is_protected(path, protect):
    return any(is_within(path, p) or is_within(p, path) for p in protect)


def mark_protected(items, protect):
    for it in items:
        it.extra["protected"] = bool(protect) and any(is_protected(p, protect) for p in (it.paths or [it.main]) if p)


def read_actions(cfg):
    return read_json(state_path(cfg, "actions.json"), [])


def save_action(cfg, act):
    acts = read_actions(cfg)
    acts.append(act)
    write_json(state_path(cfg, "actions.json"), acts[-500:])


def update_action(cfg, act):
    acts = [act if a.get("id") == act["id"] else a for a in read_actions(cfg)]
    write_json(state_path(cfg, "actions.json"), acts)


def next_id(prefix, existing):
    n = 1
    for x in existing:
        try:
            n = max(n, int(str(x)[len(prefix):]) + 1)
        except ValueError:
            pass
    return f"{prefix}{n}"


# ---------------------------------------------------------------------------
# Merge: identical files become APFS clones of one file (same path, same bytes)
# ---------------------------------------------------------------------------
COPYFILE_METADATA = 1 | 2 | 4   # ACL, POSIX stat (mode, owner, dates), extended attributes


def _libsystem():
    import ctypes
    lib = ctypes.CDLL("libSystem.B.dylib", use_errno=True)
    return ctypes, lib


def clone_file(src, dst):
    """Make dst an APFS clone of src. dst must not exist. Fails loudly (never a silent copy)."""
    if sys.platform != "darwin":
        raise OSError(errno.ENOTSUP, "file clones need macOS with an APFS disk")
    ctypes, lib = _libsystem()
    f = lib.clonefile
    f.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_int]
    f.restype = ctypes.c_int
    if f(os.fsencode(src), os.fsencode(dst), 0) != 0:
        e = ctypes.get_errno()
        raise OSError(e, os.strerror(e) + (" (different disks)" if e == errno.EXDEV else
                                          " (this disk can't make clones)" if e == errno.ENOTSUP else ""))


def copy_metadata(src, dst):
    """Give dst the permissions, extended attributes and dates of src."""
    st = os.stat(src, follow_symlinks=False)
    if sys.platform == "darwin":
        ctypes, lib = _libsystem()
        f = lib.copyfile
        f.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_void_p, ctypes.c_uint32]
        f.restype = ctypes.c_int
        if f(os.fsencode(src), os.fsencode(dst), None, COPYFILE_METADATA) != 0:
            e = ctypes.get_errno()
            raise OSError(e, "could not copy permissions and attributes: " + os.strerror(e))
    else:
        shutil.copystat(src, dst, follow_symlinks=False)
    os.chmod(dst, stat.S_IMODE(st.st_mode))
    os.utime(dst, ns=(st.st_atime_ns, st.st_mtime_ns))


def fingerprint(path):
    st = os.stat(path, follow_symlinks=False)
    return {"path": path, "dev": st.st_dev, "ino": st.st_ino, "size": st.st_size,
            "mtime_ns": st.st_mtime_ns}


def same_fingerprint(fp):
    try:
        now = fingerprint(fp["path"])
    except OSError:
        return False
    return all(now[k] == fp[k] for k in ("dev", "ino", "size", "mtime_ns"))


def _tmp_beside(path, tag):
    return os.path.join(os.path.dirname(path),
                        f".{os.path.basename(path)}.{APP_SLUG}-{tag}-{secrets.token_hex(3)}")


def merge_file(keep, target, expect_hash, clone=None):
    """Replace target with a clone of keep at the same path. Safe order: clone to a hidden
    name beside target, copy target's permissions and dates onto it, check its contents,
    then rename it over target in one step. Any failure leaves target untouched."""
    clone = clone or clone_file
    tmp = _tmp_beside(target, "merge")
    try:
        clone(keep, tmp)
        copy_metadata(target, tmp)
        if full_hash(tmp) != expect_hash:
            raise OSError("the clone's contents didn't match; nothing changed")
        os.replace(tmp, target)
    finally:
        if os.path.lexists(tmp):
            os.unlink(tmp)


def unmerge_file(target, expect_hash):
    """Undo a merge: make target a separate full copy again (needs the space again)."""
    tmp = _tmp_beside(target, "undo")
    try:
        with open(target, "rb") as a, open(tmp, "wb") as b:
            shutil.copyfileobj(a, b, 4 * 1024 * 1024)
        copy_metadata(target, tmp)
        if full_hash(tmp) != expect_hash:
            raise OSError("the copy's contents didn't match; nothing changed")
        os.replace(tmp, target)
    finally:
        if os.path.lexists(tmp):
            os.unlink(tmp)


def mac_version():
    import platform
    return platform.mac_ver()[0] or platform.platform()


def merge_status(cfg):
    """Merge on real files is locked until the built-in check has passed on this Mac,
    with this version of the tool and this version of macOS."""
    r = read_json(state_path(cfg, "merge-check.json"), {})
    ready = bool(r.get("passed")) and r.get("version") == VERSION and r.get("system") == mac_version()
    if sys.platform != "darwin":
        why = "Merge works only on a Mac with an APFS disk."
    elif not r:
        why = "Run the Merge check once first (More menu, or 'unstuffy merge-check')."
    elif not r.get("passed"):
        why = "The last Merge check didn't pass: " + (r.get("why") or "see its result") + "."
    elif not ready:
        why = "Run the Merge check again: the tool or macOS has been updated since."
    else:
        why = ""
    return {"ready": ready, "why": why, "last": r}


def merge_check(cfg, clone=None, size=32 * MB, space_check=True):
    """Make two identical test files in a temporary folder, merge them, check contents,
    permissions, dates, free space and that editing one copy leaves the other alone,
    undo, check again, and clean up. Nothing outside the temporary folder is touched."""
    import tempfile
    base = state_path(cfg, "")
    os.makedirs(base, exist_ok=True)
    checks, why = [], ""

    def ok(name, cond, detail=""):
        checks.append({"check": name, "ok": bool(cond), "detail": detail})
        return bool(cond)
    tmpdir = tempfile.mkdtemp(prefix="merge-check-", dir=base)
    gain = 0
    try:
        a, b = os.path.join(tmpdir, "a.bin"), os.path.join(tmpdir, "b.bin")
        with open(a, "wb") as fh:
            left = size
            while left:
                n = min(left, 4 * 1024 * 1024)
                fh.write(os.urandom(n))
                left -= n
        with open(a, "rb") as x, open(b, "wb") as y:
            shutil.copyfileobj(x, y)
        os.chmod(b, 0o600)
        os.utime(b, (1600000000, 1600000000))
        h = full_hash(a)
        hb = full_hash(b)
        os.sync() if hasattr(os, "sync") else None
        free0 = shutil.disk_usage(tmpdir).free
        try:
            merge_file(a, b, h, clone)
        except OSError as ex:
            ok("make a clone", False, ex.strerror or str(ex))
            raise
        ok("make a clone", True)
        st = os.stat(b)
        ok("contents identical", full_hash(b) == h == hb)
        ok("permissions kept", stat.S_IMODE(st.st_mode) == 0o600, oct(stat.S_IMODE(st.st_mode)))
        ok("dates kept", int(st.st_mtime) == 1600000000)
        ok("original untouched", full_hash(a) == h)
        if space_check:
            os.sync() if hasattr(os, "sync") else None
            time.sleep(1)
            gain = shutil.disk_usage(tmpdir).free - free0
            ok("space freed", gain >= size * 0.5,
               f"{human(max(gain, 0))} freed of {human(size)} (other apps writing at the same time can affect this)")
        with open(b, "r+b") as fh:          # an edit to one copy must not reach the other
            first = fh.read(1)
            fh.seek(0)
            fh.write(bytes([first[0] ^ 0xFF]))
        ok("copies stay independent", full_hash(a) == h)
        with open(b, "r+b") as fh:
            fh.write(first)
        unmerge_file(b, h)
        ok("undo works", full_hash(b) == h and stat.S_IMODE(os.stat(b).st_mode) == 0o600)
    except OSError as ex:
        why = ex.strerror or str(ex)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    passed = bool(checks) and all(c["ok"] for c in checks) and not why
    if not passed and not why:
        why = "; ".join(c["check"] + (f" ({c['detail']})" if c["detail"] else "") for c in checks if not c["ok"])
    r = {"passed": passed, "why": why, "checks": checks, "t": int(time.time()), "version": VERSION,
         "system": mac_version(), "space_gain": gain, "test_size": size}
    write_json(state_path(cfg, "merge-check.json"), r)
    return r


def app_running(names):
    if sys.platform != "darwin":
        return []
    out = []
    for n in names:
        code, _, _ = run(["pgrep", "-x", n], timeout=5)
        if code == 0:
            out.append(n)
    return out


# ---------------------------------------------------------------------------
# Plans (the preview) and applying them (the confirm)
# ---------------------------------------------------------------------------
APP_MANAGED = {"Ollama models", "Hugging Face / MLX models", "Docker & containers", "Report only"}


def item_record(it):
    """What a plan, the CLI's last scan and the history need to know about an item."""
    keep = {k: it.extra[k] for k in ("model", "image_id", "mset", "app", "vgroup", "variant",
                                     "protected", "repo_kind", "copyset", "in_group", "plugin",
                                     "use", "get_back", "partial", "dup_role", "repo", "checked_earlier")
            if k in it.extra}
    return {"id": it.id, "category": it.category, "name": it.name, "paths": it.paths,
            "main": it.main, "size": it.size, "kind": it.kind, "method": it.method,
            "deletable": it.deletable, "known": it.known, "notes": it.notes,
            "modified": it.modified, "opened": it.opened, "dup_group": it.dup_group, "extra": keep,
            "hist": it.extra["hist"].to_json() if "hist" in it.extra else None}


def item_from_record(r):
    it = Item(r["category"], r["name"], r["paths"], r["size"], r.get("modified"), r.get("opened"),
              kind=r["kind"], deletable=r["deletable"], method=r.get("method") or "trash",
              notes=r.get("notes"), extra=dict(r.get("extra") or {}), known=r.get("known", False),
              main=r.get("main"))
    it.id = r["id"]
    it.dup_group = r.get("dup_group")
    if r.get("hist"):
        h = Hist()
        h.w = {int(k): v for k, v in r["hist"].get("w", {}).items()}
        h.m = dict(r["hist"].get("m", {}))
        it.extra["hist"] = h
    return it


def set_members(items, ref):
    """'d3' = duplicate set 3, 'm2' = identical model files set 2."""
    if ref.startswith("d"):
        n = int(ref[1:])
        return [i for i in items if i.dup_group == n]
    if ref.startswith("m"):
        n = int(ref[1:])
        return [i for i in items if i.extra.get("mset") == n]
    raise ValueError("a set is written d<number> or m<number>")


def allowed_actions(it, all_items=()):
    acts = ["analyse", "protect"]
    prot = it.extra.get("protected")
    if it.deletable and not prot:
        acts.append("remove")
    if it.movable and it.category not in APP_MANAGED and not prot and it.kind != "info":
        acts.append("archive")
    if (it.dup_group or it.extra.get("mset")) and it.kind == "file" and not prot and use_of(it):
        acts.append("merge")
    return acts


def analyse_item(it, items, home):
    rel = []
    for j in items:
        if j is it:
            continue
        why = None
        if it.dup_group and j.dup_group == it.dup_group:
            why = "identical file"
        elif it.extra.get("mset") and j.extra.get("mset") == it.extra.get("mset"):
            why = "identical model file in " + (j.extra.get("app") or "another place")
        elif it.extra.get("vgroup") and j.extra.get("vgroup") == it.extra.get("vgroup"):
            why = "possible version of the same piece"
        elif it.extra.get("variant") and j.extra.get("variant") == it.extra.get("variant"):
            why = f"same model in {runtime_of(j)} as a different file"
        elif j.category == MODEL_SAME and it.category != MODEL_SAME and it.kind != "file" \
                and (j.main in it.paths or is_within(j.main, it.main)):
            why = "its model file is identical to one in another app (set m%s)" % j.extra.get("mset")
        elif it.category == MODEL_SAME and j.category != MODEL_SAME and j.kind != "file" \
                and (it.main in j.paths or is_within(it.main, j.main)):
            why = "the app's model this file belongs to"
        elif it.category == "Project leftovers" and j.category == "Project leftovers" \
                and os.path.dirname(j.main) == os.path.dirname(it.main):
            why = "same project"
        if why:
            rel.append({"id": j.id, "name": j.name, "why": why, "size_h": human(j.size)})
    use = use_of(it)
    return {"id": it.id, "name": it.name, "path": place_short(it.main, home) if it.main else "",
            "size": it.size, "size_h": human(it.size), "what": f"{it.type_label()} in {it.category}",
            "used_by": use or "Unknown: no app or project found",
            "unknown": use is None, "related": rel[:20], "get_back": restore_cost(it),
            "modified": it.modified, "opened": it.opened, "notes": it.notes,
            "protected": bool(it.extra.get("protected")),
            "actions": allowed_actions(it, items)}


def recheck_copy(it, all_items):
    """An item shown as a copy because of a file check saved by an earlier launch is read again,
    with another copy from its set, before it goes into a preview: a saved check alone never
    decides a removal. Returns why it can't go ahead, or None."""
    cs = it.extra.get("copyset") or {}
    peers = [i for i in all_items if i is not it and i.main != it.main and
             ((it.dup_group and i.dup_group == it.dup_group) or
              (it.extra.get("mset") and i.extra.get("mset") == it.extra.get("mset")) or
              (cs and (i.extra.get("copyset") or {}).get("id") == cs.get("id")))]
    peers = [i for i in peers if os.path.exists(i.main)]
    if not peers:
        return "its other copies are gone since the scan: scan again"
    if same_contents(peers[0].main, it.main, os.path.isdir(it.main), None, {}) is not True:
        return "no longer identical to its other copies: scan again"
    return None


def make_plan(cfg, action, items, all_items=(), dest=None, permanent=False, keep_id=None,
              hash_cache=None):
    """Work out exactly what an action would do. Changes nothing. The plan is saved so the
    page or a later 'unstuffy apply' can run it after the person confirms."""
    if action not in ("remove", "archive", "merge"):
        raise ValueError("unknown action")
    hash_cache = {} if hash_cache is None else hash_cache
    protect = read_protect(cfg)
    entries, blocked, risks = [], [], []
    plan = {"action": action, "t": int(time.time()), "version": VERSION, "dest": None,
            "permanent": bool(permanent), "entries": entries, "blocked": blocked, "risks": risks,
            "needs_ack": False, "locked": "", "savings": 0, "reversible": "", "keep": None}

    def block(it, why):
        blocked.append({"id": it.id, "name": it.name, "why": why})

    if action == "merge":
        sets = {}
        for it in items:
            key = ("m", it.extra["mset"]) if it.extra.get("mset") else ("d", it.dup_group) if it.dup_group else None
            if key is None:
                block(it, "not part of a set of identical files")
                continue
            sets.setdefault(key, set())
        if len(sets) != 1:
            raise ValueError("Merge works on one set of identical files at a time")
        (kind, n), = sets.keys()
        members = [i for i in all_items if (i.extra.get("mset") == n if kind == "m" else i.dup_group == n)] or list(items)
        members.sort(key=lambda i: (i.modified or 0, i.main))
        keep = next((i for i in members if i.id == keep_id), members[0])
        try:
            kfp = fingerprint(keep.main)
        except OSError:
            raise ValueError("the file to keep is gone; scan again")
        kh = cached_hash(hash_cache, "full", keep.main)
        plan["keep"] = {"id": keep.id, "name": keep.name, "path": keep.main, "fp": kfp, "hash": kh,
                        "app": keep.extra.get("app") or use_of(keep)}
        status = merge_status(cfg)
        if not status["ready"]:
            plan["locked"] = status["why"]
        apps = set()
        for it in members:
            if it is keep:
                continue
            p = it.main
            try:
                st = os.stat(p, follow_symlinks=False)
            except OSError:
                block(it, "gone since the scan")
                continue
            if not stat.S_ISREG(st.st_mode):
                block(it, "not a plain file (a link or folder)")
            elif is_protected(p, protect):
                block(it, "protected")
            elif use_of(it) is None:
                block(it, "unknown use: Merge is offered only when the owner is known")
            elif (st.st_dev, st.st_ino) == (kfp["dev"], kfp["ino"]):
                block(it, "already the same file (a hard link): nothing to save")
            elif st.st_nlink > 1:
                block(it, "has hard links elsewhere: merging could surprise the app that made them")
            elif st.st_dev != kfp["dev"]:
                block(it, "on a different disk: clones work only within one disk")
            elif st.st_uid != os.getuid():
                block(it, "owned by another user")
            elif st.st_size != kfp["size"]:
                block(it, "different size: not identical")
            else:
                h = cached_hash(hash_cache, "full", p, st)
                if h != kh:
                    block(it, "contents differ from the file kept")
                    continue
                entries.append({"id": it.id, "name": it.name, "size": disk_bytes(st), "fp": fingerprint(p),
                                "hash": h, "app": it.extra.get("app") or use_of(it)})
                if it.extra.get("app"):
                    apps.add(it.extra["app"])
        if keep.extra.get("app"):
            apps.add(keep.extra["app"])
        procs = {"Ollama": "ollama", "LM Studio": "LM Studio"}
        running = app_running([procs[a] for a in apps if a in procs])
        if running:
            plan["locked"] = plan["locked"] or f"Quit {', '.join(running)} first: an app may have the file open."
        plan["savings"] = sum(e["size"] for e in entries)
        plan["reversible"] = "yes: Undo makes each file a separate copy again (needs the space again)"
        risks.append("Savings are 'up to': if these files already share space, less is freed.")
        risks.append("Each file is checked again just before the change; anything that changed is skipped.")
        if apps:
            risks.append("Quit " + " and ".join(sorted(apps)) + " before you confirm.")
    else:
        if action == "archive":
            dest = cfg.expand(dest or cfg.archive_folder or "")
            if not dest or dest == cfg.home:
                raise ValueError("choose a folder to archive to")
            plan["dest"] = dest
            d = Deleter(cfg)
            why = d.check_dest(dest, [p for it in items for p in it.paths])
            if why:
                raise ValueError(why)
            probe = dest
            while probe and not os.path.exists(probe) and os.path.dirname(probe) != probe:
                probe = os.path.dirname(probe)   # the folder may not exist yet: use its nearest parent
            try:
                dest_dev = os.stat(probe).st_dev
            except OSError:
                dest_dev = None
        done_dirs = []
        for it in sorted(items, key=lambda i: len(i.main or "")):
            if it.extra.get("protected") or any(is_protected(p, protect) for p in it.paths):
                block(it, "protected")
                continue
            if it.extra.get("checked_earlier"):
                why = recheck_copy(it, all_items)
                if why:
                    block(it, why)
                    continue
            if any(is_within(it.main, d) for d in done_dirs):
                block(it, "inside another selected folder: goes with it")
                continue
            if action == "remove":
                if not it.deletable:
                    block(it, "shown for information only")
                    continue
                how = ("ollama rm" if it.method == "ollama" else "docker rmi" if it.method == "docker"
                       else "delete permanently" if permanent else "Trash")
                if use_of(it) is None:
                    plan["needs_ack"] = True
            else:
                if it.category in APP_MANAGED or not it.movable or it.kind == "info":
                    block(it, "managed by its app: remove it instead, or use the app")
                    continue
                how = "move"
            fps = []
            for p in it.paths:
                try:
                    fps.append(fingerprint(p))
                except OSError:
                    pass
            if not fps and it.method not in ("docker",):
                block(it, "gone since the scan")
                continue
            e = {"id": it.id, "name": it.name, "size": it.size, "how": how, "fps": fps,
                 "item": item_record(it), "unknown": use_of(it) is None}
            if action == "archive":
                e["frees"] = any(f["dev"] != dest_dev for f in fps) if dest_dev is not None else True
            entries.append(e)
            if it.kind == "dir":
                done_dirs.append(it.main)
        if action == "remove":
            plan["savings"] = sum(e["size"] for e in entries)
            hows = {e["how"] for e in entries}
            if hows <= {"Trash"}:
                plan["reversible"] = "yes, until you empty the Trash"
            elif "Trash" in hows:
                plan["reversible"] = "partly: Trash items can be put back; the others can't"
            else:
                plan["reversible"] = "no"
            if "Trash" in hows:
                risks.append("Space is freed when you empty the Trash.")
            if "ollama rm" in hows:
                risks.append("Ollama models are removed with 'ollama rm', which skips the Trash: get one back with 'ollama pull'.")
            if "docker rmi" in hows:
                risks.append("Docker images are removed with 'docker rmi', which skips the Trash.")
            if "delete permanently" in hows:
                risks.append("Permanent delete can't be undone.")
            if plan["needs_ack"]:
                risks.append("Some items have unknown use: no app or project was found for them. Remove them only if you know what they are.")
            if any(e["item"]["category"] in MODEL_CATS | {MODEL_SAME} for e in entries):
                risks.append("Quit the app that uses a model before removing it.")
        else:
            plan["savings"] = sum(e["size"] for e in entries if e.get("frees"))
            plan["reversible"] = "yes: Undo moves items back while the archive folder is reachable"
            if any(not e.get("frees") for e in entries):
                risks.append("The archive folder is on the same disk as some items: moving them frees no space there.")
            risks.append("Apps or projects that look for these files at the old place won't find them.")
    if action in ("remove", "archive"):
        proj = [it for it in items if it.extra.get("dup_role") == "project" and any(e["id"] == it.id for e in entries)]
        if proj:
            where = sorted({place_short(os.path.dirname(i.main), cfg.home) for i in proj})
            risks.insert(0, f"{len(proj)} of these {'is a copy' if len(proj) == 1 else 'are copies'} inside app or "
                         f"project folders ({', '.join(where[:2])}{'…' if len(where) > 2 else ''}). An app or "
                         "project may expect the file there, and removing or moving it can break that project. "
                         "Merge keeps every path working and stores the file once.")
    plans = read_json(state_path(cfg, "plans.json"), [])
    plan["id"] = next_id("p", [p.get("id") for p in plans])
    plans.append(plan)
    write_json(state_path(cfg, "plans.json"), plans[-30:])
    return plan


def load_plan(cfg, pid):
    for p in read_json(state_path(cfg, "plans.json"), []):
        if p.get("id") == pid:
            return p
    raise ValueError(f"no plan {pid}: make one again")


def apply_plan(cfg, plan, deleter, ack_unknown=False, clone=None):
    """Run a plan the person confirmed. Each file is checked against the preview first;
    anything that changed is skipped. Writes one entry to the action history."""
    if plan.get("applied"):
        raise ValueError("this plan has already been run")
    if plan.get("version") != VERSION:
        raise ValueError("this plan was made by another version: make it again")
    if time.time() - plan.get("t", 0) > 6 * 3600:
        raise ValueError("this preview is more than 6 hours old: make it again")
    if plan.get("needs_ack") and not ack_unknown:
        raise ValueError("some items have unknown use: confirm that you know what they are")
    if plan.get("locked"):
        raise ValueError(plan["locked"])
    action = plan["action"]
    done, skipped, undo = [], [], []
    deleter.dry_run = False
    if action == "merge":
        keep = plan["keep"]
        if not same_fingerprint(keep["fp"]):
            raise ValueError("the file to keep changed since the preview: make it again")
        for e in plan["entries"]:
            if not same_fingerprint(e["fp"]):
                skipped.append({"name": e["name"], "why": "changed since the preview"})
                continue
            try:
                if full_hash(keep["path"]) != keep["hash"] or full_hash(e["fp"]["path"]) != e["hash"]:
                    skipped.append({"name": e["name"], "why": "contents changed since the preview"})
                    continue
                merge_file(keep["path"], e["fp"]["path"], e["hash"], clone)
                done.append({"id": e["id"], "name": e["name"], "size": e["size"], "how": "merged"})
                undo.append({"path": e["fp"]["path"], "hash": e["hash"]})
            except OSError as ex:
                skipped.append({"name": e["name"], "why": str(ex)})
    else:
        for e in plan["entries"]:
            if e["fps"] and not all(same_fingerprint(f) for f in e["fps"] if os.path.lexists(f["path"])):
                skipped.append({"name": e["name"], "why": "changed since the preview"})
                continue
            it = item_from_record(e["item"])
            if action == "remove":
                before = {f["path"]: f for f in e["fps"]}
                r = deleter.delete([it], "permanent" if e["how"] == "delete permanently" else "trash")[0]
                if r["ok"]:
                    done.append({"id": e["id"], "name": e["name"], "size": e["size"], "how": r["how"]})
                    if e["how"] == "Trash":
                        undo += [{"path": p, "dev": f["dev"], "ino": f["ino"]} for p, f in before.items()
                                 if not os.path.lexists(p)]
                else:
                    skipped.append({"name": e["name"], "why": r["detail"] or "not done"})
            else:
                moved, problems = [], []
                for f in e["fps"]:
                    src = f["path"]
                    rel = os.path.relpath(src, cfg.home) if is_within(src, cfg.home) else src.lstrip(os.sep)
                    dst = unique_path(os.path.join(plan["dest"], rel))
                    why = deleter.check(it, src)
                    if why and why != "already gone":
                        problems.append(f"{src}: {why}")
                        continue
                    try:
                        os.makedirs(os.path.dirname(dst), exist_ok=True)
                        try:
                            os.rename(src, dst)
                        except OSError:
                            shutil.move(src, dst)
                        if os.path.lexists(dst) and not os.path.lexists(src):
                            moved.append({"from": src, "to": dst})
                        else:
                            problems.append(f"{src}: move could not be checked")
                    except OSError as ex:
                        problems.append(f"{os.path.basename(src)}: {ex}")
                undo += moved
                if moved and not problems:
                    done.append({"id": e["id"], "name": e["name"], "size": e["size"],
                                 "how": "archived to " + place_short(plan["dest"], cfg.home)})
                else:
                    skipped.append({"name": e["name"], "why": "; ".join(problems) or "nothing moved"})
    plan["applied"] = True
    plans = [plan if p.get("id") == plan["id"] else p for p in read_json(state_path(cfg, "plans.json"), [])]
    write_json(state_path(cfg, "plans.json"), plans)
    freed = sum(d["size"] for d in done)
    act = None
    if done:
        acts = read_actions(cfg)
        hows = {e.get("how") for e in plan["entries"]}
        if action == "merge":
            undo_kind = "yes"
        elif action == "archive":
            undo_kind = "yes"
        elif hows <= {"Trash"}:
            undo_kind = "until the Trash is emptied"
        elif "Trash" in hows:
            undo_kind = "Trash items only"
        else:
            undo_kind = "no"
        verb = {"merge": "Merged", "archive": "Archived", "remove": "Removed"}[action]
        act = {"id": next_id("a", [a.get("id") for a in acts]), "t": int(time.time()), "action": action,
               "summary": f"{verb} {len(done)} item{'s' if len(done) != 1 else ''} · {human(freed)}",
               "bytes": freed, "names": [d["name"] for d in done][:50], "undo_kind": undo_kind,
               "undo": undo, "undone": False, "verified": True, "plan": plan["id"]}
        save_action(cfg, act)
        if action in ("remove", "merge"):
            add_history(cfg, {"t": int(time.time()), "kind": "freed", "mode": action,
                              "bytes": freed, "count": len(done)})
        write_log(cfg, action, done, skipped)
    return {"ok": not skipped, "done": done, "skipped": skipped, "freed": freed,
            "action": act["id"] if act else None}


def write_log(cfg, action, done, skipped):
    try:
        logp = os.path.join(cfg.home, f"{APP_SLUG}-log.csv")
        new = not os.path.exists(logp)
        with open(logp, "a", newline="") as fh:
            w = csv.writer(fh)
            if new:
                w.writerow(["time", "mode", "name", "size_bytes", "ok", "how", "detail"])
            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            for r in done:
                w.writerow([now, action, r["name"], r["size"], True, r["how"], ""])
            for r in skipped:
                w.writerow([now, action, r["name"], "", False, "", r["why"]])
    except OSError:
        pass


def find_in_trash(cfg, path, dev, ino):
    trash = trash_dir_for(path, cfg.home)
    try:
        for e in os.scandir(trash):
            try:
                st = e.stat(follow_symlinks=False)
            except OSError:
                continue
            if st.st_ino == ino and st.st_dev == dev:
                return e.path
    except OSError:
        pass
    return None


def undo_action(cfg, aid):
    acts = read_actions(cfg)
    act = next((a for a in acts if a.get("id") == aid), None)
    if not act:
        raise ValueError(f"no action {aid}")
    if act.get("undone"):
        raise ValueError("already undone")
    if act.get("undo_kind") == "no":
        raise ValueError("this action can't be undone")
    back, problems = [], []
    for u in act.get("undo", []):
        try:
            if act["action"] == "merge":
                if not os.path.isfile(u["path"]):
                    problems.append(f"{u['path']}: gone")
                    continue
                unmerge_file(u["path"], u["hash"])
                back.append(u["path"])
            elif act["action"] == "archive":
                if os.path.lexists(u["from"]):
                    problems.append(f"{u['from']}: something is already back at the old place")
                    continue
                if not os.path.lexists(u["to"]):
                    problems.append(f"{u['to']}: no longer in the archive folder")
                    continue
                os.makedirs(os.path.dirname(u["from"]), exist_ok=True)
                try:
                    os.rename(u["to"], u["from"])
                except OSError:
                    shutil.move(u["to"], u["from"])
                back.append(u["from"])
            elif act["action"] == "remove":
                if os.path.lexists(u["path"]):
                    problems.append(f"{u['path']}: something is already back at the old place")
                    continue
                found = find_in_trash(cfg, u["path"], u["dev"], u["ino"])
                if not found:
                    problems.append(f"{os.path.basename(u['path'])}: not in the Trash any more")
                    continue
                os.makedirs(os.path.dirname(u["path"]), exist_ok=True)
                os.rename(found, u["path"])
                back.append(u["path"])
            elif act["action"] == "protect":
                set_protect(cfg, u["path"], False)
                back.append(u["path"])
        except OSError as ex:
            problems.append(f"{u.get('path') or u.get('from')}: {ex}")
    if back:
        act["undone"] = not problems
        act["undone_t"] = int(time.time())
        act["undo_note"] = f"{len(back)} put back" + (f", {len(problems)} not" if problems else "")
        update_action(cfg, act)
    return {"ok": not problems and bool(back), "back": back, "problems": problems}


def protect_action(cfg, path, on=True):
    set_protect(cfg, path, on)
    acts = read_actions(cfg)
    act = {"id": next_id("a", [a.get("id") for a in acts]), "t": int(time.time()),
           "action": "protect" if on else "unprotect",
           "summary": ("Protected " if on else "Unprotected ") + place_short(cfg.expand(path), cfg.home),
           "bytes": 0, "names": [], "undo_kind": "yes" if on else "no",
           "undo": [{"path": cfg.expand(path)}] if on else [], "undone": False, "verified": True}
    save_action(cfg, act)
    return act


# ---------------------------------------------------------------------------
# CSV
# ---------------------------------------------------------------------------
def inventory_csv(items):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["category", "name", "path", "size_bytes", "size", "modified", "last_opened",
                "files", "kind", "can_delete", "removed_by", "duplicate_set", "notes"])
    fmt = lambda t: datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M") if t else ""
    for i in items:
        w.writerow([i.category, i.name, i.main, i.size, human(i.size), fmt(i.modified),
                    fmt(i.opened), len(i.paths), i.kind, "yes" if i.deletable else "no",
                    i.method or "", i.dup_group or "", " | ".join(i.notes)])
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Web app
# ---------------------------------------------------------------------------
def scan_label(mode):
    if mode.startswith("ws:"):
        w, d = parse_ws_mode(mode)
        return f"{d} scan of {WS_NAME[w]}"
    if mode in ("quick", "full"):
        return f"{mode} scan of all four workspaces"
    if mode.startswith("area:"):
        return "scan of " + AREAS[mode[5:]][0]
    if mode in ("dups", "dups-full"):
        return "full duplicate scan"
    if mode == "dups-quick":
        return "quick duplicate scan"
    return mode + " scan"


class StaleScan(Exception):
    """The page's selection belongs to an older scan."""


class App:
    def __init__(self, cfg, deleter, locked=False, clone=None):
        """Read-only until the person confirms a preview on the page.
        locked: nothing can be changed from the page at all (--read-only)."""
        self.cfg = cfg
        self.deleter = deleter
        self.locked = locked
        self.clone = clone
        self.lock = threading.Lock()
        self.items = []
        self.by_id = {}
        self.scanning = False
        self.message = ""
        self.errors = []
        self.scanned_at = None
        self.scan_mode = None
        self.insights = []
        self.scan_id = 0          # goes up with every scan started; the page and deletes check it
        self.current = None       # the running Scanner
        self.partial = False
        self.dup_status = "not_checked"
        self.dup_scope = ""
        self.hash_cache = load_checks(cfg)   # file hashes, kept between scans and launches
        self.profile = None
        self.versions = []
        self.variants = []
        self.denied = []
        self.docker = None
        self.restored = None      # when the results are the last scan, reopened after a restart

    def restore_last(self):
        """Open the last scan made by this version again, so a restart doesn't mean a new scan.
        Actions on it still check every file again before anything changes."""
        try:
            d, items = load_last_scan(self.cfg)
        except (ValueError, KeyError, TypeError):
            return False
        if "profile" not in d or not d.get("mode") or not valid_mode(d["mode"]):
            return False
        mark_protected(items, read_protect(self.cfg))
        with self.lock:
            self.items, self.by_id = items, {i.id: i for i in items}
            self.scan_id += 1
            self.scan_mode = d["mode"]
            self.profile, self.insights = d.get("profile"), d.get("insights") or []
            self.versions, self.variants = d.get("versions") or [], d.get("variants") or []
            self.dup_status, self.dup_scope = d.get("dup_status") or "not_checked", d.get("dup_scope") or ""
            self.errors, self.denied, self.docker = d.get("errors") or [], d.get("denied") or [], d.get("docker")
            self.partial = bool(d.get("stopped"))
            self.scanned_at = d.get("t")
            label = scan_label(d["mode"])
            self.message = f"{label[:1].upper() + label[1:]}, from {datetime.fromtimestamp(d['t']).strftime('%b %-d, %-I:%M %p')}"
            self.restored = {"t": d.get("t")}
        return True

    def start_scan(self, mode="quick"):
        """Start a scan. A scan already running is stopped and its results are dropped."""
        if mode == "dups":
            mode = "dups-full"
        if not valid_mode(mode):
            raise ValueError("bad scan mode")
        with self.lock:
            if self.current is not None:
                self.current.stop_event.set()
            self.scan_id += 1
            sid = self.scan_id
            sc = Scanner(self.cfg, progress=lambda m: self._progress(sid, m), mode=mode,
                         hash_cache=self.hash_cache)
            self.current = sc
            self.scanning = True
            self.scan_mode = mode
            self.partial = False
            self.items, self.by_id, self.insights = [], {}, []
            self.message = "Starting " + scan_label(mode) + "…"
        threading.Thread(target=self._scan, args=(sc, sid, mode), daemon=True).start()
        return sid

    def stop_scan(self):
        with self.lock:
            if self.current is None:
                return False
            self.current.stop_event.set()
            self.message = "Stopping…"
            return True

    def _scan(self, sc, sid, mode):
        t0 = time.time()
        try:
            items = sc.scan()
        except Exception as ex:
            items = []
            sc.errors.append(f"the scan stopped with an error: {ex}")
            LOG.error("scan %s failed:\n%s", mode, traceback.format_exc())
        with self.lock:
            if sid != self.scan_id:
                return  # replaced by a newer scan: drop these results
            self.current = None
            self.items = items
            self.by_id = {i.id: i for i in items}
            self.errors = sc.errors
            self.insights = sc.insights
            self.partial = sc.stopped
            self.dup_status = sc.dup_status
            self.dup_scope = sc.dup_scope
            self.profile = sc.profile
            self.versions = sc.versions
            self.variants = sc.variants
            self.denied = sc.denied
            self.docker = sc.docker_status
            if not sc.stopped and sc.profile and (mode in ("quick", "full") or mode.startswith("ws:")):
                add_history(self.cfg, {"t": int(time.time()), "kind": "scan", "mode": mode,
                                       "total": sc.profile["total"], "by_kind": sc.profile["by_kind"],
                                       "untouched": sc.profile["untouched"], "ws": sc.profile["ws"]})
            self.scanning = False
            self.scanned_at = time.time()
            took = time.time() - t0
            label = scan_label(mode)
            label = label[:1].upper() + label[1:]
            self.message = (f"{label} stopped after {took:.0f} s: "
                            "showing what it found so far" if sc.stopped else
                            f"{label} finished in {took:.0f} s") + work_note(sc.stats)
            self.restored = None
        LOG.info("%s: %d items, %d errors", self.message, len(items), len(sc.errors))
        try:
            save_last_scan(self.cfg, sc, took)
        except (OSError, TypeError, ValueError) as ex:
            LOG.warning("couldn't save the scan for next time: %s", ex)

    def _progress(self, sid, msg):
        with self.lock:
            if sid == self.scan_id and not self.message.startswith("Stopping"):
                self.message = msg

    def forget_checks(self):
        with self.lock:
            if self.scanning:
                raise ValueError("a scan is running: stop it first")
            forget_checks(self.cfg, self.hash_cache)
        return True

    def state(self):
        with self.lock:
            if self.scanning:   # while a scan runs the page needs only its progress: keep each poll light
                return {
                    "scanning": True, "message": self.message, "errors": self.errors, "locked": self.locked,
                    "home": self.cfg.home, "scan_mode": self.scan_mode, "scan_id": self.scan_id,
                    "progress": (dict(self.current.stats, listed=len(self.current.items))
                                 if self.current is not None else None),
                    "launch": LAUNCH[0], "app_name": APP_NAME, "tagline": APP_TAGLINE, "version": VERSION,
                    "items": [], "insights": [], "versions": [], "variants": [], "profile": None,
                }
            return {
                "on_battery": on_battery(),
                "checks": {"on": self.cfg.keep_checks, "count": len(self.hash_cache)},
                "scanning": self.scanning, "message": self.message, "errors": self.errors,
                "locked": self.locked, "home": self.cfg.home,
                "workspaces": [[k, n, d] for k, n, d in WORKSPACES],
                "versions": self.versions if not self.scanning else [],
                "variants": self.variants if not self.scanning else [],
                "actions": read_actions(self.cfg)[-40:], "protect": read_protect(self.cfg),
                "merge": merge_status(self.cfg),
                "archive_folder": self.cfg.archive_folder or "",
                "roots": self.cfg.walk_roots(), "categories": CATEGORIES,
                "scan_mode": self.scan_mode, "quick_note": QUICK_NOTE,
                "areas": [[k, v[0]] for k, v in AREAS.items()],
                "insights": self.insights if not self.scanning else [],
                "scanned_at": self.scanned_at, "version": VERSION,
                "scan_id": self.scan_id, "partial": self.partial,
                "dup_status": self.dup_status, "dup_scope": self.dup_scope,
                "progress": (dict(self.current.stats, listed=len(self.current.items))
                             if self.current is not None else None),
                "denied": self.denied, "docker": self.docker, "restored": self.restored,
                "log_path": log_path_short(self.cfg), "launch": LAUNCH[0],
                "profile": self.profile if not self.scanning else None,
                "history": read_history(self.cfg)[-60:], "history_on": self.cfg.history,
                "history_path": self.cfg.history_path().replace(self.cfg.home, "~", 1),
                "app_name": APP_NAME, "tagline": APP_TAGLINE,
                "items": [i.to_json() for i in self.items] if not self.scanning else [],
            }

    def _items_for(self, ids, scan_id):
        with self.lock:
            if self.scanning:
                raise ValueError("a scan is running")
            if scan_id is not None and int(scan_id) != self.scan_id:
                raise StaleScan()
            return [self.by_id[int(i)] for i in ids if int(i) in self.by_id], list(self.items)

    def analyse(self, item_id):
        with self.lock:
            it = self.by_id.get(int(item_id))
            if not it:
                raise ValueError("that item is gone; scan again")
            return analyse_item(it, self.items, self.cfg.home)

    def plan(self, action, ids, scan_id=None, dest=None, permanent=False, keep_id=None):
        items, all_items = self._items_for(ids, scan_id)
        if not items:
            raise ValueError("nothing selected")
        return make_plan(self.cfg, action, items, all_items, dest=dest, permanent=permanent,
                         keep_id=keep_id, hash_cache=self.hash_cache)

    def apply(self, plan_id, ack_unknown=False):
        if self.locked:
            raise ValueError("started read-only (--read-only): nothing can be changed from the page")
        plan = load_plan(self.cfg, plan_id)
        res = apply_plan(self.cfg, plan, self.deleter, ack_unknown=ack_unknown, clone=self.clone)
        done = {d["id"] for d in res["done"]}
        with self.lock:
            if plan["action"] == "merge":
                for i in self.items:
                    if i.id in done:
                        i.notes.append("merged: now shares space with the file kept")
                        i.extra["merged"] = True
            else:
                gone = set(done)
                self.items = [i for i in self.items if i.id not in gone]
                self.by_id = {i.id: i for i in self.items}
        return res

    def protect(self, ids=(), path=None, on=True):
        paths = [path] if path else [i.main for i in self._items_for(ids, None)[0]]
        acts = [protect_action(self.cfg, p, on) for p in paths if p]
        with self.lock:
            mark_protected(self.items, read_protect(self.cfg))
        return acts

    def undo(self, aid):
        if self.locked:
            raise ValueError("started read-only (--read-only)")
        res = undo_action(self.cfg, aid)
        with self.lock:
            mark_protected(self.items, read_protect(self.cfg))
        return res

    def merge_check(self):
        if self.locked:
            raise ValueError("started read-only (--read-only)")
        return merge_check(self.cfg, clone=self.clone)

    def set_archive_folder(self, path):
        path = self.cfg.expand(path)
        why = Deleter(self.cfg).check_dest(path, [])
        if why:
            raise ValueError(why)
        self.cfg.archive_folder = path
        conf_path = state_path(self.cfg, "config.json")
        conf = read_json(conf_path, {})
        conf["archive_folder"] = place_short(path, self.cfg.home)
        write_json(conf_path, conf)
        return path

    def choose_folder(self):
        """Ask Finder for a folder (macOS only)."""
        if sys.platform != "darwin":
            return None
        code, out, _ = run(["osascript", "-e", 'POSIX path of (choose folder with prompt '
                            '"Archive the selected items in:")'], timeout=600)
        return out.strip() or None if code == 0 else None

    def reveal(self, item_id):
        it = self.by_id.get(item_id)
        if not it or not it.main or not os.path.lexists(it.main):
            return False
        if sys.platform == "darwin":
            run(["open", "-R", it.main], timeout=10)
            return True
        return False


LOG = logging.getLogger(APP_SLUG)


def setup_log(cfg):
    """A small local log (two files of at most 1 MB) for when something goes wrong. It stays on
    this Mac; it can contain file paths, so look through it before sending it to anyone."""
    path = state_path(cfg, APP_SLUG + ".log")
    if any(getattr(h, "baseFilename", None) == path for h in LOG.handlers):
        return path
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        h = logging.handlers.RotatingFileHandler(path, maxBytes=1_000_000, backupCount=1, encoding="utf-8")
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        LOG.addHandler(h)
        LOG.setLevel(logging.INFO)
        LOG.propagate = False
    except OSError:
        pass
    return path


def log_path_short(cfg):
    return place_short(state_path(cfg, APP_SLUG + ".log"), cfg.home)


def read_session(cfg):
    """The page's port and key from the last run, so an open page can reconnect after a restart.
    Kept for a week, readable only by you."""
    s = read_json(state_path(cfg, "session.json"), {})
    if not isinstance(s, dict) or time.time() - (s.get("t") or 0) > 7 * DAY:
        return {}
    return s


def write_session(cfg, port, token):
    path = state_path(cfg, "session.json")
    try:
        write_json(path, {"t": int(time.time()), "port": port, "token": token})
        os.chmod(path, 0o600)
    except OSError:
        pass


def make_handler(app, token, port_ref):
    class Handler(BaseHTTPRequestHandler):
        server_version = "MacCleanup/" + VERSION

        def log_message(self, *a):
            pass

        def _host_ok(self):
            host = (self.headers.get("Host") or "").lower()
            port = port_ref[0]
            return host in (f"127.0.0.1:{port}", f"localhost:{port}")

        def _token_ok(self, qs):
            t = self.headers.get("X-Token") or (qs.get("t") or [""])[0]
            return secrets.compare_digest(t, token)

        def _send(self, code, body, ctype="application/json", extra=None):
            data = body if isinstance(body, bytes) else body.encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def _fail(self, ex):
            LOG.error("%s %s failed:\n%s", self.command, urlparse(self.path).path, traceback.format_exc())
            where = log_path_short(app.cfg)
            print(f"{APP_NAME}: something went wrong ({type(ex).__name__}: {ex}). Details are in {where}.",
                  file=sys.stderr)
            try:
                self._send(500, json.dumps({"error": f"Something went wrong inside {APP_NAME} "
                                                     f"({type(ex).__name__}: {ex}). The details are in {where}."}))
            except OSError:
                pass

        def do_GET(self):
            try:
                self._get()
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception as ex:
                self._fail(ex)

        def do_POST(self):
            try:
                self._post()
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception as ex:
                self._fail(ex)

        def _get(self):
            u = urlparse(self.path)
            qs = parse_qs(u.query)
            if not self._host_ok() or not self._token_ok(qs):
                return self._send(403, "Forbidden. Use the link printed in Terminal.", "text/plain")
            if u.path == "/":
                return self._send(200, PAGE.replace("{{APP_NAME}}", html_escape(APP_NAME)).replace("{{APP_TAGLINE}}", html_escape(APP_TAGLINE)), "text/html; charset=utf-8", {
                    "Content-Security-Policy": "default-src 'self'; script-src 'unsafe-inline'; "
                                               "style-src 'unsafe-inline'; connect-src 'self'"})
            if u.path == "/api/state":
                return self._send(200, json.dumps(app.state()))
            if u.path == "/api/ping":
                return self._send(200, json.dumps({"ok": True, "scan_id": app.scan_id, "scanning": app.scanning,
                                                   "version": VERSION}))
            if u.path == "/api/inventory.csv":
                with app.lock:
                    data = inventory_csv(app.items)
                fn = f"{APP_SLUG}-inventory-{datetime.now().strftime('%Y%m%d-%H%M')}.csv"
                return self._send(200, data, "text/csv; charset=utf-8",
                                  {"Content-Disposition": f'attachment; filename="{fn}"'})
            return self._send(404, "{}")

        def _post(self):
            u = urlparse(self.path)
            qs = parse_qs(u.query)
            origin = self.headers.get("Origin")
            port = port_ref[0]
            if (not self._host_ok() or not self.headers.get("X-Token") or not self._token_ok(qs)
                    or (origin and origin not in (f"http://127.0.0.1:{port}", f"http://localhost:{port}"))):
                return self._send(403, '{"error":"forbidden"}')
            try:
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}") if n else {}
            except ValueError:
                return self._send(400, '{"error":"bad json"}')
            try:
                if u.path == "/api/scan":
                    sid = app.start_scan(body.get("mode", "quick"))
                    return self._send(200, json.dumps({"ok": True, "scan_id": sid}))
                if u.path == "/api/history/clear":
                    return self._send(200, json.dumps({"ok": clear_history(app.cfg)}))
                if u.path == "/api/checks/forget":
                    return self._send(200, json.dumps({"ok": app.forget_checks()}))
                if u.path == "/api/stop":
                    return self._send(200, json.dumps({"ok": app.stop_scan()}))
                if u.path == "/api/choose-folder":
                    return self._send(200, json.dumps({"path": app.choose_folder()}))
                if u.path == "/api/analyse":
                    return self._send(200, json.dumps(app.analyse(body.get("id", 0))))
                if u.path == "/api/plan":
                    try:
                        plan = app.plan(body.get("action"), body.get("ids", []), body.get("scan_id"),
                                        body.get("dest"), bool(body.get("permanent")), body.get("keep"))
                    except StaleScan:
                        return self._send(409, '{"error":"a new scan has run since you selected these; select again"}')
                    return self._send(200, json.dumps(plan))
                if u.path == "/api/apply":
                    if body.get("confirm") != "yes":
                        return self._send(400, '{"error":"not confirmed"}')
                    return self._send(200, json.dumps(app.apply(str(body.get("plan")), bool(body.get("ack_unknown")))))
                if u.path == "/api/undo":
                    if body.get("confirm") != "yes":
                        return self._send(400, '{"error":"not confirmed"}')
                    return self._send(200, json.dumps(app.undo(str(body.get("action")))))
                if u.path == "/api/protect":
                    acts = app.protect(body.get("ids", []), body.get("path"), bool(body.get("on", True)))
                    return self._send(200, json.dumps({"ok": True, "actions": acts}))
                if u.path == "/api/merge-check":
                    return self._send(200, json.dumps(app.merge_check()))
                if u.path == "/api/archive-folder":
                    return self._send(200, json.dumps({"path": app.set_archive_folder(body.get("path") or "")}))
                if u.path == "/api/reveal":
                    return self._send(200, json.dumps({"ok": app.reveal(int(body.get("id", 0)))}))
                if u.path == "/api/quit":
                    self._send(200, '{"ok":true}')
                    threading.Thread(target=self.server.shutdown, daemon=True).start()
                    return
            except ValueError as ex:
                LOG.info("%s refused: %s", u.path, ex)
                return self._send(400, json.dumps({"error": str(ex)}))
            return self._send(404, '{"error":"unknown request"}')

    return Handler


PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{{APP_NAME}} · {{APP_TAGLINE}}</title>
<style>
:root{--bg:#f5f6f8;--card:#fff;--ink:#16181d;--muted:#5f6672;--line:#e4e7ec;--grid:#eceef1;--axis:#c9ced6;--accent:#2f6fde;
--warn:#b45309;--danger:#c62828;--ok:#1b7f45;--chip:#eef1f5;--shadow:0 1px 2px rgba(16,24,40,.05),0 4px 14px rgba(16,24,40,.05);
--ai-q:#7b5cf0;--creator-q:#e0622a;--developer-q:#0f9d84;--general-q:#2f7de0;--ai:#7b5cf0;--creator:#e8692f;--ai-t:#efeafd;--creator-t:#fdeee6;--developer-t:#e2f4f0;--general-t:#e6f0fc;--accent-t:#e9f1fd;--ok-t:#e7f4eb;--warn-t:#fcf1e3;--wst:var(--accent-t);--developer:#0f9d84;--general:#2f7de0;--ws:var(--accent);--logo:#2f6fde;
--k1:#257de0;--k2:#f47230;--k3:#00b894;--k4:#f2a600;--k5:#ee7fac;--k6:#008a17;--k7:#6a4ce2;--k8:#ec4647}
@media (prefers-color-scheme: dark){:root:not(.light){--bg:#0e0f12;--card:#17191d;--ink:#eceef2;--muted:#9aa1ac;--line:#2a2e36;--grid:#262a31;--axis:#434954;--accent:#4d8ff0;
--warn:#f0a44b;--danger:#ff6b6b;--ok:#53c556;--chip:#23262d;--shadow:0 1px 2px rgba(0,0,0,.4);
--ai-q:#6a4fd9;--creator-q:#c95520;--developer-q:#0b8571;--general-q:#2a6bc9;--ai:#9d86f5;--creator:#f58a59;--ai-t:#262040;--creator-t:#3a2519;--developer-t:#123029;--general-t:#172840;--accent-t:#192840;--ok-t:#142a1b;--warn-t:#35271a;--wst:var(--accent-t);--developer:#2fbfa3;--general:#4d95ea;--logo:#4d8ff0;
--k1:#338ced;--k2:#e76624;--k3:#00a888;--k4:#d28e05;--k5:#e24d8b;--k6:#0aac23;--k7:#9887ef;--k8:#eb6263}}
:root.dark{--bg:#0e0f12;--card:#17191d;--ink:#eceef2;--muted:#9aa1ac;--line:#2a2e36;--grid:#262a31;--axis:#434954;--accent:#4d8ff0;
--warn:#f0a44b;--danger:#ff6b6b;--ok:#53c556;--chip:#23262d;--shadow:0 1px 2px rgba(0,0,0,.4);
--ai-q:#6a4fd9;--creator-q:#c95520;--developer-q:#0b8571;--general-q:#2a6bc9;--ai:#9d86f5;--creator:#f58a59;--ai-t:#262040;--creator-t:#3a2519;--developer-t:#123029;--general-t:#172840;--accent-t:#192840;--ok-t:#142a1b;--warn-t:#35271a;--wst:var(--accent-t);--developer:#2fbfa3;--general:#4d95ea;--logo:#4d8ff0;
--k1:#338ced;--k2:#e76624;--k3:#00a888;--k4:#d28e05;--k5:#e24d8b;--k6:#0aac23;--k7:#9887ef;--k8:#eb6263}
body.ws-ai,body.ws-creator,body.ws-developer,body.ws-general{--wsq:var(--cq)}.emptyws button.primary,.foryou button.primary{background:var(--wsq,var(--accent));border-color:var(--wsq,var(--accent))}
body.ws-ai{--ws:var(--ai);--wst:var(--ai-t)}body.ws-creator{--ws:var(--creator);--wst:var(--creator-t)}body.ws-developer{--ws:var(--developer);--wst:var(--developer-t)}body.ws-general{--ws:var(--general);--wst:var(--general-t)}
[hidden]{display:none!important}*{box-sizing:border-box}body{margin:0;font:14.5px/1.5 -apple-system,BlinkMacSystemFont,"SF Pro Text",system-ui,"Segoe UI",sans-serif;background:var(--bg);color:var(--ink);-webkit-font-smoothing:antialiased}
/* app bar */
.appbar{position:sticky;top:0;z-index:6;background:var(--card);backdrop-filter:saturate(1.4) blur(10px);border-bottom:1px solid var(--line);padding:10px 24px;display:flex;gap:16px;align-items:center;min-height:58px}
.brand{all:unset;display:flex;gap:10px;align-items:center;cursor:pointer;border-radius:10px;padding:4px 8px 4px 4px;margin-left:-4px}
.brand:hover{background:var(--chip)}.brand:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.brand svg{width:30px;height:30px;flex:none}.bname{font-weight:700;font-size:17px;letter-spacing:-.01em}
.bname small{display:block;white-space:nowrap;font-weight:500;font-size:11.5px;color:var(--muted);letter-spacing:0;margin-top:-2px}
.wstabs{display:flex;gap:2px;background:var(--chip);padding:3px;border-radius:11px}
.wstabs label{display:flex;cursor:pointer}.wstabs input{position:absolute;opacity:0;width:1px;height:1px}
.wstabs label span{display:flex;gap:7px;align-items:center;padding:6px 14px;border-radius:8px;font-size:13.5px;white-space:nowrap;color:var(--muted)}
.wstabs label span:hover{color:var(--ink)}
.wstabs input:checked+span{background:var(--card);color:var(--ink);font-weight:600;box-shadow:0 1px 3px rgba(0,0,0,.12)}
.wstabs input:focus-visible+span{outline:2px solid var(--accent);outline-offset:1px}
.wdot{width:9px;height:9px;border-radius:3px;background:var(--c,var(--muted));flex:none}
.wt-ai{--c:var(--ai)}.wt-creator{--c:var(--creator)}.wt-developer{--c:var(--developer)}.wt-general{--c:var(--general)}
.wstabs label[hidden]{display:none}
.wstitle{display:flex;gap:8px;align-items:center;font-weight:600;font-size:15px}
.ro{font-size:12.5px;color:var(--ok);font-weight:600;display:flex;gap:6px;align-items:center;white-space:nowrap}.ro svg{width:15px;height:15px}
.subbar{display:flex;gap:12px;align-items:center;flex-wrap:wrap;padding:14px 24px 0;max-width:1320px;margin:0 auto}
.tabs{display:flex;gap:2px;background:var(--chip);padding:3px;border-radius:10px}
.tabs button{border:0;background:transparent;padding:5px 16px;border-radius:8px;color:var(--muted)}
.tabs button:hover{color:var(--ink);border:0}.tabs button.on{background:var(--card);color:var(--ink);box-shadow:0 1px 3px rgba(0,0,0,.12);font-weight:600}
.total{font-size:13px;color:var(--muted)}.total b{color:var(--ink);font-size:14.5px}
/* buttons */
button{font:inherit;padding:7px 14px;border-radius:9px;border:1px solid var(--line);background:var(--card);color:var(--ink);cursor:pointer;transition:border-color .12s,background .12s,box-shadow .12s}
button:hover{border-color:var(--axis)}
button.primary{background:var(--accent);border-color:var(--accent);color:#fff;font-weight:600}button.primary:hover{filter:brightness(1.07)}
button.danger{background:var(--danger);border-color:var(--danger);color:#fff}button:disabled{opacity:.45;cursor:default}
button.ghost{border-color:transparent;background:transparent;color:var(--muted)}button.ghost:hover{background:var(--chip);color:var(--ink)}
button.on{border-color:var(--accent);color:var(--accent)}
:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.spacer{flex:1}
/* home */
#homeView{max-width:1180px;margin:0 auto;padding:44px 24px 64px}
.hero{text-align:center;max-width:760px;margin:0 auto 36px}
.hero .mark{width:64px;height:64px;margin:0 auto 14px}.hero .mark svg{width:64px;height:64px}
.hero h1{font-size:40px;line-height:1.1;letter-spacing:-.025em;margin:0 0 12px}
.lede{font-size:17px;color:var(--muted);margin:0 auto 18px;max-width:640px}
.promise{display:inline-flex;gap:8px;align-items:center;background:var(--ok-t);color:var(--ok);border:1px solid transparent;border-radius:999px;padding:7px 14px;font-size:13.5px;font-weight:600}
.promise svg{width:17px;height:17px;flex:none}
.back{display:flex;gap:12px;align-items:center;justify-content:center;background:var(--card);border:1px solid var(--line);border-radius:12px;padding:10px 14px;margin:0 auto 26px;max-width:760px;font-size:13.5px;box-shadow:var(--shadow)}
.sec{font-size:13px;text-transform:uppercase;letter-spacing:.08em;color:var(--muted);font-weight:700;margin:0 0 14px}
.wsgrid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:16px}
.wsc{background:var(--card);border:1px solid var(--line);border-radius:18px;padding:20px;display:flex;flex-direction:column;gap:12px;box-shadow:var(--shadow);position:relative;overflow:hidden;transition:transform .15s,box-shadow .15s,border-color .15s}
.wsc::before{content:"";position:absolute;inset:0 0 auto 0;height:4px;background:var(--c)}
.wsc:hover{transform:translateY(-2px);box-shadow:0 10px 30px rgba(16,24,40,.10);border-color:var(--c)}
.ws-ai{--c:var(--ai);--ct:var(--ai-t);--cq:var(--ai-q)}.ws-creator{--c:var(--creator);--ct:var(--creator-t);--cq:var(--creator-q)}.ws-developer{--c:var(--developer);--ct:var(--developer-t);--cq:var(--developer-q)}.ws-general{--c:var(--general);--ct:var(--general-t);--cq:var(--general-q)}.ws-all,.ws-dups{--c:var(--accent);--ct:var(--accent-t)}
.wsicon{width:44px;height:44px;border-radius:12px;display:flex;align-items:center;justify-content:center;background:var(--ct,var(--chip));color:var(--c);flex:none}
.wsicon svg{width:24px;height:24px}
.wsc h3{margin:0;font-size:19px;letter-spacing:-.01em}.wsc .what{margin:0;color:var(--muted);font-size:13.5px;line-height:1.45}
.eg{display:flex;flex-wrap:wrap;gap:5px;margin:0;padding:0;list-style:none;align-content:flex-start;min-height:56px}.eg li{font-size:12px;background:var(--chip);border-radius:999px;padding:2px 9px;color:var(--muted)}
.last{font-size:12.5px;color:var(--muted);border-top:1px solid var(--line);padding-top:10px;margin-top:auto}.last b{color:var(--ink);font-size:14px}
.pick{display:grid;grid-template-columns:1fr 1fr;gap:8px}
.pick button{display:flex;flex-direction:column;align-items:flex-start;text-align:left;gap:1px;padding:9px 11px;border-radius:11px}
.pick button b{font-size:14px}.pick button span{font-size:11.5px;color:var(--muted);line-height:1.35;min-height:2.7em}
.pick button.q{background:var(--cq,var(--c));border-color:var(--cq,var(--c));color:#fff}.pick button.q span{color:rgba(255,255,255,.86)}
.pick button.q:hover{filter:brightness(1.07)}.pick button.f:hover{border-color:var(--c)}
.allrow{display:flex;gap:16px;align-items:center;flex-wrap:wrap;background:var(--card);border:1px solid var(--line);border-radius:16px;padding:14px 18px;margin-top:16px}
.allrow .wsicon{width:38px;height:38px;--c:var(--ink);--ct:var(--chip)}.allrow>div{flex:1;min-width:220px}.allrow b{display:block}.allrow span{font-size:13px;color:var(--muted)}
.otherscans{display:flex;gap:10px 18px;align-items:center;flex-wrap:wrap;justify-content:center;font-size:13px;color:var(--muted);margin-top:14px}
.otherscans button{padding:4px 10px;font-size:13px}.otherscans select{font:inherit;font-size:13px;padding:5px 8px;border:1px solid var(--line);border-radius:8px;background:var(--card);color:var(--ink)}
.steps{display:grid;grid-template-columns:repeat(3,1fr);gap:16px;list-style:none;padding:0;margin:40px 0 0}
.steps li{display:flex;gap:12px;align-items:flex-start}.steps .n{width:34px;height:34px;border-radius:50%;background:var(--chip);display:flex;align-items:center;justify-content:center;flex:none;color:var(--ink)}
.steps .n svg{width:18px;height:18px}.steps b{display:block;font-size:15px}.steps span{font-size:13px;color:var(--muted)}
.privacy{display:flex;gap:8px 22px;justify-content:center;flex-wrap:wrap;font-size:12.5px;color:var(--muted);margin-top:34px;padding-top:20px;border-top:1px solid var(--line)}
.privacy span{display:flex;gap:6px;align-items:center;white-space:nowrap}.privacy svg{width:14px;height:14px}
/* scanning */
#scanView{max-width:640px;margin:0 auto;padding:72px 24px}
.scanbox{background:var(--card);border:1px solid var(--line);border-radius:20px;padding:34px 32px 28px;text-align:center;box-shadow:var(--shadow)}
.ring{width:84px;height:84px;margin:0 auto 18px;position:relative}.ring .wsicon{position:absolute;inset:14px;width:56px;height:56px;border-radius:50%}
.ring::before{content:"";position:absolute;inset:0;border-radius:50%;border:3px solid var(--line);border-top-color:var(--c);animation:s 1.1s linear infinite}
.scanbox h2{margin:0 0 4px;font-size:22px;letter-spacing:-.01em}.scanbox .now{color:var(--muted);font-size:13.5px;min-height:20px;word-break:break-word}
.counts{display:grid;grid-template-columns:repeat(3,1fr);gap:10px;margin:22px 0}
.counts div{background:var(--bg);border-radius:12px;padding:10px}.counts b{display:block;font-size:20px;font-variant-numeric:tabular-nums}.counts span{font-size:12px;color:var(--muted)}
.pbar{height:8px;background:var(--chip);border-radius:6px;overflow:hidden;margin:6px 0 4px}.pbar i{display:block;height:100%;background:var(--c);border-radius:6px;transition:width .3s}
.scanbox .note{font-size:12.5px;color:var(--muted);margin-top:16px}
/* results */
main{padding:16px 24px 120px;max-width:1320px;margin:0 auto}
.banner{font-size:13px;color:var(--muted);margin:0 0 14px}
.banner .warn,.callout{display:block}
.callout{background:var(--warn-t);border:1px solid transparent;border-radius:12px;padding:10px 14px;margin:8px 0;color:var(--ink);font-size:13.5px}
.callout b{color:var(--warn)}
.foryou{background:var(--card);border:1px solid var(--line);border-radius:18px;padding:24px 26px;margin-bottom:16px;box-shadow:var(--shadow);position:relative;overflow:hidden}
.foryou::before{content:"";position:absolute;inset:0 0 auto 0;height:4px;background:var(--ws)}
.fy-top{display:flex;gap:24px;align-items:flex-start;flex-wrap:wrap}
.fy-main{flex:1 1 420px;min-width:0}
.big{font-size:46px;font-weight:700;letter-spacing:-.03em;line-height:1;color:var(--ink);margin:6px 0 8px;font-variant-numeric:tabular-nums}
.big small{font-size:15px;font-weight:500;color:var(--muted);letter-spacing:0;margin-left:8px}
.foryou h2{margin:0 0 6px;font-size:17px;line-height:1.4;font-weight:600}.foryou p{margin:0;color:var(--muted)}
.facts{display:grid;grid-template-columns:repeat(3,minmax(150px,1fr));gap:10px;flex:1 1 480px}
.fact{background:var(--bg);border-radius:12px;padding:12px 14px}.fact .l{font-size:12px;color:var(--muted)}.fact .n{font-size:20px;font-weight:650;font-variant-numeric:tabular-nums}.fact .s{font-size:12px;color:var(--muted);line-height:1.35}.upto{font-size:13px;font-weight:500;color:var(--muted)}
.fy-k{font-size:11.5px;text-transform:uppercase;letter-spacing:.07em;color:var(--muted);font-weight:700;margin-top:18px}
.fy-list{margin:6px 0 0;padding:0;list-style:none;counter-reset:f}.fy-list li{display:flex;gap:12px;align-items:center;padding:10px 0;border-top:1px solid var(--line)}
.fy-list li>div{flex:1}.fy-list li>button{flex:none}.fy-list li::before{counter-increment:f;content:counter(f);width:26px;height:26px;border-radius:50%;background:var(--wst);color:var(--ws);display:flex;align-items:center;justify-content:center;font-size:12.5px;font-weight:700;flex:none}
.fy-sz{color:var(--ws);font-weight:650}
.wscards{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;margin:16px 0 0}
.wscard{all:unset;cursor:pointer;background:var(--bg);border:1px solid var(--line);border-radius:14px;padding:12px 14px;display:flex;flex-direction:column;gap:2px;position:relative;transition:border-color .12s,transform .12s}
.wscard:hover,.wscard:focus-visible{border-color:var(--c);transform:translateY(-1px)}
.wscard .hd{display:flex;gap:7px;align-items:center;font-size:12.5px;font-weight:600;color:var(--muted)}
.wscard b{font-size:22px;letter-spacing:-.01em}.wscard .showing{font-size:12px}

.wscard .hd .wdot{background:var(--c)}
.morecharts{margin-top:4px}.morecharts>summary{cursor:pointer;list-style:none;display:inline-flex;gap:8px;align-items:center;font-weight:600;padding:8px 14px;border:1px solid var(--line);border-radius:10px;background:var(--card);margin-bottom:14px}
.morecharts>summary::-webkit-details-marker{display:none}.morecharts>summary::after{content:"▾";color:var(--muted)}.morecharts[open]>summary::after{content:"▴"}
.emptyws{background:var(--card);border:1px dashed var(--line);border-radius:18px;padding:40px 24px;text-align:center;margin-bottom:16px}
.emptyws .wsicon{margin:0 auto 12px;--c:var(--ws);--ct:var(--wst)}.emptyws h2{margin:0 0 6px;font-size:20px}.emptyws p{color:var(--muted);margin:0 auto 16px;max-width:520px}
.lost{position:fixed;inset:0;z-index:30;background:var(--bg);display:flex;align-items:center;justify-content:center;padding:24px}.lost[hidden]{display:none}
.lost .box{max-width:560px;background:var(--card);border:1px solid var(--line);border-radius:20px;padding:30px 30px 24px;text-align:center;box-shadow:var(--shadow)}
.lost h2{font-size:22px;margin:12px 0 6px}.lost p{color:var(--muted);margin:8px 0}.lost ol{text-align:left;color:var(--ink);margin:14px auto;max-width:440px;padding-left:22px}.lost li{margin:6px 0}
.lost code{display:inline-block;background:var(--bg);border:1px solid var(--line);border-radius:7px;padding:2px 7px;font:12.5px ui-monospace,Menlo,monospace;word-break:break-all}
.lost .wait{display:inline-flex;gap:8px;align-items:center;color:var(--muted);font-size:13px;margin-top:10px}
#toast{position:fixed;left:50%;transform:translateX(-50%);bottom:84px;z-index:25;max-width:min(640px,92vw);background:var(--ink);color:var(--card);border-radius:12px;padding:11px 14px 11px 16px;box-shadow:0 10px 30px rgba(0,0,0,.25);display:flex;gap:12px;align-items:flex-start;font-size:13.5px;white-space:pre-line}
#toast[hidden]{display:none}#toast.error{background:var(--danger);color:#fff}#toast.good{background:var(--ok);color:#fff}
#toast button{background:transparent;border:0;color:inherit;padding:0 4px;font-size:16px;line-height:1;opacity:.8}
.more .menu select{font:inherit;padding:6px;border:1px solid var(--line);border-radius:7px;background:var(--card);color:var(--ink);margin:2px 0}
.chip.unk{color:var(--warn);font-weight:600}.chip.prot{color:var(--accent);font-weight:600}.chip.use{color:var(--ink)}
.kv{display:grid;grid-template-columns:110px 1fr;gap:6px 12px;font-size:13.5px;margin:10px 0}.kv>div:nth-child(odd){color:var(--muted)}
.plist{overflow:auto;margin:10px 0;border:1px solid var(--line);border-radius:8px;max-height:40vh}.plist table td{font-size:13px}
.pfacts{display:grid;grid-template-columns:90px 1fr;gap:4px 12px;font-size:13.5px;margin:8px 0}.pfacts>div:nth-child(odd){color:var(--muted)}
.lockbox{background:var(--warn-t);border-radius:8px;padding:10px 12px;margin:8px 0;font-size:13.5px}
.seg label{display:flex;cursor:pointer}.seg input{position:absolute;opacity:0;width:1px;height:1px}
.seg label span{padding:5px 14px;border-radius:6px;font-size:13px;white-space:nowrap}.seg input:checked+span{background:var(--card);font-weight:600;box-shadow:0 1px 2px rgba(0,0,0,.12)}
.seg input:focus-visible+span{outline:2px solid var(--accent);outline-offset:1px}
button.link{border:0;background:transparent;color:inherit;text-decoration:underline;padding:2px 4px;font-size:12.5px}
.more{position:relative}.more summary{list-style:none;cursor:pointer;padding:6px 12px;border:1px solid var(--line);border-radius:8px;font-size:13px}
.more summary::-webkit-details-marker{display:none}.more summary::after{content:" ▾";color:var(--muted)}
.more .menu{position:absolute;right:0;top:36px;background:var(--card);border:1px solid var(--line);border-radius:10px;padding:6px;box-shadow:0 8px 24px rgba(0,0,0,.15);display:flex;flex-direction:column;gap:2px;min-width:170px;z-index:8}
.more .menu button{border:0;text-align:left;background:transparent}.more .menu button:hover{background:var(--chip)}
.h2btn{all:unset;display:flex;gap:10px;align-items:center;cursor:pointer;flex:1}.h2btn:focus-visible{outline:2px solid var(--accent)}
.sub2{font-size:12px;font-weight:600;color:var(--muted);margin:12px 0 6px}
.dupintro{padding:10px 14px;border-top:1px solid var(--line);display:flex;gap:10px;align-items:center;flex-wrap:wrap;font-size:13px}
.why{font-size:12px;color:var(--muted);margin-top:2px}
.filters{background:var(--card);border-bottom:1px solid var(--line);padding:10px 22px;display:flex;gap:14px;align-items:center;flex-wrap:wrap;font-size:13px}
.filters .grp{display:flex;gap:6px;align-items:center}
.filters select,.filters input{font:inherit;padding:5px 7px;border:1px solid var(--line);border-radius:7px;background:var(--bg);color:var(--ink)}
.filters input[type=number]{width:80px}.filters input[type=search]{min-width:220px}
.types{position:relative}.types .menu{display:none;position:absolute;top:34px;left:0;background:var(--card);border:1px solid var(--line);border-radius:10px;padding:8px;max-height:320px;overflow:auto;min-width:200px;box-shadow:0 8px 24px rgba(0,0,0,.15);z-index:6}
.types.open .menu{display:block}.types .menu label{display:flex;gap:6px;padding:3px 4px;white-space:nowrap}
.showing{color:var(--muted)}
.summary{display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:10px;margin-bottom:18px}
.tile{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:12px 14px}
.summary .tile{cursor:pointer;text-align:left;font:inherit;color:inherit;width:100%}
.tile .n{font-size:22px;font-weight:600}.tile .l{color:var(--muted);font-size:12.5px}
.bar{height:5px;border-radius:3px;background:var(--chip);margin-top:8px;overflow:hidden}.bar i{display:block;height:100%;background:var(--accent)}
section{background:var(--card);border:1px solid var(--line);border-radius:12px;margin-bottom:14px;overflow:hidden}
section>h2{margin:0;font-size:15px;padding:12px 14px;display:flex;gap:12px;align-items:center;cursor:pointer;user-select:none}
section>h2 .sz{color:var(--muted);font-weight:500}section>h2 .caret{width:14px;color:var(--muted)}
table{width:100%;border-collapse:collapse}th,td{padding:7px 10px;border-top:1px solid var(--line);text-align:left;vertical-align:top}
th{font-size:12px;color:var(--muted);font-weight:600;cursor:pointer;white-space:nowrap}
td.size{white-space:nowrap;font-variant-numeric:tabular-nums;text-align:right;font-weight:600}
td.date{white-space:nowrap;color:var(--muted);font-size:12.5px}
.path{color:var(--muted);font-size:12px;word-break:break-all}
.chip{display:inline-block;background:var(--chip);border-radius:20px;padding:1px 8px;font-size:11.5px;margin:2px 4px 0 0;color:var(--muted)}
.chip.dup{color:var(--warn)}.chip.inside{color:var(--accent)}
.chip.differs{color:var(--warn);font-weight:600}.chip.same{color:var(--ok)}
tr.sethead td{padding-top:14px;border-bottom:none}tr.sethead .acts{display:flex;gap:8px;margin-top:6px;flex-wrap:wrap}
tr.setrow td:nth-child(2){padding-left:18px}
tr.sel{background:var(--accent-t)}
a.lnk{color:var(--accent);cursor:pointer;font-size:12px;text-decoration:none}
/* overview */
.stats{display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:10px;margin-bottom:14px}
.stats .s{font-size:12.5px;color:var(--muted);margin-top:2px}
.grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px;align-items:start}.grid>.col{display:flex;flex-direction:column;gap:16px;min-width:0}
@media (max-width:900px){.grid{grid-template-columns:minmax(0,1fr)}}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px 16px}
.card h3{margin:0 0 2px;font-size:15px}.card .sub{color:var(--muted);font-size:12.5px;margin-bottom:12px}
.card .head{display:flex;gap:6px 12px;align-items:flex-start;flex-wrap:wrap}.card .head>div:first-child{flex:1 1 240px;min-width:0}.card .head .seg{flex:none}
.seg{display:flex;gap:2px;background:var(--chip);padding:2px;border-radius:8px}.seg button{border:0;background:transparent;padding:3px 10px;font-size:12.5px;border-radius:6px}.seg button.on{background:var(--card);font-weight:600}
.hb{display:grid;grid-template-columns:minmax(120px,190px) 1fr auto;gap:6px 10px;align-items:center;font-size:13px}
.hb .nm{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.hb .tr{height:14px;background:transparent;border-radius:0 4px 4px 0;overflow:hidden;display:flex}
.hb .tr i{display:block;height:100%;border-radius:0 4px 4px 0;min-width:2px}
.hb .v{font-variant-numeric:tabular-nums;color:var(--muted);white-space:nowrap;font-size:12.5px}.hb .v b{color:var(--ink);font-weight:600}
.dot{display:inline-block;width:9px;height:9px;border-radius:50%;margin-right:6px;vertical-align:0}
.legend{display:flex;flex-wrap:wrap;gap:4px 14px;font-size:12px;color:var(--muted);margin-top:8px}
svg text{fill:var(--muted);font-size:11px;font-family:system-ui,-apple-system,sans-serif}
svg .gl{stroke:var(--grid);stroke-width:1}svg .ax{stroke:var(--axis);stroke-width:1}
.top10{width:100%;border-collapse:collapse;font-size:13px}.top10 td{border-top:1px solid var(--line);padding:6px 6px;vertical-align:middle}
.top10 td.sz{text-align:right;font-weight:600;white-space:nowrap;font-variant-numeric:tabular-nums}
.top10 .nm{max-width:330px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.empty{color:var(--muted);font-size:13px;padding:10px 0}
.ins{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px 16px;margin-bottom:12px}
.ins h3{margin:0;font-size:15px;display:flex;gap:10px;align-items:baseline}.ins h3 .b{font-size:12.5px;font-weight:600;border-radius:20px;padding:1px 9px}
.ins.save h3 .b{background:var(--ok-t);color:var(--ok)}.ins.tip h3 .b,.ins.info h3 .b{background:var(--chip);color:var(--muted)}
.ins ul{margin:8px 0 6px;padding-left:20px}.ins li{margin:3px 0}
.ins pre{background:var(--bg);border:1px solid var(--line);border-radius:8px;padding:8px 10px;margin:6px 0;font:12.5px ui-monospace,Menlo,monospace;white-space:pre-wrap}
.ins .acts{display:flex;gap:8px;margin-top:8px}
#tip{position:fixed;pointer-events:none;background:var(--ink);color:var(--card);font-size:12px;padding:5px 8px;border-radius:6px;display:none;z-index:20;white-space:nowrap}
footer{position:fixed;bottom:0;left:0;right:0;background:var(--card);border-top:1px solid var(--line);padding:12px 22px;display:flex;gap:14px;align-items:center;z-index:5;box-shadow:0 -4px 16px rgba(0,0,0,.06)}
footer[hidden],.filters[hidden]{display:none}
.modal{position:fixed;inset:0;background:rgba(0,0,0,.45);display:none;align-items:center;justify-content:center;z-index:10}
.modal .box{background:var(--card);border-radius:14px;max-width:820px;width:92%;max-height:86vh;display:flex;flex-direction:column;padding:20px}
.modal ul{overflow:auto;margin:10px 0;flex:1;border:1px solid var(--line);border-radius:8px;padding:10px 10px 10px 28px}
.modal li{margin:3px 0}.modal .row{display:flex;gap:10px;align-items:center;margin-top:12px;flex-wrap:wrap}
.warn{color:var(--warn)}.bad{color:var(--danger)}.good{color:var(--ok)}
.spin{display:inline-block;width:14px;height:14px;border:2px solid var(--line);border-top-color:var(--accent);border-radius:50%;animation:s 1s linear infinite;vertical-align:-2px;margin-right:8px}
@keyframes s{to{transform:rotate(360deg)}}
label.opt{display:flex;gap:6px;align-items:center}

/* refinements */
.card{border-radius:16px;padding:18px 20px;box-shadow:var(--shadow)}.card h3{font-size:16px}.card .sub{margin-bottom:14px}
section{border-radius:14px;box-shadow:var(--shadow)}
.tile{border-radius:14px}
footer{padding:12px 24px;background:var(--card);backdrop-filter:blur(10px)}
.modal{background:rgba(10,12,16,.5)}.modal .box{border-radius:18px;box-shadow:0 24px 60px rgba(0,0,0,.25)}
.filters{max-width:1320px;margin:12px auto 0;border:1px solid var(--line);border-radius:14px;padding:10px 16px}
.more .menu button{padding:8px 10px;border-radius:7px;font-size:13.5px}
.seg{display:flex;gap:2px;background:var(--chip);padding:2px;border-radius:8px}
@media (max-width:1100px){.wsgrid{grid-template-columns:repeat(2,1fr)}.wscards{grid-template-columns:repeat(2,1fr)}}
@media (max-width:860px){.appbar{flex-wrap:wrap;padding:8px 14px;gap:8px 12px}.appbar .wstabs{order:5;flex-basis:100%;overflow-x:auto}
 .ro span{display:none}.subbar{padding:12px 14px 0}main{padding:12px 12px 130px}.filters{margin:10px 12px 0}
 .facts{grid-template-columns:1fr 1fr 1fr;flex-basis:100%}.big{font-size:38px}footer{padding:10px 14px;flex-wrap:wrap}
 th:nth-child(5),td:nth-child(5){display:none}.hb{grid-template-columns:minmax(90px,130px) 1fr auto}.filters input[type=search]{min-width:0;width:100%}}
@media (max-width:620px){.wsgrid{grid-template-columns:1fr}.steps{grid-template-columns:1fr}.hero h1{font-size:32px}.lede{font-size:15.5px}
 #homeView{padding:28px 14px 48px}.facts{grid-template-columns:1fr}.wscards{grid-template-columns:1fr 1fr}.counts{grid-template-columns:1fr 1fr 1fr}.counts b{font-size:16px}
 .foryou{padding:18px}.wstabs label span{padding:6px 10px}.total{flex-basis:100%;order:9}}
</style></head><body>
<header class="appbar" id="appbar">
  <button class="brand" id="homeBtn" title="Home"><svg viewBox="0 0 32 32" aria-hidden="true"><rect x="1" y="1" width="30" height="30" rx="9" style="fill:var(--logo)"/><path d="M8 12.6c2.6-2.2 5.4 2.2 8 0s5.4-2.2 8 0M8 19.4c2.6-2.2 5.4 2.2 8 0s5.4-2.2 8 0" stroke="#fff" stroke-width="2.3" fill="none" stroke-linecap="round"/></svg><span class="bname">{{APP_NAME}}<small>{{APP_TAGLINE}}</small></span></button>
  <nav class="wstabs" id="wsSeg" role="radiogroup" aria-label="Workspace" hidden>
    <label class="wt-all"><input type="radio" name="ws" value="all" checked><span>All four</span></label>
    <label class="wt-ai"><input type="radio" name="ws" value="ai"><span><i class="wdot"></i>AI</span></label>
    <label class="wt-creator"><input type="radio" name="ws" value="creator"><span><i class="wdot"></i>Creator</span></label>
    <label class="wt-developer"><input type="radio" name="ws" value="developer"><span><i class="wdot"></i>Developer</span></label>
    <label class="wt-general"><input type="radio" name="ws" value="general"><span><i class="wdot"></i>General</span></label>
  </nav>
  <div class="wstitle" id="wsTitle" hidden></div>
  <div class="spacer"></div>
  <div class="ro" id="roText" title="Looking is read-only. Remove, Archive and Merge show a preview and run only when you confirm it."><svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3l7 3v5c0 4.5-3 8-7 10-4-2-7-5.5-7-10V6z"/><path d="M9 12l2 2 4-4"/></svg><span>Read-only until you confirm an action</span></div>
  <details class="more" id="moreMenu"><summary title="More">More</summary><div class="menu" role="menu">
    <button id="histBtn" role="menuitem">History and undo</button>
    <button id="mergeCheckBtn" role="menuitem">Check Merge on this Mac</button><button id="archFolderBtn" role="menuitem">Archive folder…</button>
    <button id="csvBtn" role="menuitem">Export CSV</button><button id="shareBtn" role="menuitem">Save summary picture</button><button id="histClearBtn" role="menuitem">Clear scan history</button><button id="checksBtn" role="menuitem">Forget file checks</button><button id="quitBtn" role="menuitem">Quit {{APP_NAME}}</button></div></details>
</header>
<div id="homeView" hidden></div>
<div id="scanView" hidden></div>
<div id="lostView" class="lost" hidden role="alertdialog" aria-labelledby="lostTitle"></div>
<div id="toast" role="status" aria-live="polite" hidden></div>
<div class="modal" id="askModal" role="dialog" aria-modal="true" aria-labelledby="askText"><div class="box" style="max-width:480px">
  <p id="askText" style="margin:0 0 4px;font-size:15px;white-space:pre-line"></p>
  <div class="row"><div class="spacer"></div><button id="askNo">Cancel</button><button class="primary" id="askYes">OK</button></div>
</div></div>
<div id="resultsView" hidden>
<div class="subbar">
  <nav class="tabs" role="tablist" aria-label="Views"><button id="tabOverview" role="tab" class="on">Overview</button><button id="tabItems" role="tab">Items</button><button id="tabInsights" role="tab">Insights</button></nav>
  <div class="total" id="grand"></div>
  <div class="spacer"></div>
  <button id="filterBtn" aria-expanded="false" aria-controls="filters">Filters</button>
  <button id="newScanBtn" title="Back to Home to pick another scan">New scan</button>
</div>
<div class="filters" id="filters" hidden>
  <div class="grp"><input type="search" id="q" placeholder="Name contains, or *.mp4, voice*" aria-label="Name" title="Matches the name or the path. Use * as a wildcard; separate several with commas."></div>
  <div class="grp types" id="types"><button id="typeBtn" aria-haspopup="true">Type: all</button><div class="menu" id="typeMenu"></div></div>
  <div class="grp"><label for="minSize">Size at least</label> <input type="number" id="minSize" min="0" step="any" placeholder="0">
    <select id="sizeUnit" aria-label="Size unit"><option value="1000000">MB</option><option value="1000000000">GB</option></select></div>
  <div class="grp"><select id="dateField" aria-label="Which date"><option value="modified">Changed</option><option value="opened">Last opened</option></select>
    <select id="datePreset" aria-label="When"><option value="any">any time</option><option value="last7">in the last 7 days</option><option value="last30">in the last 30 days</option>
    <option value="older30">more than 30 days ago</option><option value="older90">more than 3 months ago</option><option value="older180">more than 6 months ago</option>
    <option value="older365">more than a year ago</option><option value="range">between dates…</option></select>
    <span id="rangeBox" style="display:none"><input type="date" id="dFrom" aria-label="From"> to <input type="date" id="dTo" aria-label="To"></span></div>
  <button id="clearFilters">Clear filters</button>
  <div class="spacer"></div>
  <span class="showing" id="showing"></span>
  <button id="selShown" title="Selects every item that matches the filters">Select all shown</button>
</div>
<main>
  <div id="status" class="banner" role="status" aria-live="polite"></div>
  <div id="overview"></div>
  <div id="insightsView" style="display:none"></div>
  <div id="itemsView" style="display:none">
    <div class="summary" id="summary"></div>
    <div id="cats"></div>
  </div>
</main>
<footer id="selbar" hidden>
  <div><b id="selCount">0</b> selected · <b id="selSize">0 B</b></div>
  <div class="spacer"></div>
  <button id="clearBtn">Clear</button>
  <button id="anBtn">Analyse</button>
  <button id="protBtn">Protect</button>
  <button id="archBtn">Archive…</button>
  <button id="remBtn">Remove…</button>
  <button id="mergeBtn">Merge…</button>
</footer>
</div>
<div id="tip"></div>
<div class="modal" id="modal" role="dialog" aria-modal="true" aria-labelledby="mTitle"><div class="box">
  <h2 style="margin:0 0 4px" id="mTitle">Preview</h2>
  <div id="mIntro" class="showing"></div>
  <div id="mBody"></div>
  <div class="row" id="archRow" style="display:none">
    <span>Archive folder:</span><input id="dest" placeholder="~/Archive" style="flex:1;min-width:240px;padding:6px;border-radius:6px;border:1px solid var(--line);background:var(--bg);color:var(--ink)">
    <button id="chooseBtn" title="Pick a folder in Finder">Choose…</button><button id="destApply">Use this folder</button>
  </div>
  <div class="row" id="permRow" style="display:none"><label class="opt"><input type="checkbox" id="permBox"> Delete permanently instead of using the Trash (no undo)</label></div>
  <div class="row" id="ackRow" style="display:none"><label class="opt warn"><input type="checkbox" id="ackBox"> I know what the items marked unknown use are</label></div>
  <div class="row"><div class="spacer"></div>
    <button id="mCancel">Cancel</button><button class="primary" id="mGo">Confirm</button></div>
</div></div>
<div class="modal" id="anModal" role="dialog" aria-modal="true" aria-labelledby="anTitle"><div class="box" style="max-width:640px">
  <h2 style="margin:0" id="anTitle">Analyse</h2>
  <div id="anBody"></div>
  <div class="row"><div class="spacer"></div><button id="anClose">Close</button></div>
</div></div>
<div class="modal" id="histModal" role="dialog" aria-modal="true" aria-labelledby="hTitle"><div class="box" style="max-width:720px">
  <h2 style="margin:0 0 4px" id="hTitle">History and undo</h2>
  <p class="showing">Every change made with {{APP_NAME}}, checked after it ran. Kept only on this Mac.</p>
  <div id="histBody"></div>
  <div class="row"><div class="spacer"></div><button id="histClose">Close</button></div>
</div></div>
<div class="modal" id="shareModal"><div class="box" style="max-width:760px">
  <h2 style="margin:0 0 6px">Summary picture</h2>
  <p class="showing">Totals only: no file names, folders or model names. Nothing is sent anywhere: Save downloads the picture with your browser.</p>
  <img id="shareImg" alt="Summary of what this scan found" style="width:100%;border:1px solid var(--line);border-radius:8px">
  <div class="row"><div class="spacer"></div><button id="shareClose">Close</button><button class="primary" id="shareSave">Save picture</button></div>
</div></div>
<script>
const T=new URLSearchParams(location.search).get('t');
let pollT=null, lastScanId=null, S=null, items=[], selected=new Set(), collapsed=new Set(), sortKey='size', sortDir=-1, view='overview', bucketMode='month', moreOpen=false;
const $=id=>document.getElementById(id);
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function human(n){if(!n)return'0 B';const u=[['TB',1e12],['GB',1e9],['MB',1e6],['KB',1e3]];for(const[k,v]of u)if(n>=v)return(n/v).toFixed(1)+' '+k;return n+' B'}
function date(t){if(!t)return'';const d=new Date(t*1000);return d.toLocaleDateString(undefined,{year:'numeric',month:'short',day:'numeric'})}
function ago(t){if(!t)return'';const days=(Date.now()/1000-t)/86400;if(days<1)return'today';if(days<2)return'yesterday';if(days<60)return Math.round(days)+' days ago';if(days<730)return Math.round(days/30)+' months ago';return (days/365).toFixed(1)+' years ago'}
/*FILTERS-START*/
const DAY=86400;
function makeNameTest(text){
 const terms=String(text||'').split(',').map(t=>t.trim().toLowerCase()).filter(Boolean);
 if(!terms.length)return null;
 const tests=terms.map(t=>{
  if(/[*?]/.test(t)){const re=new RegExp('^'+t.replace(/[.+^${}()|[\]\\]/g,'\\$&').replace(/\*/g,'.*').replace(/\?/g,'.')+'$');
   return i=>re.test(i.name.toLowerCase())||re.test(i.path.toLowerCase().split('/').pop())}
  return i=>i.name.toLowerCase().includes(t)||i.path.toLowerCase().includes(t)});
 return i=>tests.some(f=>f(i))}
function dayStart(s){if(!s)return null;const[y,m,d]=s.split('-').map(Number);return new Date(y,m-1,d).getTime()/1000}
function passes(i,F,now){
 if(F.nameTest&&!F.nameTest(i))return false;
 if(F.types&&F.types.size&&!F.types.has(i.type))return false;
 if(F.minBytes>0&&!(i.size>=F.minBytes))return false;
 if(F.datePreset&&F.datePreset!=='any'){
  const t=i[F.dateField||'modified'];if(!t)return false;const age=now-t;
  switch(F.datePreset){
   case'last7':if(age>7*DAY)return false;break;
   case'last30':if(age>30*DAY)return false;break;
   case'older30':if(age<=30*DAY)return false;break;
   case'older90':if(age<=90*DAY)return false;break;
   case'older180':if(age<=180*DAY)return false;break;
   case'older365':if(age<=365*DAY)return false;break;
   case'range':{const a=dayStart(F.from),b=dayStart(F.to);if(a!==null&&t<a)return false;if(b!==null&&t>=b+DAY)return false;break}}}
 return true}
/*FILTERS-END*/
/*ANALYTICS-START*/
const KINDS=['Models','Video','Audio','Images','Archives, installers & copies','Caches, tools & app data','Project leftovers','Rendered outputs'];
const AUDIO_T=new Set(['mp3','wav','m4a','aac','flac','aif','aiff','ogg','opus','caf']);
const VIDEO_T=new Set(['mp4','mov','m4v','mkv','webm','avi','mpg','mpeg','prores']);
const IMAGE_T=new Set(['png','jpg','jpeg','webp','tif','tiff','heic','bmp','gif','exr']);
const COPIES='Repeated downloads & copies';const MODEL_SAME='Same model file in several places';
const REDOWNLOAD=new Set([0,5,6]);
function kindOf(i){switch(i.category){
 case'Ollama models':case'Hugging Face / MLX models':case'LM Studio models':case'Other AI models & caches':case MODEL_SAME:return 0;
 case'Videos':return 1;case'Audio':return 2;case'Images':return 3;
 case'Archives & installers':return 4;case'Project leftovers':return 6;case'Rendered output folders':return 7;
 case COPIES:case'Duplicate files':return VIDEO_T.has(i.type)?1:AUDIO_T.has(i.type)?2:IMAGE_T.has(i.type)?3:4;
 default:return 5}}
function markNested(list){ // items inside another listed folder, or listed twice, are not counted twice
 const dirs=list.filter(i=>i.kind==='dir').map(i=>i.path.replace(/\/$/,'')+'/');
 const twice=c=>c===COPIES||c===MODEL_SAME||c==='Duplicate files';const elsewhere=new Set(list.filter(i=>!twice(i.category)).map(i=>i.path));
 for(const i of list)i.nested=!!i.in_group||dirs.some(p=>i.path.startsWith(p)&&i.path+'/'!==p)||(twice(i.category)&&elsewhere.has(i.path))}
function weekOf(t){return Math.floor((Math.floor(t/DAY)-4)/7)}
// When most of an item's bytes last changed: a folder can hold old files and one new one.
function bulkDate(i){if(!i.hist||!i.hist.w)return i.modified;let bw=null,bb=-1;for(const[w,b]of Object.entries(i.hist.w))if(b>bb){bb=b;bw=+w}
 return bw===null?i.modified:Math.min(i.modified||Infinity,((bw*7)+4+3)*DAY)}
function dateNote(i){const b=bulkDate(i);if(!i.modified||!b||i.kind!=='dir'&&i.kind!=='group')return 'changed '+ago(i.modified);
 return Math.abs(i.modified-b)<14*DAY||ago(b)===ago(i.modified)?'changed '+ago(i.modified):`most of it changed ${ago(b)}, newest file ${ago(i.modified)}`}
function monthKey(d){return d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')}
function analyze(list,now){
 const base=list.filter(i=>i.deletable&&!i.nested);
 const A={total:0,count:base.length,byKind:KINDS.map(()=>({size:0,count:0})),stale:0,redownload:0,
  weeks:{},months:{},ages:[0,0,0,0,0,0,0],undated:0,types:{},dups:{},places:{}};
 const wNow=weekOf(now);
 const AGE_EDGES=[1,5,14,27,53,105]; // calendar weeks ago: this week, 1-4, 5-13, 14-26, 27-52, 53-104, 105+
 for(const i of base){const k=kindOf(i);A.total+=i.size;A.byKind[k].size+=i.size;A.byKind[k].count++;
  if(REDOWNLOAD.has(k))A.redownload+=i.size;
  if(i.hist){for(const[w,b]of Object.entries(i.hist.w)){const age=wNow-(+w);(A.weeks[w]=A.weeks[w]||KINDS.map(()=>0))[k]+=b;
     let a=0;while(a<AGE_EDGES.length&&age>=AGE_EDGES[a])a++;A.ages[a]+=b;if(age>=26)A.stale+=b}
   for(const[m,b]of Object.entries(i.hist.m))(A.months[m]=A.months[m]||KINDS.map(()=>0))[k]+=b}
  else A.undated+=i.size;
  if((i.kind==='file'||i.kind==='group')&&i.type!=='files'){A.types[i.type]=(A.types[i.type]||0)+i.size}
  if(i.dup_group){(A.dups[i.dup_group]=A.dups[i.dup_group]||[]).push(i)}
  const pl=placeOf(i);A.places[pl]=(A.places[pl]||0)+i.size}
 A.dupSets=Object.values(A.dups).filter(g=>g.length>1).map(g=>({items:g,size:g[0].size,reclaim:(g.length-1)*g[0].size})).sort((a,b)=>b.reclaim-a.reclaim);
 A.dupReclaim=A.dupSets.reduce((a,g)=>a+g.reclaim,0);
 A.largest=[...base].sort((a,b)=>b.size-a.size).slice(0,10);
 return A}
function placeOf(i){const h=(S&&S.home||'').replace(/\/$/,'')+'/';if(i.kind==='docker')return 'Docker images';if(!i.path.startsWith(h))return i.path.split('/').slice(0,3).join('/')||i.path;
 const seg=i.path.slice(h.length).split('/');if(seg[0]==='Library'||seg[0]==='.cache'||seg[0]==='.local')return '~/'+seg.slice(0,2).join('/');return '~/'+seg[0]}
function buckets(A,mode,now){
 const out=[];const d=new Date(now*1000);
 if(mode==='week'){const wNow=weekOf(now);for(let w=wNow-15;w<=wNow;w++){const s=new Date((w*7+4)*DAY*1000);
   out.push({label:s.toLocaleDateString(undefined,{month:'short',day:'numeric'}),title:'week of '+s.toLocaleDateString(undefined,{year:'numeric',month:'short',day:'numeric'}),parts:A.weeks[w]||KINDS.map(()=>0)})}}
 else{for(let k=11;k>=0;k--){const m=new Date(d.getFullYear(),d.getMonth()-k,1);const key=monthKey(m);
   out.push({label:m.toLocaleDateString(undefined,{month:'short'})+(m.getMonth()===0||k===11?' '+String(m.getFullYear()).slice(2):''),title:m.toLocaleDateString(undefined,{year:'numeric',month:'long'}),parts:A.months[key]||KINDS.map(()=>0)})}}
 return out}
function growth(A,now){ // cumulative space by month, last 24 months, older folded into the start
 const keys=Object.keys(A.months).sort();const d=new Date(now*1000);const pts=[];let start=0;
 const first=new Date(d.getFullYear(),d.getMonth()-23,1);const firstKey=monthKey(first);
 for(const k of keys)if(k<firstKey)start+=A.months[k].reduce((a,b)=>a+b,0);
 let run=start;for(let k=23;k>=0;k--){const m=new Date(d.getFullYear(),d.getMonth()-k,1);const key=monthKey(m);run+=(A.months[key]||[]).reduce((a,b)=>a+b,0);
  pts.push({label:m.toLocaleDateString(undefined,{month:'short'})+(m.getMonth()===0||k===23?' '+String(m.getFullYear()).slice(2):''),title:m.toLocaleDateString(undefined,{year:'numeric',month:'long'}),v:run})}
 return {pts,start}}
const MEDIA_T=new Set([...VIDEO_T,...AUDIO_T,...IMAGE_T]);
function modelRows(list){const rows=list.filter(i=>i.app&&i.category!==MODEL_SAME).map(i=>({id:i.id,name:i.name,model:i.model,app:i.app,size:i.size,modified:i.modified,deletable:i.deletable,partial:i.partial,hist:i.hist,kind:i.kind}));
 const by={};for(const r of rows)if(r.model)(by[r.model]=by[r.model]||new Set()).add(r.app);
 for(const r of rows)r.also=r.model?[...by[r.model]].filter(a=>a!==r.app):[];
 return rows.sort((a,b)=>b.size-a.size)}
function isMedia(i){return['Videos','Audio','Images','Rendered output folders'].includes(i.category)||((i.category===COPIES||i.category==='Duplicate files')&&MEDIA_T.has(i.type))}
const DRAFT_RE=/(^|[^a-z])(drafts?|takes?|renders?|exports?|previews?|wip|temp|tmp|rough|scratch|test)([^a-z]|$)|[ _-]v\d+([^a-z0-9]|$)/i;
function isDraft(i){return i.category==='Rendered output folders'||DRAFT_RE.test(i.name)||DRAFT_RE.test(i.path.split('/').slice(-2,-1)[0]||'')}
function projectOf(i,home){const h=(home||'').replace(/\/$/,'')+'/';if(!i.path.startsWith(h))return i.path.split('/').slice(0,3).join('/');
 const seg=i.path.slice(h.length).split('/');const deep=['Documents','Movies','Developer','Projects','Desktop','Downloads','Music','Pictures'];
 return '~/'+seg.slice(0,deep.includes(seg[0])&&seg.length>2?2:1).join('/')}
function creatorStats(list,home){const media=list.filter(i=>isMedia(i)&&i.deletable&&!i.nested);const proj={},takes={};let finals=0,drafts=0;
 for(const i of media){const p=projectOf(i,home);proj[p]=(proj[p]||0)+i.size;if(isDraft(i))drafts+=i.size;else finals+=i.size;
  if(AUDIO_T.has(i.type)&&i.kind==='file'){const f=i.path.slice(0,i.path.lastIndexOf('/'));const t=takes[f]=takes[f]||{folder:f,count:0,size:0};t.count++;t.size+=i.size}}
 return{total:finals+drafts,projects:Object.entries(proj).map(([label,v])=>({label,v})).sort((a,b)=>b.v-a.v),finals,drafts,
  takes:Object.values(takes).filter(t=>t.count>=2).sort((a,b)=>b.size-a.size)}}
function historyStats(hist,mode){hist=hist||[];const scans=hist.filter(e=>e.kind==='scan'&&e.mode===mode);const fr=hist.filter(e=>e.kind==='freed');
 const last=scans[scans.length-1],prev=scans[scans.length-2];
 return{scans,prev,last,delta:last&&prev?last.total-prev.total:null,freed:fr.reduce((a,e)=>a+(e.bytes||0),0),freedCount:fr.length,since:hist.length?hist[0].t:null}}
function summarySvg(P,o){ // totals only: never a file name or a folder
 const W=1200,H=630,k=P.by_kind;const rows=[['AI models',k.models,'#257de0'],['Video, audio and images',k.media,'#f47230'],['Caches, tools and project leftovers',k.dev,'#008a17'],['Archives and other files',k.other,'#6a4ce2']];
 const max=Math.max(1,...rows.map(r=>r[1]));
 let g=`<rect width="${W}" height="${H}" fill="#ffffff"/><rect width="${W}" height="10" fill="#257de0"/><text x="60" y="90" font-size="34" font-weight="700" fill="#191919">${esc(o.name)}</text><text x="${W-60}" y="90" font-size="22" fill="#666" text-anchor="end">${esc(o.date)}</text>`+
  `<text x="60" y="200" font-size="76" font-weight="700" fill="#191919">${human(P.total)}</text><text x="60" y="242" font-size="24" fill="#666">found that could be cleaned up</text>`;
 rows.forEach((r,ix)=>{const y=325+ix*62,w=Math.max(4,520*r[1]/max);g+=`<text x="60" y="${y}" font-size="22" fill="#191919">${esc(r[0])}</text><rect x="470" y="${y-20}" width="${w.toFixed(0)}" height="26" rx="5" fill="${r[2]}"/><text x="${(w+485).toFixed(0)}" y="${y}" font-size="22" font-weight="600" fill="#191919">${human(r[1])}</text>`});
 const extra=[`${human(P.untouched)} not changed in 6+ months`];if(o.dups)extra.push(`${human(o.dups)} in duplicate copies`);if(o.freed)extra.push(`${human(o.freed)} freed so far`);
 g+=`<text x="60" y="${H-50}" font-size="22" fill="#666">${esc(extra.join(' · '))}</text>`;
 return `<svg xmlns="http://www.w3.org/2000/svg" width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" font-family="-apple-system, Helvetica, Arial, sans-serif">${g}</svg>`}
/*ANALYTICS-END*/
function niceMax(v){if(v<=0)return 1;const p=Math.pow(10,Math.floor(Math.log10(v)));for(const m of[1,1.5,2,2.5,3,4,5,6,8,10])if(m*p>=v)return m*p;return 10*p}
const W=640,H=236,PL=80,PR=12,PT=10,PB=32;
function axisLabel(v){return human(v).replace(/\.0 /,' ')}
function yAxis(max){let g='';for(let k=0;k<=4;k++){const v=max*k/4,y=PT+(H-PT-PB)*(1-k/4);g+=`<line class="${k?'gl':'ax'}" x1="${PL}" x2="${W-PR}" y1="${y}" y2="${y}"/><text x="${PL-8}" y="${y+4}" text-anchor="end">${axisLabel(v)}</text>`}return g}
function stackSvg(bs){const tot=bs.map(b=>b.parts.reduce((a,x)=>a+x,0));const max=niceMax(Math.max(...tot,1));const n=bs.length,pw=W-PL-PR,ph=H-PT-PB,bw=Math.min(34,pw/n*0.62);
 let g=yAxis(max);bs.forEach((b,ix)=>{const cx=PL+pw*(ix+.5)/n;let y=PT+ph;
  b.parts.forEach((v,k)=>{if(!v)return;const h=v/max*ph;const hh=Math.max(1,h-(h>3?2:0));y-=h;
   g+=`<rect x="${(cx-bw/2).toFixed(1)}" y="${(y+(h-hh)).toFixed(1)}" width="${bw.toFixed(1)}" height="${hh.toFixed(1)}" rx="${h>6?2:0}" style="fill:var(--k${k+1})" data-tip="${esc(KINDS[k])} · ${esc(b.title)}: ${human(v)}"/>`});
  const every=n>12?2:1;if(ix%every===0||ix===n-1)g+=`<text x="${cx.toFixed(1)}" y="${H-8}" text-anchor="middle">${esc(b.label)}</text>`});
 return `<svg viewBox="0 0 ${W} ${H}" width="100%" role="img" aria-label="Space by when files last changed">${g}</svg>`}
function lineSvg(pts){const max=niceMax(Math.max(...pts.map(p=>p.v),1));const n=pts.length,pw=W-PL-PR,ph=H-PT-PB;
 const X=ix=>PL+pw*(ix+.5)/n,Y=v=>PT+ph*(1-v/max);let g=yAxis(max);
 const d=pts.map((p,ix)=>(ix?'L':'M')+X(ix).toFixed(1)+' '+Y(p.v).toFixed(1)).join(' ');
 g+=`<path d="${d} L${X(n-1).toFixed(1)} ${PT+ph} L${X(0).toFixed(1)} ${PT+ph} Z" style="fill:var(--ws)" opacity=".12"/><path d="${d}" fill="none" style="stroke:var(--ws)" stroke-width="2.2" stroke-linejoin="round"/>`;
 const last=pts[n-1];g+=`<circle cx="${X(n-1)}" cy="${Y(last.v)}" r="4.5" style="fill:var(--ws);stroke:var(--card)" stroke-width="2"/>`;
 pts.forEach((p,ix)=>{g+=`<rect x="${(X(ix)-pw/n/2).toFixed(1)}" y="${PT}" width="${(pw/n).toFixed(1)}" height="${ph}" fill="transparent" data-tip="${esc(p.title)}: ${human(p.v)} on disk"/>`;
  if(ix%3===0||ix===n-1)g+=`<text x="${X(ix).toFixed(1)}" y="${H-8}" text-anchor="middle">${esc(p.label)}</text>`});
 return `<svg viewBox="0 0 ${W} ${H}" width="100%" role="img" aria-label="Total space over time">${g}</svg>`}
function hbars(rows,max){if(!rows.length)return'<div class="empty">Nothing here.</div>';max=max||Math.max(...rows.map(r=>r.v),1);
 return '<div class="hb">'+rows.map(r=>`<div class="nm" title="${esc(r.label)}">${r.dot?`<span class="dot" style="background:${r.color}"></span>`:''}${esc(r.label)}</div><div class="tr" data-tip="${esc(r.label)}: ${human(r.v)}${r.extra?' · '+esc(r.extra):''}"><i style="width:${(r.v/max*100).toFixed(2)}%;background:${r.color}"></i></div><div class="v"><b>${human(r.v)}</b>${r.extra?' · '+esc(r.extra):''}</div>`).join('')+'</div>'}
// Two columns of cards, balanced by a rough height of each (biggest first into the shorter
// column), each column keeping the cards' own order, so neither side is left mostly empty.
function cols(cards){const est=x=>90+(x.match(/<tr/g)||[]).length*56+(x.match(/class="hb"/g)?(x.match(/<div class="nm"/g)||[]).length*29:0)+(x.match(/<svg/g)||[]).length*250+(x.match(/class="sub2"/g)||[]).length*30+(x.match(/class="row"/g)||[]).length*44;
 const c=[[],[]],hgt=[0,0];cards.map((x,ix)=>({x,ix,h:est(x)})).sort((a,b)=>b.h-a.h).forEach(o=>{const k=hgt[0]<=hgt[1]?0:1;c[k].push(o);hgt[k]+=o.h});
 const out=k=>c[k].sort((a,b)=>a.ix-b.ix).map(o=>o.x).join('');
 const first=k=>Math.min(...c[k].map(o=>o.ix));if(c[0].length&&c[1].length&&first(1)<first(0))c.reverse();
 return `<div class="grid"><div class="col">${out(0)}</div><div class="col">${out(1)}</div></div>`}
function card(title,sub,body,extraHead=''){return `<div class="card"><div class="head"><div><h3>${title}</h3><div class="sub">${sub}</div></div>${extraHead}</div>${body}</div>`}
const WS_NAMES={all:'All four',ai:'AI',creator:'Creator',developer:'Developer',general:'General'};
const WS_DESC={ai:'Models, datasets, checkpoints and caches',creator:'Videos, images, audio, exports and editing assets',developer:'Packages, environments, containers and build output',general:'Large files, downloads, duplicates and system storage'};
function wsNow(){const r=document.querySelector('input[name=ws]:checked');return r?r.value:'all'}
function setWs(w){const r=document.querySelector(`input[name=ws][value=${w}]`);if(r)r.checked=true}
function selectable(i){return i.deletable||(i.actions||[]).includes('archive')||(i.actions||[]).includes('merge')||i.protected}
function wsTotals(now){const t={all:analyze(items,now)};for(const k of ['ai','creator','developer','general'])t[k]=analyze(items.filter(i=>i.ws===k),now);return t}
function forYou(P,H,A,facts,filtering){if(!P||!P.total)return'';const w=wsNow(),now=Date.now()/1000,T=wsTotals(now);
 const big=filtering?A.total:(w==='all'?T.all.total:T[w].total);
 const where=filtering?'found that match the filters':w==='all'?'found across four workspaces':`found in ${WS_NAMES[w]}`;
 const head=w==='all'?`${human(T.all.stale)} of it hasn't changed in 6 months or more.`:(P.ws_head[w]?cap(P.ws_head[w])+'.':WS_DESC[w]+'.');
 const bits=[];
 if(H.delta!==null&&H.prev)bits.push(Math.abs(H.delta)<1048576?`No change since your last ${esc(modeName(S.scan_mode))} on ${date(H.prev.t)}.`:H.delta>=0?`Up ${human(H.delta)} since your last ${esc(modeName(S.scan_mode))} on ${date(H.prev.t)}.`:`Down ${human(-H.delta)} since your last ${esc(modeName(S.scan_mode))} on ${date(H.prev.t)}.`);
 if(H.freed)bits.push(`You've freed ${human(H.freed)} with ${esc(S.app_name)} so far.`);
 if(P.ws_head.unknown&&w==='all')bits.push(`${esc(P.ws_head.unknown)} has unknown use: it's never suggested, and you can still remove it after a warning.`);
 let h=`<div class="foryou"><div class="fy-k" style="margin-top:0">From this scan · nothing has changed</div><div class="fy-top"><div class="fy-main">
 <div class="big" id="bigFig">${human(big)}<small>${esc(where)}</small></div><h2>${esc(head)}</h2><p>${bits.join(' ')}</p></div><div class="facts">${facts}</div></div>`;
 if(w==='all'&&scanWs(S.scan_mode)==='all')h+='<div class="wscards">'+['ai','creator','developer','general'].map(k=>`<button class="wscard ws-${k}" data-ws="${k}"><span class="hd"><i class="wdot"></i>${WS_NAMES[k]}</span><b>${human(T[k].total)}</b><span class="showing">${esc(P.ws_head[k]?cap(P.ws_head[k]):WS_DESC[k])}</span></button>`).join('')+'</div>';
 const inWs=id=>{const i=items.find(j=>j.id===id);return i&&selectable(i)&&(w==='all'||i.ws===w)};
 const picks=P.free_first.filter(x=>x.item_ids.some(inWs));
 if(picks.length){h+='<div class="fy-k">Best to free first</div><ol class="fy-list">'+picks.map(x=>{const ids=x.item_ids.filter(inWs);
  return `<li><div><b>${esc(x.title)}</b> <span class="fy-sz">${x.key==='duplicates'||x.key==='same-model'?'up to ':''}${esc(x.size_h)}</span><div class="showing">${esc(x.why)}</div></div><button data-select="${ids.join(',')}">Select ${ids.length}</button></li>`}).join('')+'</ol>'}
 return h+'</div>'}
function setsOf(list,key){const m={};for(const i of list)if(i[key])(m[i[key]]=m[i[key]]||[]).push(i);return Object.entries(m).map(([n,its])=>({n:+n,its}))}
function sameCard(vis){const sets=setsOf(vis,'mset');if(!sets.length)return'';const save=sets.reduce((a,x)=>a+x.its.slice(1).reduce((b,i)=>b+i.size,0),0);
 return card('Same model file in several apps',`Up to ${human(save)} could be saved by merging: each app keeps its own file and the disk stores it once. Or remove the copy you don't use.`,
  '<table class="top10">'+sets.map(x=>`<tr><td><div class="nm">${esc(x.its[0].name.split(' · ')[0])}</div><div class="path">${x.its.map(i=>`<span class="chip">${esc(i.app||'')}</span>`).join('')} ${human(x.its[0].size)} each</div></td><td style="text-align:right"><button data-merge="m${x.n}">Merge…</button></td></tr>`).join('')+'</table>')}
function variantsCard(){const V=(S.variants||[]);if(!V.length)return'';
 return card('Same model, different files',`Kept in more than one app in another format or quantisation. These are never merged; remove the one you don't use.`,
  '<table class="top10">'+V.map(v=>`<tr><td><div class="nm">${esc(v.model)}</div><div class="path">${v.apps.map(a=>`<span class="chip">${esc(a)}</span>`).join('')}</div></td><td class="sz">${human(v.size)}</td><td><button data-select="${v.ids.join(',')}">Select</button></td></tr>`).join('')+'</table>')}
function versionsCard(){const V=(S.versions||[]);if(!V.length)return'';
 return card('Versions to review',`Similar names with words like final, v2 or export, and different contents. Please review: these are never treated as duplicates.`,
  '<table class="top10">'+V.slice(0,8).map(v=>`<tr><td><div class="nm">${esc(v.name)}</div><div class="path">${v.ids.length} files · ${esc(placeShort(v.folder))}</div></td><td class="sz">${human(v.size)}</td><td><button data-goto="versions">Review</button></td></tr>`).join('')+'</table>')}
function placeShort(p){const h=(S.home||'').replace(/\/$/,'');return p===h||p.startsWith(h+'/')?'~'+p.slice(h.length):p}
function modelsCard(rows){if(!rows.length)return'';const apps=[...new Set(rows.map(r=>r.app))];const twice=rows.filter(r=>r.also.length).length;
 return card('Your models',`${human(rows.reduce((a,r)=>a+r.size,0))} in ${rows.length} model${rows.length==1?'':'s'} across ${apps.length} app${apps.length==1?'':'s'}${twice?`, ${twice} also kept in another app`:''}`,
  '<table class="top10">'+rows.slice(0,8).map(r=>`<tr><td><input type="checkbox" class="itembox" data-id="${r.id}" aria-label="Select ${esc(r.name)}" ${selected.has(r.id)?'checked':''} ${r.deletable?'':'disabled'}></td><td><div class="nm" title="${esc(r.name)}">${esc(r.model||r.name)}</div><div class="path"><span class="chip">${esc(r.app)}</span>${r.partial?'<span class="chip differs">settings only: partial download</span>':''}${r.also.length?`<span class="chip dup">also in ${esc(r.also.join(', '))}</span>`:''} ${esc(dateNote(r))}</div></td><td class="sz">${human(r.size)}</td></tr>`).join('')+'</table>'+
  `<p class="showing">Dates are file dates: Ollama, LM Studio and Hugging Face don't record when a model was last used.${rows.length>8?` ${rows.length-8} more on the Items tab.`:''}</p>`)}
function creatorCard(C){if(!C.total)return'';
 const split=hbars([{label:'Not marked as drafts',v:C.finals,color:'var(--k2)'},{label:'Drafts, takes and renders',v:C.drafts,color:'var(--k4)'}]);
 let b=`<div class="sub2">By project folder</div>`+hbars(C.projects.slice(0,6).map(p=>({label:p.label,v:p.v,color:'var(--k2)'})))+`<div class="sub2">Drafts or not, judged by name</div>`+split;
 if(C.takes.length)b+=`<div class="sub2">Audio takes</div>`+hbars(C.takes.slice(0,4).map(t=>({label:placeShort(t.folder),v:t.size,color:'var(--k3)',extra:t.count+' files'})));
 return card('Your media',`${human(C.total)} of video, audio and images. "Drafts, takes and renders" is a guess from names like draft, take, render, export or v2, and from render folders.`,b)}
function historyCard(H){const lim=`History is kept only on this Mac, in ${esc(S.history_path)}. More → Clear scan history removes it.`;
 if(!S.history_on)return card('Over time','Scan history is switched off',`<div class="empty">Turn it on by removing "keep_history": false from your settings file or --no-history.</div>`);
 if(H.scans.length<2)return card('Over time',`Growth and space freed since earlier scans`,`<div class="empty">This is the first ${esc(modeName(S.scan_mode))} in your history. Next time, this shows how the space has changed since now.${H.freed?` You've freed ${human(H.freed)} so far.`:''}</div><p class="showing">${lim}</p>`);
 const pts=H.scans.slice(-12).map(e=>({label:new Date(e.t*1000).toLocaleDateString(undefined,{month:'short',day:'numeric'}),title:date(e.t),v:e.total}));
 return card('Over time',`${Math.abs(H.delta)<1048576?'No change':(H.delta>=0?'Up ':'Down ')+human(Math.abs(H.delta))} since ${date(H.prev.t)}${H.freed?` · ${human(H.freed)} freed with ${esc(S.app_name)}`:''}`,lineSvg(pts)+`<p class="showing">Each point is one ${esc(modeName(S.scan_mode))}. ${lim}</p>`)}
function renderOverview(vis){
 const now=Date.now()/1000;const A=analyze(vis,now);const pct=v=>A.total?Math.round(v/A.total*100)+'%':'0%';
 const[sn,ssz]=selTotal();const H=historyStats(S.history,S.scan_mode);const DS=dupSets(vis),dupFree=DS.reduce((a,x)=>a+x.reclaim,0);
 const MSETS=setsOf(vis,'mset'),msFree=MSETS.reduce((a,x)=>a+x.its.slice(1).reduce((b,i)=>b+i.size,0),0),filtering=vis.length!==items.filter(i=>wsNow()==='all'||i.ws===wsNow()).length;
 const dupChecked=S.dup_status!=='not_checked',dupN=dupChecked||MSETS.length?(dupFree+msFree?'<span class="upto">up to </span>'+human(dupFree+msFree):'0 B'):'not checked';
 const DSI=DS.filter(x=>x.status==='identical');const dupS=[dupChecked?(DSI.length?DSI.length+' set'+(DSI.length==1?'':'s')+' of identical files':(MSETS.length?'no other identical files':'no identical files'))+(S.dup_status==='partial'?' so far: the scan was stopped':''):'other files not compared in this scan'];
 if(MSETS.length)dupS.unshift(MSETS.length+' set'+(MSETS.length==1?'':'s')+' of model files kept in more than one app');
 const facts=`<div class="fact"><div class="l">Not changed in 6+ months</div><div class="n">${human(A.stale)}</div><div class="s">${pct(A.stale)} of what was found</div></div>
 <div class="fact"><div class="l">Comes back by itself</div><div class="n">${human(A.redownload)}</div><div class="s">re-downloads or rebuilds when needed</div></div>
 <div class="fact" id="dupFact"><div class="l">Duplicates</div><div class="n">${dupN}</div><div class="s">${esc(cap(dupS.join('; ')))}</div></div>`;
 const w=wsNow();
 if(!A.count&&!filtering){const qd=(S.scan_mode||'').endsWith('full');const sw=scanWs(S.scan_mode);
  $('overview').innerHTML=`<div class="emptyws"><span class="wsicon">${ICON[WS_NAMES[w]&&w!=='all'?w:'all']}</span><h2>Nothing to clean up${w!=='all'?' in '+WS_NAMES[w]:''}</h2><p>This scan found nothing above the size limits${w!=='all'?' in this workspace':''}.${qd?'':' A full scan looks in every folder of your home folder.'}</p>${!qd&&w!=='all'&&(sw==='all'||sw===w)?`<button class="primary" data-scan="ws:${w}:full">Full scan of ${WS_NAMES[w]}</button>`:''} <button data-page="home">Back to Home</button></div>`;return}
 let h=forYou(S.profile,H,A,facts,filtering);
 const C={};
 const kinds=A.byKind.map((x,k)=>({label:KINDS[k],v:x.size,color:`var(--k${k+1})`,dot:true,extra:x.count+' item'+(x.count==1?'':'s')})).filter(r=>r.v>0).sort((a,b)=>b.v-a.v);
 C.kind=card('Space by kind','What the space is made of',hbars(kinds));
 C.models=modelsCard(modelRows(vis));C.same=sameCard(vis);C.variants=variantsCard();C.versions=versionsCard();
 C.media=creatorCard(creatorStats(vis,S.home));
 C.time=historyCard(H);
 const bs=buckets(A,bucketMode,now);const shownB=bs.reduce((a,b)=>a+b.parts.reduce((x,y)=>x+y,0),0);
 const legendKinds=KINDS.map((k,ix)=>[k,ix]).filter(([k,ix])=>bs.some(b=>b.parts[ix]>0));
 C.when=card('When it piled up',`Space by when files last changed, ${bucketMode==='week'?'last 16 weeks':'last 12 months'}. ${human(Math.max(0,A.total-A.undated-shownB))} changed before this.`,
  stackSvg(bs)+'<div class="legend">'+legendKinds.map(([k,ix])=>`<span><span class="dot" style="background:var(--k${ix+1})"></span>${esc(k)}</span>`).join('')+'</div>',
  `<div class="seg"><button data-bucket="week" class="${bucketMode==='week'?'on':''}">Weekly</button><button data-bucket="month" class="${bucketMode==='month'?'on':''}">Monthly</button></div>`);
 C.growth=card('Growth over time','Total space these items take, by month of last change (last 24 months)',lineSvg(growth(A,now).pts));
 const AGE=['This week','1 to 4 weeks ago','1 to 3 months ago','3 to 6 months ago','6 to 12 months ago','1 to 2 years ago','Over 2 years ago'];
 C.age=card('Age','Space by how long ago each file last changed. A folder can hold old files and a few new ones.',hbars(AGE.map((l,ix)=>({label:l,v:A.ages[ix],color:'var(--ws)'})),Math.max(...A.ages,1)));
 C.largest=card('Largest items','Tick to select',A.largest.length?`<table class="top10">`+A.largest.map(i=>`<tr><td><input type="checkbox" class="itembox" data-id="${i.id}" aria-label="Select ${esc(i.name)}" ${selected.has(i.id)?'checked':''}></td><td><span class="dot" style="background:var(--k${kindOf(i)+1})" title="${esc(KINDS[kindOf(i)])}"></span></td><td><div class="nm" title="${esc(i.path)}">${esc(i.name)}</div><div class="path">${esc(KINDS[kindOf(i)])} · ${esc(dateNote(i))}</div></td><td class="sz">${esc(i.size_h)}</td></tr>`).join('')+'</table>':'<div class="empty">Nothing here.</div>');
 const types=Object.entries(A.types).sort((a,b)=>b[1]-a[1]).slice(0,12).map(([t,v])=>({label:t,v,color:'var(--ws)'}));
 C.types=card('File types','Loose files and image batches by type (folders not included)',hbars(types));
 const places=Object.entries(A.places).sort((a,b)=>b[1]-a[1]).slice(0,10).map(([t,v])=>({label:t,v,color:'var(--ws)'}));
 C.places=card('Where it lives','Space by folder',hbars(places));
 const dupEmpty='<div class="empty">'+(S.dup_status==='not_checked'?'Not checked in this scan. <button data-scan="dups-quick">Scan for duplicates</button>':S.dup_status==='partial'?'None found before the scan was stopped. <button data-scan="'+(S.scan_mode==='dups-full'||S.scan_mode==='full'?'dups-full':'dups-quick')+'">Scan for duplicates again</button>':'Checked'+(S.dup_scope&&S.dup_scope!=='your folders'?' in '+esc(S.dup_scope):'')+': no duplicates found.')+'</div>';
 const msRow=MSETS.length?`<table class="top10"><tr><td><div class="nm">Model files kept in more than one app</div><div class="path">${MSETS.length} set${MSETS.length==1?'':'s'} · merge or remove a copy</div></td><td class="sz">${human(msFree)}</td><td><button data-goto="same">Show</button></td></tr></table>`:'';
 C.dups=card('Duplicates',(S.dup_status==='not_checked'?(MSETS.length?`Up to ${human(msFree)} in model files kept in more than one app. Other files weren't compared in this scan`:'Not checked in this scan'):`${dupFree+msFree?'Up to '+human(dupFree+msFree)+' could be freed by keeping one copy of each':'No identical files here'}${S.dup_status==='partial'?' (partial: the scan was stopped)':''}`),msRow+(DS.length?
  '<table class="top10">'+DS.slice(0,6).map(x=>`<tr><td><div class="nm">${esc(x.label)}</div><div class="path">${x.members.length} ${x.is_dir?'folders':'files'} · ${x.kind==='content'?'same contents':x.status==='identical'?'downloaded again, identical':'downloaded again, '+(x.status==='likely'?'likely identical':'contents differ')} · ${esc(x.folder)}</div></td><td class="sz">${human(x.reclaim)}</td></tr>`).join('')+'</table><div class="row" style="margin-top:8px"><button data-goto="Duplicates">'+(DS.length==1?'Show the set':'Show all '+DS.length+' sets')+'</button></div>'
  :dupEmpty));
 // a few charts that matter in each workspace; the rest wait under More charts
 const MAIN={all:['kind','when','largest','dups'],ai:['models','same','variants','growth','kind'],creator:['versions','media','dups','largest','when'],
  developer:['kind','largest','when','places'],general:['largest','dups','types','places']}[w];
 const ALL=['models','same','variants','media','versions','kind','dups','when','growth','largest','age','types','places','time'];
 const skip=w==='ai'?new Set(['largest','media','versions']):w==='creator'?new Set(['models','same','variants']):w==='developer'?new Set(['models','same','variants','media','versions']):w==='general'?new Set(['models','same','variants','media','versions']):new Set();
 const main=MAIN.filter(k=>C[k]).slice(0,4),rest=ALL.filter(k=>C[k]&&!main.includes(k)&&!skip.has(k));
 h+=cols(main.map(k=>C[k]));
 if(rest.length)h+=`<details class="morecharts" id="moreCharts"${moreOpen?' open':''}><summary>More charts <span class="showing" style="font-weight:400">${rest.length}</span></summary>${cols(rest.map(k=>C[k]))}</details>`;
 if(A.undated)h+=`<p class="showing">${human(A.undated)} (Docker images) has no file dates and is left out of the date charts.</p>`;
 $('overview').innerHTML=h}
function shareSummary(){const P=S.profile;if(!P||!P.total){notify('Run a scan first: the picture shows its totals.');return}
 const dups=dupSets(items).reduce((a,x)=>a+x.reclaim,0),H=historyStats(S.history,S.scan_mode);
 const svg=summarySvg(P,{name:S.app_name,date:new Date().toLocaleDateString(undefined,{year:'numeric',month:'long',day:'numeric'}),dups,freed:H.freed});
 const url='data:image/svg+xml;charset=utf-8,'+encodeURIComponent(svg);
 $('shareImg').src=url;$('shareModal').style.display='flex';$('shareSave').onclick=async()=>{
  try{const img=new Image();img.src=url;await img.decode();const c=document.createElement('canvas');c.width=1200;c.height=630;c.getContext('2d').drawImage(img,0,0);
   c.toBlob(b=>dl(b||new Blob([svg],{type:'image/svg+xml'}),b?'png':'svg'))}catch(e){dl(new Blob([svg],{type:'image/svg+xml'}),'svg')}}}
function dl(blob,ext){const a=document.createElement('a');a.href=URL.createObjectURL(blob);a.download=S.app_name.toLowerCase().replace(/\s+/g,'-')+'-summary.'+ext;document.body.appendChild(a);a.click();a.remove()}
const F={nameTest:null,types:new Set(),minBytes:0,dateField:'modified',datePreset:'any',from:'',to:''};
function readFilters(){F.nameTest=makeNameTest($('q').value);const v=parseFloat($('minSize').value);F.minBytes=v>0?v*+$('sizeUnit').value:0;
 F.dateField=$('dateField').value;F.datePreset=$('datePreset').value;F.from=$('dFrom').value;F.to=$('dTo').value;$('rangeBox').style.display=F.datePreset==='range'?'inline':'none';
 $('typeBtn').textContent=F.types.size?('Type: '+[...F.types].join(', ')):'Type: all';render()}
function activeFilters(){return [F.nameTest,F.types.size,F.minBytes>0,F.datePreset&&F.datePreset!=='any'].filter(Boolean).length}
function shown(){const now=Date.now()/1000,w=wsNow();return items.filter(i=>passes(i,F,now)&&(w==='all'||i.ws===w))}
function buildTypeMenu(){const counts={};for(const i of items)counts[i.type]=(counts[i.type]||0)+1;
 const ts=Object.keys(counts).sort((a,b)=>counts[b]-counts[a]||a.localeCompare(b));for(const t of [...F.types])if(!counts[t])F.types.delete(t);
 $('typeMenu').innerHTML=ts.length?ts.map(t=>`<label><input type="checkbox" class="typebox" value="${esc(t)}" ${F.types.has(t)?'checked':''}> ${esc(t)} <span class="showing">${counts[t]}</span></label>`).join(''):'<span class="showing">nothing yet</span>'}
let LOST=false,lostT=null;
async function api(path,body){let r;
 try{r=await fetch(path+'?t='+encodeURIComponent(T),{method:body?'POST':'GET',headers:{'X-Token':T,'Content-Type':'application/json'},body:body?JSON.stringify(body):undefined})}
 catch(e){lost();const x=new Error('lost');x.lost=true;throw x}
 const j=await r.json().catch(()=>({}));
 if(!r.ok)throw new Error(j.error||(r.status===403?`This page's link is out of date. Open the link that Terminal printed when you started ${appName()}.`:`${appName()} couldn't do that (error ${r.status}).`));
 return j}
function appName(){return S&&S.app_name||'{{APP_NAME}}'}
let toastT=null;
function notify(msg,kind){if(LOST||!msg)return;const t=$('toast');t.className=kind||'';t.innerHTML=`<span style="flex:1">${esc(msg)}</span><button aria-label="Close" onclick="this.parentNode.hidden=true">×</button>`;t.hidden=false;
 clearTimeout(toastT);if(kind!=='error')toastT=setTimeout(()=>{t.hidden=true},kind==='good'?5000:7000)}
function ask(text,yes,danger,no){return new Promise(res=>{$('askText').textContent=text;$('askYes').textContent=yes||'OK';$('askNo').textContent=no||'Cancel';$('askYes').className=danger?'danger':'primary';
 const m=$('askModal');m.style.display='flex';const done=v=>{m.style.display='none';$('askYes').onclick=$('askNo').onclick=null;res(v)};$('askYes').onclick=()=>done(true);$('askNo').onclick=()=>done(false);$('askYes').focus()})}
function lost(quit){if(LOST)return;LOST=true;clearTimeout(pollT);$('toast').hidden=true;const n=appName(),cmd=(S&&S.launch)||'python3 unstuffy.py';
 $('lostView').innerHTML=`<div class="box"><span class="wsicon" style="--c:var(--warn);--ct:var(--warn-t);margin:0 auto">${ICON.warn}</span><h2 id="lostTitle">${quit?esc(n)+' has stopped':esc(n)+' isn\'t running'}</h2>
 <p>${quit?'You chose Quit.':`This page can't reach ${esc(n)}. That happens when the Terminal window running it was closed, Ctrl+C was pressed, or it was quit.`} Nothing on your Mac changes while it's stopped.</p>
 <ol><li>Open Terminal.</li><li>Run <code>${esc(cmd)}</code></li><li>This page reconnects by itself, and your last results open again from Home.</li></ol>
 <p style="font-size:13px">If it doesn't reconnect within a few seconds of starting, open the link that Terminal prints.</p>
 <div class="wait"><span class="spin"></span>Waiting for ${esc(n)}…</div></div>`;$('lostView').hidden=false;
 clearInterval(lostT);lostT=setInterval(async()=>{try{const r=await fetch('/api/ping?t='+encodeURIComponent(T));if(!r.ok)return;clearInterval(lostT);LOST=false;$('lostView').hidden=true;
  firstPoll=false;await poll();notify(`${n} is running again.`,'good')}catch(e){}},2500)}
// Check the tool is still there only while the page is in view: no work while it's hidden.
function ping(){if(LOST||!S||document.hidden)return;fetch('/api/ping?t='+encodeURIComponent(T)).catch(()=>lost())}
setInterval(ping,30000);document.addEventListener('visibilitychange',ping);
window.addEventListener('unhandledrejection',e=>{const r=e.reason;e.preventDefault();if(!(r&&r.lost))notify((r&&r.message)||String(r),'error')});
// ---- Home, scanning and the way between them ------------------------------------------------
const SV=(d,extra)=>`<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"${extra||''}>${d}</svg>`;
const ICON={
 ai:SV('<rect x="6" y="6" width="12" height="12" rx="2.5"/><path d="M9 3v3M12 3v3M15 3v3M9 18v3M12 18v3M15 18v3M3 9h3M3 12h3M3 15h3M18 9h3M18 12h3M18 15h3"/><path d="M12 9.2l.9 1.9 1.9.9-1.9.9-.9 1.9-.9-1.9-1.9-.9 1.9-.9z" fill="currentColor" stroke="none"/>'),
 creator:SV('<rect x="3" y="5" width="18" height="14" rx="3"/><path d="M10 9.3v5.4l4.6-2.7z" fill="currentColor" stroke="none"/><path d="M3 9h2M3 15h2M19 9h2M19 15h2"/>'),
 developer:SV('<path d="M8.5 7.5L4 12l4.5 4.5M15.5 7.5L20 12l-4.5 4.5M13.6 5.5l-3.2 13"/>'),
 general:SV('<path d="M3 7.5A1.5 1.5 0 0 1 4.5 6H9l2 2h8.5A1.5 1.5 0 0 1 21 9.5v8a1.5 1.5 0 0 1-1.5 1.5h-15A1.5 1.5 0 0 1 3 17.5z"/><path d="M3 11h18"/>'),
 all:SV('<rect x="3.5" y="3.5" width="7" height="7" rx="2"/><rect x="13.5" y="3.5" width="7" height="7" rx="2"/><rect x="3.5" y="13.5" width="7" height="7" rx="2"/><rect x="13.5" y="13.5" width="7" height="7" rx="2"/>'),
 dups:SV('<rect x="8" y="8" width="12" height="12" rx="2.5"/><path d="M16 8V6.5A2.5 2.5 0 0 0 13.5 4h-7A2.5 2.5 0 0 0 4 6.5v7A2.5 2.5 0 0 0 6.5 16H8"/>'),
 search:SV('<circle cx="10.5" cy="10.5" r="6"/><path d="M15 15l5 5"/>'),
 bulb:SV('<path d="M4 20h16"/><rect x="5" y="12" width="3" height="5" rx="1"/><rect x="10.5" y="8" width="3" height="9" rx="1"/><rect x="16" y="4" width="3" height="13" rx="1"/>'),
 check:SV('<path d="M12 3l7 3v5c0 4.5-3 8-7 10-4-2-7-5.5-7-10V6z"/><path d="M9 12l2 2 4-4"/>'),
 mac:SV('<rect x="3" y="4" width="18" height="12" rx="2"/><path d="M8 20h8M12 16v4"/>'),
 heart:SV('<path d="M12 20s-7-4.4-7-10a4 4 0 0 1 7-2.6A4 4 0 0 1 19 10c0 5.6-7 10-7 10z"/>'),
 lock:SV('<rect x="5" y="11" width="14" height="9" rx="2"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/>'),
 warn:SV('<path d="M12 4l9 16H3z"/><path d="M12 10v4M12 17h.01"/>')};
const WSINFO={
 ai:{what:'Models and the caches around them.',eg:['Ollama','LM Studio','Hugging Face','MLX','Whisper'],
  quick:'Model folders of your AI apps',full:'Plus model files anywhere'},
 creator:{what:'Videos, audio, images and the renders and exports you made.',eg:['Videos','Voice takes','Images','Renders','Exports'],
  quick:'Your usual media folders',full:'Every folder, with duplicates'},
 developer:{what:'Tools, caches and what old projects leave behind.',eg:['Docker','node_modules','.venv','Xcode','pip and npm caches'],
  quick:'Docker, caches, Xcode',full:'Plus old project leftovers'},
 general:{what:'Everyday clutter that builds up on any Mac.',eg:['Installers','App caches','Backups','Big files'],
  quick:'Caches, Trash, installers',full:'Every folder, with duplicates'}};
let page='home',wasScanning=false;
function lastFor(k){const H=(S&&S.history)||[];for(let n=H.length-1;n>=0;n--){const e=H[n];if(e.kind!=='scan')continue;
 if(e.mode==='ws:'+k+':quick'||e.mode==='ws:'+k+':full')return{t:e.t,v:e.total,d:e.mode.split(':')[2]};
 if((e.mode==='quick'||e.mode==='full')&&e.ws&&k in e.ws)return{t:e.t,v:e.ws[k],d:e.mode}}return null}
function scanWs(m){if(!m)return null;if(m.startsWith('ws:'))return m.split(':')[1];if(m==='quick'||m==='full')return'all';return m.startsWith('dups')?'dups':'area'}
function renderHome(){
 const card=k=>{const I=WSINFO[k],L=lastFor(k);
  return `<article class="wsc ws-${k}"><div style="display:flex;gap:12px;align-items:center"><span class="wsicon">${ICON[k]}</span><h3>${WS_NAMES[k]}</h3></div>
  <p class="what">${esc(I.what)}</p><ul class="eg">${I.eg.map(x=>`<li>${esc(x)}</li>`).join('')}</ul>
  <div class="last">${L?`Last scan: <b>${human(L.v)}</b> found, ${esc(ago(L.t))}`:'Not scanned yet'}</div>
  <div class="pick"><button class="q" data-scan="ws:${k}:quick" aria-label="Quick scan of ${WS_NAMES[k]}"><b>Quick</b><span>${esc(I.quick)}</span></button>
  <button class="f" data-scan="ws:${k}:full" aria-label="Full scan of ${WS_NAMES[k]}"><b>Full</b><span>${esc(I.full)}</span></button></div></article>`};
 const back=S&&S.scan_mode&&!S.scanning?(S.restored?`<div class="back"><span>Your last ${esc(modeName(S.scan_mode))}, from ${esc(date(S.restored.t))}, is ready to open.</span><button data-page="results" class="primary">Open results</button></div>`:`<div class="back"><span>The results of your ${esc(modeName(S.scan_mode))} are still open.</span><button data-page="results" class="primary">Back to results</button></div>`):'';
 const areas=(S&&S.areas||[]).map(([k,l])=>`<option value="${esc(k)}">${esc(l)}</option>`).join('');
 $('homeView').innerHTML=back+`<div class="hero"><div class="mark"><svg viewBox="0 0 32 32" aria-hidden="true"><rect x="1" y="1" width="30" height="30" rx="9" style="fill:var(--logo)"/><path d="M8 12.6c2.6-2.2 5.4 2.2 8 0s5.4-2.2 8 0M8 19.4c2.6-2.2 5.4 2.2 8 0s5.4-2.2 8 0" stroke="#fff" stroke-width="2.3" fill="none" stroke-linecap="round"/></svg></div>
 <h1>${esc(S?S.tagline:'Let your Mac breathe.')}</h1>
 <p class="lede">${esc(S?S.app_name:'')} shows what piles up on your Mac: development environments and caches, videos and their extra copies, AI models, downloads and old projects. It explains each item and what it would take to get it back, and helps you free space safely.</p>
 <div class="promise">${ICON.check}Looking never changes anything. Nothing is moved or deleted until you see a preview and confirm it.</div></div>
 <h2 class="sec">Pick a workspace, then Quick or Full</h2>
 <div class="wsgrid">${['ai','creator','developer','general'].map(card).join('')}</div>
 <div class="allrow"><span class="wsicon">${ICON.all}</span><div><b>All four workspaces in one scan</b><span>Then switch between AI, Creator, Developer and General in the results.</span></div>
  <button data-scan="quick">Quick scan of all four</button><button data-scan="full">Full scan of all four</button></div>
 <div class="otherscans"><span>Duplicates only:</span><button data-scan="dups-quick" id="dupsQuick">Quick</button><button data-scan="dups-full" id="dupsFull">Full</button>
  <span aria-hidden="true">·</span><select id="areaPick" aria-label="Scan one area"><option value="">Scan one area…</option>${areas}</select></div>
 <ol class="steps"><li><span class="n">${ICON.search}</span><div><b>Discover</b><span>See what takes space in the workspace you picked. Read-only.</span></div></li>
  <li><span class="n">${ICON.bulb}</span><div><b>Understand</b><span>Which app uses each item, what it costs to get back, and what’s a duplicate.</span></div></li>
  <li><span class="n">${ICON.check}</span><div><b>Act, with a preview</b><span>Remove, Archive, Merge or Protect. Every change shows a preview first and can be undone where possible.</span></div></li></ol>
 <div class="privacy"><span>${ICON.mac}Runs only on this Mac</span><span>${ICON.lock}No account, nothing sent anywhere</span><span>${ICON.heart}Free and open source</span></div>`}
function scanTitle(m){const w=scanWs(m),d=m&&m.endsWith('full')?'Full':'Quick';
 if(w==='all')return['all',`Scanning all four workspaces · ${d}`];if(w==='dups')return['dups',`Finding duplicates · ${d}`];
 if(w==='area')return['all','Scanning '+areaLabel(m).toLowerCase()];return[w,`Scanning ${WS_NAMES[w]} · ${d}`]}
function renderScanning(){const P=S.progress||{},n=x=>(x||0).toLocaleString(),[w,title]=scanTitle(S.scan_mode),stopping=S.message==='Stopping…';
 const c=WS_NAMES[w]&&w!=='all'?`var(--${w});--ct:var(--${w}-t)`:'var(--accent);--ct:var(--accent-t)';
 let dup='';if(P.dup_files){const pc=Math.min(100,Math.round(100*(P.dup_files_done||0)/P.dup_files));
  dup=`<div style="text-align:left;margin-top:4px"><div class="showing" style="font-size:12.5px">Comparing files with a same-size twin: ${n(P.dup_files_done)} of ${n(P.dup_files)}</div><div class="pbar"><i style="width:${pc}%"></i></div></div>`}
 const third=P.dup_files?[n(P.sets),'identical sets so far']:[n(P.listed),'items listed so far'];
 $('scanView').innerHTML=`<div class="scanbox" style="--c:${c}"><div class="ring"><span class="wsicon" style="--c:${c}">${ICON[w]||ICON.all}</span></div>
 <h2>${esc(title)}</h2><div class="now" aria-live="polite">${esc(stopping?'Stopping…':P.step?'Looking at '+P.step:S.message||'Starting…')}</div>
 <div class="counts"><div><b>${n(P.folders)}</b><span>folders looked at</span></div><div><b>${n(P.files)}</b><span>files looked at</span></div><div><b>${third[0]}</b><span>${third[1]}</span></div></div>
 ${dup}${P.recent_sets&&P.recent_sets.length?`<div class="showing" style="font-size:12.5px;text-align:left;margin-top:8px">Latest: ${P.recent_sets.map(esc).join('; ')}</div>`:''}
 <button id="stopBtn" ${stopping?'disabled':''} style="margin-top:18px">${stopping?'Stopping…':'Stop'}</button>
 <div class="note">Nothing on your Mac is changed while scanning. Stop keeps what has been found so far.</div></div>`}
function renderLostOld(){$('lostView').innerHTML=`<span class="wsicon" style="--c:var(--warn);--ct:var(--warn-t);margin:0 auto">${ICON.warn}</span><h2>Lost contact with ${esc(S?S.app_name:'the tool')}</h2><p>The page can't reach the tool. If you closed Terminal or pressed Quit, run it again and open the new link it prints.</p><button onclick="location.reload()">Try again</button>`}
function showPage(){const scanning=S&&S.scanning;
 $('homeView').hidden=!(page==='home'&&!scanning);$('scanView').hidden=!scanning;$('resultsView').hidden=!(page==='results'&&!scanning);
 const res=page==='results'&&!scanning,w=scanWs(S&&S.scan_mode);
 $('wsSeg').hidden=!(res&&w==='all');$('wsTitle').hidden=!(res&&w!=='all');
 if(res&&w!=='all'){const[k,t]=w==='dups'?['dups','Duplicates']:w==='area'?['all',cap(areaLabel(S.scan_mode))]:[w,WS_NAMES[w]];
  $('wsTitle').innerHTML=`<span class="wsicon ws-${k}" style="width:30px;height:30px;border-radius:9px">${ICON[k]||ICON.all}</span>${esc(t)}`}
 const cw=res?wsNow():'all';document.body.className=cw!=='all'&&WS_NAMES[cw]?'ws-'+cw:''}
// ---- what to scan: one menu, Quick or Full, one button -------------------------------------
const MODE_NAME={quick:'quick scan of all four workspaces',full:'full scan of all four workspaces','dups-quick':'quick duplicate scan','dups-full':'full duplicate scan'};
const HINT={all:{quick:'Quick: AI models, Docker, package caches, Python and Node versions, Xcode, editor and app caches.',full:'Full: everything Quick covers, plus every folder in your home folder: media, project leftovers and duplicates.'},
 ai:{quick:'AI quick: Ollama, Hugging Face and MLX, LM Studio and other model caches, and model files kept in more than one app.',full:'AI full: Quick, plus loose model files in your folders and duplicates.'},
 creator:{quick:'Creator quick: video, audio and images in Downloads, Desktop, Documents, Movies, Music and Pictures.',full:'Creator full: every folder in your home folder, plus duplicates.'},
 developer:{quick:'Developer quick: Docker, package caches, language versions, Xcode and your extra cache folders.',full:'Developer full: Quick, plus project leftovers such as node_modules, .venv and build output.'},
 general:{quick:'General quick: app caches, Trash and backups, and big files in your usual folders.',full:'General full: every folder in your home folder, big hidden folders and duplicates.'}};
let controlsDirty=false;
function areaLabel(m){return ((S&&S.areas||[]).find(a=>'area:'+a[0]===m)||[])[1]||''}
function modeName(m){if(!m)return'scan';if(m.startsWith('area:'))return'scan of '+areaLabel(m);if(m.startsWith('ws:')){const[,w,d]=m.split(':');return `${d} scan of ${WS_NAMES[w]}`}return MODE_NAME[m]||'scan'}
function setControls(m){if(!m)return;const w=scanWs(m);setWs(w==='all'||w==='dups'||w==='area'?'all':w)}
function syncScanBar(){const fb=$('filterBtn'),n=activeFilters(),open=!$('filters').hidden;fb.textContent=n?`Filters (${n})`:'Filters';
 fb.setAttribute('aria-expanded',open);fb.style.display=view==='insights'?'none':'';fb.className=open||n?'on':''}
// On battery a full scan reads every folder; offer the quick one, and let the person choose.
const QUICK_OF=m=>m==='full'?'quick':m==='dups-full'?'dups-quick':/^ws:\w+:full$/.test(m)?m.replace(/:full$/,':quick'):null;
async function startScan(mode){const q=QUICK_OF(mode);
 if(q&&S&&S.on_battery&&await ask('Your Mac is on battery. A full scan reads every folder in your home folder and can take a while; a quick scan uses much less power. Which one?','Quick scan',false,'Full scan'))mode=q;
 let r;try{r=await api('/api/scan',{mode})}catch(e){if(!e.lost)notify(e.message,'error');return}
 selected.clear();controlsDirty=false;F.types.clear();clearFilters(true);lastScanId=r.scan_id;wasScanning=true;clearTimeout(pollT);poll()}
let firstPoll=true;
async function poll(){try{S=await api('/api/state')}catch(e){if(!e.lost)notify(e.message,'error');return}
 if(S.scan_id!==lastScanId){selected.clear();lastScanId=S.scan_id} // selections never carry over to another scan
 if(S.scanning){wasScanning=true;items=[];showPage();renderScanning();updateFooter();clearTimeout(pollT);pollT=setTimeout(poll,1000);return}
 if(wasScanning||(firstPoll&&S.scan_mode&&!S.restored)){page='results';setControls(S.scan_mode);view='overview';
  for(const[id,k]of[['tabOverview','overview'],['tabItems','items'],['tabInsights','insights']]){$(id).className=k==='overview'?'on':'';$(id).setAttribute('aria-selected',k==='overview')}}
 else if(!S.scan_mode)page='home';
 wasScanning=false;firstPoll=false;
 items=S.items;markNested(items);const ids=new Set(items.map(i=>i.id));for(const id of [...selected])if(!ids.has(id))selected.delete(id);buildTypeMenu();readFilters()}
function cap(t){return t?t[0].toUpperCase()+t.slice(1):t}
function dupWords(){const sc=S.dup_scope&&!/^your folders$/.test(S.dup_scope)?` (${S.dup_scope} only)`:'';
 return S.dup_status==='not_checked'?'not checked in this scan':S.dup_status==='partial'?'partly checked: the scan was stopped'+sc:'checked'+sc}
function insideOf(){const dirs=items.filter(i=>selected.has(i.id)&&(i.kind==='dir')).map(i=>[i.path.replace(/\/$/,'')+'/',i.id]);const m={};
 for(const i of items){for(const[p,id]of dirs){if(id!==i.id&&i.path.startsWith(p)){m[i.id]=id;break}}}return m}
function selTotal(){const ins=insideOf();const seen=new Set();let n=0,sz=0;for(const i of items)if(selected.has(i.id)){n++;if(!ins[i.id]&&!seen.has(i.path))sz+=i.size;if(i.kind==='file'||i.kind==='dir')seen.add(i.path)}return[n,sz]}
function setTab(v){view=v;for(const[id,k]of[['tabOverview','overview'],['tabItems','items'],['tabInsights','insights']]){$(id).className=v===k?'on':'';$(id).setAttribute('aria-selected',v===k)}render()}
function callouts(){const w=wsNow(),out=[];
 if(S.partial)out.push(`<b>Stopped early.</b> These are partial results. Duplicates were ${esc(dupWords())}.`);
 if((S.denied||[]).length&&['all','creator','general'].includes(w))out.push(`<b>macOS didn't let ${esc(S.app_name)} read ${esc(S.denied.join(', '))}.</b> Files there aren't included. To include them, allow Terminal (or the app you started ${esc(S.app_name)} from) in System Settings › Privacy & Security › Files and Folders or Full Disk Access, then scan again.`);
 if(S.docker&&['all','developer'].includes(w)&&/running/.test(S.docker))out.push(`<b>Docker isn't running,</b> so its images weren't listed. Start Docker Desktop, then scan again to include them.`);
 if(S.errors.length)out.push(`<b>Some parts couldn't be read:</b> ${esc(S.errors.join('; '))}`);
 return out.map(x=>`<div class="callout" role="note">${x}</div>`).join('')}
function render(){
 syncScanBar();showPage();
 if(S.scanning)return;
 if(page==='home'){renderHome();return}
 const m=S.scan_mode||'';let st='<span>'+esc(S.message||'')+(S.scanned_at?' · '+esc(date(S.scanned_at)):'')+'. '+esc(m.startsWith('area:')?`Only ${areaLabel(m).toLowerCase()} is shown.`:m.startsWith('dups')?'Only duplicates are shown.':'')+'</span>';
 $('status').innerHTML=st+callouts();
 const vis=shown();const filtering=vis.length!==items.length;
 const sumOf=l=>l.filter(i=>i.deletable&&!i.nested).reduce((a,i)=>a+i.size,0);
 $('showing').textContent=filtering?`Showing ${vis.length} of ${items.length} items · ${human(sumOf(vis))}`:'';
 const ds=vis.filter(selectable).length;$('selShown').textContent=`Select all ${ds} shown`;$('selShown').disabled=!ds;
 {const w=wsNow(),wi=items.filter(i=>i.ws===w);$('grand').innerHTML=!items.length?'':w==='all'||scanWs(S.scan_mode)!=='all'?'Found <b>'+human(sumOf(items))+'</b> · '+items.length+' items listed':`${esc(WS_NAMES[w])} <b>${human(sumOf(wi))}</b> of ${human(sumOf(items))} found · ${wi.length} of ${items.length} items listed`}
 $('overview').style.display=view==='overview'?'':'none';$('itemsView').style.display=view==='items'?'':'none';$('insightsView').style.display=view==='insights'?'':'none';
 if(view==='overview')renderOverview(vis);else if(view==='items')renderItems(vis,filtering);else renderInsights();
 updateFooter()}
const DUPCATS=new Set([COPIES,'Duplicate files']);
function dupSets(list){const content={},names={};
 for(const i of list){if(i.dup_group)(content[i.dup_group]=content[i.dup_group]||[]).push(i);if(i.copyset)(names[i.copyset.id]=names[i.copyset.id]||[]).push(i)}
 const nameSets=Object.values(names).map(m=>{m.sort((a,b)=>a.copyset.order-b.copyset.order);const cs=m[0].copyset;
  return{key:'n'+cs.id,kind:'name',members:m,label:cs.label,status:cs.status,has_original:cs.has_original,folder:cs.folder,is_dir:cs.is_dir}});
 const namePaths=nameSets.filter(x=>x.status==='identical').map(x=>new Set(x.members.map(i=>i.path)));const sets=[];
 for(const m of Object.values(content)){if(m.length<2)continue;m.sort((a,b)=>(b.dup_role==='keep')-(a.dup_role==='keep')||(a.modified||0)-(b.modified||0));
  if(namePaths.some(ps=>m.every(i=>ps.has(i.path))))continue; // already shown as repeated downloads
  const dirs=new Set(m.map(i=>i.path.slice(0,i.path.lastIndexOf('/'))));
  sets.push({key:'c'+m[0].dup_group,kind:'content',members:m,label:m[0].name,status:'identical',has_original:true,folder:dirs.size==1?[...dirs][0]:`${dirs.size} folders`,is_dir:false})}
 sets.push(...nameSets);
 for(const x of sets){x.total=x.members.reduce((a,i)=>a+i.size,0);x.reclaim=x.status==='identical'?x.total-Math.max(...x.members.map(i=>i.size)):0}
 return sets.sort((a,b)=>b.reclaim-a.reclaim||a.label.localeCompare(b.label))}
function addedOf(i){return i.copyset?i.copyset.added:(i.modified||0)}
function keepOne(key,how){const x=dupSets(items).find(s=>s.key===key);if(!x)return null;const all=x.members;
 const keep=how&&how.startsWith('id:')?(all.find(i=>i.id===how.slice(3))||all[0]):how==='newest'?all.reduce((a,b)=>(addedOf(b)>addedOf(a)||(addedOf(b)===addedOf(a)&&all.indexOf(b)>all.indexOf(a)))?b:a):all[0];
 for(const i of all){if(i===keep)selected.delete(i.id);else if(selectable(i))selected.add(i.id)}
 return keep}
function selectIdentical(){let n=0,left=0;for(const x of dupSets(items))if(x.status==='identical')x.members.slice(1).forEach(i=>{if(i.dup_role==='project'){left++;return}if(selectable(i)&&!selected.has(i.id)){selected.add(i.id);n++}});
 render();const part=S.dup_status==='partial'?' The scan was stopped before every file was compared, so there may be more.':'';
 const lf=left?` ${left} cop${left==1?'y':'ies'} inside app or project folders ${left==1?'was':'were'} left unselected: an app may expect ${left==1?'it':'them'} there. Use Keep this one on a row if you're sure.`:'';
 notify((n?`Selected ${n} extra cop${n==1?'y':'ies'}. One copy in each identical set stays unselected.`:'Nothing new to select.')+lf+part)}
function dupStatusLine(sets){const sc=S.dup_scope&&!/^your folders$/.test(S.dup_scope)?' in '+S.dup_scope:'';
 if(S.dup_status==='not_checked')return `<span>This scan didn't compare files, so it can't tell you about duplicates yet.</span><button data-scan="dups-quick">Scan for duplicates</button><span class="showing">Quick looks in Downloads, Desktop, Documents and the other usual folders.</span>`;
 let h='';if(S.dup_status==='partial')h+='<span class="warn">The scan was stopped before every file was compared, so there may be more.</span>';
 if(!sets.length)return h+(S.dup_status==='done'?`<span>Checked${esc(sc)}: no duplicates found.</span>`:'<span>None found before the scan was stopped.</span>');
 h+='<span>Each set says why its files were matched. Nothing is selected for you.</span>';
 if(sets.some(x=>x.status==='identical'))h+='<button data-dupsel="1">Select extra copies in identical sets</button><span class="showing">Copies inside app or project folders are left for you to decide.</span>';
 return h}
function dupSection(vis,ins,filtering){
 if(S.dup_status==='not_checked'&&!['quick','full'].includes(S.scan_mode))return'';
 const visIds=new Set(vis.map(i=>i.id));const sets=dupSets(items).filter(x=>x.members.some(i=>visIds.has(i.id)));
 if(filtering&&!sets.length)return'';
 const reclaim=sets.reduce((a,x)=>a+x.reclaim,0);const open=!collapsed.has('Duplicates');
 const sz=S.dup_status==='not_checked'?'not checked in this scan':`${sets.length} set${sets.length==1?'':'s'}${reclaim?' · up to '+human(reclaim)+' to free by keeping one of each':''}${S.dup_status==='partial'?' · partial':''}`;
 let h=`<section id="cat-Duplicates"><h2><button class="h2btn" data-c="Duplicates" aria-expanded="${open}"><span class="caret">${open?'▾':'▸'}</span>Duplicates <span class="sz">${sz}</span></button></h2>`;
 if(open){h+=`<div class="dupintro">${dupStatusLine(sets)}</div>`;
  if(sets.length){h+=`<table><tr><th></th><th>Name</th><th style="text-align:right">Size</th><th>Changed</th><th>Last opened</th><th></th></tr>`;
   for(const x of sets){const n=x.members.length,shownN=x.members.filter(i=>visIds.has(i.id)).length;
    const why=x.kind==='content'?'Same contents: found by comparing the files byte for byte.':'Same name with (1), copy or a number added: downloaded or copied more than once.';
    const st=x.status==='identical'?'<span class="chip same">all identical</span>':x.status==='different'?'<span class="chip differs">contents differ: a later download may be a newer version</span>':x.status==='likely'?'<span class="chip">same file names and sizes, too big to compare every byte</span>':'<span class="chip differs">some copies differ: check before removing</span>';
    const keep2=x.kind==='content'?(x.members[0].dup_role==='keep'&&x.members.some(i=>i.dup_role==='project'||((i.modified||0)<(x.members[0].modified||0)))?'Keep the suggested copy':'Keep oldest'):x.has_original?'Keep original':'Keep first copy';
    h+=`<tr class="sethead"><td></td><td colspan="5"><b>${esc(x.label)}</b> <span class="showing">${n} ${x.is_dir?'folders':'files'} · ${human(x.total)} · ${esc(x.folder)}</span> ${st}${x.kind==='name'&&!x.has_original?'<span class="chip">the original is not in this folder</span>':''}${shownN<n?`<span class="chip">${n-shownN} hidden by filters</span>`:''}
     <div class="why">${why}</div><div class="acts"><button data-keep="newest" data-set="${x.key}">Keep newest, select the rest</button><button data-keep="first" data-set="${x.key}">${keep2}, select the rest</button></div></td></tr>`;
    for(const i of x.members)if(visIds.has(i.id))h+=rowHtml(i,ins,'setrow',x.key)}
   h+='</table>'}}
 return h+'</section>'}
function setTable(rows){return `<table><tr><th></th><th>Name</th><th style="text-align:right">Size</th><th>Changed</th><th>Last opened</th><th></th></tr>${rows}</table>`}
function sameSection(vis,ins){const visIds=new Set(vis.map(i=>i.id));const sets=setsOf(items,'mset').filter(x=>x.its.some(i=>visIds.has(i.id)));if(!sets.length)return'';
 const open=!collapsed.has('same');const save=sets.reduce((a,x)=>a+x.its.slice(1).reduce((b,i)=>b+i.size,0),0);
 let h=`<section id="cat-same"><h2><button class="h2btn" data-c="same" aria-expanded="${open}"><span class="caret">${open?'▾':'▸'}</span>Same model file in several apps <span class="sz">${sets.length} set${sets.length==1?'':'s'} · up to ${human(save)} to save</span></button></h2>`;
 if(open){h+=`<div class="dupintro"><span>Each set is byte-for-byte identical. <b>Merge</b> keeps every app's file at its own place and stores it once on the disk. Or remove the copy you don't use. Different formats or quantisations are never merged.</span></div>`;
  h+=setTable(sets.map(x=>`<tr class="sethead"><td></td><td colspan="5"><b>${esc(x.its[0].name.split(' · ')[0])}</b> <span class="showing">${x.its.length} files · ${human(x.its[0].size)} each</span> <span class="chip same">identical</span>
   <div class="acts"><button data-merge="m${x.n}" class="primary">Merge…</button></div></td></tr>`+x.its.filter(i=>visIds.has(i.id)).map(i=>rowHtml(i,ins,'setrow')).join('')).join(''))}
 return h+'</section>'}
function versionsSection(vis,ins){const visIds=new Set(vis.map(i=>i.id));const V=(S.versions||[]).filter(v=>v.ids.some(id=>visIds.has(id)));if(!V.length)return'';
 const open=!collapsed.has('versions');
 let h=`<section id="cat-versions"><h2><button class="h2btn" data-c="versions" aria-expanded="${open}"><span class="caret">${open?'▾':'▸'}</span>Versions to review <span class="sz">${V.length} group${V.length==1?'':'s'}</span></button></h2>`;
 if(open){h+=`<div class="dupintro"><span>Similar names with words like final, v2 or export, and different contents. Please review: these are never treated as duplicates or selected for you.</span></div>`;
  h+=setTable(V.map(v=>`<tr class="sethead"><td></td><td colspan="5"><b>${esc(v.name)}</b> <span class="showing">${v.ids.length} files · ${human(v.size)} · ${esc(placeShort(v.folder))}</span> <span class="chip differs">please review</span></td></tr>`+
   v.ids.filter(id=>visIds.has(id)).map(id=>rowHtml(items.find(i=>i.id===id),ins,'setrow')).join('')).join(''))}
 return h+'</section>'}
function renderItems(vis,filtering){
 const byCat={};for(const c of S.categories)byCat[c]=[];
 for(const i of vis)(byCat[i.category]||(byCat[i.category]=[])).push(i);
 const dupScan=(S.scan_mode||'').startsWith('dups');
 const totals=S.categories.filter(c=>!DUPCATS.has(c)&&c!==MODEL_SAME&&!dupScan).map(c=>[c,byCat[c].filter(i=>i.deletable).reduce((a,i)=>a+i.size,0),byCat[c].length,byCat[c].filter(i=>!i.deletable).reduce((a,i)=>a+i.size,0)]).filter(x=>x[2]);
 const ds=dupSets(vis.length===items.length?items:items.filter(i=>vis.includes(i)));if(ds.length)totals.push(['Duplicates',ds.reduce((a,x)=>a+x.reclaim,0),ds.length,0,'sets']);
 const max=Math.max(1,...totals.map(x=>x[1]));
 $('summary').innerHTML=totals.sort((a,b)=>b[1]-a[1]).map(([c,s,n,inf,unit])=>`<button class="tile" data-c="${esc(c)}"><div class="n">${s||!inf?human(s):human(inf)}</div><div class="l">${esc(c)} · ${n}${unit?' '+unit:''}${!s&&inf?' · information only':''}</div><div class="bar"><i style="width:${(s/max*100).toFixed(1)}%"></i></div></button>`).join('');
 const ins=insideOf();let html='';
 for(const c of S.categories){if(c==='Duplicate files'){html+=dupSection(vis,ins,filtering);continue}if(DUPCATS.has(c)||dupScan)continue;
  if(c===MODEL_SAME){html+=sameSection(vis,ins);continue}if(c==='Videos')html+=versionsSection(vis,ins);
  const list=byCat[c];if(!list.length)continue;
  list.sort((a,b)=>{let x=a[sortKey],y=b[sortKey];if(typeof x==='string'){x=x.toLowerCase();y=y.toLowerCase()}x=x??0;y=y??0;return x<y?-sortDir:x>y?sortDir:0});
  const del=list.filter(i=>i.deletable);const sz=del.reduce((a,i)=>a+i.size,0);const info=list.filter(i=>!i.deletable).reduce((a,i)=>a+i.size,0);
  const allSel=del.length>0&&del.every(i=>selected.has(i.id));const open=!collapsed.has(c);
  const szText=del.length?human(sz)+(info?` · ${human(info)} shown for information`:''):(info?`${human(info)} shown for information only`:'information only');
  html+=`<section id="cat-${esc(c)}"><h2><input type="checkbox" class="catbox" data-c="${esc(c)}" aria-label="Select all shown in ${esc(c)}" ${allSel?'checked':''} ${del.length?'title="Select all shown in this group"':'disabled title="Nothing in this group can be selected"'}><button class="h2btn" data-c="${esc(c)}" aria-expanded="${open}"><span class="caret">${open?'▾':'▸'}</span>${esc(c)} <span class="sz">${szText} · ${list.length}</span></button></h2>`;
  if(open){html+=`<table><tr><th></th><th data-k="name" tabindex="0">Name</th><th data-k="size" tabindex="0" style="text-align:right">Size</th><th data-k="modified" tabindex="0">Changed</th><th data-k="opened" tabindex="0">Last opened</th><th></th></tr>`;
   for(const i of list)html+=rowHtml(i,ins);
   html+='</table>'}
  html+='</section>'}
 if(!html)html=filtering?'<div class="banner">Nothing matches these filters. <button id="clearFilters2">Clear filters</button></div>':'<div class="banner">This scan found nothing to show.</div>';
 $('cats').innerHTML=html}
function rowHtml(i,ins,cls,setKey){const sel=selected.has(i.id);
 const chips=i.notes.filter(n=>!(cls==='setrow'&&n.startsWith('duplicate set'))).map(n=>`<span class="chip${n.startsWith('duplicate')?' dup':n.startsWith('different contents')?' differs':n.startsWith('same contents')?' same':''}">${esc(n)}</span>`).join('')+(ins[i.id]?'<span class="chip inside">inside a selected folder</span>':'')+(i.count>1&&i.kind==='group'?`<span class="chip">${i.count} files</span>`:'')+(cls==='setrow'&&!DUPCATS.has(i.category)?`<span class="chip">also under ${esc(i.category)}</span>`:'')+(DUPCATS.has(i.category)&&i.nested?'<span class="chip inside">also listed in another group; counted once</span>':'')+(setKey&&i.dup_role==='keep'?'<span class="chip same">suggested copy to keep</span>':'')+(setKey&&i.dup_role==='project'?'<span class="chip differs" title="An app or project may expect this file here. Removing it can break that project.">inside an app or project folder</span>':'')+(i.partial?'<span class="chip differs">settings only: partial download</span>':'')+
  (i.protected?'<span class="chip prot">protected</span>':i.use===null?'<span class="chip unk" title="No app or project was found for this. It is never suggested; you can still remove it after a warning.">unknown use</span>':(i.use&&i.use!=='your file'?`<span class="chip use">${esc(i.use)}</span>`:''));
 return `<tr class="${sel?'sel':''}${cls?' '+cls:''}"><td><input type="checkbox" class="itembox" data-id="${i.id}" aria-label="Select ${esc(i.name)}" ${sel?'checked':''} ${selectable(i)?'':'disabled title="Shown for information only"'}></td><td><div>${esc(i.name)}</div><div class="path">${esc(i.path)}</div>${chips}</td><td class="size">${i.size?esc(i.size_h):'<span class="showing">—</span>'}</td><td class="date" title="${date(i.modified)}">${ago(i.modified)}</td><td class="date" title="${date(i.opened)}">${ago(i.opened)}</td><td style="white-space:nowrap">${setKey?`<button class="link" data-keep="id:${i.id}" data-set="${setKey}">Keep this one</button>`:''}<button class="link" data-analyse="${i.id}">Analyse</button>${i.path.startsWith('/')?`<button class="link" data-reveal="${i.id}">Finder</button>`:''}</td></tr>`}
function renderInsights(){const w=wsNow();const byId={};for(const i of items)byId[i.id]=i;
 const L=(S.insights||[]).filter(x=>w==='all'||!x.item_ids.length||x.item_ids.some(id=>byId[id]&&byId[id].ws===w));
 let h=`<p class="showing">Advice worked out from this scan${w!=='all'&&scanWs(S.scan_mode)==='all'?`, for ${WS_NAMES[w]}`:''}. Filters don't apply here.${S.scan_mode==='quick'?' A full scan adds projects, media, duplicates and a folder layout.':''}</p>`;
 if(!L.length)h+='<div class="banner">Nothing to point out from this scan.</div>';
 for(const x of L){const sel=x.item_ids.filter(id=>{const i=byId[id];return i&&selectable(i)&&(w==='all'||i.ws===w)});
  h+=`<div class="ins ${esc(x.tone)}"><h3>${esc(x.title)}${x.size_h?`<span class="b">${x.tone==='save'?(x.id==='duplicates'||x.id==='same-model'?'up to ':'could free '):''}${esc(x.size_h)}</span>`:''}</h3><ul>${x.lines.map(l=>`<li>${esc(l)}</li>`).join('')}</ul>`;
  if(x.commands.length)h+=`<pre>${x.commands.map(esc).join('\n')}</pre>`;
  if(sel.length)h+=`<div class="acts"><button data-select="${esc(sel.join(','))}">Select these (${sel.length})</button></div>`;
  else if(x.id==='dups-not-checked'||x.id==='dups-partial')h+=`<div class="acts"><button data-scan="dups-quick">Scan for duplicates</button></div>`;
  h+='</div>'}
 $('insightsView').innerHTML=h}
function selSet(){const sel=items.filter(i=>selected.has(i.id));if(!sel.length)return null;
 const m=sel[0].mset,d=sel[0].dup_group;if(m&&sel.every(i=>i.mset===m))return 'm'+m;if(d&&sel.every(i=>i.dup_group===d)&&sel.every(i=>(i.actions||[]).includes('merge')))return 'd'+d;return null}
function updateFooter(){const[n,sz]=selTotal();$('selCount').textContent=n;$('selSize').textContent=human(sz);$('selbar').hidden=!n;
 const sel=items.filter(i=>selected.has(i.id)),set=selSet();
 $('anBtn').style.display=n===1?'':'none';$('mergeBtn').style.display=set?'':'none';
 $('remBtn').disabled=!sel.some(i=>(i.actions||[]).includes('remove'));$('archBtn').disabled=!sel.some(i=>(i.actions||[]).includes('archive'));
 $('protBtn').textContent=sel.length&&sel.every(i=>i.protected)?'Unprotect':'Protect';
 $('mergeBtn').className=set?'primary':'';$('remBtn').className=set?'':'primary'}
function clearFilters(quiet){$('q').value='';$('minSize').value='';$('datePreset').value='any';$('dFrom').value='';$('dTo').value='';F.types.clear();if(quiet===true)return;buildTypeMenu();readFilters()}
document.addEventListener('change',e=>{const t=e.target;
 if(t.classList.contains('itembox')){const id=+t.dataset.id;t.checked?selected.add(id):selected.delete(id);render()}
 if(t.classList.contains('catbox')){const c=t.dataset.c;for(const i of shown())if(i.category===c&&selectable(i))t.checked?selected.add(i.id):selected.delete(i.id);render()}
 if(t.classList.contains('typebox')){t.checked?F.types.add(t.value):F.types.delete(t.value);readFilters()}
 if(['minSize','sizeUnit','dateField','datePreset','dFrom','dTo'].includes(t.id))readFilters();
 if(t.name==='ws'){controlsDirty=true;render()}
 if(t.id==='areaPick'&&t.value){const v=t.value;t.value='';startScan('area:'+v)}
 if(t.id==='permBox')openPlan('remove',curIds,{permanent:t.checked})});
function sortBy(k){if(sortKey===k)sortDir=-sortDir;else{sortKey=k;sortDir=k==='name'?1:-1}render()}
document.addEventListener('click',e=>{const t=e.target.closest('button,th[data-k],a')||e.target;
 if(t.classList&&t.classList.contains('h2btn')){const c=t.dataset.c;collapsed.has(c)?collapsed.delete(c):collapsed.add(c);render()}
 if(t.matches&&t.matches('th[data-k]'))sortBy(t.dataset.k);
 if(t.closest&&t.closest('.summary .tile')){const c=t.closest('.tile').dataset.c;collapsed.delete(c);render();document.getElementById('cat-'+c)?.scrollIntoView({behavior:'smooth'})}
 if(t.dataset&&t.dataset.bucket){bucketMode=t.dataset.bucket;render()}
 if(t.dataset&&t.dataset.ws){setWs(t.dataset.ws);controlsDirty=true;render()}
 if(t.dataset&&t.dataset.merge){const ids=items.filter(i=>('m'+i.mset)===t.dataset.merge||('d'+i.dup_group)===t.dataset.merge).map(i=>i.id);closeAll();openPlan('merge',ids)}
 if(t.dataset&&t.dataset.analyse)openAnalyse(+t.dataset.analyse);
 if(t.dataset&&t.dataset.act){const ids=t.dataset.ids.split(',').map(Number);closeAll();if(t.dataset.act==='protect')protect(ids,t.dataset.on!=='0');else openPlan(t.dataset.act,ids)}
 if(t.dataset&&t.dataset.undo)doUndo(t.dataset.undo);
 if(t.dataset&&t.dataset.mcheck)runMergeCheck();
 if(t.dataset&&t.dataset.goto){collapsed.delete(t.dataset.goto);setTab('items');document.getElementById('cat-'+t.dataset.goto)?.scrollIntoView({behavior:'smooth'})}
 if(t.dataset&&t.dataset.scan){setControls(t.dataset.scan);startScan(t.dataset.scan)}
 if(t.dataset&&t.dataset.page){page=t.dataset.page;render();scrollTo(0,0)}
 if(e.target.closest&&e.target.closest('#moreCharts>summary'))setTimeout(()=>{moreOpen=$('moreCharts').open},0);
 if(t.id==='stopBtn'){t.disabled=true;t.textContent='Stopping…';api('/api/stop',{}).then(()=>{clearTimeout(pollT);poll()})}
 if(t.dataset&&t.dataset.dupsel)selectIdentical();
 if(t.id==='clearFilters2')clearFilters();
 if(t.dataset&&t.dataset.keep){const k=keepOne(t.dataset.set,t.dataset.keep);render();if(k)$('status').insertAdjacentHTML('beforeend',`<br><span class="good">Keeping ${esc(k.name)}; the other copies in that set are selected. Nothing is removed until you review.</span>`)}
 if(t.dataset&&t.dataset.select){const ids=t.dataset.select.split(',').map(Number);ids.forEach(i=>selected.add(i));render();notify(`Selected ${ids.length} item${ids.length==1?'':'s'}. Review them on the Items tab or with Review selection.`)}
 if(t.dataset&&t.dataset.reveal){api('/api/reveal',{id:+t.dataset.reveal}).then(r=>{if(!r.ok)notify('Could not open Finder for this item.')})}
 if(!e.target.closest('#types'))$('types').classList.remove('open');
 if(!e.target.closest('#moreMenu'))$('moreMenu').open=false});
document.addEventListener('keydown',e=>{const t=e.target;
 if((e.key==='Enter'||e.key===' ')&&t.matches&&t.matches('th[data-k]')){e.preventDefault();sortBy(t.dataset.k)}
 if(e.key==='Escape'&&$('askModal').style.display==='flex'){$('askNo').click();return}
 if(e.key==='Escape'){$('types').classList.remove('open');$('moreMenu').open=false;if($('modal').style.display==='flex')$('mCancel').click();closeAll();$('shareModal').style.display='none'}});
document.addEventListener('mousemove',e=>{const el=e.target.closest&&e.target.closest('[data-tip]');const tip=$('tip');
 if(!el){tip.style.display='none';return}tip.textContent=el.dataset.tip;tip.style.display='block';
 tip.style.left=Math.min(e.clientX+12,innerWidth-tip.offsetWidth-8)+'px';tip.style.top=(e.clientY+14)+'px'});
$('tabOverview').onclick=()=>setTab('overview');$('tabItems').onclick=()=>setTab('items');$('tabInsights').onclick=()=>setTab('insights');
$('q').addEventListener('input',readFilters);$('minSize').addEventListener('input',readFilters);
$('typeBtn').onclick=e=>{e.stopPropagation();$('types').classList.toggle('open')};
$('filterBtn').onclick=()=>{$('filters').hidden=!$('filters').hidden;syncScanBar();if(!$('filters').hidden)$('q').focus()};
$('clearFilters').onclick=clearFilters;
$('selShown').onclick=()=>{const v=shown().filter(selectable);v.forEach(i=>selected.add(i.id));render();
 if(v.length&&shown().length!==items.length)notify(`Selected ${v.length} item${v.length==1?'':'s'} that match the filters. Items you selected earlier stay selected; use Clear selection to start over.`)};
$('clearBtn').onclick=()=>{selected.clear();render()};
$('shareBtn').onclick=()=>{$('moreMenu').open=false;shareSummary()};
$('shareClose').onclick=()=>{$('shareModal').style.display='none'};
$('histClearBtn').onclick=async()=>{$('moreMenu').open=false;if(!await ask('Clear the scan history? The growth and space-freed figures start again from the next scan.'))return;await api('/api/history/clear',{});S.history=[];render()};
$('checksBtn').onclick=async()=>{$('moreMenu').open=false;if(!await ask('Forget the saved file checks? They let a scan skip files that haven\'t changed since an earlier scan. The next scan reads those files again.','Forget'))return;
 try{await api('/api/checks/forget',{});notify('Forgot the saved file checks. The next scan reads files again.','good')}catch(e){if(!e.lost)notify(e.message,'error')}};
$('csvBtn').onclick=()=>{$('moreMenu').open=false;location.href='/api/inventory.csv?t='+encodeURIComponent(T)};
$('homeBtn').onclick=()=>{if(S&&S.scanning)return;page='home';$('filters').hidden=true;render();scrollTo(0,0)};
$('newScanBtn').onclick=()=>{page='home';$('filters').hidden=true;render();scrollTo(0,0)};
$('quitBtn').onclick=async()=>{$('moreMenu').open=false;if(!await ask('Stop '+S.app_name+'? The page will stop working until you start it again in Terminal.','Quit'))return;try{await api('/api/quit',{})}catch(e){}lost(true)};
function closeAll(){for(const id of['anModal','histModal'])$(id).style.display='none'}
let curPlan=null,curAction=null,curIds=[];
const VERB={remove:'Remove',archive:'Archive',merge:'Merge'};
async function openPlan(action,ids,extra){curAction=action;curIds=ids;extra=extra||{};
 if(action==='archive'&&!extra.dest&&!S.archive_folder){showPickFolder();return}
 try{curPlan=await api('/api/plan',Object.assign({action,ids,scan_id:lastScanId},extra))}
 catch(e){if(action==='archive'){showPickFolder(e.message);return}notify(e.message,'error');return}
 showPlan(curPlan)}
function showPickFolder(msg){curPlan=null;$('mTitle').textContent='Archive: choose a folder';$('mIntro').textContent=msg||'Pick where archived items go. Each item keeps its folder path inside it, and the folder is remembered.';
 $('mBody').innerHTML='<p class="showing">An archive folder on another disk frees space on this one. On the same disk, archiving only tidies.</p>';
 $('archRow').style.display='flex';$('dest').value=S.archive_folder||'';$('permRow').style.display='none';$('ackRow').style.display='none';
 $('mGo').style.display='none';$('mCancel').textContent='Cancel';$('modal').style.display='flex'}
function showPlan(P){const v=VERB[P.action],n=P.entries.length;
 $('mTitle').textContent=`Preview: ${v} ${n} item${n==1?'':'s'}`;$('mIntro').textContent='Nothing has changed yet. Check the list, then confirm.';
 let b='';
 if(P.action==='merge'&&P.keep){b+=`<div class="pfacts"><div>Keeps</div><div><b>${esc(P.keep.app||'')}</b> ${esc(placeShort(P.keep.path))}, unchanged</div>`+
   P.entries.map(e=>`<div>Changes</div><div><b>${esc(e.app||'')}</b> ${esc(placeShort(e.fp.path))} becomes a clone at the same path</div>`).join('')+'</div>'}
 else if(n){b+='<div class="plist"><table>'+P.entries.map(e=>`<tr><td>${esc(e.name)}${e.unknown?' <span class="chip unk">unknown use</span>':''}${P.action==='archive'&&!e.frees?' <span class="chip">same disk</span>':''}</td><td>${esc(e.how==='move'?'archive':e.how)}</td><td class="size">${human(e.size)}</td></tr>`).join('')+'</table></div>'}
 if(P.blocked.length)b+='<div class="showing">Left out:</div><ul style="margin:4px 0 8px;padding-left:20px">'+P.blocked.map(x=>`<li class="showing">${esc(x.name)}: ${esc(x.why)}</li>`).join('')+'</ul>';
 b+=`<div class="pfacts"><div>Saves</div><div>up to <b>${human(P.savings)}</b></div><div>Undo</div><div>${esc(P.reversible)}</div>`+(P.dest?`<div>Into</div><div>${esc(placeShort(P.dest))}</div>`:'')+'</div>';
 if(P.risks.length)b+='<ul style="margin:4px 0;padding-left:20px">'+P.risks.map(r=>`<li>${esc(r)}</li>`).join('')+'</ul>';
 if(P.locked)b+=`<div class="lockbox"><b>Merge is locked.</b> ${esc(P.locked)}${/Merge check/.test(P.locked)?' <button data-mcheck="1">Run the Merge check</button>':''}</div>`;
 $('mBody').innerHTML=b;
 $('archRow').style.display=P.action==='archive'?'flex':'none';if(P.dest)$('dest').value=placeShort(P.dest);
 $('permRow').style.display=P.action==='remove'?'flex':'none';$('permBox').checked=!!P.permanent;
 $('ackRow').style.display=P.needs_ack?'flex':'none';$('ackBox').checked=false;
 const g=$('mGo');g.style.display='';g.disabled=!n||!!P.locked;g.textContent=P.permanent?'Delete permanently':`Confirm ${v.toLowerCase()}`;g.className=P.permanent?'danger':'primary';
 $('mCancel').textContent='Cancel';$('modal').style.display='flex'}
$('mCancel').onclick=()=>{$('modal').style.display='none';poll()};
$('mGo').onclick=async()=>{const P=curPlan;if(!P)return;
 if(P.needs_ack&&!$('ackBox').checked){notify('Some items have unknown use. Tick the box if you know what they are, or leave them out.');return}
 if(P.permanent&&!await ask('Delete permanently? This can\'t be undone.','Delete permanently',true))return;
 $('mGo').disabled=true;$('mGo').innerHTML='<span class="spin"></span>Working…';
 try{const r=await api('/api/apply',{plan:P.id,confirm:'yes',ack_unknown:$('ackBox').checked});
  $('mTitle').textContent=`Done: ${r.done.length} ${r.done.length==1?'item':'items'}, ${human(r.freed)}`+(r.skipped.length?`; ${r.skipped.length} not done`:'');
  $('mIntro').innerHTML=r.action?'Checked after the change. You can undo it from More → History and undo'+(P.action==='remove'&&!P.permanent?' until you empty the Trash.':'.'):'';
  $('mBody').innerHTML='<ul style="padding-left:20px">'+r.done.map(x=>`<li class="good">✓ ${esc(x.name)} <span class="path">${esc(x.how)}</span></li>`).join('')+r.skipped.map(x=>`<li class="bad">✗ ${esc(x.name)} <span class="path">${esc(x.why)}</span></li>`).join('')+'</ul>'+
   (P.action==='remove'&&r.done.length&&!P.permanent?'<p class="showing">Space is freed when you empty the Trash.</p>':'');
  for(const x of r.done)selected.delete(x.id);
  for(const id of['archRow','permRow','ackRow'])$(id).style.display='none';$('mGo').style.display='none';$('mCancel').textContent='Close'}
 catch(e){notify(e.message,'error');$('mGo').disabled=false;$('mGo').textContent='Try again'}};
$('chooseBtn').onclick=async()=>{try{const r=await api('/api/choose-folder',{});if(r.path)$('dest').value=r.path;else notify('Type the folder path in the box (the Finder picker works on a Mac only).')}catch(e){notify(e.message,'error')}};
$('destApply').onclick=async()=>{const d=$('dest').value.trim();if(!d){notify('Type or choose a folder.');return}
 try{const r=await api('/api/archive-folder',{path:d});S.archive_folder=r.path;
  if(curIds.length)openPlan('archive',curIds,{dest:r.path});else{$('modal').style.display='none';notify('Archive folder set to '+placeShort(r.path)+'.')}}catch(e){notify(e.message,'error')}};
async function openAnalyse(id){let r;try{r=await api('/api/analyse',{id})}catch(e){notify(e.message,'error');return}
 const it=items.find(i=>i.id===id)||{};$('anTitle').textContent=r.name;
 let h=`<div class="kv"><div>What</div><div>${esc(r.what)} · <b>${esc(r.size_h)}</b></div><div>Where</div><div class="path">${esc(r.path)}</div>
  <div>Used by</div><div class="${r.unknown?'warn':''}">${esc(r.used_by)}</div><div>To get it back</div><div>${esc(r.get_back)}</div>
  <div>Changed</div><div>${esc(date(r.modified))||'not recorded'}</div>${r.protected?'<div>Protected</div><div>Never suggested; Merge, Archive and Remove are off.</div>':''}</div>`;
 if(r.related.length)h+='<div class="sub2">Related</div><ul style="margin:0;padding-left:20px">'+r.related.map(x=>`<li><button class="link" data-analyse="${x.id}">${esc(x.name)}</button> <span class="showing">${esc(x.why)} · ${esc(x.size_h)}</span></li>`).join('')+'</ul>';
 if(r.notes.length)h+='<div style="margin-top:8px">'+r.notes.map(n=>`<span class="chip">${esc(n)}</span>`).join('')+'</div>';
 const acts=r.actions;let a='';
 if(acts.includes('merge')){const key=it.mset?'m'+it.mset:'d'+it.dup_group;a+=`<button class="primary" data-merge="${key}">Merge set…</button>`}
 if(acts.includes('remove'))a+=`<button data-act="remove" data-ids="${id}">Remove…</button>`;
 if(acts.includes('archive'))a+=`<button data-act="archive" data-ids="${id}">Archive…</button>`;
 a+=`<button data-act="protect" data-ids="${id}" data-on="${r.protected?0:1}">${r.protected?'Unprotect':'Protect'}</button>`;
 h+=`<div class="row">${a}</div>`;$('anBody').innerHTML=h;$('anModal').style.display='flex'}
$('anClose').onclick=()=>{$('anModal').style.display='none'};
async function protect(ids,on){try{await api('/api/protect',{ids,on})}catch(e){notify(e.message,'error');return}
 if(on)for(const i of ids)selected.delete(i);await poll();$('status').insertAdjacentHTML('beforeend',`<br><span class="good">${on?'Protected':'Unprotected'} ${ids.length} item${ids.length==1?'':'s'}. ${on?'They won\'t be suggested, and Merge, Archive and Remove are off for them.':''} Undo from More → History and undo.</span>`)}
function renderHistory(){const A=[...(S.actions||[])].reverse(),M=S.merge||{};
 let h=`<div class="lockbox" style="background:var(--chip)">${M.ready?`Merge is unlocked on this Mac (checked ${esc(date(M.last.t))}).`:esc(M.why||'')} ${S.locked?'':'<button data-mcheck="1">Check Merge on this Mac</button>'}</div>`;
 if(!A.length)h+='<div class="empty">No changes yet.</div>';
 else h+='<table class="top10">'+A.map(a=>`<tr><td class="date">${esc(date(a.t))}</td><td>${esc(a.summary)}<div class="path">${esc((a.names||[]).slice(0,3).join(', '))}${(a.names||[]).length>3?' …':''}</div></td><td>${a.undone?'<span class="chip same">undone</span>':a.undo_kind==='no'?'<span class="chip">no undo</span>':`<button data-undo="${esc(a.id)}">Undo</button><div class="showing">${esc(a.undo_kind==='yes'?'':a.undo_kind)}</div>`}</td></tr>`).join('')+'</table>';
 $('histBody').innerHTML=h}
async function doUndo(aid){const a=(S.actions||[]).find(x=>x.id===aid);if(!a||!await ask(`Undo "${a.summary}"?`,'Undo'))return;
 try{const r=await api('/api/undo',{action:aid,confirm:'yes'});notify(r.ok?`Put back: ${r.back.length}.`:`Put back ${r.back.length}. Not done: ${r.problems.join('; ')}`,r.ok?'good':'error')}catch(e){notify(e.message,'error')}
 await poll();renderHistory()}
async function runMergeCheck(){if(!await ask('The Merge check makes two 32 MB test files in a temporary folder in ~/.config/unstuffy, merges them, checks contents, permissions, dates and free space, undoes it and deletes the folder. Nothing else is touched. Run it?','Run the check'))return;
 let r;try{r=await api('/api/merge-check',{})}catch(e){notify(e.message,'error');return}
 notify((r.passed?'Passed: Merge is unlocked.\n\n':'Not passed: Merge stays locked.\n'+r.why+'\n\n')+r.checks.map(c=>(c.ok?'✓ ':'✗ ')+c.check+(c.detail?' ('+c.detail+')':'')).join('\n'),r.passed?'good':'error');
 await poll();if($('histModal').style.display==='flex')renderHistory();if(curPlan&&curPlan.action==='merge'&&$('modal').style.display==='flex')openPlan('merge',curIds)}
$('histBtn').onclick=()=>{$('moreMenu').open=false;renderHistory();$('histModal').style.display='flex'};
$('histClose').onclick=()=>{$('histModal').style.display='none'};
$('mergeCheckBtn').onclick=()=>{$('moreMenu').open=false;runMergeCheck()};
$('archFolderBtn').onclick=()=>{$('moreMenu').open=false;curIds=[];showPickFolder()};
$('anBtn').onclick=()=>{const id=[...selected][0];if(id)openAnalyse(id)};
$('remBtn').onclick=()=>openPlan('remove',[...selected]);
$('archBtn').onclick=()=>openPlan('archive',[...selected]);
$('mergeBtn').onclick=()=>openPlan('merge',[...selected]);
$('protBtn').onclick=()=>{const sel=items.filter(i=>selected.has(i.id));protect(sel.map(i=>i.id),!sel.every(i=>i.protected))};
poll();
</script></body></html>
"""


# ---------------------------------------------------------------------------
# Settings file
# ---------------------------------------------------------------------------
EXAMPLE_CONFIG = {
    "default_folders": True,
    "scan_folders": ["~/Movies/Exports", "/Volumes/MyExternalDrive/Projects"],
    "exclude": ["~/Documents/Keep", "~/Desktop/Finished videos"],
    "extra_caches": [
        {"name": "ComfyUI models", "path": "~/ComfyUI/models", "category": "Other AI models & caches",
         "note": "re-download from the model sites"}
    ],
    "min_size_mb": DEFAULT_MIN_MB,
    "keep_history": True,
    "keep_file_checks": True,
    "low_priority": True,
    "archive_folder": "/Volumes/MyExternalDrive/Archive",
    "scanners": ["~/.config/unstuffy/scanners"],
}


def carry_over_old_files(home):
    """Copy settings, scan history and the removal log kept under an earlier name of the tool,
    once, so nothing is lost after the rename. The old files are left where they are."""
    done = []
    new_dir = os.path.join(home, ".config", APP_SLUG)
    for old in OLD_SLUGS:
        old_dir = os.path.join(home, ".config", old)
        for fn in ("config.json", "history.json"):
            src, dst = os.path.join(old_dir, fn), os.path.join(new_dir, fn)
            if os.path.isfile(src) and not os.path.exists(dst):
                try:
                    os.makedirs(new_dir, exist_ok=True)
                    shutil.copy2(src, dst)
                    done.append(fn)
                except OSError:
                    pass
        src, dst = os.path.join(home, f"{old}-log.csv"), os.path.join(home, f"{APP_SLUG}-log.csv")
        if os.path.isfile(src) and not os.path.exists(dst):
            try:
                shutil.copy2(src, dst)
                done.append(os.path.basename(dst))
            except OSError:
                pass
    return done


def load_config(path, home):
    """Read settings from JSON. Missing default file is fine; a named file must exist."""
    if not path:
        path = os.path.join(home, ".config", APP_SLUG, "config.json")
        if not os.path.exists(path):
            return {}
    with open(os.path.expanduser(path)) as fh:
        conf = json.load(fh)
    if not isinstance(conf, dict):
        raise ValueError("the settings file must hold a JSON object")
    return conf


# ---------------------------------------------------------------------------
# Command line: the same five steps as the page
# ---------------------------------------------------------------------------
CLI_COMMANDS = ("open", "scan", "analyse", "analyze", "protect", "unprotect", "remove", "archive",
                "merge", "apply", "history", "undo", "merge-check", "forget-checks")


def common_args(ap):
    ap.add_argument("--add", action="append", default=[], metavar="FOLDER",
                    help="extra folder to scan, e.g. an external drive (repeatable)")
    ap.add_argument("--config", metavar="FILE",
                    help=f"settings file (default: ~/.config/{APP_SLUG}/config.json if it exists)")
    ap.add_argument("--no-file-checks", action="store_true",
                    help="don't remember file checks between launches (every scan reads files again)")
    ap.add_argument("--no-history", action="store_true",
                    help=f"don't keep a scan history (normally in ~/.config/{APP_SLUG}/history.json)")
    for key, label in (("video", "video file"), ("audio", "audio file"), ("image", "single image"),
                       ("archive", "archive or installer"), ("model", "loose model file"),
                       ("leftover", "project leftover"), ("dup", "file to compare for duplicates")):
        ap.add_argument(f"--{key}-min-mb", type=float, dest=f"min_{key}",
                        help=f"smallest {label} to list (MB, default {DEFAULT_MIN_MB[key]:g})")
    ap.add_argument("--media-min-mb", type=float, dest="min_media", help=argparse.SUPPRESS)
    ap.add_argument("--home", default=os.path.expanduser("~"), help=argparse.SUPPRESS)
    ap.add_argument("--sysroot", default="/", help=argparse.SUPPRESS)
    ap.add_argument("--trash-method", default="auto",
                    choices=["auto", "trash-cmd", "finder", "manual"], help=argparse.SUPPRESS)
    ap.add_argument("--no-docker", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--no-ollama-cli", action="store_true", help=argparse.SUPPRESS)


def config_from_args(a):
    moved = carry_over_old_files(a.home)
    if moved:
        print(f"Carried over from the earlier name: {', '.join(moved)}", file=sys.stderr)
    conf = load_config(a.config, a.home)
    mins = dict(conf.get("min_size_mb") or {})
    for key in ("media", "video", "audio", "image", "archive", "model", "leftover", "dup"):
        val = getattr(a, f"min_{key}", None)
        if val is not None:
            mins[key] = val
    cfg = Config(a.home, list(conf.get("scan_folders") or []) + a.add, mins=mins,
                 docker=not a.no_docker, ollama_cli=not a.no_ollama_cli,
                 default_folders=conf.get("default_folders", True),
                 exclude=conf.get("exclude") or [], extra_caches=conf.get("extra_caches") or [],
                 sysroot=a.sysroot,
                 history=not a.no_history and conf.get("keep_history", True),
                 keep_checks=not a.no_file_checks and conf.get("keep_file_checks", True),
                 low_priority=conf.get("low_priority", True),
                 archive_folder=conf.get("archive_folder"),
                 scanner_folders=conf.get("scanners") or [])
    if cfg.archive_folder:
        cfg.archive_folder = cfg.expand(cfg.archive_folder)
    for p in cfg.extra_roots:
        if not os.path.isdir(p):
            print(f"Note: {p} is not a folder, skipping it.", file=sys.stderr)
    return cfg


def save_last_scan(cfg, sc, took=None):
    """The last scan, for the command line's numbers and so the page can open it again after a
    restart. Kept only on this Mac."""
    write_json(state_path(cfg, "last-scan.json"), {
        "t": int(time.time()), "mode": sc.mode, "version": VERSION,
        "items": [item_record(i) for i in sc.items], "versions": sc.versions,
        "variants": sc.variants, "dup_status": sc.dup_status, "dup_scope": sc.dup_scope,
        "profile": sc.profile, "insights": sc.insights, "errors": sc.errors,
        "denied": sc.denied, "docker": sc.docker_status, "stopped": sc.stopped, "took": took})


def load_last_scan(cfg):
    d = read_json(state_path(cfg, "last-scan.json"), {})
    if not d.get("items") and not d.get("t"):
        raise ValueError("no scan yet: run 'unstuffy scan' first")
    if d.get("version") != VERSION:
        raise ValueError("the last scan was made by another version: run 'unstuffy scan' again")
    return d, [item_from_record(r) for r in d["items"]]


def pick_items(items, refs):
    by_id = {i.id: i for i in items}
    out = []
    for r in refs:
        r = str(r).strip()
        if r[:1] in ("d", "m") and r[1:].isdigit():
            out += set_members(items, r)
        elif r.isdigit() and int(r) in by_id:
            out.append(by_id[int(r)])
        else:
            raise ValueError(f"'{r}' isn't in the last scan: use the numbers 'unstuffy scan' prints")
    seen, uniq = set(), []
    for i in out:
        if i.id not in seen:
            seen.add(i.id)
            uniq.append(i)
    return uniq


def print_scan(sc, out=print):
    pr = sc.profile or {}
    label = (f"{WS_NAME[sc.ws]} workspace" if sc.ws else
             "all four workspaces" if sc.mode in ("quick", "full") else scan_label(sc.mode))
    depth = sc.ws_depth or ("full" if sc.mode == "full" else "quick" if sc.mode == "quick" else "")
    out(f"{APP_NAME} {VERSION} · {label}{' · ' + depth if depth else ''} · read-only scan · nothing changed")
    st = sc.stats
    out(f"  Took {st.get('took_s', 0):.1f} s, {st.get('cpu_s', 0):.1f} s of CPU{work_note(st)}.\n")
    if pr.get("total"):
        out(f"  Found {human(pr['total'])}, each file counted once. Not changed in 6+ months: {human(pr['untouched'])}.")
        sm = pr.get("same") or {}
        parts = []
        if sm.get("model_sets"):
            parts.append(f"{sm['model_sets']} set{'' if sm['model_sets'] == 1 else 's'} of model files kept in more than one app")
        if sm.get("files_checked") == "not_checked":
            parts.append("other files not compared in this scan (unstuffy scan --dups compares them)")
        else:
            parts.append(f"{sm.get('file_sets', 0)} set{'' if sm.get('file_sets') == 1 else 's'} of identical files"
                         + (" so far: the scan was stopped" if sm.get("files_checked") == "partial" else ""))
        if sm.get("model_sets") or sm.get("files_checked") != "not_checked":
            out(f"  Identical copies: {human(sm.get('total', 0))} could be freed · {'; '.join(parts)}.")
        else:
            out(f"  Identical copies: not checked · {'; '.join(parts)}.")
        for k in WS_KEYS:
            if pr["ws"].get(k) and (not sc.ws or sc.ws == k):
                head = pr["ws_head"].get(k)
                out(f"  {WS_NAME[k]:<10} {human(pr['ws'][k]):>10}" + (f"   {head}" if head else ""))
        out("")
    cats = [c for c in CATEGORIES if any(i.category == c for i in sc.items)]
    for c in cats:
        its = [i for i in sc.items if i.category == c]
        out(f"{c}: {human(sum(i.size for i in its if i.deletable))}")
        for i in sorted(its, key=lambda x: -x.size)[:12]:
            tags = []
            if i.dup_group:
                tags.append(f"set d{i.dup_group}")
            if i.extra.get("mset"):
                tags.append(f"set m{i.extra['mset']}")
            if use_of(i) is None:
                tags.append("unknown use")
            if i.extra.get("protected"):
                tags.append("protected")
            if not i.deletable:
                tags.append("info" if i.kind == "info" else "remove via its app")
            out(f"  {i.id:>4}  {human(i.size):>9}  {i.name}" + (f"  [{', '.join(tags)}]" if tags else ""))
        if len(its) > 12:
            out(f"        … and {len(its) - 12} more (unstuffy scan --json lists all)")
    msets = {}
    for i in sc.items:
        if i.extra.get("mset"):
            msets.setdefault(i.extra["mset"], []).append(i)
    if msets:
        out("\nIdentical model files (merge or remove one):")
        for n, its in sorted(msets.items()):
            out(f"  m{n}  {human(its[0].size)} each · {', '.join(i.extra['app'] for i in its)}")
    if sc.variants:
        out("\nVariants, not duplicates (different format or quantisation; never merged):")
        for v in sc.variants:
            out(f"  {v['model']}: {', '.join(v['apps'])} · items {', '.join(map(str, v['ids']))}")
    if sc.versions:
        out("\nVersions to review (similar names, different contents; never treated as duplicates):")
        for v in sc.versions:
            out(f"  {v['name']} in {place_short(v['folder'], sc.cfg.home)} · items {', '.join(map(str, v['ids']))}")
    if cats:
        out("\nA file can show in two lists above (for example a model in its app and in Same model file);"
            " the Found figure counts it once.")
    out("\nNext: unstuffy analyse <number>  ·  unstuffy remove|archive <numbers>  ·  unstuffy merge m<n>|d<n>")


def print_plan(plan, cfg, out=print, show_run=True):
    verb = {"remove": "Remove", "archive": "Archive", "merge": "Merge"}[plan["action"]]
    out(f"Plan {plan['id']} · {verb} · nothing changed yet\n")
    if plan["action"] == "merge":
        k = plan["keep"]
        out(f"  Keep    {place_short(k['path'], cfg.home)}  ({k['app']})")
        for e in plan["entries"]:
            out(f"  Clone   {place_short(e['fp']['path'], cfg.home)}  ({e['app']})")
    else:
        for e in plan["entries"]:
            out(f"  {e['how']:<18} {human(e['size']):>9}  {e['name']}" + ("  [unknown use]" if e.get("unknown") else ""))
        if plan.get("dest"):
            out(f"  Into    {place_short(plan['dest'], cfg.home)}")
    for b in plan["blocked"]:
        out(f"  Skipped {b['name']}: {b['why']}")
    out(f"\n  Saves   up to {human(plan['savings'])}")
    out(f"  Undo    {plan['reversible']}")
    for r in plan["risks"]:
        out(f"  Note    {r}")
    if plan.get("locked"):
        out(f"\n  Locked: {plan['locked']}")
    elif plan["entries"] and show_run:
        out(f"\nRun: unstuffy apply {plan['id']}")


def cli(argv):
    cmd, rest = argv[0], argv[1:]
    if cmd == "analyze":
        cmd = "analyse"
    ap = argparse.ArgumentParser(prog=f"{APP_SLUG} {cmd}")
    common_args(ap)
    if cmd in ("scan", "open"):
        g = ap.add_mutually_exclusive_group()
        g.add_argument("--workspace", "-w", choices=WS_KEYS)
        g.add_argument("--all", action="store_true", help="all four workspaces (default for scan; for open, starts that scan)")
        g.add_argument("--dups", action="store_true", help="identical files and repeated downloads only")
        g.add_argument("--area", choices=list(AREAS))
        ap.add_argument("--full", action="store_true", help="every folder in your home folder (default: quick)")
    if cmd == "scan":
        ap.add_argument("--json", action="store_true", help="print everything as JSON")
        ap.add_argument("--csv", metavar="FILE", help="also write the inventory to FILE")
    if cmd == "open":
        ap.add_argument("--port", type=int, default=0)
        ap.add_argument("--no-browser", action="store_true")
        ap.add_argument("--read-only", "--dry-run", action="store_true", dest="read_only",
                        help="nothing can be changed from the page")
    if cmd in ("analyse",):
        ap.add_argument("item")
        ap.add_argument("--json", action="store_true")
    if cmd in ("protect", "unprotect"):
        ap.add_argument("targets", nargs="*", help="numbers from the last scan, or paths")
        ap.add_argument("--list", action="store_true")
    if cmd in ("remove", "archive", "merge"):
        ap.add_argument("items", nargs="+", help="numbers from the last scan, or a set: d<n> or m<n>")
        ap.add_argument("--json", action="store_true")
    if cmd == "remove":
        ap.add_argument("--permanent", action="store_true", help="delete instead of using the Trash (no undo)")
    if cmd == "archive":
        ap.add_argument("--to", metavar="FOLDER", help="archive folder (remembered after the first time)")
    if cmd == "merge":
        ap.add_argument("--keep", type=int, help="number of the file to keep (default: the oldest)")
    if cmd == "apply":
        ap.add_argument("plan")
        ap.add_argument("--i-know-these", action="store_true", dest="ack",
                        help="confirm you know what items of unknown use are")
    if cmd == "undo":
        ap.add_argument("action")
    if cmd == "history":
        ap.add_argument("--json", action="store_true")
    a = ap.parse_args(rest)
    try:
        cfg = config_from_args(a)
    except (OSError, ValueError) as ex:
        print(f"Could not read the settings file: {ex}", file=sys.stderr)
        return 2
    try:
        return run_cli(cmd, a, cfg)
    except ValueError as ex:
        print(f"{APP_NAME}: {ex}", file=sys.stderr)
        return 1


def open_mode(a):
    """The scan to start when the page opens: none, unless the command line asked for one."""
    if any(getattr(a, k, None) for k in ("dups", "area", "workspace", "full", "quick", "scan", "all")):
        return cli_mode(a)
    return None


def cli_mode(a):
    if getattr(a, "dups", False):
        return "dups-full" if a.full else "dups-quick"
    if getattr(a, "area", None):
        return "area:" + a.area
    if getattr(a, "workspace", None):
        return f"ws:{a.workspace}:{'full' if a.full else 'quick'}"
    return "full" if a.full else "quick"


def ask_yes(prompt):
    if not sys.stdin.isatty():
        print(prompt + " (no answer: stdin is not a terminal, so nothing was changed)")
        return False
    try:
        return input(prompt + " ").strip().lower() == "yes"
    except EOFError:
        return False


def run_cli(cmd, a, cfg):
    if cmd == "open":
        return serve(cfg, open_mode(a), a.port, a.no_browser, a.read_only, a.trash_method)
    if cmd == "scan":
        mode = cli_mode(a)
        if (mode in ("full", "dups-full") or mode.endswith(":full")) and on_battery():
            print("Your Mac is on battery. A quick scan (without --full) uses much less power; "
                  "this full scan carries on.", file=sys.stderr)
        sc = Scanner(cfg, progress=lambda m: print(m, file=sys.stderr), mode=mode)
        sc.scan()
        save_last_scan(cfg, sc)
        if a.csv:
            with open(a.csv, "w", newline="") as fh:
                fh.write(inventory_csv(sc.items))
            print(f"Wrote {len(sc.items)} items to {a.csv}", file=sys.stderr)
        if a.json:
            print(json.dumps({"version": VERSION, "mode": sc.mode, "workspace": sc.ws,
                              "read_only": True, "profile": sc.profile,
                              "items": [i.to_json() for i in sc.items], "versions": sc.versions,
                              "variants": sc.variants, "insights": sc.insights,
                              "dup_status": sc.dup_status, "errors": sc.errors}, indent=1))
        else:
            print_scan(sc)
            for e in sc.errors:
                print("Could not read:", e, file=sys.stderr)
        return 0
    if cmd == "analyse":
        _, items = load_last_scan(cfg)
        it = pick_items(items, [a.item])
        if len(it) != 1:
            raise ValueError("analyse takes one number")
        r = analyse_item(it[0], items, cfg.home)
        if a.json:
            print(json.dumps(r, indent=1))
            return 0
        print(f"{r['name']} · {r['size_h']}\n")
        print(f"  What      {r['what']}")
        print(f"  Where     {r['path']}")
        print(f"  Used by   {r['used_by']}")
        print(f"  Get back  {r['get_back']}")
        for rel in r["related"]:
            print(f"  Related   {rel['id']}: {rel['name']} ({rel['why']})")
        for n in r["notes"]:
            print(f"  Note      {n}")
        if r["protected"]:
            print("  Protected: never suggested; Merge, Archive and Remove are off.")
        print(f"\n  Possible actions: {', '.join(x for x in r['actions'] if x != 'analyse')}")
        return 0
    if cmd in ("protect", "unprotect"):
        if a.list or not a.targets:
            for p in read_protect(cfg):
                print(place_short(p, cfg.home))
            return 0
        paths = []
        for t in a.targets:
            if t.isdigit() or (t[:1] in "dm" and t[1:].isdigit()):
                _, items = load_last_scan(cfg)
                paths += [i.main for i in pick_items(items, [t])]
            else:
                paths.append(cfg.expand(t))
        for p in paths:
            act = protect_action(cfg, p, cmd == "protect")
            print(act["summary"] + (f" · logged as {act['id']}" if cmd == "protect" else ""))
        return 0
    if cmd in ("remove", "archive", "merge"):
        _, items = load_last_scan(cfg)
        sel = pick_items(items, a.items)
        dest = None
        if cmd == "archive":
            dest = a.to or cfg.archive_folder
            if not dest:
                raise ValueError("choose a folder: unstuffy archive <numbers> --to <folder>")
            if a.to:
                conf = read_json(state_path(cfg, "config.json"), {})
                conf["archive_folder"] = place_short(cfg.expand(a.to), cfg.home)
                write_json(state_path(cfg, "config.json"), conf)
        plan = make_plan(cfg, cmd, sel, items, dest=dest, permanent=getattr(a, "permanent", False),
                         keep_id=getattr(a, "keep", None))
        if a.json:
            print(json.dumps(plan, indent=1))
        else:
            print_plan(plan, cfg)
        return 0
    if cmd == "apply":
        plan = load_plan(cfg, a.plan)
        print_plan(plan, cfg, show_run=False)
        if plan.get("locked") or not plan["entries"]:
            return 1
        if plan.get("needs_ack") and not a.ack:
            print("\nSome items have unknown use. If you know what they are, run again with --i-know-these.")
            return 1
        verb = {"remove": "Remove", "archive": "Archive", "merge": "Merge"}[plan["action"]]
        n = len(plan["entries"])
        if not ask_yes(f"\n{verb} {n} item{'s' if n != 1 else ''}, up to {human(plan['savings'])}. Type yes to continue:"):
            print("Nothing changed.")
            return 1
        res = apply_plan(cfg, plan, Deleter(cfg, a.trash_method), ack_unknown=a.ack)
        for d in res["done"]:
            print(f"  Done     {d['name']}: {d['how']}")
        for s_ in res["skipped"]:
            print(f"  Skipped  {s_['name']}: {s_['why']}")
        if res["action"]:
            print(f"\nChecked after the change. Logged as {res['action']}"
                  + ("" if plan["action"] == "remove" and plan["reversible"] == "no" else f"; undo with: unstuffy undo {res['action']}"))
        return 0 if res["ok"] else 1
    if cmd == "history":
        acts = read_actions(cfg)
        if a.json:
            print(json.dumps(acts, indent=1))
            return 0
        if not acts:
            print("No actions yet.")
        for x in acts[-40:]:
            when = datetime.fromtimestamp(x["t"]).strftime("%Y-%m-%d %H:%M")
            state = "undone" if x.get("undone") else f"undo: {x['undo_kind']}"
            print(f"  {x['id']:<5} {when}  {x['summary']}  ({state})")
        return 0
    if cmd == "undo":
        r = undo_action(cfg, a.action)
        for p in r["back"]:
            print(f"  Back  {place_short(p, cfg.home)}")
        for p in r["problems"]:
            print(f"  Not   {p}")
        return 0 if r["ok"] else 1
    if cmd == "forget-checks":
        forget_checks(cfg)
        print("Forgot the saved file checks. The next scan reads files again.")
        return 0
    if cmd == "merge-check":
        print("Checking Merge on this Mac with two test files in a temporary folder…")
        r = merge_check(cfg)
        for c in r["checks"]:
            print(f"  {'ok ' if c['ok'] else 'NO '} {c['check']}" + (f": {c['detail']}" if c["detail"] else ""))
        print("Passed: Merge is unlocked." if r["passed"] else f"Not passed: {r['why']}. Merge stays locked.")
        return 0 if r["passed"] else 1
    return 2


LAUNCH = ["python3 unstuffy.py"]


def serve(cfg, mode=None, port=0, no_browser=False, read_only=False, trash_method="auto"):
    log = setup_log(cfg)
    sess = read_session(cfg)
    token = sess.get("token") if isinstance(sess.get("token"), str) and len(sess["token"]) >= 24 else secrets.token_urlsafe(24)
    app = App(cfg, Deleter(cfg, trash_method), locked=read_only)
    port_ref = [0]
    handler = make_handler(app, token, port_ref)
    server = None
    for p in ([port] if port else ([sess["port"]] if isinstance(sess.get("port"), int) else []) + [0]):
        try:
            server = ThreadingHTTPServer(("127.0.0.1", p), handler)
            break
        except OSError:
            if port:
                raise
    server.daemon_threads = True
    port_ref[0] = server.server_address[1]
    write_session(cfg, port_ref[0], token)
    LAUNCH[0] = "python3 " + place_short(os.path.abspath(sys.argv[0] if sys.argv and sys.argv[0].endswith(".py") else __file__), cfg.home)
    url = f"http://127.0.0.1:{port_ref[0]}/?t={token}"
    if mode:
        app.start_scan(mode)
    elif app.restore_last():
        LOG.info("reopened the last scan")
    LOG.info("%s %s started on port %d%s", APP_NAME, VERSION, port_ref[0], f", {mode}" if mode else "")
    print(f"{APP_NAME} {VERSION} is running. " + (f"Started a {scan_label(mode)}. " if mode else
                                        "Nothing is scanned until you pick a workspace on the page. ")
          + "Discovery is read-only: nothing changes until you confirm a preview"
          + (" (and --read-only is on, so nothing can change)." if read_only else "."))
    if app.restored:
        print("Your last scan is ready to open again from the Home page.")
    print(f"Open: {url}")
    print("Keep this Terminal window open while you use the page: closing it, or pressing Ctrl+C,\n"
          f"stops {APP_NAME} and the page can't do anything until you start it again. If your Mac\n"
          "sleeps, it carries on when the Mac wakes. To stop, press Ctrl+C here or use More > Quit.")
    print(f"If something goes wrong, details are written to {place_short(log, cfg.home)}.")
    if not no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever(poll_interval=2)   # wakes less often while idle
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    LOG.info("stopped")
    print("Stopped.")
    return 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] in CLI_COMMANDS:
        return cli(argv)
    ap = argparse.ArgumentParser(
        description="Unstuffy: see what fills your Mac by workspace (AI, Creator, Developer, "
                    "General), understand it, and act only after a preview. Commands: "
                    + ", ".join(c for c in CLI_COMMANDS if c != "analyze")
                    + ". Run 'unstuffy <command> -h' for each. With no command, opens the Home page; "
                    "nothing is scanned until you pick a workspace there.")
    common_args(ap)
    ap.add_argument("--workspace", "-w", choices=WS_KEYS,
                    help="start a scan of one workspace when the page opens (quick unless --full)")
    ap.add_argument("--scan", action="store_true",
                    help="start a quick scan of all four workspaces when the page opens")
    ap.add_argument("--full", action="store_true",
                    help="start a full scan when the page opens (with --workspace: of that workspace)")
    ap.add_argument("--quick", action="store_true",
                    help="start a quick scan when the page opens; with --list or --csv: quick scan only")
    ap.add_argument("--dups", action="store_true",
                    help="duplicate scan: identical files and repeated downloads in your folders")
    ap.add_argument("--area", choices=list(AREAS), help="scan one area only: " + ", ".join(AREAS))
    ap.add_argument("--read-only", "--dry-run", action="store_true", dest="read_only",
                    help="nothing can be changed from the page")
    ap.add_argument("--csv", metavar="FILE", help="scan, write the inventory to FILE and exit")
    ap.add_argument("--list", action="store_true", help="same as 'unstuffy scan --full'")
    ap.add_argument("--print-config", action="store_true", help="print an example settings file and exit")
    ap.add_argument("--port", type=int, default=0, help="port for the local page (default: any free)")
    ap.add_argument("--no-browser", action="store_true", help="don't open the browser")
    a = ap.parse_args(argv)
    if a.print_config:
        print(json.dumps(EXAMPLE_CONFIG, indent=2))
        return 0
    try:
        cfg = config_from_args(a)
    except (OSError, ValueError) as ex:
        print(f"Could not read the settings file: {ex}", file=sys.stderr)
        return 2
    if a.csv or a.list:
        if a.area or a.dups or a.workspace:
            mode = cli_mode(argparse.Namespace(dups=a.dups, area=a.area, workspace=a.workspace,
                                               full=not a.quick))
        else:
            mode = "quick" if a.quick else "full"
        sc = Scanner(cfg, progress=lambda m: print(m, file=sys.stderr), mode=mode)
        sc.scan()
        save_last_scan(cfg, sc)
        if a.csv:
            with open(a.csv, "w", newline="") as fh:
                fh.write(inventory_csv(sc.items))
            print(f"Wrote {len(sc.items)} items to {a.csv}")
        if a.list:
            print_scan(sc)
            if sc.insights:
                print("\nInsights")
                for ins in sc.insights:
                    print(f"\n* {ins['title']}" + (f" ({ins['size_h']})" if ins["size_h"] else ""))
                    for ln in ins["lines"]:
                        print(f"  - {ln}")
                    for c in ins["commands"]:
                        print(f"    $ {c}")
        for e in sc.errors:
            print("Could not read:", e, file=sys.stderr)
        return 0
    return serve(cfg, open_mode(a), a.port, a.no_browser, a.read_only, a.trash_method)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except BrokenPipeError:          # e.g. "unstuffy scan | head": stop quietly
        try:
            sys.stdout = open(os.devnull, "w")
        except OSError:
            pass
        sys.exit(0)
