"""Small JPEG copies of a picture, made by the image code in Windows (WIC), to send for description.

A copy goes up, never the file. It arrives in a fraction of the time the file takes.

A copy holds the picture and nothing else. Where a photo was taken stays in the file.

Every call blocks, so it runs on a background thread. It lets go of Python's lock while
Windows works, so NVDA goes on as usual, and two threads can make two copies at once.
"""

from __future__ import annotations

import contextlib
import ctypes
import math
import re
import struct
import uuid
from collections.abc import Callable, Iterator
from ctypes import byref, wintypes
from typing import Any

# The copy for a short description, and the one for a long description, which needs its small print.
SMALL_MEGAPIXELS = 1.0
FULL_MEGAPIXELS = 8.0
# The longest side of a copy of the screen.
SCREEN_MAX_SIDE = 2048
# A picture larger than this is too large to describe, so it isn't read here either.
MOST_MEGAPIXELS = 100
QUALITY = 0.9


class NoCopy(Exception):
	"""Windows can't make a faithful copy of this picture. The picture itself is sent instead."""


def _guid(text: str) -> bytes:
	return uuid.UUID(text).bytes_le


_FACTORY = _guid("317d06e8-5f24-433d-bdf7-79ce68d8abc2")
_IFACTORY = _guid("ec5ec8a9-c395-4314-9c77-54d7a935ff70")
_JPEG = _guid("19e4a5aa-5662-4fc5-a0c0-1758028e1057")
_PNG = _guid("1b7cfaf4-713f-473c-bbcd-6137425faeaf")
_GIF = _guid("1f8a5601-7d4d-4cbd-9c82-1bc8d4eeb9a5")
_BMP = _guid("0af1d87e-fcfe-4188-bdeb-a7906471cbe3")
_TIFF = _guid("163bcc30-e2e9-4f0b-961d-a3e9fdb788a3")
_WEBP = _guid("e094b0e2-67f2-45b3-b0ea-115337ca7cf3")
_HEIC = _guid("e1e62521-6787-405b-a339-500715b5763f")
# How each kind of picture that SceneTell takes begins. Windows is told the kind, or a file
# could choose any decoder on the PC.
_BEGINNINGS = {
	rb"\xff\xd8\xff": _JPEG,
	rb"\x89PNG\r\n\x1a\n": _PNG,
	rb"GIF8": _GIF,
	rb"BM": _BMP,
	rb"II\*\0|MM\0\*": _TIFF,
	rb"RIFF....WEBP": _WEBP,
	rb"....ftyp": _HEIC,
}

# Most of Windows' pixel formats are one GUID with another last byte.
_FORMATS = _guid("6fddc324-4e03-4bfe-b185-3d77768dc900")[:-1]
_GRAY, _BGR, _RGB, _BGRX, _BGRA = (_FORMATS + bytes([n]) for n in (0x08, 0x0C, 0x0D, 0x0E, 0x0F))
_ALPHA = _guid("e6cd0116-eeba-4161-aa85-27dd9fb3a895")
_OPAQUE = {_GRAY, _BGR, _RGB, _BGRX}
# The other formats whose colors Windows knows without a color profile. They may have
# see-through parts. CMYK and HDR are not here.
_MIXED = {_FORMATS + bytes([n]) for n in (*range(0x01, 0x11), 0x15, 0x16, 0x17)} - _OPAQUE

# How to turn a picture upright, by its EXIF orientation: 8 to swap left and right, or 16 to
# swap top and bottom, and then clockwise in quarter turns.
_TURNS = {2: 8, 3: 2, 4: 16, 5: 8 | 3, 6: 1, 7: 8 | 1, 8: 3}
# The same in a PNG, where Windows doesn't read it.
_PNG_TURN = re.compile(
	rb"eXIf.{8,400}?(?:\x01\x12\0\x03\0\0\0\x01\0|\x12\x01\x03\0\x01\0\0\0)([\x02-\x08])", re.DOTALL
)

_IN_PROCESS = 1
_SYSTEM32 = 0x800
_HIGH_QUALITY_CUBIC = 4
_CACHE_ON_LOAD = 2
_NO_CACHE = 2
_FROM_HERE = 1
_VT_R4 = 4
_VT_UI2 = 18

_POINTER, _UINT = ctypes.c_void_p, wintypes.UINT


def _method(index: int, *arguments: Any) -> Any:
	"""A COM method, by its place in its interface. It raises OSError when it fails."""
	return ctypes.WINFUNCTYPE(ctypes.HRESULT, *arguments)(index, "WIC")


_release = ctypes.WINFUNCTYPE(wintypes.ULONG)(2, "Release")
_createDecoder = _method(7, _POINTER, _POINTER, _POINTER)
_createEncoder = _method(8, _POINTER, _POINTER, _POINTER)
_createScaler = _method(11, _POINTER)
_createRotator = _method(13, _POINTER)
_createStream = _method(14, _POINTER)
_createBitmap = _method(18, _POINTER, _UINT, _POINTER)
_createBitmapOfPixels = _method(20, _UINT, _UINT, _POINTER, _UINT, _UINT, _POINTER, _POINTER)
_streamSeek = _method(5, ctypes.c_int64, _UINT, _POINTER)
_streamOver = _method(16, _POINTER, _UINT)
_decoderOpen = _method(4, _POINTER, _UINT)
_decoderFrame = _method(13, _UINT, _POINTER)
_sourceSize = _method(3, _POINTER, _POINTER)
_sourceFormat = _method(4, _POINTER)
_sourcePixels = _method(7, _POINTER, _UINT, _UINT, _POINTER)
_sourceMetadata = _method(8, _POINTER)
_metadataNamed = _method(5, wintypes.LPCWSTR, _POINTER)
_scale = _method(8, _POINTER, _UINT, _UINT, _UINT)
_rotate = _method(8, _POINTER, _UINT)
_encoderOpen = _method(3, _POINTER, _UINT)
_encoderFrame = _method(10, _POINTER, _POINTER)
_encoderCommit = _method(11)
_optionsWrite = _method(4, _UINT, _POINTER, _POINTER)
_frameOpen = _method(3, _POINTER)
_frameSize = _method(4, _UINT, _UINT)
_frameFormat = _method(6, _POINTER)
_frameWrite = _method(11, _POINTER, _POINTER)
_frameCommit = _method(12)


class _Value(ctypes.Union):
	_fields_ = [("real", ctypes.c_float), ("short", wintypes.WORD), ("room", ctypes.c_ubyte * 16)]


class _Variant(ctypes.Structure):
	_fields_ = [("kind", wintypes.WORD), ("reserved", wintypes.WORD * 3), ("value", _Value)]


class _Option(ctypes.Structure):
	_fields_ = [
		("kind", wintypes.DWORD),
		("type", wintypes.WORD),
		("format", wintypes.WORD),
		("hint", wintypes.DWORD),
		("name", wintypes.LPCWSTR),
		("classId", ctypes.c_ubyte * 16),
	]


_ole32: Any = None
_wic: Any = None


def _load() -> None:
	"""Load Windows' COM and image code, through handles of our own. A call that fails raises OSError."""
	global _ole32, _wic
	if _wic is None:
		ole32 = ctypes.OleDLL("ole32.dll", winmode=_SYSTEM32)
		ole32.CoUninitialize.restype = None
		# Set once it is ready, since two threads may come here at once.
		_ole32 = ole32
		_wic = ctypes.OleDLL("windowscodecs.dll", winmode=_SYSTEM32)


# Calls a method whose last argument is a place for the object it makes, and gives the object.
_Make = Callable[..., ctypes.c_void_p]


@contextlib.contextmanager
def _windows() -> Iterator[tuple[_Make, ctypes.c_void_p]]:
	"""A `_Make`, and WIC's factory. Every object made is let go of at the end.

	Whatever Windows refuses in between raises `NoCopy`.
	"""
	_load()
	made: list[ctypes.c_void_p] = []

	def make(method: Any, *arguments: Any) -> ctypes.c_void_p:
		made.append(ctypes.c_void_p())
		method(*arguments, byref(made[-1]))
		return made[-1]

	try:
		_ole32.CoInitializeEx(None, 0)
		joined = True
	except OSError:
		joined = False  # The thread already uses COM in the other way, which serves as well.
	try:
		yield make, make(_ole32.CoCreateInstance, _FACTORY, None, _IN_PROCESS, _IFACTORY)
	except OSError as e:
		raise NoCopy(str(e)) from None
	finally:
		for one in reversed(made):
			if one:
				_release(one)
		if joined:
			_ole32.CoUninitialize()


def jpeg(data: bytes, megapixels: float) -> bytes:
	"""A JPEG of at most so many megapixels of the picture in a file's bytes, upright.

	Raises `NoCopy` when Windows can't read the picture, as many PCs can't read HEIC, and
	when a copy would not look like it, as one with see-through parts or in CMYK.
	"""
	kind = next((kind for start, kind in _BEGINNINGS.items() if re.match(start, data, re.DOTALL)), None)
	if kind is None:
		raise NoCopy("not a kind of picture that SceneTell takes")
	if kind == _HEIC and not (b"grid" in data and b"colrprof" in data):
		# Windows gets the colors right in an iPhone's HEIC, which is a grid of tiles with a
		# color profile. In others it often takes them for another standard's.
		raise NoCopy("a HEIC that is not laid out as an iPhone's")
	if kind == _PNG and b"IEND" not in data:
		raise NoCopy("a PNG that is cut off, whose missing part Windows makes black")
	with _windows() as (make, factory):
		stream = make(_createStream, factory)
		_streamOver(stream, data, len(data))
		decoder = make(_createDecoder, factory, kind, None)
		_decoderOpen(decoder, stream, 0)
		frame = make(_decoderFrame, decoder, 0)
		if kind == _GIF and _size(frame) != struct.unpack_from("<HH", data, 6):
			raise NoCopy("a GIF that begins with part of its picture")
		found = ctypes.create_string_buffer(16)
		_sourceFormat(frame, found)
		pixelFormat = found.raw
		if pixelFormat not in _OPAQUE | _MIXED:
			raise NoCopy(f"pixel format {uuid.UUID(bytes_le=pixelFormat)}")
		turn = _turn(make, frame)
		if kind == _PNG and (said := _PNG_TURN.search(data)):
			turn = _TURNS[said[1][0]]
		return _copy(make, factory, frame, megapixels, turn=turn, mixed=pixelFormat in _MIXED)


def jpegOfPixels(pixels: bytes, width: int, height: int, megapixels: float) -> bytes:
	"""A JPEG of at most so many megapixels of a picture of the screen.

	`pixels` are rows from the top down with no padding, in BGRX, as Windows gives them, or
	in RGB. No side of the copy is over `SCREEN_MAX_SIDE`.
	"""
	stride = len(pixels) // height
	pixelFormat = _RGB if stride == width * 3 else _BGRX
	with _windows() as (make, factory):
		bitmap = make(_createBitmapOfPixels, factory, width, height, pixelFormat, stride, len(pixels), pixels)
		return _copy(make, factory, bitmap, megapixels, maxSide=SCREEN_MAX_SIDE)


def _size(source: ctypes.c_void_p) -> tuple[int, int]:
	width, height = wintypes.UINT(), wintypes.UINT()
	_sourceSize(source, byref(width), byref(height))
	return width.value, height.value


def _turn(make: _Make, frame: ctypes.c_void_p) -> int:
	"""How to turn a picture upright, as in `_TURNS`, or 0. Windows turns a HEIC by itself."""
	found = _Variant()
	with contextlib.suppress(OSError):  # A BMP has no metadata at all.
		reader = make(_sourceMetadata, frame)
		for place in ("/app1/ifd/{ushort=274}", "/ifd/{ushort=274}"):
			with contextlib.suppress(OSError):
				_metadataNamed(reader, place, byref(found))
				turn = _TURNS.get(found.value.short, 0) if found.kind == _VT_UI2 else 0
				_ole32.PropVariantClear(byref(found))
				return turn
	return 0


def _copy(
	make: _Make,
	factory: ctypes.c_void_p,
	source: ctypes.c_void_p,
	megapixels: float,
	*,
	maxSide: float = math.inf,
	turn: int = 0,
	mixed: bool = False,
) -> bytes:
	"""`source` as a JPEG. `mixed` says that its pixels are in one of the `_MIXED` formats."""
	width, height = _size(source)
	if not 0 < width * height <= MOST_MEGAPIXELS * 1_000_000:
		raise NoCopy(f"{width} by {height} pixels")
	shrink = min(1, math.sqrt(megapixels * 1_000_000 / (width * height)), maxSide / max(width, height))
	# Even sides, as a JPEG keeps one color for two by two pixels.
	width, height = int(width * shrink) // 2 * 2, int(height * shrink) // 2 * 2
	if not width or not height:
		raise NoCopy("too narrow")
	if mixed:
		source = make(_wic.WICConvertBitmapSource, _BGRA, source)
	if shrink < 1:
		scaler = make(_createScaler, factory)
		_scale(scaler, source, width, height, _HIGH_QUALITY_CUBIC)
		source = scaler
	if mixed:
		# Held in memory, because it is read twice.
		source = make(_createBitmap, factory, source, _CACHE_ON_LOAD)
		alpha = ctypes.create_string_buffer(width * height)
		seen = make(_wic.WICConvertBitmapSource, _ALPHA, source)
		_sourcePixels(seen, _rect(width, height), width, len(alpha), alpha)
		if alpha.raw != b"\xff" * len(alpha):
			raise NoCopy("see-through parts")
	source = make(_wic.WICConvertBitmapSource, _BGR, source)
	if turn:
		# Held in memory, because a turn reads it column by column.
		source = make(_createBitmap, factory, source, _CACHE_ON_LOAD)
		rotator = make(_createRotator, factory)
		_rotate(rotator, source, turn)
		source = rotator
		if turn & 1:
			width, height = height, width
	return _encoded(make, factory, source, width, height)


def _rect(width: int, height: int) -> Any:
	return (ctypes.c_int * 4)(0, 0, width, height)


def _encoded(
	make: _Make, factory: ctypes.c_void_p, source: ctypes.c_void_p, width: int, height: int
) -> bytes:
	"""The JPEG of `source`, less any last odd row or column. Nothing but the picture goes in it."""
	# Even noise takes less than a byte for each pixel.
	room = ctypes.create_string_buffer(width * height + 0x10000)
	stream = make(_createStream, factory)
	_streamOver(stream, room, len(room))
	encoder = make(_createEncoder, factory, _JPEG, None)
	_encoderOpen(encoder, stream, _NO_CACHE)
	frame = make(lambda place: None)  # A place only, for the first of the two that come next.
	options = make(_encoderFrame, encoder, byref(frame))
	quality = _Variant(kind=_VT_R4, value=_Value(real=QUALITY))
	_optionsWrite(options, 1, byref(_Option(name="ImageQuality")), byref(quality))
	_frameOpen(frame, options)
	_frameSize(frame, width, height)
	_frameFormat(frame, ctypes.create_string_buffer(_BGR, 16))
	_frameWrite(frame, source, _rect(width, height))
	_frameCommit(frame)
	_encoderCommit(encoder)
	length = ctypes.c_uint64()
	_streamSeek(stream, 0, _FROM_HERE, byref(length))
	return ctypes.string_at(room, length.value)
