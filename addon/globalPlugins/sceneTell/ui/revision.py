"""The window for asking SceneTell to revise a description, as the Revisions tab of the job's page does.

What a revision will use is told before the person writes one: the window's own text
says it, and NVDA reads a window's own text as the window opens. Nothing is spoken for
it besides, so it is heard once. The price itself comes when Send asks for it, and is
confirmed then.

The window is one of three, as the website's tab is, and the app decides which before
it opens (`App.openRevision`):

- The form: which run to revise, when there is more than one to choose from, and the
  instructions. The newest run is chosen already.
- Without a plan there is no form, so nobody writes for nothing. The window says that a
  revision requires a plan and offers the plans.
- A job whose descriptions are all from before SceneTell could revise them gets the
  website's sentence about that, and a button that writes to support.

The website's directions, "How to use this tool", are in a read-only field of several
lines. NVDA doesn't read such a field as the window opens, so they are there to be read
and are not said at every revision.
"""

from __future__ import annotations

from typing import Any

import addonHandler
import wx
from gui import guiHelper

from . import jobWords, mainFrame

addonHandler.initTranslation()

# SceneTell's limit on a revision's instructions, as the web app's.
REVISION_MAX_CHARS = 10000


class RevisionDialog(wx.Dialog):
	def __init__(
		self,
		parent: wx.Window,
		app: Any,
		jobId: str,
		name: str,
		runs: list[tuple[str, str]],
		left: int = 0,
		uses: str = "",
		planRequired: bool = False,
	) -> None:
		"""`runs` are the runs that can be revised, newest first, each with its id and its name.

		`left` is how many revisions the organization has, and `uses` the sentence about what
		this one will use. `planRequired` says the organization has no plan.
		"""
		# Translators: The title of the window for asking SceneTell to revise a description. {job} is the job.
		super().__init__(parent, title=_("Revise {job}").format(job=name))
		self._app = app
		self._jobId = jobId
		self._name = name
		self._runs = runs
		# Whether the instructions are with the app, to be priced, confirmed and sent.
		self._sending = False
		self.run: wx.Choice | None = None
		self.text: wx.TextCtrl | None = None
		self.send: wx.Button | None = None
		sHelper = guiHelper.BoxSizerHelper(self, orientation=wx.VERTICAL)
		if not runs:
			said = jobWords.tooOldToRevise()
		elif planRequired:
			said = jobWords.planNotice()
		else:
			said = uses
		# NVDA reads a window's own text as the window opens.
		self.notice = sHelper.addItem(wx.StaticText(self, label=said))
		self.notice.Wrap(self.FromDIP(520))
		buttons = guiHelper.ButtonHelper(wx.HORIZONTAL)
		first: wx.Window
		if not runs:
			# Translators: The button that starts an email to SceneTell's support.
			first = buttons.addButton(self, label=_("&Email support"))
			first.Bind(wx.EVT_BUTTON, lambda evt: self._app.emailSupport())
		else:
			self._addDirections(sHelper, left, planRequired)
			if planRequired:
				# Translators: The button that opens SceneTell's plans in the browser, as the link on
				# SceneTell's website is named.
				first = buttons.addButton(self, label=_("&View the plans"))
				first.Bind(wx.EVT_BUTTON, lambda evt: self._app.openOnWeb("billing/plans"))
			else:
				first = self._addForm(sHelper, buttons)
		# Windows gives its own Close and Cancel buttons no access key: Escape is theirs.
		leave = wx.ID_CANCEL if self.send is not None else wx.ID_CLOSE
		closing = buttons.addButton(self, id=leave)
		closing.Bind(wx.EVT_BUTTON, lambda evt: self.Destroy())
		sHelper.addDialogDismissButtons(buttons)
		self.EscapeId = leave
		main = wx.BoxSizer(wx.VERTICAL)
		main.Add(sHelper.sizer, border=guiHelper.BORDER_FOR_DIALOGS, flag=wx.ALL)
		self.SetSizer(main)
		main.Fit(self)
		self.CentreOnScreen()
		first.SetFocus()

	def _addDirections(self, sHelper: guiHelper.BoxSizerHelper, left: int, planRequired: bool) -> None:
		self.directions = sHelper.addLabeledControl(
			# Translators: The box with directions for asking for a revision, named as on SceneTell's website.
			_("&How to use this tool:"),
			wx.TextCtrl,
			value=jobWords.revisionDirections(left, planRequired, several=len(self._runs) > 1),
			style=wx.TE_MULTILINE | wx.TE_READONLY,
			size=self.FromDIP(wx.Size(520, 120)),
		)

	def _addForm(self, sHelper: guiHelper.BoxSizerHelper, buttons: guiHelper.ButtonHelper) -> wx.Window:
		"""The form's fields and its Send button. The field to start in is returned."""
		if len(self._runs) > 1:
			self.run = sHelper.addLabeledControl(
				# Translators: The list that chooses which run of a job a revision starts from, named as on
				# SceneTell's website. Revision instructions has R.
				_("R&un to revise:"),
				wx.Choice,
				choices=[title for _runId, title in self._runs],
			)
			# The newest, the most recent thing the person heard.
			self.run.Selection = 0
		self.text = sHelper.addLabeledControl(
			# Translators: The box for what a revision should change, named as on SceneTell's website.
			_("&Revision instructions:"),
			wx.TextCtrl,
			style=wx.TE_MULTILINE,
			size=self.FromDIP(wx.Size(520, 160)),
		)
		self.text.SetMaxLength(REVISION_MAX_CHARS)
		self.text.Bind(wx.EVT_TEXT, lambda evt: self._syncSend())
		# Translators: The button that prices the revision and, once confirmed, sends it.
		self.send = buttons.addButton(self, label=_("&Send..."))
		self.send.Bind(wx.EVT_BUTTON, self._onSend)
		self._syncSend()
		return self.text

	def _syncSend(self) -> None:
		"""Send is there once something is written, and not while that is being sent."""
		if self.send is not None and self.text is not None:
			self.send.Enable(not self._sending and bool(self.text.Value.strip()))

	def _onSend(self, evt: wx.CommandEvent) -> None:
		field = self.text
		if field is None:
			return
		text = field.Value.strip()
		if not text:
			return
		runId = self._runs[max(self.run.Selection, 0) if self.run is not None else 0][0]
		self._sending = True
		self._syncSend()

		def confirmed() -> None:
			# Out of the way once the price is accepted, so focus doesn't come back here
			# and NVDA doesn't read this window again while the revision is sent.
			if self:
				self.Hide()

		def done(sent: bool) -> None:
			if not self:
				return
			if sent:
				self.Destroy()
			else:
				# Not sent: show it again, with the instructions still in it.
				self._sending = False
				self._syncSend()
				if not self.IsShown():
					mainFrame().prePopup()
					self.Show()
					mainFrame().postPopup()
				self.Raise()
				field.SetFocus()

		self._app.sendRevision(self._jobId, self._name, runId, text, done, confirmed)


def show(
	app: Any,
	jobId: str,
	name: str,
	runs: list[tuple[str, str]],
	left: int = 0,
	uses: str = "",
	planRequired: bool = False,
) -> None:
	"""Open the window. Main thread. The arguments are `RevisionDialog`'s."""
	mainFrame().prePopup()
	dialog = RevisionDialog(mainFrame(), app, jobId, name, runs, left, uses, planRequired)
	dialog.Show()
	dialog.Raise()
	mainFrame().postPopup()
