"""Screen capture with GDI, safe to run on a background thread.

NVDA is DPI aware, so every coordinate here is in physical pixels, and so are the
system metrics and monitor rectangles that Windows gives it.

ctypes against our own user32 and gdi32 handles, so setting argtypes here touches no
other add-on's use of the shared `ctypes.windll`.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from typing import Any

HANDLE = ctypes.c_void_p

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79
SRCCOPY = 0x00CC0020
CAPTUREBLT = 0x40000000
BI_RGB = 0
DIB_RGB_COLORS = 0
MONITOR_DEFAULTTOPRIMARY = 1
MONITOR_DEFAULTTONEAREST = 2


class BITMAPINFOHEADER(ctypes.Structure):
	_fields_ = [
		("biSize", wintypes.DWORD),
		("biWidth", wintypes.LONG),
		("biHeight", wintypes.LONG),
		("biPlanes", wintypes.WORD),
		("biBitCount", wintypes.WORD),
		("biCompression", wintypes.DWORD),
		("biSizeImage", wintypes.DWORD),
		("biXPelsPerMeter", wintypes.LONG),
		("biYPelsPerMeter", wintypes.LONG),
		("biClrUsed", wintypes.DWORD),
		("biClrImportant", wintypes.DWORD),
	]


class BITMAPINFO(ctypes.Structure):
	# Room for three color masks, though 32-bit BI_RGB uses none.
	_fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


class MONITORINFO(ctypes.Structure):
	_fields_ = [
		("cbSize", wintypes.DWORD),
		("rcMonitor", wintypes.RECT),
		("rcWork", wintypes.RECT),
		("dwFlags", wintypes.DWORD),
	]


_user32: Any = None
_gdi32: Any = None


def _libs() -> tuple[Any, Any]:
	global _user32, _gdi32
	if _gdi32 is None:
		user32 = ctypes.WinDLL("user32", use_last_error=True)
		user32.GetDC.argtypes = [HANDLE]
		user32.GetDC.restype = HANDLE
		user32.ReleaseDC.argtypes = [HANDLE, HANDLE]
		user32.ReleaseDC.restype = ctypes.c_int
		user32.GetSystemMetrics.argtypes = [ctypes.c_int]
		user32.GetSystemMetrics.restype = ctypes.c_int
		user32.GetForegroundWindow.argtypes = []
		user32.GetForegroundWindow.restype = HANDLE
		user32.MonitorFromWindow.argtypes = [HANDLE, wintypes.DWORD]
		user32.MonitorFromWindow.restype = HANDLE
		user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
		user32.MonitorFromPoint.restype = HANDLE
		user32.GetMonitorInfoW.argtypes = [HANDLE, ctypes.POINTER(MONITORINFO)]
		user32.GetMonitorInfoW.restype = wintypes.BOOL
		gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
		gdi32.CreateCompatibleDC.argtypes = [HANDLE]
		gdi32.CreateCompatibleDC.restype = HANDLE
		gdi32.CreateDIBSection.argtypes = [
			HANDLE,
			ctypes.POINTER(BITMAPINFO),
			wintypes.UINT,
			ctypes.POINTER(ctypes.c_void_p),
			HANDLE,
			wintypes.DWORD,
		]
		gdi32.CreateDIBSection.restype = HANDLE
		gdi32.SelectObject.argtypes = [HANDLE, HANDLE]
		gdi32.SelectObject.restype = HANDLE
		gdi32.BitBlt.argtypes = [
			HANDLE,
			ctypes.c_int,
			ctypes.c_int,
			ctypes.c_int,
			ctypes.c_int,
			HANDLE,
			ctypes.c_int,
			ctypes.c_int,
			wintypes.DWORD,
		]
		gdi32.BitBlt.restype = wintypes.BOOL
		gdi32.GdiFlush.argtypes = []
		gdi32.GdiFlush.restype = wintypes.BOOL
		gdi32.DeleteObject.argtypes = [HANDLE]
		gdi32.DeleteObject.restype = wintypes.BOOL
		gdi32.DeleteDC.argtypes = [HANDLE]
		gdi32.DeleteDC.restype = wintypes.BOOL
		_user32 = user32
		_gdi32 = gdi32
	return _user32, _gdi32


def _error(name: str) -> OSError:
	code = ctypes.get_last_error()
	if code:
		return ctypes.WinError(code, f"{name} failed: {ctypes.FormatError(code).strip()}")
	return OSError(f"{name} failed")


def virtualScreenRect() -> tuple[int, int, int, int]:
	"""The left, top, width and height of the desktop across all monitors."""
	user32, _gdi = _libs()
	metric = user32.GetSystemMetrics
	return (
		metric(SM_XVIRTUALSCREEN),
		metric(SM_YVIRTUALSCREEN),
		metric(SM_CXVIRTUALSCREEN),
		metric(SM_CYVIRTUALSCREEN),
	)


def foregroundMonitorRect(window: int | None = None) -> tuple[int, int, int, int]:
	"""The left, top, width and height of the monitor showing `window`, or the foreground window."""
	user32, _gdi = _libs()
	if not window:
		window = user32.GetForegroundWindow()
	if window:
		monitor = user32.MonitorFromWindow(window, MONITOR_DEFAULTTONEAREST)
	else:
		# No foreground window while focus changes hands: use the primary monitor.
		monitor = user32.MonitorFromPoint(wintypes.POINT(0, 0), MONITOR_DEFAULTTOPRIMARY)
	if not monitor:
		raise _error("MonitorFromWindow")
	info = MONITORINFO()
	info.cbSize = ctypes.sizeof(MONITORINFO)
	if not user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
		raise _error("GetMonitorInfoW")
	rect = info.rcMonitor
	return rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top


def _copyScreen(gdi32: Any, screenDc: int, left: int, top: int, width: int, height: int) -> bytes:
	info = BITMAPINFO()
	header = info.bmiHeader
	header.biSize = ctypes.sizeof(BITMAPINFOHEADER)
	header.biWidth = width
	# Negative height asks for top-down rows.
	header.biHeight = -height
	header.biPlanes = 1
	header.biBitCount = 32
	header.biCompression = BI_RGB
	memoryDc = gdi32.CreateCompatibleDC(screenDc)
	if not memoryDc:
		raise _error("CreateCompatibleDC")
	try:
		pixels = ctypes.c_void_p()
		bitmap = gdi32.CreateDIBSection(
			screenDc, ctypes.byref(info), DIB_RGB_COLORS, ctypes.byref(pixels), None, 0
		)
		if not bitmap:
			raise _error("CreateDIBSection")
		try:
			old = gdi32.SelectObject(memoryDc, bitmap)
			if not old:
				raise _error("SelectObject")
			try:
				if not gdi32.BitBlt(memoryDc, 0, 0, width, height, screenDc, left, top, SRCCOPY | CAPTUREBLT):
					raise _error("BitBlt")
				gdi32.GdiFlush()
				return ctypes.string_at(pixels, width * height * 4)
			finally:
				gdi32.SelectObject(memoryDc, old)
		finally:
			gdi32.DeleteObject(bitmap)
	finally:
		gdi32.DeleteDC(memoryDc)


def captureRect(left: int, top: int, width: int, height: int) -> tuple[bytes, int, int]:
	"""Capture a rectangle of the screen: its pixels, width and height.

	The pixels are top-down BGRX rows, as Windows gives them, for `picture.jpegOfPixels`.
	The rectangle is clipped to the desktop. Raises ValueError if less than 2 by 2 pixels
	are on screen, and OSError if Windows refuses, as it does on secure screens.
	"""
	screenLeft, screenTop, screenWidth, screenHeight = virtualScreenRect()
	clipLeft = max(left, screenLeft)
	clipTop = max(top, screenTop)
	clipWidth = min(left + width, screenLeft + screenWidth) - clipLeft
	clipHeight = min(top + height, screenTop + screenHeight) - clipTop
	if clipWidth < 2 or clipHeight < 2:
		raise ValueError("The rectangle is not on the screen")
	user32, gdi32 = _libs()
	screenDc = user32.GetDC(None)
	if not screenDc:
		raise _error("GetDC")
	try:
		pixels = _copyScreen(gdi32, screenDc, clipLeft, clipTop, clipWidth, clipHeight)
	finally:
		user32.ReleaseDC(None, screenDc)
	return pixels, clipWidth, clipHeight


def isBlack(pixels: bytes) -> bool:
	"""Whether BGRX pixels are all black, whatever their unused fourth bytes hold."""
	return not any(pixels[color::4].strip(b"\0") for color in range(3))
