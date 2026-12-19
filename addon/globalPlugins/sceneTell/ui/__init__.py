"""SceneTell's windows. Each is made on NVDA's main thread, from data gathered beforehand."""

from collections.abc import Callable
from typing import Any

import gui
import winUser
import wx
from gui import nvdaControls

WM_KEYDOWN = 0x0100
# How long a field must be still before the count of what it leaves is said, as on SceneTell's website.
SETTLE_MS = 200


def mainFrame() -> gui.MainFrame:
	"""NVDA's main frame, the parent of every window. It exists whenever the add-on runs."""
	frame = gui.mainFrame
	assert frame is not None
	return frame


def selectFirstMenuItem(window: wx.Window) -> None:
	"""Call just before popping up a menu, so it opens with its first item selected.

	A popup menu opens with nothing selected, which NVDA reads as an empty menu. This
	Down arrow waits in NVDA's own message queue, and the menu's loop takes it as its
	first key. It is a message, not a keystroke, so neither NVDA nor other programs see it.
	"""
	winUser.PostMessage(window.GetHandle(), WM_KEYDOWN, winUser.VK_DOWN, 0)


class _GuardedAccessible(nvdaControls.ListCtrlAccessible):
	"""NVDA's checklist accessibility, refusing items that are no longer in the list.

	When a list is emptied and refilled, NVDA can still ask about an item it saw before,
	and NVDA's own version passes that to wx, which raises an assertion each time.
	"""

	def _gone(self, childId: int) -> bool:
		window: Any = self.Window
		return childId != winUser.CHILDID_SELF and not 0 < childId <= window.GetCount()

	def GetRole(self, childId: int) -> Any:
		if self._gone(childId):
			return (wx.ACC_INVALID_ARG, 0)
		return super().GetRole(childId)

	def GetState(self, childId: int) -> Any:
		if self._gone(childId):
			return (wx.ACC_INVALID_ARG, 0)
		return super().GetState(childId)


class CheckListBox(nvdaControls.CustomCheckListBox):
	"""NVDA's accessible checklist, safe to empty and refill while NVDA reads it."""

	def __init__(self, *args: Any, **kwargs: Any) -> None:
		super().__init__(*args, **kwargs)
		self.SetAccessible(_GuardedAccessible(self))


class Settled:
	"""Says how many a list shows, once the field that narrows the list has been still for a moment.

	It works as the count under the filter of the website's job list does.
	Typing a word gets one count, not one for every key. A count that comes out the same
	as the last is not said again. And it is said after what NVDA is saying, never over
	it, so the echo of a key is still heard.

	A window makes one with `feedback.speak`, and gives it the count each time the list
	is filled: `tell` when the person narrowed the list, and `know` when anything else
	changed it, or when something else has said it.
	"""

	def __init__(self, window: wx.Window, say: Callable[[str], None]) -> None:
		self._window = window
		self._say = say
		# The count as it is, and as the person last heard or could read it.
		self._now = ""
		self._said = ""
		self._timer: wx.CallLater | None = None
		self._waiting = False

	def tell(self, count: str) -> None:
		"""The person changed what the list shows. Say `count` once it has stood for a moment."""
		self._now = count
		self._waiting = True
		if self._timer is None:
			self._timer = wx.CallLater(SETTLE_MS, self._settled)
		else:
			self._timer.Start(SETTLE_MS)

	def know(self, count: str) -> None:
		"""The list shows this many now, and there is nothing to say about it."""
		self._now = count
		if not self._waiting:
			self._said = count

	def _settled(self) -> None:
		self._waiting = False
		# The window can have closed meanwhile.
		if self._window and self._now and self._now != self._said:
			self._say(self._now)
		self._said = self._now


def popupMenu(window: wx.Window, menu: wx.Menu) -> None:
	"""Pop up a menu over one of SceneTell's own windows, with its first item selected."""
	selectFirstMenuItem(window)
	window.PopupMenu(menu)
