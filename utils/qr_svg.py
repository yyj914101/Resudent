# -*- coding: utf-8 -*-
"""零外部依赖的 SVG 二维码生成器（Byte 模式、纠错级别 L、Version 1–10）。"""

import re


# GF(256) 指数/对数表（本原多项式 x^8 + x^4 + x^3 + x^2 + 1 = 0x11D）
_EXP = [0] * 512
_LOG = [0] * 256
_x = 1
for _i in range(255):
    _EXP[_i] = _x
    _LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _EXP[_i] = _EXP[_i - 255]


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _EXP[_LOG[a] + _LOG[b]]


def _rs_gen_poly(degree: int) -> list:
    poly = [1]
    for i in range(degree):
        nxt = [0] * (len(poly) + 1)
        factor = _EXP[i]
        for j, coef in enumerate(poly):
            nxt[j] ^= coef
            nxt[j + 1] ^= _gf_mul(coef, factor)
        poly = nxt
    return poly


def _rs_encode(data: list, ec_count: int) -> list:
    gen = _rs_gen_poly(ec_count)
    buf = list(data) + [0] * ec_count
    for i in range(len(data)):
        coef = buf[i]
        if coef != 0:
            for j in range(1, len(gen)):
                buf[i + j] ^= _gf_mul(gen[j], coef)
    return buf[len(data):]


# Version 1–10, ECC Level L：(总数据码字, 每块EC码字, [(块数, 每块数据码字), ...], 对齐图形中心)
_VERSION_SPEC_L = {
    1:  (19,  7,  [(1, 19)],          []),
    2:  (34,  10, [(1, 34)],          [6, 18]),
    3:  (55,  15, [(1, 55)],          [6, 22]),
    4:  (80,  20, [(1, 80)],          [6, 26]),
    5:  (108, 26, [(1, 108)],         [6, 30]),
    6:  (136, 18, [(2, 68)],          [6, 34]),
    7:  (156, 20, [(2, 78)],          [6, 22, 38]),
    8:  (194, 24, [(2, 97)],          [6, 24, 42]),
    9:  (232, 30, [(2, 116)],         [6, 26, 46]),
    10: (274, 18, [(2, 68), (2, 69)], [6, 28, 50]),
}

_VERSION_INFO_BITS = {
    7: 0x07C94,
    8: 0x085BC,
    9: 0x09A99,
    10: 0x0A4D3,
}

_FORMAT_BITS_L = [
    0x77C4, 0x72F3, 0x7DAA, 0x789D,
    0x662F, 0x6318, 0x6C41, 0x6976,
]
_COLOR_RE = re.compile(r'^#[0-9a-fA-F]{6}$')


def _pick_version(byte_len: int) -> int:
    for version in range(1, 11):
        total_cw = _VERSION_SPEC_L[version][0]
        count_bits = 8 if version <= 9 else 16
        needed_bits = 4 + count_bits + byte_len * 8
        if needed_bits <= total_cw * 8:
            return version
    raise ValueError('URL 长度超过二维码支持上限')


def _encode_data_codewords(payload: bytes, version: int) -> list:
    total_cw = _VERSION_SPEC_L[version][0]
    bits = []

    def push(value: int, length: int):
        for index in range(length - 1, -1, -1):
            bits.append((value >> index) & 1)

    push(0b0100, 4)
    push(len(payload), 8 if version <= 9 else 16)
    for byte in payload:
        push(byte, 8)

    capacity_bits = total_cw * 8
    terminator = min(4, capacity_bits - len(bits))
    push(0, terminator)
    while len(bits) % 8 != 0:
        bits.append(0)

    codewords = []
    for index in range(0, len(bits), 8):
        value = 0
        for bit in bits[index:index + 8]:
            value = (value << 1) | bit
        codewords.append(value)
    pad_bytes = (0xEC, 0x11)
    pad_index = 0
    while len(codewords) < total_cw:
        codewords.append(pad_bytes[pad_index % 2])
        pad_index += 1
    return codewords


def _interleave_blocks(data_cw: list, version: int) -> list:
    _total, ec_len, groups, _centers = _VERSION_SPEC_L[version]
    data_blocks = []
    ec_blocks = []
    offset = 0
    for count, size in groups:
        for _ in range(count):
            block = data_cw[offset:offset + size]
            offset += size
            data_blocks.append(block)
            ec_blocks.append(_rs_encode(block, ec_len))

    result = []
    max_data = max(len(block) for block in data_blocks)
    for index in range(max_data):
        for block in data_blocks:
            if index < len(block):
                result.append(block[index])
    for index in range(ec_len):
        for block in ec_blocks:
            result.append(block[index])
    return result


def _build_matrix(text: str) -> list:
    payload = text.encode('utf-8')
    version = _pick_version(len(payload))
    size = 17 + 4 * version
    grid = [[None] * size for _ in range(size)]
    reserved = [[False] * size for _ in range(size)]

    def set_fn(row: int, col: int, value: bool):
        if 0 <= row < size and 0 <= col < size:
            grid[row][col] = value
            reserved[row][col] = True

    def draw_finder(row0: int, col0: int):
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                row, col = row0 + dr, col0 + dc
                if not (0 <= row < size and 0 <= col < size):
                    continue
                if 0 <= dr <= 6 and 0 <= dc <= 6:
                    dark = (
                        dr in (0, 6) or dc in (0, 6) or
                        (2 <= dr <= 4 and 2 <= dc <= 4)
                    )
                else:
                    dark = False
                set_fn(row, col, dark)

    draw_finder(0, 0)
    draw_finder(0, size - 7)
    draw_finder(size - 7, 0)

    centers = _VERSION_SPEC_L[version][3]
    for row0 in centers:
        for col0 in centers:
            if reserved[row0][col0]:
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    dark = max(abs(dr), abs(dc)) != 1
                    set_fn(row0 + dr, col0 + dc, dark)

    for index in range(8, size - 8):
        value = index % 2 == 0
        if not reserved[6][index]:
            set_fn(6, index, value)
        if not reserved[index][6]:
            set_fn(index, 6, value)

    for index in range(9):
        if not reserved[8][index]:
            reserved[8][index] = True
            grid[8][index] = False
        if not reserved[index][8]:
            reserved[index][8] = True
            grid[index][8] = False
    for index in range(8):
        reserved[8][size - 1 - index] = True
        grid[8][size - 1 - index] = False
    for index in range(7):
        reserved[size - 1 - index][8] = True
        grid[size - 1 - index][8] = False
    set_fn(size - 8, 8, True)

    if version >= 7:
        version_bits = _VERSION_INFO_BITS[version]
        for index in range(18):
            bit = bool((version_bits >> index) & 1)
            row = index // 3
            col = size - 11 + (index % 3)
            set_fn(row, col, bit)
            set_fn(col, row, bit)

    data_cw = _encode_data_codewords(payload, version)
    stream = _interleave_blocks(data_cw, version)
    bits = []
    for byte in stream:
        for index in range(7, -1, -1):
            bits.append(bool((byte >> index) & 1))

    bit_index = 0
    col = size - 1
    upward = True
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for row in rows:
            for offset in (0, -1):
                current_col = col + offset
                if not reserved[row][current_col]:
                    bit = bits[bit_index] if bit_index < len(bits) else False
                    bit_index += 1
                    if (row + current_col) % 2 == 0:
                        bit = not bit
                    grid[row][current_col] = bit
        upward = not upward
        col -= 2

    format_bits = _FORMAT_BITS_L[0]
    coords_a = [
        (8, 0), (8, 1), (8, 2), (8, 3), (8, 4), (8, 5), (8, 7), (8, 8),
        (7, 8), (5, 8), (4, 8), (3, 8), (2, 8), (1, 8), (0, 8),
    ]
    coords_b = [
        (size - 1, 8), (size - 2, 8), (size - 3, 8), (size - 4, 8),
        (size - 5, 8), (size - 6, 8), (size - 7, 8),
        (8, size - 8), (8, size - 7), (8, size - 6), (8, size - 5),
        (8, size - 4), (8, size - 3), (8, size - 2), (8, size - 1),
    ]
    for index in range(15):
        bit = bool((format_bits >> (14 - index)) & 1)
        row1, col1 = coords_a[index]
        row2, col2 = coords_b[index]
        grid[row1][col1] = bit
        grid[row2][col2] = bit
    return grid


def render_qr_svg(
    text: str,
    quiet: int = 3,
    fg: str = '#0f172a',
    bg: str = '#ffffff',
) -> str:
    """将文本编码为标准离线 SVG 二维码字符串。"""
    if not isinstance(text, str) or not text:
        raise ValueError('二维码内容不能为空')
    if not isinstance(quiet, int) or isinstance(quiet, bool) or not (0 <= quiet <= 16):
        raise ValueError('二维码静区参数无效')
    if not _COLOR_RE.fullmatch(str(fg or '')) or not _COLOR_RE.fullmatch(str(bg or '')):
        raise ValueError('二维码颜色参数无效')
    matrix = _build_matrix(text)
    size = len(matrix)
    view_box = size + quiet * 2
    path_parts = []
    for row, values in enumerate(matrix):
        for col, dark in enumerate(values):
            if dark:
                path_parts.append(f'M{col + quiet},{row + quiet}h1v1h-1z')
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {view_box} {view_box}" '
        f'width="220" height="220" shape-rendering="crispEdges" role="img" '
        f'aria-label="大屏投屏二维码">'
        f'<rect width="{view_box}" height="{view_box}" fill="{bg}"/>'
        f'<path d="{"".join(path_parts)}" fill="{fg}"/>'
        f'</svg>'
    )
