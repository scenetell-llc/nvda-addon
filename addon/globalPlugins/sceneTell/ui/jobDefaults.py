"""The window with an organization's defaults for new jobs, opened from the settings panel.

It is the Description and Audio tabs of the Settings page on SceneTell's website, in
one window and in that page's words. The New job form and the quick window start from
these defaults.

An owner or an admin gets the settings themselves, in the New job form's own controls
(`jobSettings`). Each starts on the saved default, or on SceneTell's own where none is
saved. Save sends only what was changed. A setting changed to SceneTell's own default is
sent as a clear, so that it follows SceneTell's default from then on: that is how a
default is cleared. Save has nothing to send while nothing is changed, a change made and
undone included, so it is unavailable then. A default that takes a plan the
organization no longer has is left as it is.

Saving closes the window, and then NVDA says "Saved.". A save that SceneTell refused
leaves the window open with every change in it, and NVDA says why.

Anyone else may only read the defaults. A sentence says who can change them, and they
are listed in a field to read, one "Name: value" to a line.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import addonHandler
import wx
from gui import guiHelper

from .. import feedback
from ..core import submit
from ..core.submit import AUDIO_FORMAT, INSTRUCTIONS, OVERLAP, VOICE
from .imageDescription import enable
from .jobSettings import (
	FORMAT_LABELS,
	FORMATS,
	LANGUAGE,
	OVERLAPS,
	SENTENCE_WIDTH,
	SettingsDialog,
	defaultVoice,
	instructionsNeedPlan,
	labels,
	languageLabel,
	mp3NeedsPlan,
	overlapLabels,
)

addonHandler.initTranslation()

# The window, while it is open. A closed one is false, as wx has it.
_open: Any = None


def title() -> str:
	# Translators: The title of the window with the organization's defaults for new jobs.
	return _("Defaults for new jobs")


def startHere() -> str:
	# Translators: The first sentence of the window with the organization's defaults for new jobs, as on
	# SceneTell's website.
	return _(
		"Your organization's new jobs start with these settings, and you can still change them for any one job."
	)


def savingKeeps() -> str:
	# Translators: Said after the first sentence of the window with the organization's defaults, to someone
	# who may change them, as on SceneTell's website.
	return _("Saving here doesn't change jobs that already exist.")


def whoCanChange() -> str:
	# Translators: Said after the first sentence of the window with the organization's defaults, to a member
	# who may only read them, as on SceneTell's website.
	return _("Only your organization's owners and admins can change these settings.")


def ownVoice(prep: submit.Preparation) -> str:
	"""SceneTell's own default voice, or "" if it named none."""
	return next((str(v.get("voice_id")) for v in prep.voices if v.get("is_default")), "")


def changes(before: Mapping[str, str], now: Mapping[str, str], voice: str) -> dict[str, str | None]:
	"""What Save sends: each setting of `now` that is not as it was `before`.

	One that was changed to SceneTell's own default is None, which clears it. `voice` is
	SceneTell's own default voice.
	"""
	own = {VOICE: voice, INSTRUCTIONS: "", OVERLAP: OVERLAPS[0], AUDIO_FORMAT: FORMATS[0]}
	return {
		key: None if value == own.get(key) else value
		for key, value in now.items()
		if value != before.get(key)
	}


def factsText(prep: submit.Preparation) -> str:
	"""The organization's defaults to read, one to a line, as the website lists them for a member.

	Each is the saved default, or SceneTell's own where none is saved. A setting that
	takes a plan the organization lacks is followed by the sentence that says so.
	"""
	names = {key: label.replace("&", "") for key, label in labels().items()}
	voice = defaultVoice(prep)
	found: list[tuple[str, str]] = []
	# One language is no choice, and the New job form then shows none either.
	if voice.get("language") and len(submit.languagesOf(prep.voices)) > 1:
		found.append((LANGUAGE, languageLabel(voice["language"])))
	if voice:
		found.append((VOICE, str(voice.get("display_name") or voice.get("voice_id"))))
	# Translators: Shown where the organization has no description instructions by default, as on SceneTell's website.
	found.append((INSTRUCTIONS, prep.defaults.get(INSTRUCTIONS, "").strip() or _("None")))
	overlap = prep.defaults.get(OVERLAP)
	found.append((OVERLAP, overlapLabels()[OVERLAPS.index(overlap) if overlap in OVERLAPS else 0]))
	audio = prep.defaults.get(AUDIO_FORMAT)
	found.append((AUDIO_FORMAT, FORMAT_LABELS[FORMATS.index(audio) if audio in FORMATS else 0]))
	notes = {
		INSTRUCTIONS: "" if prep.allows("description_instructions") else instructionsNeedPlan(),
		AUDIO_FORMAT: "" if prep.allows("mp3_downloads") else mp3NeedsPlan(),
	}
	lines: list[str] = []
	for key, value in found:
		# Translators: One of the organization's defaults in a list. {name} is the setting's name, which
		# ends in a colon, and {value} is what it is set to.
		lines.append(_("{name} {value}").format(name=names[key], value=value))
		if notes.get(key):
			lines.append(notes[key])
	return "\n".join(lines)


class DefaultsDialog(SettingsDialog):
	"""The organization's defaults for new jobs, for an owner or an admin to change."""

	def __init__(self, parent: wx.Window, app: Any, prep: submit.Preparation) -> None:
		super().__init__(parent, title(), app, prep)
		# SceneTell has been sent the changes and has not answered yet.
		self._saving = False
		self._sentence(self, self._rows, f"{startHere()} {savingKeeps()}")
		self._addVoice()
		self._addInstructions()
		self._addOverlap()
		self._addFormat()
		self._showPlanSettings()
		# Each setting as the window opened on it: the saved default, or SceneTell's own.
		self._before = self._chosenSettings()
		buttons = wx.BoxSizer(wx.HORIZONTAL)
		# Translators: The button that saves the organization's defaults, as SceneTell's website names it.
		self.save = wx.Button(self, label=_("&Save"))
		self.save.SetDefault()
		self.save.Bind(wx.EVT_BUTTON, self._onSave)
		# Windows gives its own Close and Cancel buttons no access key: Escape is theirs.
		self.cancel = wx.Button(self, id=wx.ID_CANCEL)
		self.cancel.Bind(wx.EVT_BUTTON, lambda evt: self._close())
		for button in (self.save, self.cancel):
			buttons.Add(button, flag=wx.LEFT, border=guiHelper.SPACE_BETWEEN_BUTTONS_HORIZONTAL)
		self._rows.Add(buttons, flag=wx.ALIGN_RIGHT)
		self.EscapeId = wx.ID_CANCEL
		self._showSave()
		self._fit()
		self.CentreOnScreen()
		(self.language if self._languageRow.shown else self.voice).SetFocus()

	def unsaved(self) -> dict[str, str | None]:
		"""What Save would send now."""
		now = self._chosenSettings()
		if not self._mp3Allowed:
			# The format can't be chosen, so a saved MP3 is left as it is.
			del now[AUDIO_FORMAT]
		return changes(self._before, now, ownVoice(self._prep))

	def _showSave(self) -> None:
		"""Save has something to send once a setting is not as it was."""
		enable(self.save, bool(self.unsaved()), self.cancel)

	def _settingChanged(self) -> None:
		self._showSave()

	def _onSave(self, evt: wx.CommandEvent) -> None:
		changed = self.unsaved()
		# The button is unavailable with nothing changed, so only Enter in a field comes here then.
		# A second press while SceneTell answers sends nothing.
		if not changed or self._saving:
			return
		self._saving = True
		self._stopSample()
		self._app.changeJobDefaults(changed, self._answered)

	def _answered(self, saved: str, noPlan: bool) -> None:
		"""SceneTell has answered. Main thread.

		`saved` says that the changes are saved, in a sentence, or is "" if they are not.
		NVDA has said why not by then, and `noPlan` is whether it was for want of a plan.
		"""
		if not self:
			# Closed while SceneTell answered. That the changes are saved is still to be heard.
			if saved:
				feedback.speak(saved)
			return
		self._saving = False
		if saved:
			self._app.closeAndSay(self, saved)
		elif noPlan:
			self._withoutPlan()

	def _withoutPlan(self) -> None:
		"""The plan ended while the window was open. What takes one is unavailable from here on, as on the website."""
		self._instructionsAllowed = self._mp3Allowed = False
		# Windows drops the focus of a control that is disabled.
		if wx.Window.FindFocus() in (self.instructions, self.format):
			self.overlap.SetFocus()
		self._showPlanSettings()
		self._showSave()
		self._fit()

	def _close(self) -> None:
		self._stopSample()
		self.Destroy()


class DefaultsListDialog(wx.Dialog):
	"""The organization's defaults for new jobs, for a member to read."""

	def __init__(self, parent: wx.Window, prep: submit.Preparation) -> None:
		super().__init__(parent, title=title())
		sHelper = guiHelper.BoxSizerHelper(self, orientation=wx.VERTICAL)
		sentence = sHelper.addItem(wx.StaticText(self, label=f"{startHere()} {whoCanChange()}"))
		sentence.Wrap(self.FromDIP(SENTENCE_WIDTH))
		self.text = sHelper.addLabeledControl(
			# Translators: The field that lists the organization's defaults for new jobs, for a member who may
			# only read them.
			_("&Defaults:"),
			wx.TextCtrl,
			value=factsText(prep),
			style=wx.TE_MULTILINE | wx.TE_READONLY,
			size=self.FromDIP(wx.Size(480, 160)),
		)
		buttons = guiHelper.ButtonHelper(wx.HORIZONTAL)
		# Windows gives its own Close and Cancel buttons no access key: Escape is theirs.
		close = buttons.addButton(self, id=wx.ID_CLOSE)
		close.Bind(wx.EVT_BUTTON, lambda evt: self.Destroy())
		sHelper.addDialogDismissButtons(buttons)
		self.EscapeId = wx.ID_CLOSE
		main = wx.BoxSizer(wx.VERTICAL)
		main.Add(sHelper.sizer, border=guiHelper.BORDER_FOR_DIALOGS, flag=wx.ALL)
		self.SetSizer(main)
		main.Fit(self)
		self.CentreOnScreen()
		self.text.SetFocus()


def show(parent: wx.Window, app: Any, prep: submit.Preparation) -> None:
	"""Open the window on what SceneTell has just said, or bring it forward if it is open. Main thread.

	It belongs to `parent`, the window whose button asked for it, so the focus goes back there.
	"""
	global _open
	if _open:
		_open.Raise()
		return
	if prep.canEditDefaults:
		_open = DefaultsDialog(parent, app, prep)
	else:
		_open = DefaultsListDialog(parent, prep)
	_open.Show()
	_open.Raise()
