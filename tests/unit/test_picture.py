"""Tests for the JPEG copies that Windows' image code makes.

Run from the repository root: uv run python -m unittest tests.unit.test_picture -v

Every picture is made here, so none is in the repository. HEIC needs a Windows extension that
not every PC has, and nothing here can make one, so only what is done without it is tested.
"""

from __future__ import annotations

import base64
import ctypes
import os
import struct
import sys
import threading
import unittest
import uuid
import zlib
from typing import Any
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "addon", "globalPlugins", "sceneTell"))

from core import picture, png  # noqa: E402

RED, GREEN, BLUE, WHITE = (220, 30, 40), (40, 180, 60), (50, 70, 200), (255, 255, 255)
# The colors of a picture's corners: top left, top right, bottom left, bottom right.
CORNERS = [RED, GREEN, BLUE, WHITE]


def quarters(width: int, height: int, colors: list[tuple[int, ...]] = CORNERS) -> bytes:
	"""Rows of a picture whose four quarters each have a color."""
	left, right = width // 2, width - width // 2
	top, bottom = (bytes(a) * left + bytes(b) * right for a, b in (colors[:2], colors[2:]))
	return top * (height // 2) + bottom * (height - height // 2)


def pngOf(rows: bytes, width: int, height: int, colorType: int, depth: int = 8, extra: bytes = b"") -> bytes:
	stride = len(rows) // height
	raw = b"".join(b"\0" + rows[y * stride : (y + 1) * stride] for y in range(height))
	header = struct.pack(">IIBBBBB", width, height, depth, colorType, 0, 0, 0)
	chunks = png._chunk(b"IHDR", header) + extra + png._chunk(b"IDAT", zlib.compress(raw))
	return png.PNG_SIGNATURE + chunks + png._chunk(b"IEND", b"")


def exif(orientation: int, order: str = ">") -> bytes:
	"""EXIF data with an orientation, and a place as a phone writes one."""
	mark = b"MM" if order == ">" else b"II"
	head = mark + struct.pack(order + "HIH", 42, 8, 2)
	turn = struct.pack(order + "HHIHH", 0x112, 3, 1, orientation, 0)
	place = struct.pack(order + "HHII", 0x8825, 4, 1, 38)
	gps = struct.pack(order + "HHHI4sI", 1, 1, 2, 2, b"N\0\0\0", 0)
	return head + turn + place + struct.pack(order + "I", 0) + gps


def jpegWith(orientation: int, width: int = 60, height: int = 40) -> bytes:
	"""A JPEG that says how to turn it, with a place, a color profile and a comment in it."""
	plain = picture.jpeg(png.encodePng(quarters(width, height), width, height), 8)
	parts = (
		(0xE1, b"Exif\0\0" + exif(orientation)),
		(0xE2, b"ICC_PROFILE\0\x01\x01" + bytes(200)),
		(0xFE, b"taken at home"),
	)
	return plain[:2] + b"".join(struct.pack(">BBH", 0xFF, m, len(b) + 2) + b for m, b in parts) + plain[2:]


def tiffOf(
	rows: bytes, width: int, height: int, photometric: int, samples: int, orientation: int = 1
) -> bytes:
	tags = [
		(256, width),
		(257, height),
		(258, 8),
		(259, 1),
		(262, photometric),
		(273, 8),
		(274, orientation),
		(277, samples),
		(278, height),
		(279, len(rows)),
	]
	if samples > 1:
		# The bits of each sample don't fit in the entry, so they go at the end.
		tags[2] = (258, 8 + len(rows) + 2 + 12 * len(tags) + 4)
	entries = b"".join(
		struct.pack("<HHII", tag, 3 if tag == 258 else 4 if tag in (273, 279) else 3, 1, value)
		if tag != 258 or samples == 1
		else struct.pack("<HHII", tag, 3, samples, value)
		for tag, value in tags
	)
	directory = struct.pack("<H", len(tags)) + entries + bytes(4)
	return b"II*\0" + struct.pack("<I", 8 + len(rows)) + rows + directory + struct.pack("<H", 8) * samples


def markers(jpeg: bytes) -> list[int]:
	"""The kinds of a JPEG's parts, up to its pixels."""
	assert jpeg[:2] == b"\xff\xd8" and jpeg[-2:] == b"\xff\xd9"
	found, at = [], 2
	while True:
		mark, kind, length = struct.unpack_from(">BBH", jpeg, at)
		assert mark == 0xFF
		found.append(kind)
		at += 2 + length
		if kind == 0xDA:
			return found


def seen(jpeg: bytes) -> tuple[int, int, list[tuple[int, ...]]]:
	"""A JPEG's width, its height, and the colors in the middle of its quarters."""
	with picture._windows() as (make, factory):
		stream = make(picture._createStream, factory)
		picture._streamOver(stream, jpeg, len(jpeg))
		decoder = make(picture._createDecoder, factory, picture._JPEG, None)
		picture._decoderOpen(decoder, stream, 0)
		frame = make(picture._decoderFrame, decoder, 0)
		width, height = picture._size(frame)
		rows = ctypes.create_string_buffer(width * height * 3)
		source = make(picture._wic.WICConvertBitmapSource, picture._RGB, frame)
		picture._sourcePixels(source, None, width * 3, len(rows), rows)
	at = [(y * width + x) * 3 for y in (height // 4, height * 3 // 4) for x in (width // 4, width * 3 // 4)]
	return width, height, [tuple(rows.raw[i : i + 3]) for i in at]


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class PictureTests(unittest.TestCase):
	def assertSeen(
		self, jpeg: bytes, size: tuple[int, int], colors: list[tuple[int, int, int]], off: int = 4
	) -> None:
		width, height, found = seen(jpeg)
		self.assertEqual((width, height), size)
		for one, other in zip(found, colors, strict=True):
			self.assertLessEqual(
				max(abs(a - b) for a, b in zip(one, other, strict=True)), off, (found, colors)
			)

	def refused(self, data: bytes, why: str = "") -> None:
		with self.assertRaisesRegex(picture.NoCopy, why):
			picture.jpeg(data, 8)

	def test_a_small_picture_keeps_its_size_and_colors(self) -> None:
		data = png.encodePng(quarters(60, 40), 60, 40)
		self.assertSeen(picture.jpeg(data, 8), (60, 40), CORNERS)

	def test_a_large_one_is_shrunk_to_the_megapixels_with_even_sides(self) -> None:
		data = png.encodePng(quarters(601, 401), 601, 401)
		width, height, _colors = seen(picture.jpeg(data, 0.1))
		self.assertEqual((width % 2, height % 2), (0, 0))
		self.assertTrue(95_000 < width * height <= 100_000, (width, height))
		self.assertAlmostEqual(width / height, 601 / 401, delta=0.01)
		self.assertSeen(picture.jpeg(data, 8), (600, 400), CORNERS)

	def test_a_copy_holds_the_picture_and_nothing_else(self) -> None:
		data = jpegWith(1)
		self.assertTrue({0xE1, 0xE2, 0xFE} <= set(markers(data)), "the file does hold more")
		for copy in (
			picture.jpeg(data, 8),
			picture.jpeg(data, 0.001),
			picture.jpeg(jpegWith(6), 8),
			picture.jpegOfPixels(bytes(40 * 40 * 4), 40, 40, 1),
		):
			found = markers(copy)
			self.assertEqual((found[0], found.count(0xE0)), (0xE0, 1))
			self.assertLessEqual(set(found), {0xE0, 0xDB, 0xC4, 0xC0, 0xDA})
			at = copy.index(b"\xff\xc0")
			# 8 bits, three channels, and one color for two by two pixels.
			self.assertEqual((copy[at + 4], copy[at + 9], copy[at + 11]), (8, 3, 0x22))

	def test_every_exif_turn(self) -> None:
		a, b, c, d = CORNERS
		upright = {
			0: (a, b, c, d),
			1: (a, b, c, d),
			2: (b, a, d, c),
			3: (d, c, b, a),
			4: (c, d, a, b),
			5: (a, c, b, d),
			6: (c, a, d, b),
			7: (d, b, c, a),
			8: (b, d, a, c),
			9: (a, b, c, d),
		}
		for orientation, corners in upright.items():
			with self.subTest(orientation=orientation):
				size = (40, 60) if orientation in (5, 6, 7, 8) else (60, 40)
				self.assertSeen(picture.jpeg(jpegWith(orientation), 8), size, list(corners), off=8)

	def test_a_turned_png_and_tiff(self) -> None:
		a, b, c, d = CORNERS
		for order in "<>":
			turned = png._chunk(b"eXIf", exif(6, order))
			data = pngOf(quarters(60, 40), 60, 40, 2, extra=turned)
			self.assertSeen(picture.jpeg(data, 8), (40, 60), [c, a, d, b])
		upright = pngOf(quarters(60, 40), 60, 40, 2, extra=png._chunk(b"eXIf", exif(1)))
		self.assertSeen(picture.jpeg(upright, 8), (60, 40), CORNERS)
		data = tiffOf(quarters(60, 40), 60, 40, photometric=2, samples=3, orientation=8)
		self.assertSeen(picture.jpeg(data, 8), (40, 60), [b, d, a, c])

	def test_the_ways_a_png_stores_colors(self) -> None:
		opaque = [(*color, 255) for color in CORNERS]
		deep = [tuple(n for channel in color for n in (channel, channel)) for color in opaque]
		for name, data in (
			("32-bit", pngOf(quarters(60, 40, opaque), 60, 40, 6)),
			("64-bit", pngOf(quarters(60, 40, deep), 60, 40, 6, depth=16)),
			("48-bit", pngOf(quarters(60, 40, [c[:6] for c in deep]), 60, 40, 2, depth=16)),
			(
				"palette",
				pngOf(
					quarters(60, 40, [(0,), (1,), (2,), (3,)]),
					60,
					40,
					3,
					extra=png._chunk(b"PLTE", bytes(n for color in CORNERS for n in color)),
				),
			),
		):
			with self.subTest(name):
				self.assertSeen(picture.jpeg(data, 8), (60, 40), CORNERS)
		gray = [(n,) * 3 for n in (0, 90, 180, 255)]
		data = pngOf(quarters(60, 40, [g[:1] for g in gray]), 60, 40, 0)
		self.assertSeen(picture.jpeg(data, 8), (60, 40), gray)

	def test_see_through_parts_are_refused_however_small(self) -> None:
		rows = bytearray(quarters(600, 400, [(*color, 255) for color in CORNERS]))
		rows[(200 * 600 + 300) * 4 + 3] = 0
		data = pngOf(bytes(rows), 600, 400, 6)
		for megapixels in (8, 0.06):
			with self.assertRaisesRegex(picture.NoCopy, "see-through"):
				picture.jpeg(data, megapixels)
		clearRed = png._chunk(b"tRNS", struct.pack(">HHH", *RED))
		self.refused(pngOf(quarters(60, 40), 60, 40, 2, extra=clearRed), "see-through")

	def test_cmyk_is_refused(self) -> None:
		self.refused(tiffOf(bytes(60 * 40 * 4), 60, 40, photometric=5, samples=4), "pixel format")

	def test_other_files_are_refused(self) -> None:
		for data in (
			b"",
			b"hello there",
			b"\xff\xd8\xff",
			b"\xff\xd8\xff" + os.urandom(3000),
			b"BM" + bytes(90),
		):
			self.refused(data)
		whole = png.encodePng(quarters(600, 400), 600, 400)
		for end in (8, 20, 33, 60):
			self.refused(whole[:end])
		self.refused(png.encodePng(bytes(60 * 3), 60, 1), "too narrow")

	def test_a_huge_picture_is_refused_before_it_is_read(self) -> None:
		header = struct.pack(">II", 60000, 60000)
		small = png.encodePng(quarters(60, 40), 60, 40)
		body = header + small[24:29]
		huge = small[:16] + body + struct.pack(">I", zlib.crc32(b"IHDR" + body)) + small[33:]
		self.refused(huge, "60000 by 60000")

	def test_a_gif_that_begins_with_part_of_its_picture_is_refused(self) -> None:
		gif = base64.b64decode("R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw==")
		self.refused(gif, "too narrow")
		self.refused(gif[:6] + struct.pack("<HH", 9, 9) + gif[10:], "part of its picture")

	def test_only_an_iphones_heic_is_tried(self) -> None:
		self.refused(b"\0\0\0\x18ftypheic" + bytes(500), "iPhone")

	def test_a_pc_without_the_decoder(self) -> None:
		none = {start: uuid.uuid4().bytes_le for start in picture._BEGINNINGS}
		with mock.patch.dict(picture._BEGINNINGS, none):
			self.refused(png.encodePng(quarters(60, 40), 60, 40), "WinError")

	def test_everything_is_let_go_of_when_it_fails_half_way(self) -> None:
		data = png.encodePng(quarters(60, 40), 60, 40)
		left: list[int] = []
		real = picture._release
		with (
			mock.patch.object(picture, "_release", lambda one: left.append(real(one))),
			mock.patch.object(picture, "_frameWrite", side_effect=OSError("disk full")),
		):
			self.refused(data, "disk full")
		self.assertGreater(len(left), 8)
		self.assertEqual(left[-1], 0, "the factory, let go of last, is in no one's hands")

	def test_pixels_of_the_screen(self) -> None:
		bgrx = [(b, g, r, 7) for r, g, b in CORNERS]
		self.assertSeen(picture.jpegOfPixels(quarters(60, 40, bgrx), 60, 40, 8), (60, 40), CORNERS)
		self.assertSeen(picture.jpegOfPixels(quarters(61, 41), 61, 41, 8), (60, 40), CORNERS)
		wide = picture.jpegOfPixels(quarters(4000, 100, bgrx), 4000, 100, 8)
		self.assertSeen(wide, (picture.SCREEN_MAX_SIDE, 50), CORNERS)

	def test_threads_at_once_and_one_that_uses_com_another_way(self) -> None:
		data = png.encodePng(quarters(600, 400), 600, 400)
		alone = picture.jpeg(data, 0.1)
		made: list[Any] = []

		def run(apartment: int | None) -> None:
			ole32 = ctypes.WinDLL("ole32")
			if apartment is not None:
				ole32.CoInitializeEx(None, apartment)
			made.append(picture.jpeg(data, 0.1))
			if apartment is not None:
				# 1 says that the thread is still as it was.
				made.append(ole32.CoInitializeEx(None, apartment))

		threads = [threading.Thread(target=run, args=(one,)) for one in (None, None, None, 2)]
		for thread in threads:
			thread.start()
		for thread in threads:
			thread.join()
		self.assertEqual(sorted(made, key=str), sorted([alone] * 4 + [1], key=str))


if __name__ == "__main__":
	unittest.main()
