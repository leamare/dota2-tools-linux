"""Structural edits to binary KV3 v5 resources without changing their shape."""
import struct

from . import mapinfo, meshopt


class StringRef:
    __slots__ = ("value", "position")

    def __init__(self, value, position):
        self.value = value
        self.position = position

    def __repr__(self):
        return repr(self.value)


class _Lane:
    def __init__(self, data, start, end):
        self.data = data
        self.start = self.pos = start
        self.end = end
        if start < 0 or end < start or end > len(data):
            raise ValueError("invalid KV3 lane")

    def read(self, size):
        if self.pos + size > self.end:
            raise ValueError("KV3 lane exhausted")
        at = self.pos
        self.pos += size
        return at


def _align(value, alignment):
    return (value + alignment - 1) & ~(alignment - 1)


class Document:
    """A parsed KV3 v5 document; string values retain their buffer positions."""
    def __init__(self, header, raw1, raw2):
        self.header = header
        self.raw1 = bytearray(raw1)
        self.raw2 = bytearray(raw2)
        counts = struct.unpack_from("<IIII", header, 28)
        self.count1, self.count4, self.count8, count_types = counts
        count2 = struct.unpack_from("<I", header, 64)[0]
        self.block_count = struct.unpack_from("<I", header, 56)[0]
        c1, c2, c4, c8 = struct.unpack_from("<IIII", header, 88)
        object_count = struct.unpack_from("<I", header, 108)[0]

        at = 0
        a1 = _Lane(self.raw1, at, at + self.count1)
        at = _align(a1.end, 2)
        a2 = _Lane(self.raw1, at, at + count2 * 2)
        at = _align(a2.end, 4)
        a4 = _Lane(self.raw1, at, at + self.count4 * 4)
        at = _align(a4.end, 8)
        a8 = _Lane(self.raw1, at, at + self.count8 * 8)
        self.aux = {1: a1, 2: a2, 4: a4, 8: a8}

        at = a4.start
        string_count = struct.unpack_from("<I", self.raw1, at)[0]
        a4.read(4)
        self.strings = []
        pos = a1.start
        for _index in range(string_count):
            end = self.raw1.index(0, pos, a1.end)
            self.strings.append(bytes(self.raw1[pos:end]).decode("utf-8", "surrogateescape"))
            pos = end + 1
        a1.pos = pos

        self.object_lengths = _Lane(self.raw2, 0, object_count * 4)
        at = self.object_lengths.end
        lanes = {}
        for width, count in ((1, c1), (2, c2), (4, c4), (8, c8)):
            at = _align(at, width)
            lanes[width] = _Lane(self.raw2, at, at + count * width)
            at = lanes[width].end
        self.main = lanes
        self.types = _Lane(self.raw2, at, at + count_types)
        self.changed = 0
        self.blobs = 0

    def _string(self, index):
        return self.strings[index] if 0 <= index < len(self.strings) else ""

    def _type(self):
        at = self.types.read(1)
        value = self.raw2[at]
        if value & 0x80:
            self.types.read(1)
        if value & 0x40:
            self.types.read(1)
        return value & 0x3F

    @staticmethod
    def _scalar(lane, fmt, size):
        at = lane.read(size)
        return struct.unpack_from("<" + fmt, lane.data, at)[0]

    def _length(self, lane):
        return self._scalar(lane, "I", 4)

    def _value(self, kind, lane):
        constants = {1: None, 13: True, 14: False, 15: 0, 16: 1, 17: 0.0, 18: 1.0, 26: 0, 27: 1}
        if kind in constants:
            return constants[kind]
        if kind in (2, 22, 23):
            return self._scalar(lane[1], "b" if kind == 22 else "B", 1)
        if kind in (20, 21):
            return self._scalar(lane[2], "h" if kind == 20 else "H", 2)
        if kind in (11, 12, 19):
            return self._scalar(lane[4], {11: "i", 12: "I", 19: "f"}[kind], 4)
        if kind in (3, 4, 5):
            return self._scalar(lane[8], {3: "q", 4: "Q", 5: "d"}[kind], 8)
        if kind == 6:
            at = self.main[4].read(4)
            index = struct.unpack_from("<I", self.raw2, at)[0]
            return StringRef(self._string(index), at)
        if kind == 7:
            self.blobs += 1
            return None
        if kind == 8:
            count = self._length(self.main[4])
            return [self._value(self._type(), self.main) for _ in range(count)]
        if kind in (10, 24, 25):
            count = self._length(self.main[4]) if kind == 10 else self._scalar(self.main[1], "B", 1)
            subtype = self._type()
            element_lane = self.aux if kind == 25 else self.main
            packed = {2: ("B", 1), 22: ("b", 1), 23: ("B", 1), 20: ("h", 2), 21: ("H", 2),
                      11: ("i", 4), 12: ("I", 4), 19: ("f", 4), 3: ("q", 8), 4: ("Q", 8), 5: ("d", 8)}
            if subtype in packed:
                fmt, width = packed[subtype]
                at = element_lane[width].read(count * width)
                values = list(struct.unpack_from("<" + fmt * count, element_lane[width].data, at))
                return [bool(v) for v in values] if subtype == 2 else values
            return [self._value(subtype, element_lane) for _ in range(count)]
        if kind == 9:
            count = self._length(self.object_lengths)
            out = {}
            for _index in range(count):
                subtype = self._type()
                name = self._string(self._length(self.main[4]))
                out[name] = self._value(subtype, self.main)
            return out
        raise ValueError(f"unknown KV3 node type {kind}")

    def parse(self):
        root = self._value(self._type(), self.main)
        lanes = [*self.main.values(), *self.aux.values(), self.object_lengths, self.types]
        if any(lane.pos != lane.end for lane in lanes):
            raise ValueError("KV3 parse did not consume every lane")
        if self.blobs != self.block_count:
            raise ValueError("KV3 binary blob count mismatch")
        return root

    def set_string(self, ref, value, expected=None):
        if not isinstance(ref, StringRef):
            raise ValueError("selected KV3 value is not a string")
        if expected is not None and ref.value != expected:
            raise ValueError(f"KV3 string is {ref.value!r}, expected {expected!r}")
        if ref.value == value:
            return False
        try:
            index = self.strings.index(value)
        except ValueError as exc:
            raise ValueError(f"KV3 string table has no {value!r}") from exc
        struct.pack_into("<I", self.raw2, ref.position, index)
        self.changed += 1
        return True


def _decompress(method, source, expected):
    import ctypes
    if method == 1:
        return mapinfo._lz4_block(source, expected)
    if method != 2:
        raise ValueError(f"unsupported KV3 compression method {method}")
    lib = mapinfo._zstd_library()
    buf = ctypes.create_string_buffer(max(1, expected))
    got = lib.ZSTD_decompress(buf, expected, ctypes.c_char_p(source), len(source))
    if lib.ZSTD_isError(got) or got != expected:
        raise ValueError("KV3 zstd buffer could not be read")
    return buf.raw[:got]


def _compress(method, raw):
    import ctypes
    if method == 1:
        return mapinfo._lz4_literal(raw)
    lib = mapinfo._zstd_library()
    bound = lib.ZSTD_compressBound(len(raw))
    buf = ctypes.create_string_buffer(bound)
    got = lib.ZSTD_compress(buf, bound, ctypes.c_char_p(bytes(raw)), len(raw), 3)
    if lib.ZSTD_isError(got):
        raise ValueError("KV3 zstd buffer could not be written")
    return buf.raw[:got]


def rewrite(data, editor):
    """Rewrite a compiled KV3 v5 DATA block through editor(root, document).

    Only string references already present in the string table may be changed.
    Returns (resource bytes, changed string count).
    """
    _entry, start, size = meshopt.resource_block(data, b"DATA")
    block = data[start:start + size]
    if len(block) < 124 or struct.unpack_from("<I", block, 0)[0] != 0x4B563305:
        raise ValueError("expected binary KV3 v5")
    method = struct.unpack_from("<I", block, 20)[0]
    raw_sizes = struct.unpack_from("<II", block, 72)[0], struct.unpack_from("<II", block, 80)[0]
    compressed_sizes = struct.unpack_from("<II", block, 76)[0], struct.unpack_from("<II", block, 84)[0]
    pos = 120
    compressed = []
    for size_here in compressed_sizes:
        compressed.append(block[pos:pos + size_here])
        if len(compressed[-1]) != size_here:
            raise ValueError("truncated KV3 buffer")
        pos += size_here
    raw1, raw2 = [_decompress(method, source, expected)
                  for source, expected in zip(compressed, raw_sizes)]
    document = Document(block[:120], raw1, raw2)
    root = document.parse()
    editor(root, document)
    if not document.changed:
        return data, 0
    check = Document(block[:120], document.raw1, document.raw2)
    check.parse()
    encoded = [_compress(method, raw) for raw in (document.raw1, document.raw2)]
    tail = block[pos:]
    header = bytearray(block[:120])
    struct.pack_into("<I", header, 76, len(encoded[0]))
    struct.pack_into("<I", header, 84, len(encoded[1]))
    struct.pack_into("<I", header, 52, sum(map(len, encoded)) + max(len(tail) - 4, 0))
    rebuilt = bytes(header + encoded[0] + encoded[1] + tail)
    return meshopt.replace_resource_block(data, b"DATA", rebuilt), document.changed
