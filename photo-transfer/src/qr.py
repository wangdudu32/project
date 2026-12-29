"""Offline QR for short ASCII phone URLs. Version 3, level M, one RS block."""
from itertools import cycle
from io import BytesIO

SIZE = 29

def mul(x, y):
    out = 0
    while y:
        if y & 1:
            out ^= x
        y >>= 1
        x <<= 1
        if x & 0x100:
            x ^= 0x11D
    return out

def codewords(url):
    raw = url.encode("ascii")
    if not 1 <= len(raw) <= 42:
        raise ValueError("URL exceeds the fixed QR capacity")
    # Byte mode (0100), 8-bit length, bytes, four terminating zeros.
    stream = ((0x400 | len(raw)) << (8 * len(raw) + 4)) | (int.from_bytes(raw, "big") << 4)
    data = bytearray(stream.to_bytes(len(raw) + 2, "big"))
    pad = cycle((236, 17))
    while len(data) < 44:
        data.append(next(pad))
    generator = [1]
    root = 1
    for _ in range(26):
        gen = generator + [0]
        for i, coef in enumerate(generator):
            gen[i + 1] ^= mul(coef, root)
        generator = gen
        root = mul(root, 2)
    work = data + bytearray(26)
    for i in range(44):
        factor = work[i]
        for j, coef in enumerate(generator):
            work[i + j] ^= mul(coef, factor)
    return data + work[-26:]

def matrix(url):
    n = SIZE
    grid = [[None] * n for _ in range(n)]
    for y0, x0 in [(3, 3), (3, n - 4), (n - 4, 3)]:
        for y in range(max(0, y0 - 4), min(n, y0 + 5)):
            for x in range(max(0, x0 - 4), min(n, x0 + 5)):
                grid[y][x] = max(abs(y - y0), abs(x - x0)) in (0, 1, 3)
    for y in range(20, 25):
        for x in range(20, 25):
            grid[y][x] = max(abs(y - 22), abs(x - 22)) != 1
    for i in range(8, n - 8):
        grid[i][6] = grid[6][i] = i % 2 == 0
    # Format word for error level M, mask 0 (alternating modules).
    for i in range(15):
        bit = bool((0x5412 >> i) & 1)
        grid[i if i < 6 else (i + 1 if i < 8 else n - 15 + i)][8] = bit
        grid[8][n - 1 - i if i < 8 else (7 if i == 8 else 14 - i)] = bit
    grid[n - 8][8] = True
    bits = iter((byte >> i) & 1 for byte in codewords(url) for i in range(7, -1, -1))
    up = True
    for col in range(n - 1, 0, -2):
        if col <= 6:
            col -= 1
        for y in (range(n - 1, -1, -1) if up else range(n)):
            for x in (col, col - 1):
                if grid[y][x] is None:
                    grid[y][x] = bool(next(bits, 0) ^ ((x + y) % 2 == 0))
        up = not up
    return grid

def png(url):
    from PIL import Image

    width = SIZE + 8
    image = Image.new("L", (width, width), 255)
    for y, row in enumerate(matrix(url)):
        for x, bit in enumerate(row):
            if bit:
                image.putpixel((x + 4, y + 4), 0)
    out = BytesIO()
    image.resize((width * 12, width * 12), Image.Resampling.NEAREST).save(out, "PNG")
    return out.getvalue()
