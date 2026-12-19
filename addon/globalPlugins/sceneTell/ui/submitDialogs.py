"""The two ways to start a video's description: a quick confirmation, and the New job form.

The quick confirmation is one sentence and a default button. It describes with the
organization's defaults, the ones set on SceneTell's settings page, so Enter is all
it takes. Customize opens the New job form on the same videos.

The New job form has the settings of the web app's New job page, under their names
there. It opens on the videos it is given, or on none, and its Browse button chooses
others. What depends on the videos is shown once they are known: their price, their
audio and caption tracks, and whether a job that isn't finished may already be of
them. Until a video is chosen, Upload is unavailable.

Describe video, the quick command, opens the form too, until the person says it need
not: nobody finds settings that a short window never shows. The form then says so in
a sentence, and has a checkbox that brings the quick confirmation from then on. The
checkbox is the settings panel's "Show the New job form when I describe a video",
turned around, as the description window of an image has it.

Both windows are made only once everything they show is known, so NVDA reads them
whole when they open. The form waits only for videos chosen with Browse. What it then
learns of them is spoken, since NVDA reads a window's sentences only as it opens.

Adult mode is never a default, on SceneTell's own rule: it describes one video's
content, so it is chosen job by job, and starts unchecked every time.

Access keys follow "Menus and access keys" in AGENTS.md. A command has the same key in
both windows, and the settings that the defaults' window has too (`jobSettings`) have
the same keys there.
"""

from __future__ import annotations

import ctypes
import datetime
import os
from ctypes import wintypes
from typing import Any

import addonHandler
import languageHandler
import wx
from gui import guiHelper

from . import mainFrame

from .. import feedback, settings
from ..core import submit, tracks
from ..core.submit import ADULT, AUDIO_FORMAT, INSTRUCTIONS, OVERLAP, VOICE
from .jobSettings import OVERLAPS, Row, SettingsDialog, overlapLabels, voiceName

addonHandler.initTranslation()


def captionsLabels() -> dict[str, str]:
	"""The choices for reading closed captions aloud, as SceneTell's website names them."""
	return {
		# Translators: A choice for reading a video's closed captions aloud: they are not read.
		submit.CAPTIONS_OFF: _("Off"),
		# Translators: A choice for reading a video's closed captions aloud: SceneTell picks the track itself.
		submit.CAPTIONS_AUTO: _("Let SceneTell decide"),
		# Translators: A choice for reading a video's closed captions aloud: the person picks the track.
		submit.CAPTIONS_TRACK: _("Choose a track"),
	}


def _languageName(tag: str) -> str:
	"""A track's language in NVDA's language, the file's own tag where NVDA has no name for it, or "" for none."""
	code = tracks.languageCode(tag)
	if not code:
		return ""
	name = languageHandler.getLanguageDescription(code.replace("-", "_"))
	return name if isinstance(name, str) and name and "Unknown" not in name else tag


def trackLabel(track: tracks.Track) -> str:
	"""One track for a list, as SceneTell's website writes it.

	Its number from 1, then its language, its title and what it is for.
	"""
	language = _languageName(track.language)
	title = track.title.strip()
	details = [language] if language else []
	if title and title != language:
		details.append(title)
	what = (
		# Translators: Says an audio track of a video is a dub.
		("dub", _("dub")),
		# Translators: Says a track of a video is a commentary on it.
		("commentary", _("commentary")),
		# Translators: Says a caption track holds only what the audio's own language leaves out.
		("forced", _("foreign speech and signs only")),
		# Translators: Says a track of a video is made for people who are deaf or hard of hearing.
		("hearingImpaired", _("for deaf and hard of hearing people")),
		# Translators: Says an audio track of a video already has audio description.
		("visualImpaired", _("audio description")),
		# Translators: Says a track is the one the video plays by default.
		("isDefault", _("default")),
	)
	# A title often says the same, as in a commentary track named Commentary.
	said = {detail.casefold() for detail in details}
	details += [words for flag, words in what if getattr(track, flag) and words.casefold() not in said]
	if not details:
		# Translators: A track of a video by its number, from 1.
		return _("Track {number}").format(number=track.number + 1)
	# Translators: A track of a video by its number, from 1, then what is known of it, as in "Track 2: English, dub".
	return _("Track {number}: {details}").format(number=track.number + 1, details=", ".join(details))


class _SystemTime(ctypes.Structure):
	_fields_ = [
		(name, wintypes.WORD)
		for name in ("year", "month", "weekday", "day", "hour", "minute", "second", "milliseconds")
	]


def _when(iso: str) -> str:
	"""A time as SceneTell writes it, as Windows writes a long date and a short time for this person."""
	try:
		at = datetime.datetime.fromisoformat(iso).astimezone()
	except ValueError:
		return iso
	moment = _SystemTime(at.year, at.month, 0, at.day, at.hour, at.minute, at.second, 0)
	date, time = ctypes.create_unicode_buffer(128), ctypes.create_unicode_buffer(128)
	kernel32 = ctypes.windll.kernel32
	# 2 is DATE_LONGDATE for a date and TIME_NOSECONDS for a time.
	if kernel32.GetDateFormatEx(None, 2, ctypes.byref(moment), None, date, len(date), None) and (
		kernel32.GetTimeFormatEx(None, 2, ctypes.byref(moment), None, time, len(time))
	):
		# Translators: A date and a time, as in "Friday, December 18, 2026, 1:15 PM".
		return _("{date}, {time}").format(date=date.value, time=time.value)
	return at.strftime("%x %H:%M")


def _rateText(perSecond: float) -> str:
	if perSecond == int(perSecond):
		return feedback.credits(int(perSecond))
	# Translators: A price that is not a whole number of credits. {n} is the number.
	return _("{n} credits").format(n=f"{perSecond:.2f}".rstrip("0").rstrip("."))


def _balanceSentence(prep: submit.Preparation, total: int, several: bool) -> str:
	balance = prep.balance
	if balance is None or not total:
		return ""
	if balance >= total:
		# Translators: The user's credit balance. {balance} is a number of credits.
		return _("You have {balance}.").format(balance=feedback.credits(balance))
	if not prep.billing:
		# Translators: Said when the balance is short and credits can't be bought. {balance} is a number of credits.
		return _("You have {balance}, which isn't enough.").format(balance=feedback.credits(balance))
	if several:
		# Translators: Said when the balance is short of several videos' price. {balance} is a number of credits.
		waits = _("You have {balance}, so they wait until you add credits on SceneTell's website.")
	else:
		# Translators: Said when the balance is short. {balance} is a number of credits.
		waits = _("You have {balance}, so it waits until you add credits on SceneTell's website.")
	return waits.format(balance=feedback.credits(balance))


def priceSentence(prep: submit.Preparation, dispatch: bool = True) -> str:
	"""What describing the videos costs, or "" with no video.

	Each video has a price, or only the price of a second, or none at all.
	"""
	videos = prep.videos
	if not videos:
		return ""
	several = len(videos) > 1
	if not dispatch:
		# Translators: Said when the job will wait to be started from the add-on's Jobs and downloads window.
		return _("Nothing is charged until you start the description from Jobs and downloads.")
	known = [q.costCredits for q in prep.quotes if q.costCredits is not None]
	rated = sum(1 for v, q in zip(videos, prep.quotes) if q.costCredits is None and not v.durationS)
	rated = rated if prep.rate is not None else 0
	unpriced = len(videos) - len(known) - rated
	parts: list[str] = []
	if known:
		total = sum(known)
		if len(known) < len(videos):
			# Translators: The price of the videos whose length is known, among several. {n} videos, {price} credits.
			cost = ngettext(
				"{n} of the videos costs {price}.", "{n} of the videos cost {price} together.", len(known)
			).format(n=len(known), price=feedback.credits(total))
		elif not total:
			# Translators: Said when SceneTell's price for the description is nothing.
			cost = _("These descriptions are free.") if several else _("This description is free.")
		elif several:
			# Translators: The price of describing several videos. {price} is a number of credits.
			cost = _("Together they cost {price}.").format(price=feedback.credits(total))
		else:
			# Translators: The price of describing a video. {price} is a number of credits.
			cost = _("It costs {price}.").format(price=feedback.credits(total))
		parts += [cost, _balanceSentence(prep, total, len(known) > 1)]
	if rated and prep.rate is not None:
		parts.append(_rateSentence(prep.rate, rated, several))
	if unpriced:
		parts.append(_unpricedSentence(unpriced, several))
	return " ".join(part for part in parts if part)


def _rateSentence(rate: submit.Rate, n: int, several: bool) -> str:
	"""What is said of videos whose length can't be read here: the price of a second, as on SceneTell's website."""
	if not several:
		if not rate.perSecond:
			# Translators: Said when a video's length can't be read on this computer and its description is free.
			return _(
				"This video's length couldn't be read here, but describing it is free. "
				"The description starts once SceneTell has checked the video."
			)
		# Translators: Said when a video's length can't be read on this computer, so only the price of a second
		# can be told. {rate} and {minimum} are numbers of credits.
		return _(
			"This video's length couldn't be read here, so its exact price can't be shown. "
			"Describing costs {rate} for each second of video, and at least {minimum}. "
			"The description starts once SceneTell has checked the video. "
			"If you don't have enough credits, SceneTell emails you a link to buy them."
		).format(rate=_rateText(rate.perSecond), minimum=feedback.credits(rate.minimum))
	if not rate.perSecond:
		# Translators: Said when the length of some of several videos can't be read on this computer and
		# their descriptions are free. {n} is how many.
		return ngettext(
			"The length of {n} video couldn't be read here, but describing it is free.",
			"The length of {n} videos couldn't be read here, but describing them is free.",
			n,
		).format(n=n)
	# Translators: Said when the length of some of several videos can't be read on this computer, so only the
	# price of a second can be told. {n} is how many, {rate} and {minimum} are numbers of credits.
	return ngettext(
		"The length of {n} video couldn't be read here, so its exact price can't be shown. "
		"Describing costs {rate} for each second of video, and at least {minimum}. "
		"Its description starts once SceneTell has checked it. "
		"If you don't have enough credits, SceneTell emails you a link to buy them.",
		"The length of {n} videos couldn't be read here, so their exact price can't be shown. "
		"Describing costs {rate} for each second of video, and at least {minimum} for each video. "
		"Each description starts once SceneTell has checked the video. "
		"If you don't have enough credits, SceneTell emails you a link to buy them.",
		n,
	).format(n=n, rate=_rateText(rate.perSecond), minimum=feedback.credits(rate.minimum))


def _unpricedSentence(n: int, several: bool) -> str:
	"""What is said of videos SceneTell gave no price for. Uploading them starts nothing."""
	if not several:
		# Translators: Said when SceneTell could not give a video's price. It can be uploaded and started later.
		return _(
			"SceneTell couldn't give the price. You can still upload, "
			"and start the description from Jobs and downloads once the video has been checked."
		)
	# Translators: Said when SceneTell could not give the price of some of several videos. {n} is how many.
	return ngettext(
		"SceneTell couldn't give the price of {n} video. "
		"Start its description from Jobs and downloads once it has been checked.",
		"SceneTell couldn't give the price of {n} videos. "
		"Start their descriptions from Jobs and downloads once they have been checked.",
		n,
	).format(n=n)


def filesText(prep: submit.Preparation) -> str:
	"""The chosen videos, for the field that shows them: one with its length, several by name."""
	videos = prep.videos
	if not videos:
		return ""
	if len(videos) == 1:
		# Translators: The chosen video. {name} is its file name, {length} its length.
		return _("{name}, {length}").format(
			name=videos[0].name, length=feedback.duration(videos[0].durationS)
		)
	# Translators: The chosen videos. {n} is how many, {names} their file names.
	return _("{n} videos: {names}").format(n=len(videos), names=", ".join(v.name for v in videos))


def tooLargeSentence(prep: submit.Preparation) -> str:
	"""Which chosen videos were left out as larger than SceneTell takes, or ""."""
	left = prep.tooLarge
	if not left:
		return ""
	limit = feedback.size(prep.maxUploadBytes)
	if len(left) == 1 and prep.videos:
		# Translators: Said of one of several chosen videos, which is larger than SceneTell accepts.
		# {name} is its file name, {size} its size and {limit} the largest size accepted.
		return _("{name} is left out: it is {size}, and the upload limit is {limit}.").format(
			name=left[0].name, size=feedback.size(left[0].size), limit=limit
		)
	if len(left) == 1:
		# Translators: Said of a chosen video that is larger than SceneTell accepts, as on SceneTell's website.
		# {name} is its file name, {size} its size and {limit} the largest size accepted.
		return _("{name} is {size}. The upload limit is {limit}.").format(
			name=left[0].name, size=feedback.size(left[0].size), limit=limit
		)
	# Translators: Said of chosen videos that are larger than SceneTell accepts, which are left out.
	# {names} lists their file names and {limit} is the largest size accepted.
	return _("Left out as too large: {names}. The upload limit is {limit}.").format(
		names=", ".join(v.name for v in left), limit=limit
	)


def duplicateSentence(prep: submit.Preparation) -> str:
	"""The warning that a chosen video may already have an unfinished job, as SceneTell's website words it, or ""."""
	found = [(video, job) for video, job in zip(prep.videos, prep.duplicates) if job is not None]
	if not found:
		return ""
	if len(prep.videos) == 1:
		job = found[0][1]
		if job.notStarted:
			# Translators: A warning before a video is uploaded. {name} is an earlier job and {date} when its
			# video was sent. That job was never started.
			text = _(
				"This may be the same video as {name}, which you sent on {date}. "
				"It has been checked and is waiting for you to start its description. "
				"If it is the same, you can start it from Jobs and downloads instead of sending it again."
			)
		else:
			# Translators: A warning before a video is uploaded. {name} is an earlier job and {date} when its
			# video was sent. That job is still being described.
			text = _(
				"This may be the same video as {name}, which you sent on {date} and which isn't finished yet. "
				"If it is, sending it again won't finish it any sooner."
			)
		return text.format(name=job.name, date=_when(job.createdAt))
	# Translators: A warning before several videos are uploaded. {names} lists the files that may already
	# have a job that isn't finished.
	return ngettext(
		"{names} may be a video you sent before, whose job isn't finished yet. "
		"Sending it again won't finish it any sooner.",
		"{names} may be videos you sent before, whose jobs aren't finished yet. "
		"Sending them again won't finish them any sooner.",
		len(found),
	).format(names=", ".join(video.name for video, _job in found))


def filesLabel(prep: submit.Preparation) -> str:
	if len(prep.videos) > 1:
		# Translators: The label of the field that shows the chosen videos, when there are several.
		return _("Video &files:")
	# Translators: The label of the field that shows the chosen video, as SceneTell's website names it.
	return _("Video &file:")


def anywayLabel(prep: submit.Preparation) -> str:
	if len(prep.videos) > 1:
		# Translators: A checkbox that must be ticked to upload videos that may already have an unfinished job.
		return _("Upload these videos any&way")
	# Translators: A checkbox that must be ticked to upload a video that may already have an unfinished
	# job, as SceneTell's website names it.
	return _("Upload this video any&way")


def defaultsSentence(prep: submit.Preparation) -> str:
	params = prep.defaults
	# Translators: Describes the defaults a quick description uses. {voice} is a voice's name.
	parts = [_("the voice {voice}").format(voice=voiceName(prep, params.get(VOICE)))]
	overlap = params.get(OVERLAP)
	if overlap in OVERLAPS and overlap != "auto":
		# Translators: Describes a default. {choice} is Avoid or Talk over.
		parts.append(
			_("describing over speech set to {choice}").format(
				choice=overlapLabels()[OVERLAPS.index(overlap)],
			)
		)
	if params.get(INSTRUCTIONS, "").strip():
		# Translators: Describes a default: the organization's description instructions.
		parts.append(_("your description instructions"))
	if params.get(AUDIO_FORMAT) == "mp3":
		# Translators: Describes a default: MP3 audio downloads.
		parts.append(_("MP3 audio"))
	return ", ".join(parts)


def _finishDialog(dialog: wx.Dialog, sizer: wx.Sizer) -> None:
	main = wx.BoxSizer(wx.VERTICAL)
	main.Add(sizer, border=guiHelper.BORDER_FOR_DIALOGS, flag=wx.ALL)
	dialog.SetSizer(main)
	main.Fit(dialog)
	dialog.CentreOnScreen()


class QuickDialog(wx.Dialog):
	def __init__(self, parent: wx.Window, app: Any, prep: submit.Preparation) -> None:
		# Translators: The title of the quick window for describing videos.
		super().__init__(parent, title=_("Describe with SceneTell"))
		self._app = app
		self._prep = prep
		videos = prep.videos
		if len(videos) == 1:
			# Translators: The quick summary. {name} is a file, {length} its length, {defaults} a list.
			what = _("Describe {name}, {length}, with {defaults}.").format(
				name=videos[0].name,
				length=feedback.duration(videos[0].durationS),
				defaults=defaultsSentence(prep),
			)
		else:
			# Translators: The quick summary for several videos. {defaults} is a list.
			what = _("Describe {n} videos with {defaults}.").format(
				n=len(videos), defaults=defaultsSentence(prep)
			)
		sentences = [what, priceSentence(prep), tooLargeSentence(prep), duplicateSentence(prep)]
		sHelper = guiHelper.BoxSizerHelper(self, orientation=wx.VERTICAL)
		summary = sHelper.addItem(wx.StaticText(self, label=" ".join(s for s in sentences if s)))
		summary.Wrap(self.FromDIP(480))
		self.adult = sHelper.addItem(
			# Translators: The adult content checkbox, as SceneTell's website names it.
			wx.CheckBox(self, label=_("&Describe adult content explicitly")),
		)
		# An unfinished job may be of the same video. As on the website, it is sent only once the person says so.
		self.anyway: wx.CheckBox | None = None
		if any(prep.duplicates):
			self.anyway = sHelper.addItem(wx.CheckBox(self, label=anywayLabel(prep)))
			self.anyway.Bind(wx.EVT_CHECKBOX, lambda evt: self.go.Enable(evt.IsChecked()))
		buttons = guiHelper.ButtonHelper(wx.HORIZONTAL)
		starts = any(prep.shown(i) for i in range(len(videos)))
		self.go = buttons.addButton(
			self,
			# Translators: The button that uploads and starts the description, as SceneTell's website names it.
			label=_("&Upload and describe")
			if starts
			# Translators: The button that uploads, where the description can't start by itself, as SceneTell's
			# website names it.
			else _("&Upload"),
		)
		self.go.SetDefault()
		self.go.Bind(wx.EVT_BUTTON, self._onGo)
		# Translators: The button that opens the New job form, which has every setting of the job.
		custom = buttons.addButton(self, label=_("&Customize..."))
		custom.Bind(wx.EVT_BUTTON, self._onSettings)
		if prep.short and prep.billing:
			buy = buttons.addButton(self, label=buyLabel())
			buy.Bind(wx.EVT_BUTTON, lambda evt: app.openOnWeb("billing"))
		cancel = buttons.addButton(self, id=wx.ID_CANCEL)
		cancel.Bind(wx.EVT_BUTTON, lambda evt: self.Destroy())
		sHelper.addDialogDismissButtons(buttons)
		self.EscapeId = wx.ID_CANCEL
		_finishDialog(self, sHelper.sizer)
		if self.anyway is None:
			self.go.SetFocus()
		else:
			self.go.Disable()
			self.anyway.SetFocus()

	def _onGo(self, evt: wx.CommandEvent) -> None:
		params = dict(self._prep.defaults)
		params[ADULT] = "on" if self.adult.Value else "off"
		self.Destroy()
		self._app.startUploads(self._prep, submit.Choices(params=params, dispatch=True))

	def _onSettings(self, evt: wx.CommandEvent) -> None:
		adult = self.adult.Value
		anyway = self.anyway is not None and self.anyway.Value
		self.Destroy()
		_show(FormDialog(mainFrame(), self._app, self._prep, adult, anyway))


def buyLabel() -> str:
	# Translators: The button that opens SceneTell's billing page, shown when the balance is short.
	return _("Bu&y credits")


class _Shown(wx.TextCtrl):
	"""A field that only shows something, on one line, so that NVDA reads it as its window opens.

	Tab stops at it all the same, so that it can be read again. Windows' own stops only at
	one that can be typed in, or that has several lines.
	"""

	def AcceptsFocusFromKeyboard(self) -> bool:
		return self.IsShown() and self.IsEnabled()


def whyTheForm() -> str:
	# Translators: The first sentence of the New job form when the Describe video command opened it. "Do not
	# show this form again" is the name of a checkbox near the end of the form.
	return _(
		"This form has every setting for a new job. To get a short window that uses your "
		"organization's defaults instead, check Do not show this form again."
	)


class FormDialog(SettingsDialog):
	"""The New job form, on the videos of `prep`, which may be none.

	`surfaced` is for the form that the quick command opened in place of its short window.
	It says so first, and has the checkbox that brings the short window from then on.
	"""

	def __init__(
		self,
		parent: wx.Window,
		app: Any,
		prep: submit.Preparation,
		adult: bool = False,
		anyway: bool = False,
		surfaced: bool = False,
	) -> None:
		# Translators: The title of the full form, as SceneTell's website names its page.
		super().__init__(parent, _("New SceneTell job"), app, prep)
		# Counts the times videos were chosen with Browse, so that an answer about earlier ones is dropped.
		self._asked = 0
		self._reading = False
		# Whether the person has typed a name for the job, which another video then leaves alone.
		self._named = False
		gap = guiHelper.SPACE_BETWEEN_VERTICAL_DIALOG_ITEMS
		self._sentence(self, self._rows, whyTheForm() if surfaced else "")

		# The video or videos. Their label must come just before the field, which takes its name from it.
		self.filesLabel = wx.StaticText(self, label=filesLabel(prep))
		self.files = _Shown(self, style=wx.TE_READONLY, size=self.FromDIP(wx.Size(360, -1)))
		# Translators: The button that opens the standard dialog for choosing the videos to describe.
		self.browse = wx.Button(self, label=_("&Browse..."))
		self.browse.Bind(wx.EVT_BUTTON, self._onBrowse)
		fileRow = wx.BoxSizer(wx.HORIZONTAL)
		fileRow.Add(self.filesLabel, flag=wx.ALIGN_CENTER_VERTICAL)
		fileRow.AddSpacer(guiHelper.SPACE_BETWEEN_ASSOCIATED_CONTROL_HORIZONTAL)
		fileRow.Add(self.files, proportion=1, flag=wx.ALIGN_CENTER_VERTICAL)
		fileRow.AddSpacer(guiHelper.SPACE_BETWEEN_BUTTONS_HORIZONTAL)
		fileRow.Add(self.browse, flag=wx.ALIGN_CENTER_VERTICAL)
		self._rows.Add(fileRow, flag=wx.BOTTOM | wx.EXPAND, border=gap)
		self.tooLarge = self._sentence(self, self._rows)
		self.each = self._sentence(self, self._rows)

		self.name, self._nameRow = self._labelled(
			self,
			self._rows,
			# Translators: The job name field, as SceneTell's website names it.
			_("&Job name:"),
			wx.TextCtrl,
			size=self.FromDIP(wx.Size(320, -1)),
		)
		self.name.SetMaxLength(submit.NAME_MAX)
		self.name.Bind(wx.EVT_TEXT, self._onName)

		self._addVoice()

		# The video's own tracks, for one video. The group's controls are the group's children, so that NVDA
		# says the group's name on the way in.
		# Translators: The name of the group of settings that choose one of a video's audio tracks and its
		# closed captions, as SceneTell's website names it.
		tracksSizer = wx.StaticBoxSizer(wx.VERTICAL, self, _("Audio track and closed captions (beta)"))
		box = tracksSizer.GetStaticBox()
		self._tracksRow = Row(self._rows, tracksSizer)
		self._rows.Add(tracksSizer, flag=wx.BOTTOM | wx.EXPAND, border=gap)
		self.tracksNote = self._sentence(box, tracksSizer)
		self.audioNote = self._sentence(box, tracksSizer)
		self._audio: list[int] = []
		self.audioTrack, self._audioRow = self._labelled(
			box,
			tracksSizer,
			# Translators: The choice of one of a video's audio tracks, as SceneTell's website names it.
			_("Audio &track:"),
			wx.Choice,
			choices=[],
			size=self.FromDIP(wx.Size(320, -1)),
		)
		self.captionsNote = self._sentence(box, tracksSizer)
		self._modes: list[str] = []
		self.captions, self._captionsRow = self._labelled(
			box,
			tracksSizer,
			# Translators: The choice of whether a video's closed captions are read aloud, as SceneTell's
			# website names it.
			_("&Reading closed captions aloud:"),
			wx.Choice,
			choices=[],
		)
		self.captions.Bind(wx.EVT_CHOICE, self._onCaptions)
		self._captionTracks: list[int] = []
		self.captionTrack, self._captionTrackRow = self._labelled(
			box,
			tracksSizer,
			# Translators: The choice of one of a video's closed caption tracks, as SceneTell's website names it.
			_("&Closed caption track:"),
			wx.Choice,
			choices=[],
			size=self.FromDIP(wx.Size(320, -1)),
		)
		# Translators: A checkbox that has the speaker names and sounds written in closed captions read aloud
		# too, as SceneTell's website names it.
		self.asides = wx.CheckBox(box, label=_("Also read spea&ker names and sounds"))
		self._asidesRow = self._add(tracksSizer, self.asides)

		# Translators: The name of the group that holds the adult content checkbox, as SceneTell's website names it.
		adultSizer = wx.StaticBoxSizer(wx.VERTICAL, self, _("Adult content (alpha)"))
		# Translators: The adult content checkbox, as SceneTell's website names it.
		self.adult = wx.CheckBox(adultSizer.GetStaticBox(), label=_("&Describe adult content explicitly"))
		self.adult.Value = adult
		adultSizer.Add(self.adult, flag=wx.ALL, border=self.FromDIP(4))
		self._rows.Add(adultSizer, flag=wx.BOTTOM | wx.EXPAND, border=gap)

		self._addInstructions()
		self._addOverlap()
		self._addFormat()
		self._showPlanSettings()

		# Translators: Whether the description starts by itself once the upload is checked.
		self.dispatch = wx.CheckBox(self, label=_("&Start describing as soon as the upload is checked"))
		self.dispatch.Value = True
		self.dispatch.Bind(wx.EVT_CHECKBOX, self._onDispatch)
		self._add(self._rows, self.dispatch)
		self.price = self._sentence(self, self._rows)

		self.duplicate = self._sentence(self, self._rows)
		self.anyway = wx.CheckBox(self, label=anywayLabel(prep))
		self.anyway.Value = anyway
		self.anyway.Bind(wx.EVT_CHECKBOX, lambda evt: self._refresh())
		self._anywayRow = self._add(self._rows, self.anyway)

		self.saveDefaults = wx.CheckBox(
			self,
			# Translators: A checkbox that also saves the form's choices as the organization's defaults.
			label=_("Save these choices as &my organization's defaults"),
		)
		# Only an organization's owners and admins may change its defaults.
		self._add(self._rows, self.saveDefaults).show(prep.canEditDefaults)

		# Translators: A checkbox in the New job form when the Describe video command opened it. Checked, that
		# command opens its short window from then on. It is the setting "Show the New job form when I
		# describe a video", turned around.
		self.hide = wx.CheckBox(self, label=_("Do &not show this form again"))
		self.hide.Value = not settings.conf()["newJobForm"]
		self.hide.Bind(wx.EVT_CHECKBOX, self._onHide)
		self._add(self._rows, self.hide).show(surfaced)

		self._buttons = wx.BoxSizer(wx.HORIZONTAL)
		# Translators: The button that uploads, as SceneTell's website names it.
		self.upload = wx.Button(self, label=_("&Upload"))
		self.upload.SetDefault()
		self.upload.Bind(wx.EVT_BUTTON, self._onUpload)
		self.buy = wx.Button(self, label=buyLabel())
		self.buy.Bind(wx.EVT_BUTTON, lambda evt: app.openOnWeb("billing"))
		cancel = wx.Button(self, id=wx.ID_CANCEL)
		cancel.Bind(wx.EVT_BUTTON, lambda evt: self._close())
		for button in (self.upload, self.buy, cancel):
			self._buttons.Add(button, flag=wx.LEFT, border=guiHelper.SPACE_BETWEEN_BUTTONS_HORIZONTAL)
		self._rows.Add(self._buttons, flag=wx.ALIGN_RIGHT)
		self.EscapeId = wx.ID_CANCEL

		self._showVideos()
		self.CentreOnScreen()
		if not prep.videos:
			self.browse.SetFocus()
		elif len(prep.videos) == 1:
			self.name.SetFocus()
		else:
			(self.language if self._languageRow.shown else self.voice).SetFocus()

	# ------------------------------------------------------------------ the videos

	def _showVideos(self) -> None:
		"""Show what depends on the videos: their names, tracks and price, and jobs that may be of them."""
		prep = self._prep
		videos = prep.videos
		one = videos[0] if len(videos) == 1 else None
		self.filesLabel.Label = filesLabel(prep)
		self.files.Value = filesText(prep)
		self._say(self.tooLarge, tooLargeSentence(prep))
		# Translators: Said in the New job form when several videos are chosen.
		self._say(self.each, _("These settings apply to each video.") if len(videos) > 1 else "")
		self._nameRow.show(one is not None)
		if one is not None and not self._named:
			# The file's name without its extension, as the quick window's jobs are named.
			self.name.ChangeValue((os.path.splitext(one.name)[0] or one.name)[: submit.NAME_MAX])
		self._showTracks(one is not None)
		# The description can start by itself only at a price that was shown.
		self.dispatch.Enable(not videos or any(prep.shown(i) for i in range(len(videos))))
		self._showPrice()
		self._say(self.duplicate, duplicateSentence(prep))
		self.anyway.Label = anywayLabel(prep)
		self._anywayRow.show(any(prep.duplicates))
		self._buttons.Show(self.buy, prep.short and prep.billing)
		self._refresh()
		self._fit()

	def _showTracks(self, one: bool) -> None:
		"""Show one video's audio tracks and closed captions, in the website's words, or nothing for none or several.

		The group is there when it has a choice in it, or something to tell that is not true of
		most videos. A video with one audio track and no closed captions has neither, and NVDA
		would read its sentence each time the form opens.
		"""
		found = self._prep.tracks if one else None
		audio = found.audio if found is not None else ()
		readable = found.readable if found is not None else ()
		plain = found is not None and len(audio) == 1 and not found.captions
		self._tracksRow.show(one and not plain)
		# Translators: Said when a video's tracks can't be read on this computer.
		unread = _("This video's tracks couldn't be read here, so the job will use its first audio track.")
		self._say(self.tracksNote, unread if one and found is None else "")
		self._audio = [track.number for track in audio]
		self.audioTrack.Set([trackLabel(track) for track in audio])
		if audio:
			self.audioTrack.Selection = 0
		# One track is no choice. The website lists it all the same, beside a button that plays it.
		self._audioRow.show(len(audio) > 1)
		# Translators: Said in place of the list of a video's audio tracks, as on SceneTell's website.
		silent = _("This video has no audio tracks.")
		self._say(self.audioNote, silent if found is not None and not audio else "")
		note = ""
		self._modes = []
		if not one or plain:
			pass
		elif found is None:
			# Nobody can pick a track that can't be listed, so SceneTell may pick it, once it has the file.
			self._modes = [submit.CAPTIONS_OFF, submit.CAPTIONS_AUTO]
		elif readable:
			self._modes = [submit.CAPTIONS_OFF, submit.CAPTIONS_TRACK]
		elif found.captions:
			# Translators: Said in place of the choice of reading closed captions aloud, when every caption
			# track of the video holds pictures, as on SceneTell's website.
			note = _(
				"This video's closed captions are stored as pictures, "
				"which SceneTell can't read aloud just yet. This feature is coming."
			)
		else:
			# Translators: Said in place of the choice of reading closed captions aloud, as on SceneTell's website.
			note = _(
				"This video has no closed captions. It may still have open captions, which are part of the picture."
			)
		self._say(self.captionsNote, note)
		labels = captionsLabels()
		self.captions.Set([labels[mode] for mode in self._modes])
		if self._modes:
			self.captions.Selection = 0
		self._captionsRow.show(bool(self._modes))
		self._captionTracks = [track.number for track in readable]
		self.captionTrack.Set([trackLabel(track) for track in readable])
		if readable:
			self.captionTrack.Selection = 0
		self.asides.Value = False
		self._showCaptionChoices()

	def _captionsMode(self) -> str:
		chosen = self.captions.Selection
		return self._modes[chosen] if 0 <= chosen < len(self._modes) else submit.CAPTIONS_OFF

	def _showCaptionChoices(self) -> None:
		"""Show the choice of a track only for Choose a track, and names and sounds only when captions are read."""
		mode = self._captionsMode()
		self._captionTrackRow.show(mode == submit.CAPTIONS_TRACK)
		self._asidesRow.show(mode != submit.CAPTIONS_OFF)

	def _showPrice(self) -> None:
		starts = self.dispatch.Value and self.dispatch.Enabled
		if self._reading:
			# Translators: Shown in the New job form while the price of the videos just chosen is fetched.
			self._say(self.price, _("Getting the price..."))
		else:
			self._say(self.price, priceSentence(self._prep, starts or not self.dispatch.Enabled))

	def _refresh(self) -> None:
		"""Upload is there to press once there is a video, and the person has said so where it may be sent twice."""
		confirmed = self.anyway.Value or not any(self._prep.duplicates)
		self.upload.Enable(bool(self._prep.videos) and not self._reading and confirmed)

	def _onBrowse(self, evt: wx.CommandEvent) -> None:
		paths = self._app.askForVideos(self)
		if not paths:
			return
		self._asked += 1
		asked = self._asked
		self._reading = True
		# The names are shown at once, because NVDA reads the form again when it comes back to the front.
		self.files.Value = ", ".join(os.path.basename(path) for path in paths)
		self._showPrice()
		self._refresh()
		self._fit()
		self._app.videosChosen(self._prep, paths, lambda prep: self._chosen(asked, prep))

	def _chosen(self, asked: int, prep: submit.Preparation | None) -> None:
		"""What the form needs of the videos chosen with Browse is known. None if they can't be used. Main thread."""
		if not self or asked != self._asked:
			return
		self._reading = False
		if prep is not None:
			self._prep = prep
			self.anyway.Value = False
		self._showVideos()
		if prep is not None:
			feedback.speak(self.heard())

	def heard(self) -> str:
		"""What there is to hear of the chosen videos: what NVDA would read of them had the form opened on them."""
		videos = self._prep.videos
		# Translators: Spoken when a video is chosen in the New job form. {length} is its length.
		parts = (
			[_("{length}.").format(length=feedback.duration(videos[0].durationS))] if len(videos) == 1 else []
		)
		about = (self.tooLarge, self.each, self.tracksNote, self.audioNote, self.captionsNote, self.price)
		parts += [
			text.Label.replace("\n", " ") for text, row in self._sentences if row.shown and text in about
		]
		# The warning comes last, as it does in the form, because the checkbox under it is what to do next.
		if self._anywayRow.shown:
			parts.append(self.duplicate.Label.replace("\n", " "))
		return " ".join(parts)

	# ------------------------------------------------------------------ the settings

	def _onName(self, evt: wx.CommandEvent) -> None:
		self._named = True

	def _onHide(self, evt: wx.CommandEvent) -> None:
		settings.conf()["newJobForm"] = not self.hide.Value

	def _onCaptions(self, evt: wx.CommandEvent) -> None:
		self._showCaptionChoices()
		self._fit()

	def _onDispatch(self, evt: wx.CommandEvent) -> None:
		self._showPrice()
		self._fit()

	def _trackParams(self) -> dict[str, str]:
		"""The job params for the video's tracks, or none where the form shows no choice of them."""
		if not self._tracksRow.shown:
			return {}
		audio = self.audioTrack.Selection
		track = self.captionTrack.Selection
		return submit.trackParams(
			self._audio[audio] if 0 <= audio < len(self._audio) else 0,
			self._captionsMode(),
			self._captionTracks[track] if 0 <= track < len(self._captionTracks) else None,
			self.asides.Value,
		)

	def _close(self) -> None:
		self._stopSample()
		self.Destroy()

	def _onUpload(self, evt: wx.CommandEvent) -> None:
		chosen = self._chosenSettings()
		if self.saveDefaults.Value and self._prep.canEditDefaults:
			# Adult content and the tracks are chosen video by video and are never defaults. Instructions
			# that were emptied are saved too, as none. A setting that the plan lacks was not chosen
			# here, so its default stays as it is, as on the website.
			self._app.saveDefaults(
				{key: value for key, value in chosen.items() if key != AUDIO_FORMAT or self._mp3Allowed}
			)
		# A job has instructions only when there are some.
		params = {key: value for key, value in chosen.items() if value}
		params[ADULT] = "on" if self.adult.Value else "off"
		params.update(self._trackParams())
		name = self.name.Value.strip() if len(self._prep.videos) == 1 else ""
		choices = submit.Choices(params=params, dispatch=self.dispatch.Value, name=name)
		self._close()
		self._app.startUploads(self._prep, choices)


def _show(dialog: wx.Dialog) -> None:
	mainFrame().prePopup()
	dialog.Show()
	dialog.Raise()
	mainFrame().postPopup()


def show(app: Any, prep: submit.Preparation, quick: bool) -> None:
	"""Open the window for a command: the New job form, or the quick command's window. Main thread.

	The quick command opens the form too, with a sentence that says so, until the person
	has said, in the form or in the settings, that it need not.
	"""
	if not quick:
		_show(FormDialog(mainFrame(), app, prep))
	elif settings.conf()["newJobForm"]:
		_show(FormDialog(mainFrame(), app, prep, surfaced=True))
	else:
		_show(QuickDialog(mainFrame(), app, prep))
