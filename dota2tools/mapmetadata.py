"""Map metadata exported directly from compiled map resources."""
import json
import math
import re
import struct
import subprocess
import tempfile
from collections import defaultdict
from functools import lru_cache
from pathlib import Path

import numpy as np

from . import core, mapinfo, native_hulls, neutral_camps

GNV_MAGIC = 4208901805
GNV_HEADER = struct.Struct("<Ifffiiii")
TERRAIN_SOURCES = {"dota_ti10": "dota", "dota_journey": "dota"}
MAP_CLASSES = (
    "trigger_multiple", "npc_dota_tower", "npc_dota_healer", "npc_dota_roshan_spawner",
    "dota_item_rune_spawner_powerup", "dota_item_rune_spawner_bounty", "dota_item_rune_spawner_xp",
    "ent_dota_fountain", "ent_dota_shop", "ent_dota_tree", "npc_dota_barracks", "npc_dota_filler",
    "npc_dota_fort", "npc_dota_neutral_spawner", "npc_dota_watch_tower", "npc_dota_lantern",
    "npc_dota_unit_twin_gate", "npc_dota_mango_tree", "npc_dota_miniboss_spawner",
    "npc_dota_xp_fountain", "npc_dota_lotus_pool",
)
NEUTRAL_FIELDS = (
    "NeutralType", "PullType", "ForcedSubType", "BatchLimit", "VolumeName", "AggroType",
    "MaxUpgradeCount", "MinSpawnType", "MaxSpawnType", "IsUpgradable",
)
UNIT_STAT_FIELDS = {
    "AttackRange": "attackRange",
    "AttackDamageMin": "damageMin",
    "AttackDamageMax": "damageMax",
    "VisionDaytimeRange": "dayVision",
    "VisionNighttimeRange": "nightVision",
    "StatusHealthRegen": "healthRegen",
    "StatusHealth": "health",
    "ArmorPhysical": "armor",
    "AttackRate": "bat",
}
@lru_cache(maxsize=4)
def hull_radii(server):
    return native_hulls.extract(server)


def clean_name(value):
    return re.sub(r"^\[PR#\]", "", value or "")


def number(value, default=0):
    try:
        value = float(value)
        return int(value) if value.is_integer() else value
    except (TypeError, ValueError):
        return default


def origin(entity):
    value = mapinfo._vec(entity.get("origin", ""))
    return value[:3] if len(value) >= 3 else None


def resource_name(value):
    value = re.sub(r"^(?:resource_name|resource):", "", (value or "").strip())
    return value.strip('"')


def gridnav(tools, addon, map_name):
    source = map_name
    data = mapinfo.read(tools, addon, map_name, f"maps/{map_name}.gnv")
    if data is None and map_name in TERRAIN_SOURCES:
        source = TERRAIN_SOURCES[map_name]
        data = mapinfo.read(tools, "", source, f"maps/{source}.gnv")
    if data is not None:
        if len(data) < GNV_HEADER.size:
            raise ValueError(f"{source}.gnv: truncated header")
        magic, cell, _x, _y, nx, ny, ox, oy = GNV_HEADER.unpack_from(data)
        if magic != GNV_MAGIC or cell <= 0 or nx <= 0 or ny <= 0:
            raise ValueError(f"{source}.gnv: unsupported navigation grid header")
        if len(data) != GNV_HEADER.size + nx * ny:
            raise ValueError(f"{source}.gnv: grid payload size does not match its dimensions")
        cells = np.frombuffer(data, np.uint8, nx * ny, GNV_HEADER.size).reshape(ny, nx)
        return legacy_dota_grid({
            "source": f"maps/{source}.gnv", "cell": cell, "nx": nx, "ny": ny,
            "x0": ox * cell, "y0": oy * cell, "x1": (ox + nx) * cell, "y1": (oy + ny) * cell,
            "cells": cells,
        })
    bounds = mapinfo.bounds(tools, addon, map_name)
    rect = bounds.get("world") or bounds.get("minimap") or bounds.get("overview")
    if rect is None:
        raise SystemExit(f"{map_name}: no navigation grid or map bounds")
    x0, x1, y0, y1 = rect
    cell = 64.0
    nx, ny = max(1, math.ceil((x1 - x0) / cell)), max(1, math.ceil((y1 - y0) / cell))
    return {
        "source": None, "cell": cell, "nx": nx, "ny": ny,
        "x0": x0, "y0": y0, "x1": x0 + nx * cell, "y1": y0 + ny * cell,
        "cells": np.zeros((ny, nx), np.uint8),
    }


def legacy_dota_grid(grid):
    """The standard Dota export canvas used by dota-map-coordinates.

    Current GNV dropped four columns at the west and shifted four rows south.
    Keep its cells at identical world coordinates on the legacy 327-square
    canvas, with the uncovered outer cells blocked. Other maps retain their
    native navigation grids.
    """
    signature = (grid["source"] == "maps/dota.gnv" and grid["cell"] == 64.0
                 and (grid["nx"], grid["ny"]) == (320, 328)
                 and (grid["x0"], grid["y0"]) == (-10240.0, -10752.0))
    if not signature:
        return grid
    native = worlddata(grid)
    cells = np.zeros((327, 327), np.uint8)
    cells[:324, 4:324] = grid["cells"][4:328, :]
    return {
        **grid, "nx": 327, "ny": 327, "x0": -10496.0, "y0": -10496.0,
        "x1": 10432.0, "y1": 10432.0, "cells": cells, "nativeGrid": native,
    }


def worlddata(grid):
    half = grid["cell"] / 2
    return {
        "worldMinX": grid["x0"] + half, "worldMinY": grid["y0"] + half,
        "worldMaxX": grid["x0"] + (grid["nx"] - 1) * grid["cell"] + half,
        "worldMaxY": grid["y0"] + (grid["ny"] - 1) * grid["cell"] + half,
        "gridSize": grid["cell"], "gridWidth": grid["nx"], "gridHeight": grid["ny"],
        "gridOriginX": grid["x0"] + half, "gridOriginY": grid["y0"] + half,
        "gridBounds": {"minX": grid["x0"], "minY": grid["y0"], "maxX": grid["x1"], "maxY": grid["y1"]},
        "gridnavSource": grid["source"],
    }


GRID_STEPS = (256, 128, 64, 32, 16)


def resample(grid, cell=None):
    """The navigation grid at another cell size, a power-of-two step from its
    own (None: unchanged). Finer cells copy the cell they lie in; a coarser
    cell is passable where at least half of what it covers is, and the far
    edges are padded with blocked cells to whole coarse cells. The canvas's
    origin stays where it is."""
    if not cell or float(cell) == grid["cell"]:
        return grid
    cell = float(cell)
    ratio = grid["cell"] / cell
    step = round(ratio if ratio >= 1 else 1 / ratio)
    if step < 2 or abs((ratio if ratio >= 1 else 1 / ratio) - step) > 1e-6 or step & (step - 1):
        raise SystemExit(f"grid size {cell:g}: not a power-of-two step from the map's {grid['cell']:g}-unit grid")
    cells = grid["cells"]
    if ratio > 1:
        cells = np.repeat(np.repeat(cells, step, 0), step, 1)
    else:
        ny, nx = -(-grid["ny"] // step) * step, -(-grid["nx"] // step) * step
        padded = np.zeros((ny, nx), np.uint8)
        padded[:grid["ny"], :grid["nx"]] = cells & 1
        passable = padded.reshape(ny // step, step, nx // step, step).mean(axis=(1, 3)) >= 0.5
        cells = passable.astype(np.uint8)
    ny, nx = cells.shape
    return {**grid, "cell": cell, "nx": nx, "ny": ny,
            "x1": grid["x0"] + nx * cell, "y1": grid["y0"] + ny * cell, "cells": cells,
            "navigationCell": grid["cell"]}


def world_points(grid):
    x = grid["x0"] + (np.arange(grid["nx"], dtype=np.float64) + 0.5) * grid["cell"]
    y = grid["y0"] + (np.arange(grid["ny"], dtype=np.float64) + 0.5) * grid["cell"]
    return x, y


def transform_points(points, entity):
    p = np.asarray(points, np.float64)[:, :3]
    pitch, yaw, roll = [math.radians(v) for v in (mapinfo._vec(entity.get("angles", "")) + [0, 0, 0])[:3]]
    scales = (mapinfo._vec(entity.get("scales", "")) + [1, 1, 1])[:3]
    p = p * np.asarray(scales)
    cp, sp, cy, sy, cr, sr = math.cos(pitch), math.sin(pitch), math.cos(yaw), math.sin(yaw), math.cos(roll), math.sin(roll)
    rx = np.array(((1, 0, 0), (0, cp, -sp), (0, sp, cp)))
    ry = np.array(((cr, 0, sr), (0, 1, 0), (-sr, 0, cr)))
    rz = np.array(((cy, -sy, 0), (sy, cy, 0), (0, 0, 1)))
    return p @ (rz @ ry @ rx).T + np.asarray(origin(entity) or [0, 0, 0])


def position_meshes(data):
    """Every mesh's underlying positions, without requiring normals or UVs."""
    from . import dmxbin
    with tempfile.TemporaryDirectory() as directory:
        source = Path(directory) / "m.vmdl_c"
        source.write_bytes(data)
        subprocess.run([mapinfo.S2V, "-i", str(source), "-o", str(Path(directory) / "out"), "-d"],
                       capture_output=True, cwd=directory)
        meshes = []
        for path in sorted(Path(directory).glob("**/*.dmx")):
            dmx = dmxbin.Dmx(path.read_bytes())
            vertices = [e for e in dmx.elements if e.type == "DmeVertexData"]
            if not vertices or "position$0" not in vertices[0].attrs:
                continue
            points = np.asarray(vertices[0].attrs["position$0"], np.float32).reshape(-1, 3)
            if len(points):
                meshes.append(points)
    return meshes


def brush_polygons(tools, addon, map_name, entities, classname):
    import cv2
    polygons = []
    for entity in entities:
        if entity.get("classname") != classname:
            continue
        model = resource_name(entity.get("model"))
        if not model:
            continue
        data = mapinfo.read(tools, addon, map_name, model + "_c")
        if data is None:
            continue
        for mesh in position_meshes(data):
            points = transform_points(mesh, entity)[:, :2].astype(np.float32)
            if len(points) < 3:
                continue
            hull = cv2.convexHull(points).reshape(-1, 2)
            polygons.append({"entity": entity, "points": hull.tolist()})
    return polygons


def no_ward_mask(grid, polygons):
    import cv2
    mask = np.zeros((grid["ny"], grid["nx"]), np.uint8)
    cell = grid["cell"]
    for item in polygons:
        polygon = np.asarray(item["points"], np.float32)
        if len(polygon) < 3:
            continue
        x0 = max(0, math.floor((polygon[:, 0].min() - grid["x0"]) / cell))
        x1 = min(grid["nx"] - 1, math.floor((polygon[:, 0].max() - grid["x0"]) / cell))
        y0 = max(0, math.floor((polygon[:, 1].min() - grid["y0"]) / cell))
        y1 = min(grid["ny"] - 1, math.floor((polygon[:, 1].max() - grid["y0"]) / cell))
        for iy in range(y0, y1 + 1):
            for ix in range(x0, x1 + 1):
                if mask[iy, ix]:
                    continue
                left = grid["x0"] + ix * cell
                bottom = grid["y0"] + iy * cell
                rect = np.array(((left, bottom), (left + cell, bottom),
                                 (left + cell, bottom + cell), (left, bottom + cell)), np.float32)
                _area, intersection = cv2.intersectConvexConvex(rect, polygon)
                if intersection is not None and len(intersection) >= 3 and abs(cv2.contourArea(intersection)) > 0.01:
                    mask[iy, ix] = 1
    return mask


def repair_elevation_levels(levels, log=print, scale=1.0):
    """Regularize sampling artefacts without redrawing elevation regions.

    A cell takes a different level when at least five of its eight neighbours
    agree on that level. Small enclosed depressions take their surrounding
    level when at least three quarters of their one-cell border agrees on a
    value at least two levels higher. One pass; large basins, river channels
    and exterior sentinels cannot be changed.
    """
    import cv2
    out = levels.copy()
    valid = out != -128
    padded = np.pad(out, 1, constant_values=-128)
    counts = {}
    for dy in range(3):
        for dx in range(3):
            if dx == 1 and dy == 1:
                continue
            neighbour = padded[dy:dy + out.shape[0], dx:dx + out.shape[1]]
            present = neighbour != -128
            for value in np.unique(neighbour[present]):
                count = counts.setdefault(int(value), np.zeros(out.shape, np.uint8))
                count += ((neighbour == value) & present).astype(np.uint8)
    best_count = np.zeros(out.shape, np.uint8)
    best_value = np.full(out.shape, -128, out.dtype)
    for value, count in counts.items():
        better = count > best_count
        best_value[better] = value
        best_count[better] = count[better]
    regularized = valid & (best_count >= 5) & (best_value != out)
    out[regularized] = best_value[regularized]

    source = out.copy()
    depressions = np.zeros(out.shape, bool)
    depression_values = np.full(out.shape, -128, out.dtype)
    for level in np.unique(source[source != -128]):
        _count, components = cv2.connectedComponents((source == level).astype(np.uint8), connectivity=8)
        for index in range(1, _count):
            component = components == index
            area = int(component.sum())
            if not 9 * scale * scale <= area <= 64 * scale * scale:
                continue
            rows, columns = np.where(component)
            if np.ptp(rows) >= 10 * scale or np.ptp(columns) >= 10 * scale:
                continue
            ring = (cv2.dilate(component.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0) & ~component
            around = source[ring]
            if not len(around) or np.any(around == -128):
                continue
            values, amounts = np.unique(around, return_counts=True)
            dominant = int(values[np.argmax(amounts)])
            if dominant - level >= 2 and amounts.max() >= math.ceil(0.75 * len(around)):
                depressions |= component
                depression_values[component] = dominant
    out[depressions] = depression_values[depressions]
    log(f"metadata: regularized {int(regularized.sum())} elevation boundary cells and repaired "
        f"{int(depressions.sum())} small enclosed depression cells")
    return out


def quantize_elevation(heights):
    """The custom game's 0.75 fractional-height threshold, including negatives."""
    scaled = heights / 128.0
    truncated = np.trunc(scaled)
    fraction = scaled - truncated
    return np.where((fraction >= 0) & (fraction <= 0.75), truncated,
                    np.where(fraction < -0.75, np.floor(scaled), np.ceil(scaled)))


def elevation(tools, addon, map_name, grid, log=print):
    source = TERRAIN_SOURCES.get(map_name, map_name)
    models = mapinfo.world_models(tools, addon if source == map_name else "", source)
    candidates = []
    fallback = []
    for rel, data in models.items():
        if "_agg_merge_" not in rel:
            continue
        try:
            decoded = mapinfo.decompile_textured(data)
        except Exception as exc:
            log(f"metadata: {rel}: elevation mesh skipped: {exc}")
            continue
        for P, _N, _UV, sets in decoded:
            for material, triangles in sets:
                if not triangles:
                    continue
                item = (np.asarray(P, np.float64), np.asarray(triangles, np.int64))
                fallback.append(item)
                if "/blends/" in material and "lava" not in material.lower():
                    candidates.append(item)
    base_x, base_y = world_points(grid)
    # 16 units at the navigation grid's own size, scaled with resampled cells.
    scale = grid["cell"] / grid.get("navigationCell", grid["cell"])
    q = 16.0 * scale
    probes = ((0, 0), (-q, 0), (q, 0), (0, -q), (0, q))
    xs = [base_x + dx for dx, _dy in probes]
    ys = [base_y + dy for _dx, dy in probes]

    def rasterize(items):
        heights = np.full((len(probes), grid["nx"], grid["ny"]), np.nan, np.float64)
        for P, triangles in items:
            for tri in triangles:
                if np.max(tri) >= len(P):
                    continue
                abc = P[tri]
                if np.ptp(abc[:, 0]) < 1e-7 or np.ptp(abc[:, 1]) < 1e-7:
                    continue
                a, b, c = abc
                v0, v1 = b[:2] - a[:2], c[:2] - a[:2]
                den = v0[0] * v1[1] - v1[0] * v0[1]
                if abs(den) < 1e-7:
                    continue
                for probe, (dx, dy) in enumerate(probes):
                    ix0 = max(0, math.floor((abc[:, 0].min() - grid["x0"] - dx) / grid["cell"] - 0.5))
                    ix1 = min(grid["nx"] - 1, math.ceil((abc[:, 0].max() - grid["x0"] - dx) / grid["cell"] - 0.5))
                    iy0 = max(0, math.floor((abc[:, 1].min() - grid["y0"] - dy) / grid["cell"] - 0.5))
                    iy1 = min(grid["ny"] - 1, math.ceil((abc[:, 1].max() - grid["y0"] - dy) / grid["cell"] - 0.5))
                    if ix1 < ix0 or iy1 < iy0:
                        continue
                    xx, yy = np.meshgrid(xs[probe][ix0:ix1 + 1], ys[probe][iy0:iy1 + 1], indexing="ij")
                    qx, qy = xx - a[0], yy - a[1]
                    u = (qx * v1[1] - v1[0] * qy) / den
                    v = (v0[0] * qy - qx * v0[1]) / den
                    inside = (u >= -1e-7) & (v >= -1e-7) & (u + v <= 1 + 1e-7)
                    if not inside.any():
                        continue
                    z = a[2] + u * (b[2] - a[2]) + v * (c[2] - a[2])
                    target = heights[probe, ix0:ix1 + 1, iy0:iy1 + 1]
                    target[inside] = np.fmax(target[inside], z[inside])
        return heights

    primary = rasterize(candidates)
    other = rasterize(fallback)
    samples = np.where(np.isfinite(primary), primary, other)
    ordered = np.sort(samples, axis=0)
    counts = np.isfinite(samples).sum(axis=0)
    lower = np.take_along_axis(ordered, (np.maximum(counts - 1, 0) // 2)[None], axis=0)[0]
    upper = np.take_along_axis(ordered, (counts // 2)[None], axis=0)[0]
    heights = (lower + upper) / 2
    missing = ~np.isfinite(heights)
    if missing.any() and not missing.all():
        import cv2
        _count, components = cv2.connectedComponents(missing.astype(np.uint8), connectivity=8)
        border = np.concatenate((components[0, :], components[-1, :],
                                 components[:, 0], components[:, -1]))
        exterior = np.unique(border)
        enclosed = missing & ~np.isin(components, exterior)
        valid = (~missing).astype(np.uint8)
        closed = cv2.morphologyEx(valid, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8)) > 0
        edge_gaps = missing & closed
        targets = enclosed | edge_gaps
        if targets.any():
            _dist, nearest = cv2.distanceTransformWithLabels(
                missing.astype(np.uint8), cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL)
            values = np.zeros(int(nearest.max()) + 1, np.float64)
            values[1:] = heights[~missing]
            measured = heights.copy()
            heights[targets] = values[nearest][targets]
            log(f"metadata: filled {int(enclosed.sum())} enclosed and {int(edge_gaps.sum())} small-edge "
                f"elevation gaps from nearest measured cells; large exterior sentinels preserved")
            assert np.array_equal(heights[~missing], measured[~missing])
    levels = np.where(np.isfinite(heights),
                      quantize_elevation(np.nan_to_num(heights, nan=0.0)), -128).astype(int)
    # The repair's sizes are in the navigation grid's own cells.
    return repair_elevation_levels(levels, log, scale=1.0 / scale)


def entity_unit(entity, units):
    """The entity's resolved unit definition, or a unique native base class."""
    name = clean_name(entity.get("MapUnitName") or entity.get("classname"))
    if name in units:
        return name, units[name]
    classname = entity.get("classname", "")
    matches = [(key, values) for key, values in units.items()
               if isinstance(values, dict) and values.get("BaseClass") == classname]
    return matches[0] if len(matches) == 1 else (name, {})


def collision_bounds(tools, addon, map_name, definition, radii):
    """GetBoundingMaxs' XY extent from the unit's configured collision hull.

    Fixed hulls are independent of the render model and entity scale. Building
    collision size is half the model's X span; Dota's bound radius is 16 units
    smaller. Unknown native point entities have no configured hull: omit their
    bounds rather than reporting visual bounds.
    """
    hull = definition.get("BoundsHullName", "")
    if hull == "DOTA_HULL_SIZE_BUILDING":
        model = resource_name(definition.get("Model"))
        data = mapinfo.read(tools, addon, map_name, model + "_c") if model else None
        meshes = position_meshes(data) if data else []
        if not meshes:
            return None
        lower = min(float(points[:, 0].min()) for points in meshes)
        upper = max(float(points[:, 0].max()) for points in meshes)
        radius = max(0.0, float((np.float32(upper) - np.float32(lower)) / np.float32(2) - np.float32(16)))
        return [radius, radius]
    radius = radii.get(hull)
    return [radius, radius] if radius is not None else None


def neutral_dimensions(entities):
    """(group count, difficulty count) from this map's spawner settings.

    Spawn groups are one-based, difficulties zero-based. Ranges include IDs
    not directly referenced by a camp. No universal modern-game dimensions.
    """
    camps = [e for e in entities if e.get("classname") == "npc_dota_neutral_spawner"]
    if not camps:
        raise ValueError("map has no neutral spawners; cannot infer group and difficulty counts")
    groups, difficulties = set(), set()
    for entity in camps:
        difficulty = number(entity.get("NeutralType", 0), None)
        low = number(entity.get("MinSpawnType"), None)
        high = number(entity.get("MaxSpawnType"), None)
        if not isinstance(difficulty, int) or difficulty < 0:
            raise ValueError(f"invalid neutral difficulty: {entity.get('NeutralType')!r}")
        if not isinstance(low, int) or not isinstance(high, int) or not 1 <= low <= high <= neutral_camps.MAX_SPAWN_TYPES:
            raise ValueError(f"invalid neutral spawn-type range: {low!r}–{high!r}")
        if difficulty >= neutral_camps.MAX_CAMP_TYPES:
            raise ValueError(f"unsupported neutral difficulty: {difficulty}")
        difficulties.add(difficulty)
        groups.update(range(low, high + 1))
    return max(groups), max(difficulties) + 1


def fgd_choices(text, classname):
    """A Hammer entity's numeric choice labels, without localization files."""
    match = re.search(r"=\s*%s\s*:" % re.escape(classname), text)
    if not match:
        return {}
    start = text.find("[", match.end())
    if start < 0:
        return {}
    depth = 0
    for end in range(start, len(text)):
        depth += {"[": 1, "]": -1}.get(text[end], 0)
        if depth == 0:
            break
    else:
        return {}
    out = {}
    for key, body in re.findall(r"(\w+)\s*\(\s*choices\s*\)[^=\[]*=\s*\[(.*?)\]", text[start:end], re.S):
        out[key] = {int(value): label.strip()
                    for value, label in re.findall(r"(-?\d+)\s*:\s*\"([^\"]*)\"", body)}
    return out


def indexed(choices, length=None, fallback=None):
    """Numeric choice labels as a list, with None in unassigned positions."""
    values = [value for value in choices if value >= 0]
    if length is None:
        length = max(values) + 1 if values else 0
    out = [None] * length
    for value in values:
        if value < length:
            out[value] = choices[value]
    if fallback is not None:
        for value in range(max(values, default=-1) + 1, length):
            out[value] = fallback(value)
    return out


def spawn_type_names(label, length):
    """One group's display name per difficulty. An unmarked name follows the
    preceding marked difficulty, matching Hammer's compact group notation."""
    out, previous = [None] * length, -1
    for part in map(str.strip, label.split(",")):
        match = re.match(r"(.*?)\s*\(([EMHA])\)(?:\s+-\s+.*)?$", part)
        if match:
            name, level = match.group(1), "EMHA".index(match.group(2))
        else:
            name, level = part, previous + 1
        if name and 0 <= level < length:
            out[level] = name
        previous = level
    return out


def neutral_lookups(tools, compositions, difficulty_count):
    """Hammer labels for engine enums and spawn groups. Compositions control
    spawn-group dimensions and null entries, never the other way around."""
    path = tools.root / "game" / "dota" / "dota.fgd"
    choices = fgd_choices(path.read_text(errors="replace"), "npc_dota_neutral_spawner") if path.exists() else {}
    spawn = choices.get("MinSpawnType") or choices.get("MaxSpawnType") or choices.get("ForcedSubType") or {}
    spawn_types = [None] * len(compositions)
    for group in range(1, len(compositions)):
        label = spawn.get(group)
        spawn_types[group] = spawn_type_names(label, difficulty_count) if label else None
        if spawn_types[group] is not None:
            spawn_types[group] = [name if composition else None
                                  for name, composition in zip(spawn_types[group], compositions[group])]
    return {
        "aggroTypes": indexed(choices.get("AggroType", {})),
        "neutralTypes": indexed(choices.get("NeutralType", {}), difficulty_count,
                                lambda value: f"Difficulty {value}"),
        "pullTypes": indexed(choices.get("PullType", {})),
        "spawnTypes": spawn_types,
    }


def creep_groups(tools, addon="", map_name="", dimensions=None):
    """The native server's exact camp rosters plus Hammer enum labels."""
    server = tools.game_root / "game" / "dota" / "bin" / "win64" / "server.dll"
    if not server.exists():
        raise ValueError(f"neutral binary does not exist: {server}")
    units = unit_definitions(tools, addon, map_name)
    compositions = neutral_camps.extract(server, units, dimensions)
    return {"compositions": compositions, **neutral_lookups(tools, compositions, dimensions[1])}


def unit_definitions(tools, addon, map_name):
    """Unit KeyValues, with the map's custom definitions overriding the base."""
    units = {}
    for rel in ("scripts/npc/npc_units.txt", "scripts/npc/npc_units_custom.txt"):
        data = mapinfo.read(tools, addon, map_name, rel)
        if not data:
            continue
        parsed = core.vdf_text(data.decode("utf-8-sig", "replace"))
        units.update(parsed.get("DOTAUnits", parsed))

    def resolved(name, seen=()):
        values = units.get(name)
        if not isinstance(values, dict) or name in seen:
            return {}
        base = values.get("BaseClass", "")
        inherited = resolved(base, seen + (name,)) if base else {}
        inherited.update(values)
        return inherited

    return {name: resolved(name) for name in units}


def map_entity_data(tools, addon, map_name, entities, log=print):
    groups = {name: [] for name in MAP_CLASSES if name != "trigger_multiple"}
    extra = defaultdict(list)
    stats = {}
    bounds_cache = {}
    units = unit_definitions(tools, addon, map_name)
    server = tools.game_root / "game" / "dota" / "bin" / "win64" / "server.dll"
    radii = hull_radii(server)
    supplemental = []
    for entity in entities:
        classname = entity.get("classname", "")
        name = clean_name(entity.get("targetname"))
        target = None
        if classname == "info_player_start_dota":
            if name.startswith("roshan_location"):
                target = "npc_dota_roshan_spawner"
            elif name.startswith("miniboss_location"):
                target = "npc_dota_miniboss_spawner"
        elif addon == "dota_670_revival" and classname == "prop_dynamic" and \
                "wizard" in resource_name(entity.get("model")):
            target = "npc_dota_roshan_spawner"
        if target:
            marker = dict(entity)
            marker.update(classname=target, model="", MapUnitName="")
            supplemental.append(marker)
    for entity in list(entities) + supplemental:
        classname = entity.get("classname", "")
        point = origin(entity)
        if point is None or classname == "trigger_multiple":
            continue
        if classname not in groups and not classname.startswith(("npc_", "ent_dota_", "dota_item_", "info_player_start")):
            continue
        group = "npc_dota_filler" if classname == "npc_dota_building" else classname
        item = {"x": point[0], "y": point[1], "z": point[2]}
        name = clean_name(entity.get("targetname"))
        if name:
            item["name"] = name
        team = number(entity.get("teamnumber"), None)
        if team is not None:
            item["team"] = team
        if classname == "npc_dota_neutral_spawner":
            for key in NEUTRAL_FIELDS:
                if key in entity:
                    value = clean_name(entity[key]) if key == "VolumeName" else entity[key]
                    item[key] = number(value, value)
        (groups[group] if group in groups else extra[group]).append(item)
        if group in MAP_CLASSES:
            key = group
            if group in ("npc_dota_tower", "npc_dota_barracks") and name:
                parts = name.split("_")
                if len(parts) > 2:
                    key += "_" + parts[2]
            if key not in stats:
                stats[key] = {"bounds": [0, 0]} if "spawner" in group else {}
            if classname == "ent_dota_tree":
                # The interactive map's established fallback for zero model hulls.
                stats[key]["bounds"] = [64, 64]
                continue
            unit_name, definition = entity_unit(entity, units)
            for source, target in UNIT_STAT_FIELDS.items():
                value = number(definition.get(source), None)
                if value:
                    stats[key][target] = round(value, 2) if target == "bat" else value
            if "bounds" not in stats[key] or group == "npc_dota_fort":
                if unit_name not in bounds_cache:
                    bounds_cache[unit_name] = collision_bounds(tools, addon, map_name, definition, radii)
                if bounds_cache[unit_name] is not None:
                    stats[key]["bounds"] = bounds_cache[unit_name]
    for group in ("npc_dota_roshan_spawner", "npc_dota_miniboss_spawner"):
        unique = []
        for item in groups.get(group, []):
            if any(math.hypot(item["x"] - other["x"], item["y"] - other["y"]) < 128 for other in unique):
                continue
            unique.append(item)
        groups[group] = unique
    groups.update(extra)
    return groups, stats


def converted_mapdata(groups, stats, camp_polygons):
    data = {}
    for classname, items in groups.items():
        converted = []
        for item in items:
            point = {k: item[k] for k in ("x", "y") if k in item}
            if classname == "npc_dota_neutral_spawner":
                for old, new in (("VolumeName", "triggerName"), ("PullType", "pullType"), ("NeutralType", "neutralType")):
                    if old in item:
                        point[new] = item[old]
                point["creepGroups"] = {
                    key: item[source] for key, source in (("minimumType", "MinSpawnType"),
                                                           ("maximumType", "MaxSpawnType"),
                                                           ("forcedSubType", "ForcedSubType")) if source in item
                }
                point["upgrades"] = {
                    key: item[source] for key, source in (("maximumCount", "MaxUpgradeCount"),
                                                          ("enabled", "IsUpgradable")) if source in item
                }
                for source, key in (("BatchLimit", "batchLimit"), ("AggroType", "aggroType")):
                    if source in item:
                        point[key] = item[source]
            if classname in ("npc_dota_tower", "npc_dota_barracks") and item.get("name"):
                parts = item["name"].split("_")
                if len(parts) > 2:
                    point["subType"] = parts[2]
            converted.append(point)
        data[classname] = converted
    camps, auras = [], []
    for item in camp_polygons:
        entity = item["entity"]
        name = clean_name(entity.get("targetname") or entity.get("VolumeName"))
        value = {"name": name, "points": [{"x": p[0], "y": p[1]} for p in item["points"]]}
        if "neutralcamp" in name:
            camps.append(value)
        elif "_aura" in name:
            auras.append(value)
    data["trigger_multiple"] = camps
    data["landmark_aura"] = auras
    return {"data": data, "stats": stats}


def feature_collection(features):
    return {"type": "FeatureCollection", "features": features}


def point_feature(name, point):
    return {"type": "Feature", "id": name, "properties": {"name": name},
            "geometry": {"type": "Point", "coordinates": point[:2]}}


def line_feature(name, points):
    return {"type": "Feature", "id": name, "properties": {"name": name},
            "geometry": {"type": "LineString", "coordinates": points}}


def lane_data(entities):
    corners = {clean_name(e.get("targetname")): e for e in entities
               if e.get("classname") == "path_corner" and clean_name(e.get("targetname"))}
    paths, spawners = [], []
    for entity in entities:
        classname = entity.get("classname", "")
        point = origin(entity)
        if not classname.startswith("npc_dota_spawner_") or "_staging" in classname or point is None:
            continue
        spawners.append(point_feature(classname, point))
        waypoint = clean_name(entity.get("NPCFirstWaypoint"))
        coordinates, seen = [], set()
        while waypoint and waypoint in corners and waypoint not in seen:
            seen.add(waypoint)
            current = corners[waypoint]
            p = origin(current)
            if p is not None:
                coordinates.append(p[:2])
            waypoint = clean_name(current.get("target"))
        if len(coordinates) >= 2:
            paths.append(line_feature(classname, coordinates))
    return feature_collection(paths), feature_collection(spawners)


def riverflow(tools, addon, map_name, entities):
    features = []
    path_index = 0
    for entity in entities:
        if entity.get("classname") != "dota_movespeed_modifier_path":
            continue
        nodes = entity.get("pathNodes", [])
        radii = entity.get("pathNodeRadiusScales", [])
        if not isinstance(nodes, list) or not isinstance(radii, list):
            continue
        speed_types = entity.get("pathNodeMoveSpeedTypes", [])
        npc_types = entity.get("pathNodeNPCType", [])
        if speed_types and any(number(value, None) != 1 for value in speed_types):
            continue
        if npc_types and any(number(value, None) != 0 for value in npc_types):
            continue
        if len(nodes) < 2 or len(nodes) != len(radii) or any(not isinstance(node, list) or len(node) < 3 for node in nodes):
            continue
        points = transform_points([node[:3] for node in nodes], entity)[:, :2]
        scales = (mapinfo._vec(entity.get("scales", "")) + [1, 1, 1])[:2]
        radius_scale = math.sqrt(abs(scales[0] * scales[1]))
        radii = [float(radius) * radius_scale for radius in radii]
        name = clean_name(entity.get("targetname")) or f"dota_movespeed_modifier_path_{path_index}"
        path_index += 1
        left, right = [], []
        for i in range(len(points) - 1):
            tangent = points[i + 1] - points[i]
            length = np.linalg.norm(tangent)
            if not length:
                continue
            normal = np.array((-tangent[1], tangent[0])) / length
            if i == 0:
                left.append(points[i] + normal * radii[i])
                right.append(points[i] - normal * radii[i])
            left.append(points[i + 1] + normal * radii[i + 1])
            right.append(points[i + 1] - normal * radii[i + 1])
        if len(left) < 2:
            continue
        coordinates = points.tolist()
        polygon = [point.tolist() for point in left + list(reversed(right))]
        features.append(line_feature(name, coordinates))
        features.append({"type": "Feature", "properties": {"name": name + "_polygon"},
                         "geometry": {"type": "Polygon", "coordinates": [polygon]}})
    return feature_collection(features)


def save_images(out, grid, elevation_data, no_wards, entities):
    from PIL import Image
    images = {}
    cells = grid["cells"]
    grid_image = np.where((cells & 1) != 0, 255, 0).astype(np.uint8)
    images["gridnav"] = Image.fromarray(np.flipud(grid_image), "L").convert("RGB")
    elevation_pixels = np.clip((elevation_data.T + 1) * 20, 0, 255).astype(np.uint8)
    images["elevation"] = Image.fromarray(np.flipud(elevation_pixels), "L").convert("RGB")
    tree_pixels = np.zeros((grid["ny"], grid["nx"], 3), np.uint8)
    tree_pixels[:] = 255
    blocker_pixels = np.full((grid["ny"], grid["nx"]), 255, np.uint8)
    for entity in entities:
        point = origin(entity)
        if point is None:
            continue
        ix = math.floor((point[0] - grid["x0"]) / grid["cell"])
        iy = math.floor((point[1] - grid["y0"]) / grid["cell"])
        if not (0 <= ix < grid["nx"] and 0 <= iy < grid["ny"]):
            continue
        row = grid["ny"] - iy - 1
        if entity.get("classname") == "ent_dota_tree":
            tree_pixels[row, ix] = (int(np.clip((math.floor(point[2] / 128) + 1) * 20, 0, 255)), 0, 0)
        elif entity.get("classname") == "ent_fow_blocker_node":
            blocker_pixels[row, ix] = 0
    images["tree_elevation"] = Image.fromarray(tree_pixels)
    images["ent_fow_blocker_node"] = Image.fromarray(blocker_pixels, "L").convert("RGB")
    images["tools_no_wards"] = Image.fromarray(np.flipud(np.where(no_wards, 0, 255).astype(np.uint8)), "L").convert("RGB")
    img = out / "img"
    img.mkdir(parents=True, exist_ok=True)
    for name, image in images.items():
        image.save(img / f"{name}.png")
    order = ("elevation", "tree_elevation", "gridnav", "ent_fow_blocker_node", "tools_no_wards")
    stitched = Image.new("RGB", (sum(images[name].width for name in order), grid["ny"]))
    x = 0
    for name in order:
        stitched.paste(images[name], (x, 0))
        x += images[name].width
    stitched.save(img / "map_data.png")


def export(tools, addon, map_name, out, log=print, cell=None, neutrals="auto"):
    """cell: the grid's cell size in units, a power-of-two step from the
    map's navigation grid (None: the navigation grid's own). neutrals:
    auto (the default, inject for base maps and addons alike), inject
    (enumerate native groups in a live game in a temporary stock addon),
    off, or binary (Windows server table)."""
    if neutrals not in ("auto", "off", "binary", "inject"):
        raise ValueError("neutral composition mode must be auto, off, binary or inject")
    if neutrals == "auto":
        neutrals = "inject"
    out = Path(out).expanduser().resolve()
    data_dir = out / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    log(f"metadata: reading {map_name} entities and navigation grid")
    entities = mapinfo.entities(tools, addon, map_name)
    if not entities:
        raise SystemExit(f"{map_name}: no compiled entities found")
    grid = resample(gridnav(tools, addon, map_name), cell)
    cells = grid["cells"]
    xs, ys = world_points(grid)
    xx, yy = np.meshgrid(xs, ys)
    blocked = np.flatnonzero(((cells & 1) == 0).ravel())
    blocked_points = [{"x": float(xx.ravel()[i]), "y": float(yy.ravel()[i])} for i in blocked]
    log(f"metadata: {grid['nx']} x {grid['ny']} cells at {grid['cell']:g} units; {len(blocked_points)} blocked")
    ward_polygons = brush_polygons(tools, addon, map_name, entities, "trigger_no_wards")
    ward_mask = no_ward_mask(grid, ward_polygons)
    camp_polygons = brush_polygons(tools, addon, map_name, entities, "trigger_multiple")
    log(f"metadata: {len(ward_polygons)} no-ward brushes, {len(camp_polygons)} trigger brushes")
    groups, stats = map_entity_data(tools, addon, map_name, entities, log)
    paths, spawners = lane_data(entities)
    log(f"metadata: {len(spawners['features'])} creep spawners, {len(paths['features'])} complete routes")
    log("metadata: sampling terrain elevation")
    levels = elevation(tools, addon, map_name, grid, log)
    log("metadata: exporting logical river-flow paths")
    rivers = riverflow(tools, addon, map_name, entities)

    def write(name, value, directory=data_dir):
        path = directory / name
        path.write_text(json.dumps(value, indent=1, sort_keys=True) + "\n")
        return path

    write("worlddata.json", worlddata(grid))
    write("gridnavdata.json", {"data": blocked_points})
    write("elevationdata.json", {"data": levels.tolist()})
    ward_json = {"data": [item["points"] for item in ward_polygons]}
    write("tools_no_wards.json", ward_json)
    (data_dir / "tools_no_wards.txt").write_text("".join(json.dumps(points) + "\n" for points in ward_json["data"]))
    neutral_shape = neutral_dimensions(entities) if neutrals != "off" else None
    if neutral_shape:
        log(f"metadata: map declares {neutral_shape[0]} spawn groups and {neutral_shape[1]} camp difficulties")
    dota_creep_groups = creep_groups(tools, addon, map_name, neutral_shape) if neutrals == "binary" else None
    if neutrals == "inject":
        from . import live_neutrals
        # A base map runs itself in the temporary addon; an addon's map is
        # replaced by stock Dota's (its own units and scripts stay out).
        compositions = live_neutrals.capture_compositions(
            tools, neutral_shape, log=log, map_name="dota" if addon else map_name)
        dota_creep_groups = {
            "compositions": compositions,
            **neutral_lookups(tools, compositions, neutral_shape[1]),
        }
    extra = {"dota_creep_groups": dota_creep_groups} if dota_creep_groups else {}
    converted = converted_mapdata(groups, stats, camp_polygons)
    converted["data"].update(extra)
    write("mapdata.json", {"data": dict(groups, **extra)})
    write("mapdata_converted.json", converted, out)
    write("path_corner.json", paths)
    write("lanedata.json", paths)
    write("npc_dota_spawner.json", spawners)
    write("spawnerdata.json", spawners)
    write("riverflow.json", rivers)
    neutral = converted_mapdata({"npc_dota_neutral_spawner": groups.get("npc_dota_neutral_spawner", [])}, {}, [])
    write("neutral_camps.json", neutral["data"])
    save_images(out, grid, levels, ward_mask, entities)
    manifest = {
        "addon": addon, "map": map_name,
        "gridnavSource": grid["source"], "grid": worlddata(grid),
        "neutralCamps": len(groups.get("npc_dota_neutral_spawner", [])),
        "noWardPolygons": len(ward_polygons), "creepRoutes": len(paths["features"]),
        "riverFlowFeatures": len(rivers["features"]),
    }
    if "nativeGrid" in grid:
        manifest["nativeGrid"] = grid["nativeGrid"]
    if "navigationCell" in grid:
        manifest["navigationCell"] = grid["navigationCell"]
    if dota_creep_groups:
        manifest["dota_creep_groups"] = dota_creep_groups
    write("metadata.json", manifest, out)
    log(f"metadata: exported {out}")
    return out
