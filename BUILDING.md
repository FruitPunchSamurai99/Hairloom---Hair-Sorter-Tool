# Building Hairloom from source

Hairloom is a 100% Python application (PySide6/Qt). The distributed
Windows build is produced with PyInstaller; **everything in the bundle
comes from this repository** — there is no other binary input, no
prebuilt blobs, and no code that is not committed here.

## What you get

```
dist/Hairloom/Hairloom.exe      ← launcher (PyInstaller bootloader)
dist/Hairloom/_internal/...      ← Python runtime, PySide6/Qt, gallery assets
Hairloom_v2.1.0.zip              ← ready-to-share zip of dist/Hairloom
```

## Prerequisites

- Windows 10/11, 64-bit
- Python 3.10 or newer, 64-bit, from https://www.python.org/downloads/
  — tick **"Add Python to PATH"** in the installer.
  (The PyInstaller spec supports 3.8–3.13; CI builds with 3.12.)

That is the only prerequisite. PySide6 and PyInstaller are installed
automatically by the build script if missing.

## One-command build (recommended)

Double-click **`build.bat`**, or run it from a terminal:

```bat
build.bat
```

The script, in order:

1. Finds a usable Python (`py` launcher, then `python` on PATH —
   the Microsoft Store stub is detected and rejected).
2. Installs missing dependencies (`pip install -r requirements.txt`,
   then PyInstaller) — always as `<python> -m ...`, so a missing
   `Scripts` folder on PATH can never break it.
3. Wipes stale `build/`/`dist/`, runs `pyinstaller Hairloom.spec --noconfirm`.
4. **Verifies the bundle**: `Hairloom.exe` exists, the Python DLL
   (`_internal/python3*.dll`) exists, `PySide6` exists, the app icon
   (`assets/hairloom.ico`), and the gallery files (`index.html`, `app.js`,
   `styles.css`) are bundled. A bundle that could not run fails the build loudly.
5. Zips `dist/Hairloom` into `Hairloom_v2.1.0.zip`.

## Manual build (equivalent)

```bat
python -m pip install -r requirements.txt
python -m pip install pyinstaller
python -m PyInstaller Hairloom.spec --noconfirm
```

## Running from source (no build)

```bat
python main.py        :: or double-click run.bat
```

## Continuous integration

`.github/workflows/build.yml` runs this same build on every push
(windows-latest, Python 3.12), prints the SHA-256 of the produced zip,
and attaches the bundle as a build artifact — so any commit's output
can be downloaded and compared with a distributed release.

## Notes on antivirus / scanners

- UPX compression is **disabled** in `Hairloom.spec` (`upx=False`):
  packed DLLs are a classic false-positive source and additionally
  caused load errors on some systems.
- The bundle is **not obfuscated** in any way; the `_internal` folder
  of the distributed build contains the ordinary `.pyc`-style payload
  PyInstaller produces from exactly this source tree.
- Like every PyInstaller onedir bundle, two separate builds are not
  bit-for-bit identical (embedded timestamps/build IDs differ), but
  the file set, versions and behaviour are reproducible from this repo.
- If local antivirus strips parts of `dist\` during a build, build.bat
  prints a verification failure instead of a false "success".

## Versioning

The version lives in `hair_sorter/config.py` (`APP_VERSION = '2.1.0'`),
and is repeated in `build.bat` (zip name), the patch notes and the
Nexus description. Bump all of them together for a release.
