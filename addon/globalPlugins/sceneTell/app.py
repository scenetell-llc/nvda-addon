"""The add-on's moving parts, and what each command does.

The rule that keeps NVDA fast: NVDA's main thread only reads what NVDA already knows
and opens windows. Anything that waits on Explorer, the disk or the network runs on a
background thread, and comes back to the main thread with `wx.CallAfter` to show a
window, or through `feedback` to speak.

One `App` lives from NVDA's start to its exit. It is made when first needed.
"""

from __future__ import annotations

import contextlib
import errno
import logging
import os
import tempfile
import threading
import time
import uuid
import webbrowser
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import replace
from functools import partial
from typing import Any, TypeVar

import addonHandler
import nvwave
import wx
from logHandler import log

from . import clipboard, explorer, features, feedback, screen, settings
from .core import describing, jobstate, media, oauth, picture, sqlite, submit, support, transport
from .core.client import Client, CredentialStore, Outdated, SignedOut
from .core.describing import Batch, ImageChat, Press
from .core import history as histories
from .core.history import Entry, History, savedPath
from .core.jobstate import AWAITING_CREDITS, FAILED, MEDIA_FAILED, READY, Change
from .watcher import Watcher

addonHandler.initTranslation()

T = TypeVar("T")

# Said while preparing takes longer than this, so a slow network is not silence.
SLOW_NOTICE_S = 1.5
# What a job is told to do when a finished description is to be revised.
REVISION_PIPELINE = jobstate.REVISION_PIPELINE
# Added to NVDA's double-press time, for the moment between NVDA timing a key and this
# add-on starting its own timer.
PRESS_MARGIN_MS = 50
# While a window opens on images, the app looks this often whether NVDA has come to it, and for no longer
# than this, because Windows can keep a window from coming to the front.
OPENED_EVERY_MS = 50
OPENS_WITHIN_S = 1


def _isTheImages(error: BaseException) -> bool:
	"""Whether SceneTell refused an image for its own file, so the next may still be described."""
	return isinstance(error, transport.HttpError) and error.code in ("unreadable_image", "image_too_large")


def _isAboutOne(error: BaseException) -> bool:
	"""Whether the sentence for a failure is about one image, so that among several it needs the name."""
	return _isTheImages(error) or getattr(error, "code", "") == "image_unavailable"


def _notDescribed() -> str:
	# Translators: Shown in place of an image's description when the image was never sent to SceneTell,
	# because describing stopped at another image that was asked for with it.
	return _("Not described.")


class CaptureError(Exception):
	"""The screen could not be captured. The message says why, in a sentence to speak."""


def _screenCurtainOn() -> bool:
	try:
		from screenCurtain import screenCurtain

		return screenCurtain is not None and bool(screenCurtain.enabled)
	except ImportError:
		return False


def captureJpeg(left: int, top: int, width: int, height: int) -> bytes:
	"""A JPEG of part of the screen. Background thread.

	With Screen Curtain on, an ordinary capture is black. Then the picture comes from
	Windows Graphics Capture, as NVDA's own OCR takes it, where Windows supports it.
	"""
	if width < 2 or height < 2:
		# Translators: Spoken when the object to describe has no size on the screen.
		raise CaptureError(_("That isn't visible on the screen."))
	if _screenCurtainOn():
		pixels, w, h = _captureBehindCurtain(left, top, width, height)
	else:
		try:
			pixels, w, h = screen.captureRect(left, top, width, height)
		except ValueError:
			raise CaptureError(_("That isn't visible on the screen.")) from None
		except OSError:
			raise _captureFailed() from None
	if screen.isBlack(pixels):
		# Translators: Spoken when the picture of the screen came out black.
		raise CaptureError(_("The picture of the screen came out black, so there's nothing to describe."))
	try:
		return picture.jpegOfPixels(pixels, w, h, picture.FULL_MEGAPIXELS)
	except picture.NoCopy:
		raise _captureFailed() from None


def _captureFailed() -> CaptureError:
	feedback.problem("SceneTell: screen capture failed")
	# Translators: Spoken when Windows refuses to capture the screen.
	return CaptureError(_("Windows wouldn't let SceneTell capture the screen."))


def _graphicsCapture() -> Any:
	"""NVDA's Windows Graphics Capture, when this NVDA has it and Windows supports it.

	It is a private module of NVDA's, so any failure to use it means it is not there.
	"""
	try:
		from contentRecog import _wgcCapture  # pyright: ignore[reportPrivateUsage]

		return _wgcCapture if _wgcCapture.isSupported() else None
	except Exception:
		feedback.problem("SceneTell: Windows Graphics Capture is not available")
		return None


def _captureBehindCurtain(left: int, top: int, width: int, height: int) -> tuple[bytes, int, int]:
	# Translators: Spoken when the screen can't be captured while Screen Curtain is on.
	unavailable = _(
		"Describing the screen doesn't work with Screen Curtain on, on this computer. "
		"Turn Screen Curtain off with NVDA+Control+Escape and try again.",
	)
	import comtypes

	# NVDA makes this call from a thread in COM's multithreaded apartment, so this one joins it too.
	try:
		comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
		joined = True
	except OSError:
		joined = False
	try:
		wgc = _graphicsCapture()
		if wgc is None:
			raise CaptureError(unavailable)
		from contentRecog import RecogImageInfo

		scale = min(1.0, picture.SCREEN_MAX_SIDE / max(width, height))
		info = RecogImageInfo(left, top, width, height, scale)
		try:
			buffer = wgc.captureImage(info)
		except Exception:
			feedback.problem("SceneTell: Windows Graphics Capture failed")
			raise CaptureError(unavailable) from None
		return bytes(buffer), info.recogWidth, info.recogHeight
	finally:
		if joined:
			comtypes.CoUninitialize()


def background(
	fn: Callable[..., Any], *args: Any, name: str = "SceneTell task", notice: str = ""
) -> threading.Thread:
	"""Run `fn` on a daemon thread, which is returned, and say what went wrong if it fails.

	`notice` is a short sentence to say if it takes more than a moment.
	"""

	def run() -> None:
		try:
			with _slowNotice(notice):
				fn(*args)
		except Exception as e:
			feedback.reportError(e)

	thread = threading.Thread(target=run, name=name, daemon=True)
	thread.start()
	return thread


@contextmanager
def _slowNotice(text: str) -> Iterator[None]:
	"""Say `text`, if any, when what runs inside takes more than a moment."""
	notice = threading.Timer(SLOW_NOTICE_S, feedback.speak, (text,))
	if text:
		notice.start()
	try:
		yield
	finally:
		notice.cancel()


class Upload:
	"""One video on its way up, as the jobs window lists it."""

	def __init__(self, video: submit.Video) -> None:
		self.video = video
		self.sent = 0
		self.cancel = threading.Event()
		self._quarter = 0

	@property
	def percent(self) -> int:
		return int(100 * self.sent / self.video.size) if self.video.size else 100

	def progressed(self, sent: int, total: int) -> int | None:
		"""Record progress. Returns a percentage when a new quarter is reached."""
		self.sent = sent
		quarter = 4 * sent // total if total else 4
		if quarter > self._quarter and quarter < 4:
			self._quarter = quarter
			return quarter * 25
		return None


class _Sample:
	"""A voice's sample, from the press on Play sample until it is over."""

	def __init__(self) -> None:
		# NVDA's sound player has been, or is about to be, asked for it.
		self.playing = False
		# It has played to its end, was stopped, or could not be played.
		self.over = threading.Event()


class App:
	def __init__(self) -> None:
		self._client: Client | None = None
		self._clientLock = threading.Lock()
		self.signedIn: bool | None = None
		self.uploads: list[Upload] = []
		# The signed-in account's images described before: as saved on this PC, and for when the
		# person has saving off, with this session's images in memory. See `_histories`.
		self._accountHistories: tuple[History, History] | None = None
		self._historyLock = threading.Lock()
		# Whether this copy of NVDA has looked for histories that came along with a copied configuration.
		self._tookIn = False
		self._takeInLock = threading.Lock()
		# The description windows, one for each press. `_showChanges` drops the closed ones.
		self.imageDescriptionDialogs: list[Any] = []
		self.imageQuestionDialog: Any = None
		self.imageHistoryDialog: Any = None
		self._presses = describing.Presses()
		# The presses whose images are being described. The lock is for this list.
		self._underway: list[Batch] = []
		self._imageLock = threading.Lock()
		# An image holds one of these from when it is sent until its description is in.
		self._turns = threading.Semaphore(describing.AT_ONCE)
		# The SHA-256 of each image that Describe again is making a new description of.
		self._anew: set[str] = set()
		self._lowBalanceMentioned = False
		# The files being downloaded now, by job: each file's key. The lock is for this.
		self._downloading: dict[str, set[str]] = {}
		self._downloadLock = threading.Lock()
		self.watcher = Watcher(self.client, self._onChanges)
		self.jobsDialog: Any = None
		self.signInDialog: Any = None
		self.onSignInChanged: list[Callable[[bool], None]] = []

	def start(self) -> None:
		import versionInfo

		addon = addonHandler.getCodeAddon()
		version = addon.version if addon else "dev"
		transport.setUserAgent(f"SceneTell-NVDA/{version} (NVDA {versionInfo.version})")
		self.watcher.start()
		background(self._learnSignedIn)
		# Soon, so that a history that came with a copied configuration doesn't stay in that folder.
		background(self._takeIn, name="SceneTell image history")

	def terminate(self) -> None:
		self.watcher.stop()
		for upload in self.uploads:
			upload.cancel.set()
		transport.closeConnections()
		for history in self._accountHistories or ():
			background(history.close, name="SceneTell image history")
		for dialog in (self.jobsDialog, self.signInDialog):
			if dialog:
				try:
					dialog.Destroy()
				except RuntimeError:
					pass
		self._closeImages()

	def client(self) -> Client:
		"""The client for the server in settings, made anew when that changes."""
		with self._clientLock:
			url = settings.server()
			if self._client is None or self._client.baseUrl != url:
				host = url.split("://", 1)[-1]
				self._client = Client(url, CredentialStore(host))
			return self._client

	def settingsChanged(self, serverChanged: bool) -> None:
		if serverChanged:
			self.signedIn = None
			background(self._signInToNewServer)
		self.watcher.wake()

	def _signInToNewServer(self) -> None:
		"""Sign-ins are kept per server, so a new server may need one. Background thread."""
		signedIn = self.client().signedIn()
		self._setSignedIn(signedIn)
		if not signedIn:
			wx.CallAfter(self.signIn)

	# ------------------------------------------------------------------ sign-in

	def _learnSignedIn(self) -> None:
		self._setSignedIn(self.client().signedIn())

	def _setSignedIn(self, value: bool) -> None:
		if value != self.signedIn:
			self._lowBalanceMentioned = False
		self.signedIn = value
		for listener in list(self.onSignInChanged):
			wx.CallAfter(listener, value)

	def signIn(
		self, onDone: Callable[[bool], None] | None = None, then: Callable[[], Any] | None = None
	) -> None:
		"""Show the sign-in window. `then` runs on a background thread once signed in."""
		from .ui import signIn

		if self.signInDialog:
			self.signInDialog.Raise()
			return
		baseUrl = settings.server()

		def start() -> None:
			code = oauth.startDeviceFlow(baseUrl)
			wx.CallAfter(signIn.show, self, code, onDone, then)

		# Translators: Spoken when signing in takes more than a moment to start.
		background(start, notice=_("Getting a sign-in code..."))

	def signedInWith(self, tokens: oauth.Tokens) -> None:
		"""The sign-in window's poll succeeded. Background thread."""
		self.client().setTokens(tokens)
		self._setSignedIn(True)
		# Translators: Spoken once the user has signed in to SceneTell.
		feedback.speak(_("Signed in to SceneTell."))
		self.watcher.wake()
		# If this is another account than before, its history takes over before any window opens on it.
		self._keep(lambda history: None)

	def signOut(self, onDone: Callable[[bool], None] | None = None) -> None:
		"""Ask, then sign out, and delete the account's image history too if the person chooses that.

		Only for a person who asks to sign out. A sign-in that SceneTell ended, or another
		server in settings, asks nothing and leaves the history alone. A history that is kept
		is there again when the same account signs in.
		"""
		from gui.message import MessageDialog, ReturnCode

		def run() -> None:
			histories: tuple[History, ...] = ()
			count: int | None = 0
			try:
				histories = self._histories()
				count = self._historyCount()
			except (sqlite.Unavailable, SignedOut, Outdated, transport.TransportError, transport.HttpError):
				pass  # There is no history here, or no telling whose it would be.
			# Translators: Asks before signing out of SceneTell.
			question = _("Sign out of SceneTell on this computer? Jobs in progress keep going on SceneTell.")
			# Translators: The title of the sign-out question.
			title = _("Sign out of SceneTell")
			if count == 0:
				# Translators: The button that confirms signing out.
				answer = MessageDialog.confirm(question, title, okLabel=_("Sign &out"))
			else:
				if count is None:
					# Translators: Added to the sign-out question when the image history can't be counted.
					history = _(
						"You also have an image history on this computer. Deleting it can't be undone."
					)
				else:
					# Translators: Added to the sign-out question. {n} is how many image descriptions are saved.
					history = ngettext(
						"Your image history on this computer has {n} image description. "
						"Deleting it can't be undone.",
						"Your image history on this computer has {n} image descriptions. "
						"Deleting them can't be undone.",
						count,
					).format(n=count)
				# The first button has the focus, so Enter never deletes anything.
				answer = MessageDialog.ask(
					f"{question} {history}",
					title,
					# Translators: The button that signs out of SceneTell and leaves the image history as it is.
					yesLabel=_("Sign out, &keep history"),
					# Translators: The button that signs out of SceneTell and deletes the whole image history.
					noLabel=_("Sign out and &delete history"),
				)
			# Not a test for Cancel, because closing the window with Alt+F4 gives 0.
			if answer not in (ReturnCode.OK, ReturnCode.YES, ReturnCode.NO):
				return
			try:
				self.client().signOut()
			except (transport.TransportError, transport.HttpError):
				feedback.problem(
					"SceneTell: signed out here, but the server could not be told", level=log.WARNING
				)
			self._setSignedIn(False)
			wx.CallAfter(self._closeImages)
			# Translators: Spoken once the user has signed out of SceneTell.
			feedback.speak(_("Signed out of SceneTell."))
			if onDone is not None:
				wx.CallAfter(onDone, False)
			if answer == ReturnCode.NO:
				self._deleteHistory(histories)

		background(run)

	def toggleAccount(self) -> None:
		"""Sign out if signed in, otherwise sign in, asking the store rather than guessing."""

		def run() -> None:
			signedIn = self.client().signedIn()
			self._setSignedIn(signedIn)
			wx.CallAfter(self.signOut if signedIn else self.signIn)

		background(run)

	def requireSignIn(self, then: Callable[[], None], notice: str = "") -> None:
		"""Run `then` now if signed in, or after signing in. Background thread. `notice` as for `background`."""
		if self.client().signedIn():
			with _slowNotice(notice):
				then()
		else:
			wx.CallAfter(self.signIn, None, lambda: background(then, notice=notice))

	# ------------------------------------------------------------------ choosing files

	def _pick(self, wildcard: str, title: str, multiple: bool, then: Callable[[list[str]], None]) -> None:
		"""A standard Open dialog, for when nothing to act on is selected in File Explorer. Main thread."""
		paths = self._ask(wildcard, title, multiple)
		if paths:
			background(then, paths)

	def _ask(self, wildcard: str, title: str, multiple: bool, parent: wx.Window | None = None) -> list[str]:
		"""Show a standard Open dialog, and give the files chosen in it, or none. Main thread.

		`parent` is the window that asks, which the dialog goes back to. Without one, NVDA's
		own window is told that a window is coming.
		"""
		from .ui import mainFrame

		frame = mainFrame()
		style = wx.FD_OPEN | wx.FD_FILE_MUST_EXIST | (wx.FD_MULTIPLE if multiple else 0)
		if parent is None:
			frame.prePopup()
		try:
			with wx.FileDialog(parent or frame, title, wildcard=wildcard, style=style) as dialog:
				return list(dialog.GetPaths()) if dialog.ShowModal() == wx.ID_OK else []
		finally:
			if parent is None:
				frame.postPopup()

	def askForVideos(self, parent: wx.Window | None = None) -> list[str]:
		"""Ask for the videos to describe with a standard Open dialog. Main thread. `parent` as for `_ask`."""
		return self._ask(
			# Translators: The file type filter in the dialog for choosing videos.
			self._wildcard(_("Videos"), media.VIDEO_TYPES),
			# Translators: The title of the dialog for choosing videos to describe.
			_("Choose videos for SceneTell to describe"),
			True,
			parent,
		)

	@staticmethod
	def _wildcard(label: str, types: dict[str, str]) -> str:
		patterns = ";".join(f"*{ext}" for ext in types)
		return f"{label} ({patterns})|{patterns}"

	# ------------------------------------------------------------------ whatever is selected

	def describeSelection(self, where: explorer.Where | None, repeat: int | None = None) -> None:
		"""Do what suits the selected files. Main thread.

		Videos open the window that starts their description. Otherwise an image is
		described, at once. With nothing selected, and away from Explorer, a standard Open
		dialog asks what to describe. `repeat` is NVDA's count of quick presses of the key
		before this one, or None from a menu, where no second press can follow. A second
		press sends nothing: it opens the conversation about the image the first is describing.

		A build without images (`features.IMAGES`) describes videos here and nothing else. A
		second quick press then does nothing, and so nothing waits for one.
		"""
		if repeat:
			if features.IMAGES:
				self._secondPress()
			return
		press = self._newPress() if features.IMAGES and repeat is not None else None
		if where is None or not where.inExplorer:
			self._choose(press)
			return
		focusName = where.focusName
		background(
			lambda: self._route(explorer.selectedPaths(where), focusName, press), name="SceneTell describe"
		)

	def _route(self, paths: list[str], focusName: str, press: Press | None) -> None:
		"""Send videos to the description window, or describe an image. Background thread."""
		if not features.IMAGES:
			# Videos only. Of a file that is no video, this says what Describe video says.
			if paths:
				self._prepare(paths, quick=True)
			else:
				wx.CallAfter(self._choose, press)
			return
		videos = media.videos(paths)
		images = media.images(paths)
		if videos:
			if images:
				feedback.speak(
					# Translators: Spoken when both videos and images are selected. The videos go ahead.
					ngettext(
						"Leaving out {n} image. Describe images one at a time.",
						"Leaving out {n} images. Describe images one at a time.",
						len(images),
					).format(n=len(images)),
				)
			self._prepare(videos, quick=True)
		elif images:
			self._describePaths(images, focusName, press)
		elif paths:
			# Translators: Spoken when the selected file is neither a video nor an image SceneTell knows.
			feedback.speak(_("SceneTell describes videos and images, and that isn't either."))
		else:
			# Nothing is selected. The person is asked what to describe, never told to go and select it.
			wx.CallAfter(self._choose, press)

	# Whether the dialog that asks what to describe is open, or about to open.
	_choosing = False

	def _choose(self, press: Press | None) -> None:
		"""Ask what to describe with a standard Open dialog, since nothing is selected. Main thread.

		After a key press the dialog waits out NVDA's double-press time, as the description
		window does. The dialog takes the focus, and NVDA+Alt+D works only in Explorer, so a
		second press that came after it would be typed into the dialog. There is one such
		dialog at a time: a press while it is open, or about to open, asks nothing more.
		"""
		if self._choosing:
			return
		self._choosing = True
		if press is None or press.settled:
			self._askWhat(press)
			return
		import config

		keyboard: Any = config.conf["keyboard"]
		wx.CallLater(int(keyboard["multiPressTimeout"]) + PRESS_MARGIN_MS, self._askWhat, press)

	def _askWhat(self, press: Press | None) -> None:
		"""Show the dialog, then do with the chosen files what the command does with selected ones. Main thread.

		A second quick press before it opened still counts: an image chosen here then opens
		its conversation. A build without images asks for videos.
		"""
		try:
			if features.IMAGES:
				paths = self._ask(
					# Translators: The file type filter in the dialog for choosing videos or an image.
					self._wildcard(_("Videos and images"), {**media.VIDEO_TYPES, **media.IMAGE_TYPES}),
					# Translators: The title of the dialog for choosing what SceneTell describes.
					_("Choose a video or an image for SceneTell to describe"),
					True,
				)
			else:
				paths = self.askForVideos()
		finally:
			self._choosing = False
		if paths:
			background(self._route, paths, "", press, name="SceneTell describe")

	# ------------------------------------------------------------------ the organization's defaults

	def openJobDefaults(self, parent: wx.Window) -> None:
		"""Open the window with the organization's defaults for new jobs. Main thread.

		For the button in the settings panel. The window opens once SceneTell has said what
		the defaults are, so NVDA reads it whole. It belongs to `parent`, so the focus goes
		back there.
		"""

		def run() -> None:
			prep = submit.organizationDefaults(self.client())
			wx.CallAfter(show, prep)

		def show(prep: submit.Preparation) -> None:
			from .ui import jobDefaults

			# The settings may have been closed while SceneTell answered. A closed window is false, as wx has it.
			if parent:
				jobDefaults.show(parent, self, prep)

		# Translators: Spoken when getting the organization's defaults takes more than a moment.
		background(run, name="SceneTell defaults", notice=_("Getting your organization's defaults..."))

	def changeJobDefaults(self, changes: dict[str, str | None], done: Callable[[str, bool], None]) -> None:
		"""Save changes to the organization's defaults for new jobs. Main thread.

		A None clears a default. `done` hears on the main thread that they are saved, in a
		sentence that nobody has said yet. For changes that were not saved it hears "", and
		why is said here. It also hears whether SceneTell refused them for want of a plan,
		as when the plan ended a minute ago.
		"""

		def run() -> None:
			try:
				# Translators: Spoken when saving the organization's defaults takes more than a moment, as the
				# website's button reads meanwhile.
				with _slowNotice(_("Saving...")):
					self.client().saveJobDefaults(changes)
			except Exception as e:
				noPlan = isinstance(e, transport.HttpError) and e.code == "plan_required"
				if noPlan:
					# Translators: Spoken when the organization's defaults were not saved because one of them
					# takes a plan, as SceneTell's website says it.
					feedback.speak(_("Nothing was saved, because this organization doesn't have a plan."))
				else:
					feedback.reportError(e)
				wx.CallAfter(done, "", noPlan)
				return
			# Translators: Spoken once the organization's defaults are saved, as SceneTell's website says it.
			wx.CallAfter(done, _("Saved."), False)

		background(run, name="SceneTell defaults")

	# ------------------------------------------------------------------ describing videos

	def describeVideos(self, where: explorer.Where | None, quick: bool) -> None:
		"""Describe the videos selected in Explorer the quick way, or open the New job form. Main thread.

		The quick way is for the selected videos. With no video selected, it asks for one with
		the standard Open dialog, as it does away from Explorer. The New job form needs no
		selection: it opens on the selected videos, or with none, and its Browse button
		chooses them.
		"""
		inExplorer = where is not None and where.inExplorer
		if quick and not inExplorer:
			self._pickVideos()
			return

		def fromExplorer() -> None:
			videos = media.videos(explorer.selectedPaths(where)) if where is not None and inExplorer else []
			if videos or not quick:
				self._prepare(videos, quick)
			else:
				wx.CallAfter(self._pickVideos)

		background(fromExplorer, name="SceneTell describe videos")

	def _pickVideos(self) -> None:
		"""Ask for videos, then describe them the quick way. Main thread."""
		paths = self.askForVideos()
		if paths:
			background(self._prepare, paths, True, name="SceneTell describe videos")

	def _prepare(self, paths: list[str], quick: bool) -> None:
		"""Gather what a window needs, then show it. Background thread.

		The quick window is for the videos among `paths`. The New job form opens on them, or
		on none.
		"""
		videoPaths = media.videos(paths)
		if paths and not videoPaths:
			# Translators: Spoken when the selected files are not videos SceneTell can describe.
			feedback.speak(_("That isn't a video SceneTell can describe."))
			return
		# The quick window is about videos. With none, there is only the form to open.
		quick = quick and bool(videoPaths)

		def prepared() -> None:
			prep = submit.prepare(self.client(), self._videos(videoPaths))
			if quick and not prep.videos:
				# Every one was too large. A window that opened now would cut this off.
				self._sayTooLarge(prep)
				return
			from .ui import submitDialogs

			# A video that was left out as too large is named in the window, which NVDA reads as it opens.
			wx.CallAfter(submitDialogs.show, self, prep, quick)

		if videoPaths:
			# Translators: Spoken when getting the price takes more than a moment.
			notice = _("Getting the price...")
		else:
			# Translators: Spoken when opening the New job form takes more than a moment.
			notice = _("Getting your SceneTell settings...")
		self.requireSignIn(prepared, notice)

	@staticmethod
	def _videos(paths: list[str]) -> list[submit.Video]:
		"""The videos at `paths`, each with its size and the length Windows gives for it. Background thread."""
		lengths = explorer.durations(paths) if paths else {}
		return [submit.Video(p, os.path.getsize(p), lengths.get(p)) for p in paths]

	@staticmethod
	def _sayTooLarge(prep: submit.Preparation) -> None:
		from .ui import submitDialogs

		feedback.speak(submitDialogs.tooLargeSentence(prep))

	def videosChosen(
		self,
		prep: submit.Preparation,
		paths: list[str],
		then: Callable[[submit.Preparation | None], None],
	) -> None:
		"""Find out what the New job form shows of the videos chosen in it. Main thread.

		`then` is called on the main thread with `prep` for those videos, or with None if they
		can't be used, which is then said. Nothing is said of a wait: the form shows that it
		waits, and NVDA reads the form as it comes back from the file dialog.
		"""

		def run() -> None:
			chosen: submit.Preparation | None = None
			try:
				videoPaths = media.videos(paths)
				if videoPaths:
					chosen = submit.choose(self.client(), prep, self._videos(videoPaths))
				else:
					# Translators: Spoken when the selected files are not videos SceneTell can describe.
					feedback.speak(_("That isn't a video SceneTell can describe."))
			finally:
				wx.CallAfter(then, chosen)

		background(run, name="SceneTell videos")

	# The voice sample that was asked for last, until it is over.
	_sample: _Sample | None = None
	# The longest that stopping a sample may take.
	SAMPLE_STOP_S = 0.25

	def playSample(self, voiceId: str, ended: Callable[[], None]) -> None:
		"""Play a short passage in a voice, as Play sample does on SceneTell's website. Main thread.

		`ended` is called on the main thread once it has played to its end, was stopped by
		another sound, or could not be played, which is then said. It is not called for a
		sample that `stopSample` stopped.
		"""
		self.stopSample()
		mine = self._sample = _Sample()

		def run() -> None:
			path = ""
			try:
				handle, path = tempfile.mkstemp(prefix="SceneTell sample ", suffix=".wav")
				os.close(handle)
				self.client().voiceSample(voiceId, path)
				# Said before looking, so that a stop which comes now either is seen here or waits for the sound.
				mine.playing = True
				if self._sample is mine:
					# This plays to the end on this thread, through NVDA's own sound player.
					nvwave.playWaveFile(path, asynchronous=False)
			except Exception as e:
				feedback.problem("SceneTell: could not play a voice's sample", e)
				if self._sample is mine:
					# Translators: Spoken when a voice's sample can't be played, as SceneTell's website says it.
					feedback.speak(_("The sample couldn't be played."))
			finally:
				mine.over.set()
				if self._sample is mine:
					self._sample = None
					wx.CallAfter(ended)
				try:
					if path:
						os.remove(path)
				except OSError:
					pass

		background(run, name="SceneTell sample")

	def stopSample(self) -> None:
		"""Stop the voice sample that is playing, if one is. Main thread."""
		sample, self._sample = self._sample, None
		if sample is None or not sample.playing:
			# None was asked for, or it is still on its way here and will not be played.
			return
		# NVDA has one player for sounds, and while the sample plays, it is the sample's. NVDA itself
		# stops a sound by asking until the thread that plays it has let go of the player, because one
		# request can come just before the sound starts. This does the same, and never for long.
		until = time.monotonic() + self.SAMPLE_STOP_S
		while not sample.over.is_set() and time.monotonic() < until:
			player = nvwave.fileWavePlayer
			if player is not None:
				player.stop()
			else:
				sample.over.wait(0.001)

	def startUploads(self, prep: submit.Preparation, choices: submit.Choices) -> None:
		"""Upload the videos one after another. Called by the confirmation, on the main thread."""
		uploads = [Upload(v) for v in prep.videos]
		self.uploads.extend(uploads)
		self._jobsDialogChanged()

		def run() -> None:
			for upload, quote in zip(uploads, prep.quotes):
				try:
					self._uploadOne(upload, quote, choices, len(uploads) > 1, prep.rate, prep.billing)
				except Exception as e:
					if not isinstance(e, transport.Cancelled) and settings.conf()["uploadSounds"]:
						feedback.play("failed")
					feedback.reportError(e)
				finally:
					self.uploads.remove(upload)
					self._jobsDialogChanged(reload=True)

		background(run, name="SceneTell upload")

	def _uploadOne(
		self,
		upload: Upload,
		quote: submit.Quote,
		choices: submit.Choices,
		several: bool,
		rate: submit.Rate | None = None,
		billing: bool = True,
	) -> None:
		"""Upload one video and say what happens to it next. `billing` is whether credits can be bought."""
		name = upload.video.name
		# Translators: Spoken when an upload starts. {name} is the video's file name.
		feedback.speak(_("Uploading {name} to SceneTell.").format(name=name))
		announceProgress = bool(settings.conf()["uploadProgress"])

		def onProgress(sent: int, total: int) -> None:
			percent = upload.progressed(sent, total)
			if percent is not None:
				if announceProgress:
					# Translators: Upload progress. {name} is the video, {percent} a number.
					feedback.speak(
						_("{name}: {percent} percent uploaded.").format(name=name, percent=percent)
					)
				self._jobsDialogChanged()

		jobChoices = submit.Choices(choices.params, choices.dispatch, "" if several else choices.name)
		submit.upload(
			self.client(),
			upload.video,
			quote,
			jobChoices,
			rate=rate,
			onProgress=onProgress,
			cancel=upload.cancel,
		)
		self.watcher.expectActivity()
		if settings.conf()["uploadSounds"]:
			feedback.play("uploaded")
		# The description starts by itself only at a price the person was shown.
		starts = choices.dispatch and submit.consents(upload.video, quote, rate)
		if starts and quote.covered is False and billing:
			# Translators: Spoken when an upload finishes and the balance does not cover the description.
			message = _("{name} is uploaded. Its description starts once you have enough credits.")
		elif starts and quote.covered is False:
			# When SceneTell says credits can't be bought, nothing starts that the balance does not cover.
			starts = False
			# Translators: Spoken when an upload finishes, the balance does not cover the description,
			# and credits can't be bought.
			message = _("{name} is uploaded. Start it from Jobs and downloads once you have enough credits.")
		elif starts:
			# Translators: Spoken when an upload finishes and the description will start by itself.
			message = _("{name} is uploaded. SceneTell will tell you when it's ready.")
		else:
			# Translators: Spoken when an upload finishes and the job waits to be started.
			message = _("{name} is uploaded. Start it from Jobs and downloads when you're ready.")
		feedback.speak(message.format(name=name))
		if starts:
			self._mentionLowBalance()

	# ------------------------------------------------------------------ describing images

	def _newPress(self) -> Press:
		"""A first press of a describe command's key. Main thread.

		The description window waits out NVDA's double-press time, as `Press` explains.
		Nothing else waits. The connection opens now, while the image is found and read.
		"""
		import config

		background(lambda: self.client().getReady(), name="SceneTell connection")
		keyboard: Any = config.conf["keyboard"]
		press = self._presses.first()
		wx.CallLater(int(keyboard["multiPressTimeout"]) + PRESS_MARGIN_MS, self._pressSettled, press)
		return press

	def _secondPress(self) -> None:
		"""A second quick press of a describe command's key. Main thread.

		It sends nothing. It turns the first press into a conversation about the image
		that press is describing.
		"""
		self._open(*self._presses.again())

	def _pressSettled(self, press: Press) -> None:
		"""NVDA's double-press time has passed since a press. Main thread."""
		self._open(press.batch, press.settle())

	def _batchReady(self, batch: Batch, press: Press | None) -> None:
		"""A press's images are known and on their way to SceneTell. Main thread.

		From a menu, and once NVDA's double-press time has passed, the description window
		opens at once. Before that it is left to `_pressSettled`, or to a second press,
		which opens the conversation in its place.
		"""
		self._open(batch, describing.whenReady(batch, press))

	def _open(self, batch: Batch | None, window: str) -> None:
		"""Open the window a press's decision names on its images, if any. Main thread."""
		if batch is None or not window:
			return
		batch.opensBy = time.monotonic() + OPENS_WITHIN_S
		if window == describing.CONVERSATION:
			wx.CallAfter(self._openConversation, batch)
		else:
			self._showDescriptions(batch)

	def _showDescriptions(self, batch: Batch) -> None:
		"""Open the description window on a press's images, if the person has it on. Main thread."""
		if not batch.showDescriptions(bool(settings.conf()["imageWindow"])):
			return
		from .ui import imageDescription

		imageDescription.show(self, batch)

	def _openConversation(self, batch: Batch) -> None:
		"""Open the conversation about a press's focused image, in place of its description. Main thread.

		The focused image is the first. If it failed, that was spoken already.
		"""
		chat = batch.images[0]
		if chat.state == describing.FAILED:
			return
		from .ui import imageQuestion

		imageQuestion.show(self, chat)

	def _imagesChanged(self, batch: Batch) -> None:
		"""Have the windows open on a press's images show them as they are now. Any thread."""
		wx.CallAfter(self._showChanges, batch)

	def _showChanges(self, batch: Batch) -> None:
		"""Main thread."""
		# A window that was closed is false, as wx has it, and is forgotten here.
		self.imageDescriptionDialogs = [dialog for dialog in self.imageDescriptionDialogs if dialog]
		for dialog in self.imageDescriptionDialogs:
			if dialog.batch is batch:
				dialog.refresh()
		question = self.imageQuestionDialog
		if question and any(question.chat is chat for chat in batch.images):
			question.refresh()

	def describeImage(self, where: explorer.Where | None, repeat: int | None = None) -> None:
		"""Describe the selected image, or ask for one. Main thread. `repeat` as for `describeSelection`."""
		if repeat:
			self._secondPress()
			return
		press = None if repeat is None else self._newPress()

		def pick() -> None:
			self._pick(
				# Translators: The file type filter in the dialog for choosing an image.
				self._wildcard(_("Images"), media.IMAGE_TYPES),
				# Translators: The title of the dialog for choosing an image to describe.
				_("Choose an image for SceneTell to describe"),
				False,
				lambda paths: self._describePaths(paths, "", press),
			)

		if where is None or not where.inExplorer:
			pick()
			return

		focusName = where.focusName

		def fromExplorer() -> None:
			paths = explorer.selectedPaths(where)
			if media.images(paths):
				self._describePaths(paths, focusName, press)
			else:
				# No image is selected, so ask for one: a command never sends a person off to select first.
				wx.CallAfter(pick)

		background(fromExplorer, name="SceneTell describe")

	def _describePaths(self, paths: list[str], focusName: str = "", press: Press | None = None) -> None:
		"""Describe the selected images, the focused one first. Background thread."""
		images = media.images(paths)
		if not images:
			# Translators: Spoken when the file chosen is not an image SceneTell can describe.
			feedback.speak(_("That isn't an image SceneTell can describe."))
			return
		found: list[ImageChat] = []
		for path in media.focusedFirst(images, focusName):
			if os.path.getsize(path) > media.MAX_IMAGE_BYTES:
				# Translators: Spoken when an image is too large to describe. {name} is the file.
				feedback.speak(_("{name} is too large to describe.").format(name=os.path.basename(path)))
				continue
			found.append(ImageChat(os.path.basename(path), path, contentType=media.contentType(path)))
		if found:
			self._describeImages(found, press)

	def describeScreen(self, window: int | None = None, repeat: int | None = None) -> None:
		"""Describe the monitor `window` is on, or the foreground window's. Main thread.

		From a menu, pass the window that was in front before the menu opened: by the
		time the command runs, NVDA's own window may still be the foreground. `repeat`
		as for `describeSelection`.
		"""
		if repeat:
			self._secondPress()
			return
		press = None if repeat is None else self._newPress()

		def run() -> None:
			left, top, width, height = screen.foregroundMonitorRect(window)
			# Translators: The name given to a picture of the screen, in the window that describes it.
			self._describeCapture((left, top, width, height), _("the screen"), press)

		background(run, name="SceneTell screen")

	def describeNavigator(self, nav: Any = None, repeat: int | None = None) -> None:
		"""Describe what NVDA's navigator object shows on the screen. Main thread.

		From a menu, pass the navigator object from before the menu opened: by the time
		the command runs, the navigator may still be on the menu item just chosen.
		`repeat` as for `describeSelection`.
		"""
		import api

		if repeat:
			self._secondPress()
			return
		if nav is None:
			nav = api.getNavigatorObject()
		try:
			left, top, width, height = getattr(nav, "location", None)  # pyright: ignore[reportGeneralTypeIssues]
		except (TypeError, ValueError):
			# Translators: Spoken when the navigator object has no place on the screen.
			feedback.speak(_("That object isn't on the screen."))
			return
		press = None if repeat is None else self._newPress()
		# Translators: The name given to a picture of the navigator object when it has no name of its own.
		name = str(nav.name or "").strip() or _("the navigator object")
		rect = (int(left), int(top), int(width), int(height))
		background(lambda: self._describeCapture(rect, name, press), name="SceneTell navigator")

	def _describeCapture(
		self, rect: tuple[int, int, int, int], name: str, press: Press | None = None
	) -> None:
		"""Capture part of the screen now, then describe it. Background thread.

		The picture is taken before anything else, so it is of what was there when the
		key was pressed, and before any window of SceneTell's opens.
		"""
		try:
			data = captureJpeg(*rect)
		except CaptureError as e:
			feedback.speak(str(e))
			return
		self._describeImages([ImageChat(name, data=data, contentType="image/jpeg")], press)

	def describeClipboard(self, repeat: int | None = None) -> None:
		"""Describe the image on the clipboard, or the image files copied there. Main thread.

		`repeat` as for `describeSelection`.
		"""
		if repeat:
			self._secondPress()
			return
		press = None if repeat is None else self._newPress()

		def run() -> None:
			try:
				found = clipboard.readImage()
			except OSError:
				# Translators: Spoken when another program holds the clipboard.
				feedback.speak(_("Another program is using the clipboard. Try again in a moment."))
				return
			if found is None:
				# Translators: Spoken when the clipboard holds no image.
				feedback.speak(_("There's no image on the clipboard."))
				return
			kind, value = found
			if kind == "files":
				paths = [str(p) for p in value] if isinstance(value, list) else []
				self._route(paths, "", press)
				return
			data = bytes(value) if isinstance(value, (bytes, bytearray)) else b""
			if len(data) > media.MAX_IMAGE_BYTES:
				# Translators: Spoken when the clipboard's image is too large to describe.
				feedback.speak(_("The image on the clipboard is too large to describe."))
				return
			# Translators: The name given to an image from the clipboard, in the window that describes it.
			name = _("the clipboard's image")
			self._describeImages([ImageChat(name, data=data, contentType=f"image/{kind}")], press)

		background(run, name="SceneTell clipboard")

	def _describeImages(self, images: list[ImageChat], press: Press | None = None) -> None:
		"""Describe the images, once signed in. Background thread.

		They go to SceneTell at once. `press` is the key press that asked, or None from a
		menu. It decides when the description window opens, and whether the conversation
		opens in its place: see `_batchReady`.

		Presses are described at the same time, each with a window of its own. At most
		`describing.AT_ONCE` images are on their way at once, and the rest wait their
		turn here. A window that opens on one of those says so.
		"""
		import languageHandler

		def run() -> None:
			c = settings.conf()
			batch = describing.batchOf(
				images,
				adult=bool(c["imageAdult"]),
				language=languageHandler.getLanguage(),
				length=str(c["imageLength"]),
				windowOn=bool(c["imageWindow"]),
			)
			with self._imageLock:
				chats = [chat for other in self._underway for chat in other.images]
				sent = sum(chat.state == describing.DESCRIBING for chat in chats)
				# Before any window opens on the images, so none says the first waits when nothing is ahead.
				batch.start(behind=sent >= describing.AT_ONCE)
				self._underway.append(batch)
				if chats:
					for other in self._underway:
						other.named = True
			wx.CallAfter(self._batchReady, batch, press)
			try:
				self._describeBatch(batch)
			finally:
				with self._imageLock:
					self._underway.remove(batch)

		self.requireSignIn(run)

	def _describeBatch(self, batch: Batch) -> None:
		"""Describe one press's images, a few at the same time. Background thread.

		Each answer fills in the image's record and the windows open on it. The descriptions
		are read aloud as they come, in the order of the list, if the person has that on.

		Of several images, one whose file SceneTell cannot read or take is left out, and the
		rest go on. Any other failure stops the ones not sent yet, because it would stop them
		as well. It is said once. The windows show each failure in place of the description.
		"""
		images = iter(batch.images)

		def work() -> None:
			# The threads share `images`, so each takes the next one that no thread has.
			for chat in images:
				self._describeOne(batch, chat)

		if len(batch.images) > 1:
			self._sayStart(batch)
		try:
			others = [
				background(work, name="SceneTell describe")
				for _chat in batch.images[1 : describing.AT_ONCE_IN_A_PRESS]
			]
			work()
			for thread in others:
				thread.join()
		finally:
			# Whatever happened, no window is left saying that an image is still on its way.
			batch.end(_notDescribed())
			self._imagesChanged(batch)
		self._sayEnd(batch)

	def _describeOne(self, batch: Batch, chat: ImageChat) -> None:
		"""Describe one of a press's images, or find that it can't be. Background thread.

		The history answers for an image it has, at once and for nothing, unless the person
		asked to have it described again.
		"""
		try:
			data = chat.load()
			found = None if chat.again else self._keep(lambda history: history.find(chat))
			if found is not None:
				self._take(batch, chat, chat.recall(found))
			else:
				batch.new = True
				if len(batch.images) == 1:
					self._sayStart(batch)
				if not self._turns.acquire(blocking=False):
					data = b""  # Large images are not kept in memory while they wait.
					self._turns.acquire()
				try:
					if batch.stopped:
						chat.fail(_notDescribed())
						return
					chat.state = describing.DESCRIBING
					self._imagesChanged(batch)
					self._take(batch, chat, self.client().describeImage(chat, data or chat.load()))
				finally:
					self._turns.release()
			# Before the windows hear that it is described, because it brings the image's earlier questions.
			if not self._keep(lambda history: history.add(chat) or True):
				batch.kept = False
			chat.state = describing.DESCRIBED
			wx.CallAfter(self._historyChanged)
		except Exception as e:
			# SceneTell words each image refusal for the person: say it as it is.
			chat.fail(feedback.noteError(e, serverWords=True))
			if _isTheImages(e) or batch.stop():
				text = self._named(batch, chat, chat.error) if _isAboutOne(e) else chat.error
				batch.say(chat, text, partial(self._tell, batch))
		finally:
			self._imagesChanged(batch)
			# Whatever came of this image, what is said of the next one waits for it no longer.
			batch.say(chat, "", partial(self._tell, batch))

	def _take(self, batch: Batch, chat: ImageChat, answer: dict[str, Any]) -> None:
		"""Use the answer about an image: fill in the windows, and read the description aloud."""
		text = batch.take(chat, answer, bool(settings.conf()["imageRead"]))
		self._imagesChanged(batch)
		batch.say(chat, self._named(batch, chat, text) if text else "", partial(self._tell, batch))

	def _tell(self, batch: Batch, text: str) -> None:
		"""Say something of a press's images, as `_tellNow` does. Any thread."""
		wx.CallAfter(self._tellNow, batch, text)

	def _tellNow(self, batch: Batch, text: str) -> None:
		"""Main thread."""
		batch.held.append(text)
		if len(batch.held) == 1:
			self._sayHeld(batch)

	def _sayHeld(self, batch: Batch) -> None:
		"""Say what there is to say of a press's images, once it can be heard. Main thread.

		When a window opens, NVDA stops what it is saying, and then reads the window's title
		and the first line of the field with the focus. So what comes earlier than that waits.
		Then the description window's images go ahead of what NVDA is still saying of it. That
		way a description is heard at once, and its first line isn't heard twice.
		"""
		interrupt = False
		if not batch.opened:
			here = self._nvdaIsInWindow(batch)
			if not here and batch.window and not batch.failed and time.monotonic() < batch.opensBy:
				wx.CallLater(OPENED_EVERY_MS, self._sayHeld, batch)
				return
			batch.opened = True
			interrupt = here and batch.window == describing.DESCRIPTION
		for text in batch.held:
			feedback.speak(text, interrupt)
			interrupt = False
		batch.held.clear()

	def _nvdaIsInWindow(self, batch: Batch) -> bool:
		"""Whether NVDA has come to the window open on a press's images, and begun to read it. Main thread."""
		import api

		windows = [dialog for dialog in self.imageDescriptionDialogs if dialog and dialog.batch is batch]
		question = self.imageQuestionDialog
		if question and any(question.chat is chat for chat in batch.images):
			windows.append(question)
		foreground: Any = api.getForegroundObject()
		return foreground is not None and any(foreground.windowHandle == w.GetHandle() for w in windows)

	@staticmethod
	def _named(batch: Batch, chat: ImageChat, text: str) -> str:
		"""What to say of an image, with its name when others are described meanwhile."""
		if not batch.named:
			return text
		# Translators: What NVDA says of one of several images. {name} is the image, and {text} its
		# description, or a sentence about it.
		return _("{name}: {text}").format(name=chat.name, text=text)

	@staticmethod
	def _sayStart(batch: Batch) -> None:
		"""Say that a press's images are on their way, or that they wait behind others."""
		first, count = batch.images[0], len(batch.images)
		if first.state == describing.WAITING:
			# Translators: Spoken when images wait for the ones being described. {n} is how many wait.
			text = ngettext("Queued. {n} image waiting.", "Queued. {n} images waiting.", count)
		elif count > 1:
			# Translators: Spoken when the description of several images starts. {n} is how many.
			text = ngettext("Describing {n} image.", "Describing {n} images.", count)
		else:
			# Translators: Spoken when an image description starts. {name} is the image.
			text = _("Describing {name}.")
		feedback.speak(text.format(n=count, name=first.name))

	def _sayEnd(self, batch: Batch) -> None:
		"""Say what is left to say once each of a press's images is described or failed."""
		described = batch.described
		if not described:
			return
		tell = partial(self._tell, batch)
		if batch.freeLeft is not None and batch.freeLeft <= 3:
			# Translators: Shown or said after descriptions when few free ones are left.
			batch.note = ngettext(
				"You have {n} free short description left.",
				"You have {n} free short descriptions left.",
				batch.freeLeft,
			).format(n=batch.freeLeft)
			self._imagesChanged(batch)
		count = len(described)
		say = batch.closing()
		if say:
			if count == 1:
				# Translators: Spoken once an image is described, when its description was not read
				# aloud. {name} is the image.
				text = _("Described {name}.").format(name=described[0].name)
			else:
				# Translators: Spoken once several images are described, when no description was read
				# aloud. {n} is how many.
				text = ngettext("Described {n} image.", "Described {n} images.", count).format(n=count)
			if say == describing.SAY_IN_HISTORY and batch.kept:
				# Translators: Added when no window shows the descriptions. Image history is an item in
				# the SceneTell menu.
				text += " " + ngettext("It is in Image history.", "They are in Image history.", count)
			tell(text)
			if say == describing.SAY_IN_HISTORY and not batch.kept:
				# With no window and no history, this is the only way to get what was paid for.
				for chat in described:
					tell(self._named(batch, chat, chat.description))
		if batch.stopped:
			missing = len(batch.images) - count
			tell(
				# Translators: Spoken after the descriptions of several images, when something went wrong
				# and {n} of them were not described. What went wrong was said before.
				ngettext("{n} image was not described.", "{n} images were not described.", missing).format(
					n=missing
				)
			)
		# The description window shows the note. Without that window, it is said.
		if batch.speakNote:
			tell(batch.note)

	def describeAgain(self, chat: ImageChat) -> None:
		"""Make a new description of a described image, as its window's button asks. Main thread.

		The person asked for it outright, so no question comes first, as with the describe
		key. The new description is an image of its own in the history and has a window of its
		own. The old one stays in both.
		"""
		if chat.sha256 in self._anew:
			return  # A second press of the button, while the first one's is being made, pays for nothing.
		self._anew.add(chat.sha256)

		def run() -> None:
			try:
				if chat.read() is None:
					feedback.speak(
						# Translators: Spoken when the user asks to have an image described again, and its file
						# is not there any more or has changed. {name} is the image.
						_(
							"{name} can't be described again, because its file was moved, changed or deleted."
						).format(name=chat.name)
					)
					return
				new = ImageChat(chat.name, chat.path, chat.sha256, chat.contentType)
				new.data, new.again = chat.data, uuid.uuid4().hex
				self._describeImages([new])
			finally:
				self._anew.discard(chat.sha256)

		background(run, name="SceneTell describe")

	# ------------------------------------------------------------------ the image history

	def _histories(self) -> tuple[History, History]:
		"""The signed-in account's two histories: as saved, and the one in memory. Background thread.

		When another account has signed in, the last one's are closed, with its windows.
		"""
		self._takeIn()
		path = savedPath(self.client().account(), historyFolder())
		with self._historyLock:
			known = self._accountHistories
			if known is not None and known[0].path == path:
				return known
			self._accountHistories = mine = (
				History(path, self._historyProblem),
				History(path, self._historyProblem, save=False),
			)
		if known is not None:
			for history in known:
				history.close()
			wx.CallAfter(self._closeImages)
		return mine

	def _takeIn(self) -> None:
		"""Once, bring in the histories that came along with a copied configuration. Background thread.

		Installing NVDA from a portable copy can copy that copy's configuration, and with it
		the histories it kept there. An installed copy keeps its histories elsewhere, so it
		moves them to where it will find them, and nothing stays behind in the configuration
		folder. Whoever uses the history meanwhile waits for this, so that no image is asked
		for again while its description is on its way in.
		"""
		with self._takeInLock:
			if self._tookIn:
				return
			self._tookIn = True
			if historyFolder() is not None:
				return  # A portable copy's histories are where they belong.
			try:
				came = configHistoryFolder()
				if os.path.isdir(came):
					histories.takeIn(came, histories.localFolder(), self._historyProblem)
					# The folder above it was only there for this one.
					with contextlib.suppress(OSError):
						os.rmdir(os.path.dirname(came))
			except Exception:
				feedback.problem("SceneTell: the image histories in NVDA's configuration", level=log.WARNING)

	def history(self) -> History:
		"""The account's images described before, where the next one goes too. Background thread."""
		saved, unsaved = self._histories()
		if not settings.conf()["imageHistory"]:
			return unsaved
		# If saving is turned off again, that starts with what is saved by then.
		unsaved.close()
		return saved

	def _closeImages(self) -> None:
		"""Close every window that shows an account's images. Main thread."""
		dialogs = (self.imageQuestionDialog, self.imageHistoryDialog, *self.imageDescriptionDialogs)
		self.imageQuestionDialog = self.imageHistoryDialog = None
		self.imageDescriptionDialogs = []
		for dialog in dialogs:
			if dialog:
				try:
					dialog.Destroy()
				except RuntimeError:
					pass

	@staticmethod
	def _historyProblem(message: str, error: BaseException) -> None:
		feedback.problem(f"SceneTell: {message}", error, log.WARNING)

	def _keep(self, work: Callable[[History], T]) -> T | None:
		"""Use the history. A failure is only logged, so that it never stops a description. Background thread."""
		try:
			return work(self.history())
		except sqlite.Unavailable:
			return None  # The history has logged it, once.
		except Exception:
			feedback.problem("SceneTell: the image history failed", level=log.WARNING)
			return None

	def _historyChanged(self) -> None:
		"""Bring an open history window up to date. Main thread."""
		if self.imageHistoryDialog:
			self.imageHistoryDialog.reload()

	def openImageHistory(self) -> None:
		from .ui import imageHistory

		imageHistory.show(self)

	def deleteImage(self, entry: Entry, done: Callable[[], None]) -> None:
		"""Delete an image from the history. Main thread, as is `done`, once it is deleted."""

		def run() -> None:
			for history in {self.history(), self._histories()[0]}:
				history.delete(entry.imageId)
			# Translators: Spoken once an image is deleted from the image history.
			feedback.speak(_("Deleted."))
			wx.CallAfter(done)

		background(run, name="SceneTell image history")

	def _historyCount(self) -> int | None:
		"""How many images the history has, or None if there is one that can't be counted. Background thread."""
		history = self.history()
		try:
			count = history.count()
		except (OSError, sqlite.Error):
			feedback.problem("SceneTell: the image history could not be counted", level=log.WARNING)
			return None
		return None if history.broken else count

	def deleteHistory(self, parent: wx.Window) -> None:
		"""Ask, then delete the account's whole image history at once. Main thread.

		For Delete history in the history's window, and the button in the settings panel. The
		question belongs to `parent`, so the focus goes back there.
		"""

		def run() -> None:
			from gui.message import MessageDialog, ReturnCode

			if self._historyCount() == 0:
				# Translators: Spoken when the user asks to delete the image history and nothing is in it.
				feedback.speak(_("You have no image history on this computer."))
				return
			answer = MessageDialog.confirm(
				# Translators: Asks before deleting the whole image history.
				_(
					"Delete your image history? Every image description and conversation of yours saved on "
					"this computer is deleted. This can't be undone."
				),
				# Translators: The title of the question before deleting the whole image history.
				_("Delete image history"),
				parent,
				# Translators: The button that deletes the whole image history.
				okLabel=_("&Delete"),
			)
			if answer == ReturnCode.OK:
				self._deleteHistory(self._histories())

		background(run, name="SceneTell image history")

	def _deleteHistory(self, histories: tuple[History, ...]) -> None:
		"""Delete an account's whole image history, and say so, or that it failed. Background thread.

		`histories` are what `_histories` gives for it, since it may have signed out by now.
		"""
		saved, unsaved = histories
		try:
			saved.clear()
		except OSError:
			feedback.problem("SceneTell: the image history could not be deleted", level=log.WARNING)
			# Translators: Spoken when the image history could not be deleted.
			feedback.speak(
				_(
					"The image history couldn't be deleted. "
					"If another copy of NVDA is running, close it and try again."
				)
			)
			return
		unsaved.close()
		# Translators: Spoken once the whole image history is deleted.
		feedback.speak(_("Image history deleted."))
		wx.CallAfter(self._historyDeleted)

	def _historyDeleted(self) -> None:
		"""Main thread."""
		if self.imageHistoryDialog:
			self.imageHistoryDialog.emptied()

	# ------------------------------------------------------------------ questions about images

	def openImageQuestion(self, chat: ImageChat | None = None, imageId: str = "") -> None:
		"""Open the window for asking about `chat`, the image with that id, or the last one described.

		`chat` may be an image SceneTell is still describing. The window says so, and
		fills in when the description arrives.
		"""

		def run() -> None:
			about = chat
			if chat is None:
				about = self.history().read(imageId)
			elif chat.state == describing.DESCRIBED:
				# The history has every question asked about it since, from whichever window.
				describedId = chat.imageId
				about = self._keep(lambda history: history.read(describedId)) or chat
			if about is None:
				# Translators: Spoken when the user asks about an image before any was described.
				feedback.speak(_("Describe an image first, then you can ask about it."))
				return
			if about.state == describing.FAILED:
				# Translators: Spoken when the user asks about an image that SceneTell did not describe.
				feedback.speak(_("SceneTell didn't describe that image, so there's nothing to ask about."))
				return
			from .ui import imageQuestion

			wx.CallAfter(imageQuestion.show, self, about)

		background(lambda: self.requireSignIn(run), name="SceneTell image question")

	def askAboutImage(
		self, chat: ImageChat, question: str, done: Callable[[str | None, str], None], quiet: bool = False
	) -> None:
		"""Ask about `chat`'s image, and say the answer. Main thread.

		`done` gets the answer and "", or None and why there is none, on the main thread.
		There is no reason when the person chose not to describe an old image again.
		A `quiet` question says nothing when it fails, because its window shows why.
		"""
		import languageHandler

		def run() -> None:
			answer: str | None = None
			error = ""
			try:
				result = describing.ask(
					self.client(),
					chat,
					question,
					languageHandler.getLanguage(),
					partial(self._confirmDescribeAgain, chat),
					lambda was: self._keep(lambda history: history.add(chat, was)),
				)
				if result is None:
					return
				answer = said = str(result.get("answer") or "")
				chat.turns.append((question, said))
				feedback.speak(said)
				self._keep(lambda history: history.answered(chat.imageId, question, said))
				wx.CallAfter(self._historyChanged)
				remaining = result.get("free_remaining")
				if isinstance(remaining, int) and remaining <= 3:
					# Translators: Said after an answer when few free questions are left.
					feedback.speak(
						ngettext(
							"You have {n} free question left.", "You have {n} free questions left.", remaining
						).format(n=remaining)
					)
			except Exception as e:
				# SceneTell words each refusal of a question for the person: say it as it is.
				error = feedback.noteError(e, serverWords=True)
				if not quiet:
					feedback.speak(error)
			finally:
				wx.CallAfter(done, answer, error)

		background(run, name="SceneTell question")

	@staticmethod
	def _confirmDescribeAgain(chat: ImageChat) -> bool:
		"""Ask before paying for a new description of an image SceneTell has let go. Background thread."""
		from gui.message import MessageDialog, ReturnCode

		if chat.length == describing.LONG:
			# Translators: The last sentence of the question before an image gets a new long description.
			cost = _("That uses credits.")
		else:
			# Translators: The last sentence of the question before an image gets a new short description.
			cost = _("That uses a free description or credits.")
		answer = MessageDialog.confirm(
			# Translators: Asks before describing an old image again, when a question needs it. A
			# sentence about what it costs follows.
			_("SceneTell no longer has this image. Describe it again, so that you can ask about it?")
			+ " "
			+ cost,
			# Translators: The title of the question before describing an image again.
			_("Describe the image again"),
			# Translators: The button that describes the image again. It has the access key of the
			# Describe again button in the window with an image's description.
			okLabel=_("Describe a&gain"),
		)
		return answer == ReturnCode.OK

	# ------------------------------------------------------------------ jobs and downloads

	def openJobs(self) -> None:
		from .ui import jobsDialog

		background(self.requireSignIn, lambda: wx.CallAfter(jobsDialog.show, self), name="SceneTell jobs")

	def _jobsDialogChanged(self, reload: bool = False) -> None:
		"""Bring an open jobs window up to date: uploads only, or the jobs too."""
		dialog = self.jobsDialog
		if dialog and reload:
			wx.CallAfter(dialog.reload, asked=False)
		elif dialog:
			wx.CallAfter(dialog.uploadsChanged)

	def reportUploads(self) -> None:
		if not self.uploads:
			# Translators: Spoken when no upload is in progress.
			feedback.speak(_("No SceneTell uploads in progress."))
			return
		for upload in list(self.uploads):
			# Translators: An upload in progress. {name} is the video, {percent} a number.
			feedback.speak(
				_("{name}: {percent} percent uploaded.").format(
					name=upload.video.name, percent=upload.percent
				)
			)

	def checkNow(self) -> None:
		# Translators: Spoken when the user asks for a check for finished jobs.
		feedback.speak(_("Checking SceneTell."))
		self.watcher.checkNow()

	def openOnWeb(self, path: str = "") -> None:
		webbrowser.open(self.client().webUrl(path))

	def emailSupport(self) -> None:
		"""Start an email to SceneTell's support, in the person's own mail program."""
		from .ui import jobWords

		webbrowser.open(f"mailto:{jobWords.SUPPORT_EMAIL}")

	def download(self, jobId: str, keys: list[str] | None = None, runId: str = "") -> None:
		"""Download a job's files: those whose keys are given, or the kinds chosen in settings.

		One file goes into the download folder. Several go into a folder there that is named
		after the job (`media.jobFolder`), so the download folder stays tidy.

		`runId` is for the files of an earlier run of the job, and then each file's name
		says which run it is from. Without it the files are the job's newest of each kind.

		A file that is being downloaded already is not downloaded a second time, so a
		second press of Download does nothing but say so.
		"""

		def run() -> None:
			from .ui import jobWords

			client = self.client()
			job = client.job(jobId)
			source: Mapping[str, Any] = job
			runTitle = ""
			if runId:
				runs = job.get("runs") or []
				source = next((r for r in runs if str(r.get("run_id")) == runId), {})
				runTitle = jobWords.runTitle(jobstate.runNames(runs).get(runId))
			outputs = media.jobFiles(source)
			if keys is not None:
				outputs = [f for f in outputs if f["key"] in keys]
			else:
				kinds = list(settings.conf()["downloadKinds"])
				outputs = [f for f in outputs if f["kind"] in kinds]
			locked = [f for f in outputs if not f["allowed"]]
			outputs = [f for f in outputs if f["allowed"]]
			stem = media.jobStem(str(job.get("name") or "SceneTell"))
			if not outputs:
				if locked:
					# Translators: Spoken when the user's plan does not include the chosen files.
					feedback.speak(_("Your SceneTell plan doesn't include those files."))
				else:
					# Translators: Spoken when a job has none of the chosen files yet.
					feedback.speak(_("{job} has no files to download yet.").format(job=stem))
				return
			with self._downloadLock:
				busy = self._downloading.setdefault(jobId, set())
				outputs = [f for f in outputs if f["key"] not in busy]
				mine = {str(f["key"]) for f in outputs}
				busy |= mine
			if not outputs:
				# Translators: Spoken when Download is chosen for files that are being downloaded already.
				# {job} is the job's name.
				feedback.speak(_("Still downloading those files for {job}.").format(job=stem))
				return
			try:
				self._save(client, outputs, stem, runTitle)
			finally:
				with self._downloadLock:
					busy -= mine

		background(run, name="SceneTell download")

	def _save(self, client: Client, outputs: list[dict[str, Any]], stem: str, runTitle: str) -> None:
		"""Download these files of the job named `stem`, and say where they are. Background thread.

		`runTitle` names the run they are from when it is not the job's newest. A file that
		can't be written ends the download, and what was the matter is said (`saveErrorText`).
		"""
		from .ui import jobWords

		folder = into = settings.downloadFolder()
		names = fileNames()
		labels = [names.get(str(output["kind"]), "{job}").format(job=stem) for output in outputs]
		if runTitle:
			labels = [jobWords.ofRun(label, runTitle) for label in labels]
		several = len(outputs) > 1
		made = False
		if several:
			into = media.jobFolder(folder, stem, max(map(len, labels)))
			made = not os.path.isdir(into)
			try:
				os.makedirs(into, exist_ok=True)
			except OSError as e:
				feedback.problem("SceneTell: the folder for a job's files could not be made")
				feedback.speak(saveErrorText(e, folder))
				return
		# Translators: Spoken when a download starts. {job} is the job's name.
		starting = ngettext(
			"Downloading {n} file for {job}.", "Downloading {n} files for {job}.", len(outputs)
		)
		feedback.speak(starting.format(n=len(outputs), job=stem))
		saved: list[str] = []
		try:
			for output, label in zip(outputs, labels):
				saved.append(client.downloadFile(output, label, into))
		except transport.DiskError as e:
			feedback.problem("SceneTell: a download could not be saved")
			feedback.speak(saveErrorText(e.error, into))
			if not saved:
				return
		finally:
			if made and not saved:
				# Nothing came of it, so no empty folder is left behind.
				try:
					os.rmdir(into)
				except OSError:
					pass
		shown = os.path.basename(folder) or folder
		if several:
			# Translators: Spoken when a download of several files finishes. They are in a folder named
			# after the job. {name} is that folder's name, and {folder} the name of the folder it is in.
			message = ngettext(
				"Saved {n} file in the folder {name}, in {folder}.",
				"Saved {n} files in the folder {name}, in {folder}.",
				len(saved),
			)
			feedback.speak(message.format(n=len(saved), name=os.path.basename(into), folder=shown))
			return
		# Translators: Spoken when a download finishes. {folder} is the folder's name.
		message = ngettext(
			"Saved {n} file for {job} in {folder}.",
			"Saved {n} files for {job} in {folder}.",
			len(saved),
		)
		feedback.speak(message.format(n=len(saved), job=stem, folder=shown))

	# ------------------------------------------------------------------ status, prices, balance

	def status(self) -> None:
		"""Say what's happening now: uploads, jobs in progress, and what the account has.

		That is the balance, the revisions and the plan, as the website's Billing page says them.
		"""

		def run() -> None:
			client = self.client()
			jobs = client.jobs()
			summary = client.billing()
			parts: list[str] = []
			for upload in list(self.uploads):
				# Translators: An upload in progress, in the status. {name} is the video, {percent} a number.
				parts.append(
					_("Uploading {name}, {percent} percent.").format(
						name=upload.video.name, percent=upload.percent
					)
				)
			counts = jobCounts(jobs)
			if counts["checking"]:
				# Translators: In the status: uploads SceneTell is still checking.
				parts.append(
					ngettext(
						"{n} upload being checked.", "{n} uploads being checked.", counts["checking"]
					).format(n=counts["checking"])
				)
			if counts["describing"]:
				# Translators: In the status: jobs being described now.
				parts.append(
					ngettext("{n} job describing.", "{n} jobs describing.", counts["describing"]).format(
						n=counts["describing"]
					)
				)
			if counts["waiting"]:
				# Translators: In the status: jobs waiting for credits.
				parts.append(
					ngettext(
						"{n} job waiting for credits.", "{n} jobs waiting for credits.", counts["waiting"]
					).format(n=counts["waiting"])
				)
			if counts["notStarted"]:
				# Translators: In the status: jobs uploaded without starting.
				parts.append(
					ngettext("{n} job not started.", "{n} jobs not started.", counts["notStarted"]).format(
						n=counts["notStarted"]
					)
				)
			if not parts:
				# Translators: In the status, when nothing is in progress.
				parts.append(_("Nothing in progress."))
			parts += accountSentences(summary)
			feedback.speak("SceneTell: " + " ".join(parts))

		# Translators: Spoken when getting the status takes more than a moment.
		background(self.requireSignIn, run, _("Getting the status..."), name="SceneTell status")

	# The account's own commands: a coupon, the referral link and SceneTell's news. What the
	# account has is in the status. Buying, plans and invoices stay on the website.

	def openCoupon(self) -> None:
		"""Open the window that redeems a coupon, as the website's Billing page does."""
		from .ui import coupon

		background(self.requireSignIn, lambda: wx.CallAfter(coupon.show, self), name="SceneTell coupon")

	def redeemCoupon(self, code: str, done: Callable[[str, bool], None]) -> None:
		"""Redeem a coupon for the organization. Main thread.

		`done` hears on the main thread what the coupon gave, in a sentence that nobody has
		said yet. For a coupon that was not redeemed it hears "", and why is said here. It
		also hears whether the code itself was refused, so that it is the code to put right.
		"""

		def run() -> None:
			try:
				# Translators: Spoken when redeeming a coupon takes more than a moment, as the
				# website's button reads meanwhile.
				with _slowNotice(_("Redeeming...")):
					answer = self.client().redeemCoupon(code)
			except Exception as e:
				feedback.reportCouponError(e)
				wrongCode = isinstance(e, transport.HttpError) and e.code in COUPON_CODE_REFUSALS
				wx.CallAfter(done, "", wrongCode)
				return
			wx.CallAfter(done, couponText(answer), False)

		background(run, name="SceneTell coupon")

	def closeAndSay(self, window: Any, text: str) -> None:
		"""Close one of SceneTell's windows, and say something once it can be heard. Main thread.

		NVDA stops what it is saying when the window it is in closes. So this waits for NVDA
		to have left the window, and not for long, because NVDA may never have been in it.
		"""
		handle = window.GetHandle()
		window.Destroy()
		self._sayOutside(handle, text, time.monotonic() + OPENS_WITHIN_S)

	def _sayOutside(self, handle: int, text: str, by: float) -> None:
		"""Main thread."""
		import api

		foreground: Any = api.getForegroundObject()
		if foreground is not None and foreground.windowHandle == handle and time.monotonic() < by:
			wx.CallLater(OPENED_EVERY_MS, self._sayOutside, handle, text, by)
			return
		feedback.speak(text)

	def copyReferralLink(self) -> None:
		"""Copy the organization's referral link, and say what it has earned, as the website's Account tab shows it."""

		def run() -> None:
			client = self.client()
			try:
				summary = client.referral()
			except transport.HttpError as e:
				# When SceneTell says there are no referrals, there is no link, as on the website.
				if e.code != "billing_disabled":
					raise
				summary = {}
			code = str(summary.get("code") or "")
			if not code:
				# Translators: Spoken when SceneTell gives this account no referral link. The sentence is the website's.
				feedback.speak(_("A referral link isn't available for your account right now."))
				return
			wx.CallAfter(self._copyReferralLink, client.referralUrl(code), referralEarned(summary))

		# Translators: Spoken when getting the referral link takes more than a moment.
		background(self.requireSignIn, run, _("Getting your referral link..."), name="SceneTell referral")

	def _copyReferralLink(self, link: str, earned: str) -> None:
		"""Main thread. `earned` is a sentence about what the link has earned, or ""."""
		import api

		if not api.copyToClip(link):
			# Translators: Spoken when the referral link could not be put on the clipboard.
			feedback.speak(_("Couldn't copy the referral link. Try again."))
			return
		# Translators: Spoken once the referral link is on the clipboard. The sentence is the website's.
		copied = _("Link copied.")
		feedback.speak(f"{copied} {earned}" if earned else copied)

	def whatsNew(self) -> None:
		"""Show SceneTell's news, newest first, in NVDA's own window for reading.

		Only when the person asks. Nothing ever looks for a new post or mentions one.
		"""

		def run() -> None:
			client = self.client()
			page = newsHtml(client.announcements(), client.baseUrl)
			wx.CallAfter(_showNews, page)

		# Translators: Spoken when getting SceneTell's news takes more than a moment.
		background(self.requireSignIn, run, _("Getting what's new..."), name="SceneTell news")

	def copySupportInfo(self) -> None:
		"""Copy what SceneTell's support needs to know to the clipboard, with nothing private."""

		def run() -> None:
			text = self._supportInfo()
			wx.CallAfter(self._copySupportInfo, text)

		background(run, name="SceneTell support info")

	def _copySupportInfo(self, text: str) -> None:
		"""Main thread."""
		import api

		if api.copyToClip(text):
			# Translators: Spoken once the support info is on the clipboard.
			feedback.speak(_("SceneTell support info copied. Paste it into your message to SceneTell."))
		else:
			# Translators: Spoken when the support info could not be put on the clipboard.
			feedback.speak(_("Couldn't copy the support info. Try again."))

	def _supportInfo(self) -> str:
		"""Background thread, because it reads NVDA's log file.

		In English whatever NVDA's language, for the people at SceneTell who read it.
		"""
		import config
		import globalVars
		import languageHandler
		import versionInfo
		import winVersion

		addon = addonHandler.getCodeAddon()
		conf = settings.conf()
		if config.isAppX:
			copy = "Microsoft Store"
		elif config.isInstalledCopy():
			copy = "installed"
		else:
			copy = "portable"
		chosen = str(conf["downloadFolder"]).strip()
		if not chosen:
			folder = "Downloads"
		elif os.path.isdir(chosen):
			folder = "a folder of their choosing"
		else:
			folder = "a chosen folder that is gone, so Downloads"
		others = sorted(
			f"{a.name} {a.version}"
			for a in addonHandler.getRunningAddons()
			if addon is None or a.name != addon.name
		)
		shown = [k for k in settings.CONFSPEC if k not in ("server", "downloadFolder")]
		if not features.IMAGES:
			# Settings that this build has no place for would only puzzle the person who reads this over.
			shown = [k for k in shown if not k.startswith("image")]
		fields = [
			("Add-on", addon.version if addon else "dev"),
			("Image descriptions", "in this build" if features.IMAGES else "not in this build"),
			("NVDA", f"{versionInfo.version}, {copy}"),
			("Windows", str(winVersion.getWinVer())),
			("Language", languageHandler.getLanguage()),
			("Server", settings.server()),
			("Signed in", "not known yet" if self.signedIn is None else "yes" if self.signedIn else "no"),
			("Uploads in progress", str(len(self.uploads))),
			("Job checks failed in a row", str(self.watcher.failures)),
			("Download folder", folder),
			("Settings", ", ".join(f"{k}={conf[k]}" for k in shown)),
			("NVDA log level", logging.getLevelName(log.getEffectiveLevel())),
			("Other add-ons", ", ".join(others) or "none"),
		]
		entries: list[str] = []
		logPath = globalVars.appArgs.logFileName
		if logPath and os.path.isfile(logPath):
			try:
				entries = support.logEntries(support.tail(os.fspath(logPath)))
			except OSError:
				feedback.problem("SceneTell: could not read NVDA's log")
		text = support.report(fields, feedback.problems.lines(), entries)
		return support.redact(text, os.path.expanduser("~"))

	def priceCheck(self, where: explorer.Where | None) -> None:
		"""Say what the selected videos would cost, without uploading. Main thread.

		With no video selected in Explorer, it asks for one with the standard Open dialog, as
		it does away from Explorer.
		"""

		def price(paths: list[str]) -> None:
			# Translators: Spoken when getting the price takes more than a moment.
			self.requireSignIn(lambda: self._price(paths), _("Getting the price..."))

		def ask() -> None:
			self._pick(
				# Translators: The file type filter in the dialog for choosing videos.
				self._wildcard(_("Videos"), media.VIDEO_TYPES),
				# Translators: The title of the dialog for choosing videos to price.
				_("Choose videos to price"),
				True,
				price,
			)

		if where is None or not where.inExplorer:
			ask()
			return

		def fromExplorer() -> None:
			videos = media.videos(explorer.selectedPaths(where))
			if videos:
				price(videos)
			else:
				wx.CallAfter(ask)

		background(fromExplorer, name="SceneTell price")

	def _price(self, paths: list[str]) -> None:
		"""Background thread."""
		videoPaths = media.videos(paths)
		if not videoPaths:
			# Translators: Spoken when the files chosen for a price check are not videos SceneTell can describe.
			feedback.speak(_("That isn't a video SceneTell can describe."))
			return
		lengths = explorer.durations(videoPaths)
		client = self.client()
		videos = [submit.Video(p, os.path.getsize(p), lengths.get(p)) for p in videoPaths]
		quotes = submit.quotes(client, videos)
		balance = next((q.balanceCredits for q in quotes if q.balanceCredits is not None), None)
		if len(videos) == 1:
			video, q = videos[0], quotes[0]
			if q.costCredits is None:
				# Translators: Spoken when a video's length can't be read here. {name} is the video.
				text = _("{name}: SceneTell sets the price once it has checked the video.").format(
					name=video.name
				)
			else:
				# Translators: A video's price. {name} is the video, {length} its length, {price} credits.
				text = _("{name}, {length}: {price}.").format(
					name=video.name,
					length=feedback.duration(video.durationS),
					price=feedback.credits(q.costCredits),
				)
		else:
			known = [q.costCredits for q in quotes if q.costCredits is not None]
			seconds = sum(v.durationS or 0 for v in videos)
			# Translators: Several videos' price. {n} videos, {length} their total length, {price} credits.
			text = _("{n} videos, {length}: {price}.").format(
				n=len(videos), length=feedback.duration(seconds), price=feedback.credits(sum(known))
			)
			if len(known) < len(videos):
				unknown = len(videos) - len(known)
				# Translators: Added when some videos' lengths can't be read here.
				text += " " + ngettext(
					"{n} more is priced once SceneTell has checked it.",
					"{n} more are priced once SceneTell has checked them.",
					unknown,
				).format(n=unknown)
		if balance is not None:
			# Translators: The balance, after a price. {balance} is a number of credits.
			text += " " + _("Your balance is {balance}.").format(balance=feedback.credits(balance))
		feedback.speak(text)

	def _mentionLowBalance(self) -> None:
		"""Once per sign-in, say so when the balance would not cover about ten minutes of video.

		Background thread. It is a courtesy, so a failure here is logged, never spoken.
		"""
		if self._lowBalanceMentioned or not settings.conf()["lowBalance"]:
			return
		try:
			client = self.client()
			balance = client.balance()
			tenMinutes = int(client.quoteUpload(600).get("cost_credits") or 0)
		except Exception:
			feedback.problem("SceneTell: could not check the balance")
			return
		if balance is None or tenMinutes <= 0 or balance >= tenMinutes:
			return
		self._lowBalanceMentioned = True
		minutes = int(balance * 10 / tenMinutes)
		# Translators: Said once per sign-in when the balance runs low. {balance} is credits, {n} minutes of video.
		feedback.speak(
			ngettext(
				"SceneTell: your balance is {balance}, enough for about {n} minute of video.",
				"SceneTell: your balance is {balance}, enough for about {n} minutes of video.",
				minutes,
			).format(balance=feedback.credits(balance), n=minutes)
		)

	def saveDefaults(self, params: dict[str, str | None]) -> None:
		"""Save the New job form's choices as the organization's defaults, and say so. Main thread."""

		def run() -> None:
			self.client().saveJobDefaults(params)
			# Translators: Spoken once the full form's choices are saved as the organization's defaults.
			feedback.speak(_("Saved as your organization's defaults."))

		background(run, name="SceneTell defaults")

	def openDownloadFolder(self) -> None:
		"""Open the folder that downloads are saved in. Finding it waits on the disk, so a thread does that."""
		background(lambda: wx.CallAfter(os.startfile, settings.downloadFolder()), name="SceneTell downloads")

	# ------------------------------------------------------------------ job actions

	def readScript(self, outputId: str, name: str) -> None:
		"""Show a finished job's description script in a window."""

		def run() -> None:
			text = self.client().scriptText(outputId)
			# Translators: The title of the window showing a job's description script. {job} is the job.
			wx.CallAfter(_showText, text, _("{job}: description script").format(job=name))

		# Translators: Spoken when getting a job's description script takes more than a moment.
		background(run, name="SceneTell script", notice=_("Getting the script..."))

	def startJob(self, jobId: str, name: str) -> None:
		"""Start the description of a job uploaded without starting, as the job page does."""
		# An initial run has no parent and no params: the job's settings were set at upload.
		choices: dict[str, Any] = {"preset": "standard", "pipeline": "", "parent_run": None, "params": {}}
		background(
			lambda: self._dispatchConfirmed(
				jobId,
				name,
				choices,
				# Translators: Asks before starting a job's description. {job} is the job.
				_("Start the description of {job}?").format(job=name),
				# Translators: The title of the question before starting a description.
				_("Start the description"),
				# Translators: The button that starts the description.
				_("&Start"),
			),
			name="SceneTell start",
		)

	def cancelWait(self, jobId: str, name: str) -> None:
		def run() -> None:
			from gui.message import MessageDialog, ReturnCode

			answer = MessageDialog.confirm(
				# Translators: Asks before withdrawing a job that waits for credits. {job} is the job.
				_(
					"Stop {job} waiting for credits? Nothing was charged, and you can start it again later."
				).format(job=name),
				# Translators: The title of the question before withdrawing a job that waits for credits.
				_("Cancel credit wait"),
				# Translators: The button that withdraws the job.
				okLabel=_("&Stop waiting"),
			)
			if answer != ReturnCode.OK:
				return
			self.client().cancelWaiting(jobId)
			# Translators: Spoken once a job no longer waits for credits. {job} is the job.
			feedback.speak(_("{job} is no longer waiting. Nothing was charged.").format(job=name))
			self._jobsDialogChanged(reload=True)

		background(run, name="SceneTell cancel wait")

	def sayJob(self, job: dict[str, Any], detail: dict[str, Any] | None = None) -> None:
		"""Say a job's state and what the website says about it: why it failed, or what it waits for.

		`detail` is the job's detail when the caller has it. A failed job's is asked for
		otherwise, since only it has the reason. A job that waits for credits gets its
		price, the balance and how many credits are missing, from the billing summary.
		"""
		from .ui import jobWords

		def run() -> None:
			known, billing = detail, None
			try:
				if known is None and job.get("state") == "failed":
					known = self.client().job(str(job.get("job_id")))
				if job.get("state") == "awaiting_credits":
					billing = self.client().billing()
			except Exception:
				# The state is still worth saying, without what could not be read.
				feedback.problem("SceneTell: could not read more about a job")
			feedback.speak(jobWords.jobText(job, known, billing))

		background(run, name="SceneTell job")

	def openDetails(self, jobId: str, name: str) -> None:
		"""Open the window with everything the job's page on the website tells about a job.

		The job, the voices' names, each revision's report and, for a job that waits for
		credits, the billing summary are read here, on a background thread. Only the job
		itself has to be there: the rest is left out, or said not to have loaded.
		"""
		from .ui import jobDetails, jobWords

		def run() -> None:
			client = self.client()
			detail = client.job(jobId)
			runs = detail.get("runs") or []
			voices: list[dict[str, Any]] | None = None
			billing: dict[str, Any] | None = None
			reports: dict[str, dict[str, Any] | None] = {}
			try:
				voices = client.voices()
			except Exception:
				feedback.problem("SceneTell: the voices could not be read for a job's details")
			for made in runs:
				output = media.revisionReport(made)
				if output is None:
					continue
				try:
					reports[str(made.get("run_id"))] = client.revisionReport(str(output.get("output_id")))
				except Exception:
					feedback.problem("SceneTell: a revision's report could not be read")
					reports[str(made.get("run_id"))] = None
			if any(made.get("state") == "awaiting_credits" for made in runs):
				try:
					billing = client.billing()
				except Exception:
					feedback.problem("SceneTell: the billing summary could not be read for a job's details")
			text = jobWords.detailsText(detail, voices, reports, billing)
			wx.CallAfter(jobDetails.show, name, text)

		# Translators: Spoken when opening a window about a job takes more than a moment.
		background(run, name="SceneTell job details", notice=_("Getting the job..."))

	def openRevision(self, jobId: str, name: str) -> None:
		"""Open the revision window for a job, as the Revisions tab of its page on the website would be.

		Which window that is follows from the job's runs and the organization's plan, as
		on the website. With a run that can be revised
		and a plan, it is the form, which says before anything is written what the
		revision will use. Without a plan it says that a revision requires one and offers
		the plans. And a job whose descriptions are all too old to revise gets the
		sentence about that, with the way to support.
		"""
		from .ui import jobWords, revision

		def run() -> None:
			client = self.client()
			detail = client.job(jobId)
			runs = detail.get("runs") or []
			if jobstate.isFrozen(runs):
				# Translators: Spoken when a revision is asked for of a job that SceneTell's team stopped,
				# as SceneTell's website says it.
				frozen = _("A run of this video was cancelled by our team, so nothing more can be run on it.")
				feedback.speak(frozen)
				return
			if jobstate.inFlight(runs):
				# Translators: Spoken when the job is already being described.
				feedback.speak(_("SceneTell is already working on that job."))
				return
			parents = jobstate.revisionParents(runs)
			if not parents and not jobstate.finishedDescriptions(runs):
				# Translators: Spoken when a revision is asked for of a job with no finished description,
				# as SceneTell's website says it.
				nothing = _(
					"There is nothing to run on this job right now: a follow-up run needs a completed "
					"run to build on."
				)
				feedback.speak(nothing)
				return
			planRequired = False
			soonest = None
			if parents:
				try:
					# A revision takes a plan when SceneTell says so. The summary is asked each time, so a
					# plan bought a moment ago counts.
					if client.features().get("billing") is True:
						billing = client.billing()
						planRequired = billing.get("plan") is None
						soonest = jobWords.soonestRevisions(billing)
				except Exception:
					# The form is shown, and SceneTell itself refuses a revision without a plan.
					feedback.problem("SceneTell: the plan could not be read for a revision")
			names = jobstate.runNames(runs)
			choices = [
				(str(parent.get("run_id")), jobWords.runTitle(names.get(str(parent.get("run_id")))))
				for parent in parents
			]
			left = int((detail.get("free_runs") or {}).get(REVISION_PIPELINE) or 0)
			uses = jobWords.revisionUse(left, soonest)
			wx.CallAfter(revision.show, self, jobId, name, choices, left, uses, planRequired)

		# Translators: Spoken when opening a window about a job takes more than a moment.
		background(run, name="SceneTell revision", notice=_("Getting the job..."))

	def sendRevision(
		self,
		jobId: str,
		name: str,
		parentRunId: str,
		text: str,
		done: Callable[[bool], None],
		confirmed: Callable[[], None] | None = None,
	) -> None:
		"""Price a revision, ask, and send it. Main thread.

		`confirmed` runs once the price is accepted, and `done` hears whether it was
		sent. Both run on the main thread.
		"""
		choices: dict[str, Any] = {
			"preset": "standard",
			"pipeline": REVISION_PIPELINE,
			"parent_run": parentRunId,
			"params": {"revision.text": text},
		}

		onConfirmed: Callable[[], None] | None = None
		if confirmed is not None:
			callback = confirmed

			def callAfterConfirmed() -> None:
				wx.CallAfter(callback)

			onConfirmed = callAfterConfirmed

		def run() -> None:
			sent = False
			try:
				sent = self._dispatchConfirmed(
					jobId,
					name,
					choices,
					# Translators: Asks before sending a revision. {job} is the job.
					_("Send this revision of {job}?").format(job=name),
					# Translators: The title of the question before sending a revision.
					_("Send the revision"),
					# Translators: The button that sends the revision.
					_("&Send"),
					onConfirmed=onConfirmed,
				)
			except transport.HttpError as e:
				if e.code != "plan_required":
					raise
				from .ui import jobWords

				# The plan ended after the window opened, or could not be read then.
				feedback.speak(jobWords.planNotice())
			finally:
				wx.CallAfter(done, sent)

		background(run, name="SceneTell revision")

	def _dispatchConfirmed(
		self,
		jobId: str,
		name: str,
		choices: dict[str, Any],
		question: str,
		title: str,
		okLabel: str,
		onConfirmed: Callable[[], None] | None = None,
	) -> bool:
		"""Quote, ask with the price, and dispatch at that price. Background thread.

		The price shown goes with the request, so if it has changed since, SceneTell
		refuses and charges nothing.
		"""
		from gui.message import MessageDialog, ReturnCode

		client = self.client()
		# Translators: Spoken when getting the price takes more than a moment.
		with _slowNotice(_("Getting the price...")):
			quote = client.quoteJob(jobId, choices)
			cost = int(quote.get("cost_credits") or 0)
			creditType = str(quote.get("credit_type") or "")
			if creditType == "revision":
				from .ui import jobWords

				price = jobWords.revisionText(int(quote.get("free_runs_remaining") or 0))
			else:
				price = priceText(cost, client.balance(), choices["pipeline"] == REVISION_PIPELINE)
		answer = MessageDialog.confirm(f"{question} {price}", title, okLabel=okLabel)
		if answer != ReturnCode.OK:
			return False
		if onConfirmed is not None:
			onConfirmed()
		# Translators: Spoken when starting a job's description or revision takes more than a moment.
		with _slowNotice(_("Starting...")):
			# The price goes back as it was shown: the amount, and the kind of credit it is in.
			result = client.dispatchJob(jobId, choices, cost, creditType)
		self.watcher.expectActivity()
		if result.get("state") == "awaiting_credits":
			short = int(result.get("shortfall_credits") or 0)
			# Translators: Spoken when a started job waits for credits. {job} is the job, {credits} how many more.
			feedback.speak(
				_("{job} is waiting for credits. It needs {credits} more.").format(
					job=name, credits=feedback.credits(short)
				)
			)
		else:
			# Translators: Spoken when a job's description or revision has started. {job} is the job.
			feedback.speak(_("{job} has started. SceneTell will tell you when it's ready.").format(job=name))
		self._jobsDialogChanged(reload=True)
		return True

	def _onChanges(self, changes: list[Change]) -> None:
		"""Jobs moved since the last look. Watcher thread."""
		c = settings.conf()
		ready = [ch for ch in changes if ch.kind == READY]
		if ready and c["chime"]:
			feedback.play("finished")
		if c["announce"]:
			changes, billing = self._withReasons(changes)
			for text in describeChanges(changes, billing):
				feedback.speak(text)
		if ready and c["autoDownload"]:
			for ch in ready:
				self.download(ch.jobId)
		if ready:
			self._mentionLowBalance()
		self._jobsDialogChanged(reload=True)

	def _withReasons(self, changes: list[Change]) -> tuple[list[Change], dict[str, Any] | None]:
		"""The changes with what only a job's own detail tells, and the billing summary if a job waits.

		The list of jobs doesn't say why a job failed, nor whether a finished one has
		warnings. A job that waits for credits is said with its price and the balance,
		which the billing summary has. Watcher thread. Whatever can't be read is left
		out: the change itself is still said.
		"""
		client = self.client()
		billing: dict[str, Any] | None = None
		# Several jobs that finished at once are said in one sentence, with no room for warnings.
		one = sum(1 for ch in changes if ch.kind == READY) == 1
		told: list[Change] = []
		for ch in changes:
			try:
				if ch.kind == FAILED or (ch.kind == READY and one):
					runs = client.job(ch.jobId).get("runs") or [{}]
					code = str(runs[0].get("failure_code") or "") if ch.kind == FAILED else ""
					warnings = tuple(runs[0].get("warnings") or ()) if ch.kind == READY else ()
					ch = replace(ch, code=code, warnings=warnings)
				elif ch.kind == AWAITING_CREDITS and billing is None:
					billing = client.billing()
			except Exception:
				feedback.problem("SceneTell: could not read more about a job that changed")
			told.append(ch)
		return told, billing


def jobCounts(jobs: list[dict[str, Any]]) -> dict[str, int]:
	"""How many jobs are at each stage that is still moving, for the status."""
	counts = {"checking": 0, "describing": 0, "waiting": 0, "notStarted": 0}
	for job in jobs:
		state, mediaState = job.get("state"), job.get("media_state")
		if mediaState == "pending":
			counts["checking"] += 1
		elif state == "running":
			counts["describing"] += 1
		elif state == "awaiting_credits":
			counts["waiting"] += 1
		elif state == "new" and mediaState == "ready":
			counts["notStarted"] += 1
	return counts


def accountSentences(summary: dict[str, Any]) -> list[str]:
	"""What the status says of the account, from SceneTell's billing summary: one short sentence for each thing.

	The words are those of the website's Billing page, and so is what goes unsaid: nothing
	about revisions for an organization with no plan and none left, and nothing about a
	plan it doesn't have. A locked organization is told so first, in the website's words. What a plan gives next, and a change of plan that waits for the
	term's end, are left to the page.
	"""
	sentences: list[str] = []
	if summary.get("locked"):
		# Translators: In the status, first of the account: the organization is locked. The website says
		# this when it refuses to start a job for a locked organization.
		sentences.append(
			_("This organization is locked. Nothing can be dispatched or bought until support unlocks it.")
		)
	balances = summary.get("balances") or {}
	plan = summary.get("plan") or None
	balance = balances.get("describe_video")
	if isinstance(balance, (int, float)):
		# Translators: In the status: the balance, as the website's Billing page says it.
		# {balance} is a number of credits.
		sentences.append(_("Balance: {balance}.").format(balance=feedback.credits(int(balance))))
	revisions = balances.get("revision")
	revisions = int(revisions) if isinstance(revisions, (int, float)) else 0
	if plan is not None or revisions > 0:
		expiring = [e for e in summary.get("expiring") or [] if e.get("credit_type") == "revision"]
		sentences += _revisionSentences(revisions, expiring, plan is not None)
	if plan is not None:
		sentences += _planSentences(plan)
	return sentences


def _revisionSentences(revisions: int, expiring: list[dict[str, Any]], hasPlan: bool) -> list[str]:
	"""How many revisions there are, and the days on which those that expire will, soonest first."""
	if revisions:
		# Translators: In the status: the revisions an organization has. A revision is a kind of credit
		# that a plan gives every month, and each pays for one revision of a video.
		text = ngettext("You have {n:,} revision.", "You have {n:,} revisions.", revisions)
		sentences = [text.format(n=revisions)]
	else:
		# Translators: In the status, for an organization with a plan whose revisions are used up.
		sentences = [_("You have no revisions.")]
	for entry in expiring:
		day, count = feedback.date(str(entry.get("expires_at") or "")), int(entry.get("credits") or 0)
		if not day:
			continue
		if revisions == 1 and len(expiring) == 1:
			# Translators: In the status, after "You have 1 revision." {date} is a day, written out.
			sentences.append(_("It expires on {date}.").format(date=day))
		else:
			# Translators: In the status, after how many revisions there are: how many of them expire on
			# one day. {date} is that day, written out.
			text = ngettext("{n:,} of them expires on {date}.", "{n:,} of them expire on {date}.", count)
			sentences.append(text.format(n=count, date=day))
	if revisions and not hasPlan:
		# Translators: In the status, for an organization that has revisions and no plan.
		sentences.append(_("Revisions can be used while you have a plan."))
	return sentences


def _planSentences(plan: dict[str, Any]) -> list[str]:
	"""The plan by its name, and the day it renews or ends, under the page's heading for them."""
	name = str(plan.get("name") or "")
	if plan.get("granted"):
		# The plan lasts through this day in UTC, so the website shows the day in UTC too.
		until = feedback.date(str(plan.get("granted_until") or ""), utc=True)
		if until:
			# Translators: In the status: a plan that SceneTell gave the organization for free, and the
			# last day it lasts. {name} is the plan, such as Pro, and {date} a day, written out.
			text = _("Plan: {name}, provided by SceneTell at no charge until {date}.")
			return [text.format(name=name, date=until)]
		# Translators: In the status: a plan that SceneTell gave the organization for free. {name} is the plan.
		return [_("Plan: {name}, provided by SceneTell at no charge.").format(name=name)]
	if plan.get("term") == "monthly":
		# Translators: In the status: the plan, paid for each month. {name} is the plan, such as Pro.
		sentences = [_("Plan: {name}, billed monthly.").format(name=name)]
	else:
		# Translators: In the status: the plan, paid for each year. {name} is the plan, such as Pro.
		sentences = [_("Plan: {name}, billed yearly.").format(name=name)]
	if plan.get("status") == "past_due":
		# Translators: In the status, while a plan's renewal payment is being retried.
		sentences.append(_("The last payment failed."))
	end = feedback.date(str(plan.get("current_term_end") or ""))
	if end and plan.get("cancel_at_period_end"):
		# Translators: In the status: a cancelled plan, and the day it ends. {date} is a day, written out.
		sentences.append(_("Cancelled; ends on {date}.").format(date=end))
	elif end:
		# Translators: In the status: the day a plan's term renews. {date} is a day, written out.
		sentences.append(_("Renews on {date}.").format(date=end))
	return sentences


# SceneTell's refusals of a coupon's code itself: one it doesn't take, and one this organization has used.
COUPON_CODE_REFUSALS = ("coupon_unavailable", "coupon_already_redeemed")


def couponText(answer: dict[str, Any]) -> str:
	"""What a redeemed coupon gave, in the sentence of the website's Billing page: credits, revisions or both."""
	reward = answer.get("reward") or {}
	credits, revisions = reward.get("credits"), reward.get("revisions")
	if credits is not None and revisions is not None:
		# Translators: Spoken once a coupon is redeemed that gave credits and revisions. {name} is the
		# coupon's name. A revision is a kind of credit that pays for one revision of a video.
		text = ngettext(
			"Coupon redeemed: {name}. {credits:,} credits and {revisions:,} revision were added to your balance.",
			"Coupon redeemed: {name}. {credits:,} credits and {revisions:,} revisions were added to your balance.",
			int(revisions),
		)
	elif credits is not None:
		# Translators: Spoken once a coupon is redeemed that gave credits. {name} is the coupon's name.
		text = _("Coupon redeemed: {name}. {credits:,} credits were added to your balance.")
	elif revisions is not None:
		# Translators: Spoken once a coupon is redeemed that gave revisions. {name} is the coupon's name.
		text = ngettext(
			"Coupon redeemed: {name}. {revisions:,} revision was added to your balance.",
			"Coupon redeemed: {name}. {revisions:,} revisions were added to your balance.",
			int(revisions),
		)
	else:
		# Translators: Spoken once a coupon is redeemed that gave neither credits nor revisions.
		# {name} is the coupon's name.
		text = _("Coupon redeemed: {name}.")
	return text.format(
		name=str(answer.get("name") or ""), credits=int(credits or 0), revisions=int(revisions or 0)
	)


def referralEarned(summary: dict[str, Any]) -> str:
	"""What the referral link has earned, in the sentence of the website's Account tab, or "" for nothing yet."""
	earned = int(summary.get("credits_earned") or 0)
	if earned <= 0:
		return ""
	# Translators: Spoken after the referral link is copied: the credits that referrals have given this account.
	return _("Your referrals have earned you {credits:,} credits.").format(credits=earned)


def newsHtml(posts: list[dict[str, Any]], baseUrl: str) -> str:
	"""SceneTell's news as the page that NVDA's window for reading shows, in SceneTell's order, newest first.

	A post has no title. As on the website, its heading is the day and the time it was
	published, in this person's time zone: the time because two posts can share a day,
	and someone who moves by heading must tell them apart. The heading is at level 2, as
	on the website, where SceneTell starts the headings in a body at level 3. The page's
	own name is the window's title, which NVDA reads first, so no heading says it again.
	A link to a page of SceneTell's own gets its server, because NVDA's window opens only
	whole addresses.
	"""
	import html
	import re

	if not posts:
		# Translators: Shown in the What's new window when SceneTell has published nothing yet.
		nothing = _("No announcements yet.")
		return f"<p>{html.escape(nothing)}</p>"
	server = f'href="{html.escape(baseUrl)}/'
	parts: list[str] = []
	for post in posts:
		published = str(post.get("published_at") or "")
		heading = feedback.dateTime(published) or published
		body = re.sub('href="/(?!/)', lambda found: server, str(post.get("body_html") or ""))
		parts.append(f"<h2>{html.escape(heading)}</h2>\n{body}")
	return "\n".join(parts)


def _showNews(page: str) -> None:
	"""Show the news. Main thread.

	NVDA cleans the page first. It keeps headings, lists and links, and takes out whatever
	could do more than be read. A link opens in the person's browser.
	"""
	import ui

	# Translators: The title of the window with SceneTell's news, which is the name of the website's page.
	ui.browseableMessage(page, _("What's new"), isHtml=True, closeButton=True, copyButton=True)


def _showText(text: str, title: str) -> None:
	import ui

	ui.browseableMessage(text, title, closeButton=True, copyButton=True)


def priceText(cost: int, balance: int | None, revision: bool) -> str:
	"""The price of a dispatch paid for with credits, in a sentence or two."""
	if cost == 0:
		# Translators: Said when a run costs nothing.
		return _("It's free.")
	if revision:
		# Translators: The price of a revision once the plan's are used up. {price} is a number of credits.
		text = _("You have no revisions left, so this revision costs {price}.")
	else:
		# Translators: The price of a run. {price} is a number of credits.
		text = _("It costs {price}.")
	text = text.format(price=feedback.credits(cost))
	if balance is not None:
		# Translators: The user's balance. {balance} is a number of credits.
		text += " " + _("Your balance is {balance}.").format(balance=feedback.credits(balance))
		if balance < cost:
			# Translators: Said when the balance is short. The run waits until credits are bought.
			text += " " + _("That's short, so it will wait until you buy credits.")
	return text


def fileNames() -> dict[str, str]:
	"""What the web app names each kind of file, with {job} for the job's name."""
	return {
		# Translators: A downloaded file's name. {job} is the job's name.
		"final_video": _("{job} described video"),
		# Translators: A downloaded file's name. {job} is the job's name.
		"mixed_audio": _("{job} audio-only version"),
		# Translators: A downloaded file's name. {job} is the job's name.
		"narration_audio": _("{job} description audio"),
		# Translators: A downloaded file's name. {job} is the job's name.
		"script": _("{job} description script with timestamps"),
		# Translators: A downloaded file's name. {job} is the job's name.
		"script_untimed": _("{job} description script without timestamps"),
		# Translators: A downloaded file's name. {job} is the job's name.
		"enhanced_transcript": _("{job} enhanced transcript"),
	}


def saveErrorText(error: OSError, folder: str) -> str:
	"""What to say when a download could not be written into `folder`: what the matter was, and what helps."""
	name = os.path.basename(folder) or folder
	# Windows' own numbers for a full disk.
	if error.errno == errno.ENOSPC or getattr(error, "winerror", None) in (39, 112):
		# Translators: Spoken when a download can't be saved because the disk is full. {folder} is the
		# folder's name.
		text = _(
			"The disk is full, so the download was not saved in {folder}. Free some space and try again."
		)
		return text.format(folder=name)
	if isinstance(error, PermissionError):
		# Translators: Spoken when Windows refuses to save a download where it should go. {folder} is
		# the folder's name.
		text = _(
			"Windows did not let SceneTell save in {folder}. Choose another download folder in SceneTell's "
			"settings and try again."
		)
		return text.format(folder=name)
	# Translators: Spoken when a download can't be saved for a reason the add-on has no words for.
	# {folder} is the folder's name, and {reason} what Windows said was wrong.
	return _("The download could not be saved in {folder}. Windows said: {reason}").format(
		folder=name, reason=error.strerror or str(error)
	)


def describeChanges(changes: list[Change], billing: Mapping[str, Any] | None = None) -> list[str]:
	"""What to say about jobs that moved, one sentence for each kind of change, then why.

	The reasons are the ones the job's page on the website gives (`ui.jobWords`): why a
	job failed or its upload was refused, a finished job's warnings, and what a job that
	waits for credits costs. `billing` is the billing summary, for that last one.
	"""
	from .ui import jobWords

	texts: list[str] = []
	ready = [ch for ch in changes if ch.kind == READY]
	if len(ready) == 1:
		# Translators: Spoken when a job finishes. {job} is its name.
		text = _("SceneTell: {job} is ready.").format(job=media.jobStem(ready[0].name))
		warnings = ready[0].warnings
		if len(warnings) == 1:
			text += " " + jobWords.warningText(warnings[0])
		elif warnings:
			# Translators: Said after a job is ready, when parts of it were described less well than
			# usual. {n} is how many warnings it has, 2 or more. Details is a button in the Jobs and
			# downloads window.
			text += " " + _("It has {n} warnings. Details, in Jobs and downloads, lists them.").format(
				n=len(warnings)
			)
		texts.append(text)
	elif ready:
		# Translators: Spoken when several jobs finish at once.
		texts.append(_("SceneTell: {n} jobs are ready.").format(n=len(ready)))
	for ch in changes:
		job = media.jobStem(ch.name)
		if ch.kind == FAILED:
			# Translators: Spoken when SceneTell could not describe a job. Why follows, when SceneTell says.
			text = _("SceneTell couldn't describe {job}.").format(job=job)
			texts.append(
				f"{text} {jobWords.failureReason(ch.code)}" if jobWords.knowsFailure(ch.code) else text
			)
		elif ch.kind == MEDIA_FAILED and ch.code == jobstate.INTAKE_FAILED:
			# The check failed on SceneTell's side. The file is not to blame, and nothing needs doing.
			# Translators: Spoken about a job, when something happened that is not the person's to fix.
			# {job} is the job's name and {what} SceneTell's sentence about it.
			texts.append(_("{job}: {what}").format(job=job, what=jobWords.uploadReason(ch.code)))
		elif ch.kind == MEDIA_FAILED:
			reason = jobWords.intakeReasons().get(ch.code)
			# Translators: Spoken when SceneTell refused an uploaded video. Why follows.
			text = _("SceneTell couldn't use {job}.").format(job=job)
			# Translators: Said of an uploaded video that was refused, when SceneTell gives no reason
			# this version knows.
			texts.append(f"{text} {reason or _('The upload could not be processed. Please try again.')}")
		elif ch.kind == AWAITING_CREDITS:
			# Translators: Spoken when a job is waiting for the user to buy credits.
			text = _("{job} is waiting for credits.").format(job=job)
			numbers = jobWords.waitingText(billing, ch.jobId)
			texts.append(f"{text} {numbers}" if numbers else text)
	return texts


_app: App | None = None


def get() -> App:
	global _app
	if _app is None:
		_app = App()
	return _app


# Where a portable copy of NVDA keeps the image histories, in its configuration folder.
PORTABLE_HISTORY = ("sceneTell", "imageHistory")


def historyFolder() -> str | None:
	"""Where this copy of NVDA keeps the image histories. None is the Windows user's own files on this PC.

	An installed copy keeps them out of NVDA's configuration folder, which NVDA copies to the
	sign-in screen's profile. A portable copy has no such profile. It keeps everything that is
	the person's in its configuration folder, which is `userConfig` beside the program, as NVDA
	itself keeps its add-ons, profiles and dictionaries. So the histories are there too, and go
	where the copy goes.
	"""
	import config

	if config.isInstalledCopy() or config.isAppX:
		return None
	return configHistoryFolder()


def configHistoryFolder() -> str:
	"""The place for image histories in NVDA's configuration folder, which a portable copy uses."""
	from NVDAState import WritePaths

	# NVDA's own name for the folder that its add-ons, profiles and dictionaries are in.
	return os.path.join(WritePaths.configDir, *PORTABLE_HISTORY)


def shutdown() -> None:
	global _app
	if _app is not None:
		_app.terminate()
		_app = None


__all__ = ["App", "SignedOut", "background", "get", "historyFolder", "shutdown"]
