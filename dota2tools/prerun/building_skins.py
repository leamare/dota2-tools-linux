"""Pre-run script: faction-correct twin gates and outposts.

The stock entity lumps leave both gates and both outposts on material group
zero. Select the existing model groups per entity instead of replacing model
or material resources globally. Positions and classnames guard the edit, so
unrelated entities and maps without Dota's standard buildings stay unchanged.

Only binary KV3 string references are changed; the render-only map copy keeps
its original entities, geometry, and resource layout. Remove this script from
render.prerun to restore the shipped skins.
"""

from dota2tools import core, kv3, mapinfo

GATE = "models/props_gameplay/team_portal/team_portal.vmdl"
OUTPOST = "models/props_structures/outpost.vmdl"
TARGETS = (
    {"name": "north gate", "classname": "npc_dota_unit_twin_gate", "model": GATE,
     "origin": (-2828.644775, 8462.505859, 248.049316), "skin": "1"},
    {"name": "south gate", "classname": "npc_dota_unit_twin_gate", "model": GATE,
     "origin": (2802.046143, -8448.815430, 250.846802), "skin": "0"},
    {"name": "south outpost", "classname": "npc_dota_watch_tower", "model": OUTPOST,
     "origin": (-4096.0, -447.999298, 256.0), "skin": "1"},
    {"name": "north outpost", "classname": "npc_dota_watch_tower", "model": OUTPOST,
     "origin": (3392.0, -448.000702, 256.0), "skin": "2"},
)


def _plain(value):
    return value.value if isinstance(value, kv3.StringRef) else value


def _matches(values, target, tolerance):
    if _plain(values.get("classname")) != target["classname"] or \
            _plain(values.get("model")) != target["model"]:
        return False
    origin = values.get("origin")
    return isinstance(origin, list) and len(origin) == 3 and \
        all(abs(float(a) - b) <= tolerance for a, b in zip(origin, target["origin"]))


def edit_lump(data, tolerance=4.0):
    """Return (edited lump, changed refs, matched target names)."""
    matched = set()

    def edit(root, document):
        def walk(value):
            if isinstance(value, dict):
                for index, target in enumerate(TARGETS):
                    if _matches(value, target, tolerance):
                        matched.add(target["name"])
                        document.set_string(value.get("skin"), target["skin"])
                for child in value.values():
                    walk(child)
            elif isinstance(value, list):
                for child in value:
                    walk(child)
        walk(root)

    edited, changed = kv3.rewrite(data, edit)
    return edited, changed, matched


def run(ctx):
    tolerance = float(ctx.options.get("tolerance", 4.0))
    pkg = mapinfo.map_package(ctx.tools, ctx.addon, ctx.map)
    matched = set()
    changed = 0
    for rel in core.vpk_list(pkg):
        if not rel.endswith(".vents_c"):
            continue
        data = core.vpk_read(pkg, rel)
        if not data:
            continue
        try:
            edited, count, found = edit_lump(data, tolerance)
        except ValueError as exc:
            ctx.log(f"building_skins: {rel}: {exc}; unchanged")
            continue
        matched.update(found)
        if count:
            def transform(current, rel=rel):
                try:
                    return edit_lump(current, tolerance)[0]
                except ValueError as exc:
                    ctx.log(f"building_skins: {rel}: {exc}; unchanged")
                    return current
            ctx.edit_resource(rel, transform)
            changed += count
    if changed:
        ctx.log(f"building_skins: {changed} entities corrected; south gate and already-correct skins unchanged")
    elif matched:
        ctx.log("building_skins: all matched buildings already have their faction skins")
