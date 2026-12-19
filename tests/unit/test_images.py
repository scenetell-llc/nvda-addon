"""Tests for PNG encoding, DIB conversion, and the screen and clipboard modules.

Run from the repository root: uv run python -m unittest tests.unit.test_images -v

The clipboard is never read or written here, because it is the user's.
"""

from __future__ import annotations

import os
import struct
import sys
import unittest
import zlib
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "addon", "globalPlugins", "sceneTell"))

from core import png  # noqa: E402

WINDOWS = sys.platform == "win32"


def chunks(data: bytes) -> list[tuple[bytes, bytes]]:
	"""Split a PNG into (type, data) chunks, checking each CRC."""
	assert data.startswith(png.PNG_SIGNATURE)
	result = []
	pos = len(png.PNG_SIGNATURE)
	while pos < len(data):
		(length,) = struct.unpack_from(">I", data, pos)
		kind = data[pos + 4 : pos + 8]
		body = data[pos + 8 : pos + 8 + length]
		(crc,) = struct.unpack_from(">I", data, pos + 8 + length)
		assert crc == zlib.crc32(kind + body), kind
		result.append((kind, body))
		pos += 12 + length
	return result


def decode(data: bytes) -> tuple[int, int, bytes]:
	"""Width, height and RGB rows of a PNG made by encodePng."""
	parts = chunks(data)
	width, height, depth, colorType, _c, _f, _i = struct.unpack(">IIBBBBB", parts[0][1])
	assert (depth, colorType) == (8, 2)
	raw = zlib.decompress(b"".join(body for kind, body in parts if kind == b"IDAT"))
	stride = width * 3 + 1
	assert len(raw) == stride * height
	assert all(raw[y * stride] == 0 for y in range(height))
	return width, height, b"".join(raw[y * stride + 1 : (y + 1) * stride] for y in range(height))


def infoHeader(
	width: int, height: int, bitCount: int, compression: int = 0, clrUsed: int = 0, size: int = 40
) -> bytes:
	header = struct.pack("<IiiHHIIiiII", size, width, height, 1, bitCount, compression, 0, 0, 0, clrUsed, 0)
	return header + bytes(size - 40)


RED, GREEN, BLUE = (255, 0, 0), (0, 255, 0), (0, 0, 255)
WHITE, BLACK, OTHER = (255, 255, 255), (0, 0, 0), (10, 20, 30)


def rgbRows(rows: list[list[tuple[int, int, int]]]) -> bytes:
	return bytes(channel for row in rows for pixel in row for channel in pixel)


class EncodePngTests(unittest.TestCase):
	def test_signature_header_and_rows(self) -> None:
		rgb = bytes(range(18))
		data = png.encodePng(rgb, 3, 2)
		self.assertTrue(data.startswith(b"\x89PNG\r\n\x1a\n"))
		parts = chunks(data)
		self.assertEqual([kind for kind, _ in parts], [b"IHDR", b"IDAT", b"IEND"])
		self.assertEqual(struct.unpack(">IIBBBBB", parts[0][1]), (3, 2, 8, 2, 0, 0, 0))
		self.assertEqual(zlib.decompress(parts[1][1]), b"\x00" + rgb[:9] + b"\x00" + rgb[9:])

	def test_accepts_a_bytearray(self) -> None:
		self.assertEqual(decode(png.encodePng(bytearray(b"\x01\x02\x03"), 1, 1)), (1, 1, b"\x01\x02\x03"))

	def test_wrong_length_or_size_is_refused(self) -> None:
		with self.assertRaises(ValueError):
			png.encodePng(bytes(17), 3, 2)
		with self.assertRaises(ValueError):
			png.encodePng(b"", 0, 0)


class BgraToRgbTests(unittest.TestCase):
	def test_swaps_and_drops_the_fourth_byte(self) -> None:
		self.assertEqual(png.bgraToRgb(bytes([1, 2, 3, 4, 5, 6, 7, 8])), bytearray([3, 2, 1, 7, 6, 5]))

	def test_bytearray_and_empty(self) -> None:
		self.assertEqual(png.bgraToRgb(bytearray([9, 8, 7, 0])), bytearray([7, 8, 9]))
		self.assertEqual(png.bgraToRgb(b""), bytearray())

	def test_partial_pixel_is_refused(self) -> None:
		with self.assertRaises(ValueError):
			png.bgraToRgb(bytes(5))


class DibToPngTests(unittest.TestCase):
	image = [[RED, GREEN, BLUE], [WHITE, BLACK, OTHER]]

	def bgrRow(self, row: list[tuple[int, int, int]], pad: int) -> bytes:
		return bytes(c for r, g, b in row for c in (b, g, r)) + bytes(pad)

	def test_24_bit_bottom_up_with_padding(self) -> None:
		# 3 pixels of 3 bytes is 9, padded to 12. Bottom-up, so the last row comes first.
		pixels = self.bgrRow(self.image[1], 3) + self.bgrRow(self.image[0], 3)
		data = png.dibToPng(infoHeader(3, 2, 24) + pixels)
		assert data is not None
		self.assertEqual(decode(data), (3, 2, rgbRows(self.image)))

	def test_24_bit_last_row_without_padding(self) -> None:
		pixels = self.bgrRow(self.image[1], 3) + self.bgrRow(self.image[0], 0)
		data = png.dibToPng(infoHeader(3, 2, 24) + pixels)
		assert data is not None
		self.assertEqual(decode(data)[2], rgbRows(self.image))

	def test_32_bit_top_down_bitfields(self) -> None:
		image = [[RED, GREEN], [BLUE, OTHER]]
		masks = struct.pack("<III", *png.STANDARD_MASKS)
		pixels = bytes(c for row in image for r, g, b in row for c in (b, g, r, 0xFF))
		data = png.dibToPng(infoHeader(2, -2, 32, png.BI_BITFIELDS) + masks + pixels)
		assert data is not None
		self.assertEqual(decode(data), (2, 2, rgbRows(image)))

	def test_32_bit_bottom_up_rgb(self) -> None:
		image = [[RED, GREEN], [BLUE, OTHER]]
		pixels = bytes(c for row in reversed(image) for r, g, b in row for c in (b, g, r, 0))
		data = png.dibToPng(infoHeader(2, 2, 32) + pixels)
		assert data is not None
		self.assertEqual(decode(data), (2, 2, rgbRows(image)))

	def test_v5_bitfields_with_and_without_repeated_masks(self) -> None:
		image = [[RED, GREEN], [BLUE, OTHER]]
		masks = struct.pack("<III", *png.STANDARD_MASKS)
		header = bytearray(infoHeader(2, -2, 32, png.BI_BITFIELDS, size=124))
		header[40:52] = masks
		pixels = bytes(c for row in image for r, g, b in row for c in (b, g, r, 0))
		for dib in (bytes(header) + pixels, bytes(header) + masks + pixels):
			data = png.dibToPng(dib)
			assert data is not None
			self.assertEqual(decode(data)[2], rgbRows(image))
		self.assertEqual(png.dibPixelOffset(bytes(header) + pixels), 124)
		self.assertEqual(png.dibPixelOffset(bytes(header) + masks + pixels), 136)

	def test_unusual_masks_are_refused(self) -> None:
		masks = struct.pack("<III", 0x000000FF, 0x0000FF00, 0x00FF0000)
		self.assertIsNone(png.dibToPng(infoHeader(1, 1, 32, png.BI_BITFIELDS) + masks + bytes(4)))

	def test_8_bit_palette_is_refused(self) -> None:
		palette = bytes([0, 0, 0, 0, 255, 255, 255, 0])
		self.assertIsNone(png.dibToPng(infoHeader(4, 1, 8, clrUsed=2) + palette + bytes([0, 1, 0, 1])))

	def test_short_or_broken_dibs_are_refused(self) -> None:
		self.assertIsNone(png.dibToPng(b""))
		self.assertIsNone(png.dibToPng(infoHeader(3, 2, 24) + bytes(10)))
		self.assertIsNone(png.dibToPng(infoHeader(3, 2, 24, size=200)))
		self.assertIsNone(png.dibToPng(infoHeader(0, 2, 24)))


class DibToBmpTests(unittest.TestCase):
	def fileHeader(self, bmp: bytes) -> tuple[bytes, int, int, int, int]:
		return struct.unpack_from("<2sIHHI", bmp)

	def test_palette_size_from_clr_used(self) -> None:
		dib = infoHeader(4, 1, 8, clrUsed=2) + bytes(8) + bytes(4)
		bmp = png.dibToBmp(dib)
		assert bmp is not None
		self.assertEqual(self.fileHeader(bmp), (b"BM", 14 + len(dib), 0, 0, 14 + 40 + 8))
		self.assertEqual(bmp[14:], dib)

	def test_full_palette_when_clr_used_is_zero(self) -> None:
		dib = infoHeader(4, 1, 8) + bytes(256 * 4) + bytes(4)
		bmp = png.dibToBmp(dib)
		assert bmp is not None
		self.assertEqual(self.fileHeader(bmp)[4], 14 + 40 + 1024)

	def test_masks_after_a_small_header(self) -> None:
		dib = infoHeader(1, 1, 16, png.BI_BITFIELDS) + struct.pack("<III", 0xF800, 0x07E0, 0x001F) + bytes(4)
		bmp = png.dibToBmp(dib)
		assert bmp is not None
		self.assertEqual(self.fileHeader(bmp)[4], 14 + 40 + 12)

	def test_broken_header(self) -> None:
		self.assertIsNone(png.dibToBmp(bytes(20)))


@unittest.skipUnless(WINDOWS, "Windows only")
class ScreenTests(unittest.TestCase):
	@classmethod
	def setUpClass(cls) -> None:
		import screen

		cls.screen = screen

	def test_captures_a_small_rectangle(self) -> None:
		left, top, _w, _h = self.screen.virtualScreenRect()
		pixels, width, height = self.screen.captureRect(left, top, 10, 20)
		self.assertEqual((width, height), (10, 20))
		self.assertEqual(len(pixels), width * height * 4)

	def test_a_rectangle_over_the_edge_is_clipped(self) -> None:
		left, top, _w, _h = self.screen.virtualScreenRect()
		pixels, width, height = self.screen.captureRect(left - 10, top - 5, 50, 25)
		self.assertEqual((width, height, len(pixels)), (40, 20, 40 * 20 * 4))

	def test_black_is_black_whatever_the_fourth_byte(self) -> None:
		for fourth in (0, 255):
			black = bytes((0, 0, 0, fourth)) * 100
			self.assertTrue(self.screen.isBlack(black))
			for color in range(3):
				dot = bytearray(black)
				dot[200 + color] = 1
				self.assertFalse(self.screen.isBlack(bytes(dot)))

	def test_off_screen_is_refused(self) -> None:
		left, top, _w, _h = self.screen.virtualScreenRect()
		with self.assertRaises(ValueError):
			self.screen.captureRect(left - 100, top, 50, 50)

	def test_foreground_monitor_is_on_screen(self) -> None:
		left, top, width, height = self.screen.foregroundMonitorRect()
		screenLeft, screenTop, screenWidth, screenHeight = self.screen.virtualScreenRect()
		self.assertGreater(width, 0)
		self.assertGreater(height, 0)
		self.assertGreaterEqual(left, screenLeft)
		self.assertGreaterEqual(top, screenTop)
		self.assertLessEqual(left + width, screenLeft + screenWidth)
		self.assertLessEqual(top + height, screenTop + screenHeight)


@unittest.skipUnless(WINDOWS, "Windows only")
class ClipboardTests(unittest.TestCase):
	def test_imports(self) -> None:
		import clipboard

		self.assertTrue(callable(clipboard.readImage))

	def test_a_bitmap_comes_as_a_jpeg_and_as_a_png_where_windows_makes_none(self) -> None:
		import clipboard

		user32 = mock.Mock()
		user32.RegisterClipboardFormatW.return_value = 0
		user32.IsClipboardFormatAvailable = lambda kind: kind == clipboard.CF_DIB
		dib = infoHeader(40, 30, 32) + bytes([10, 20, 200, 0]) * 1200
		with (
			mock.patch.object(clipboard, "_libs", return_value=(user32, None, None)),
			mock.patch.object(clipboard, "_open"),
			mock.patch.object(clipboard, "_data", return_value=dib),
		):
			kind, data = clipboard.readImage() or ("", b"")
			self.assertEqual((kind, bytes(data)[:3]), ("jpeg", b"\xff\xd8\xff"))
			with mock.patch.object(clipboard.picture, "jpeg", side_effect=clipboard.picture.NoCopy):
				kind, data = clipboard.readImage() or ("", b"")
			self.assertEqual((kind, decode(bytes(data))[2][:3]), ("png", bytes([200, 20, 10])))
		self.assertEqual(user32.CloseClipboard.call_count, 2)


if __name__ == "__main__":
	unittest.main()
