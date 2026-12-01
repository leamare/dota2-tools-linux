# Map metadata export

The exporter reads compiled map resources directly. Normal exports do not launch Dota; only neutral `inject` mode starts a temporary game.

## Output

Default output directory:

```text
~/Pictures/dota2-map-metadata/<addon-or-dota>/<map>
```

- `data/`: world bounds, blocked navigation cells, terrain elevation, no-ward polygons, entities, creep routes and river flow.
- `mapdata_converted.json`: converted map data for consumers of the legacy format.
- `metadata.json`: export information, source grids and neutral compositions.
- `img/`: `gridnav.png`, `elevation.png`, `tree_elevation.png`, `ent_fow_blocker_node.png`, `tools_no_wards.png` and the stitched `map_data.png`.

The standard Dota navigation grid is placed on the legacy exporter's 327×327 canvas at identical world coordinates. Cropped native bounds and blocked padding are recorded in `metadata.json`. Other maps retain their native GNV dimensions. Terrain-only variants without their own GNV use the base Dota grid and record that source.

## Grid size

`--grid UNITS` accepts 256, 128, 64, 32 or 16 when that is a power-of-two step from the map's native navigation grid. Native Dota maps use 64-unit cells. Omitting the option preserves the native grid.

- Finer cells copy the navigation cell containing them.
- A coarser cell is passable when at least half of its native cells are passable.
- Far edges are padded with blocked cells to complete coarse cells.
- The canvas origin remains unchanged.
- Elevation, no-ward areas and images use the selected size; elevation probes and repair sizes scale accordingly.
- A 16-unit export needs about 1.5 GB of memory.

## Neutral camps

Each camp includes its spawn-type range, forced subtype, batch limit, upgrade count and upgrade flag.

`--neutrals` controls composition export:

| Mode | Behavior |
|---|---|
| `auto` | The default: `inject`, for base maps and addons. |
| `off` | No composition export. |
| `binary` | Read the active Windows `game/dota/bin/win64/server.dll`. |
| `inject` | Enumerate native groups in a temporary addon: a base map's own package, or stock `dota` for an addon. |

Both enabled modes add `dota_creep_groups.compositions`. The outer array uses one-based spawn-group IDs; index zero is null. The inner array uses zero-based difficulty. Each entry maps exact unit classnames to counts. A valid empty combination is `{}`.

The same object also contains Hammer's `aggroTypes`, `neutralTypes` and `pullTypes` labels, plus `spawnTypes` display names. `spawnTypes` mirrors the composition dimensions; a missing group or empty composition has a null entry. Extra difficulties found on map spawners extend `neutralTypes`, using `Difficulty N` when Hammer has no newer label. These labels are descriptive only; compositions remain authoritative.

The selected map's spawners determine the requested group range and difficulty count. This avoids imposing current Dota's dimensions on older builds.

### Binary extraction

Table discovery uses several known full rosters and PE64 relocations rather than fixed addresses. The complete layout and every classname are validated. Roster changes do not invalidate discovery; incompatible layouts fail instead of producing guessed output.

The binary's stored group count controls decoding. It may exceed the selected map's deliberately restricted range. For example, the 883 map references groups 1–6 while the current native table also contains group 7.

### Controlled live capture

Injection creates one `npc_dota_neutral_spawner` for every requested group/difficulty combination, captures its first exact unit batch, removes it and proceeds to the next combination.

Hero selection, VConsole reporting and exit are automatic. Headless Gamescope and `-nosound` keep the process invisible and silent without changing settings. Temporary addons and processes are removed afterward.

Capture uses a temporary shadow addon with the base map's own package linked in (stock `dota` for an addon's map). It neither runs nor modifies the selected addon's map, units or scripts, so custom unit overrides cannot leak into native compositions. Custom addon-authored spawning outside the native table is not inferred. Random observed batches are not exported as compositions.

## Entity and building details

- Unit and building stats come from each entity's `MapUnitName`, with custom unit KeyValues taking precedence over base definitions.
- Runtime modifiers and neutral upgrade timing are not inferred.
- Fixed hull radii are decoded from the native `BoundsHullName` parser in `server.dll`; building bounds come from model geometry.
- Modern filler buildings use the legacy `npc_dota_filler` class.
- Named player-start markers supplement the second Roshan and Tormentor positions, with duplicate locations removed.
- The 670 addon's wizard placeholder counts as its Roshan position.
- Landmark auras include only trigger names containing `_aura`.
- River flow uses logical water path nodes with move-speed type 1 and NPC type 0, not decorative meshes or other speed zones.

## Elevation

Dota terrain variants (`dota_ti10`, `dota_journey`) use base Dota navigation and elevation so terrain-specific decorations cannot change gameplay metadata.

Elevation samples five points per cell: its centre and four points 16 units away. It takes the median, then applies the original custom game's 0.75 fractional-height threshold.

Post-processing is conservative:

- A cell takes a different level only when at least five of eight neighbours agree.
- Tiny enclosed depressions at least two levels below their surroundings take the dominant border level.
- Enclosed gaps and narrow edge gaps, identified with 5×5 morphological closing, are nearest-filled.
- Large basins, rivers and exterior sentinels remain unchanged.

Missing navigation or mesh data is reported in `metadata.json`.
