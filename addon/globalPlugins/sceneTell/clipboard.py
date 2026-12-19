"""Files or an image from the clipboard, safe to read on a background thread.

It only reads: it never empties or sets the clipboard.

ctypes against our own user32, kernel32 and shell32 handles, so setting argtypes here
touches no other add-on's use of the shared `ctypes.windll`.
"""

from __future__ import annotations

import contextlib
import ctypes
import time
from ctypes import wintypes
from typing import Any

if __package__:
	from .core import picture, png
else:
	# Loaded on its own, as the unit tests do, with this folder on sys.path.
	from core import picture, png

HANDLE = ctypes.c_void_p

CF_DIB = 8
CF_HDROP = 15
CF_DIBV5 = 17
OPEN_ATTEMPTS = 5
OPEN_RETRY_SECONDS = 0.05
DRAG_QUERY_COUNT = 0xFFFFFFFF

_user32: Any = None
_kernel32: Any = None
_shell32: Any = None


def _libs() -> tuple[Any, Any, Any]:
	global _user32, _kernel32, _shell32
	if _shell32 is None:
		user32 = ctypes.WinDLL("user32", use_last_error=True)
		user32.OpenClipboard.argtypes = [HANDLE]
		user32.OpenClipboard.restype = wintypes.BOOL
		user32.CloseClipboard.argtypes = []
		user32.CloseClipboard.restype = wintypes.BOOL
		user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
		user32.IsClipboardFormatAvailable.restype = wintypes.BOOL
		user32.GetClipboardData.argtypes = [wintypes.UINT]
		user32.GetClipboardData.restype = HANDLE
		user32.RegisterClipboardFormatW.argtypes = [wintypes.LPCWSTR]
		user32.RegisterClipboardFormatW.restype = wintypes.UINT
		kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
		kernel32.GlobalLock.argtypes = [HANDLE]
		kernel32.GlobalLock.restype = ctypes.c_void_p
		kernel32.GlobalUnlock.argtypes = [HANDLE]
		kernel32.GlobalUnlock.restype = wintypes.BOOL
		kernel32.GlobalSize.argtypes = [HANDLE]
		kernel32.GlobalSize.restype = ctypes.c_size_t
		shell32 = ctypes.WinDLL("shell32", use_last_error=True)
		shell32.DragQueryFileW.argtypes = [HANDLE, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT]
		shell32.DragQueryFileW.restype = wintypes.UINT
		_user32 = user32
		_kernel32 = kernel32
		_shell32 = shell32
	return _user32, _kernel32, _shell32


def _error(name: str) -> OSError:
	code = ctypes.get_last_error()
	if code:
		return ctypes.WinError(code, f"{name} failed: {ctypes.FormatError(code).strip()}")
	return OSError(f"{name} failed")


def _open(user32: Any) -> None:
	for attempt in range(OPEN_ATTEMPTS):
		if user32.OpenClipboard(None):
			return
		if attempt < OPEN_ATTEMPTS - 1:
			time.sleep(OPEN_RETRY_SECONDS)
	raise _error("OpenClipboard")


def _data(user32: Any, kernel32: Any, clipboardFormat: int) -> bytes | None:
	handle = user32.GetClipboardData(clipboardFormat)
	if not handle:
		return None
	size = kernel32.GlobalSize(handle)
	if not size:
		return None
	pointer = kernel32.GlobalLock(handle)
	if not pointer:
		return None
	try:
		return ctypes.string_at(pointer, size)
	finally:
		kernel32.GlobalUnlock(handle)


def _files(user32: Any, shell32: Any) -> list[str]:
	drop = user32.GetClipboardData(CF_HDROP)
	if not drop:
		return []
	paths: list[str] = []
	for index in range(shell32.DragQueryFileW(drop, DRAG_QUERY_COUNT, None, 0)):
		length = shell32.DragQueryFileW(drop, index, None, 0)
		buffer = ctypes.create_unicode_buffer(length + 1)
		if shell32.DragQueryFileW(drop, index, buffer, length + 1):
			paths.append(buffer.value)
	return paths


def readImage() -> tuple[str, object] | None:
	"""Files or an image from the clipboard, or None if it holds neither.

	Returns ("files", paths) for files copied in Explorer. An image comes as ("png", data),
	or a bitmap, such as Print Screen's, as ("jpeg", data). One that Windows can't make a
	JPEG of, such as one that says it is see-through, comes as "png" or "bmp". Waits about a
	fifth of a second for another program to let go of the clipboard, then raises OSError.
	"""
	user32, kernel32, shell32 = _libs()
	_open(user32)
	try:
		if user32.IsClipboardFormatAvailable(CF_HDROP):
			paths = _files(user32, shell32)
			if paths:
				return ("files", paths)
		pngFormat = user32.RegisterClipboardFormatW("PNG")
		if pngFormat and user32.IsClipboardFormatAvailable(pngFormat):
			data = _data(user32, kernel32, pngFormat)
			if data and data.startswith(png.PNG_SIGNATURE):
				return ("png", data)
		for clipboardFormat in (CF_DIBV5, CF_DIB):
			if not user32.IsClipboardFormatAvailable(clipboardFormat):
				continue
			dib = _data(user32, kernel32, clipboardFormat)
			if not dib:
				continue
			bmp = png.dibToBmp(dib)
			if bmp:
				with contextlib.suppress(picture.NoCopy):
					return ("jpeg", picture.jpeg(bmp, picture.FULL_MEGAPIXELS))
			converted = png.dibToPng(dib)
			if converted:
				return ("png", converted)
			if bmp:
				return ("bmp", bmp)
		return None
	finally:
		user32.CloseClipboard()
