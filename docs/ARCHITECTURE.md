# SafeLoad Architecture, Journeys And Runbooks

Offline Windows desktop keyword scanner. Python 3.10+, Tkinter, one process, no network calls in the app.

## Components And Dependencies

| File | Role | Depends on | Covering tests |
|---|---|---|---|
| `app.py` | Window, four tabs, settings, report export, worker thread and event queue | `scanner.py`, Tkinter | `tests/test_app.py` |
| `scanner.py` | Text, Office and PDF inspection, MakeItSafe rewrite, reports, Windows stream and link checks | `legacy.py`, `lxml`, `PyMuPDF` (loaded on first PDF) | `tests/test_scanner.py` |
| `office_values.py` | Generated list of Office schema words that MakeItSafe must not reverse (source and checksums in its header) | none | `tests/test_fixes.py` |
| `scripts/office_values.py` | Regenerates `office_values.py` from the ECMA-376 XML schemas, which are downloaded separately and not stored here | `lxml` | none |
| `legacy.py` | Old binary `.doc`, `.xls`, `.ppt` text and same-size edits | `olefile` | `tests/test_scanner.py` (`OldOfficeTests`) |
| `install.ps1` | Download or offline install with checksum, versioned folders, shortcuts | Windows PowerShell 5.1 | `scripts/test_installer.ps1` |
| `accessibility.py` | Screen reader names, roles and values (Windows annotations) | Windows `oleacc` through `ctypes` | `tests/test_fixes.py` (`ScreenReaderTests`) |
| `scripts/run_tests.py` | Static check, pinned test names, smoke, changed, full and release runs | `tests/expected_tests.txt` | none |
| `scripts/package_release.py` | ZIP, SHA-256, matching source and licences | PyInstaller output in `dist/` | none |

A change to `scanner.Keywords` or `scanner.Plan` reaches both the folder actions and the RawTextScan tab. A change to `scanner.write_atomic` reaches every MakeItSafe format.

## Critical Journeys

| ID | Journey | Visible completion |
|---|---|---|
| J1 | Scan a folder | Status line and sorted file list; files are not changed |
| J2 | Scan a single file | Button reads `Scan File`; one result with details |
| J3 | MakeItSafe a folder or file | Confirmation first; `MakeItSafe Complete` or review message |
| J4 | Paste text, scan it, make it safe, undo | Highlighted matches; `Ctrl+Z` restores the text |
| J5 | Save a JSON report | Refused inside the scanned folder; cancelled dialog writes nothing |
| J6 | Reopen the app | Keywords and options are restored; unreadable settings are reported |

## Data Inventory

| Data | Location | Owner and retention | Write method | Schema version |
|---|---|---|---|---|
| Keywords and case options | `%LOCALAPPDATA%\SafeLoad\settings.json` | Windows user; kept across updates and uninstall | Temporary file, then replace | none; unknown keys are ignored |
| Files changed by MakeItSafe | Folder chosen by the user | User | Temporary file in the same folder, then replace | not applicable |
| Exported reports | Path chosen by the user, outside the scanned folder | User | Direct write | none |
| Installed versions | `%LOCALAPPDATA%\Programs\SafeLoad\versions` | Windows user; older versions are kept | New directory per install | release version |

There are no accounts, caches, attachments or synchronisation.

## Restore And Rollback

- MakeItSafe keeps no backup. Removed lines cannot be restored. Restore affected files from the user's own copies.
- A rewrite also drops NTFS alternate data streams, including the downloaded-file mark (`Zone.Identifier`).
- A process killed during a rewrite leaves the original file and may leave a `.safeload-*` temporary file in the folder. Delete it after checking the original.
- To roll back the app, start the previous version from the versions folder. Settings are readable in both directions.

## Build, Release And Delivery Mapping

1. Run `python -m unittest discover -s tests -v` and `scripts/test_installer.ps1`.
2. Run the **Build Windows Release** workflow (`.github/workflows/release.yml`) with a new `MAJOR.MINOR.PATCH` version. It tests, builds with PyInstaller, packages and publishes.
3. Local builds use `Build Windows App.cmd`. It passes a fixed `--version`, so check that value first.
4. Native output is `dist/SafeLoad/` and `dist/SafeLoad-Windows-x64.zip` with its `.sha256` file. The installer depends on these asset names. `scripts/package_release.py` copies the ZIP and its checksum to `out/desktop/<version>/`.

The executable is unsigned. Application Control policies can block it; request an allow rule or a signed build and do not bypass the policy.

## Related Documents

[README](../README.md), [installation and troubleshooting](../INSTALL.md), [project structure](PROJECT_STRUCTURE.md), [pending human actions](../status/action.md), [test evidence](../test/evidence/).
