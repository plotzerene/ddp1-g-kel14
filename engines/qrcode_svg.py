"""
Pure-Python ISO/IEC 18004 QR Code encoder + SVG & PNG renderer (zero dependencies).

Supports QR Versions 1 through 20 across all 4 Error Correction levels (L, M, Q, H),
Byte encoding mode (UTF-8), exact GF(256) Reed-Solomon error correction with codeword
interleaving, BCH(15,5) format info, BCH(18,6) version info (V7+), all 8 ISO mask
patterns with full 4-rule penalty optimization, crisp path-merged SVG output, and
minimal lossless PNG output (via stdlib ``struct`` + ``zlib``).
"""
from __future__ import annotations

from html import escape
import struct
import zlib


# ISO/IEC 18004 Table 9:
# Maps (ec_level, version) -> (ec_codewords_per_block, num_blocks)
# Versions 1..20 cover up to 858 bytes (L) / 666 bytes (M), well above any QRIS payload.
_EC_BLOCKS: dict[str, list[tuple[int, int]]] = {
    "L": [
        (0, 0),
        (7, 1), (10, 1), (15, 1), (20, 1), (26, 1),
        (18, 2), (20, 2), (24, 2), (30, 2), (18, 4),
        (20, 4), (24, 4), (26, 4), (30, 4), (22, 6),
        (24, 6), (28, 6), (30, 6), (28, 7), (28, 8),
    ],
    "M": [
        (0, 0),
        (10, 1), (16, 1), (26, 1), (18, 2), (24, 2),
        (16, 4), (18, 4), (22, 4), (22, 5), (26, 5),
        (30, 5), (22, 8), (22, 9), (24, 9), (24, 10),
        (28, 10), (28, 11), (26, 13), (26, 14), (26, 16),
    ],
    "Q": [
        (0, 0),
        (13, 1), (22, 1), (18, 2), (26, 2), (18, 4),
        (24, 4), (18, 6), (22, 6), (20, 8), (24, 8),
        (28, 8), (26, 10), (24, 12), (20, 16), (30, 12),
        (24, 17), (28, 16), (28, 18), (26, 21), (30, 20),
    ],
    "H": [
        (0, 0),
        (17, 1), (28, 1), (22, 2), (16, 4), (22, 4),
        (28, 4), (26, 5), (26, 6), (24, 8), (28, 8),
        (24, 11), (28, 11), (22, 16), (24, 16), (24, 18),
        (30, 16), (28, 19), (28, 21), (26, 25), (28, 25),
    ],
}

_EC_FORMAT_BITS: dict[str, int] = {
    "L": 0b01,
    "M": 0b00,
    "Q": 0b11,
    "H": 0b10,
}

# ISO/IEC 18004 Annex E: alignment pattern center coordinates (versions 1..20)
_ALIGNMENT_POSITIONS: list[list[int]] = [
    [],
    [],
    [6, 18],
    [6, 22],
    [6, 26],
    [6, 30],
    [6, 34],
    [6, 22, 38],
    [6, 24, 42],
    [6, 26, 46],
    [6, 28, 50],
    [6, 30, 54],
    [6, 32, 58],
    [6, 34, 62],
    [6, 26, 46, 66],
    [6, 26, 48, 70],
    [6, 26, 50, 74],
    [6, 30, 54, 78],
    [6, 30, 56, 82],
    [6, 30, 58, 86],
    [6, 34, 62, 90],
]


def _gf_mul(x: int, y: int) -> int:
    """Multiply two elements in GF(2^8) with primitive polynomial 0x11D."""
    z = 0
    for i in range(7, -1, -1):
        z = (z << 1) ^ ((z >> 7) * 0x11D)
        z ^= ((y >> i) & 1) * x
    return z


def _rs_divisor(degree: int) -> list[int]:
    """Compute Reed-Solomon generator polynomial coefficients (excluding leading 1)."""
    result = [0] * (degree - 1) + [1]
    root = 1
    for _ in range(degree):
        for j in range(degree):
            result[j] = _gf_mul(result[j], root)
            if j + 1 < degree:
                result[j] ^= result[j + 1]
        root = _gf_mul(root, 0x02)
    return result


def _rs_remainder(data: list[int], divisor: list[int]) -> list[int]:
    """Compute Reed-Solomon remainder bytes for ``data`` modulo ``divisor``."""
    rem = [0] * len(divisor)
    for b in data:
        factor = b ^ rem.pop(0)
        rem.append(0)
        for i, coef in enumerate(divisor):
            rem[i] ^= _gf_mul(coef, factor)
    return rem


def _num_raw_data_modules(version: int) -> int:
    """Exact number of raw data+EC module bits available for ``version``."""
    size = version * 4 + 17
    result = size * size
    # Subtract 3 finder patterns (8x8 incl. separators) + timing patterns
    result -= 3 * 64
    result -= 2 * (size - 16)
    # Subtract format information strips + dark module (31 bits total outside finders)
    result -= 31
    if version >= 2:
        align_count = len(_ALIGNMENT_POSITIONS[version])
        # Total alignment patterns = k^2 - 3 (excluding finder corners), each 5x5 = 25 modules
        # Minus overlap with timing lines: 2 * (k - 2) * 5
        result -= (align_count * align_count - 3) * 25 - (align_count - 2) * 10
    if version >= 7:
        result -= 36  # Two 6x3 version info blocks
    return result


def _data_capacity_codewords(version: int, ec: str) -> int:
    total_cw = _num_raw_data_modules(version) // 8
    ec_per_block, num_blocks = _EC_BLOCKS[ec][version]
    return total_cw - ec_per_block * num_blocks


def _choose_version(byte_len: int, ec: str) -> int:
    for version in range(1, 21):
        count_bits = 8 if version <= 9 else 16
        # 4-bit mode indicator + count_bits + data bits
        needed_bits = 4 + count_bits + byte_len * 8
        capacity_bits = _data_capacity_codewords(version, ec) * 8
        if needed_bits <= capacity_bits:
            return version
    raise ValueError(f"Payload terlalu panjang ({byte_len} byte) untuk QR versi 1..20 pada EC {ec}.")


def _build_data_codewords(payload: bytes, version: int, ec: str) -> list[int]:
    cap_cw = _data_capacity_codewords(version, ec)
    cap_bits = cap_cw * 8
    count_bits = 8 if version <= 9 else 16

    bits: list[int] = []

    def append_bits(val: int, length: int) -> None:
        for shift in range(length - 1, -1, -1):
            bits.append((val >> shift) & 1)

    # Mode 0100 (Byte)
    append_bits(0b0100, 4)
    append_bits(len(payload), count_bits)
    for b in payload:
        append_bits(b, 8)

    # Terminator (up to 4 zero bits)
    terminator = min(4, cap_bits - len(bits))
    append_bits(0, terminator)

    # Pad to byte boundary
    while len(bits) % 8 != 0:
        bits.append(0)

    # Convert to bytes and add alternating 0xEC / 0x11 pad codewords
    codewords = []
    for i in range(0, len(bits), 8):
        byte_val = 0
        for b in bits[i : i + 8]:
            byte_val = (byte_val << 1) | b
        codewords.append(byte_val)

    pad_cycle = (0xEC, 0x11)
    pad_idx = 0
    while len(codewords) < cap_cw:
        codewords.append(pad_cycle[pad_idx & 1])
        pad_idx += 1
    return codewords


def _interleave_ec(data_cw: list[int], version: int, ec: str) -> list[int]:
    total_cw = _num_raw_data_modules(version) // 8
    ec_per_block, num_blocks = _EC_BLOCKS[ec][version]
    num_short_blocks = num_blocks - (total_cw % num_blocks)
    short_block_len = total_cw // num_blocks
    short_data_len = short_block_len - ec_per_block

    divisor = _rs_divisor(ec_per_block)
    blocks_data: list[list[int]] = []
    blocks_ec: list[list[int]] = []

    offset = 0
    for i in range(num_blocks):
        dlen = short_data_len + (0 if i < num_short_blocks else 1)
        chunk = data_cw[offset : offset + dlen]
        offset += dlen
        blocks_data.append(chunk)
        blocks_ec.append(_rs_remainder(chunk, divisor))

    interleaved: list[int] = []
    max_data_len = short_data_len + (1 if num_short_blocks < num_blocks else 0)
    for col in range(max_data_len):
        for blk in blocks_data:
            if col < len(blk):
                interleaved.append(blk[col])
    for col in range(ec_per_block):
        for blk_ec in blocks_ec:
            interleaved.append(blk_ec[col])
    return interleaved


def _format_bits(ec: str, mask: int) -> int:
    data = (_EC_FORMAT_BITS[ec] << 3) | mask
    rem = data
    for _ in range(10):
        rem = (rem << 1) ^ ((rem >> 9) * 0x537)
    return ((data << 10) | rem) ^ 0x5412


def _version_bits(version: int) -> int:
    rem = version
    for _ in range(12):
        rem = (rem << 1) ^ ((rem >> 11) * 0x1F25)
    return (version << 12) | rem


def _mask_condition(mask: int, r: int, c: int) -> bool:
    if mask == 0:
        return (r + c) % 2 == 0
    if mask == 1:
        return r % 2 == 0
    if mask == 2:
        return c % 3 == 0
    if mask == 3:
        return (r + c) % 3 == 0
    if mask == 4:
        return ((r // 2) + (c // 3)) % 2 == 0
    if mask == 5:
        return ((r * c) % 2) + ((r * c) % 3) == 0
    if mask == 6:
        return (((r * c) % 2) + ((r * c) % 3)) % 2 == 0
    if mask == 7:
        return (((r + c) % 2) + ((r * c) % 3)) % 2 == 0
    raise ValueError(mask)


def _penalty_score(grid: list[list[bool]]) -> int:
    """ISO/IEC 18004 Section 7.8.3.1 mask evaluation penalty score."""
    size = len(grid)
    score = 0

    # Rule 1: adjacent modules in row/column with same color (>= 5)
    for r in range(size):
        run_color = grid[r][0]
        run_len = 1
        for c in range(1, size):
            if grid[r][c] == run_color:
                run_len += 1
            else:
                if run_len >= 5:
                    score += 3 + (run_len - 5)
                run_color = grid[r][c]
                run_len = 1
        if run_len >= 5:
            score += 3 + (run_len - 5)

    for c in range(size):
        run_color = grid[0][c]
        run_len = 1
        for r in range(1, size):
            if grid[r][c] == run_color:
                run_len += 1
            else:
                if run_len >= 5:
                    score += 3 + (run_len - 5)
                run_color = grid[r][c]
                run_len = 1
        if run_len >= 5:
            score += 3 + (run_len - 5)

    # Rule 2: 2x2 blocks of same color
    for r in range(size - 1):
        row0 = grid[r]
        row1 = grid[r + 1]
        for c in range(size - 1):
            v = row0[c]
            if v == row0[c + 1] == row1[c] == row1[c + 1]:
                score += 3

    # Rule 3: finder-like 1:1:3:1:1 patterns with 4 light modules on either side
    pat1 = (True, False, True, True, True, False, True, False, False, False, False)
    pat2 = (False, False, False, False, True, False, True, True, True, False, True)
    for r in range(size):
        row = grid[r]
        for c in range(size - 10):
            window = tuple(row[c : c + 11])
            if window == pat1 or window == pat2:
                score += 40
    for c in range(size):
        for r in range(size - 10):
            window = tuple(grid[r + k][c] for k in range(11))
            if window == pat1 or window == pat2:
                score += 40

    # Rule 4: dark module balance vs 50%
    dark = sum(1 for row in grid for cell in row if cell)
    total = size * size
    k = abs(dark * 20 - total * 10) // total
    score += k * 10
    return score


def _draw_function_patterns(version: int) -> tuple[list[list[bool]], list[list[bool]]]:
    size = version * 4 + 17
    modules = [[False] * size for _ in range(size)]
    is_func = [[False] * size for _ in range(size)]

    def set_func(r: int, c: int, dark: bool) -> None:
        modules[r][c] = dark
        is_func[r][c] = True

    # Timing patterns
    for i in range(size):
        set_func(6, i, i % 2 == 0)
        set_func(i, 6, i % 2 == 0)

    # 3 Finder patterns + 1-module white separators
    def draw_finder(r0: int, c0: int) -> None:
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = r0 + dr, c0 + dc
                if 0 <= r < size and 0 <= c < size:
                    dist = max(abs(dr - 3), abs(dc - 3))
                    dark = dist != 2 and dist != 4
                    set_func(r, c, dark)

    draw_finder(0, 0)
    draw_finder(0, size - 7)
    draw_finder(size - 7, 0)

    # Alignment patterns
    centers = _ALIGNMENT_POSITIONS[version]
    for ar in centers:
        for ac in centers:
            if (ar == 6 and ac == 6) or (ar == 6 and ac == size - 7) or (ar == size - 7 and ac == 6):
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    dist = max(abs(dr), abs(dc))
                    set_func(ar + dr, ac + dc, dist != 1)

    # Reserve format info areas + fixed dark module
    for i in range(9):
        if i != 6:
            set_func(8, i, False)
            set_func(i, 8, False)
    for i in range(8):
        set_func(8, size - 1 - i, False)
    for i in range(7):
        set_func(size - 1 - i, 8, False)
    set_func(size - 8, 8, True)  # Fixed dark module (4*V + 9, 8)

    # Version information blocks (V7+)
    if version >= 7:
        vbits = _version_bits(version)
        for i in range(18):
            bit = bool((vbits >> i) & 1)
            a = size - 11 + (i % 3)
            b = i // 3
            set_func(a, b, bit)
            set_func(b, a, bit)

    return modules, is_func


def _write_format_info(modules: list[list[bool]], ec: str, mask: int) -> None:
    size = len(modules)
    bits = _format_bits(ec, mask)
    # Copy 1: around top-left finder (bit 14 -> (8,0) .. bit 0 -> (0,8))
    coords1 = [
        (8, 0), (8, 1), (8, 2), (8, 3), (8, 4), (8, 5), (8, 7), (8, 8),
        (7, 8), (5, 8), (4, 8), (3, 8), (2, 8), (1, 8), (0, 8),
    ]
    for idx, (r, c) in enumerate(coords1):
        modules[r][c] = bool((bits >> (14 - idx)) & 1)

    # Copy 2: bottom-left (bits 14..8) and top-right (bits 7..0)
    for i in range(7):
        modules[size - 1 - i][8] = bool((bits >> (14 - i)) & 1)
    for i in range(8):
        modules[8][size - 8 + i] = bool((bits >> (7 - i)) & 1)


def encode_qr_matrix(data: str, *, ec: str = "M") -> list[list[bool]]:
    """Encode ``data`` into a QR Code boolean matrix (True = dark module)."""
    ec_level = ec.upper()
    if ec_level not in _EC_BLOCKS:
        raise ValueError(f"Level EC tidak valid: {ec!r} (pilih L, M, Q, atau H).")
    payload = data.encode("utf-8")
    version = _choose_version(len(payload), ec_level)
    data_cw = _build_data_codewords(payload, version, ec_level)
    all_cw = _interleave_ec(data_cw, version, ec_level)

    base_modules, is_func = _draw_function_patterns(version)
    size = len(base_modules)

    # Place data+EC bits in two-column upward/downward zigzag
    bit_idx = 0
    total_bits = len(all_cw) * 8
    col = size - 1
    upward = True
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for r in rows:
            for dc in (0, -1):
                c = col + dc
                if not is_func[r][c]:
                    if bit_idx < total_bits:
                        bit = bool((all_cw[bit_idx >> 3] >> (7 - (bit_idx & 7))) & 1)
                    else:
                        bit = False
                    base_modules[r][c] = bit
                    bit_idx += 1
        col -= 2
        upward = not upward

    # Select mask pattern 0..7 with lowest ISO penalty score
    best_grid: list[list[bool]] | None = None
    best_score = 10**9
    for mask in range(8):
        cand = [row[:] for row in base_modules]
        for r in range(size):
            for c in range(size):
                if not is_func[r][c] and _mask_condition(mask, r, c):
                    cand[r][c] = not cand[r][c]
        _write_format_info(cand, ec_level, mask)
        score = _penalty_score(cand)
        if score < best_score:
            best_score = score
            best_grid = cand

    assert best_grid is not None
    return best_grid


def render_qr_svg(
    data: str,
    *,
    ec: str = "M",
    border: int = 4,
    size: int = 240,
    dark: str = "#0F172A",
    light: str = "#FFFFFF",
    aria_label: str = "QR Code Pembayaran QRIS",
) -> str:
    """Render ``data`` as a compact, crisp inline SVG QR code with quiet zone."""
    matrix = encode_qr_matrix(data, ec=ec)
    n = len(matrix)
    vb = n + 2 * border

    # Merge contiguous horizontal dark runs per row into a single compact <path>
    path_parts: list[str] = []
    for r, row in enumerate(matrix):
        c = 0
        y = r + border
        while c < n:
            if row[c]:
                start = c
                while c < n and row[c]:
                    c += 1
                path_parts.append(f"M{start + border} {y}h{c - start}v1h-{c - start}z")
            else:
                c += 1

    path_d = "".join(path_parts)
    label_escaped = escape(aria_label, quote=True)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {vb} {vb}" '
        f'width="{size}" height="{size}" role="img" aria-label="{label_escaped}" '
        f'shape-rendering="crispEdges">'
        f'<rect width="{vb}" height="{vb}" fill="{escape(light, quote=True)}"/>'
        f'<path fill="{escape(dark, quote=True)}" d="{path_d}"/>'
        f"</svg>"
    )


def _png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def render_qr_png(
    data: str,
    *,
    ec: str = "M",
    border: int = 4,
    scale: int = 6,
) -> bytes:
    """Render ``data`` as a crisp grayscale lossless PNG byte buffer (stdlib only)."""
    matrix = encode_qr_matrix(data, ec=ec)
    n = len(matrix)
    dim = (n + 2 * border) * scale
    white_row = bytes([0] + [255] * dim)

    scanlines = bytearray()
    for _ in range(border * scale):
        scanlines.extend(white_row)

    for row in matrix:
        line = bytearray([0])
        line.extend(b"\xff" * (border * scale))
        for cell in row:
            px = b"\x00" if cell else b"\xff"
            line.extend(px * scale)
        line.extend(b"\xff" * (border * scale))
        for _ in range(scale):
            scanlines.extend(line)

    for _ in range(border * scale):
        scanlines.extend(white_row)

    ihdr = struct.pack(">IIBBBBB", dim, dim, 8, 0, 0, 0, 0)
    idat = zlib.compress(bytes(scanlines), level=9)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", idat)
        + _png_chunk(b"IEND", b"")
    )
