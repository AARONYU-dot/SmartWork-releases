# -*- coding: utf-8 -*-
"""Verify SmartWork_icon.ico has square multi-size 32-bit RGBA frames with transparent corners."""
import os
import struct
import unittest
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
ICO_PATH = os.path.join(HERE, "SmartWork_icon.ico")


def _paeth(a, b, c):
    p = a + b - c
    pa = abs(p - a)
    pb = abs(p - b)
    pc = abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def _decode_png_rgba(blob):
    """Minimal stdlib PNG RGBA decoder (8-bit color type 6, non-interlaced)."""
    assert blob[:8] == b"\x89PNG\r\n\x1a\n"
    pos = 8
    width = height = bit_depth = color_type = None
    idat = bytearray()
    while pos < len(blob):
        length, ctype = struct.unpack_from(">I4s", blob, pos)
        pos += 8
        chunk = blob[pos : pos + length]
        pos += length + 4  # skip CRC
        if ctype == b"IHDR":
            width, height, bit_depth, color_type, comp, filt, interlace = struct.unpack(">IIBBBBB", chunk)
            assert bit_depth == 8 and color_type == 6 and comp == 0 and filt == 0 and interlace == 0
        elif ctype == b"IDAT":
            idat.extend(chunk)
        elif ctype == b"IEND":
            break
    raw = zlib.decompress(bytes(idat))
    bpp = 4
    stride = width * bpp
    rows = []
    prev = bytearray(stride)
    idx = 0
    for _ in range(height):
        ftype = raw[idx]
        idx += 1
        row = bytearray(raw[idx : idx + stride])
        idx += stride
        if ftype == 1:
            for i in range(bpp, stride):
                row[i] = (row[i] + row[i - bpp]) & 0xFF
        elif ftype == 2:
            for i in range(stride):
                row[i] = (row[i] + prev[i]) & 0xFF
        elif ftype == 3:
            for i in range(stride):
                left = row[i - bpp] if i >= bpp else 0
                row[i] = (row[i] + ((left + prev[i]) >> 1)) & 0xFF
        elif ftype == 4:
            for i in range(stride):
                left = row[i - bpp] if i >= bpp else 0
                up = prev[i]
                up_left = prev[i - bpp] if i >= bpp else 0
                row[i] = (row[i] + _paeth(left, up, up_left)) & 0xFF
        elif ftype != 0:
            raise AssertionError(f"Unsupported PNG filter {ftype}")
        rows.append([(row[i], row[i + 1], row[i + 2], row[i + 3]) for i in range(0, stride, 4)])
        prev = row
    return width, height, rows


def _decode_dib_rgba(blob):
    """Minimal stdlib 32-bit BGRA ICO DIB decoder."""
    hdr_size, width, height_2x, planes, bpp, comp = struct.unpack_from("<IIIHHI", blob, 0)
    assert hdr_size == 40 and planes == 1 and bpp == 32 and comp == 0
    height = height_2x // 2
    pixel_offset = hdr_size
    rows = [None] * height
    for row_idx in range(height):
        # Bottom-up storage in BMP DIB
        y = height - 1 - row_idx
        start = pixel_offset + row_idx * width * 4
        row = []
        for x in range(width):
            b, g, r, a = blob[start + x * 4 : start + x * 4 + 4]
            row.append((r, g, b, a))
        rows[y] = row
    return width, height, rows


def _read_ico_frames(path):
    with open(path, "rb") as f:
        data = f.read()
    reserved, ico_type, count = struct.unpack_from("<HHH", data, 0)
    assert reserved == 0 and ico_type == 1 and count > 0
    frames = {}
    for i in range(count):
        w, h, _colors, _res, _planes, bpp, size, offset = struct.unpack_from("<BBBBHHII", data, 6 + i * 16)
        w = 256 if w == 0 else w
        h = 256 if h == 0 else h
        blob = data[offset : offset + size]
        if blob[:8] == b"\x89PNG\r\n\x1a\n":
            dw, dh, rows = _decode_png_rgba(blob)
        else:
            dw, dh, rows = _decode_dib_rgba(blob)
        assert (dw, dh) == (w, h), f"Declared {(w, h)} != decoded {(dw, dh)}"
        frames[(w, h)] = {"bpp": bpp, "rows": rows}
    return frames


class AppIconTests(unittest.TestCase):
    def test_ico_sizes_and_transparent_corners(self):
        self.assertTrue(os.path.exists(ICO_PATH), "SmartWork_icon.ico must exist")
        frames = _read_ico_frames(ICO_PATH)
        expected_sizes = {(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)}
        self.assertTrue(expected_sizes.issubset(set(frames.keys())))

        for (w, h), info in frames.items():
            self.assertEqual(w, h, f"Icon frame must be square: {(w, h)}")
            self.assertEqual(info["bpp"], 32, f"Icon frame must be 32-bit RGBA: {(w, h)}")
            rows = info["rows"]
            corners = [rows[0][0], rows[0][w - 1], rows[h - 1][0], rows[h - 1][w - 1]]
            for corner in corners:
                self.assertEqual(corner[3], 0, f"Corner pixel at {(w, h)} must be transparent: {corner}")

            # Verify no opaque white border pixels remain anywhere on the outer 1px rim
            rim = (
                rows[0]
                + rows[h - 1]
                + [rows[y][0] for y in range(h)]
                + [rows[y][w - 1] for y in range(h)]
            )
            opaque_white = [p for p in rim if p[3] > 200 and p[0] > 235 and p[1] > 235 and p[2] > 235]
            self.assertEqual(opaque_white, [], f"Found opaque white rim pixels at {(w, h)}: {opaque_white[:5]}")

            # Verify yellow body and dark S are present
            has_yellow = any(
                p[3] > 200 and p[0] > 200 and p[1] > 160 and p[2] < 110
                for row in rows
                for p in row
            )
            has_dark = any(
                p[3] > 200 and p[0] < 60 and p[1] < 60 and p[2] < 60
                for row in rows
                for p in row
            )
            self.assertTrue(has_yellow, f"Missing yellow badge at {(w, h)}")
            self.assertTrue(has_dark, f"Missing dark S glyph at {(w, h)}")


if __name__ == "__main__":
    unittest.main()
