# Map renderer

The renderer produces an orthographic top-down map image through an automated Source Filmmaker session on a hidden display.

## Pipeline

1. **Prepare:** build a render addon that mirrors the selected addon, run pre-run scripts and write an SFM session containing the camera grid.
2. **Render:** automate SFM to render the camera cells.
3. **Stitch:** combine cells with panorama stitching and tone correction.

Use `dota2-tools render auto` for the complete pipeline or invoke `prepare`, rendering and `stitch` separately.

Outputs include:

- Full square image.
- Image cropped to the map's overview or minimap bounds.
- Smaller web copy of the cropped image.
- Optional tiles for [dota-interactive-map](https://github.com/devilesk/dota-interactive-map).

Custom lighting controls sun direction and shadow strength in the rebuilt copy. Scale 2 or 0.5 changes export resolution only.

## Pre-run scripts

| Script | Purpose |
|---|---|
| `flies` | Hide ambient swarms that become blots at long distance. |
| `tools_materials` | Hide tools-only materials, such as the walkable-area grid under bridges. |
| `edge_trees` | Restore leaves on black silhouette trees beyond the map edge. |
| `corners` | Fill black corner fields with ground baked from the map's edge materials. |
| `lava` | Restore Dire lava glow using each terrain's material and tint. On matching TI10 geometry, also restore the omitted Roshan lava surface. |
| `dire_lava_corner` | Join the Dire base's lava channels on maps with the exact known geometry, adding a crust rim and dark-rock transition. |
| `fountain` | Hide lotus-pool ambient-water references that appear as a cyan blot at mid in top-down renders. |
| `riverbed` | Correct mid's stray Radiant riverbed tile only when its tile, materials, visibility and neighbours match the known defect. Stairs remain Radiant. |
| `river_paint` | Measure each custom terrain's dominant riverbed layer and restore it at mid and the Roshan approach. Uses feathered edges and height guards rather than hardcoded replacement textures. Default Dota's broader mid paint remains intact. |
| `building_skins` | Select the correct gate and outpost material groups through guarded per-entity edits, without replacing shared models or materials. |
| `dire_base_paint` | Copy lighter ground paint across the measured Dire base layer seam, feathering outer edges without moving tiles, trees or props. |
| `dire_base_tiles` | Optional: draw the Dire base from one tile-grid layer to remove the seam left of the fountain. Also changes trees and props in that area. |

`dire_base_tiles` is not enabled by default.

## Rebuilt-map cache

Some scripts modify map source rather than only compiled resources. The modified map is compiled once with all such changes and the custom sun. The result is cached in `.dota2_tools/cache/rebuilt` until the source or changes differ.

Compilation uses the real display and GPU. With a software renderer, light baking may never finish.
