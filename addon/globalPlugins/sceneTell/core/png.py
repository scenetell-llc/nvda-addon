"""PNG encoding, and the clipboard's DIB bitmaps turned into PNG or BMP files.

Pure Python with zlib. Channel swaps use extended slices, so nothing loops per pixel.
"""

from __future__ import annotations

import struct
import zlib
from typing import NamedTuple

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
COMPRESSION_LEVEL = 6

BI_RGB = 0
BI_BITFIELDS = 3
STANDARD_MASKS = (0x00FF0000, 0x0000FF00, 0x000000FF)

# BITMAPINFOHEADER: biSize, biWidth, biHeight, biPlanes, biBitCount, biCompression,
# biSizeImage, biXPelsPerMeter, biYPelsPerMeter, biClrUsed, biClrImportant.
_INFO_HEADER = struct.Struct("<IiiHHIIiiII")
_MASKS = struct.Struct("<III")
_FILE_HEADER = struct.Struct("<2sIHHI")


def _chunk(kind: bytes, data: bytes) -> bytes:
	crc = zlib.crc32(data, zlib.crc32(kind))
	return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", crc)


def encodePng(rgb: bytes | bytearray, width: int, height: int) -> bytes:
	"""Encode 8-bit RGB rows, top-down with no padding, as a PNG."""
	if width <= 0 or height <= 0:
		raise ValueError("width and height must be positive")
	rowBytes = width * 3
	if len(rgb) != rowBytes * height:
		raise ValueError("rgb does not hold width * height * 3 bytes")
	# Each row gets a leading filter byte of 0, which the zeroed buffer already holds.
	raw = bytearray((rowBytes + 1) * height)
	source = memoryview(rgb)
	for y in range(height):
		start = y * (rowBytes + 1) + 1
		raw[start : start + rowBytes] = source[y * rowBytes : (y + 1) * rowBytes]
	header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
	return b"".join(
		(
			PNG_SIGNATURE,
			_chunk(b"IHDR", header),
			_chunk(b"IDAT", zlib.compress(raw, COMPRESSION_LEVEL)),
			_chunk(b"IEND", b""),
		)
	)


def bgraToRgb(bgra: bytes | bytearray) -> bytearray:
	"""Turn BGRA or BGRX pixels into RGB, dropping the fourth byte."""
	count = len(bgra) // 4
	if len(bgra) != count * 4:
		raise ValueError("bgra is not a whole number of 4-byte pixels")
	rgb = bytearray(count * 3)
	rgb[0::3] = bgra[2::4]
	rgb[1::3] = bgra[1::4]
	rgb[2::3] = bgra[0::4]
	return rgb


def _bgrToRgb(bgr: bytes | bytearray) -> bytearray:
	rgb = bytearray(bgr)
	rgb[0::3] = bgr[2::3]
	rgb[2::3] = bgr[0::3]
	return rgb


class _Dib(NamedTuple):
	width: int
	# Positive for bottom-up rows, negative for top-down.
	height: int
	bitCount: int
	compression: int
	masks: tuple[int, int, int] | None
	# Where the pixels start, from the first byte of the DIB.
	offset: int


def _stride(width: int, bitCount: int) -> int:
	return (width * bitCount + 31) // 32 * 4


def _parseDib(dib: bytes) -> _Dib | None:
	if len(dib) < _INFO_HEADER.size:
		return None
	size, width, height, _planes, bitCount, compression, _image, _x, _y, clrUsed, _important = (
		_INFO_HEADER.unpack_from(dib)
	)
	if size < _INFO_HEADER.size or size > len(dib):
		return None
	offset = size
	masks: tuple[int, int, int] | None = None
	if compression == BI_BITFIELDS:
		if size >= _INFO_HEADER.size + _MASKS.size:
			# A V4 or V5 header holds the masks itself.
			masks = _MASKS.unpack_from(dib, _INFO_HEADER.size)
			# Some writers, Windows' own clipboard conversions among them, repeat the
			# masks after a large header too. Skip them only when they match and the
			# pixels still fit after them.
			inHeader = dib[_INFO_HEADER.size : _INFO_HEADER.size + _MASKS.size]
			extra = offset + _MASKS.size
			pixels = _stride(width, bitCount) * abs(height)
			if dib[offset:extra] == inHeader and len(dib) - extra >= pixels:
				offset = extra
		else:
			if len(dib) < offset + _MASKS.size:
				return None
			masks = _MASKS.unpack_from(dib, offset)
			offset += _MASKS.size
	if clrUsed:
		colors = clrUsed
	elif 0 < bitCount <= 8:
		colors = 1 << bitCount
	else:
		colors = 0
	offset += colors * 4
	if offset > len(dib):
		return None
	return _Dib(width, height, bitCount, compression, masks, offset)


def dibPixelOffset(dib: bytes) -> int | None:
	"""Where the pixels start in a packed DIB, or None if its header is unreadable."""
	info = _parseDib(dib)
	return None if info is None else info.offset


def _topDownRows(
	pixels: memoryview, stride: int, rowBytes: int, height: int, bottomUp: bool
) -> bytes | bytearray:
	if not bottomUp and stride == rowBytes:
		return pixels[: rowBytes * height].tobytes()
	rows = bytearray(rowBytes * height)
	for y in range(height):
		start = (height - 1 - y if bottomUp else y) * stride
		rows[y * rowBytes : (y + 1) * rowBytes] = pixels[start : start + rowBytes]
	return rows


def dibToPng(dib: bytes) -> bytes | None:
	"""Turn a packed DIB from CF_DIB or CF_DIBV5 into a PNG.

	Handles 24-bit and 32-bit pixels, bottom-up or top-down. Returns None for anything
	else, such as palettes, compression or unusual color masks.
	"""
	info = _parseDib(dib)
	if info is None or info.width <= 0 or info.height == 0:
		return None
	if info.bitCount == 24 and info.compression == BI_RGB:
		pixelBytes = 3
	elif info.bitCount == 32 and (
		info.compression == BI_RGB or (info.compression == BI_BITFIELDS and info.masks == STANDARD_MASKS)
	):
		pixelBytes = 4
	else:
		return None
	width = info.width
	height = abs(info.height)
	rowBytes = width * pixelBytes
	stride = _stride(width, info.bitCount)
	# Accept a last row without its padding, as some writers leave it off.
	end = info.offset + stride * (height - 1) + rowBytes
	if end > len(dib):
		return None
	rows = _topDownRows(memoryview(dib)[info.offset : end], stride, rowBytes, height, info.height > 0)
	rgb = bgraToRgb(rows) if pixelBytes == 4 else _bgrToRgb(rows)
	return encodePng(rgb, width, height)


def dibToBmp(dib: bytes) -> bytes | None:
	"""Wrap a packed DIB as a BMP file, or return None if its header is unreadable."""
	offset = dibPixelOffset(dib)
	if offset is None:
		return None
	header = _FILE_HEADER.pack(b"BM", _FILE_HEADER.size + len(dib), 0, 0, _FILE_HEADER.size + offset)
	return header + dib
