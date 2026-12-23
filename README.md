# Unstuffy

**Let your Mac breathe.** See what has piled up on your Mac from development, creative work and
AI tools, understand what each thing is, and clean it up safely.

![Unstuffy's Home page: four workspaces, each with a Quick and a Full scan](docs/home.png)

## The problem

A Mac that's used for building and making things fills up in ways the Storage panel doesn't
explain. Most of it isn't one big mistake. It's many tools each keeping their own copy, in their
own folder, with nothing telling you about it:

- **Development environments.** Every project brings its own `node_modules`, `.venv` or build
  folder, and they stay after the project goes quiet. Python arrives from uv, pyenv, conda and
  Homebrew at the same time, Node from nvm and Homebrew. Docker images, Xcode DeviceSupport files
  and simulators stay long after you stopped needing them.
- **Caches that grow back.** pip, uv, npm, Homebrew, Cargo, Gradle and others each keep a
  download cache, often several GB each, refilled every time you install something.
- **Creative work.** Raw footage, renders and exports of every version. The same final video in
  Downloads, on the Desktop and inside your editor's project folder. Audio takes, image batches
  and thumbnails.
- **AI tools.** Ollama, LM Studio and MLX or Hugging Face each download their own copy of the same
  model, sometimes in different formats, and half-finished downloads stay behind.
- **Everyday clutter.** Installers you already ran, the same file downloaded three times as
  `pack.zip`, `pack (1).zip` and `pack (2).zip`, old archives and backups.

Unstuffy brings all of it into one view, explains what each item is and what it would take to
get it back, and lets you decide what to do with it. Nothing changes until you pick an action,
see a preview and confirm.

## What it does

- **Four workspaces:** Developer, Creator, AI and General. Scan one, or all four together, with a
  **Quick** scan of the usual places or a **Full** scan of your whole home folder.
- **Discover, read-only:** size, type and age of everything it finds; exact duplicates; repeated
  downloads; the app or project each item belongs to, where that can be told; and what could be
  reclaimed. Anything it can't tie to an app or project is marked **unknown use** and never
  suggested.
- **Act with five actions:** **Analyse**, **Merge**, **Archive**, **Remove** and **Protect**.
  Every change shows a **preview** first and runs only when you **confirm**. Removal goes to the
  Trash by default, and changes can be **undone** where that's possible.
- **Insights from your own scan:** duplicate tools, projects that went quiet but still hold their
  packages, caches with each tool's own clean command, and a folder layout that keeps this from
  piling up again.
- **Light on your Mac:** scans run in the background at low priority, a second scan skips
  reading files that haven't changed since an earlier one, and on battery a full scan offers the
  quick one first. See [how light it is](docs/GUIDE.md#light-on-your-mac) for what was measured.
- **A local dashboard and a command line** that share one scan engine and show the same numbers.
- **One Python file, standard library only.** It runs only on your Mac: no account, no cloud, no
  background changes, nothing sent anywhere.

| All four workspaces | Scanning |
|---|---|
| ![Results of a full scan of all four workspaces](docs/overview.png) | ![A scan in progress, with Stop](docs/scanning.png) |

All pictures in this README use invented sample data.

## Install

You need a Mac with Python 3.9 or newer. macOS includes `python3` once the Xcode Command Line
Tools are installed; the first time you type `python3`, macOS offers to install them.

1. **Get the code.** Download the ZIP from this repository (**Code → Download ZIP**, or the
   Releases page) and unzip it, or clone it:

   ```bash
   git clone https://github.com/YOUR-ACCOUNT/unstuffy.git   # replace YOUR-ACCOUNT
   cd unstuffy
   ```

2. **Check Python.**

   ```bash
   python3 --version        # 3.9 or newer
   ```

3. **Run it.**

   ```bash
   python3 unstuffy.py
   ```

   Your browser opens Home on a private local page. Nothing is scanned until you pick a
   workspace and press **Quick** or **Full**. Keep the Terminal window open while you use the
   page.

4. **Allow folder access.** The first scan may make macOS ask whether Terminal can see your
   Desktop, Documents and Downloads folders. Allow it, or Unstuffy can't see what's there. A few
   places (device backups, other apps' containers) need Full Disk Access for Terminal in
   **System Settings → Privacy & Security**; without it, those rows are left out and the results
   say which folders were refused.

To stop, choose **More → Quit** on the page, or press `Ctrl+C` in Terminal.

If you'd like an `unstuffy` command, install it from the folder with `pip install --user .` (or
`pipx install .`). Everything in this README works the same with `python3 unstuffy.py`.

## Using it

### 1. Pick a workspace

| Workspace | What it covers | Quick | Full adds |
|---|---|---|---|
| **Developer** | Docker, package caches, Python, conda and Node versions and environments, Xcode, and project leftovers such as `node_modules`, `.venv` and build output | Docker, caches, language versions, Xcode | project leftovers in every folder |
| **Creator** | videos, audio and images, rendered and exported output folders, duplicates of media, and **versions to review** (names that differ only by words like final, v2 or export) | Downloads, Desktop, Documents, Movies, Music, Pictures | every folder in your home folder, and duplicates |
| **AI** | Ollama, Hugging Face and MLX, LM Studio, Whisper and other model caches, loose model files, the same model file kept by several apps, and the same model in another format | the model apps' folders | loose model files anywhere, and duplicates |
| **General** | app caches, installers and archives, repeated downloads, duplicates, the Trash, device backups and big hidden folders | caches, Trash, installers, your usual folders | every folder, big hidden folders and duplicates |

Home also has **All four workspaces in one scan**, **Duplicates only** (Quick or Full), and
**Scan one area…** for twelve single areas such as Docker, Python versions, Videos or Audio.

Scans run in the background at low priority, so the Mac stays usable while one runs; they can
take a little longer while you're busy with other things. When your Mac is on battery, pressing
**Full** asks whether a quick scan would do; you can still pick the full one.

### 2. See what's there

Each workspace opens on an overview in its own colour: one headline figure, what hasn't changed
in six months, what comes back by itself, duplicates, the best things to free first, and a few
charts that matter there. **Items** lists everything with filters (date range, size, name, file
type), and **Insights** gives advice worked out from your scan.

| Developer | Creator |
|---|---|
| ![Developer workspace: caches, environments, Xcode and project leftovers](docs/developer.png) | ![Creator workspace: footage, renders, versions to review and duplicate videos](docs/creator.png) |

| AI | General |
|---|---|
| ![AI workspace: models by app, the same model in two apps, variants](docs/ai.png) | ![General workspace: installers, archives and app caches](docs/general.png) |

| Duplicates | Insights |
|---|---|
| ![Duplicate sets with keep-one buttons and a copy inside an app folder marked](docs/duplicates.png) | ![Insights: models in two apps, Python installs, quiet projects, caches, duplicates](docs/insights.png) |

**Duplicates** holds two kinds of set: files that are byte-for-byte identical wherever they are,
and repeated downloads like `pack (1).zip`. Nothing is selected for you. Each set offers **Keep
newest** or **Keep original**, and every row has **Keep this one**. A copy inside another app's
or project's folder is never suggested, because that app may expect the file there.

### 3. Act, with a preview

Tick items and a bar appears with the actions that fit them.

| Action | What happens | Undo |
|---|---|---|
| **Analyse** | what the item is, which app or project uses it, related files, and what it costs to get back (downloaded again, rebuilt, or gone for good) | nothing changes |
| **Remove** | moves it to the Trash; Ollama models go through `ollama rm`, Docker images through `docker rmi`; permanent delete is a separate tick box in the preview | Trash: yes, until you empty it. Ollama, Docker and permanent delete: no |
| **Archive** | moves it to an archive folder you choose, such as an external drive, keeping its folder path | yes, while the archive folder is reachable |
| **Merge** | for byte-for-byte identical files on the same APFS disk: each extra copy becomes an APFS clone of one file, so every app keeps its own path and the disk stores it once | yes: the files become separate copies again |
| **Protect** | never suggested again, and Merge, Archive and Remove are off for it | yes: Unprotect |

| Preview before a change | Analyse |
|---|---|
| ![A remove preview: files, savings, undo, and a warning about a copy inside an app folder](docs/preview.png) | ![Analyse: what an item is, who uses it, what it costs to get back](docs/analyse.png) |

| Merge preview | History and undo |
|---|---|
| ![A merge preview, locked until the Merge check passes](docs/merge-preview.png) | ![History with Undo buttons](docs/history.png) |

The page follows your Mac's light or dark appearance.

![Home in dark mode](docs/home-dark.png)

## Command line

The same steps work in Terminal, with the same scan and numbers. A command that would change
files only writes a plan; `apply` runs it after you type `yes`.

```bash
python3 unstuffy.py scan -w developer          # Discover: developer, creator, ai or general
python3 unstuffy.py scan -w creator --full     # a full scan of one workspace
python3 unstuffy.py scan --dups                # duplicates only
python3 unstuffy.py analyse 12                 # what item 12 is and what it costs to get back
python3 unstuffy.py remove 12 15               # a plan: nothing changes yet
python3 unstuffy.py apply p4                   # confirm the plan
python3 unstuffy.py history                    # what was done
python3 unstuffy.py undo a7                    # undo it, where possible
python3 unstuffy.py forget-checks              # the next scan reads every file again
```

[docs/cli-example.txt](docs/cli-example.txt) shows a whole session on sample data, and the
[guide](docs/GUIDE.md#command-line) lists every command.

## Safety and undo

- **Discovery is read-only.** Nothing is moved, merged or removed unless you select items, see
  the preview and confirm. `--read-only` locks the page so nothing can change at all.
- **Nothing is selected for you.** Suggestions are buttons you press. Unknown-use items, protected
  items and copies inside other apps' or projects' folders are never suggested.
- **Similar is not the same.** Versions of a video and model variants are never treated as
  duplicates. Only byte-for-byte identical files are.
- **Each file is checked again** just before a change, and skipped if it changed since the
  preview. A copy found through a file check saved by an earlier launch is read again before it
  goes into a preview, so a saved check alone never decides a removal or a merge.
- **The Trash is the default.** Unstuffy uses macOS's own Trash so **Put Back** works. If it
  can't move something to the Trash, it leaves it where it is; it never falls back to deleting.
- **It refuses** to touch your home folder itself, top-level folders such as Documents or
  Library, anything outside your home folder and the folders you add, and anything in `~/Library`
  that isn't a known cache. Backups, the Trash and `.git` folders are shown for information only.
- **Every change is logged** with what's needed to undo it. **More → History and undo** lists them.
- Savings are shown as **"up to"**: copies on APFS can already share space, so less may be freed.

## Privacy

- Unstuffy runs entirely on your Mac. It makes no network requests, has no account and collects
  no usage data. The page loads nothing from the internet.
- The page answers only on `127.0.0.1`, needs the private link printed in Terminal, and turns
  away requests from other websites.
- What it keeps, all in your home folder: settings, the last scan, your protect list, action
  history, saved file checks and a log in `~/.config/unstuffy/`, and a removal log in
  `~/unstuffy-log.csv`. Scan history keeps only totals, never file names. **More → Clear scan
  history** deletes it, and `--no-history` turns it off.
- **Saved file checks** (`~/.config/unstuffy/file-checks.json`, readable only by you) hold the
  paths of files compared for duplicates, with their size, dates and a fingerprint of their
  contents, never the contents themselves. They let the next scan skip files that haven't
  changed. **More → Forget file checks** (or `unstuffy forget-checks`) deletes them, and
  `--no-file-checks` or `"keep_file_checks": false` in the settings file turns them off.
- The log (`~/.config/unstuffy/unstuffy.log`) can contain file paths. Look through it before
  you share it with anyone, for example in an issue.

## Known limits

- **Merge is experimental.** It stays locked until **More → Check Merge on this Mac** passes. It
  has been tested on Linux test machines with a stand-in for APFS cloning, not yet on a real Mac.
- **Automated tests run on Linux** with a fake home folder. Real macOS behaviour (the Trash and
  Put Back, folder permission prompts, Ollama and Docker commands) is used on macOS but isn't
  covered by those tests.
- **The screenshots** come from sample data and were rendered outside a browser, so small
  details can differ from what Safari or Chrome shows.
- **Dates are file dates.** Ollama, LM Studio and Hugging Face don't record when a model was last
  used, so "not changed in 6 months" means the files, not your use of them.
- **Docker images** are listed only while Docker Desktop is running. Docker's own disk file is
  shown for information; free it with Docker's own commands.
- **Partial model downloads** are recognised by a Hugging Face snapshot that holds only settings
  files. Other apps' partial downloads may show as normal models.
- **Energy use hasn't been measured.** Time, file reads and CPU time were measured on sample
  data on Linux; the [guide](docs/GUIDE.md#light-on-your-mac) shows the figures and how to
  measure energy on your own Mac. Background priority and the battery question use macOS
  features that the Linux tests can't run.
- Folders macOS refuses without Full Disk Access are left out; the results say which.

The [guide](docs/GUIDE.md) has the details: everything each scan looks at, how duplicates and
Merge work, the settings file and how to add your own scanner.

## Contributing

Issues and pull requests are welcome. Please read [CONTRIBUTING.md](CONTRIBUTING.md) first:
discovery stays read-only, every change goes through a preview, and only byte-for-byte identical
files count as duplicates. New locations can be added as a small
[community scanner](docs/GUIDE.md#community-scanners) without touching `unstuffy.py`.

To run the tests:

```bash
python3 -m unittest discover -s tests -v
node tests/test_filters.mjs
node tests/test_analytics.mjs
npm install --no-save jsdom && node tests/ui_smoke.mjs
```

All tests build a throwaway fake home folder and never touch your real files.

## License

MIT. See [LICENSE](LICENSE).
