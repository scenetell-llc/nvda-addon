"""The Details window: everything the job's page on SceneTell's website tells about one job.

It is one read-only field of several lines, so NVDA reads its first line as the window
opens and the person reads on at their own pace: a heading, then lines of "Name: value".
`jobWords.detailsText` writes the text, and the app gathers what it is written from on a
background thread before the window is made.
"""

from __future__ import annotations

import addonHandler
import api
import wx
from gui import guiHelper

from . import mainFrame

addonHandler.initTranslation()


class JobDetailsDialog(wx.Dialog):
	def __init__(self, parent: wx.Window, name: str, text: str) -> None:
		# Translators: The title of the window with everything about one job. {job} is the job's name.
		super().__init__(parent, title=_("{job}: details").format(job=name))
		sHelper = guiHelper.BoxSizerHelper(self, orientation=wx.VERTICAL)
		# With the focus, NVDA reads the field's first line as the window opens.
		self.text = sHelper.addLabeledControl(
			# Translators: The box with everything about a job: its newest run and how that ended, the
			# job's details and settings, and its earlier runs.
			_("&Details:"),
			wx.TextCtrl,
			value=text,
			style=wx.TE_MULTILINE | wx.TE_READONLY,
			size=self.FromDIP(wx.Size(520, 360)),
		)
		buttons = guiHelper.ButtonHelper(wx.HORIZONTAL)
		# Translators: The button that copies everything the Details window says about a job.
		self.copy = buttons.addButton(self, label=_("&Copy"))
		self.copy.Bind(wx.EVT_BUTTON, lambda evt: api.copyToClip(self.text.Value, notify=True))
		# Windows gives its own Close and Cancel buttons no access key: Escape is theirs.
		close = buttons.addButton(self, id=wx.ID_CLOSE)
		close.Bind(wx.EVT_BUTTON, lambda evt: self.Close())
		sHelper.addDialogDismissButtons(buttons)
		self.EscapeId = wx.ID_CLOSE
		self.Bind(wx.EVT_CLOSE, lambda evt: self.Destroy())
		main = wx.BoxSizer(wx.VERTICAL)
		main.Add(sHelper.sizer, border=guiHelper.BORDER_FOR_DIALOGS, flag=wx.ALL)
		self.SetSizer(main)
		main.Fit(self)
		self.CentreOnScreen()
		self.text.SetInsertionPoint(0)
		self.text.SetFocus()


def show(name: str, text: str) -> None:
	"""Open the window on what there is to tell about a job. Main thread."""
	mainFrame().prePopup()
	dialog = JobDetailsDialog(mainFrame(), name, text)
	dialog.Show()
	dialog.Raise()
	mainFrame().postPopup()
