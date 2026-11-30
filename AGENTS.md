# Agent guide: Dota 2 Workshop Tools for Linux

Read `README.md` before changing launcher, renderer, build-manager or metadata behavior. Keep it current with user-visible changes. No nested agent guides at present.

## Layout

- `dota2tools/`: application modules and Qt UI.
- `packaging/appimage/`: AppImage build.
- `dota2-tools`: source entry point.
- Installed launcher is separate: `~/.local/share/dota2-workshop-tools/dota2-tools`. Repository edits do not affect it until `core.install_app(core.Tools())` runs; do not reinstall unless requested.

## Verification

Run after Python changes:

```sh
python3 -m compileall -q dota2tools
python3 -m pyflakes dota2tools
git diff --check
```

For metadata changes, exercise the selected mode end to end and inspect JSON output, not only imports. Base maps default to binary neutral extraction; addons default to controlled live capture. Confirm existing `data` and `stats` remain unchanged and no raw observations enter `mapdata_converted.json`.

Do not run heavy exports or game captures concurrently. Bound standalone binary-decoder verification with `RLIMIT_AS` when practical; never propagate that cap to Dota/Proton. Binary counts are untrusted input: validate dimensions and section bounds before allocation. A corrupt table count must never become an allocation size.

## Neutral metadata

- `mapmetadata.py`: reads selected-map spawner fields, infers requested group/difficulty range, coordinates export. Building and unit bounds come from game resources and native code.
- `neutral_camps.py`: PE64 parsing and stock composition-table discovery. Uses roster anchors and relocations, validates complete structure and unit definitions, and fails on unsupported layouts rather than guessing.
- `native_hulls.py`: decodes `BoundsHullName` parser stores from Windows `server.dll`; do not reintroduce a numeric hull-radius table.
- `live_neutrals.py`: temporary stock shadow addon, hidden Gamescope, `-nosound`, VConsole monitoring. Creates one controlled spawner per requested group/difficulty and records its first exact batch. Does not run or modify the selected addon; custom addon-authored spawns are outside native-table extraction.

Temporary addons must be removed in success and failure paths. Stop capture processes by PID/process group, not `pkill -f` (it can kill the invoking shell).

## Repository discipline

Do not commit, publish, reinstall the launcher, or alter game settings unless the user asks. Clean temporary outputs created by verification. Leave unrelated changes untouched.
