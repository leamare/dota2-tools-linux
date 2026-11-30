"""Neutral-camp compositions recovered from Dota's Windows server DLL.

The spawn routine's table is found through PE relocations to known unit
classnames, not through build-specific addresses. Standard library only.
"""
import struct
from pathlib import Path


UNIT_SLOTS = 5
GROUP_SIZE = UNIT_SLOTS * 8
# Structural safety limits, not expected game values. Reject corrupt headers
# before they can drive allocation or out-of-section arithmetic.
MAX_SPAWN_TYPES = 256
MAX_CAMP_TYPES = 64
ANCHORS = (
    (
        "npc_dota_neutral_kobold",
        "npc_dota_neutral_kobold",
        "npc_dota_neutral_kobold_tunneler",
        "npc_dota_neutral_kobold_taskmaster",
        None,
    ),
    (
        "npc_dota_neutral_gnoll_assassin",
        "npc_dota_neutral_gnoll_assassin",
        "npc_dota_neutral_gnoll_assassin",
        None,
        None,
    ),
    (
        "npc_dota_neutral_tadpole",
        "npc_dota_neutral_tadpole",
        "npc_dota_neutral_tadpole",
        None,
        None,
    ),
    (
        "npc_dota_neutral_harpy_scout",
        "npc_dota_neutral_harpy_scout",
        "npc_dota_neutral_harpy_storm",
        None,
        None,
    ),
)


class Pe64:
    def __init__(self, path):
        self.path = Path(path)
        self.data = self.path.read_bytes()
        if self.data[:2] != b"MZ":
            raise ValueError(f"{self.path}: not a PE binary")
        pe = struct.unpack_from("<I", self.data, 0x3c)[0]
        if self.data[pe:pe + 4] != b"PE\0\0":
            raise ValueError(f"{self.path}: invalid PE header")
        machine, count = struct.unpack_from("<HH", self.data, pe + 4)
        optional_size = struct.unpack_from("<H", self.data, pe + 20)[0]
        optional = pe + 24
        if machine != 0x8664 or struct.unpack_from("<H", self.data, optional)[0] != 0x20b:
            raise ValueError(f"{self.path}: not a PE32+ x86-64 binary")
        self.image_base = struct.unpack_from("<Q", self.data, optional + 24)[0]
        reloc_rva, reloc_size = struct.unpack_from("<II", self.data, optional + 112 + 5 * 8)
        self.sections = []
        for i in range(count):
            pos = optional + optional_size + i * 40
            name, virtual_size, address, size, offset = struct.unpack_from("<8sIIII", self.data, pos)
            self.sections.append((address, address + max(virtual_size, size), offset, size,
                                  name.rstrip(b"\0").decode("ascii", "replace")))
        self.relocations = set()
        end_rva = reloc_rva + reloc_size
        while reloc_rva < end_rva:
            offset = self.offset(reloc_rva, 8)
            page, size = struct.unpack_from("<II", self.data, offset)
            if size < 8 or size % 2:
                raise ValueError(f"{self.path}: malformed PE relocation block")
            for i in range((size - 8) // 2):
                entry = struct.unpack_from("<H", self.data, offset + 8 + i * 2)[0]
                if entry >> 12 == 10:  # IMAGE_REL_BASED_DIR64
                    self.relocations.add(page + (entry & 0xfff))
            reloc_rva += size
        self.data_relocations = [rva for rva in self.relocations
                                 if any(name == ".data" and start <= rva < end
                                        for start, end, _offset, _size, name in self.sections)]

    def offset(self, address, size=1):
        for start, end, offset, file_size, _name in self.sections:
            if start <= address and address + size <= end:
                if address - start + size > file_size:
                    break
                return offset + address - start
        raise ValueError(f"{self.path}: RVA 0x{address:x} has no file data")

    def bytes(self, address, size):
        offset = self.offset(address, size)
        return self.data[offset:offset + size]

    def uint32(self, address):
        return struct.unpack("<I", self.bytes(address, 4))[0]

    def uint64(self, address):
        return struct.unpack("<Q", self.bytes(address, 8))[0]

    def cstring(self, address):
        offset = self.offset(address)
        end = self.data.index(0, offset)
        return self.data[offset:end].decode("utf-8", "strict")

    def unit_name(self, address):
        if address not in self.relocations:
            if self.bytes(address, 8) != bytes(8):
                raise ValueError(f"{self.path}: unit slot at RVA 0x{address:x} has no relocation")
            return None
        name = self.cstring(self.uint64(address) - self.image_base)
        return name or None


def decode_table(pe, header, spawn_types, camp_types):
    """The table's own group count controls its layout; map metadata chooses
    how many difficulty blocks belong to this build."""
    if not 1 <= spawn_types <= MAX_SPAWN_TYPES or not 1 <= camp_types <= MAX_CAMP_TYPES:
        return None
    try:
        if pe.uint32(header) != spawn_types or pe.bytes(header + 4, 4) != bytes(4):
            return None
        pe.bytes(header, camp_types * (8 + (spawn_types + 1) * GROUP_SIZE))
    except ValueError:
        return None
    compositions = [None] + [[None] * camp_types for _ in range(spawn_types)]
    block_size = 8 + (spawn_types + 1) * GROUP_SIZE
    try:
        for camp_type in range(camp_types):
            block = header + camp_type * block_size
            if pe.uint32(block) != spawn_types or pe.bytes(block + 4, 4) != bytes(4):
                return None
            for spawn_type in range(1, spawn_types + 1):
                counts = {}
                group = block + 8 + (spawn_type - 1) * GROUP_SIZE
                for slot in range(UNIT_SLOTS):
                    name = pe.unit_name(group + slot * 8)
                    if name is not None:
                        if not name.startswith("npc_dota_neutral_"):
                            return None
                        counts[name] = counts.get(name, 0) + 1
                sentinel = block + 8 + spawn_types * GROUP_SIZE
                if any(pe.unit_name(sentinel + slot * 8) for slot in range(UNIT_SLOTS)):
                    return None
                compositions[spawn_type][camp_type] = counts
    except (ValueError, UnicodeError):
        return None
    return compositions


def locate_table(pe, minimum_spawn_types, camp_types):
    candidates = set()
    for anchor in ANCHORS:
        needle = anchor[0].encode() + b"\0"
        pos = pe.data.find(needle)
        while pos >= 0:
            address = rva_at_offset(pe, pos)
            for slot in pe.data_relocations:
                try:
                    if pe.uint64(slot) - pe.image_base != address:
                        continue
                    record = tuple(pe.unit_name(slot + i * 8) for i in range(UNIT_SLOTS))
                    stored_spawn_types = pe.uint32(slot - 8)
                except (ValueError, UnicodeError):
                    continue
                if record != anchor or not minimum_spawn_types <= stored_spawn_types <= MAX_SPAWN_TYPES:
                    continue
                if decode_table(pe, slot - 8, stored_spawn_types, camp_types) is not None:
                    candidates.add((slot - 8, stored_spawn_types))
            pos = pe.data.find(needle, pos + 1)
    if len(candidates) != 1:
        raise ValueError(f"{pe.path}: expected one compatible neutral-camp table, found {len(candidates)}")
    return candidates.pop()


def rva_at_offset(self, offset):
    for start, _end, file_offset, size, _name in self.sections:
        if file_offset <= offset < file_offset + size:
            return start + offset - file_offset
    raise ValueError(f"{self.path}: file offset 0x{offset:x} is not in a section")


def extract(path, valid_units=None, dimensions=None):
    """Compositions indexed by spawn type, then camp type.

    dimensions is (minimum spawn-group count, difficulty count), inferred from
    the selected map's spawners. The binary's own stored group count controls
    decoding and may exceed a map's deliberately restricted group range.
    combination is an empty dict. valid_units validates npc_units definitions.
    """
    if dimensions is None:
        raise ValueError("neutral-camp dimensions must come from map spawners")
    spawn_types, camp_types = dimensions
    if not 1 <= spawn_types <= MAX_SPAWN_TYPES or not 1 <= camp_types <= MAX_CAMP_TYPES:
        raise ValueError(f"invalid map-derived neutral-camp dimensions: {dimensions}")
    pe = Pe64(path)
    header, stored_spawn_types = locate_table(pe, spawn_types, camp_types)
    compositions = decode_table(pe, header, stored_spawn_types, camp_types)
    if compositions is None:
        raise ValueError(f"{pe.path}: invalid neutral-camp table")
    seen = {name for row in compositions[1:] for group in row if group for name in group}
    if valid_units is not None:
        for name in sorted(seen):
            definition = valid_units.get(name)
            if not isinstance(definition, dict):
                raise ValueError(f"{pe.path}: {name} is absent from npc_units")
            if str(definition.get("IsNeutralUnitType", "1")) != "1":
                raise ValueError(f"{pe.path}: {name} is not marked as a neutral unit")
    return compositions
