"""Builds a fake Mac home folder with one sample of every kind of leftover the tool looks for.
Sizes are small (1-8 MB) so tests run fast; the tests lower the tool's size thresholds to match."""
import json
import os
import shutil
import sys

MB = 1000 * 1000


def blob(path, size, fill=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        if fill is None:
            f.write(os.urandom(size))
        else:
            f.write(fill * size)


def ollama_manifest(root, ns, model, tag, digests):
    p = os.path.join(root, "manifests", "registry.ollama.ai", ns, model, tag)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    layers = [{"mediaType": "application/vnd.ollama.image.model", "digest": d, "size": 0}
              for d in digests[1:]]
    with open(p, "w") as f:
        json.dump({"schemaVersion": 2, "config": {"digest": digests[0]}, "layers": layers}, f)
    return p


def build(H):
    # --- Ollama: two models share one 2 MB blob; one orphan blob --------------
    om = os.path.join(H, ".ollama", "models")
    shared = "sha256:" + "a" * 64
    l1 = "sha256:" + "b" * 64
    l2 = "sha256:" + "c" * 64
    c1 = "sha256:" + "d" * 64
    c2 = "sha256:" + "e" * 64
    for dg, sz in ((shared, 2 * MB), (l1, 3 * MB), (l2, 4 * MB), (c1, 1000), (c2, 1000)):
        blob(os.path.join(om, "blobs", dg.replace(":", "-")), sz)
    blob(os.path.join(om, "blobs", "sha256-" + "f" * 64 + "-partial"), 1 * MB)
    ollama_manifest(om, "library", "llama3.2", "3b", [c1, shared, l1])
    ollama_manifest(om, "library", "qwen3", "8b", [c2, shared, l2])

    # --- Hugging Face hub with an MLX model (snapshot files are symlinks) ------
    repo = os.path.join(H, ".cache", "huggingface", "hub", "models--mlx-community--Llama-3.2-1B-4bit")
    blob(os.path.join(repo, "blobs", "1111"), 3 * MB)
    snap = os.path.join(repo, "snapshots", "abc123")
    os.makedirs(snap, exist_ok=True)
    os.symlink("../../blobs/1111", os.path.join(snap, "model.safetensors"))
    os.makedirs(os.path.join(repo, "refs"), exist_ok=True)
    open_(os.path.join(repo, "refs", "main"), "abc123")
    blob(os.path.join(H, ".cache", "huggingface", "hub",
                      "models--openai--whisper-large-v3", "blobs", "2222"), 2 * MB)
    # a cancelled download: settings files only, no weights
    part = os.path.join(H, ".cache", "huggingface", "hub", "models--example-org--Big-Chat-30B")
    blob(os.path.join(part, "blobs", "cfg1"), 2 * MB)
    psnap = os.path.join(part, "snapshots", "def456")
    os.makedirs(psnap, exist_ok=True)
    os.symlink("../../blobs/cfg1", os.path.join(psnap, "tokenizer.json"))

    # --- LM Studio ---------------------------------------------------------------
    blob(os.path.join(H, ".lmstudio", "models", "lmstudio-community", "Qwen3-8B-GGUF",
                      "Qwen3-8B-Q4_K_M.gguf"), 3 * MB + 4096)

    # --- Other AI caches ------------------------------------------------------------
    blob(os.path.join(H, ".cache", "whisper", "base.pt"), 2 * MB)

    # --- Package caches ----------------------------------------------------------------
    blob(os.path.join(H, "Library", "Caches", "pip", "http-v2", "x"), 2 * MB)
    blob(os.path.join(H, ".cache", "uv", "wheels", "y"), 2 * MB)
    blob(os.path.join(H, ".npm", "_cacache", "content-v2", "z"), 2 * MB)
    gomod = os.path.join(H, "go", "pkg", "mod", "github.com", "x", "y@v1")
    blob(os.path.join(gomod, "a.go"), 2 * MB)
    os.chmod(os.path.join(gomod, "a.go"), 0o444)
    os.chmod(gomod, 0o555)

    # --- Xcode ----------------------------------------------------------------------------
    blob(os.path.join(H, "Library", "Developer", "Xcode", "DerivedData",
                      "MyApp-abcdefghijklmnopqrstuvwxyz", "Build", "o"), 2 * MB)

    # --- Docker Desktop disk image (sparse: 1 GB apparent, ~1 MB used) ---------------------
    raw = os.path.join(H, "Library", "Containers", "com.docker.docker", "Data", "vms", "0",
                       "data", "Docker.raw")
    os.makedirs(os.path.dirname(raw), exist_ok=True)
    with open(raw, "wb") as f:
        f.write(os.urandom(MB))
        f.truncate(1000 * MB)

    # --- Something in ~/Library that is NOT a known cache: must never be listed ---------------
    blob(os.path.join(H, "Library", "Application Support", "SomeApp", "intro.mp4"), 3 * MB)

    # --- Project leftovers -------------------------------------------------------------------------
    P = os.path.join(H, "Documents", "GitHub", "webapp")
    open_(os.path.join(P, "package.json"), "{}")
    blob(os.path.join(P, "node_modules", "react", "index.js"), 6 * MB)
    blob(os.path.join(P, "build", "bundle.js"), 6 * MB)
    blob(os.path.join(P, ".venv", "lib", "site.py"), 6 * MB)
    open_(os.path.join(P, ".venv", "pyvenv.cfg"), "home = /usr/bin")
    blob(os.path.join(P, "node_modules", "big.mp4"), 3 * MB)  # media inside node_modules: not listed separately
    R = os.path.join(H, "Documents", "GitHub", "rusty")
    open_(os.path.join(R, "Cargo.toml"), "[package]")
    blob(os.path.join(R, "target", "debug", "rusty"), 6 * MB)
    N = os.path.join(H, "Documents", "notes")
    blob(os.path.join(N, "build", "my-own-notes.txt"), 6 * MB)  # 'build' with no project marker: keep
    blob(os.path.join(H, "Documents", "tiny", "node_modules", "a.js"), 100 * 1000)  # under threshold

    # --- Rendered video output --------------------------------------------------------------
    C = os.path.join(H, "Documents", "demo-app", "out")
    blob(os.path.join(C, "full-demo.mp4"), 5 * MB)
    blob(os.path.join(C, "part-01.mp4"), 3 * MB)
    open_(os.path.join(C, "chapters.txt"), "00:00 Intro")

    # --- Media, duplicates, archives ---------------------------------------------------------------
    voice = os.urandom(3 * MB)
    open_b(os.path.join(H, "Downloads", "interview-part1.mp3"), voice)
    open_b(os.path.join(H, "Desktop", "interview-part1 copy.mp3"), voice)
    open_b(os.path.join(H, "Documents", "same-size-different.mp3"), os.urandom(3 * MB))
    blob(os.path.join(H, "Downloads", "recording.wav"), 4 * MB)
    blob(os.path.join(H, "Downloads", "small.mp3"), 200 * 1000)  # below media threshold
    blob(os.path.join(H, "Downloads", "design-assets.zip"), 4 * MB)
    blob(os.path.join(H, "Downloads", "Ollama-darwin.dmg"), 4 * MB)

    # --- Repeated downloads and copies -----------------------------------------------------------
    K = os.path.join(H, "Documents", "packs")
    pack = os.urandom(1200 * 1000)
    open_b(os.path.join(K, "starter-pack.zip"), pack)
    open_b(os.path.join(K, "starter-pack (1).zip"), pack)                  # same download again
    open_b(os.path.join(K, "starter-pack (2).zip"), os.urandom(1200 * 1000))  # a newer version
    for name, b in (("starter-pack", "x"), ("starter-pack 2", "x"), ("starter-pack 3", "y")):
        open_(os.path.join(K, name, "README.md"), "# pack")
        open_(os.path.join(K, name, "scripts", "run.sh"), b)
    open_(os.path.join(K, "notes.txt"), "abc")                             # tiny files count too
    open_(os.path.join(K, "notes copy.txt"), "abc")
    open_(os.path.join(K, "invoice (1).pdf"), "INV")                       # original is gone
    open_(os.path.join(K, "invoice (2).pdf"), "INV")
    open_(os.path.join(K, "Chapter 1.pdf"), "one")                         # ordinary names
    open_(os.path.join(K, "Chapter 2.pdf"), "two")
    open_(os.path.join(K, "report.pdf"), "r")
    open_(os.path.join(K, "report 2026.pdf"), "r26")
    open_(os.path.join(K, "photo-2.jpg"), "p")

    # --- Identical files of other kinds, a near-twin and a hard link ---------------------------
    P = os.path.join(H, "Documents", "papers")
    spec = os.urandom(1500 * 1000)
    open_b(os.path.join(P, "spec.pdf"), spec)
    open_b(os.path.join(H, "Desktop", "spec-backup.pdf"), spec)
    os.link(os.path.join(P, "spec.pdf"), os.path.join(P, "spec-hardlink.pdf"))  # same file, not a copy
    twin = bytearray(os.urandom(2 * MB))
    open_b(os.path.join(P, "data-a.bin"), bytes(twin))
    twin[MB // 2] ^= 1        # differs at one byte the start/middle/end samples don't cover
    open_b(os.path.join(P, "data-b.bin"), bytes(twin))

    # --- Image batch -----------------------------------------------------------------------------------
    for k in range(25):
        blob(os.path.join(H, "Desktop", "thumbnails", f"thumb_{k:02d}.png"), 100 * 1000)
    open_(os.path.join(H, "Desktop", "thumbnails", "keep-me.txt"), "not an image")

    # --- Loose models ---------------------------------------------------------------------------------
    V = os.path.join(H, "Downloads", "voices")
    blob(os.path.join(V, "en_US-ryan-medium.onnx"), 2 * MB)
    open_(os.path.join(V, "en_US-ryan-medium.onnx.json"), "{}")
    blob(os.path.join(H, "Downloads", "ggml-base.en.bin"), 2 * MB)
    M = os.path.join(H, "Documents", "mlx_model")
    open_(os.path.join(M, "config.json"), "{}")
    blob(os.path.join(M, "model.safetensors"), 3 * MB)

    # --- Things that must be ignored ------------------------------------------------------------------
    blob(os.path.join(H, "Downloads", "Some.app", "Contents", "Resources", "movie.mp4"), 3 * MB)
    outside = os.path.join(os.path.dirname(H), "outside-home-big.mp4")
    blob(outside, 3 * MB)
    os.symlink(outside, os.path.join(H, "Downloads", "link-to-outside.mp4"))
    blob(os.path.join(H, "Downloads", ".git", "objects", "pack.mp4"), 3 * MB)

    # --- Same model in two apps: LM Studio holds the very file Ollama has as a layer -----
    lm = os.path.join(H, ".lmstudio", "models", "lmstudio-community", "Llama-3.2-3B-Instruct-GGUF")
    shutil.copy(os.path.join(om, "blobs", l1.replace(":", "-")),
                os.path.join(_mk(lm), "Llama-3.2-3B-Instruct-Q4_K_M.gguf"))
    blob(os.path.join(H, ".cache", "huggingface", "hub", "models--mlx-community--Qwen3-8B-4bit",
                      "blobs", "3333"), 2 * MB)

    # --- Language versions ---------------------------------------------------------------
    blob(os.path.join(H, ".pyenv", "versions", "3.10.14", "bin", "python"), 2 * MB)
    blob(os.path.join(H, ".pyenv", "versions", "3.12.4", "bin", "python"), 2 * MB)
    blob(os.path.join(H, ".local", "share", "uv", "python", "cpython-3.13.1-macos-aarch64-none", "bin", "python"), 2 * MB)
    blob(os.path.join(H, ".nvm", "versions", "node", "v18.20.4", "bin", "node"), 2 * MB)
    blob(os.path.join(H, ".nvm", "versions", "node", "v20.17.0", "bin", "node"), 2 * MB)
    blob(os.path.join(H, ".nvm", "versions", "node", "v22.9.0", "bin", "node"), 2 * MB)
    blob(os.path.join(H, "miniforge3", "bin", "conda"), 100 * 1000)
    blob(os.path.join(H, "miniforge3", "envs", "whisper", "lib", "x"), 2 * MB)
    blob(os.path.join(H, "miniforge3", "pkgs", "y"), 2 * MB)
    blob(os.path.join(H, ".rustup", "toolchains", "stable-aarch64-apple-darwin", "lib", "z"), 2 * MB)
    blob(os.path.join(H, ".m2", "repository", "org", "a.jar"), 2 * MB)

    # --- Editors and app caches ------------------------------------------------------------
    blob(os.path.join(H, "Library", "Application Support", "Code", "User", "workspaceStorage", "abc", "state.vscdb"), 2 * MB)
    blob(os.path.join(H, "Library", "Application Support", "Cursor", "CachedData", "x"), 2 * MB)
    blob(os.path.join(H, ".vscode", "extensions", "ms-python.python-2026.1", "x"), 2 * MB)
    blob(os.path.join(H, "Library", "Caches", "com.example.videoapp", "c"), 3 * MB)
    blob(os.path.join(H, "Library", "Logs", "app.log"), 2 * MB)

    # --- Report-only things ----------------------------------------------------------------
    blob(os.path.join(H, ".Trash", "old-render.mp4"), 2 * MB)
    blob(os.path.join(H, "Library", "Application Support", "MobileSync", "Backup", "00008110-ABC", "Manifest.db"), 2 * MB)
    blob(os.path.join(H, "Library", "Developer", "CoreSimulator", "Devices", "A1B2", "data", "x"), 2 * MB)
    blob(os.path.join(H, "Documents", "GitHub", "webapp", ".git", "objects", "pack", "p.pack"), 6 * MB)
    blob(os.path.join(H, ".weirdtool", "data.bin"), 6 * MB)
    blob(os.path.join(H, ".colima", "_lima", "disk"), 2 * MB)

    # --- A project untouched for a year (still has its packages) --------------------------
    old = os.path.join(H, "Documents", "GitHub", "rusty")
    t = 1.6e9  # Sep 2020
    for d, dirs, files in os.walk(old):
        for f in files:
            os.utime(os.path.join(d, f), (t, t))

    # --- Large single images (not a batch) and a video in Movies ----------------------------
    blob(os.path.join(H, "Pictures", "poster.jpg"), 2 * MB)
    blob(os.path.join(H, "Movies", "screen-recording.mov"), 3 * MB)


def build_sysroot(S):
    """Other installs outside home, for the duplicate-tools insight."""
    for p in ("opt/homebrew/Cellar/python@3.12/3.12.7", "opt/homebrew/Cellar/node/23.1.0",
              "Library/Frameworks/Python.framework/Versions/3.11", "Applications/Docker.app",
              "Applications/OrbStack.app"):
        os.makedirs(os.path.join(S, p), exist_ok=True)


def _mk(d):
    os.makedirs(d, exist_ok=True)
    return d


def open_(p, text):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as f:
        f.write(text)


def open_b(p, data):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:
        f.write(data)


if __name__ == "__main__":
    build(sys.argv[1])
    print("fake home built at", sys.argv[1])
