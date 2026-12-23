# Changelog

## 1.8.0

- File checks are kept between launches in `~/.config/unstuffy/file-checks.json` (readable
  only by you). A scan reuses one only while the file's path, size, change times and inode all
  match, so unchanged files aren't read again. On the sample data used for testing, a second
  full scan read 0 MB instead of 690 MB and used 0.02 s of CPU instead of 1.0 s.
- A copy found through a saved check is read again before it goes into a preview.
- **More → Forget file checks**, `unstuffy forget-checks`, `--no-file-checks` and
  `"keep_file_checks": false`.
- Scans run at low priority (macOS background mode), so the Mac stays usable.
  `"low_priority": false` in the settings file turns this off.
- On battery, pressing Full asks whether a quick scan would do. The command line prints a note.
- Each scan says how much file content it read and how much it skipped, and the command line
  shows the time and CPU time it took.
- Less work while idle: the page checks the tool is running every 30 seconds instead of 10, and
  only while it's in view; progress checks during a scan are lighter and less frequent; the
  local server wakes less often.

## 1.7.1

- Sample names in the tests, docs and pictures replaced with invented ones.
- Tick boxes in the pictures are drawn as they look on the page.

## 1.7.0

First public release.

- Home page with four workspaces (Developer, Creator, AI, General), each with a Quick and a Full
  scan. Nothing is scanned until you pick one.
- Discover is read-only. Analyse, Merge, Archive, Remove and Protect each show a preview and run
  only when you confirm. History and undo for every change.
- Duplicates: byte-for-byte identical files and repeated downloads such as `pack (1).zip`. The
  suggested copy to keep is the oldest one outside Downloads and Desktop. Copies inside another
  app's or project's folder are never suggested, and the preview warns before removing one.
  Every row has **Keep this one**.
- One duplicate count everywhere (Overview, Insights, Best to free first and the command line),
  always shown as "up to".
- The Downloads insight suggests only installers, never the whole folder.
- Hugging Face model folders with only settings files are marked as partial downloads.
- Dates on folders say when most of their space last changed as well as the newest file.
- A stopped-tool screen that reconnects by itself, messages inside the page, and a local log.
- Command line with the same scan, plans, apply, history and undo.
- Merge (APFS clones) is experimental and stays locked until its built-in check passes on your
  Mac.
