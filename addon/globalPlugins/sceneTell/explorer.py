"""The files selected in File Explorer, and how long videos are.

`capture` runs on NVDA's main thread when a command is pressed, and only reads what
NVDA already knows about the foreground window. Everything else asks Explorer through
the Shell's COM automation, a cross-process call that can be slow when Explorer is
busy, so it runs on a background thread with its own COM apartment.

Windows 11 puts each Explorer tab in the same top-level window, so the Shell lists one
entry per tab with the same handle. The tab whose focused item is the one NVDA reports
focused is the one the user is in.

The desktop is not in that list, but the Shell gives its window when asked for it.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from . import feedback

DESKTOP_CLASSES = frozenset({"Progman", "WorkerW"})
# IShellWindows::FindWindowSW: the desktop's window, as an object to ask for its selection.
SWC_DESKTOP = 8
SWFO_NEEDDISPATCH = 1


@dataclass(frozen=True)
class Where:
	"""Where the user was when they pressed the command."""

	appName: str
	hwnd: int
	windowClass: str
	focusName: str

	@property
	def inExplorer(self) -> bool:
		return self.appName == "explorer"


def capture() -> Where:
	"""Read the foreground window and focus. Main thread only, and cheap."""
	import api

	fg = api.getForegroundObject()
	focus = api.getFocusObject()
	return Where(
		appName=getattr(focus.appModule, "appName", "") or "",
		hwnd=int(getattr(fg, "windowHandle", 0) or 0),
		windowClass=str(getattr(fg, "windowClassName", "") or ""),
		focusName=str(focus.name or ""),
	)


@contextmanager
def _com() -> Iterator[Any]:
	import comtypes
	import comtypes.client

	comtypes.CoInitializeEx(comtypes.COINIT_APARTMENTTHREADED)
	try:
		yield comtypes.client.CreateObject("Shell.Application", dynamic=True)
	finally:
		comtypes.CoUninitialize()


def _items(view: Any) -> list[str]:
	selected = view.SelectedItems()
	paths = [str(selected.Item(i).Path) for i in range(int(selected.Count))]
	if not paths:
		focused = view.FocusedItem
		if focused is not None:
			paths = [str(focused.Path)]
	return paths


def _fromShell(shell: Any, where: Where) -> list[str]:
	windows = shell.Windows()
	views: list[Any] = []
	for i in range(int(windows.Count)):
		try:
			window = windows.Item(i)
			if window is None or int(window.HWND) != where.hwnd:
				continue
			views.append(window.Document)
		except Exception:
			continue
	if len(views) > 1 and where.focusName:
		for view in views:
			try:
				focused = view.FocusedItem
				if focused is not None and str(focused.Name) == where.focusName:
					return _items(view)
			except Exception:
				continue
	for view in views:
		try:
			return _items(view)
		except Exception:
			continue
	return []


def _fromDesktop(shell: Any) -> list[str]:
	return _items(shell.Windows().FindWindowSW(0, None, SWC_DESKTOP, 0, SWFO_NEEDDISPATCH).Document)


def selectedPaths(where: Where) -> list[str]:
	"""The paths selected where the user was. Background thread only."""
	if not where.inExplorer:
		return []
	try:
		with _com() as shell:
			onDesktop = where.windowClass in DESKTOP_CLASSES
			paths = _fromDesktop(shell) if onDesktop else _fromShell(shell, where)
			del shell
		return [p for p in paths if os.path.isfile(p)]
	except Exception:
		feedback.problem("SceneTell: could not read Explorer's selection")
		return []


def durations(paths: list[str]) -> dict[str, float | None]:
	"""Each video's length in seconds, from Windows' own media properties.

	A length Windows cannot read, for a format it has no handler for, is None. The
	server then prices the video once it has measured it. Background thread only.
	"""
	out: dict[str, float | None] = {p: None for p in paths}
	try:
		with _com() as shell:
			for path in paths:
				out[path] = _duration(shell, path)
			del shell
	except Exception:
		feedback.problem("SceneTell: could not read video lengths")
	return out


def _duration(shell: Any, path: str) -> float | None:
	# A function of its own, so its COM objects are released before the apartment closes.
	try:
		folder = shell.NameSpace(os.path.dirname(path))
		item = folder.ParseName(os.path.basename(path)) if folder is not None else None
		ticks = item.ExtendedProperty("System.Media.Duration") if item is not None else None
		return int(ticks) / 10_000_000 if ticks else None
	except Exception:
		return None
