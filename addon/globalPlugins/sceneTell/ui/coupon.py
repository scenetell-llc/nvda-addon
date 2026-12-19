"""The window that redeems a coupon: one box for its code, as on the Billing page of SceneTell's website.

Redeem has nothing to send until a code is written, so it is disabled until then. The
window stays open while SceneTell answers, so nothing opens or closes while NVDA says
why a coupon was not redeemed, and the code is still in its box to be put right. A
coupon that is redeemed closes the window, and then NVDA says what it gave.
"""

from __future__ import annotations

from typing import Any

import addonHandler
import wx
from gui import guiHelper

from .. import feedback
from . import mainFrame
from .imageDescription import enable

addonHandler.initTranslation()

# The longest code SceneTell takes, as the website's box has it.
CODE_MAX_CHARS = 64

# The window, while it is open. A closed one is false, as wx has it.
_open: Any = None


class CouponDialog(wx.Dialog):
	def __init__(self, parent: wx.Window, app: Any) -> None:
		# Translators: The title of the window for redeeming a coupon, as the website's Billing page heads its form.
		super().__init__(parent, title=_("Redeem a coupon"))
		self._app = app
		# SceneTell has been sent a code and has not answered yet.
		self._redeeming = False
		sHelper = guiHelper.BoxSizerHelper(self, orientation=wx.VERTICAL)
		self.code = sHelper.addLabeledControl(
			# Translators: The box for a coupon's code.
			_("&Coupon code:"),
			wx.TextCtrl,
			style=wx.TE_PROCESS_ENTER,
			size=self.FromDIP(wx.Size(320, -1)),
		)
		self.code.SetMaxLength(CODE_MAX_CHARS)
		self.code.Bind(wx.EVT_TEXT, self._onCode)
		self.code.Bind(wx.EVT_TEXT_ENTER, self._onRedeem)
		buttons = guiHelper.ButtonHelper(wx.HORIZONTAL)
		# Translators: The button that redeems the coupon whose code is in the box.
		self.redeem = buttons.addButton(self, label=_("&Redeem"))
		self.redeem.Bind(wx.EVT_BUTTON, self._onRedeem)
		# Windows gives its own Close and Cancel buttons no access key: Escape is theirs.
		cancel = buttons.addButton(self, id=wx.ID_CANCEL)
		cancel.Bind(wx.EVT_BUTTON, lambda evt: self.Destroy())
		sHelper.addDialogDismissButtons(buttons)
		self.EscapeId = wx.ID_CANCEL
		main = wx.BoxSizer(wx.VERTICAL)
		main.Add(sHelper.sizer, border=guiHelper.BORDER_FOR_DIALOGS, flag=wx.ALL)
		self.SetSizer(main)
		main.Fit(self)
		self.CentreOnScreen()
		self._showRedeem()
		self.code.SetFocus()

	def _showRedeem(self) -> None:
		"""Redeem has something to send once a code is written."""
		enable(self.redeem, bool(self.code.Value.strip()), self.code)

	def _onCode(self, evt: wx.CommandEvent) -> None:
		evt.Skip()
		self._showRedeem()

	def _onRedeem(self, evt: wx.CommandEvent) -> None:
		code = self.code.Value.strip()
		# The button is disabled with no code, so only Enter in the box comes here then. A
		# second press while SceneTell answers sends nothing.
		if not code or self._redeeming:
			return
		self._redeeming = True
		self._app.redeemCoupon(code, self._redeemed)

	def _redeemed(self, gave: str, wrongCode: bool) -> None:
		"""SceneTell has answered. Main thread.

		`gave` is what the coupon gave, in a sentence, or "" if it was not redeemed. NVDA has
		said why not by then, and `wrongCode` is whether it was the code that SceneTell refused.
		"""
		if not self:
			# Closed while SceneTell answered. What the coupon gave is still to be heard.
			if gave:
				feedback.speak(gave)
			return
		self._redeeming = False
		if gave:
			self._app.closeAndSay(self, gave)
		elif wrongCode:
			# The code is what to put right, as on the website. Anything else leaves the focus
			# where it is, on the way to trying again.
			self.code.SetFocus()


def show(app: Any) -> None:
	"""Open the window, or bring it forward if it is open. Main thread."""
	global _open
	if _open:
		_open.Raise()
		_open.code.SetFocus()
		return
	mainFrame().prePopup()
	_open = CouponDialog(mainFrame(), app)
	_open.Show()
	_open.Raise()
	mainFrame().postPopup()
