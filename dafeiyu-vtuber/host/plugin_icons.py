"""Bounded, non-network PNG icons; optional display metadata never blocks a plugin."""
from __future__ import annotations

import base64
import binascii
import os
from pathlib import Path
import stat
import struct
import zlib

ICON_FILE = 'icon.png'
MAX_ICON_BYTES = 128 * 1024
MAX_ICON_DIMENSION = 512
_PREFIX = 'data:image/png;base64,'
_SIGNATURE = b'\x89PNG\r\n\x1a\n'
_DEPTHS = {0: (1, 2, 4, 8, 16), 2: (8, 16), 3: (1, 2, 4, 8),
           4: (8, 16), 6: (8, 16)}
_CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}


def icon_name(value) -> str:
    return ICON_FILE if isinstance(value, str) and value == ICON_FILE else ''


def _valid_png(raw: bytes) -> bool:
    if not 57 <= len(raw) <= MAX_ICON_BYTES or not raw.startswith(_SIGNATURE):
        return False
    offset = 8
    header = None
    palette = False
    compressed = bytearray()
    data_started = data_ended = False
    while offset + 12 <= len(raw):
        length, kind = struct.unpack_from('>I4s', raw, offset)
        end = offset + 12 + length
        if end > len(raw) or any(not (65 <= c <= 90 or 97 <= c <= 122) for c in kind):
            return False
        if kind[2] & 32:  # PNG's reserved chunk-name bit must be zero.
            return False
        value = raw[offset + 8:end - 4]
        if zlib.crc32(kind + value) & 0xffffffff != struct.unpack_from('>I', raw, end - 4)[0]:
            return False
        if header is None:
            if kind != b'IHDR' or length != 13:
                return False
            header = struct.unpack('>IIBBBBB', value)
            width, height, depth, color, compression, filtering, interlace = header
            if (not 0 < width <= MAX_ICON_DIMENSION or not 0 < height <= MAX_ICON_DIMENSION
                    or depth not in _DEPTHS.get(color, ()) or compression != 0
                    or filtering != 0 or interlace not in (0, 1)):
                return False
        elif kind == b'IHDR':
            return False
        elif kind == b'PLTE':
            if (palette or data_started or color in (0, 4) or not 0 < length <= 768
                    or length % 3 or (color == 3 and length // 3 > 2 ** depth)):
                return False
            palette = True
        elif kind == b'IDAT':
            if data_ended or (color == 3 and not palette):
                return False
            data_started = True
            compressed.extend(value)
        elif kind == b'IEND':
            if length or end != len(raw) or not compressed:
                return False
            # Bound inflation using IHDR, including the seven Adam7 passes.
            passes = ((0, 0, 1, 1),) if not interlace else (
                (0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4),
                (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2))
            rows = []
            for x, y, dx, dy in passes:
                w = max(0, (width - x + dx - 1) // dx)
                h = max(0, (height - y + dy - 1) // dy)
                if w and h:
                    rows.extend([1 + (w * depth * _CHANNELS[color] + 7) // 8] * h)
            expected = sum(rows)
            decoder = zlib.decompressobj()
            try:
                pixels = decoder.decompress(compressed, expected + 1)
            except zlib.error:
                return False
            if (len(pixels) != expected or not decoder.eof
                    or decoder.unused_data or decoder.unconsumed_tail):
                return False
            position = 0
            for row_size in rows:
                if pixels[position] > 4:
                    return False
                position += row_size
            return True
        elif not kind[0] & 32:  # Unknown critical chunks are not renderable PNGs.
            return False
        if data_started and kind != b'IDAT':
            data_ended = True
        offset = end
    return False


def _data_uri(raw: bytes) -> str:
    return _PREFIX + base64.b64encode(raw).decode('ascii') if _valid_png(raw) else ''


def validate_icon_data(value) -> str:
    """Accept only an already embedded, bounded PNG; never resolve a URL."""
    if (not isinstance(value, str) or not value.startswith(_PREFIX)
            or len(value) > len(_PREFIX) + 4 * ((MAX_ICON_BYTES + 2) // 3)):
        return ''
    try:
        raw = base64.b64decode(value[len(_PREFIX):], validate=True)
    except (ValueError, binascii.Error):
        return ''
    validated = _data_uri(raw)
    return validated if validated == value else ''


def _linked(path: Path) -> bool:
    info = path.lstat()
    return (stat.S_ISLNK(info.st_mode)
            or bool(getattr(info, 'st_file_attributes', 0)
                    & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400)))


def ignore_linked_icon(folder, names):
    """Do not let package copies turn a rejected icon link into trusted bytes."""
    if ICON_FILE in names:
        path = Path(folder) / ICON_FILE
        try:
            if any(_linked(parent) for parent in (path, *path.parents)):
                return [ICON_FILE]
        except OSError:
            return [ICON_FILE]
    return []


def read_icon(folder: Path, declaration) -> str:
    """Read only a declared regular icon.png, rejecting links and Windows junctions."""
    if not icon_name(declaration):
        return ''
    try:
        folder = Path(os.path.abspath(folder))
        # Inspect before resolve(): resolving first would hide linked parents.
        if any(_linked(parent) for parent in (folder, *folder.parents)):
            return ''
        path = folder / ICON_FILE
        if _linked(path):
            return ''
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_ICON_BYTES:
            return ''
        if not path.resolve(strict=True).is_relative_to(folder.resolve(strict=True)):
            return ''
        flags = os.O_RDONLY | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOFOLLOW', 0)
        flags |= getattr(os, 'O_NONBLOCK', 0)
        with os.fdopen(os.open(path, flags), 'rb') as source:
            opened = os.fstat(source.fileno())
            if (not stat.S_ISREG(opened.st_mode)
                    or (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino)):
                return ''
            raw = source.read(MAX_ICON_BYTES + 1)
        return _data_uri(raw)
    except (OSError, ValueError, RuntimeError):
        return ''
