"""The background check for finished jobs.

One daemon thread, asleep almost always. It looks at the job list every few minutes
while a job is moving, and much less often while none is, so an idle add-on costs the
server one small request in a quarter of an hour, and NVDA nothing it would notice. It
does nothing at all until the user is signed in and has the check turned on.

It waits a little after NVDA starts, so it never competes with NVDA's own startup.
A failure backs off, and only a check the user asked for reports one.
"""

from __future__ import annotations

import os
import threading
from collections.abc import Callable

import addonHandler
import NVDAState
from logHandler import log

from . import feedback, settings
from .core import jobstate
from .core.client import Client, SignedOut
from .core.jobstate import Change

addonHandler.initTranslation()

STARTUP_DELAY_S = 20
IDLE_INTERVAL_S = 15 * 60
MAX_BACKOFF_S = 30 * 60


class Watcher:
	def __init__(self, getClient: Callable[[], Client], onChanges: Callable[[list[Change]], None]) -> None:
		self._getClient = getClient
		self._onChanges = onChanges
		self._wake = threading.Event()
		self._stop = threading.Event()
		self._manual = False
		self._active = False
		self._failures = 0
		self._expectActive = False
		self._state = jobstate.StateFile(os.path.join(NVDAState.WritePaths.configDir, "sceneTell-jobs.json"))
		self._thread: threading.Thread | None = None

	@property
	def failures(self) -> int:
		"""Job checks that have failed in a row."""
		return self._failures

	def start(self) -> None:
		if self._thread is None:
			self._thread = threading.Thread(target=self._run, name="SceneTell watcher", daemon=True)
			self._thread.start()

	def stop(self) -> None:
		self._stop.set()
		self._wake.set()

	def wake(self) -> None:
		"""Look again now, quietly. Used after settings change or sign-in."""
		self._wake.set()

	def checkNow(self) -> None:
		"""Look now, and say so even when nothing is new."""
		self._manual = True
		self._wake.set()

	def expectActivity(self) -> None:
		"""A job was just submitted: check at the short interval until it settles."""
		self._expectActive = True
		self._wake.set()

	def _interval(self) -> float:
		if self._failures:
			return min(MAX_BACKOFF_S, 60 * 2**self._failures)
		if self._active or self._expectActive:
			return 60 * int(settings.conf()["watchMinutes"])
		return IDLE_INTERVAL_S

	def _run(self) -> None:
		if self._stop.wait(STARTUP_DELAY_S):
			return
		while not self._stop.is_set():
			manual, self._manual = self._manual, False
			try:
				self._check(manual)
			except Exception:
				feedback.problem("SceneTell: watcher failed", level=log.ERROR)
			self._wake.wait(self._interval())
			self._wake.clear()

	def _check(self, manual: bool) -> None:
		if not manual and not settings.conf()["watch"]:
			return
		client = self._getClient()
		if not client.signedIn():
			if manual:
				feedback.reportError(SignedOut())
			return
		try:
			jobs = client.jobs()
			# After signing in as someone else, or leaving an organization, the jobs are others.
			# They are compared with their own last look, so old ones aren't announced as new.
			lookedAt = f"{client.host} {client.organization()}"
		except Exception as e:
			self._failures += 1
			feedback.problem(f"SceneTell: job check failed ({self._failures} in a row): {e}", exc_info=False)
			if manual:
				feedback.reportError(e)
			return
		self._failures = 0
		previous = self._state.load(lookedAt)
		changes, current = jobstate.diff(previous, jobs)
		self._active = jobstate.anyActive(jobs)
		if not self._active:
			self._expectActive = False
		try:
			self._state.save(lookedAt, current)
		except OSError:
			feedback.problem("SceneTell: could not save job states")
		if changes:
			self._onChanges(changes)
		elif manual:
			if self._active:
				# Translators: Spoken after a check the user asked for, when jobs are still in progress.
				feedback.speak(_("No SceneTell jobs have finished yet. SceneTell is still working."))
			else:
				# Translators: Spoken after a check the user asked for, when nothing is new.
				feedback.speak(_("No new SceneTell jobs have finished."))
