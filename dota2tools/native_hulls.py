"""Fixed unit hull sizes from Dota's Windows server DLL.

BoundsHullName's native parser compares each name and writes float bounds.
Instruction signatures and field stores are validated; no numeric size table
or build-specific address is duplicated here. Standard library only.
"""
import struct

from .neutral_camps import Pe64


HULL_NAMES = (
    "DOTA_HULL_SIZE_SMALL",
    "DOTA_HULL_SIZE_REGULAR",
    "DOTA_HULL_SIZE_HERO",
    "DOTA_HULL_SIZE_SIEGE",
    "DOTA_HULL_SIZE_HUGE",
    "DOTA_HULL_SIZE_FILLER",
    "DOTA_HULL_SIZE_BARRACKS",
    "DOTA_HULL_SIZE_TOWER",
    "DOTA_HULL_SIZE_BUILDING",
)


def float32(bits):
    return struct.unpack("<f", struct.pack("<I", bits))[0]


def stored_float(pe, address):
    """The first direct float write at a validated hull-name jump target."""
    code = pe.bytes(address, 15)
    if code[:2] in (b"\x89\x87", b"\xc7\x87"):
        return float32(struct.unpack_from("<I", code, 6)[0])
    if code[:3] in (b"\x48\x89\x87", b"\x48\xc7\x87"):
        return float32(struct.unpack_from("<I", code, 7)[0])
    if code[:3] == b"\x44\x89\xaf":
        return 0.0
    raise ValueError(f"{pe.path}: hull-name target does not write a float at RVA 0x{address:x}")


def extract(path):
    """Map every supported BoundsHullName to its native collision radius."""
    pe = Pe64(path)
    addresses = {}
    for hull in HULL_NAMES:
        needle = hull.encode() + b"\0"
        pos = pe.data.find(needle)
        if pos < 0 or pe.data.find(needle, pos + 1) >= 0:
            raise ValueError(f"{pe.path}: expected one native string for {hull}")
        addresses[hull] = _rva_at_offset(pe, pos)
    reverse = {value: key for key, value in addresses.items()}
    found = {}
    references = 0
    for start, _end, offset, size, name in pe.sections:
        if name != ".text":
            continue
        code = pe.data[offset:offset + size]
        for pos in range(len(code) - 16):
            if code[pos:pos + 3] != b"\x48\x8d\x15":
                continue
            address = start + pos
            target = address + 7 + struct.unpack_from("<i", code, pos + 3)[0]
            hull = reverse.get(target)
            if hull is None:
                continue
            references += 1
            if code[pos + 7:pos + 10] != b"\x48\x3b\xda":
                raise ValueError(f"{pe.path}: unsupported comparison for {hull}")
            if code[pos + 10:pos + 12] == b"\x0f\x84":
                branch = address + 16
                bounds = branch + struct.unpack_from("<i", code, pos + 12)[0]
            elif code[pos + 10] == 0x74:
                branch = address + 12
                bounds = branch + struct.unpack_from("<b", code, pos + 11)[0]
            else:
                raise ValueError(f"{pe.path}: unsupported comparison branch for {hull}")
            radius = stored_float(pe, bounds)
            if radius < 0 or hull in found and found[hull] != radius:
                raise ValueError(f"{pe.path}: inconsistent native hull {hull}")
            found[hull] = radius
    missing = set(HULL_NAMES) - set(found)
    if missing or references != len(HULL_NAMES):
        raise ValueError(f"{pe.path}: could not decode native hull sizes: {sorted(missing)}")
    return found


def _rva_at_offset(pe, offset):
    for start, _end, file_offset, size, _name in pe.sections:
        if file_offset <= offset < file_offset + size:
            return start + offset - file_offset
    raise ValueError(f"{pe.path}: file offset 0x{offset:x} is not in a section")
