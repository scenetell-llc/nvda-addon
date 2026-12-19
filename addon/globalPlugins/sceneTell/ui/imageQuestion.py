"""The window for asking SceneTell about an image.

It can open on an image SceneTell is still describing, as a second quick press of a
describe command does. Then it says so, takes a question meanwhile, and sends it once
the description is in. If the image is not described, or the question cannot be sent,
the question stays in its box and the window says why. Nothing is spoken for that.
"""

from __future__ import annotations

from typing import Any

import addonHandler
import wx
from gui import guiHelper

from .. import feedback
from ..core import describing
from . import mainFrame
from .imageDescription import enable, standIn

addonHandler.initTranslation()

# The longest question sent, in characters.
QUESTION_MAX_CHARS = 2000


def transcript(chat: Any) -> str:
	"""The conversation about an image as a window shows it: its description, then each question and answer."""
	paragraphs = [chat.description]
	for question, answer in chat.turns:
		# Translators: A question the user asked about an image, in the conversation. {question} is it.
		paragraphs.append(_("You: {question}").format(question=question))
		# Translators: SceneTell's answer about an image, in the conversation. {answer} is it.
		paragraphs.append(_("SceneTell: {answer}").format(answer=answer))
	return "\n\n".join(paragraphs)


class ImageQuestionDialog(wx.Dialog):
	"""The conversation about the image so far, and a box for the next question."""

	def __init__(self, parent: wx.Window, app: Any, chat: Any) -> None:
		# Translators: The title of the window for asking about an image. {name} is the image.
		super().__init__(parent, title=_("Ask about {name}").format(name=chat.name))
		self._app = app
		# The app reads this, to tell the window when the image's description arrives.
		self.chat = chat
		self._asking = False
		# A question was asked before the image was described, to send once it is.
		self._queued = False
		# Why that question was not sent, or "". The question stays in its box.
		self._unsent = ""
		sHelper = guiHelper.BoxSizerHelper(self, orientation=wx.VERTICAL)
		# NVDA reads a window's own text as the window opens. So a person who pressed twice
		# hears at once that the description is on its way, with the focus in the question box.
		self.status: wx.StaticText | None = None
		if chat.pending:
			status = wx.StaticText(self, label=self._statusText())
			status.Wrap(self.FromDIP(520))
			sHelper.addItem(status)
			self.status = status
		self.conversation = sHelper.addLabeledControl(
			# Translators: The box with the description and the questions and answers so far.
			_("&Conversation:"),
			wx.TextCtrl,
			value=self._conversationText(),
			style=wx.TE_MULTILINE | wx.TE_READONLY,
			size=self.FromDIP(wx.Size(520, 240)),
		)
		self.question = sHelper.addLabeledControl(
			# Translators: The box for a question about the image.
			_("&Question:"),
			wx.TextCtrl,
			style=wx.TE_PROCESS_ENTER,
			size=self.FromDIP(wx.Size(520, -1)),
		)
		self.question.SetMaxLength(QUESTION_MAX_CHARS)
		self.question.Bind(wx.EVT_TEXT_ENTER, self._onAsk)
		self.question.Bind(wx.EVT_TEXT, self._onQuestion)
		buttons = guiHelper.ButtonHelper(wx.HORIZONTAL)
		# Translators: The button that sends a question about the image.
		self.ask = buttons.addButton(self, label=_("&Ask"))
		self.ask.Bind(wx.EVT_BUTTON, self._onAsk)
		self._showAsk()
		close = buttons.addButton(self, id=wx.ID_CLOSE)
		close.Bind(wx.EVT_BUTTON, lambda evt: self.Destroy())
		sHelper.addDialogDismissButtons(buttons)
		self.EscapeId = wx.ID_CLOSE
		self.Bind(wx.EVT_WINDOW_DESTROY, self._onDestroy)
		main = wx.BoxSizer(wx.VERTICAL)
		main.Add(sHelper.sizer, border=guiHelper.BORDER_FOR_DIALOGS, flag=wx.ALL)
		self.SetSizer(main)
		main.Fit(self)
		self.CentreOnScreen()
		self.question.SetFocus()

	def _statusText(self) -> str:
		"""What the window says of an image SceneTell has not described yet, or of a question not sent."""
		if not self.chat.pending:
			return self._unsentText()
		# Translators: In the window for asking about an image, while SceneTell is still describing it.
		hint = _("You can type a question now. It is sent once the image is described.")
		return f"{standIn(self.chat)} {hint}"

	def _unsentText(self) -> str:
		"""Why a question asked before the image was described was not sent, and where it is."""
		if not self._unsent:
			return ""
		# Translators: In the window for asking about an image, after the reason that a question typed
		# while SceneTell described the image was not sent.
		notSent = _("Your question was not sent. It is still in the question box.")
		return f"{self._unsent} {notSent}"

	def _conversationText(self) -> str:
		chat = self.chat
		if chat.state == describing.DESCRIBED:
			return "\n\n".join(part for part in (transcript(chat), self._unsentText()) if part)
		return self._unsentText() or standIn(chat)

	def _showState(self) -> None:
		"""Show the image, and any question not sent, as they are now. Main thread."""
		if self.status is not None:
			self.status.Label = self._statusText()
			self.status.Wrap(self.FromDIP(520))
			self.Fit()
		text = self._conversationText()
		if self.conversation.Value != text:
			self.conversation.Value = text
		self._showAsk()

	def _showAsk(self) -> None:
		"""Ask has something to send once a question is written, unless the image was not described."""
		askable = bool(self.question.Value.strip()) and self.chat.state != describing.FAILED
		enable(self.ask, askable, self.question)

	def _onQuestion(self, evt: wx.CommandEvent) -> None:
		evt.Skip()
		self._showAsk()

	def refresh(self) -> None:
		"""Show the image as it is now. Main thread.

		The app calls it when a description arrives or fails for an image this window
		opened on early. A question asked meanwhile is sent now. If the image was not
		described, the question stays in its box, and the window says why.
		"""
		send = ""
		if self._queued and not self.chat.pending:
			self._queued = False
			question = self.question.Value.strip()
			if question and self.chat.state == describing.FAILED:
				self._unsent = self.chat.error
			elif question and not self._asking:
				send = question
		self._showState()
		if send:
			self._send(send, early=True)

	def _onDestroy(self, evt: wx.WindowDestroyEvent) -> None:
		if evt.GetEventObject() is self and self._app.imageQuestionDialog is self:
			self._app.imageQuestionDialog = None
		evt.Skip()

	def _onAsk(self, evt: wx.CommandEvent) -> None:
		if self._asking:
			return
		question = self.question.Value.strip()
		# The button is disabled with nothing to send, so only Enter in the question box comes here then.
		if not question:
			return
		if self.chat.state == describing.FAILED:
			# Translators: Spoken when the user asks about an image that SceneTell did not describe.
			feedback.speak(_("SceneTell didn't describe that image, so there's nothing to ask about."))
			return
		if self.chat.pending:
			self._queued = True
			# Translators: Spoken when a question is asked while SceneTell is still describing the image.
			feedback.speak(_("SceneTell will answer once the image is described."))
			return
		self._send(question)

	def _send(self, question: str, early: bool = False) -> None:
		"""Send a question. If one asked `early`, before the image was described, cannot be
		sent, nothing is spoken: it stays in its box, and the window says why.
		"""
		self._asking = True
		if self._unsent:
			self._unsent = ""
			self._showState()
		# Translators: Spoken while SceneTell answers a question about an image.
		feedback.speak(_("Asking SceneTell."))

		def done(answer: str | None, error: str) -> None:
			if not self:
				return
			self._asking = False
			if answer is not None:
				self.conversation.Value = self._conversationText()
				self.conversation.SetInsertionPointEnd()
				self.question.Value = ""
			elif early:
				self._unsent = error
				self._showState()
			self.question.SetFocus()

		self._app.askAboutImage(self.chat, question, done, quiet=early)


def show(app: Any, chat: Any) -> None:
	"""Open the window about `chat`, or bring it forward if it is open. Main thread.

	One window at a time: one about another image closes.
	"""
	if app.imageQuestionDialog:
		about = app.imageQuestionDialog.chat
		if about is chat or (chat.imageId and about.imageId == chat.imageId):
			app.imageQuestionDialog.Raise()
			app.imageQuestionDialog.question.SetFocus()
			return
		app.imageQuestionDialog.Destroy()
	mainFrame().prePopup()
	dialog = ImageQuestionDialog(mainFrame(), app, chat)
	app.imageQuestionDialog = dialog
	dialog.Show()
	dialog.Raise()
	mainFrame().postPopup()
