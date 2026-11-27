"""Pre-run script: no lotus-pool ambient water at mid.

npc_dota_lotus_pool spawns particles/world_fountain_of_life/fol_ambient.vpcf.
Its skinned pool surfaces have no valid unit snapshot in SFM, so the cyan
circle and basin arcs draw at world origin. Base-package resources win over
same-path addon overrides, so the render-only map's lotus entities point to
an empty particle under a distinct, same-length name instead. References are
found in both plain map data and decompiled entity lumps, then replaced inside
plain or compressed resources as needed.
"""
import re

from dota2tools import core, mapinfo
from dota2tools.prerun import flies

ROOT = "particles/world_fountain_of_life/fol_ambient.vpcf"
LOTUS = re.compile(r"particles/world_fountain_of_life/[\w/\-.]+\.vpcf")


def empty_name(name):
    """A same-length, distinct particle path in the lotus effect's folder."""
    parent, _, base = name.rpartition("/")
    if len(base) < 5:
        raise ValueError(f"fountain: cannot make an empty alias for {name}")
    return f"{parent}/nil_{base[4:]}"


def run(ctx):
    pkg = mapinfo.map_package(ctx.tools, ctx.addon, ctx.map)
    vmap = f"maps/{ctx.map}.vmap_c"
    used = {}
    for rel in core.vpk_list(pkg):
        if rel != vmap and not rel.endswith(".vents_c"):
            continue
        data = core.vpk_read(pkg, rel) or b""
        names = {m.decode() for m in re.findall(LOTUS.pattern.encode(), data)}
        if rel.endswith(".vents_c"):
            names.update(LOTUS.findall(mapinfo.s2v_text(data, ".vents_c")))
        if names:
            used[rel] = names
    if not used:
        ctx.log(f"fountain: {ctx.map} has no lotus ambient")
        return
    aliases = {}
    for name in sorted({name for names in used.values() for name in names}):
        alias = aliases[name] = empty_name(name)
        ctx.write(alias, flies.EMPTY)
        ctx.compile([alias])
    lumps = 0
    for rel, names in used.items():
        for name in names:
            ctx.rename_in_map(rel, name.encode(), aliases[name].encode())
        lumps += rel.endswith(".vents_c")
    detail = f"{lumps} entity lumps" if lumps else "no entity lumps"
    ctx.log(f"fountain: {len(aliases)} lotus ambient resources redirected to empty render-only particles ({detail})")
