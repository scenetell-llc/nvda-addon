"""Speaking, sounds, and errors in words.

Everything here may be called from any thread. Speech and sound are queued to NVDA's
main thread, because NVDA's speech is not thread safe.
"""

from __future__ import annotations

import datetime
import inspect
import os
import sys
from typing import Any

import addonHandler
import nvwave
import queueHandler
import speech
import ui
from logHandler import getCodePath, log

from .core import describing, sqlite, support, transport
from .core.client import Outdated, SignedOut

addonHandler.initTranslation()

_SOUNDS = os.path.join(os.path.dirname(__file__), "sounds")

# The last few failures, for Copy support info.
problems = support.Problems()


def problem(message: str, exc_info: BaseException | bool = True, level: int = log.DEBUGWARNING) -> None:
	"""Log a failure, and keep it for support info. In an except block it takes the exception from there.

	Background failures go here and are never spoken. NVDA's default log level leaves out
	debug warnings, so support info keeps its own record of them.
	"""
	error = exc_info if isinstance(exc_info, BaseException) else (sys.exc_info()[1] if exc_info else None)
	problems.note(message, error)
	frame = inspect.currentframe()
	caller = frame.f_back if frame else None
	# NVDA's Logger takes codepath, through logging's own log(), so the entry names the caller, not this.
	nvdaLog: Any = log
	nvdaLog.log(level, message, exc_info=error or False, codepath=getCodePath(caller) if caller else None)


def speak(text: str, interrupt: bool = False) -> None:
	"""Have NVDA say something. With `interrupt` it stops what it is saying first."""
	if interrupt:
		queueHandler.queueFunction(queueHandler.eventQueue, speech.cancelSpeech)
	queueHandler.queueFunction(queueHandler.eventQueue, ui.message, text)


def play(name: str) -> None:
	path = os.path.join(_SOUNDS, f"{name}.wav")
	queueHandler.queueFunction(queueHandler.eventQueue, nvwave.playWaveFile, path, True)


def updateText() -> str:
	"""What is said when SceneTell refuses this version of the add-on and asks for a newer one."""
	# Translators: Spoken when a SceneTell command is refused because this version of the add-on is too old
	# for SceneTell to work with. Add-on Store is NVDA's own name for it, in its Tools menu.
	return _(
		"This version of the SceneTell add-on is out of date and can't be used. "
		"Update it in the Add-on Store, in NVDA's Tools menu."
	)


def errorText(error: BaseException, *, serverWords: bool = False) -> str:
	"""What to tell the user about a failure, in a sentence.

	`serverWords` is for calls whose every refusal SceneTell writes as a sentence for the
	person, as those about images do. Then a refusal with a code is spoken in SceneTell's
	own words, which say more than the add-on's general ones: when to try again, and
	that nothing was charged.
	"""
	if isinstance(error, SignedOut):
		# Translators: Spoken when the user's SceneTell sign-in is missing or was revoked.
		return _("You're not signed in to SceneTell. Press NVDA+Alt+A and choose Sign in.")
	if isinstance(error, Outdated):
		return updateText()
	if isinstance(error, transport.Cancelled):
		# Translators: Spoken when the user cancelled an upload or download.
		return _("Cancelled.")
	if isinstance(error, sqlite.Unavailable):
		# Translators: Spoken when the image history is asked for on a PC whose Windows has no database for it.
		return _("Image history isn't available on this computer.")
	if isinstance(error, describing.ImageGone):
		# Translators: Spoken when a question about an old image can't be asked. SceneTell has let the image
		# go, and its file is gone or changed, or it never had one, as a picture of the screen hasn't.
		return _(
			"SceneTell no longer has this image and can't find it on this computer any more, "
			"so describe it again to ask about it."
		)
	if isinstance(error, transport.TransportError) and error.certificate:
		# Translators: Spoken when SceneTell's security certificate cannot be checked, usually on a work network.
		return _(
			"SceneTell's security certificate couldn't be checked. "
			"On a work network, ask your IT team to allow app.scenetell.ai.",
		)
	if isinstance(error, transport.TransportError):
		# Translators: Spoken when SceneTell's servers cannot be reached.
		return _("SceneTell can't be reached. Check your internet connection and try again.")
	if isinstance(error, transport.HttpError):
		code = error.code
		if code == "account_locked" or error.status == 423:
			# Translators: Spoken when SceneTell refuses something because the user's organization is locked.
			# Only SceneTell's support can unlock it. The sentence is the website's.
			return _(
				"This organization's billing is locked while a payment problem is looked into, "
				"so this is not available. Contact support."
			)
		if code == "organization_not_found":
			# Translators: Spoken when the user is no longer in the organization the add-on was using.
			return _(
				"You're no longer in that SceneTell organization. Try again to use the one you're in now."
			)
		if code == "images_unavailable" or (serverWords and error.status == 404 and not code):
			# The second: the address isn't there at all, which is said the same way.
			# Translators: Spoken while SceneTell does not offer image descriptions yet.
			return _("Image descriptions are coming to SceneTell soon.")
		if serverWords and code and error.detail:
			# Translators: Spoken when SceneTell refuses an image or a question about one.
			# {detail} is SceneTell's own sentence, such as when to try again.
			return _("SceneTell said: {detail}").format(detail=error.detail)
		if code == "plan_required":
			# Translators: Spoken when a choice needs a paid SceneTell plan.
			return _("That choice needs a SceneTell plan.")
		if code == "price_changed":
			# Translators: Spoken when SceneTell's price changed between showing it and starting.
			return _(
				"The price changed in the meantime, so nothing was charged. Try again to see the new price."
			)
		if code == "insufficient_credits" or error.status == 402:
			# Translators: Spoken when the balance does not cover the price and credits cannot be bought.
			return _("Your SceneTell balance doesn't cover that.")
		if code == "role_required":
			# Translators: Spoken when only an organization's owners and admins may do something.
			return _("Only your organization's owners and admins can do that.")
		if code == "not_waiting":
			# Translators: Spoken when a job is no longer waiting for credits.
			return _("That job isn't waiting for credits any more.")
		if code == "parent_not_revisable":
			# Translators: Spoken when a description is too old to revise.
			return _("That description is from before SceneTell could revise them.")
		if code == "run_in_progress":
			# Translators: Spoken when the job is already being described.
			return _("SceneTell is already working on that job.")
		if error.status == 413:
			# Translators: Spoken when a file is larger than SceneTell accepts.
			return _("That file is too large for SceneTell.")
		if error.status == 429:
			# Translators: Spoken when SceneTell asks the add-on to slow down.
			return _("SceneTell is busy. Try again in a minute.")
		if error.status >= 500:
			# Translators: Spoken when SceneTell's servers fail.
			return _("SceneTell had a problem on its side. Try again shortly.")
		if error.detail:
			# Translators: Spoken for any other error from SceneTell. {detail} is SceneTell's own explanation.
			return _("SceneTell said: {detail}").format(detail=error.detail)
	problem("SceneTell: unexpected error", error, log.ERROR)
	# Translators: Spoken when something unexpected goes wrong. The details are in NVDA's log.
	return _("Something went wrong in the SceneTell add-on. NVDA's log has the details.")


def noteError(error: BaseException, *, serverWords: bool = False) -> str:
	"""What went wrong in words, kept for the support info. `serverWords` as for `errorText`."""
	text = errorText(error, serverWords=serverWords)
	problems.note(f"Said: {text}", error)
	return text


def reportError(error: BaseException, *, serverWords: bool = False) -> None:
	"""Say what went wrong. `serverWords` as for `errorText`."""
	speak(noteError(error, serverWords=serverWords))


def couponErrorText(error: BaseException) -> str:
	"""What to tell the user about a coupon that was not redeemed, in a sentence.

	SceneTell's refusals of a coupon have the sentences of its website's Billing page,
	which say more than the general ones: a locked organization hears that it is coupons
	that wait for support. Whatever else goes wrong is told as `errorText` tells it.
	"""
	# A failure on SceneTell's side, or an organization the person has left, is not about the coupon.
	if (
		isinstance(error, transport.HttpError)
		and error.status < 500
		and error.code != "organization_not_found"
	):
		if error.status == 429:
			# Translators: Spoken when SceneTell refuses a coupon because too many codes were tried in a short time.
			return _("Too many tries. Wait a while before trying another code.")
		if error.code == "coupon_unavailable":
			# Translators: Spoken when a coupon's code is unknown, expired, revoked or used up.
			# SceneTell does not say which.
			return _(
				"That code can't be redeemed. Check it and try again; a coupon can also expire or be used up."
			)
		if error.code == "coupon_already_redeemed":
			# Translators: Spoken when the user's organization has redeemed this coupon before.
			return _("This coupon has already been redeemed on this account.")
		if error.code == "account_locked" or error.status == 423:
			# Translators: Spoken when a coupon is refused because the user's organization is locked.
			return _("This organization is locked. Coupons can't be redeemed until support unlocks it.")
		# Translators: Spoken when SceneTell refuses a coupon for any other reason.
		return _("That coupon was refused.")
	return errorText(error)


def reportCouponError(error: BaseException) -> None:
	"""Say why a coupon was not redeemed, and keep it for the support info."""
	text = couponErrorText(error)
	problems.note(f"Said: {text}", error)
	speak(text)


def duration(seconds: float | None) -> str:
	"""A video's length in words, such as "4 minutes 12 seconds"."""
	if not seconds:
		# Translators: Said when a video's length could not be read.
		return _("length unknown")
	total = round(seconds)
	hours, rest = divmod(total, 3600)
	minutes, secs = divmod(rest, 60)
	parts: list[str] = []
	if hours:
		# Translators: A number of hours in a video's length.
		parts.append(ngettext("{n} hour", "{n} hours", hours).format(n=hours))
	if minutes:
		# Translators: A number of minutes in a video's length.
		parts.append(ngettext("{n} minute", "{n} minutes", minutes).format(n=minutes))
	if secs or not parts:
		# Translators: A number of seconds in a video's length.
		parts.append(ngettext("{n} second", "{n} seconds", secs).format(n=secs))
	return " ".join(parts)


def size(nbytes: int) -> str:
	"""A file's size in words NVDA reads well, such as "220 MB"."""
	value = float(nbytes)
	for unit in ("bytes", "KB", "MB", "GB"):
		if value < 1024 or unit == "GB":
			return f"{value:.0f} {unit}" if unit in ("bytes", "KB") or value >= 10 else f"{value:.1f} {unit}"
		value /= 1024
	return f"{nbytes} bytes"


def credits(n: int) -> str:
	# Translators: A number of SceneTell credits.
	return ngettext("{n:,} credit", "{n:,} credits", n).format(n=n)


def _moment(iso: str, utc: bool) -> datetime.datetime | None:
	"""A time SceneTell gives, in this computer's time zone or in UTC, or None if it can't be read."""
	try:
		return datetime.datetime.fromisoformat(iso).astimezone(datetime.timezone.utc if utc else None)
	except ValueError:
		return None


def _longDate(moment: datetime.datetime) -> str:
	"""A day written out, as Windows writes a long date for this person, and as NVDA says today's."""
	import winKernel

	return winKernel.GetDateFormatEx(
		winKernel.LOCALE_NAME_USER_DEFAULT, winKernel.DATE_LONGDATE, moment, None
	)


def date(iso: str, *, utc: bool = False) -> str:
	"""A day SceneTell gives, written out to be heard in a sentence, or "" if it can't be read.

	It is the day in this computer's time zone. `utc` is for a day that SceneTell counts
	in UTC, as the website shows it, such as the last day of a plan that SceneTell provides.
	"""
	moment = _moment(iso, utc)
	return _longDate(moment) if moment is not None else ""


def dateTime(iso: str) -> str:
	"""A time SceneTell gives, as the day and the time of day in this computer's time zone, or "" if it can't be read."""
	import winKernel

	moment = _moment(iso, False)
	if moment is None:
		return ""
	clock = winKernel.GetTimeFormatEx(
		winKernel.LOCALE_NAME_USER_DEFAULT, winKernel.TIME_NOSECONDS, moment, None
	)
	# Translators: A day and a time of day, as Windows writes each of them, such as
	# "Saturday, December 12, 2026, 3:04 PM".
	return _("{date}, {time}").format(date=_longDate(moment), time=clock)
