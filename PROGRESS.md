# Progress

## Done
- `bg3_save_pruner.py`: scan all profiles, group per character, rank manual by playtime in the name and quick/auto by number, keep newest N, delete the rest after confirmation, browser UI.
- `tests/test_pruner.py`: unit + HTTP tests on fake saves that copy the user's real folder names.
- README with usage and warnings, Windows launcher.
- `.github/workflows/release.yml`: on a `v*` tag, runs tests on Windows, builds a single `BG3-Save-Pruner.exe` with PyInstaller, smoke-tests it, and publishes a GitHub release with the exe attached. The "Run workflow" button builds the exe without a release.
- Checked in headless Chrome: scan, sorting, live re-plan, delete flow, error message.
- Merged to `main` at the user's request; first release is `v0.1.0`.

## Not verified
- The exe was built only by GitHub Actions (cannot build Windows exe in the dev sandbox). Check the Actions run and the release page.
- Not yet tried by the user on the real saves.

## Releasing a new version
1. Change `__version__` in `bg3_save_pruner.py`.
2. Commit to `main`, then push a tag with the same number, e.g. `v0.1.1`.

## Ideas to propose (not built, not approved)
- Read exact playtime from inside the `.lsv` (needs a sample save to test against).
- Move to Recycle Bin or a backup folder instead of permanent delete.
- Option to group per playthrough instead of per character name.
- Code-sign the exe to avoid the SmartScreen warning.
- Choose a license.
- Make the repo public.
