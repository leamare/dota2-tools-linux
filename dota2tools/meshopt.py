"""Source 2's meshoptimizer v1 vertex buffers, without native dependencies.

Only changed vertex blocks are re-encoded, using literal delta planes. The
original compressed blocks elsewhere and the buffer's initial-vertex/channel
tail remain untouched.
"""
import struct


def _take(data, pos, size):
    if pos < 0 or size < 0 or pos + size > len(data):
        raise ValueError("truncated meshoptimizer vertex buffer")
    return data[pos:pos + size], pos + size


def _byte_group(data, pos, bits):
    if bits == 0:
        return bytes(16), pos
    if bits == 8:
        return _take(data, pos, 16)
    control_size = bits * 2
    control, cursor = _take(data, pos, control_size)
    shifts = range(8) if bits == 1 else range(8 - bits, -1, -bits)
    escape = (1 << bits) - 1
    out = bytearray()
    for byte in control:
        for shift in shifts:
            value = (byte >> shift) & escape
            if value == escape:
                encoded, cursor = _take(data, cursor, 1)
                value = encoded[0]
            out.append(value)
    return bytes(out), cursor


def _bytes(data, pos, count, control=0):
    aligned = (count + 15) & ~15
    header_size = (aligned // 16 + 3) // 4
    header, pos = _take(data, pos, header_size)
    out = bytearray()
    for group in range(aligned // 16):
        selector = (header[group // 4] >> ((group % 4) * 2)) & 3
        values, pos = _byte_group(data, pos, (0, 1, 2, 4, 8)[control + selector])
        out += values
    return bytes(out[:count]), pos


def block_size(stride):
    if stride <= 0 or stride > 256 or stride % 4:
        raise ValueError("meshoptimizer vertex stride must be a multiple of 4, at most 256")
    return min(256, (8192 // stride) & ~15)


def _vertex_block(data, pos, count, stride, previous, channels):
    control, pos = _take(data, pos, stride // 4)
    out = bytearray(count * stride)
    for k in range(0, stride, 4):
        planes = []
        for j in range(4):
            selector = (control[k // 4] >> (j * 2)) & 3
            if selector == 3:
                plane, pos = _take(data, pos, count)
            elif selector == 2:
                plane = bytes(count)
            else:
                plane, pos = _bytes(data, pos, count, selector)
            planes.append(plane)
        channel = channels[k // 4]
        kind = channel & 3
        if kind == 3:
            raise ValueError("invalid meshoptimizer channel")
        width = (1, 2, 4)[kind]
        mask = (1 << (width * 8)) - 1
        for sub in range(0, 4, width):
            p = int.from_bytes(previous[k + sub:k + sub + width], "little")
            for i in range(count):
                value = planes[sub][i]
                for j in range(1, width):
                    value |= planes[sub + j][i] << (8 * j)
                if kind == 2:
                    rotation = (32 - (channel >> 4)) & 31
                    value = (((value << rotation) | (value >> ((32 - rotation) & 31))) & mask) ^ p
                else:
                    value = (((0 - (value & 1)) ^ (value >> 1)) + p) & mask
                at = i * stride + k + sub
                out[at:at + width] = value.to_bytes(width, "little")
                p = value
    return bytes(out), pos, out[-stride:]


def decode(data, count, stride):
    """Decode `count` vertices; return (bytes, compressed block offsets)."""
    if not data or data[0] != 0xA1:
        raise ValueError("not a meshoptimizer v1 vertex buffer")
    tail_size = stride + stride // 4
    if len(data) < tail_size + 1:
        raise ValueError("truncated meshoptimizer tail")
    previous = data[-tail_size:-stride // 4]
    channels = data[-stride // 4:]
    step = block_size(stride)
    pos = 1
    offsets = []
    out = bytearray()
    while len(out) < count * stride:
        offsets.append(pos)
        count_here = min(step, count - len(out) // stride)
        block, pos, previous = _vertex_block(data, pos, count_here, stride, previous, channels)
        out += block
    offsets.append(pos)
    return bytes(out), offsets


def literal_block(vertices, previous, channels, stride):
    """Encode one block with literal delta planes (control selector 3)."""
    out = bytearray([255] * (stride // 4))
    for k in range(stride):
        channel = channels[k // 4]
        kind = channel & 3
        width = (1, 2, 4)[kind]
        k0 = k & ~(width - 1)
        shift = (k & (width - 1)) * 8
        mask = (1 << (width * 8)) - 1
        sign = 1 << (width * 8 - 1)
        p = int.from_bytes(previous[k0:k0 + width], "little")
        plane = bytearray()
        for i in range(0, len(vertices), stride):
            value = int.from_bytes(vertices[i + k0:i + k0 + width], "little")
            if kind == 2:
                delta = value ^ p
                rotation = channel >> 4
                delta = ((delta << rotation) | (delta >> ((32 - rotation) & 31))) & mask
            else:
                delta = (value - p) & mask
                delta = ((delta << 1) ^ (mask if delta & sign else 0)) & mask
            plane.append((delta >> shift) & 255)
            p = value
        out += plane
    return bytes(out)


def rewrite(data, count, stride, edit):
    """Rewrite a compressed vertex buffer through edit(bytearray).

    Unchanged vertices must survive byte-for-byte. Blocks after the last edit
    stay compressed exactly as supplied, except when needed to restore the
    delta-chain state at the junction.
    """
    original, offsets = decode(data, count, stride)
    raw = bytearray(original)
    edit(raw)
    if raw == original:
        return data, 0
    step = block_size(stride)
    changed = [i for i in range(count) if raw[i * stride:(i + 1) * stride] != original[i * stride:(i + 1) * stride]]
    first = changed[0] // step
    last = changed[-1] // step
    while last + 1 < len(offsets) - 1 and raw[(last + 1) * step - stride:(last + 1) * step] != \
            original[(last + 1) * step - stride:(last + 1) * step]:
        last += 1
    channels = data[-stride // 4:]
    rebuilt = bytearray(data[:offsets[first]])
    for block in range(first, last + 1):
        begin = block * step
        end = min(begin + step, count)
        previous = raw[(begin - 1) * stride:begin * stride] if begin else data[-stride - stride // 4:-stride // 4]
        rebuilt += literal_block(raw[begin * stride:end * stride], previous, channels, stride)
    suffix = data[offsets[last + 1]:]
    rebuilt += suffix
    check, _ = decode(rebuilt, count, stride)
    if check != raw or not rebuilt.endswith(suffix):
        raise ValueError("meshoptimizer rewrite failed its round-trip check")
    return bytes(rebuilt), len(changed)


def resource_block(data, kind):
    """(table entry, start, size) of a Source 2 resource block."""
    table = 8 + struct.unpack_from("<I", data, 8)[0]
    count = struct.unpack_from("<I", data, 12)[0]
    for index in range(count):
        entry = table + index * 12
        tag, relative, size = struct.unpack_from("<4sII", data, entry)
        if tag == kind:
            return entry, entry + 4 + relative, size
    raise ValueError(f"resource has no {kind.decode('ascii', 'replace')} block")


def replace_resource_block(data, kind, payload):
    """Replace one resource block, preserving every other block and alignment."""
    target, start, size = resource_block(data, kind)
    table = 8 + struct.unpack_from("<I", data, 8)[0]
    count = struct.unpack_from("<I", data, 12)[0]
    blocks = []
    for index in range(count):
        entry = table + index * 12
        tag, relative, block_size = struct.unpack_from("<4sII", data, entry)
        blocks.append((entry, entry + 4 + relative, block_size))
    order = sorted(blocks, key=lambda block: block[1])
    out = bytearray(data[:order[0][1]])
    placed = {}
    for entry, old_start, old_size in order:
        while len(out) % 16 != old_start % 16:
            out.append(0)
        placed[entry] = len(out)
        out += payload if entry == target else data[old_start:old_start + old_size]
    for entry, old_start, old_size in order:
        body_size = len(payload) if entry == target else old_size
        struct.pack_into("<II", out, entry + 4, placed[entry] - (entry + 4), body_size)
    struct.pack_into("<I", out, 0, len(out))
    return bytes(out)


def rewrite_resource(data, count, stride, edit):
    """Rewrite a model's MVTX block through edit(bytearray)."""
    _entry, start, size = resource_block(data, b"MVTX")
    rebuilt, changed = rewrite(data[start:start + size], count, stride, edit)
    if not changed:
        return data, 0
    return replace_resource_block(data, b"MVTX", rebuilt), changed
