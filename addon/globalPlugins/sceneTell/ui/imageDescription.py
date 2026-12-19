"""The window with an image's description.

It opens on an image SceneTell is still describing, and says so. Then it fills in when
the description arrives. Several images asked for together share one window, which has
each image's name and description, in order.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import addonHandler
import api
import wx
from gui import guiHelper

from .. import settings
from ..core import describing
from . import mainFrame, popupMenu

addonHandler.initTranslation()


def standIn(chat: Any) -> str:
	"""What a window shows in place of a description that is not there, in a sentence."""
	return describing.standIn(
		chat,
		# Translators: Shown in place of an image's description while other images are described first.
		waiting=_("This image is waiting for its turn."),
		# Translators: Shown in place of an image's description while SceneTell works on it.
		describing=_("SceneTell is describing this image."),
	)


def setText(field: wx.TextCtrl, text: str) -> None:
	"""Change a field's text without losing the reader's place, as `describing.samePlace` finds it."""
	old = field.Value
	if old == text:
		return
	at = describing.samePlace(old, text, len(field.GetRange(0, field.GetInsertionPoint())))
	field.ChangeValue(text)
	# A field of several lines counts each line break as two characters.
	field.SetInsertionPoint(min(at + text.count("\n", 0, at), field.GetLastPosition()))


def enable(control: wx.Window, on: bool, instead: wx.Window) -> None:
	"""Enable a control that has something to act on, and disable one that has nothing.

	Tab skips a disabled button, and NVDA says "unavailable" on one. Windows drops the focus
	of a control that is disabled, so the focus goes to `instead` first.
	"""
	if not on and wx.Window.FindFocus() is control:
		instead.SetFocus()
	control.Enable(on)


class ImageDescriptionDialog(wx.Dialog):
	"""One press's images, each with its description, filled in as SceneTell answers."""

	def __init__(self, parent: wx.Window, app: Any, batch: Any) -> None:
		count = len(batch.images)
		if count == 1:
			# Translators: The title of the window with an image's description. {name} is the image.
			title = _("SceneTell: {name}").format(name=batch.images[0].name)
			# Translators: The box with an image's description.
			label = _("&Description:")
		else:
			# Translators: The title of the window with several images' descriptions. {n} is how many.
			title = ngettext("SceneTell: {n} image", "SceneTell: {n} images", count).format(n=count)
			# Translators: The box with each image's name and description, in order.
			label = _("&Descriptions:")
		super().__init__(parent, title=title)
		self._app = app
		self.batch = batch
		sHelper = guiHelper.BoxSizerHelper(self, orientation=wx.VERTICAL)
		# With the focus, NVDA reads the field's first line as the window opens.
		self.text = sHelper.addLabeledControl(
			label,
			wx.TextCtrl,
			style=wx.TE_MULTILINE | wx.TE_READONLY,
			size=self.FromDIP(wx.Size(520, 320)),
		)
		self.hide = sHelper.addItem(
			# Translators: A checkbox in the window with an image's description. Checked, the window
			# stops opening. It is the Show the description window setting, turned around.
			wx.CheckBox(self, label=_("Do &not show this window again")),
		)
		self.hide.Value = not settings.conf()["imageWindow"]
		self.hide.Bind(wx.EVT_CHECKBOX, self._onHide)
		buttons = guiHelper.ButtonHelper(wx.HORIZONTAL)
		# Translators: The button that opens the window for asking about the image.
		self.ask = buttons.addButton(self, label=_("&Ask a question..."))
		self.ask.Bind(wx.EVT_BUTTON, self._onAsk)
		# Translators: The button that makes a new description of an image that is described already.
		# The box with the description has D, and this button has the same key wherever it is.
		self.again = buttons.addButton(self, label=_("Describe a&gain"))
		self.again.Bind(wx.EVT_BUTTON, self._onAgain)
		# Translators: The button that copies an image's description, or every image's name and
		# description.
		self.copy = buttons.addButton(self, label=_("&Copy"))
		self.copy.Bind(wx.EVT_BUTTON, self._onCopy)
		# Windows gives its own Close and Cancel buttons no access key: Escape is theirs.
		close = buttons.addButton(self, id=wx.ID_CLOSE)
		close.Bind(wx.EVT_BUTTON, self._onClose)
		sHelper.addDialogDismissButtons(buttons)
		self.EscapeId = wx.ID_CLOSE
		main = wx.BoxSizer(wx.VERTICAL)
		main.Add(sHelper.sizer, border=guiHelper.BORDER_FOR_DIALOGS, flag=wx.ALL)
		self.SetSizer(main)
		main.Fit(self)
		self.CentreOnScreen()
		self.refresh()
		self.text.SetFocus()

	def refresh(self) -> None:
		"""Show the images as they are now. Main thread. The app calls it as each answer arrives."""
		images = list(self.batch.images)
		if len(images) == 1:
			text = images[0].description or standIn(images[0])
		else:
			text = describing.listing(images, standIn)
		# The note is a paragraph of its own, and is not part of what Copy copies.
		setText(self.text, "\n\n".join(part for part in (text, str(self.batch.note)) if part))
		# A button with nothing to act on is disabled.
		enable(self.ask, not self.batch.failed, self.text)
		enable(self.again, bool(self.batch.described), self.text)
		enable(self.copy, bool(describing.copyText(images)), self.text)

	def _onHide(self, evt: wx.CommandEvent) -> None:
		settings.conf()["imageWindow"] = not self.hide.Value

	def _onClose(self, evt: wx.CommandEvent) -> None:
		# Closed before the answer came, this window shows it to no one. Then the app
		# says where the description is, as it does when the window is turned off.
		self.batch.closed()
		self.Destroy()

	def _onAsk(self, evt: wx.CommandEvent) -> None:
		askable = [chat for chat in self.batch.images if chat.state != describing.FAILED]
		self._withOne(askable, self._app.openImageQuestion)

	def _onAgain(self, evt: wx.CommandEvent) -> None:
		self._withOne(self.batch.described, self._app.describeAgain)

	def _withOne(self, images: list[Any], do: Callable[[Any], None]) -> None:
		"""Do something with an image. With several, a menu of their names says which."""
		if not images:
			return
		if len(images) == 1:
			do(images[0])
			return
		menu = wx.Menu()
		ids: list[int] = []
		for chat in images:
			item = menu.Append(wx.ID_ANY, chat.name.replace("&", "&&"))
			self.Bind(wx.EVT_MENU, lambda e, c=chat: wx.CallAfter(do, c), item)
			ids.append(item.GetId())
		popupMenu(self, menu)
		for itemId in ids:
			self.Unbind(wx.EVT_MENU, id=itemId)
		menu.Destroy()

	def _onCopy(self, evt: wx.CommandEvent) -> None:
		text = describing.copyText(list(self.batch.images))
		if text:
			api.copyToClip(text, notify=True)


def show(app: Any, batch: Any) -> None:
	"""Open a window on one press's images. Main thread.

	Each press has a window of its own. The app keeps the open ones, to tell them when
	an answer arrives, and forgets one once it is closed.
	"""
	mainFrame().prePopup()
	dialog = ImageDescriptionDialog(mainFrame(), app, batch)
	app.imageDescriptionDialogs.append(dialog)
	dialog.Show()
	dialog.Raise()
	mainFrame().postPopup()
