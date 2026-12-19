"""What there is to say about a job and its runs, in the words of the job's page on SceneTell's website.

The sentences are that page's own, word for word: why a run failed or an upload was
refused, the warnings, the names of runs, the settings as they are read back, the
revision form and its report. So a person who uses both is told the same thing in
both. The add-on's own words are the states (ready, describing, not started), and the
few sentences about its own windows, such as where a revision's files are.

A code this version doesn't know gets one general sentence, because SceneTell can add a
code long before an installed add-on learns of it.

Nothing here makes a window or asks SceneTell anything. The app and the windows gather
what a job's detail, the voices and the billing summary say, and this puts it in words.
"""

from __future__ import annotations

import datetime
from collections.abc import Iterable, Mapping
from typing import Any

import addonHandler
import winKernel

from .. import feedback
from ..core import jobstate, media

addonHandler.initTranslation()

# The run param that holds what a revision was asked to change.
REVISION_TEXT = "revision.text"
# Windows' own short form of a date. NVDA names only the long one.
DATE_SHORTDATE = 0x00000001
# Where the website sends the owner of a description that can no longer be revised.
SUPPORT_EMAIL = "support@scenetell.ai"


def jobName(job: Mapping[str, Any]) -> str:
	return media.jobStem(str(job.get("name") or ""))


def number(value: Any) -> str:
	"""A count of credits, with the thousands apart."""
	return f"{int(value or 0):,}"


# ---------------------------------------------------------------------- when


def _moment(iso: str) -> datetime.datetime | None:
	try:
		return datetime.datetime.fromisoformat(iso).astimezone()
	except ValueError:
		return None


def when(iso: str) -> str:
	"""A time SceneTell gives, as this person's Windows writes a date and a time, without the seconds."""
	moment = _moment(iso)
	if moment is None:
		return ""
	locale = winKernel.LOCALE_NAME_USER_DEFAULT
	date = winKernel.GetDateFormatEx(locale, DATE_SHORTDATE, moment, None)
	time = winKernel.GetTimeFormatEx(locale, winKernel.TIME_NOSECONDS, moment, None)
	return f"{date} {time}"


def day(iso: str) -> str:
	"""A date SceneTell gives, written out, as this person's Windows writes a long date."""
	moment = _moment(iso)
	if moment is None:
		return ""
	return winKernel.GetDateFormatEx(
		winKernel.LOCALE_NAME_USER_DEFAULT, winKernel.DATE_LONGDATE, moment, None
	)


def timestamp(seconds: Any) -> str:
	"""A moment in a video as m:ss, the clock that the script and the warnings are read against."""
	total = round(float(seconds or 0))
	return f"{total // 60}:{total % 60:02d}"


# ---------------------------------------------------------------------- states


def runStateLabel(state: Any) -> str:
	"""A run's state, or a checked job's, in the add-on's own words."""
	labels = {
		# Translators: A job's state.
		"complete": _("ready"),
		# Translators: A job's state.
		"running": _("describing"),
		# Translators: A job's state.
		"awaiting_credits": _("waiting for credits"),
		# Translators: A job's state: uploaded, description not started.
		"new": _("not started"),
		# Translators: A job's state.
		"failed": _("failed"),
		# Translators: A job's state: something failed on SceneTell's side, and SceneTell sees to it.
		"stuck": _("delayed, SceneTell is on it"),
		# Translators: A job's state.
		"cancelled": _("cancelled"),
		# Translators: A job's state.
		"withdrawn": _("withdrawn"),
	}
	return labels.get(str(state), str(state))


def stateLabel(job: Mapping[str, Any]) -> str:
	"""A job's state. Until its upload is checked, that is how the check stands."""
	uploaded = job.get("media_state")
	if uploaded == "failed":
		if job.get("media_error") == jobstate.INTAKE_FAILED:
			# The check failed on SceneTell's side. The file is not to blame, and nothing needs doing.
			return runStateLabel("stuck")
		# Translators: A job's state: SceneTell could not use the uploaded video.
		return _("couldn't be read")
	if uploaded == "pending":
		# Translators: A job's state: SceneTell is checking the uploaded video.
		return _("checking the upload")
	return runStateLabel(job.get("state"))


# ---------------------------------------------------------------------- why


def intakeReasons() -> dict[str, str]:
	"""Why an upload was refused, by SceneTell's code for it."""
	return {
		# Translators: Why an uploaded video was refused, as SceneTell's website says it.
		"missing_upload": _("The upload never arrived in storage. Please try uploading again."),
		# Translators: Why an uploaded video was refused, as SceneTell's website says it.
		"unreadable_media": _(
			"The file couldn't be read as a video. Check that it plays locally and try again."
		),
		# Translators: Why an uploaded video was refused, as SceneTell's website says it.
		"unsupported_format": _("We don't support this file's format."),
		# Translators: Why an uploaded video was refused, as SceneTell's website says it.
		"no_video": _("This file has no video. Please upload a video file."),
		# Translators: Why an uploaded video was refused, as SceneTell's website says it.
		"media_too_large": _("The file is larger than the upload limit. Please upload a smaller file."),
		# Translators: Why an uploaded video was refused, as SceneTell's website says it.
		"media_too_long": _(
			"This video is longer than 3 hours, which is the most we accept. Please upload a shorter one."
		),
		# Translators: Why an uploaded video was refused, as SceneTell's website says it.
		"account_locked": _(
			"This organization's billing is locked while a payment problem is looked into, so uploads are "
			"not available. Contact support."
		),
		# Translators: Said of an upload whose check failed on SceneTell's side, as SceneTell's website
		# says it. The file is not to blame.
		jobstate.INTAKE_FAILED: _(
			"Something went wrong on our side while checking your upload. We're looking into it; there's "
			"nothing you need to do, and the description will start once it's sorted."
		),
	}


def failureReasons() -> dict[str, str]:
	"""Why a run failed, by SceneTell's code for it."""
	return {
		**intakeReasons(),
		# Translators: Why a description failed, as SceneTell's website says it.
		"content_blocked": _(
			"The video's content was refused by our vision models, so no description could be produced."
		),
		# Translators: Why a description failed, as SceneTell's website says it.
		"media_duration_mismatch": _(
			"The file's reported length doesn't match its actual content. Re-export the video and upload "
			"it again."
		),
	}


def failureReason(code: Any) -> str:
	"""Why a run failed, in a sentence. A code this version doesn't know gets the general one."""
	# Translators: Said of a description that failed, when SceneTell gives no reason this version knows.
	return failureReasons().get(str(code or "")) or _("This run could not be completed.")


def knowsFailure(code: Any) -> bool:
	return str(code or "") in failureReasons()


def uploadReason(code: Any) -> str:
	"""What is wrong with an upload, in the sentences of the website's upload check."""
	code = str(code or "")
	reasons = intakeReasons()
	if code == jobstate.INTAKE_FAILED:
		return reasons[code]
	# Translators: Said of an uploaded video that was refused, when SceneTell gives no reason this
	# version knows.
	reason = reasons.get(code) or _("The upload could not be processed. Please try again.")
	# Translators: Said of an uploaded video that SceneTell refused. Why follows it.
	return _("We couldn't use this upload.") + " " + reason


def warningText(warning: Mapping[str, Any]) -> str:
	"""One warning of a run that was described less well than usual somewhere, as the website lists it."""
	texts = {
		# Translators: A warning about a stretch of a described video, as SceneTell's website says it.
		"visual_unavailable": _("We could not extract visual information for this time range."),
		# Translators: A warning about a stretch of a described video, as SceneTell's website says it.
		"visual_degraded": _("Visual description for this time range may be less detailed than usual."),
		# Translators: A warning about a described video, as SceneTell's website says it.
		"media_duration_adjusted": _(
			"The file's reported length differed from its content; we used the actual length."
		),
		# Translators: A warning about a described video, as SceneTell's website says it.
		"captions_unreadable": _(
			"We couldn't read the closed caption track you chose, so its captions aren't read aloud."
		),
	}
	# Translators: A warning about a stretch of a described video, of a kind this version doesn't know.
	text = texts.get(str(warning.get("code"))) or _("Something in this time range did not go as usual.")
	# Translators: A warning about a stretch of a described video. {start} and {end} are moments in the
	# video, such as 1:05, and {text} says what is the matter there.
	return _("From {start} to {end}: {text}").format(
		start=timestamp(warning.get("start_s")), end=timestamp(warning.get("end_s")), text=text
	)


def runOutcome(run: Mapping[str, Any]) -> str:
	"""How a run ended, or why it has not started, in the website's sentence. "" for a run with nothing to say."""
	state = run.get("state")
	if state == "awaiting_credits":
		# Translators: Said of a run that waits for credits, as SceneTell's website says it.
		return _("Waiting for credits. It starts on its own as soon as you have enough.")
	if state == "withdrawn":
		# Translators: Said of a run that was taken back while it waited for credits, as SceneTell's
		# website says it.
		return _("Cancelled before it started. Nothing was charged.")
	if state == "cancelled":
		# Translators: Said of a run that SceneTell's team cancelled, as SceneTell's website says it.
		return _(
			"This run was cancelled by our team. This video can't be run again; contact us if you have "
			"questions."
		)
	if state == "stuck":
		# Translators: Said of a run that failed on SceneTell's side, as SceneTell's website says it.
		return _(
			"Something went wrong on our side. Support has been notified and will fix this job as soon as "
			"possible. We will reach out if we need more information."
		)
	if state == "failed":
		return failureReason(run.get("failure_code"))
	return ""


def waitingText(billing: Mapping[str, Any] | None, jobId: str) -> str:
	"""What a run that waits for credits costs, the balance, and how many credits are missing.

	These are the sentences of the job's credits page on the website,
	from the billing summary. "" when the summary is not there or doesn't have the job.
	"""
	if not billing:
		return ""
	waiting = list(billing.get("waiting") or [])
	entry = next((w for w in waiting if str(w.get("job_id")) == jobId), None)
	balance = (billing.get("balances") or {}).get("describe_video")
	if entry is None or not isinstance(balance, (int, float)):
		return ""
	# Translators: Said of a run that waits for credits, as SceneTell's website says it. {credits} is its
	# price and {balance} what the person has, both numbers of credits.
	text = _(
		"This run costs {credits} credits and you have {balance}. It starts on its own as soon as you "
		"have enough; its settings are fixed."
	).format(credits=number(entry.get("credits")), balance=number(balance))
	needed = int(billing.get("waiting_shortfall_credits") or 0)
	if needed <= 0:
		# Translators: Said of a run that waited for credits, once there are enough, as SceneTell's
		# website says it.
		return text + " " + _("You have enough credits now; it will start in a few seconds.")
	count = len(waiting) + len(billing.get("pending_uploads") or [])
	# Translators: How many more credits start what waits for them, as SceneTell's website says it.
	# {needed} is a number of credits. The first form is for when one run waits, the second for several.
	more = ngettext(
		"You need {needed} more credits to start it.",
		"You need {needed} more credits to start it and the other runs waiting.",
		count,
	)
	return text + " " + more.format(needed=number(needed))


def uploadOutcome(job: Mapping[str, Any]) -> str:
	"""What the website's upload check says of a job that has no run: its upload is checked, refused or ready."""
	uploaded = job.get("media_state")
	if uploaded == "failed":
		return uploadReason(job.get("media_error"))
	if uploaded == "pending":
		# Translators: Said of a video that SceneTell is checking, as SceneTell's website says it.
		return _("We're checking your upload. This usually takes a few seconds; large files can take longer.")
	# Translators: Said of a checked video whose description was not started, as SceneTell's website says it.
	return _("Your upload has been checked. The description is ready to start.")


def stateText(job: Mapping[str, Any]) -> str:
	"""A job and the state it is in, and why its upload was refused if it was.

	The list of jobs says that much. Why a run failed is in the job's own detail (`jobText`).
	"""
	# Translators: A job and the state it is in. {job} is the job's name, and {state} its state, such as
	# "ready" or "couldn't be read". Spoken after Refresh when the job's state has changed, and when
	# Enter is pressed on a job that has nothing to download or start.
	text = _("{job}: {state}.").format(job=jobName(job), state=stateLabel(job))
	if job.get("media_state") == "failed":
		text += " " + uploadReason(job.get("media_error"))
	return text


def jobText(
	job: Mapping[str, Any], detail: Mapping[str, Any] | None = None, billing: Mapping[str, Any] | None = None
) -> str:
	"""A job, its state, and what the website says about that: why it failed, or what it waits for.

	`detail` is the job's detail when it is known, which has the reason of a failed run.
	`billing` is the billing summary, for a job that waits for credits.
	"""
	text = stateText(job)
	state = job.get("state")
	if job.get("media_state") != "ready":
		return text
	if state == "awaiting_credits":
		numbers = waitingText(billing, str(job.get("job_id")))
		# Translators: Said of a job that waits for credits. Its state, "waiting for credits", is said
		# just before.
		return text + " " + (numbers or _("It starts on its own as soon as you have enough."))
	runs = list((detail or {}).get("runs") or [])
	newest = runs[0] if runs else {"state": state}
	if state == "failed" and not runs:
		# The reason is not known yet, and the state has said it failed.
		return text
	outcome = runOutcome(newest) if newest.get("state") == state else ""
	return f"{text} {outcome}" if outcome else text


# ---------------------------------------------------------------------- runs


def runTitle(name: tuple[str, int] | None) -> str:
	"""A run's name standing alone, as the website has it: Initial draft, Revision 2."""
	kind, count = name or (jobstate.OTHER, 0)
	if kind == jobstate.INITIAL:
		if count == 1:
			# Translators: The name of a job's first description, standing alone.
			return _("Initial draft")
		# Translators: The name of a later first description of the same job. {n} is its number.
		return _("Initial draft {n}").format(n=count)
	if kind == jobstate.REVISION:
		# Translators: The name of a revision of a job's description, standing alone. {n} is its number.
		return _("Revision {n}").format(n=count)
	# Translators: The name of a run of a kind this version doesn't know. {n} is its number.
	return _("Run {n}").format(n=count)


def runInline(name: tuple[str, int] | None) -> str:
	"""A run's name inside a sentence, as the website has it: the initial draft, revision 2."""
	kind, count = name or (jobstate.OTHER, 0)
	if kind == jobstate.INITIAL:
		if count == 1:
			# Translators: The name of a job's first description, inside a sentence.
			return _("the initial draft")
		# Translators: The name of a later first description of the same job, inside a sentence.
		return _("initial draft {n}").format(n=count)
	if kind == jobstate.REVISION:
		# Translators: The name of a revision of a job's description, inside a sentence.
		return _("revision {n}").format(n=count)
	# Translators: The name of a run of a kind this version doesn't know, inside a sentence.
	return _("run {n}").format(n=count)


def ofRun(name: str, run: str) -> str:
	"""A file's name, or a job's, with the run it is from, for the files of an earlier run."""
	# Translators: The name of a file that is not from a job's newest run, or of that run's script.
	# {name} is the name it would have otherwise, and {run} the run, such as "Initial draft" or "Revision 1".
	return _("{name}, {run}").format(name=name, run=run)


# ---------------------------------------------------------------------- settings


def languageName(language: Mapping[str, Any]) -> str:
	"""A language as the website names it: its own name, its English name if that differs, and beta."""
	native, english = str(language.get("native_name") or ""), str(language.get("name") or "")
	if native == english:
		# Translators: A language that SceneTell offers as a beta. {nativeName} is its name.
		return _("{nativeName} (beta)").format(nativeName=native) if language.get("beta") else native
	if language.get("beta"):
		# Translators: A language that SceneTell offers as a beta. {nativeName} is its name in itself,
		# and {name} its name in English.
		return _("{nativeName} ({name}, beta)").format(nativeName=native, name=english)
	return f"{native} ({english})"


def fact(name: str, value: Any) -> str:
	# Translators: One fact about a job, on a line of its own. {name} says what it is, such as "Voice",
	# and {value} is the fact. Only the punctuation between them is translated.
	return _("{name}: {value}").format(name=name, value=value)


def track(index: Any) -> str:
	try:
		position = int(index or 0) + 1
	except (TypeError, ValueError):
		position = 1
	# Translators: A track of a video by its number, counted from 1.
	return _("Track {number}").format(number=position)


def settingsLines(params: Mapping[str, Any], voices: Iterable[Mapping[str, Any]] | None) -> list[str]:
	"""A job's settings as the website reads them back, one to a line: every setting, defaults too.

	`voices` are the voices SceneTell offers, or None if they could not be read. The voice
	then shows as its id. The language is the voice's, and is told only where there is
	more than one to choose from.
	"""
	offered = list(voices or [])
	voiceId = params.get("speech.voice")
	voice = next((v for v in offered if v.get("voice_id") == voiceId), None)
	lines: list[str] = []
	languages = {(v.get("language") or {}).get("language") for v in offered}
	if voice is not None and voice.get("language") and len(languages) > 1:
		# Translators: The name of a job setting, as on SceneTell's website.
		lines.append(fact(_("Language"), languageName(voice["language"])))
	if voice is not None or voiceId:
		name = voice.get("display_name") if voice is not None else voiceId
		# Translators: The name of a job setting, as on SceneTell's website.
		lines.append(fact(_("Voice"), name or voiceId))
	# Translators: The name of a job setting, as on SceneTell's website.
	lines.append(fact(_("Audio track"), track(params.get("source.audio_track"))))
	captions = params.get("source.captions")
	if captions == "track":
		read = track(params.get("source.caption_track"))
	elif captions == "auto":
		# Translators: A value of the Closed captions job setting: SceneTell decides whether to read them.
		read = _("Automatic")
	else:
		# Translators: A value of the Closed captions job setting.
		read = _("Not read aloud")
	# Translators: The name of a job setting, as on SceneTell's website.
	lines.append(fact(_("Closed captions"), read))
	if params.get("source.clean_captions") == "false":
		# Translators: A value of the job setting about the speaker names and sounds that captions write out.
		asides = _("Read aloud")
	else:
		# Translators: A value of the job setting about the speaker names and sounds that captions write out.
		asides = _("Left out")
	# Translators: The name of a job setting, as on SceneTell's website.
	lines.append(fact(_("Speaker names and sounds in captions"), asides))
	# Translators: A job setting that is switched on, or off.
	adult = _("On") if params.get("content.adult") == "on" else _("Off")
	# Translators: The name of a job setting, as on SceneTell's website.
	lines.append(fact(_("Adult content"), adult))
	overlaps = {
		# Translators: A value of the Describing over speech job setting.
		"auto": _("Automatic"),
		# Translators: A value of the Describing over speech job setting.
		"avoid": _("Avoid"),
		# Translators: A value of the Describing over speech job setting.
		"talk_over": _("Talk over"),
	}
	overlap = str(params.get("speech.overlap") or "")
	if overlap:
		# Translators: The name of a job setting, as on SceneTell's website.
		lines.append(fact(_("Describing over speech"), overlaps.get(overlap, overlap)))
	audioFormat = str(params.get("output.audio_format") or "")
	if audioFormat:
		# A format's name is the same in every language.
		formats = {"m4a": "M4A", "mp3": "MP3"}
		# Translators: The name of a job setting, as on SceneTell's website.
		lines.append(fact(_("Audio download format"), formats.get(audioFormat, audioFormat)))
	instructions = str(params.get("description.instructions") or "").strip()
	# Translators: The name of a job setting, as on SceneTell's website, and what it shows for a job
	# that was given no instructions.
	lines.append(fact(_("Description instructions"), instructions or _("None")))
	return lines


# ---------------------------------------------------------------------- the revision report


def reportLines(report: Mapping[str, Any] | None) -> list[str]:
	"""A revision's report as lines: each thing that was asked for, and what was done about it.

	`report` is the run's ``revision_report`` output, or None if it could not be loaded.
	"""
	# Translators: The heading over what a revision did about each thing it was asked.
	lines = [_("Revision report")]
	if report is None:
		# Translators: Shown where a revision's report should be, when it could not be loaded.
		return [*lines, _("Couldn't load the report.")]
	# Translators: Said under the Revision report heading, as on SceneTell's website.
	lines.append(_("What was asked for, and what was done about each item."))
	outcomes = {
		# Translators: What a revision did about one thing it was asked: it did it.
		"done": _("Done."),
		# Translators: What a revision did about one thing it was asked: it did not do it.
		"skipped": _("Not done."),
		# Translators: What a revision did about one thing it was asked, when it was asked too many.
		"dropped": _("Not attempted: this run had more items than it could work."),
	}
	items = [item for item in report.get("items") or [] if isinstance(item, Mapping)]
	if not items:
		# Translators: Shown in a revision's report when the revision found nothing to change.
		lines.append(_("The report has no items."))
	for item in items:
		text = str(item.get("text") or "")
		if item.get("whole") is True:
			# Translators: Said of a revision item that is about the whole video.
			where = _("Whole video")
		elif isinstance(item.get("start_s"), (int, float)):
			# Translators: The stretch of the video that a revision item is about. {start} and {end} are
			# moments in the video, such as 1:05.
			where = _("{start} to {end}").format(
				start=timestamp(item.get("start_s")), end=timestamp(item.get("end_s"))
			)
		else:
			where = ""
		# Translators: The name of one thing a revision was asked to change, before the request itself.
		lines.append(fact(_("Revision item"), f"{text} ({where})" if where else text))
		done = " ".join(
			part
			for part in (outcomes.get(str(item.get("outcome")), ""), str(item.get("reason") or ""))
			if part
		)
		# Translators: The name of what a revision did about one thing it was asked, before what it did.
		lines.append(fact(_("Resolution"), done))
	return lines


# ---------------------------------------------------------------------- everything about a job


def runLines(
	run: Mapping[str, Any],
	names: Mapping[str, tuple[str, int]],
	reports: Mapping[str, Mapping[str, Any] | None],
	billing: Mapping[str, Any] | None,
	jobId: str,
	latest: bool = False,
) -> list[str]:
	"""One run as the website shows it: its name, its facts, how it ended, its warnings, what was asked, its report."""
	runId = str(run.get("run_id"))
	title = runTitle(names.get(runId))
	if latest:
		# Translators: The heading of a job's newest run. {run} is its name, such as "Initial draft".
		title = _("Latest run: {run}").format(run=title)
	# Translators: A fact about a run: the state it is in.
	lines = [title, fact(_("State"), runStateLabel(run.get("state")))]
	started = when(str(run.get("created_at") or ""))
	if started:
		# Translators: A fact about a run: when it was started.
		lines.append(fact(_("Started"), started))
	parent = names.get(str(run.get("parent_run_id")))
	if parent is not None:
		# Translators: A fact about a revision: the run that it revised, such as "the initial draft".
		lines.append(fact(_("Based on"), runInline(parent)))
	outcome = runOutcome(run)
	if run.get("state") == "awaiting_credits":
		# The credits page's numbers say that it waits, and for how many.
		outcome = waitingText(billing, jobId) or outcome
	if outcome:
		lines.append(outcome)
	warnings = [w for w in run.get("warnings") or [] if isinstance(w, Mapping)]
	if warnings:
		# Translators: The heading over a run's warnings.
		lines.append(_("Warnings"))
		lines += [warningText(w) for w in warnings]
	params = dict(run.get("params") or {})
	if params:
		# Translators: The heading over what the person asked a run for.
		lines.append(_("Your input"))
		# Translators: The name of what a revision was asked to change, before the instructions themselves.
		known = {REVISION_TEXT: _("Revision instructions")}
		lines += [fact(known.get(str(key)) or str(key), value) for key, value in params.items()]
	if media.revisionReport(run) is not None:
		lines += reportLines(reports.get(runId))
	return lines


def detailsText(
	detail: Mapping[str, Any],
	voices: Iterable[Mapping[str, Any]] | None = None,
	reports: Mapping[str, Mapping[str, Any] | None] | None = None,
	billing: Mapping[str, Any] | None = None,
) -> str:
	"""Everything the job's page on the website tells, laid out to be heard a line at a time.

	Each part is a heading on a line of its own, then lines of "Name: value", with an
	empty line before the next part. The newest run comes first, because how the job
	stands is what a person most often opens this for. Then come the job's details and
	its settings, and then its earlier runs, newest first.

	`reports` has each revision's report by run id, with None for one that could not be
	loaded. `voices` and `billing` are as SceneTell gives them, or None.
	"""
	runs = [run for run in detail.get("runs") or [] if isinstance(run, Mapping)]
	names = jobstate.runNames(runs)
	jobId = str(detail.get("job_id") or "")
	parts: list[list[str]] = []
	if runs:
		parts.append(runLines(runs[0], names, reports or {}, billing, jobId, latest=True))
	else:
		# Translators: A fact about a job: the state it is in.
		parts.append([fact(_("State"), stateLabel(detail)), uploadOutcome(detail)])
	# Translators: The heading over the facts about a job that never change.
	about = [_("Job details")]
	if detail.get("original_filename"):
		# Translators: A fact about a job: the name of the file it was made from.
		about.append(fact(_("Original file"), detail["original_filename"]))
	if detail.get("media_duration"):
		# Translators: A fact about a job: how long its video is.
		about.append(fact(_("Duration"), feedback.duration(float(detail["media_duration"]))))
	created = when(str(detail.get("created_at") or ""))
	if created:
		# Translators: A fact about a job: when it was made.
		about.append(fact(_("Created"), created))
	parts.append(about)
	# Translators: The heading over a job's settings, which were chosen when it was made.
	parts.append([_("Job settings"), *settingsLines(dict(detail.get("params") or {}), voices)])
	if len(runs) > 1:
		# Translators: The heading over a job's runs before its newest one.
		parts.append([_("Earlier runs")])
		parts += [runLines(run, names, reports or {}, billing, jobId) for run in runs[1:]]
	return "\n\n".join("\n".join(lines) for lines in parts)


# ---------------------------------------------------------------------- asking for a revision


def revisionText(left: int) -> str:
	"""The price of a revision paid for with one of the person's revisions. `left` counts this one."""
	if left > 1:
		# Translators: The price of a revision that the plan covers. {n} counts this one, and is 2 or more.
		return _("This uses 1 of your {n} revisions.").format(n=left)
	# Translators: The price of a revision that the plan covers, when it is the last one left.
	return _("This uses your last revision.")


def soonestRevisions(billing: Mapping[str, Any] | None) -> Mapping[str, Any] | None:
	"""The person's revisions that expire soonest, from the billing summary: how many, and when."""
	expiring = (billing or {}).get("expiring") or []
	return next((entry for entry in expiring if entry.get("credit_type") == "revision"), None)


def revisionUse(left: int, soonest: Mapping[str, Any] | None = None) -> str:
	"""What a revision will use, to be told before the person writes one.

	`left` is how many revisions the organization has, and `soonest` those of them that
	expire first (`soonestRevisions`). The sentences are the ones the website has under
	the revision form's button, and in its directions when no revision is left.
	"""
	if left <= 0:
		# Translators: Said in the revision window when the plan's revisions are used up, as SceneTell's
		# website says it.
		return _(
			"You have no revisions left, so a revision costs 200 credits, whatever the length of the video."
		)
	text = revisionText(left)
	date = day(str(soonest.get("expires_at") or "")) if soonest else ""
	if not date:
		return text
	if left == 1:
		# Translators: Said after "This uses your last revision." {date} is a date written out.
		return text + " " + _("It expires on {date}.").format(date=date)
	count = int((soonest or {}).get("credits") or 0)
	# Translators: Said after "This uses 1 of your 3 revisions." {n} is how many of the person's revisions
	# expire soonest, and {date} when, as a date written out.
	more = ngettext("{n} of them expires on {date}.", "{n} of them expire on {date}.", count)
	return text + " " + more.format(n=count, date=date)


def planNotice() -> str:
	"""What the website says where the revision form would be, to an organization without a plan."""
	# Translators: Said in the revision window to someone whose organization has no plan, as SceneTell's
	# website says it. A button that opens the plans follows.
	return _("Revisions require a plan. Every plan includes revisions every month.")


def tooOldToRevise() -> str:
	# Translators: Said in the revision window of a job whose descriptions are all too old to revise, as
	# SceneTell's website says it. A button that writes to support follows.
	return _(
		"This video was described before a recent change to how we make descriptions, so it can no longer "
		"be revised here. If you need it revised, email support@scenetell.ai and we will help."
	)


def revisionDirections(left: int, withoutPlan: bool = False, several: bool = False) -> str:
	"""The website's "How to use this tool", for the revision window: what a revision does, how to write for it, its price, examples.

	`several` is for when the window offers a choice of run, and adds the website's help
	for that choice. One sentence differs from the website's: where the files and the
	report are found, which is in this add-on's windows.
	"""
	if withoutPlan:
		# Translators: The start of the directions for a revision, for someone without a plan, as on
		# SceneTell's website.
		what = _(
			"With a plan, you can revise the description of your video. Tell us which run and what you "
			"want changed, and we will do it."
		)
	else:
		# Translators: The start of the directions for a revision, as on SceneTell's website.
		what = _(
			"Revise the description of your video. Tell us which run and what you want changed, and we "
			"will do it."
		)
	# Translators: Directions for a revision, as on SceneTell's website: how to write for it.
	how = _(
		"Use timestamps like 03:31 to refer to moments in the video, or give general directions. If you "
		'don\'t have exact timestamps, saying "Around when John and Amy fight" or similar will have the '
		"system find it for you. The more specific you are the better. Keep in mind this is AI, so there "
		"isn't a specific limitation or syntax on what you can ask for, but the clearer you are the "
		"better. The only special thing to know is that the system has special handling to make sure the "
		"AI handles timestamps well, so always enter them as mm:ss or hh:mm:ss."
	)
	paragraphs = [f"{what} {how}"]
	if several:
		# Translators: Directions for a revision, as on SceneTell's website: about the list that chooses
		# the run to revise.
		which = _(
			"Your newest run is already chosen, so each revision builds on the last one. To start again "
			"from an earlier version, such as the initial draft, choose that run."
		)
		paragraphs.append(which)
	# Translators: Directions for a revision: what comes of it, and where to find that in the add-on.
	# "Jobs and downloads" is the window with the jobs, Files a list in it and Details a button in it.
	after = _(
		"When the revision is done, its files are in the Files list of Jobs and downloads, and a "
		"report of what we changed is in the job's Details."
	)
	paragraphs.append(after)
	if withoutPlan:
		# Translators: Directions for a revision, for someone without a plan, as on SceneTell's website.
		price = _(
			"With a plan, you get revisions every month. A revision uses one of them, whatever the length "
			"of the video, and costs 200 credits when you have none left."
		)
	elif left <= 0:
		# Translators: Directions for a revision, as on SceneTell's website: its price.
		price = _(
			"You have no revisions left, so a revision costs 200 credits, whatever the length of the video."
		)
	else:
		# Translators: Directions for a revision, as on SceneTell's website: its price. {n} is how many
		# revisions the person has.
		price = ngettext(
			"You have {n} revision. A revision uses one, whatever the length of the video. When you have "
			"none left, a revision costs 200 credits.",
			"You have {n} revisions. A revision uses one, whatever the length of the video. When you have "
			"none left, a revision costs 200 credits.",
			left,
		).format(n=left)
	paragraphs.append(price)
	examples = [
		# Translators: Introduces examples of directions for a revision, as on SceneTell's website.
		_("Some examples of good directions:"),
		# Translators: An example of a direction for a revision, as on SceneTell's website.
		_("At 03:31, name the woman getting out of the car. She is Amy, John's sister."),
		# Translators: An example of a direction for a revision, as on SceneTell's website.
		_("Around when John and Amy argue in the kitchen, describe less. The dialogue carries the scene."),
		# Translators: An example of a direction for a revision, as on SceneTell's website.
		_('Throughout the video, call the dog Biscuit instead of "the dog".'),
		# Translators: An example of a direction for a revision, as on SceneTell's website.
		_("The description at 12:08 talks over an important line. Move it earlier or cut it."),
		# Translators: An example of a direction for a revision, as on SceneTell's website.
		_("When they walk into the diner at 41:02, read out what the sign above the door says."),
	]
	return "\n\n".join([*paragraphs, "\n".join(examples)])
