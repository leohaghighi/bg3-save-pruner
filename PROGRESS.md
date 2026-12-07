# Progress

## Done (branch `feature/save-pruner-ui`)
- `bg3_save_pruner.py`: scan all profiles, group per character, rank manual by playtime in the name and quick/auto by number, keep newest N, delete the rest after confirmation, browser UI.
- `tests/test_pruner.py`: unit + HTTP tests on fake saves that copy the user's real folder names.
- README with usage and warnings, Windows launcher.
- Checked in headless Chrome: scan, sorting, live re-plan, delete flow, error message.

## Waiting for the user
- Run it on the real saves with the preview only, confirm the numbers look right.
- Then merge to `main`, and make the repo public.

## Ideas to propose (not built, not approved)
- Read exact playtime from inside the `.lsv` (needs a sample save to test against).
- Move to Recycle Bin or a backup folder instead of permanent delete.
- Option to group per playthrough instead of per character name.
- Windows .exe built by GitHub Actions so Python isn't needed.
- Choose a license.
