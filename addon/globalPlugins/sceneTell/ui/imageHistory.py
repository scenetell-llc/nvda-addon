"""The image history: the images described before, to read, ask about, copy or delete.

It works as the jobs window does. The list is read before the window opens, so NVDA
goes straight to the newest image. A chosen image's text is read from the disk on a
background thread, and a slow answer for an image the person has moved past is dropped.

Typing in the filter says how many images it leaves, as the jobs window's filter does
for jobs (`ui.Settled`): once the typing has paused, and never the same count twice.
"""

from __future__ import annotations

import datetime
from collections.abc import Callable
from typing import Any

import addonHandler
import api
import winKernel
import wx
from gui import guiHelper

from .. import feedback
from ..app import background
from ..core.history import Entry, History
from . import Settled, mainFrame, popupMenu
from .imageDescription import enable, setText
from .imageQuestion import transcript

addonHandler.initTranslation()

# An image and how the list shows it.
Row = tuple[Entry, str]


def _when(described: float) -> str:
	"""The time for today's images, as Windows writes it, and the date for older ones."""
	moment = datetime.datetime.fromtimestamp(described)
	if moment.date() != datetime.date.today():
		return moment.strftime("%x")
	return winKernel.GetTimeFormatEx(
		winKernel.LOCALE_NAME_USER_DEFAULT, winKernel.TIME_NOSECONDS, moment, None
	)


def label(entry: Entry) -> str:
	"""An image as the list shows it: its name, its description in a few words, and when."""
	if entry.title:
		# Translators: An image in the image history. {name} is its name, {title} its description
		# in a few words, and {when} the time or date it was described.
		text = _("{name}: {title}, {when}")
	else:
		# Translators: An image in the image history whose description has no title. {name} is its
		# name, and {when} the time or date it was described.
		text = _("{name}, {when}")
	return text.format(name=entry.name, title=entry.title, when=_when(entry.described))


def countText(shown: int, total: int, words: str = "") -> str:
	"""How many images the list shows, in the pattern of the count of jobs in the jobs window.

	`words` is what the filter has, and `total` how many images the history has.
	"""
	if not total:
		# Translators: Shown in the image history's list when there are no images.
		return _("No images described yet.")
	if words and not shown:
		# Translators: Spoken when nothing about any image contains what is typed in the image history's
		# filter. {filter} is what was typed, in quotation marks.
		return _("No images contain {filter}.").format(filter=f"\u201c{words}\u201d")
	if words:
		# Translators: Spoken once typing in the image history's filter has paused. {shown} is how many
		# images the list shows now, and {n} how many images there are.
		text = ngettext("{shown} of {n} image shown.", "{shown} of {n} images shown.", total)
		return text.format(shown=shown, n=total)
	# Translators: Spoken when the image history's list shows every image again, because the filter was
	# emptied. {n} is how many images there are.
	return ngettext("{n} image shown.", "All {n} images shown.", total).format(n=total)


def read(history: History, words: str = "") -> list[Row]:
	"""The images that contain `words`, as the list shows them. Background thread."""
	return [(entry, label(entry)) for entry in history.listed(words)]


class ImageHistoryDialog(wx.Dialog):
	def __init__(self, parent: wx.Window, app: Any, rows: list[Row], first: Any, broken: bool) -> None:
		"""`first` is the first image with its conversation, or None. `broken` says its file can't be used."""
		# Translators: The title of the window listing the images described before.
		super().__init__(parent, title=_("Image history"))
		self._app = app
		self._rows: list[Row] = []
		# The image whose text is shown, by id.
		self._shown = ""
		# How many times the list was asked for. Only the last one's answer counts.
		self._reads = 0
		# The list has changed, and waits for the person to leave it.
		self._changed = False
		# The history's file can't be used, so there is one to delete even with no image listed.
		self._broken = broken
		# How many images the history has, and how many of them the list shows, in words.
		self._total = len(rows)
		self._counted = countText(len(rows), len(rows))
		self._count = Settled(self, feedback.speak)
		self._count.know(self._counted)

		sHelper = guiHelper.BoxSizerHelper(self, orientation=wx.VERTICAL)
		# NVDA reads a window's own text as the window opens.
		self.notice: wx.StaticText | None = None
		if broken:
			self.notice = wx.StaticText(
				self,
				# Translators: In the Image history window, when the file that keeps the history is damaged.
				label=_(
					"The image history on this computer can't be read. These are the images described "
					"since NVDA started. Delete history starts a new one."
				),
			)
			self.notice.Wrap(self.FromDIP(520))
			sHelper.addItem(self.notice)
		self.filter = sHelper.addLabeledControl(
			# Translators: A box that narrows the image history to the images whose names, descriptions,
			# questions or answers contain what is typed. Filter has L in every window.
			_("Fi&lter:"),
			wx.TextCtrl,
		)
		self.filter.Bind(wx.EVT_TEXT, lambda evt: self.reload(tell=True))
		self.list = sHelper.addLabeledControl(
			# Translators: The list of images in the Image history window.
			_("&Images:"),
			wx.ListBox,
			size=self.FromDIP(wx.Size(520, 240)),
		)
		self.list.Bind(wx.EVT_LISTBOX, lambda evt: self._showChosen())
		self.list.Bind(wx.EVT_CONTEXT_MENU, self._onContextMenu)
		self.list.Bind(wx.EVT_KILL_FOCUS, self._onLeaveList)
		self.text = sHelper.addLabeledControl(
			# Translators: The box with the chosen image's description, and the questions and answers about it.
			_("Description and &questions:"),
			wx.TextCtrl,
			style=wx.TE_MULTILINE | wx.TE_READONLY,
			size=self.FromDIP(wx.Size(520, 200)),
		)

		buttons = guiHelper.ButtonHelper(wx.HORIZONTAL)

		def button(text: str, handler: Callable[[], None]) -> wx.Button:
			made = buttons.addButton(self, label=text)
			made.Bind(wx.EVT_BUTTON, lambda evt: handler())
			return made

		# Translators: The button that opens the window for asking about the chosen image.
		self.askButton = button(_("&Ask a question..."), self._ask)
		# Translators: The button that copies the chosen image's description, questions and answers.
		self.copyButton = button(_("&Copy"), self._copy)
		# Translators: The button that deletes the chosen image from the image history.
		self.deleteButton = button(_("&Delete"), self._delete)
		# Translators: The button that deletes every image from the image history, after a question.
		# Delete has D. The settings panel's Delete image history button has this key too.
		self.deleteAllButton = button(_("Delete &history..."), lambda: self._app.deleteHistory(self))
		# Windows gives its own Close and Cancel buttons no access key: Escape is theirs.
		close = buttons.addButton(self, id=wx.ID_CLOSE)
		close.Bind(wx.EVT_BUTTON, lambda evt: self.Close())
		sHelper.addDialogDismissButtons(buttons)
		self.EscapeId = wx.ID_CLOSE
		self.Bind(wx.EVT_CLOSE, self._onClose)
		self.Bind(wx.EVT_CHAR_HOOK, self._onCharHook)

		main = wx.BoxSizer(wx.VERTICAL)
		main.Add(sHelper.sizer, border=guiHelper.BORDER_FOR_DIALOGS, flag=wx.ALL)
		self.SetSizer(main)
		main.Fit(self)
		self.CentreOnScreen()
		self._fill(rows)
		self._setText(first)
		self.list.SetFocus()

	# ------------------------------------------------------------------ the list

	def reload(self, tell: bool = False) -> None:
		"""Read the list again, for what is in the filter, and the chosen image's text. Main thread.

		`tell` is for when the person typed in the filter: then they hear how many images it leaves.
		"""
		self._reads += 1
		number, words = self._reads, self.filter.Value
		if tell:
			# The count waits for the typing to pause, and not only for the list to be read.
			self._count.tell(self._counted)

		def run() -> None:
			history = self._app.history()
			rows = read(history, words)
			# Without a filter, the list has every image there is.
			total = max(history.count(), len(rows)) if words.strip() else len(rows)
			wx.CallAfter(self._setRows, rows, number, total, tell)

		background(run, name="SceneTell image history")

	def _setRows(self, rows: list[Row], number: int, total: int, tell: bool = False) -> None:
		if not self or number != self._reads:
			return
		if rows != self._rows:
			# Filling the list again would have NVDA read it out to someone who is in it.
			if self.list.HasFocus():
				self._changed = True
			else:
				self._fill(rows)
		if not self._changed:
			self._counts(total, tell)
		self._showChosen()

	def _counts(self, total: int, tell: bool = False) -> None:
		"""The history has `total` images now. Say how many the list shows, if the person narrowed it."""
		self._total = total
		self._counted = countText(len(self._rows), total, self.filter.Value.strip())
		if tell:
			self._count.tell(self._counted)
		else:
			self._count.know(self._counted)

	def _onLeaveList(self, evt: wx.FocusEvent) -> None:
		evt.Skip()
		if self._changed:
			self._changed = False
			self.reload()

	def _fill(self, rows: list[Row]) -> None:
		chosen = self._chosen()
		self._rows = rows
		if rows:
			labels = [text for _entry, text in rows]
		elif self.filter.Value.strip():
			# Translators: Shown in the image history's list when the filter leaves no images.
			labels = [_("No images match.")]
		else:
			# Translators: Shown in the image history's list when there are no images.
			labels = [_("No images described yet.")]
		# Without this, Windows takes most of a second over ten thousand images.
		self.list.Freeze()
		self.list.Set(labels)
		self.list.Thaw()
		self.list.Selection = self._index(chosen) or 0
		# There is a history to delete if it has an image, listed or left out by the filter, or a file.
		deletable = bool(rows) or self._broken or bool(self.filter.Value.strip())
		enable(self.deleteAllButton, deletable, self.list)

	def _chosen(self) -> Entry | None:
		i = self.list.Selection
		return self._rows[i][0] if 0 <= i < len(self._rows) else None

	def _index(self, entry: Entry | None) -> int | None:
		if entry is None:
			return None
		return next((i for i, row in enumerate(self._rows) if row[0].imageId == entry.imageId), None)

	# ------------------------------------------------------------------ the chosen image

	def _showChosen(self) -> None:
		entry = self._chosen()
		if entry is None or entry.imageId != self._shown:
			self._setText(None)
		if entry is None:
			return

		def run() -> None:
			chat = self._app.history().read(entry.imageId)
			wx.CallAfter(self._textRead, entry, chat)

		background(run, name="SceneTell image history")

	def _textRead(self, entry: Entry, chat: Any) -> None:
		if self and self._chosen() is entry:
			self._setText(chat)

	def _setText(self, chat: Any) -> None:
		"""Show an image's text, or none yet. Buttons with nothing to act on are disabled, so Tab skips them."""
		self._shown = chat.imageId if chat else ""
		setText(self.text, transcript(chat) if chat else "")
		chosen = self._chosen() is not None
		for control, on in (
			(self.text, chosen),
			(self.askButton, chosen),
			(self.copyButton, chat is not None),
			(self.deleteButton, chosen),
		):
			enable(control, on, self.list)

	# ------------------------------------------------------------------ actions

	def _onCharHook(self, evt: wx.KeyEvent) -> None:
		focus = wx.Window.FindFocus()
		if evt.KeyCode in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and focus in (self.list, self.text):
			self._ask()
			return
		evt.Skip()

	def _onContextMenu(self, evt: wx.ContextMenuEvent) -> None:
		if self._chosen() is None:
			return
		menu = wx.Menu()
		ids: list[int] = []
		for button, handler in (
			(self.askButton, self._ask),
			(self.copyButton, self._copy),
			(self.deleteButton, self._delete),
		):
			# The menu has the buttons' own words and keys, and offers what they offer.
			item = menu.Append(wx.ID_ANY, button.Label)
			item.Enable(button.Enabled)
			self.Bind(wx.EVT_MENU, lambda e, h=handler: wx.CallAfter(h), item)
			ids.append(item.GetId())
		popupMenu(self, menu)
		for itemId in ids:
			self.Unbind(wx.EVT_MENU, id=itemId)
		menu.Destroy()

	def _ask(self) -> None:
		entry = self._chosen()
		if entry is not None:
			self._app.openImageQuestion(imageId=entry.imageId)

	def _copy(self) -> None:
		api.copyToClip(self.text.Value, notify=True)

	def _delete(self) -> None:
		entry = self._chosen()
		if entry is not None:
			self._app.deleteImage(entry, lambda: self._deleted(entry))

	def _deleted(self, entry: Entry) -> None:
		"""Take an image out of the list, and go to the one that takes its place. Main thread."""
		i = self._index(entry) if self else None
		if i is None:
			return
		rows = self._rows[:i] + self._rows[i + 1 :]
		if rows:
			self.list.Delete(i)
			self._rows = rows
			if self.list.Selection < 0:
				self.list.Selection = min(i, len(rows) - 1)
		else:
			self._fill(rows)
		self._counts(self._total - 1)
		self._showChosen()
		self.list.SetFocus()

	def emptied(self) -> None:
		"""The whole history was deleted, from here or from the settings panel. Main thread."""
		if self.notice is not None:
			self.notice.Hide()
		self._broken = False
		self.filter.ChangeValue("")
		self._reads += 1  # A list read before the deletion doesn't count any more.
		self._changed = False
		self._fill([])
		self._counts(0)
		self._showChosen()
		if self.IsActive():
			self.list.SetFocus()

	def _onClose(self, evt: wx.CloseEvent) -> None:
		self._app.imageHistoryDialog = None
		self.Destroy()


def show(app: Any) -> None:
	"""Open the window, or bring it forward if it is open. Main thread."""

	def raised() -> bool:
		if not app.imageHistoryDialog:
			return False
		app.imageHistoryDialog.Raise()
		app.imageHistoryDialog.list.SetFocus()
		return True

	def run() -> None:
		history = app.history()
		rows = read(history)
		first = history.read(rows[0][0].imageId) if rows else None
		wx.CallAfter(opened, rows, first, history.broken)

	def opened(rows: list[Row], first: Any, broken: bool) -> None:
		# A second press can have opened it meanwhile.
		if raised():
			return
		mainFrame().prePopup()
		app.imageHistoryDialog = ImageHistoryDialog(mainFrame(), app, rows, first, broken)
		app.imageHistoryDialog.Show()
		mainFrame().postPopup()

	if not raised():
		background(lambda: app.requireSignIn(run), name="SceneTell image history")
