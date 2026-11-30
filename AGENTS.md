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

For metadata changes, exercise the selected mode end to end and inspect JSON output, not only imports. Neutral compositions default to controlled live capture (`auto` = `inject`) for base maps and addons; `binary` is opt-in. Confirm existing `data` and `stats` remain unchanged and no raw observations enter `mapdata_converted.json`.

Do not run heavy exports or game captures concurrently. Bound standalone binary-decoder verification with `RLIMIT_AS` when practical; never propagate that cap to Dota/Proton. Binary counts are untrusted input: validate dimensions and section bounds before allocation. A corrupt table count must never become an allocation size.

## Neutral metadata

- `mapmetadata.py`: reads selected-map spawner fields, infers requested group/difficulty range, coordinates export. Building and unit bounds come from game resources and native code.
- `neutral_camps.py`: PE64 parsing and stock composition-table discovery. Uses roster anchors and relocations, validates complete structure and unit definitions, and fails on unsupported layouts rather than guessing.
- `native_hulls.py`: decodes `BoundsHullName` parser stores from Windows `server.dll`; do not reintroduce a numeric hull-radius table.
- `live_neutrals.py`: temporary stock shadow addon, hidden Gamescope, `-nosound`, VConsole monitoring. Creates one controlled spawner per requested group/difficulty and records its first exact batch. Does not run or modify the selected addon; custom addon-authored spawns are outside native-table extraction.

Temporary addons must be removed in success and failure paths. Stop capture processes by PID/process group, not `pkill -f` (it can kill the invoking shell).

## Map renderer

`maprender.py` runs the pipeline (prepare, SFM render through `sfmauto.py`, stitch); `rendertab.py` is its tab. `docs/MAP_RENDERER.md` lists the pre-run scripts and the rebuilt-map cache.

### Pre-run scripts

A pre-run script is `dota2tools/prerun/<name>.py` with `run(ctx)`, listed as `builtin:<name>` in `render.prerun` (or a path to a `.py` file). Its options are the `render.<name>` dict of the settings, documented in the script's docstring. `ctx` (`maprender.Context`) is the only interface:

| Call | Effect |
|---|---|
| `write`, `copy`, `dota_texture`, `override_material`, `compile` | files in the render addon's content, compiled into its game folder |
| `add_model(vmdl)` | a model put into the SFM session (world origin by default) |
| `edit_map(rel, replacements)` | byte replacements on the render-only copy of a map resource |
| `edit_resource(rel, edit)` | a structured edit of one compiled resource; composes with other scripts' edits |
| `rename_in_map(rel, old, new)` | a same-length string replaced everywhere, including inside compressed KV3 blocks |
| `edit_source(name, edit, files)` | an edit of the map's `.vmap` source; every script's source edits rebuild the map once |

Rules for scripts:
- Edit only the render addon (default `dota2tools_render`). It mirrors the selected addon through links: call `ctx.unshadow` (`compile` does it) before writing compiled output, or the compiler writes through a link into the user's addon.
- Never change the original game or addon files. Hide originals with same-length material aliases (`rename_in_map`) and alpha-tested transparent materials (`lava.HIDDEN`), not by deleting meshes.
- Guard every map-specific fix by measuring the map's own data (geometry, tile cells, materials, entity positions) and skip it when the data doesn't match. Log what was matched and what was skipped. Other maps and terrain variants (`dota_ti10`, `dota_journey`, `dota_reef`) must render unchanged where the defect is absent.
- Read per-terrain values (materials, tints, layers, heights) from the map, not from constants tuned on default Dota.
- Keep each fix scoped to the reported symptom. The user often accepts part of a result: leave accepted parts byte-for-byte unchanged and don't revert whole files that mix accepted fixes with failed experiments.
- A script that changes the default list needs `DEFAULT_SETTINGS` and `LEGACY_PRERUN` in `core.py` kept in step: an untouched old list is upgraded, a custom list is kept.
- Some scripts depend on others (`dire_lava_corner` needs `lava` in the list; `lava` reads `corners`' baked ground). Don't change a script another one reads from without checking its readers; `prerun/corners.py` is the ground other scripts build on.

### Engine and SFM facts

- SFM needs models compiled from KV2 DMX (z up); OBJ meshes compile but never show. Multiblend on a model draws black: use `global_lit_simple` with world-position UVs.
- `global_lit_simple` with `F_TRANSLUCENT` is lit differently from the same material opaque, by a different amount on each terrain. Anything that must match the lit corner or terrain goes on an opaque lit mesh.
- The shader lights and shadows per vertex: a finer grid than the surface beside it takes sharper shadows and shows a seam where the two meet. Reuse the neighbour's own triangles where they must match.
- resourcecompiler skips sources it judges up to date: `core.resource_compile` always passes `-f`. It exits 0 on a failed file; check its summary line (`resource_compile` does).
- A map compile with light baking needs the real display and GPU (`gpu=True`); on software GL it never finishes.
- resourcecompiler can't reference a compiled `.vtex`: decode it to a PNG first (`ctx.dota_texture`, `core.vtex_image`).
- Compiled textures and materials don't hot-reload in a running game.
- The first exported frame lacks the session's models (rendered twice, first dropped). Texture streaming and motion blur are handled by the session template and convars: change `data/sfm_map_session.dmx` only on request, and diff against its git history if renders change unexpectedly.

### Verifying renders

- Render only the affected area: a crop through the full pipeline (`maprender.prepare(..., rect)`, `sfmauto.render_all`, `maprender.stitch(..., prods=[crop])`) takes about 20 minutes instead of hours.
- Bake offline first where possible (call the script's bake functions with a stand-in `Context` whose `compile` and `override_material` do nothing) and composite over an earlier render. It's fast, but it ignores depth and lighting, so confirm with a real crop.
- Look at the images, not only numeric samples. Compare against the last render the user accepted, and check every terrain the fix can reach, starting with the one reported.
- Don't change code a running render will import: the pre-run step imports scripts when it reaches them. Wait for its pre-run step to finish, or stop the render first.

## Launcher and game safety

- The launcher the user runs is the installed copy in `<tools>/.dota2_tools/app`. A launcher change isn't done until that copy is updated (`python3 -c "from dota2tools import core; core.install_app(core.Tools())"` from the repository) and `diff -rq` shows it matches. Reinstall when the user asks for the launcher to be updated or a change to be testable; otherwise ask.
- Constructing `gui.Launcher`, even offscreen, starts a real tools update when one is pending (DepotDownloader with the user's login). Check `dota2-tools status` first; if an update is due, test tabs without the main window. Never kill a running update.
- `Tools.settings` re-reads `settings.json` on every access. To change settings in memory for a test, pin them: `snap = t.settings; type(t).settings = property(lambda s: snap)`. Don't write the user's settings file from tests.
- Steam login data is used only by DepotDownloader. Never print, log or send it anywhere else.
- VConsole (`vconsole.py`): under Wine the game accepts one connection. Keep one open for the session, wait until the map is loaded before sending, and keep live probes read-only.

## Repository discipline

Do not commit, publish, reinstall the launcher, or alter game settings unless the user asks. Clean temporary outputs created by verification. Leave unrelated changes untouched.

- Commit messages follow the repository's history: short, lowercase, plain descriptions. No `Co-Authored-By` trailer.
- The CI workflow (`.github/workflows/appimage.yml`) runs pyflakes and builds and smoke-tests the AppImage on every push; release builds come from version tags. Keep `packaging/appimage/requirements.txt` in step with new imports.
- Keep `README.md`, `docs/MAP_RENDERER.md` and `docs/MAP_METADATA.md` current with user-visible changes, and each pre-run script's docstring current with its options.
