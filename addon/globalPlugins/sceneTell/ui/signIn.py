"""The sign-in window: a code to approve in the browser, like `gh auth login`.

The window opens with the code focused, so NVDA reads it, and does not open the
browser by itself: the default button does, so focus moves only when the user asks.
A background thread waits for the approval, and the window closes itself when it
comes.
"""

from __future__ import annotations

import threading
import webbrowser
from collections.abc import Callable
from typing import Any

import addonHandler
import api
import wx
from gui import guiHelper

from . import mainFrame

from .. import feedback, settings
from ..core import oauth
from ..core.oauth import SignInError

addonHandler.initTranslation()


class SignInDialog(wx.Dialog):
	def __init__(
		self,
		parent: wx.Window,
		app: Any,
		code: oauth.DeviceCode,
		onDone: Callable[[bool], None] | None,
		then: Callable[[], None] | None,
	) -> None:
		# Translators: The title of the sign-in window.
		title = _("Sign in to SceneTell")
		if settings.server() != settings.DEFAULT_SERVER:
			title += f" ({settings.server().split('://', 1)[-1]})"
		super().__init__(parent, title=title)
		self._app = app
		self._code = code
		self._onDone = onDone
		self._then = then
		self._cancel = threading.Event()
		self._finished = False

		main = wx.BoxSizer(wx.VERTICAL)
		sHelper = guiHelper.BoxSizerHelper(self, orientation=wx.VERTICAL)
		sHelper.addItem(
			wx.StaticText(
				self,
				# Translators: Instructions in the sign-in window.
				label=_(
					"Open SceneTell in your browser and sign in if it asks. "
					"Check that the page shows this code, then choose Approve. "
					"This window closes by itself once you approve.",
				),
			),
		)
		self.codeField = sHelper.addLabeledControl(
			# Translators: The label of the sign-in code, which the user checks in the browser.
			# The Copy the link button has C.
			_("&Sign-in code:"),
			wx.TextCtrl,
			value=code.userCode,
			style=wx.TE_READONLY,
		)
		buttons = guiHelper.ButtonHelper(wx.HORIZONTAL)
		# Translators: The button that opens SceneTell's approval page in the browser.
		openButton = buttons.addButton(self, label=_("&Open SceneTell in my browser"))
		openButton.SetDefault()
		openButton.Bind(wx.EVT_BUTTON, lambda evt: webbrowser.open(code.verificationUriComplete))
		# Translators: The button that copies the approval page's address.
		copyButton = buttons.addButton(self, label=_("&Copy the link"))
		copyButton.Bind(wx.EVT_BUTTON, self._onCopy)
		# Windows gives its own Close and Cancel buttons no access key: Escape is theirs.
		cancelButton = buttons.addButton(self, id=wx.ID_CANCEL)
		cancelButton.Bind(wx.EVT_BUTTON, lambda evt: self.Close())
		sHelper.addDialogDismissButtons(buttons)
		main.Add(sHelper.sizer, border=guiHelper.BORDER_FOR_DIALOGS, flag=wx.ALL)
		self.SetSizer(main)
		main.Fit(self)
		self.CentreOnScreen()
		self.Bind(wx.EVT_CLOSE, self._onClose)
		self.codeField.SetFocus()
		threading.Thread(target=self._wait, name="SceneTell sign-in", daemon=True).start()

	def _onCopy(self, evt: wx.CommandEvent) -> None:
		api.copyToClip(self._code.verificationUriComplete, notify=True)

	def _wait(self) -> None:
		try:
			tokens = oauth.pollDeviceFlow(settings.server(), self._code, self._cancel)
			self._app.signedInWith(tokens)
		except SignInError as e:
			if e.reason == SignInError.DENIED:
				# Translators: Spoken when the user denied the sign-in in the browser.
				feedback.speak(_("The sign-in was denied in the browser."))
			elif e.reason == SignInError.EXPIRED:
				# Translators: Spoken when the sign-in code expired before it was approved.
				feedback.speak(_("The sign-in code expired. Try signing in again."))
			wx.CallAfter(self._finish, False)
			return
		except Exception as e:
			if not self._cancel.is_set():
				feedback.reportError(e)
			wx.CallAfter(self._finish, False)
			return
		wx.CallAfter(self._finish, True)
		if self._then is not None:
			self._then()

	def _finish(self, ok: bool) -> None:
		if self._finished:
			return
		self._finished = True
		self._app.signInDialog = None
		if self._onDone is not None:
			self._onDone(ok)
		self.Destroy()

	def _onClose(self, evt: wx.CloseEvent) -> None:
		self._cancel.set()
		self._finish(False)


def show(
	app: Any,
	code: oauth.DeviceCode,
	onDone: Callable[[bool], None] | None,
	then: Callable[[], None] | None,
) -> None:
	mainFrame().prePopup()
	dialog = SignInDialog(mainFrame(), app, code, onDone, then)
	app.signInDialog = dialog
	dialog.Show()
	mainFrame().postPopup()
