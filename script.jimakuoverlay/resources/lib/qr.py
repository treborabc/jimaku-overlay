"""Minimal pure-Python QR encoder (byte mode, error level M).

Vendored so the phone-companion dialog can show a scannable code
without any external dependency. Supports versions 1-10, which at
level M holds up to 213 bytes -- plenty for a LAN URL with token.
Algorithm follows the QR specification (ISO/IEC 18004): Reed-Solomon
over GF(256), block interleaving, mask selection by penalty score.
"""
import struct
import zlib

# Level M tables, versions 1..10.
_ECC_PER_BLOCK = [10, 16, 26, 18, 24, 16, 18, 22, 22, 26]
_NUM_BLOCKS = [1, 1, 1, 2, 2, 4, 4, 4, 5, 5]
_ALIGNMENT = [
    [], [6, 18], [6, 22], [6, 26], [6, 30],
    [6, 34], [6, 22, 38], [6, 24, 42], [6, 26, 46], [6, 28, 50],
]
_REMAINDER_BITS = [0, 7, 7, 7, 7, 7, 0, 0, 0, 0]


def _num_raw_data_modules(version):
    result = (16 * version + 128) * version + 64
    if version >= 2:
        num_align = version // 7 + 2
        result -= (25 * num_align - 10) * num_align - 55
        if version >= 7:
            result -= 36
    return result


def _data_capacity_bits(version):
    return (_num_raw_data_modules(version) // 8
            - _ECC_PER_BLOCK[version - 1] * _NUM_BLOCKS[version - 1]) * 8


def _rs_divisor(degree):
    result = [0] * (degree - 1) + [1]
    root = 1
    for _ in range(degree):
        for i in range(len(result)):
            result[i] = _gf_mul(result[i], root)
            if i + 1 < len(result):
                result[i] ^= result[i + 1]
        root = _gf_mul(root, 0x02)
    return result


def _gf_mul(x, y):
    z = 0
    for i in range(7, -1, -1):
        z = (z << 1) ^ ((z >> 7) * 0x11D)
        if (y >> i) & 1:
            z ^= x
    return z


def _rs_remainder(data, divisor):
    result = [0] * len(divisor)
    for b in data:
        factor = b ^ result.pop(0)
        result.append(0)
        for i in range(len(divisor)):
            result[i] ^= _gf_mul(divisor[i], factor)
    return result


class _BitBuffer(list):
    def append_bits(self, val, length):
        for i in range(length - 1, -1, -1):
            self.append((val >> i) & 1)


def _encode_codewords(data, version):
    """Data bytes -> interleaved data+ECC codewords for the version."""
    capacity = _data_capacity_bits(version)
    bb = _BitBuffer()
    bb.append_bits(0x4, 4)  # byte mode
    bb.append_bits(len(data), 8 if version <= 9 else 16)
    for b in data:
        bb.append_bits(b, 8)
    if len(bb) > capacity:
        raise ValueError("data too long for QR version %d-M" % version)
    # Terminator, byte alignment, pad bytes.
    bb.extend([0] * min(4, capacity - len(bb)))
    bb.extend([0] * (-len(bb) % 8))
    pad = 0xEC
    while len(bb) < capacity:
        bb.append_bits(pad, 8)
        pad ^= 0xEC ^ 0x11
    # Pack bits into bytes.
    data_bytes = []
    for i in range(0, len(bb), 8):
        byte = 0
        for bit in bb[i:i + 8]:
            byte = (byte << 1) | bit
        data_bytes.append(byte)
    # Split into blocks, compute ECC, interleave.
    num_blocks = _NUM_BLOCKS[version - 1]
    ecc_len = _ECC_PER_BLOCK[version - 1]
    raw_cw = _num_raw_data_modules(version) // 8
    short_block_len = raw_cw // num_blocks
    long_blocks = raw_cw % num_blocks
    blocks = []
    k = 0
    divisor = _rs_divisor(ecc_len)
    for i in range(num_blocks):
        dat_len = short_block_len - ecc_len + (1 if i >= num_blocks - long_blocks else 0)
        block = data_bytes[k:k + dat_len]
        k += dat_len
        blocks.append((block, _rs_remainder(block, divisor)))
    # Interleave data codewords, then ECC codewords (spec order;
    # short blocks simply run out one data byte early).
    result = []
    for i in range(max(len(b[0]) for b in blocks)):
        for data_block, _ecc in blocks:
            if i < len(data_block):
                result.append(data_block[i])
    for i in range(ecc_len):
        for _data_block, ecc_block in blocks:
            result.append(ecc_block[i])
    return result


class QrCode:
    def __init__(self, version, mask, modules):
        self.version = version
        self.mask = mask
        self.size = len(modules)
        self._modules = modules

    def get(self, x, y):
        return self._modules[y][x]


def encode(text):
    """Encode a string (UTF-8) as a QrCode at the smallest version."""
    data = text.encode("utf-8")
    version = None
    for v in range(1, 11):
        count_bits = 8 if v <= 9 else 16
        if 4 + count_bits + 8 * len(data) <= _data_capacity_bits(v):
            version = v
            break
    if version is None:
        raise ValueError("text too long for QR versions 1-10 at level M")
    codewords = _encode_codewords(data, version)
    best = None
    best_penalty = None
    for mask in range(8):
        modules, is_function = _draw_template(version)
        _draw_codewords(modules, is_function, codewords, version)
        _apply_mask(modules, is_function, mask)
        _draw_format(modules, mask)
        penalty = _penalty(modules)
        if best_penalty is None or penalty < best_penalty:
            best, best_penalty = (mask, modules), penalty
    return QrCode(version, best[0], best[1])


def _draw_template(version):
    size = version * 4 + 17
    modules = [[False] * size for _ in range(size)]
    is_function = [[False] * size for _ in range(size)]

    def set_fn(x, y, dark):
        if 0 <= x < size and 0 <= y < size:
            modules[y][x] = dark
            is_function[y][x] = True

    # Timing patterns.
    for i in range(size):
        set_fn(6, i, i % 2 == 0)
        set_fn(i, 6, i % 2 == 0)
    # Finder patterns with separators.
    for dx, dy in ((0, 0), (size - 7, 0), (0, size - 7)):
        for y in range(-1, 8):
            for x in range(-1, 8):
                xx, yy = dx + x, dy + y
                if 0 <= xx < size and 0 <= yy < size:
                    dist = max(abs(x - 3), abs(y - 3))
                    set_fn(xx, yy, dist != 2 and dist != 4)
    # Alignment patterns.
    centers = _ALIGNMENT[version - 1]
    for cy in centers:
        for cx in centers:
            if is_function[cy][cx]:
                continue
            for dy in range(-2, 3):
                for dx in range(-2, 3):
                    set_fn(cx + dx, cy + dy, max(abs(dx), abs(dy)) != 1)
    # Reserve format info areas (drawn after masking).
    for i in range(6):
        set_fn(8, i, False)
        set_fn(i, 8, False)
    set_fn(8, 7, False)
    set_fn(8, 8, False)
    set_fn(7, 8, False)
    for i in range(8):
        set_fn(size - 1 - i, 8, False)
    for i in range(7):
        set_fn(8, size - 7 + i, False)
    set_fn(8, size - 8, True)  # dark module
    # Version info for version >= 7.
    if version >= 7:
        rem = version
        for _ in range(12):
            rem = (rem << 1) ^ ((rem >> 11) * 0x1F25)
        bits = version << 12 | rem
        for i in range(18):
            dark = ((bits >> i) & 1) != 0
            set_fn(size - 11 + i % 3, i // 3, dark)
            set_fn(i // 3, size - 11 + i % 3, dark)
    return modules, is_function


def _draw_codewords(modules, is_function, codewords, version):
    size = len(modules)
    bits = []
    for b in codewords:
        for i in range(7, -1, -1):
            bits.append((b >> i) & 1)
    bits.extend([0] * _REMAINDER_BITS[version - 1])
    i = 0
    right = size - 1
    while right >= 1:
        if right == 6:
            right = 5
        for vert in range(size):
            for j in range(2):
                x = right - j
                upward = ((right + 1) & 2) == 0
                y = size - 1 - vert if upward else vert
                if not is_function[y][x] and i < len(bits):
                    modules[y][x] = bits[i] == 1
                    i += 1
        right -= 2


def _apply_mask(modules, is_function, mask):
    size = len(modules)
    for y in range(size):
        for x in range(size):
            if is_function[y][x]:
                continue
            if mask == 0:
                invert = (x + y) % 2 == 0
            elif mask == 1:
                invert = y % 2 == 0
            elif mask == 2:
                invert = x % 3 == 0
            elif mask == 3:
                invert = (x + y) % 3 == 0
            elif mask == 4:
                invert = (x // 3 + y // 2) % 2 == 0
            elif mask == 5:
                invert = (x * y) % 2 + (x * y) % 3 == 0
            elif mask == 6:
                invert = ((x * y) % 2 + (x * y) % 3) % 2 == 0
            else:
                invert = ((x + y) % 2 + (x * y) % 3) % 2 == 0
            if invert:
                modules[y][x] = not modules[y][x]


def _draw_format(modules, mask):
    size = len(modules)
    # Level M format bits are 00.
    data = mask
    rem = data
    for _ in range(10):
        rem = (rem << 1) ^ ((rem >> 9) * 0x537)
    bits = (data << 10 | rem) ^ 0x5412

    def get(i):
        return ((bits >> i) & 1) != 0

    for i in range(6):
        modules[i][8] = get(i)
    modules[7][8] = get(6)
    modules[8][8] = get(7)
    modules[8][7] = get(8)
    for i in range(9, 15):
        modules[8][14 - i] = get(i)
    for i in range(8):
        modules[8][size - 1 - i] = get(i)
    for i in range(8, 15):
        modules[size - 15 + i][8] = get(i)
    modules[size - 8][8] = True


def _penalty(modules):
    size = len(modules)
    result = 0
    # Adjacent modules in row/column with same color, runs of 5+.
    for y in range(size):
        run_color, run_len = modules[y][0], 1
        for x in range(1, size):
            if modules[y][x] == run_color:
                run_len += 1
            else:
                if run_len >= 5:
                    result += run_len - 2
                run_color, run_len = modules[y][x], 1
        if run_len >= 5:
            result += run_len - 2
    for x in range(size):
        run_color, run_len = modules[0][x], 1
        for y in range(1, size):
            if modules[y][x] == run_color:
                run_len += 1
            else:
                if run_len >= 5:
                    result += run_len - 2
                run_color, run_len = modules[y][x], 1
        if run_len >= 5:
            result += run_len - 2
    # 2x2 blocks of same color.
    for y in range(size - 1):
        for x in range(size - 1):
            if (modules[y][x] == modules[y][x + 1]
                    == modules[y + 1][x] == modules[y + 1][x + 1]):
                result += 3
    # Finder-like patterns.
    for y in range(size):
        bits = 0
        for x in range(size):
            bits = ((bits << 1) & 0x7FF) | (1 if modules[y][x] else 0)
            if x >= 10 and bits in (0x5D0, 0x05D):
                result += 40
    for x in range(size):
        bits = 0
        for y in range(size):
            bits = ((bits << 1) & 0x7FF) | (1 if modules[y][x] else 0)
            if y >= 10 and bits in (0x5D0, 0x05D):
                result += 40
    # Balance of dark and light modules.
    dark = sum(1 for row in modules for cell in row if cell)
    total = size * size
    k = (abs(dark * 20 - total * 10) + total - 1) // total - 1
    result += k * 10
    return result


def write_png(qr, path, scale=10, border=4):
    """Write the QR code as a grayscale PNG (quiet zone included)."""
    dim = (qr.size + border * 2) * scale
    raw = bytearray()
    for py in range(dim):
        raw.append(0)  # filter: none
        my = py // scale - border
        for px in range(dim):
            mx = px // scale - border
            dark = 0 <= mx < qr.size and 0 <= my < qr.size and qr.get(mx, my)
            raw.append(0 if dark else 255)

    def chunk(tag, payload):
        return (struct.pack(">I", len(payload)) + tag + payload
                + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF))

    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack(">IIBBBBB", dim, dim, 8, 0, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
           + chunk(b"IEND", b""))
    with open(path, "wb") as fh:
        fh.write(png)
    return dim
