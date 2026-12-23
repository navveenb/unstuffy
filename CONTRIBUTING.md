# Contributing

Thanks for helping. Issues and pull requests are welcome.

## Ground rules

- **Safety first.** Discovery is read-only. Every change goes through a plan (the preview) and
  runs only when the person confirms it, with each file checked again first. Trash stays the
  default. New actions need a test that proves they refuse protected folders and paths outside
  the user's home and added folders, and an undo where one is possible.
- **Similar is not the same.** Only byte-for-byte identical files are duplicates or can be
  merged. When an owner can't be told, mark it unknown use; never guess it's safe.
- **Standard library only** for `unstuffy.py`, so it keeps running with a plain `python3`.
  The page is plain HTML and JavaScript inside the same file.
- **Check paths against official docs.** When you add a new location (a tool's cache or model
  folder), link the doc that names it in your pull request. Don't guess paths.

## Renaming the tool

The name lives in `APP_NAME`, `APP_TAGLINE` and `APP_SLUG` near the top of `unstuffy.py`. The page, the
log file, the settings folder and the history file all take it from there. Also change the
title of `README.md`, the `name` and the command in `pyproject.toml`, and the file name
`unstuffy.py` if you want the command to match. The settings folder and history file follow
`APP_SLUG`: add the old slug to `OLD_SLUGS` so settings, history and the log are carried over.

## Writing a community scanner

The easiest way to add a location without touching `unstuffy.py`: a scanner file. See
[examples/scanners/comfyui.py](examples/scanners/comfyui.py) and "Community scanners" in
[docs/GUIDE.md](docs/GUIDE.md#community-scanners). A scanner returns paths and what it knows about them (`use`, `get_back`, `notes`); it
never changes files. Add a test with a small fake folder layout, like
`CommunityScannerTests` in `tests/test_workspaces.py`.

## Adding a location

1. Add it to the right `scan_*` method in `unstuffy.py` (most caches are one line in
   `scan_package_caches`).
2. Add a sample of it to `tests/make_fake_home.py` and assert it is found in
   `tests/test_unstuffy.py`.
3. Update the table in `docs/GUIDE.md` ("What it looks for").

## Running the tests

```bash
python3 -m unittest discover -s tests -v
node tests/test_filters.mjs
node tests/test_analytics.mjs
npm install --no-save jsdom && node tests/ui_smoke.mjs
```

Tests run on a fake home folder in a temporary directory. Never point tests at a real home.
