# BG3 Save Pruner

Keep the newest saves for each character in **Baldur's Gate 3** and clear out the rest.

Quick saves and autosaves pile up fast (hundreds of folders, gigabytes of disk). This tool shows you every save, sorted by playtime, and deletes everything except the newest *N* manual, quick and auto saves **per character**. You see exactly what will go before anything is deleted.

![BG3 Save Pruner screenshot](docs/screenshot.png)

## Features

- Browser-based interface, no command line needed. It runs on your own computer only (`127.0.0.1`), nothing is uploaded.
- Reads **every profile** under `PlayerProfiles`, and groups saves per character (for example `draco`, `Leo`).
- Separate "keep" counts for **manual**, **quick** and **auto** saves. Example: keep 5 manual and 5 quick saves per character.
- Sortable table (click a column title): action, character, type, save name, **playtime**, save number, date, size. Filter by character, type or action, and search by name.
- Live preview: how many saves will be deleted and how much space it frees. Nothing is deleted until you confirm.
- Safety checks: unrecognised folders are never touched, and the program refuses to delete if the saves changed since you reviewed them.
- One Python file, standard library only, also available as a single Windows `.exe`.

## Run it

### Windows: single .exe (no Python needed)

1. Open the [**Releases**](../../releases/latest) page and download **BG3-Save-Pruner.exe**.
2. Double-click it. A black window opens (leave it open) and your browser opens the tool. The saves folder is filled in automatically:
   `%LOCALAPPDATA%\Larian Studios\Baldur's Gate 3\PlayerProfiles`
3. Set how many to keep, check the preview, then press **Delete**. Press **Quit** when you are done.

Windows may show a blue **"Windows protected your PC"** (SmartScreen) message, because the file is not code-signed. Click **More info**, then **Run anyway**. The exe is built from this repository's source by GitHub Actions (see `.github/workflows/release.yml`), and some antivirus programs are wary of any program packed with PyInstaller. If you prefer, run the Python version below and read the code first, it is a single file.

### Any system: Python

1. Install [Python 3.8 or newer](https://www.python.org/downloads/) (on Windows, tick **Add python.exe to PATH** in the installer).
2. Download this repository (green **Code** button, then **Download ZIP**) and unzip it.
3. **Windows:** double-click `Run-BG3-Save-Pruner.bat`. **Any system:** run `python bg3_save_pruner.py`.

Options: `--root PATH` (start in another folder), `--port N`, `--no-browser`.

## How "newest" is decided

BG3 saves live in folders named `<character>-<number>__<save name>`.

| Type | How it is recognised | How it is ranked |
| --- | --- | --- |
| Manual | any other name, e.g. `Arcane Tower - 16h 56m` | by the **playtime in the name** (higher = newer) |
| Quick | `QuickSave_752` | by its number (higher = newer) |
| Auto | `AutoSave_93` | by its number (higher = newer) |

Folder dates are deliberately **not** used: copying or restoring saves resets them, which would scramble the order.

Things the tool leaves alone (shown as "Left alone"):

- manual saves with **no playtime in the name** (for example a save you renamed to `DDD1243`), because it can't tell how new they are;
- folders it doesn't recognise, or that have no `.lsv` file inside.

## Please read before deleting

- **Deletion is permanent.** It does not use the Recycle Bin. Copy your `Savegames` folder somewhere safe first if you are unsure.
- Close Baldur's Gate 3 first.
- **Steam Cloud:** if Steam Cloud is on for BG3, Steam may download deleted saves again. Turn it off for the game if you want deletions to stay.
- "Per character" means the character name in the folder. If you have several playthroughs with the same character name, they are counted together, so the newest *N* by playtime might come from your longest playthrough, not your latest one. Check the preview.
- The default for autosaves is to keep **0** (delete them all, the game makes new ones). Raise the number if you want to keep some.

## Status

Early version (0.1). Tested on generated fake save folders that copy the real BG3 naming scheme, and in a headless browser. Playtime for quick saves and autosaves is not shown because the game does not put it in the folder name.

## Development

```
python -m unittest discover -s tests -v
```

**Making a release (maintainers):** change `__version__` in `bg3_save_pruner.py`, commit, then push a matching tag, for example `v0.1.1`. GitHub Actions runs the tests, builds `BG3-Save-Pruner.exe` with PyInstaller, smoke-tests it, and publishes the release. The **Run workflow** button on the Actions tab builds the exe without publishing a release.

## Credits

Inspired by [craftersmine/BaldursGate3.SaveManager](https://github.com/craftersmine/BaldursGate3.SaveManager), a Windows save manager with previews and archiving. This is a separate, from-scratch tool and shares no code with it.
