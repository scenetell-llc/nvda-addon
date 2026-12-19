"""The settings a job is made with, which the New job form and the organization's defaults share.

They are the website's, under their names there:
the language and the voice, with a button that plays the voice's sample, description
instructions, describing over speech, and the audio download format. `SettingsDialog`
makes them for any window, so each is built once, and has one access key wherever it is.

A voice speaks one language, so the language is chosen first and the voices are only its
own. Description instructions and MP3 take a plan. Without one they are unavailable, and
a sentence says that they come with every plan.
"""

from __future__ import annotations

from typing import Any, TypeVar

import addonHandler
import wx
from gui import guiHelper

from ..core import submit
from ..core.submit import AUDIO_FORMAT, INSTRUCTIONS, INSTRUCTIONS_MAX_CHARS, OVERLAP, VOICE

addonHandler.initTranslation()

OVERLAPS = ("auto", "avoid", "talk_over")
FORMATS = ("m4a", "mp3")
FORMAT_LABELS = ("M4A", "MP3")
# The language is no setting of its own: it is the voice's. This names it where the settings are listed.
LANGUAGE = "language"
# The width that sentences wrap at, in pixels at 96 DPI.
SENTENCE_WIDTH = 520

_Control = TypeVar("_Control", wx.TextCtrl, wx.Choice)


def labels() -> dict[str, str]:
	"""The settings' names, as SceneTell's website has them, each with its access key."""
	return {
		# Translators: The choice of the language to describe in, as SceneTell's website names it.
		LANGUAGE: _("&Language:"),
		# Translators: The voice choice, as SceneTell's website names it.
		VOICE: _("&Voice:"),
		# Translators: The description instructions field, as SceneTell's website names it.
		INSTRUCTIONS: _("Description &instructions:"),
		# Translators: The choice of describing over speech, as SceneTell's website names it.
		OVERLAP: _("Describing &over speech:"),
		# Translators: The audio download format, as SceneTell's website names it.
		AUDIO_FORMAT: _("&Audio download format:"),
	}


def overlapLabels() -> list[str]:
	# Translators: Choices for describing over speech, as SceneTell's website names them.
	return [_("Automatic"), _("Avoid"), _("Talk over")]


def defaultVoice(prep: submit.Preparation) -> dict[str, Any]:
	"""The voice the settings start on: the organization's default, or SceneTell's own. {} with no voices."""
	saved = prep.defaults.get(VOICE)
	return next((v for v in prep.voices if v.get("voice_id") == saved), None) or next(
		(v for v in prep.voices if v.get("is_default")), {}
	)


def voiceName(prep: submit.Preparation, voiceId: str | None) -> str:
	for voice in prep.voices:
		if voice.get("voice_id") == voiceId or (voiceId is None and voice.get("is_default")):
			return str(voice.get("display_name") or voice.get("voice_id"))
	return voiceId or ""


def languageLabel(language: dict[str, Any]) -> str:
	"""A language, named as SceneTell's website names it: "Español (Spanish, beta)"."""
	details = [language["name"]] if language["name"] != language["native_name"] else []
	if language["beta"]:
		# Translators: Said after the name of a language that SceneTell offers as a beta.
		details.append(_("beta"))
	return f"{language['native_name']} ({', '.join(details)})" if details else language["native_name"]


def instructionsNeedPlan() -> str:
	# Translators: Said of description instructions when the plan does not include them, as on SceneTell's website.
	return _("Description instructions come with every plan.")


def mp3NeedsPlan() -> str:
	# Translators: Said of the audio download format when the plan does not include MP3, as on SceneTell's website.
	return _("MP3 downloads come with every plan.")


class Row:
	"""One row of a window, which can be taken out of it and put back."""

	def __init__(
		self, home: wx.Sizer, item: wx.Window | wx.Sizer, label: wx.StaticText | None = None
	) -> None:
		self._home = home
		self._item = item
		self._label = label
		self.shown = True

	def show(self, shown: bool) -> None:
		self.shown = shown
		self._home.Show(self._item, shown, recursive=True)

	def enable(self, control: wx.Window, enabled: bool) -> None:
		"""Make a row's control available or not, and its label with it."""
		control.Enable(enabled)
		if self._label is not None:
			self._label.Enable(enabled)


class SettingsDialog(wx.Dialog):
	"""A window with a job's settings in it, which start from the organization's defaults in `prep`.

	A window adds them among its own rows, in the order it has them: `_addVoice`,
	`_addInstructions`, `_addOverlap` and `_addFormat`, all four. `_chosenSettings` is
	what is chosen in them, and `_settingChanged` is called when the person changes one.
	"""

	def __init__(self, parent: wx.Window, title: str, app: Any, prep: submit.Preparation) -> None:
		super().__init__(parent, title=title)
		self._app = app
		self._prep = prep
		self._rows = wx.BoxSizer(wx.VERTICAL)
		main = wx.BoxSizer(wx.VERTICAL)
		main.Add(self._rows, border=guiHelper.BORDER_FOR_DIALOGS, flag=wx.ALL)
		self.SetSizer(main)
		# The sentences NVDA reads as the window opens, in their order, each with its row.
		self._sentences: list[tuple[wx.StaticText, Row]] = []
		self._languages = submit.languagesOf(prep.voices)
		self._voiceIds: list[str] = []
		# Counts the samples played, so that the end of an earlier one changes nothing.
		self._sample = 0
		self._playing = False
		self._instructionsAllowed = prep.allows("description_instructions")
		self._mp3Allowed = prep.allows("mp3_downloads")

	# ------------------------------------------------------------------ building

	def _add(self, home: wx.Sizer, item: wx.Window | wx.Sizer, label: wx.StaticText | None = None) -> Row:
		home.Add(item, flag=wx.BOTTOM, border=guiHelper.SPACE_BETWEEN_VERTICAL_DIALOG_ITEMS)
		return Row(home, item, label)

	def _labelled(
		self, parent: wx.Window, home: wx.Sizer, label: str, kind: type[_Control], **how: Any
	) -> tuple[_Control, Row]:
		"""A control with its label just before it, as NVDA's own windows have them, in a row of its own."""
		text = wx.StaticText(parent, label=label)
		control = kind(parent, **how)
		return control, self._add(home, guiHelper.associateElements(text, control), text)

	def _sentence(self, parent: wx.Window, home: wx.Sizer, text: str = "") -> wx.StaticText:
		"""A sentence that is there only while it has something to say. NVDA reads these as the window opens."""
		sentence = wx.StaticText(parent)
		self._sentences.append((sentence, self._add(home, sentence)))
		self._say(sentence, text)
		return sentence

	def _say(self, sentence: wx.StaticText, text: str) -> None:
		sentence.Label = text
		sentence.Wrap(self.FromDIP(SENTENCE_WIDTH))
		next(row for known, row in self._sentences if known is sentence).show(bool(text))

	def _fit(self) -> None:
		self.Layout()
		self.GetSizer().Fit(self)

	# ------------------------------------------------------------------ the settings

	def _addVoice(self) -> None:
		"""The language, the voice and the button that plays the voice's sample."""
		self.language, self._languageRow = self._labelled(
			self,
			self._rows,
			labels()[LANGUAGE],
			wx.Choice,
			# Translators: The last choice in the list of languages. The voices of every language are then listed.
			choices=[*map(languageLabel, self._languages), _("All languages")],
		)
		self.language.Bind(wx.EVT_CHOICE, self._onLanguage)
		# With one language there is nothing to choose, as on the website, which then shows no list of them.
		self._languageRow.show(len(self._languages) > 1)
		self.voice, _voiceRow = self._labelled(
			self, self._rows, labels()[VOICE], wx.Choice, choices=[], size=self.FromDIP(wx.Size(320, -1))
		)
		self.voice.Bind(wx.EVT_CHOICE, self._onVoice)
		self.sample = wx.Button(self, label=self._sampleLabel())
		self.sample.Bind(wx.EVT_BUTTON, self._onSample)
		voiceSizer = self.voice.GetContainingSizer()
		voiceSizer.AddSpacer(guiHelper.SPACE_BETWEEN_BUTTONS_HORIZONTAL)
		voiceSizer.Add(self.sample, flag=wx.ALIGN_CENTER_VERTICAL)
		chosen = defaultVoice(self._prep)
		spoken = chosen.get("language")
		self.language.Selection = self._languages.index(spoken) if spoken else len(self._languages)
		self._listVoices(chosen.get("voice_id"))
		self.sample.Enable(bool(self._voiceIds))

	def _addInstructions(self) -> None:
		self.instructions, self._instructionsRow = self._labelled(
			self,
			self._rows,
			labels()[INSTRUCTIONS],
			wx.TextCtrl,
			value=self._prep.defaults.get(INSTRUCTIONS, ""),
			style=wx.TE_MULTILINE,
			size=self.FromDIP(wx.Size(480, 80)),
		)
		self.instructions.SetMaxLength(INSTRUCTIONS_MAX_CHARS)
		self.instructions.Bind(wx.EVT_TEXT, self._onSetting)
		self._instructionsNote = self._sentence(self, self._rows)

	def _addOverlap(self) -> None:
		self.overlap, _row = self._labelled(
			self, self._rows, labels()[OVERLAP], wx.Choice, choices=overlapLabels()
		)
		overlap = self._prep.defaults.get(OVERLAP, "auto")
		self.overlap.Selection = OVERLAPS.index(overlap) if overlap in OVERLAPS else 0
		self.overlap.Bind(wx.EVT_CHOICE, self._onSetting)

	def _addFormat(self) -> None:
		self.format, self._formatRow = self._labelled(
			self, self._rows, labels()[AUDIO_FORMAT], wx.Choice, choices=list(FORMAT_LABELS)
		)
		chosen = self._prep.defaults.get(AUDIO_FORMAT, "m4a")
		self.format.Selection = FORMATS.index(chosen) if chosen in FORMATS else 0
		self.format.Bind(wx.EVT_CHOICE, self._onSetting)
		self._formatNote = self._sentence(self, self._rows)

	def _showPlanSettings(self) -> None:
		"""Offer the settings that take a plan, or say of each that it comes with one. Once all four are added."""
		self._instructionsRow.enable(self.instructions, self._instructionsAllowed)
		self._say(self._instructionsNote, "" if self._instructionsAllowed else instructionsNeedPlan())
		if not self._mp3Allowed:
			# MP3 is the only other choice, so without it there is none, and M4A stays chosen.
			self.format.Selection = 0
		self._formatRow.enable(self.format, self._mp3Allowed)
		self._say(self._formatNote, "" if self._mp3Allowed else mp3NeedsPlan())

	def _chosenSettings(self) -> dict[str, str]:
		"""What is chosen in the settings, as job params. The instructions are there only where the plan has them."""
		params: dict[str, str] = {
			OVERLAP: OVERLAPS[self.overlap.Selection],
			AUDIO_FORMAT: FORMATS[self.format.Selection],
		}
		if self._voiceIds and self.voice.Selection != wx.NOT_FOUND:
			params[VOICE] = self._voiceIds[self.voice.Selection]
		if self._instructionsAllowed:
			params[INSTRUCTIONS] = self.instructions.Value.strip()
		return params

	def _settingChanged(self) -> None:
		"""The person changed a setting. For a window that shows something of what is chosen."""

	def _onSetting(self, evt: wx.CommandEvent) -> None:
		evt.Skip()
		self._settingChanged()

	# ------------------------------------------------------------------ the voice

	def _listVoices(self, chosen: str | None) -> None:
		"""List the voices of the chosen language, or of every language, with `chosen` selected."""
		every = self.language.Selection == len(self._languages)
		language = None if every else self._languages[self.language.Selection]
		voices = [v for v in self._prep.voices if every or v.get("language") == language]
		self._voiceIds = [str(v.get("voice_id")) for v in voices]
		names: list[str] = []
		for voice in voices:
			name = str(voice.get("display_name") or voice.get("voice_id"))
			if every and voice.get("language"):
				name += f", {languageLabel(voice['language'])}"
			names.append(name)
		self.voice.Set(names)
		if voices:
			self.voice.Selection = self._voiceIds.index(chosen) if chosen in self._voiceIds else 0

	def _onLanguage(self, evt: wx.CommandEvent | None) -> None:
		"""Another language brings its own default voice, as on the website. All languages keeps the voice."""
		self._stopSample()
		if self.language.Selection < len(self._languages):
			self._listVoices(self._languages[self.language.Selection]["default_voice_id"])
		else:
			self._listVoices(self._voiceIds[self.voice.Selection] if self._voiceIds else None)
		self._settingChanged()

	def _onVoice(self, evt: wx.CommandEvent) -> None:
		self._stopSample()
		self._settingChanged()

	def _sampleLabel(self) -> str:
		if self._playing:
			# Translators: The Play sample button while the sample plays, as SceneTell's website names it.
			return _("Sto&p sample")
		# Translators: The button that plays a short passage in the chosen voice, as SceneTell's website names it.
		return _("&Play sample")

	def _onSample(self, evt: wx.CommandEvent) -> None:
		if self._playing:
			self._stopSample()
			return
		if not self._voiceIds or self.voice.Selection == wx.NOT_FOUND:
			return
		self._sample += 1
		sample = self._sample
		self._playing = True
		self.sample.Label = self._sampleLabel()
		self._app.playSample(self._voiceIds[self.voice.Selection], lambda: self._sampleEnded(sample))

	def _sampleEnded(self, sample: int) -> None:
		"""A sample has played to its end, or could not be played. Main thread."""
		if self and sample == self._sample and self._playing:
			self._playing = False
			self.sample.Label = self._sampleLabel()

	def _stopSample(self) -> None:
		if self._playing:
			self._playing = False
			self.sample.Label = self._sampleLabel()
			self._app.stopSample()
