"""Pre-run script: restore the terrain's primary riverbed paint at mid.

Custom Dota terrains inherit the same mid and Roshan-approach paint defects,
but express them with each terrain's own textures. For every non-default
riverbed material, measure its dominant upper paint layer across the map and
restore that layer inside the guarded regions. Isolated dark vertex tints next
to clean riverbed are lifted as well; broad terrain shading and tint alpha stay
unchanged. Geometry and materials are not replaced.

Default Dota is excluded: its broader mid paint stays intact. The separate
riverbed pre-run handles its guarded stray tile through the map source.

Options (render.river_paint): "regions" ([{"name", "rect": [x0, x1, y0, y1],
"feather"}...]), "max_height" (default 8), "feather" (default 128),
"primary_layer" (1..3, otherwise measured), and "tint_radius" (default 160).
Set "regions" to [] to disable the edits while keeping the script listed.
"stray_ground_rects" guards the separate coplanar-ground repair (default: the
one duplicated ground square north of mid's southern Radiant stairs).
"""
import re

from dota2tools import mapinfo, meshopt

REGIONS = [
    {"name": "mid", "rect": [-1600.0, 400.0, -1200.0, 900.0]},
    {"name": "roshan_approach", "rect": [-4500.0, -1000.0, 900.0, 3000.0]},
]
STRAY_GROUND_RECTS = [[-960.0, -768.0, -128.0, 64.0]]
DEFAULT_RIVERBEDS = frozenset((
    "materials/blends/mod_radiant_riverbed_path_000.vmat",
    "materials/blends/mod_dire_riverbed_path_000.vmat",
))
STRIDE = 36
TINT = 24
PAINT = 28


def _edit_vertices(raw, positions, regions, primary, max_height, default_feather, selected=None,
                   stride=STRIDE, paint=PAINT, tint=TINT, tint_radius=160.0):
    import numpy as np
    vertices = np.frombuffer(raw, np.uint8).reshape(-1, stride).copy()
    original = vertices.copy()
    changed_regions = []
    P = positions
    wanted = np.zeros(3, np.float32)
    wanted[primary - 1] = 1.0
    for region in regions:
        x0, x1, y0, y1 = [float(v) for v in region["rect"]]
        feather = float(region.get("feather", default_feather))
        mask = ((P[:, 0] >= x0) & (P[:, 0] <= x1) & (P[:, 1] >= y0) & (P[:, 1] <= y1)
                & (P[:, 2] <= max_height))
        if selected is not None:
            mask &= selected
        if not np.any(mask):
            continue
        distance = np.minimum.reduce((P[:, 0] - x0, x1 - P[:, 0], P[:, 1] - y0, y1 - P[:, 1]))
        alpha = np.clip(distance / max(1.0, feather), 0.0, 1.0)
        W = vertices[:, paint:paint + 3].astype(np.float32) / 255.0
        delta = np.max(np.abs(W - wanted), axis=1)
        active = mask & (delta > 0.02)
        indices = np.flatnonzero(active)
        if len(indices):
            blended = W[indices] * (1.0 - alpha[indices, None]) + wanted * alpha[indices, None]
            vertices[indices, paint:paint + 3] = np.clip(np.rint(blended * 255.0), 0, 255).astype(np.uint8)

        C = original[:, tint:tint + 3].astype(np.float32) / 255.0
        brightness = C.mean(axis=1)
        nearby = ((P[:, 0] >= x0 - tint_radius) & (P[:, 0] <= x1 + tint_radius)
                  & (P[:, 1] >= y0 - tint_radius) & (P[:, 1] <= y1 + tint_radius)
                  & (P[:, 2] <= max_height) & (brightness >= 0.90) & (delta <= 0.05))
        if selected is not None:
            nearby &= selected
        donors = np.flatnonzero(nearby)
        tint_indices = []
        tint_targets = []
        for i in np.flatnonzero(active & (brightness < 0.82)):
            if not len(donors):
                break
            d2 = ((P[donors, :2] - P[i, :2]) ** 2).sum(axis=1)
            near = np.flatnonzero(d2 <= tint_radius ** 2)
            if not len(near):
                continue
            closest = near[np.argsort(d2[near])[:16]]
            target = np.median(C[donors[closest]], axis=0)
            if target.mean() - brightness[i] >= 0.18:
                tint_indices.append(i)
                tint_targets.append(target)
        if tint_indices:
            indices = np.asarray(tint_indices, np.int64)
            target = np.asarray(tint_targets, np.float32)
            blended = C[indices] * (1.0 - alpha[indices, None]) + target * alpha[indices, None]
            vertices[indices, tint:tint + 3] = np.clip(np.rint(blended * 255.0), 0, 255).astype(np.uint8)
        if np.any(vertices[mask] != original[mask]):
            changed_regions.append(region.get("name", "region"))
    raw[:] = vertices.tobytes()
    changed = np.any(vertices != original, axis=1)
    return changed_regions, changed


def _decode_layout(data, P, streams):
    """Decode the two packed river vertex layouts used by Dota terrains."""
    import numpy as np
    _entry, start, size = meshopt.resource_block(data, b"MVTX")
    payload = data[start:start + size]
    for stride, paint, tint in ((36, 28, 24), (32, 24, 20)):
        try:
            decoded, offsets = meshopt.decode(payload, len(P), stride)
        except ValueError:
            continue
        if offsets[-1] != len(payload) - stride - stride // 4:
            continue
        V = np.frombuffer(decoded, np.uint8).reshape(-1, stride)
        if np.array_equal(V[:, :12].view("<f4"), P) and \
                np.array_equal(V[:, paint:paint + 4], np.rint(streams["texcoord$1"] * 255).astype(np.uint8)) and \
                np.array_equal(V[:, tint:tint + 4], np.rint(streams["texcoord$3"] * 255).astype(np.uint8)):
            return decoded, stride, paint, tint
    raise ValueError("unsupported river vertex layout")


def _decode_geometry(data, P):
    """Decode packed positions without assuming a material's paint streams."""
    import numpy as np
    _entry, start, size = meshopt.resource_block(data, b"MVTX")
    payload = data[start:start + size]
    for stride in (36, 32):
        try:
            decoded, offsets = meshopt.decode(payload, len(P), stride)
        except ValueError:
            continue
        if offsets[-1] == len(payload) - stride - stride // 4 and \
                np.array_equal(np.frombuffer(decoded, np.uint8).reshape(-1, stride)[:, :12].view("<f4"), P):
            return stride
    raise ValueError("unsupported ground vertex layout")


def _lower_stray_ground(ctx, models, river_points, materials):
    """Hide a coplanar multiblend ground face only where riverbed covers it."""
    import numpy as np
    rects = ctx.options.get("stray_ground_rects", STRAY_GROUND_RECTS)
    if not rects or not river_points:
        return
    points = {np.asarray(p, dtype="<f4").tobytes() for p in river_points}
    for rel, data in models.items():
        if "_agg_merge_" not in rel or "riverbed" in rel.lower():
            continue
        names = sorted({n.decode() for n in re.findall(rb"(?:maps|materials)/[\w/\-.]+\.vmat", data)
                        if b"riverbed" not in n.lower()})
        for name in names:
            if name not in materials:
                m = mapinfo.material(ctx.tools, ctx.addon, ctx.map, name)
                materials[name] = m if m and m["shader"].startswith("multiblend") else None
        names = [name for name in names if materials[name]]
        if not names:
            continue
        streams, _triangles, indices = mapinfo.decompile_streams(data, unique=True, with_indices=True)
        P = streams.get("position$0")
        if P is None or not len(P) or "position$0" not in indices:
            continue
        textured = mapinfo.decompile_textured(data)
        selected = np.zeros(len(P), bool)
        if textured:
            for _cornerP, _N, _UV, sets in textured[:1]:
                for mat, tris in sets:
                    if mat not in names:
                        continue
                    for tri in tris:
                        corners = np.asarray(tri, np.int64)
                        vertices = indices["position$0"][corners]
                        Q = P[vertices]
                        if not np.all(np.isfinite(Q)):
                            continue
                        inside = np.zeros(len(Q), bool)
                        for x0, x1, y0, y1 in rects:
                            inside |= ((Q[:, 0] >= x0) & (Q[:, 0] <= x1)
                                       & (Q[:, 1] >= y0) & (Q[:, 1] <= y1))
                        if np.all(inside) and all(np.asarray(p, dtype="<f4").tobytes() in points for p in Q):
                            selected[vertices] = True
        if not np.any(selected):
            continue
        try:
            stride = _decode_geometry(data, P)
        except ValueError as exc:
            ctx.log(f"river_paint: {rel}: {exc}; ground unchanged")
            continue

        def transform(current, P=P, selected=selected, stride=stride, rel=rel):
            def edit(raw):
                V = np.frombuffer(raw, np.uint8).reshape(-1, stride)
                Z = V[:, 8:12].copy()
                Z.view("<f4")[:, 0][selected] -= 1.0
                V[:, 8:12] = Z
            try:
                edited, changed = meshopt.rewrite_resource(current, len(P), stride, edit)
            except ValueError as exc:
                ctx.log(f"river_paint: {rel}: {exc}; ground unchanged")
                return current
            if changed:
                ctx.log(f"river_paint: {rel}: lowered {changed} river-covered ground vertices by 1 unit")
            return edited

        ctx.edit_resource(rel, transform)


def run(ctx):
    import numpy as np
    regions = ctx.options.get("regions", REGIONS)
    max_height = float(ctx.options.get("max_height", 8.0))
    feather = float(ctx.options.get("feather", 128.0))
    tint_radius = float(ctx.options.get("tint_radius", 160.0))
    override = int(ctx.options.get("primary_layer", 0))
    if override and override not in (1, 2, 3):
        raise SystemExit("river_paint: primary_layer must be 1, 2 or 3")
    models = mapinfo.world_models(ctx.tools, ctx.addon, ctx.map)
    material_sets = {}
    materials = {}
    for rel, data in models.items():
        names = sorted({n.decode() for n in re.findall(rb"(?:maps|materials)/[\w/\-.]+\.vmat", data)
                        if b"riverbed" in n.lower()} - DEFAULT_RIVERBEDS)
        names = [name for name in names if name not in materials or materials[name]]
        for name in names:
            if name not in materials:
                m = mapinfo.material(ctx.tools, ctx.addon, ctx.map, name)
                materials[name] = m if m and m["shader"].startswith("multiblend") else None
        names = [name for name in names if materials[name]]
        if names:
            material_sets[rel] = names

    totals = {}
    for rel, names in material_sets.items():
        if "_agg_merge_" not in rel or len(names) != 1:
            continue
        streams, _ = mapinfo.decompile_streams(models[rel], unique=True)
        W = streams.get("texcoord$1")
        if W is None or not len(W):
            continue
        total, count = totals.get(names[0], (np.zeros(3), 0))
        totals[names[0]] = (total + W[:, :3].sum(axis=0), count + len(W))
    primary = {}
    for name, (total, count) in totals.items():
        if count >= 32 and total.max() / count >= 0.05:
            primary[name] = int(np.argmax(total)) + 1

    river_points = []
    for rel, names in material_sets.items():
        if "_agg_merge_" not in rel:
            continue
        data = models[rel]
        streams, _triangles, indices = mapinfo.decompile_streams(data, unique=True, with_indices=True)
        P = streams.get("position$0")
        W = streams.get("texcoord$1")
        if P is None or W is None or "texcoord$3" not in streams:
            continue
        river_points.extend(P)
        if not regions:
            continue
        for name in names:
            if name not in primary and len(W) >= 32 and W[:, :3].mean(axis=0).max() >= 0.05:
                primary[name] = int(np.argmax(W[:, :3].mean(axis=0))) + 1
        layers = {override or primary.get(name, 0) for name in names}
        layers.discard(0)
        if len(layers) != 1:
            continue
        selected = np.zeros(len(P), bool)
        textured = mapinfo.decompile_textured(data)
        if textured and "position$0" in indices:
            for _cornerP, _N, _UV, sets in textured[:1]:
                for mat, tris in sets:
                    if mat not in names or not tris:
                        continue
                    corners = np.asarray(tris, np.int64).ravel()
                    selected[indices["position$0"][corners]] = True
        if not np.any(selected):
            continue
        try:
            _decoded, stride, paint, tint = _decode_layout(data, P, streams)
        except ValueError as exc:
            ctx.log(f"river_paint: {rel}: {exc}; unchanged")
            continue
        layer = layers.pop()
        material_name = ", ".join(names)

        def transform(current, P=P, layer=layer, material_name=material_name,
                      selected=selected, stride=stride, paint=paint, tint=tint):
            result = {}

            def edit(raw):
                names, changed = _edit_vertices(raw, P, regions, layer, max_height, feather, selected,
                                                stride, paint, tint, tint_radius)
                result["names"] = names
                result["count"] = int(np.count_nonzero(changed))

            try:
                edited, changed = meshopt.rewrite_resource(current, len(P), stride, edit)
            except ValueError as exc:
                ctx.log(f"river_paint: {material_name}: {exc}; unchanged")
                return current
            if changed:
                ctx.log(f"river_paint: {material_name}: primary layer {layer}, {result.get('names', [])}, "
                        f"{changed} vertices; geometry and materials preserved")
            return edited

        ctx.edit_resource(rel, transform)

    _lower_stray_ground(ctx, models, river_points, materials)
