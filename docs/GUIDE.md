# Unstuffy guide

The details behind the [README](../README.md): what each scan looks at, how duplicates and
Merge work, every command, where Unstuffy keeps its files, and how to extend it.

- [What it looks for](#what-it-looks-for)
- [Duplicates](#duplicates)
- [Merge](#merge)
- [How removal works](#how-removal-works)
- [History and undo](#history-and-undo)
- [Command line](#command-line)
- [Insights](#insights)
- [Scan history](#scan-history)
- [Light on your Mac](#light-on-your-mac)
- [Settings file](#settings-file)
- [Community scanners](#community-scanners)
- [If the page stops working](#if-the-page-stops-working)
- [Tests](#tests)

## What it looks for

A quick scan of everything covers the first nine groups. A full scan adds the rest.

| Group | Where |
|---|---|
| Ollama models | `~/.ollama/models` (or `OLLAMA_MODELS`), one row per model with the space it would really free, plus unused files from unfinished downloads |
| Hugging Face / MLX models | `~/.cache/huggingface/hub` (or `HF_HUB_CACHE` / `HF_HOME`), one row per model, dataset or space; MLX models are marked, and a model folder with only settings files is marked as a partial download. Also the datasets and xet download caches |
| LM Studio models | `~/.lmstudio/models` and the older `~/.cache/lm-studio/models` |
| Other AI models & caches | `~/.cache/whisper`, `~/.cache/torch`, `~/Library/Caches/llama.cpp`, GPT4All models; with a full scan also loose `.gguf`, `.safetensors`, `.onnx` (Piper voices are marked), `ggml-*.bin`, `.pt`, `.pth`, `.ckpt` files and model folders anywhere in your home folder |
| Docker & containers | Docker Desktop's and OrbStack's disk images, Colima and Podman machines (shown for information) and, if Docker is running, each image (removed with `docker rmi`) |
| Package caches | pip, uv, npm, Yarn, pnpm, Bun, nvm downloads, node-gyp, Cargo, Homebrew, Go, Gradle, Maven, CocoaPods, Playwright and Puppeteer browsers, conda packages |
| Language versions | uv and pyenv Pythons, conda environments, nvm Node versions, rustup toolchains |
| Xcode & simulators | DerivedData, Archives, iOS/watchOS/tvOS DeviceSupport, simulator caches; simulator devices shown for information |
| Editors & app caches | VS Code and Cursor workspace storage, cached data and extension downloads, extensions folders, every app cache in `~/Library/Caches` over 100 MB, app logs |
| Project leftovers | `node_modules`, Python virtual environments (any folder with `pyvenv.cfg`), Rust `target/`, `build/` and `dist/` next to a project file, `.next`, `.turbo`, `.parcel-cache`, `.svelte-kit`, test and linter caches |
| Rendered output folders | folders named `out`, `output`, `renders`, `exports`, `final` and similar that hold 100 MB or more of video, audio or images |
| Videos | `.mp4 .mov .m4v .mkv .webm .avi` and more, 10 MB and up |
| Audio | `.mp3 .wav .m4a .aac .flac .aiff .ogg .opus`, 1 MB and up (narration and voice files included) |
| Images | 5 or more images of one type in one folder adding up to 10 MB, or single images of 5 MB and up |
| Archives & installers | `.zip .tar .gz .7z .rar .dmg .pkg .iso` and more, 50 MB and up |
| Duplicates | identical files of 1 MB and up anywhere in the folders scanned, and repeated downloads and copies of any size, such as `starter-pack.zip`, `starter-pack (1).zip`, `starter-pack (2).zip`. See [Duplicates](#duplicates) |
| Report only | the Trash, iPhone and iPad backups, Time Machine local snapshots, Homebrew's old versions, `.git` folders over 500 MB and other hidden folders over 500 MB. Shown with how to free them; the tool never removes these |

A full scan walks every folder in your home folder except `~/Library` (only the known caches
above are read there) and hidden folders (only the known ones above).

It never looks inside app bundles, Photos or Music libraries, Final Cut or Logic projects, and
it doesn't follow symbolic links.

## Duplicates

The **Duplicates** group on the Items tab holds two kinds of set, and each set says why its
files were matched:

- **Same contents:** files found by comparing them byte for byte, wherever they are (a
  backup on the Desktop of a file in Documents, for example).
- **Same name with (1), copy or a number added:** a file or folder downloaded or copied more
  than once into the same folder, such as `starter-pack.zip`, `starter-pack (1).zip` and
  `starter-pack (2).zip`. These are compared too and marked **all identical**, or **contents
  differ** / **some copies differ** in orange, because a later download may be a newer version.

A full scan of everything finds both. **Duplicates only** on Home finds only these, without a full
scan first; Quick looks in the usual folders, Full in your whole home folder. After a quick scan
of everything, duplicates are marked **not checked**, with a **Scan for duplicates** button.

![Duplicate sets with keep-one buttons](duplicates.png)

Nothing is ticked for you. Each set has **Keep newest, select the rest** and **Keep original,
select the rest** (**Keep oldest** or **Keep the suggested copy** for same-contents sets, **Keep
first copy** when the original is gone), and every row has **Keep this one**.

Which copy is suggested to keep: the oldest copy outside Downloads and Desktop, because an app
or a project is more likely to use that one. Extra copies in Downloads, on the Desktop or in the
same folder as that copy are the ones suggested for removal. A copy inside another app or project
folder (an editor's job folder, a project's footage) is marked **inside an app or project
folder**, is never selected for you, and gets its own warning in the preview: an app may expect
the file there. **Merge** is the safe way to reclaim that space, because it keeps every path
working. **Select extra copies in identical sets** at the top of the group does the same for
every set that is all identical, and leaves those copies for you to decide. A file that is also listed under Archives or Videos is
counted once in the totals and removed once.

The **Duplicates** figure on the Overview (shown as "up to") counts both kinds of identical copy: model files kept
in more than one app (found by every scan of the AI workspace) and other identical files (found
by a full scan or a duplicates scan). When other files weren't compared, the card says so rather
than showing 0. The headline, the workspace cards, the **Found** card and `unstuffy scan` all
count each file once, so they show the same total; the per-list sizes can add up to more,
because a file can appear in two lists.

How names are matched:

| Ending | Example | Grouped |
|---|---|---|
| ` (1)`, ` (2)`, `(3)` | `pack (1).zip` (Chrome, Firefox) | always, even when the unnumbered `pack.zip` is gone |
| ` copy`, ` copy 2` | `notes copy.txt` (Finder) | always |
| ` 2` to ` 50` | `pack 2` (Finder, unzipping twice) | only when `pack` is in the same folder |
| `-1` to `-20` | `pack-1.zip` | only when `pack.zip` is in the same folder |

The last two rules keep ordinary names apart: `Chapter 1.pdf` and `Chapter 2.pdf`, or
`report 2026.pdf` next to `report.pdf`, are not grouped. Files are only grouped with files of
the same extension (`.tar.gz` counts as one), and folders with folders.

How contents are compared, so most files are read only a little:

1. Files of different sizes can't be identical, so only files that share a size are looked at.
2. Three 64 KB samples (start, middle, end) rule out most of those.
3. Only files whose samples match are read in full. Files are never called identical from
   samples alone, however large they are.

Hard links (two names for one file) are counted once. File checks are saved between launches,
so scanning again reads only files that changed (see [Light on your Mac](#light-on-your-mac)). Folders over 1 GB
that match on every file name, size and sample are marked **same file names and sizes, too big
to compare every byte**.

On a 9 GB sample folder (2,063 files of 1 MB or more), comparing the same files took 8.7 s and
read 5.5 GB with the 1.2.0 method, and 4.5 s and 3.0 GB with the method used since 1.3.0; a
second scan read nothing.
Those figures come from sample data on a Linux test machine with the files already cached,
not from a Mac, so your times will differ.

## Merge

Merge is for the same file kept twice, most often the same model downloaded by two apps (for
example one GGUF in Ollama and LM Studio). After a merge both apps still find their own file at
its own place; APFS stores the data once. If either copy is changed later, only the changed
part takes new space, and the other copy is untouched.

How it works, for each extra copy:

1. Discover groups files by size, then three 64 KB samples, then the full contents.
2. The preview lists only files whose full contents match.
3. Just before the change, both files are read again in full, and their size, date and inode
   must match the preview.
4. Unstuffy clones the kept file to a hidden name beside the copy, gives the clone the copy's
   permissions, extended attributes and dates, checks its contents, then renames it over the
   copy in one step. A failure before that last step leaves the copy as it was.

It uses macOS's `clonefile` directly rather than `cp -c`, because `cp -c` quietly makes a full
copy when it can't clone. Merge is not offered for: files on different disks (clones work
within one APFS disk), files that are already hard links, links, protected or unknown-use
files, files owned by another user, and while Ollama or LM Studio is running.

**Merge is experimental and locked until the Merge check passes on your Mac.** It has been
tested on Linux test machines with a stand-in for cloning, not yet on a real Mac. **More → Check Merge on this
Mac** (or `unstuffy merge-check`) makes two identical 32 MB test files in a temporary folder in
`~/.config/unstuffy`, merges them, checks contents, permissions, dates, free space and that an
edit to one copy doesn't reach the other, undoes it, checks again and deletes the folder. It
runs again after Unstuffy or macOS is updated.

Savings are shown as "up to": macOS can't reliably tell whether two files already share space,
so less may be freed. Local Time Machine snapshots can hold on to freed space until they expire.

Before relying on Merge for models, try it once with one model you can download again:

1. Quit Ollama and LM Studio.
2. `python3 unstuffy.py scan -w ai`, then `unstuffy merge m1` and `unstuffy apply p…`.
3. Open the model in both apps and send it one prompt.
4. If anything looks wrong, `unstuffy undo a…` makes the files separate again.

## How removal works

- **Remove** moves to the Trash by default. Unstuffy uses macOS's own `trash` command where it
  exists (macOS 15 and later), then Finder (so **Put Back** works), then a plain move into
  `~/.Trash`. If none of these works, the item stays where it is. It never falls back to
  deleting. Space is freed when you empty the Trash.
- **Delete permanently** is a separate tick box in the preview, with its own warning.
- **Ollama models** are removed with `ollama rm`, so Ollama's own list stays correct. Layers
  shared with other models are kept. If the Ollama app isn't installed, the model's files go to
  the Trash instead (quit Ollama first in that case).
- **Docker images** are removed with `docker rmi`. They're listed only while Docker Desktop is
  running. Docker Desktop's disk file (`Docker.raw`) is shown for information only. In Terminal,
  with Docker running: `docker system df -v` shows what uses the space, `docker rmi IMAGE_ID`
  removes one image, and `docker image prune -a` or `docker system prune -a` remove everything
  unused (these can't be undone).
- If you select a folder and something inside it, the inside item goes with the folder.

## History and undo

Every Merge, Archive, Remove and Protect is added to `~/.config/unstuffy/actions.json` with
what was done and what's needed to undo it. **More → History and undo** lists them with
**Undo** where it's possible:

- **Remove to the Trash:** puts each item back at its old place while it's still in the Trash
  (found by its file identity, so a renamed copy in the Trash is still found).
- **Archive:** moves each item back while the archive folder is reachable.
- **Merge:** turns each clone back into a separate copy.
- **Protect:** unprotects.
- Ollama and Docker removals and permanent deletes can't be undone.

Undo never overwrites: if something is already back at the old place, that item is skipped.
Every change is also logged in `~/unstuffy-log.csv`.

## Command line

The command line follows the same five steps, with the same scan and numbers as the
dashboard. A command that would change files only writes a plan; `unstuffy apply` runs a plan
after you type `yes`.

| Step | Command |
|---|---|
| Open the dashboard | `unstuffy` · `unstuffy open -w ai` · `--read-only` (nothing can change) |
| Discover | `unstuffy scan` · `scan -w creator --full` · `scan --dups` · `scan --area audio` · add `--json` |
| Analyse | `unstuffy analyse 12` |
| Protect | `unstuffy protect 12` · `unstuffy protect ~/Projects/client` · `unstuffy protect --list` · `unstuffy unprotect …` |
| Plan and preview | `unstuffy remove 12 15` · `unstuffy remove 12 --permanent` · `unstuffy archive 12 --to /Volumes/T7/Archive` · `unstuffy merge m1` (or `d3` for a duplicate set) |
| Confirm | `unstuffy apply p4` (add `--i-know-these` for unknown-use items) |
| History and undo | `unstuffy history` · `unstuffy undo a7` |
| Merge check | `unstuffy merge-check` |
| Saved file checks | `unstuffy forget-checks` · add `--no-file-checks` to any command to not use or keep them |

Numbers come from the last `unstuffy scan` (kept in `~/.config/unstuffy/last-scan.json`).
`d3` is duplicate set 3 and `m1` is identical model files set 1. A plan runs once and
expires after 6 hours. `python3 unstuffy.py --list` and `--csv FILE` still work.

[cli-example.txt](cli-example.txt) shows a whole session on sample data.

## Insights

Worked out from your scan, not generic tips. What it can tell you:

- **The same model in more than one app:** for example Qwen 3 30B in both Ollama and MLX, with
  what keeping one copy would free. Names are matched by model family and size.
- **The same model file stored twice:** a GGUF file in LM Studio or your folders that is
  byte-for-byte the size of a layer Ollama holds.
- **Duplicate tools:** how many Python installs you have and from which tools (uv, pyenv,
  conda, Homebrew, python.org), Node versions (nvm, Homebrew, Volta), container tools
  (Docker Desktop, OrbStack, Colima, Podman) and model apps.
- **Projects you haven't touched in 6+ months** that still keep `node_modules`, `.venv` or
  build output, with when you last changed each project.
- **Caches that grow back,** with each tool's own clean command (`uv cache clean`,
  `pip cache purge`, `npm cache clean --force`, `brew cleanup`, `conda clean --all`, …).
- **Repeated downloads and copies:** the biggest sets, which ones differ, and **Select these**
  for the extra copies in sets that are all identical. When a scan didn't compare files, a card
  says so, with **Scan for duplicates**.
- **Media spread over many folders,** and space only you or macOS can free (Trash, device
  backups, `.git` history).
- **What Downloads is holding.** Only installers (`.dmg`, `.pkg`, `.iso`, `.xip`) are offered
  for selection; the rest of Downloads may be files you want, so it's never suggested as a whole.
- **Identical files,** with what keeping one of each could free (up to), and which copies sit
  inside app or project folders and so aren't selected.
- **A folder layout** for code, media and models, with the settings that point Hugging Face,
  MLX, Ollama and LM Studio at one shared models folder.

### A layout that keeps this from piling up again

```
~/Developer/<project>/        code; node_modules, .venv and build output stay inside the project
~/Media/<project>/video/      finished outputs, one place per project
~/Media/<project>/audio/
~/Media/<project>/images/
~/Models/huggingface/         HF_HOME=~/Models/huggingface   (Hugging Face and MLX)
~/Models/ollama/              OLLAMA_MODELS=~/Models/ollama  (Mac app: launchctl setenv, then restart Ollama)
~/Models/lmstudio/            LM Studio: My Models > change the models folder
~/Downloads/                  an inbox: move what you keep, clear the rest weekly
~/Archive/<year>/             finished projects you keep but don't need every day
```

Move existing model folders into the new place before you change the settings, or the apps
will download them again.

## Scan history

After each finished scan of everything or of duplicates (not one-area scans, and not a scan you
stopped), the tool adds one line to `~/.config/unstuffy/history.json`: the time, the kind of
scan, the total found, the totals by kind and the space not changed in 6 months. When you remove or merge
items, it adds the space freed. No file names,
folders or model names are kept, and the file stays on your Mac. It keeps the last 200 lines.

- **More → Clear scan history** deletes the file.
- `--no-history`, or `"keep_history": false` in the settings file, switches it off.

## Light on your Mac

Unstuffy does work only when you start a scan or an action. While it waits, the page checks that
the tool is still running every 30 seconds, and only while the page is in view.

**Low priority.** Scans run in macOS's background mode, the one Time Machine and Spotlight use:
lower CPU priority and throttled disk reads while you're using the Mac. A scan can take a little
longer while you're busy with other things. `"low_priority": false` in the settings file turns
this off.

**Saved file checks.** To find duplicates, Unstuffy compares sizes first, then three small
samples of each file, and reads a whole file only when those match. Those checks are now saved in
`~/.config/unstuffy/file-checks.json` (readable only by you: paths, sizes, dates and a
fingerprint of the contents, never the contents). The next scan reuses a check only while the
file's path, size, modification time, change time and inode all match. macOS updates the change
time whenever a file's contents change, and no app can set it back, so an edited file is always
read again. A copy found through a saved check is read again, with another copy from its set,
before it goes into a preview. At most 50,000 checks are kept, the most recently used first.
**More → Forget file checks**, `unstuffy forget-checks`, `--no-file-checks` or
`"keep_file_checks": false` turn this off or clear it.

**On battery.** When the Mac runs on battery, pressing **Full** asks whether a quick scan would
do. The command line prints a note and carries on. Unstuffy asks macOS (`pmset -g batt`) at most
once a minute.

### What was measured

A full scan of all four workspaces, on a sample home folder of 2.9 GB with invented files
(footage, exports, three copies of one video, a model kept twice, `node_modules`, caches and
repeated downloads), on a Linux test machine. The file cache was emptied before each run, so each
run read from the disk. Each run is a new launch.

| | 1.7.1, first launch | 1.7.1, second launch | 1.8.0, first launch | 1.8.0, second launch |
|---|---|---|---|---|
| Time | 1.08 s | 1.06 s | 1.04 s | 0.02 s |
| CPU time | 1.01 s | 1.00 s | 0.98 s | 0.02 s |
| File contents read | 690 MB | 690 MB | 690 MB | 0 MB |
| Read from disk | 694 MB | 694 MB | 694 MB | 2 MB |

A duplicates-only scan of the same folder gave the same pattern: 690 MB read on every 1.7.1
launch, 690 MB on the first 1.8.0 launch and 0 MB on the second. Both versions found the same
duplicate sets. Times on a Mac with real folders will differ, and a large media library will
take far longer than this sample.

Not measured: energy use, any Mac, Apple's background mode (Linux used its own low priority
instead), and the battery question on a real battery.

### Measuring it on your Mac

Each scan in Terminal prints how long it took, its CPU time and how much it read:

```bash
python3 unstuffy.py scan -w creator --full     # run it twice and compare the "Took" lines
```

For energy, open **Activity Monitor → Energy** while a scan runs and watch **Energy Impact**
for `python3`, or for a figure in milliwatts:

```bash
sudo powermetrics --samplers tasks --show-process-energy -i 2000 -n 30 | grep -i python
```

Run the same scan once with `--no-file-checks` and once without, after a first scan has saved its
checks, to see the difference the saved checks make on your own folders.

## Settings file

Optional. Put it at `~/.config/unstuffy/config.json` or pass `--config FILE`.
`python3 unstuffy.py --print-config` prints an example:

```json
{
  "default_folders": true,
  "scan_folders": ["~/Movies/Exports", "/Volumes/MyExternalDrive/Projects"],
  "exclude": ["~/Documents/Keep", "~/Desktop/Finished videos"],
  "extra_caches": [
    {"name": "ComfyUI models", "path": "~/ComfyUI/models",
     "category": "Other AI models & caches", "note": "re-download from the model sites"}
  ],
  "min_size_mb": {"video": 10, "audio": 1, "image": 5, "image_batch": 10, "archive": 50,
                  "model": 20, "leftover": 5, "render": 100, "big_folder": 500,
                  "app_cache": 100, "dup": 1},
  "keep_history": true,
  "keep_file_checks": true,
  "low_priority": true,
  "archive_folder": "/Volumes/MyExternalDrive/Archive",
  "scanners": ["~/.config/unstuffy/scanners"]
}
```

- `min_size_mb.dup` is the smallest file compared for identical contents (1 MB by default).
  Repeated downloads are found at any size.

- `keep_history: false` stops the scan history (see [Scan history](#scan-history)).
- `keep_file_checks: false` stops saving file checks between launches (see
  [Light on your Mac](#light-on-your-mac)).
- `low_priority: false` runs scans at normal priority: faster while you use the Mac, but the
  Mac may feel slower during a big scan.
- `default_folders: false` makes a full scan walk only the folders you list.
- `exclude` folders are never listed and never removed.
- `extra_caches` adds your own folders as rows.
- `archive_folder` is where Archive moves items (set from the page the first time you archive).
- `scanners` lists folders of community scanners to load.

## Community scanners

A scanner is one small Python file that finds and describes things for one workspace; it never
changes files. Unstuffy measures what it returns, shows it, and owns every action, with the same
preview and confirm. Only files in folders you list under `"scanners"` in the settings file are
loaded, so only code you put there runs.

```python
NAME = "ComfyUI"
WORKSPACE = "ai"               # ai, creator, developer or general
CATEGORY = "ComfyUI models"    # the group its rows appear under

def scan(ctx):                 # ctx.home, ctx.H(...), ctx.listdirs(...), ctx.size_of(...)
    return [{"name": "ComfyUI checkpoints", "path": ctx.H("ComfyUI", "models", "checkpoints"),
             "use": "ComfyUI", "get_back": "Download again from the model sites"}]
```

Leave out `use` when you can't tell what uses a path: it's then shown as unknown use. The full
example is [examples/scanners/comfyui.py](../examples/scanners/comfyui.py). A broken scanner is
reported and skipped.

## If the page stops working

The page needs the Terminal window that runs Unstuffy. If that window is closed, Ctrl+C is
pressed or **More → Quit** is chosen, the page shows **Unstuffy isn't running** with the
command to start it again. Run it, and the open page reconnects by itself (it keeps the same
link for a week) and your last scan opens again from Home, so you don't have to scan again.
If your Mac sleeps, Unstuffy carries on when it wakes.

![The page when Unstuffy has stopped, with the command to start it again](lost.png)

Anything that goes wrong inside Unstuffy shows a message in the page and in Terminal, and the
details go to `~/.config/unstuffy/unstuffy.log` (at most 2 MB, kept only on your Mac). The
log can contain file paths, so look through it before sending it to anyone.

## Tests

```bash
python3 -m unittest discover -s tests -v   # scanner, workspaces, plans, Merge, undo, CLI, server
node tests/test_filters.mjs                  # the page's filter rules
node tests/test_analytics.mjs                # the Overview numbers and charts' data
npm install --no-save jsdom && node tests/ui_smoke.mjs   # the page end to end
```

All tests build a throwaway fake home folder and never touch your real files.
