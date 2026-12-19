"""Jobs and downloads: its words, when the count of jobs is said, and where downloads are saved.

Also what is said of a job and its runs in the website's words, what the Details window
and the revision window are given, and the image history's count.

NVDA and wx are stand-ins here, so no window is made and nothing is spoken. The words,
the app's download and the files it saves are the real ones, and SceneTell is a fake.
"""

from __future__ import annotations

import builtins
import datetime
import errno
import importlib
import os
import sys
import tempfile
import types
import unittest
from collections.abc import Callable
from typing import Any
from unittest import mock

ADDON = os.path.join(os.path.dirname(__file__), "..", "..", "addon", "globalPlugins", "sceneTell")

# The modules the app and its windows import from NVDA, and those of the add-on's own that need more of NVDA
# than words.
STAND_INS = (
	"addonHandler",
	"api",
	"wx",
	"gui",
	"winUser",
	"winKernel",
	"logHandler",
	"nvwave",
	"queueHandler",
	"ui",
	"languageHandler",
	"config",
	"speech",
)
OWN_STAND_INS = ("settings", "explorer", "screen", "clipboard", "watcher")

patches: list[Any] = []
app: Any = None
jobs: Any = None
words: Any = None
history: Any = None
windows: Any = None
transport: Any = None

INITIAL, REVISION = "pipeline_v1", "pipeline_v1_revision"
# Windows' flag for a date written out, as NVDA names it.
DATE_LONGDATE = 2


def dateFormat(locale: Any, flags: int, moment: datetime.datetime, form: Any) -> str:
	"""Windows' date, the same on every PC: in UTC, and in one way of writing it."""
	moment = moment.astimezone(datetime.timezone.utc)
	return moment.strftime("%B %d, %Y" if flags == DATE_LONGDATE else "%m/%d/%Y")


def timeFormat(locale: Any, flags: int, moment: datetime.datetime, form: Any) -> str:
	return moment.astimezone(datetime.timezone.utc).strftime("%I:%M %p")


def setUpModule() -> None:
	"""Import the app and the jobs window as NVDA does, as parts of a package, with the stand-ins in place."""
	global app, jobs, words, history, windows, transport
	package = types.ModuleType("sceneTell")
	package.__path__ = [os.path.abspath(ADDON)]  # type: ignore[attr-defined]
	modules: dict[str, Any] = {"sceneTell": package}
	modules |= {name: mock.MagicMock() for name in STAND_INS}
	# NVDA's configuration folder: one that is not there, so that nothing is ever found in it.
	nowhere = os.path.join(tempfile.gettempdir(), "sceneTell-test-no-such-configuration")
	modules["NVDAState"] = types.SimpleNamespace(WritePaths=types.SimpleNamespace(configDir=nowhere))
	modules |= {f"sceneTell.{name}": mock.MagicMock() for name in OWN_STAND_INS}
	modules["languageHandler"].getLanguage.return_value = "en"
	modules["winKernel"].DATE_LONGDATE = DATE_LONGDATE
	modules["winKernel"].GetDateFormatEx.side_effect = dateFormat
	modules["winKernel"].GetTimeFormatEx.side_effect = timeFormat
	patches.append(mock.patch.dict(sys.modules, modules))
	# NVDA's translation functions, in English.
	patches.append(mock.patch.object(builtins, "_", lambda text: text, create=True))
	patches.append(
		mock.patch.object(builtins, "ngettext", lambda one, many, n: one if n == 1 else many, create=True)
	)
	for patch in patches:
		patch.start()
	app = importlib.import_module("sceneTell.app")
	windows = importlib.import_module("sceneTell.ui")
	jobs = importlib.import_module("sceneTell.ui.jobsDialog")
	words = importlib.import_module("sceneTell.ui.jobWords")
	history = importlib.import_module("sceneTell.ui.imageHistory")
	transport = importlib.import_module("sceneTell.core.transport")


def tearDownModule() -> None:
	while patches:
		patches.pop().stop()


def job(
	jobId: str, name: str, state: str = "complete", mediaState: str = "ready", **more: Any
) -> dict[str, Any]:
	return {"job_id": jobId, "name": name, "state": state, "media_state": mediaState, **more}


def run(runId: str, state: str = "complete", pipeline: str = INITIAL, **more: Any) -> dict[str, Any]:
	"""A run as a job's detail lists it."""
	return {
		"run_id": runId,
		"state": state,
		"pipeline": pipeline,
		"revisable": True,
		"parent_run_id": None,
		"failure_code": None,
		"warnings": [],
		"params": {},
		"outputs": [],
		"created_at": "2026-12-01T15:05:00+00:00",
		**more,
	}


def outputs(runId: str, *kinds: str) -> list[dict[str, Any]]:
	return [{"output_id": f"{runId}-{kind}", "kind": kind, "download_allowed": True} for kind in kinds]


def billing(**more: Any) -> dict[str, Any]:
	"""The billing summary of an organization on a plan, with 500 credits and nothing waiting."""
	return {
		"balances": {"describe_video": 500, "revision": 3},
		"expiring": [],
		"plan": {"name": "Standard"},
		"waiting": [],
		"pending_uploads": [],
		"waiting_shortfall_credits": 0,
		**more,
	}


class WordsTests(unittest.TestCase):
	def test_the_download_button_says_how_many_files_it_downloads(self) -> None:
		self.assertEqual(jobs.downloadLabel(1), "&Download 1 file")
		self.assertEqual(jobs.downloadLabel(2), "&Download 2 files")
		self.assertEqual(jobs.downloadLabel(6), "&Download 6 files")
		self.assertEqual(jobs.downloadLabel(0), "&Download", "with nothing checked it is unavailable")

	def test_the_count_is_in_the_words_of_the_websites_job_list(self) -> None:
		for shown, total, narrowed, unmatched, text in (
			(12, 12, False, "", "All 12 jobs shown."),
			(1, 1, False, "", "1 job shown."),
			(3, 12, True, "", "3 of 12 jobs shown."),
			(12, 12, True, "", "12 of 12 jobs shown."),
			(1, 1, True, "", "1 of 1 job shown."),
			(0, 12, True, "", "0 of 12 jobs shown."),
			(0, 12, True, "zebra", "No job names contain \u201czebra\u201d."),
			(0, 0, False, "", "No jobs yet."),
			(0, 0, True, "zebra", "No jobs yet."),
		):
			with self.subTest(text=text):
				self.assertEqual(jobs.countText(shown, total, narrowed, unmatched), text)

	def test_a_job_and_its_state(self) -> None:
		self.assertEqual(jobs.stateText(job("1", "clip.mp4")), "clip: ready.")
		self.assertEqual(
			jobs.stateText(job("1", "My talk", "awaiting_credits")), "My talk: waiting for credits."
		)

	def test_a_refused_upload_is_said_with_the_websites_reason(self) -> None:
		refused = job("1", "clip.mp4", "new", "failed", media_error="no_video")
		self.assertEqual(
			jobs.stateText(refused),
			"clip: couldn't be read. We couldn't use this upload. This file has no video. Please upload a "
			"video file.",
		)
		self.assertEqual(
			jobs.stateText(job("1", "clip.mp4", "new", "failed", media_error="a_new_code")),
			"clip: couldn't be read. We couldn't use this upload. The upload could not be processed. "
			"Please try again.",
		)

	def test_an_upload_check_that_failed_at_scenetell_does_not_blame_the_file(self) -> None:
		ours = job("1", "clip.mp4", "new", "failed", media_error="intake_failed")
		self.assertEqual(words.stateLabel(ours), "delayed, SceneTell is on it")
		self.assertEqual(
			jobs.stateText(ours),
			"clip: delayed, SceneTell is on it. Something went wrong on our side while checking your "
			"upload. We're looking into it; there's nothing you need to do, and the description will start "
			"once it's sorted.",
		)

	def test_refresh_says_what_changed(self) -> None:
		count = "All 3 jobs shown."
		before = [job("1", "clip.mp4", "running"), job("2", "intro.mov", "running"), job("3", "old.mp4")]
		for after, text in (
			([job("1", "clip.mp4"), *before[1:]], "clip: ready."),
			([job("1", "clip.mp4"), job("2", "intro.mov", "failed"), before[2]], "2 jobs changed."),
			([job("4", "new.mp4", "new", "pending"), *before], "1 new job."),
			([job("4", "new.mp4"), job("5", "newer.mp4"), *before], "2 new jobs."),
			(before[:2], "1 job is no longer here."),
			(before[:1], "2 jobs are no longer here."),
			(
				[job("4", "new.mp4"), job("1", "clip.mp4", "awaiting_credits")],
				"1 new job. clip: waiting for credits. 2 jobs are no longer here.",
			),
		):
			with self.subTest(text=text):
				self.assertEqual(jobs.refreshText(before, after, count), text)

	def test_refresh_says_how_many_jobs_the_list_shows_when_nothing_changed(self) -> None:
		before = [job("1", "clip.mp4"), job("2", "intro.mov", "running")]
		same = [dict(j) for j in before]
		self.assertEqual(jobs.refreshText(before, same, "All 2 jobs shown."), "No changes. All 2 jobs shown.")
		self.assertEqual(
			jobs.refreshText(before, same, "1 of 2 jobs shown."), "No changes. 1 of 2 jobs shown."
		)

	def test_refresh_says_only_the_count_of_jobs_that_it_is_the_first_to_load(self) -> None:
		after = [job("1", "clip.mp4"), job("2", "intro.mov", "running")]
		self.assertEqual(jobs.refreshText(None, after, "All 2 jobs shown."), "All 2 jobs shown.")
		self.assertEqual(jobs.refreshText([], [], "No jobs yet."), "No jobs yet.")
		self.assertEqual(jobs.refreshText(after, [], "No jobs yet."), "No jobs yet.")


class ReasonTests(unittest.TestCase):
	"""What is said of a job that failed, was refused, waits, or came out less well than usual."""

	def test_a_failed_job_is_said_with_its_reason_once_its_detail_is_known(self) -> None:
		failed = job("1", "clip.mp4", "failed")
		self.assertEqual(words.jobText(failed), "clip: failed.", "the list of jobs has no reason")
		for code, reason in (
			(
				"content_blocked",
				"The video's content was refused by our vision models, so no description could be produced.",
			),
			(
				"media_duration_mismatch",
				"The file's reported length doesn't match its actual content. Re-export the video and upload "
				"it again.",
			),
			("unsupported_format", "We don't support this file's format."),
			("a_new_code", "This run could not be completed."),
			(None, "This run could not be completed."),
		):
			with self.subTest(code=code):
				detail = {"runs": [run("r1", "failed", failure_code=code)]}
				self.assertEqual(words.jobText(failed, detail), f"clip: failed. {reason}")

	def test_a_run_that_is_not_the_persons_to_fix_is_said_in_the_websites_words(self) -> None:
		for state, said in (
			(
				"stuck",
				"clip: delayed, SceneTell is on it. Something went wrong on our side. Support has been "
				"notified and will fix this job as soon as possible. We will reach out if we need more "
				"information.",
			),
			("withdrawn", "clip: withdrawn. Cancelled before it started. Nothing was charged."),
			(
				"cancelled",
				"clip: cancelled. This run was cancelled by our team. This video can't be run again; contact "
				"us if you have questions.",
			),
		):
			with self.subTest(state=state):
				self.assertEqual(words.jobText(job("1", "clip.mp4", state)), said)

	def test_a_job_that_waits_for_credits_is_said_with_the_credits_pages_numbers(self) -> None:
		waiting = job("1", "clip.mp4", "awaiting_credits")
		entry = {"run_id": "r1", "job_id": "1", "credits": 1200, "credit_type": "describe_video"}
		for summary, said in (
			(
				billing(waiting=[entry], waiting_shortfall_credits=700),
				"This run costs 1,200 credits and you have 500. It starts on its own as soon as you have "
				"enough; its settings are fixed. You need 700 more credits to start it.",
			),
			(
				billing(waiting=[entry, dict(entry, job_id="2")], waiting_shortfall_credits=1900),
				"This run costs 1,200 credits and you have 500. It starts on its own as soon as you have "
				"enough; its settings are fixed. You need 1,900 more credits to start it and the other runs "
				"waiting.",
			),
			(
				billing(waiting=[entry], balances={"describe_video": 1500}),
				"This run costs 1,200 credits and you have 1,500. It starts on its own as soon as you have "
				"enough; its settings are fixed. You have enough credits now; it will start in a few seconds.",
			),
			(None, "It starts on its own as soon as you have enough."),
			(billing(), "It starts on its own as soon as you have enough."),
		):
			with self.subTest(said=said):
				self.assertEqual(words.jobText(waiting, None, summary), f"clip: waiting for credits. {said}")

	def test_a_warning_says_where_in_the_video_and_what(self) -> None:
		for code, text in (
			("visual_unavailable", "We could not extract visual information for this time range."),
			("visual_degraded", "Visual description for this time range may be less detailed than usual."),
			(
				"media_duration_adjusted",
				"The file's reported length differed from its content; we used the actual length.",
			),
			(
				"captions_unreadable",
				"We couldn't read the closed caption track you chose, so its captions aren't read aloud.",
			),
			("a_new_code", "Something in this time range did not go as usual."),
		):
			with self.subTest(code=code):
				warning = {"code": code, "start_s": 65.2, "end_s": 3725}
				self.assertEqual(words.warningText(warning), f"From 1:05 to 62:05: {text}")

	def test_runs_are_named_as_on_the_website(self) -> None:
		runs = [
			run("r5", "running", REVISION),
			run("r4", "failed", REVISION),
			run("r3", pipeline="something_new"),
			run("r2", pipeline=INITIAL),
			run("r1", "withdrawn"),
		]
		names = app.jobstate.runNames(runs)
		self.assertEqual(
			[words.runTitle(names[r["run_id"]]) for r in runs],
			["Revision 2", "Revision 1", "Run 1", "Initial draft 2", "Initial draft"],
		)
		self.assertEqual(
			[words.runInline(names[r["run_id"]]) for r in runs],
			["revision 2", "revision 1", "run 1", "initial draft 2", "the initial draft"],
		)

	def test_a_time_is_written_as_the_persons_windows_writes_it(self) -> None:
		self.assertEqual(words.when("2026-12-01T15:04:59+00:00"), "12/01/2026 03:04 PM")
		self.assertEqual(words.day("2026-12-31T00:00:00+00:00"), "December 31, 2026")
		self.assertEqual(words.when("not a time"), "")


class DetailsTests(unittest.TestCase):
	"""What the Details window says: everything the job's page on the website tells."""

	maxDiff = None

	VOICES = [
		{"voice_id": "wendell", "display_name": "Wendell", "language": {"language": "en", "name": "English"}},
	]

	REPORT = {
		"version": 1,
		"request": "Name Amy at 03:31.",
		"items": [
			{
				"id": 1,
				"text": "Name Amy",
				"outcome": "done",
				"reason": "Named her.",
				"start_s": 211,
				"end_s": 220,
			},
			{
				"id": 2,
				"text": "Call the dog Biscuit",
				"outcome": "skipped",
				"reason": "No dog.",
				"whole": True,
			},
			{"id": 3, "text": "More", "outcome": "dropped", "reason": ""},
		],
	}

	@staticmethod
	def detail() -> dict[str, Any]:
		return {
			"job_id": "1",
			"name": "clip.mp4",
			"state": "complete",
			"media_state": "ready",
			"original_filename": "clip.mp4",
			"media_duration": 125.0,
			"created_at": "2026-12-01T15:04:00+00:00",
			"params": {
				"speech.voice": "wendell",
				"content.adult": "off",
				"speech.overlap": "auto",
				"output.audio_format": "m4a",
				"description.instructions": "Call the dog Biscuit.",
			},
			"runs": [
				run(
					"r2",
					pipeline=REVISION,
					parent_run_id="r1",
					params={"revision.text": "Name Amy at 03:31."},
					warnings=[{"code": "visual_degraded", "start_s": 65, "end_s": 130}],
					outputs=outputs("r2", "final_video", "revision_report"),
					created_at="2026-12-02T10:30:00+00:00",
				),
				run("r1"),
			],
		}

	def test_the_newest_run_comes_first_then_the_job_its_settings_and_earlier_runs(self) -> None:
		text = words.detailsText(self.detail(), self.VOICES, {"r2": self.REPORT})
		self.assertEqual(
			text.split("\n"),
			[
				"Latest run: Revision 1",
				"State: ready",
				"Started: 12/02/2026 10:30 AM",
				"Based on: the initial draft",
				"Warnings",
				"From 1:05 to 2:10: Visual description for this time range may be less detailed than usual.",
				"Your input",
				"Revision instructions: Name Amy at 03:31.",
				"Revision report",
				"What was asked for, and what was done about each item.",
				"Revision item: Name Amy (3:31 to 3:40)",
				"Resolution: Done. Named her.",
				"Revision item: Call the dog Biscuit (Whole video)",
				"Resolution: Not done. No dog.",
				"Revision item: More",
				"Resolution: Not attempted: this run had more items than it could work.",
				"",
				"Job details",
				"Original file: clip.mp4",
				"Duration: 2 minutes 5 seconds",
				"Created: 12/01/2026 03:04 PM",
				"",
				"Job settings",
				"Voice: Wendell",
				"Audio track: Track 1",
				"Closed captions: Not read aloud",
				"Speaker names and sounds in captions: Left out",
				"Adult content: Off",
				"Describing over speech: Automatic",
				"Audio download format: M4A",
				"Description instructions: Call the dog Biscuit.",
				"",
				"Earlier runs",
				"",
				"Initial draft",
				"State: ready",
				"Started: 12/01/2026 03:05 PM",
			],
		)

	def test_a_report_that_could_not_be_loaded_says_so(self) -> None:
		text = words.detailsText(self.detail(), self.VOICES, {"r2": None})
		self.assertIn("Revision report\nCouldn't load the report.\n\nJob details", text)

	def test_a_failed_run_has_its_reason_and_a_waiting_one_its_numbers(self) -> None:
		detail = self.detail()
		detail["runs"] = [run("r1", "failed", failure_code="content_blocked")]
		text = words.detailsText(detail, None)
		self.assertTrue(
			text.startswith(
				"Latest run: Initial draft\nState: failed\nStarted: 12/01/2026 03:05 PM\n"
				"The video's content was refused by our vision models, so no description could be produced."
				"\n\nJob details"
			),
			text,
		)
		self.assertIn("Voice: wendell", text, "without the voices' names, the voice is its id")
		detail["runs"] = [run("r1", "awaiting_credits")]
		entry = {"run_id": "r1", "job_id": "1", "credits": 1200}
		text = words.detailsText(detail, None, None, billing(waiting=[entry], waiting_shortfall_credits=700))
		self.assertIn(
			"State: waiting for credits\nStarted: 12/01/2026 03:05 PM\nWaiting for credits. It starts on its "
			"own as soon as you have enough.\n\nJob details",
			words.detailsText(detail, None),
			"without the billing summary, the website's sentence about waiting",
		)
		self.assertIn(
			"State: waiting for credits\nStarted: 12/01/2026 03:05 PM\nThis run costs 1,200 credits and you "
			"have 500. It starts on its own as soon as you have enough; its settings are fixed. You need 700 "
			"more credits to start it.",
			text,
		)

	def test_a_job_with_no_run_says_how_its_upload_stands(self) -> None:
		detail = dict(self.detail(), runs=[], state="new", media_state="failed", media_error="media_too_long")
		self.assertTrue(
			words.detailsText(detail, self.VOICES).startswith(
				"State: couldn't be read\nWe couldn't use this upload. This video is longer than 3 hours, "
				"which is the most we accept. Please upload a shorter one.\n\nJob details"
			)
		)
		detail = dict(self.detail(), runs=[], state="new", media_state="pending")
		self.assertTrue(
			words.detailsText(detail, self.VOICES).startswith(
				"State: checking the upload\nWe're checking your upload. This usually takes a few seconds; "
				"large files can take longer."
			)
		)

	def test_settings_are_read_back_as_on_the_website(self) -> None:
		voices = [
			*self.VOICES,
			{
				"voice_id": "luz",
				"display_name": "Luz",
				"language": {
					"language": "es",
					"name": "Spanish",
					"native_name": "Espa\u00f1ol",
					"beta": True,
				},
			},
		]
		params = {
			"speech.voice": "luz",
			"source.audio_track": "2",
			"source.captions": "track",
			"source.caption_track": "1",
			"source.clean_captions": "false",
			"content.adult": "on",
			"speech.overlap": "talk_over",
			"output.audio_format": "mp3",
		}
		self.assertEqual(
			words.settingsLines(params, voices),
			[
				"Language: Espa\u00f1ol (Spanish, beta)",
				"Voice: Luz",
				"Audio track: Track 3",
				"Closed captions: Track 2",
				"Speaker names and sounds in captions: Read aloud",
				"Adult content: On",
				"Describing over speech: Talk over",
				"Audio download format: MP3",
				"Description instructions: None",
			],
		)
		self.assertIn("Closed captions: Automatic", words.settingsLines({"source.captions": "auto"}, voices))


class RevisionWordsTests(unittest.TestCase):
	"""What the revision window says before the person writes."""

	def test_what_a_revision_uses(self) -> None:
		soon = {"credit_type": "revision", "credits": 2, "expires_at": "2026-12-31T00:00:00+00:00"}
		for left, soonest, said in (
			(3, None, "This uses 1 of your 3 revisions."),
			(1, None, "This uses your last revision."),
			(3, soon, "This uses 1 of your 3 revisions. 2 of them expire on December 31, 2026."),
			(
				3,
				dict(soon, credits=1),
				"This uses 1 of your 3 revisions. 1 of them expires on December 31, 2026.",
			),
			(1, dict(soon, credits=1), "This uses your last revision. It expires on December 31, 2026."),
			(
				0,
				None,
				"You have no revisions left, so a revision costs 200 credits, whatever the length of the "
				"video.",
			),
		):
			with self.subTest(said=said):
				self.assertEqual(words.revisionUse(left, soonest), said)

	def test_the_revisions_that_expire_soonest_are_found_among_other_credits(self) -> None:
		expiring = [
			{"credit_type": "describe_video", "credits": 500, "expires_at": "2026-12-20T00:00:00+00:00"},
			{"credit_type": "revision", "credits": 2, "expires_at": "2026-12-31T00:00:00+00:00"},
			{"credit_type": "revision", "credits": 1, "expires_at": "2027-01-31T00:00:00+00:00"},
		]
		self.assertEqual(words.soonestRevisions(billing(expiring=expiring)), expiring[1])
		self.assertIsNone(words.soonestRevisions(billing()))
		self.assertIsNone(words.soonestRevisions(None))

	def test_the_directions_are_the_websites(self) -> None:
		text = words.revisionDirections(3)
		self.assertTrue(
			text.startswith(
				"Revise the description of your video. Tell us which run and what you want changed, and we "
				"will do it. Use timestamps like 03:31 to refer to moments in the video"
			)
		)
		self.assertIn("always enter them as mm:ss or hh:mm:ss.", text)
		self.assertIn(
			"You have 3 revisions. A revision uses one, whatever the length of the video. When you have none "
			"left, a revision costs 200 credits.",
			text,
		)
		self.assertIn('Throughout the video, call the dog Biscuit instead of "the dog".', text)
		self.assertNotIn("Your newest run is already chosen", text, "only where there is a choice of run")
		self.assertIn("Your newest run is already chosen", words.revisionDirections(3, several=True))
		self.assertIn("You have 1 revision. A revision uses one", words.revisionDirections(1))
		self.assertIn(
			"You have no revisions left, so a revision costs 200 credits", words.revisionDirections(0)
		)
		without = words.revisionDirections(0, withoutPlan=True)
		self.assertTrue(without.startswith("With a plan, you can revise the description of your video."))
		self.assertIn("With a plan, you get revisions every month.", without)


class HistoryCountTests(unittest.TestCase):
	def test_the_image_historys_count_is_in_the_pattern_of_the_jobs(self) -> None:
		for shown, total, typed, text in (
			(12, 12, "", "All 12 images shown."),
			(1, 1, "", "1 image shown."),
			(3, 12, "cat", "3 of 12 images shown."),
			(1, 1, "cat", "1 of 1 image shown."),
			(0, 12, "zebra", "No images contain \u201czebra\u201d."),
			(0, 0, "", "No images described yet."),
			(0, 0, "zebra", "No images described yet."),
		):
			with self.subTest(text=text):
				self.assertEqual(history.countText(shown, total, typed), text)


class Timer:
	"""wx.CallLater, as far as the count needs it. `fire` is the time running out."""

	def __init__(self, ms: int, fire: Callable[[], None]) -> None:
		self.ms = ms
		self.fire = fire
		self.starts = 1

	def Start(self, ms: int) -> None:
		self.ms = ms
		self.starts += 1


class SettledTests(unittest.TestCase):
	"""`ui.Settled`, which says a list's count once the field that narrows the list has been still."""

	def setUp(self) -> None:
		self.said: list[str] = []
		self.timers: list[Timer] = []
		patch = mock.patch.object(windows.wx, "CallLater", self.callLater)
		patch.start()
		self.addCleanup(patch.stop)
		self.window = mock.MagicMock()
		self.count = windows.Settled(self.window, self.said.append)
		self.count.know("All 6 jobs shown.")

	def callLater(self, ms: int, fn: Callable[[], None]) -> Timer:
		self.timers.append(Timer(ms, fn))
		return self.timers[-1]

	def test_a_word_typed_gets_one_count_once_the_field_is_still(self) -> None:
		for count in ("4 of 6 jobs shown.", "2 of 6 jobs shown.", "1 of 6 jobs shown."):
			self.count.tell(count)
			self.assertEqual(self.said, [], "nothing is said while the person types")
		[timer] = self.timers
		self.assertEqual((timer.ms, timer.starts), (windows.SETTLE_MS, 3), "each key starts the wait again")
		self.assertEqual(windows.SETTLE_MS, 200, "the wait of the website's job list")
		timer.fire()
		self.assertEqual(self.said, ["1 of 6 jobs shown."])

	def test_a_count_that_comes_out_the_same_is_not_said_again(self) -> None:
		self.count.tell("2 of 6 jobs shown.")
		[timer] = self.timers
		timer.fire()
		self.count.tell("2 of 6 jobs shown.")
		timer.fire()
		self.assertEqual(self.said, ["2 of 6 jobs shown."])
		self.count.tell("All 6 jobs shown.")
		timer.fire()
		self.assertEqual(self.said, ["2 of 6 jobs shown.", "All 6 jobs shown."])

	def test_typing_that_leaves_the_list_as_it_was_says_nothing(self) -> None:
		self.count.tell("3 of 6 jobs shown.")
		self.count.tell("All 6 jobs shown.")
		self.timers[0].fire()
		self.assertEqual(self.said, [])

	def test_a_list_that_changes_by_itself_says_nothing(self) -> None:
		self.count.know("All 7 jobs shown.")
		self.assertEqual((self.said, self.timers), ([], []))
		self.count.tell("All 7 jobs shown.")
		self.timers[0].fire()
		self.assertEqual(self.said, [], "the person could read that count already")

	def test_the_count_said_is_the_one_the_list_has_when_the_field_is_still(self) -> None:
		self.count.tell("1 of 6 jobs shown.")
		self.count.know("2 of 7 jobs shown.")
		self.timers[0].fire()
		self.assertEqual(self.said, ["2 of 7 jobs shown."])

	def test_nothing_is_said_of_a_window_that_has_closed_or_of_jobs_not_loaded(self) -> None:
		self.count.tell("")
		self.timers[0].fire()
		self.assertEqual(self.said, [], "before the jobs have loaded there is no count")
		self.count.tell("1 of 6 jobs shown.")
		self.window.__bool__.return_value = False
		self.timers[0].fire()
		self.assertEqual(self.said, [])


class FakeSceneTell:
	"""Has jobs with files, and saves a file as SceneTell's client does. `fails` is a kind of file it can't.

	`disk` is what Windows says when a file can't be written. `during` runs while a file
	is on its way, as a second press of Download would. `summary` is the billing summary,
	`billingOn` what the features say of billing, and `reports` the revisions' reports.
	"""

	def __init__(self) -> None:
		self.jobs: dict[str, dict[str, Any]] = {}
		self.fails = ""
		self.disk: OSError | None = None
		self.during: Callable[[], None] | None = None
		self.summary: dict[str, Any] | None = billing()
		self.billingOn = True
		self.reports: dict[str, dict[str, Any]] = {}
		self.asked: list[str] = []
		self.dispatched: list[tuple[Any, ...]] = []

	def add(self, jobId: str, name: str, *kinds: str, locked: tuple[str, ...] = ()) -> None:
		made = [{"output_id": f"{jobId}-{k}", "kind": k, "download_allowed": k not in locked} for k in kinds]
		self.jobs[jobId] = {"job_id": jobId, "name": name, "state": "complete", "outputs": made}

	def job(self, jobId: str) -> dict[str, Any]:
		self.asked.append(f"job {jobId}")
		return self.jobs[jobId]

	def downloadFile(self, file: dict[str, Any], name: str, folder: str) -> str:
		if file["kind"] == self.fails:
			if self.disk is not None:
				raise transport.DiskError(self.disk, os.path.join(folder, name))
			raise transport.TransportError("offline")
		if self.during is not None:
			during, self.during = self.during, None
			during()
		extension = {"final_video": ".mp4", "mixed_audio": ".m4a", "narration_audio": ".m4a"}
		dest = app.media.uniquePath(folder, name + extension.get(file["kind"], ".txt"))
		with open(dest, "wb") as f:
			f.write(file["kind"].encode())
		return dest

	def billing(self) -> dict[str, Any]:
		self.asked.append("billing")
		if self.summary is None:
			raise transport.TransportError("offline")
		return self.summary

	def features(self) -> dict[str, Any]:
		return {"billing": self.billingOn}

	def voices(self) -> list[dict[str, Any]]:
		return list(DetailsTests.VOICES)

	def revisionReport(self, outputId: str) -> dict[str, Any]:
		return self.reports[outputId]

	def quoteJob(self, jobId: str, choices: dict[str, Any]) -> dict[str, Any]:
		return {"cost_credits": 1, "credit_type": "revision", "free_runs_remaining": 3}

	def dispatchJob(self, *args: Any) -> dict[str, Any]:
		self.dispatched.append(args)
		return {"state": "running"}


class AppCase(unittest.TestCase):
	"""The app with a fake SceneTell and a download folder of its own. What it says is in `said`."""

	def setUp(self) -> None:
		folder = tempfile.TemporaryDirectory(prefix="sceneTell-test-")
		self.addCleanup(folder.cleanup)
		self.folder = os.path.join(folder.name, "Downloads")
		os.mkdir(self.folder)
		self.conf: dict[str, Any] = {
			"downloadKinds": ["final_video", "script"],
			"chime": False,
			"announce": True,
			"autoDownload": True,
		}
		self.said: list[str] = []
		for patch in (
			mock.patch.dict(os.environ, {"LOCALAPPDATA": folder.name}),
			mock.patch.object(app.settings, "conf", lambda: self.conf),
			mock.patch.object(app.settings, "downloadFolder", lambda: self.folder),
			mock.patch.object(app.feedback, "speak", lambda text, interrupt=False: self.said.append(text)),
			mock.patch.object(app, "background", self.atOnce),
		):
			patch.start()
			self.addCleanup(patch.stop)
		self.server = FakeSceneTell()
		self.server.add("1", "clip.mp4", "final_video", "mixed_audio", "narration_audio", "script")
		self.app = app.App()
		self.app.client = lambda: self.server

	@staticmethod
	def atOnce(fn: Callable[..., Any], *args: Any, name: str = "", notice: str = "") -> None:
		"""The app's `background`, without the thread: what fails is said, as there."""
		try:
			fn(*args)
		except Exception as e:
			app.feedback.reportError(e)

	def saved(self) -> list[str]:
		"""What is in the download folder, each as its path from there."""
		found: list[str] = []
		for base, _folders, files in os.walk(self.folder):
			found += [
				os.path.relpath(os.path.join(base, name), self.folder).replace("\\", "/") for name in files
			]
		return sorted(found)


class DownloadTests(AppCase):
	"""Where the app saves a job's files, and what it says when it has."""

	def download(self, jobId: str, *kinds: str) -> list[str]:
		"""What is said when these files of a job are downloaded, or with no kinds those the settings choose."""
		self.said.clear()
		self.app.download(jobId, [f"{kind}:{jobId}-{kind}" for kind in kinds] or None)
		return list(self.said)

	def test_a_second_press_does_not_download_the_same_files_twice(self) -> None:
		again: list[str] = []

		def second() -> None:
			self.app.download("1", ["final_video:1-final_video", "script:1-script"])
			again.extend(self.said[1:])

		self.server.during = second
		said = self.download("1", "final_video", "script")
		self.assertEqual(again, ["Still downloading those files for clip."])
		self.assertEqual(said[-1], "Saved 2 files in the folder clip, in Downloads.")
		self.assertEqual(len(self.saved()), 2)
		self.assertEqual(
			self.download("1", "final_video")[-1],
			"Saved 1 file for clip in Downloads.",
			"once it is done, the files can be downloaded again",
		)

	def test_a_second_press_for_other_files_downloads_only_those(self) -> None:
		self.server.during = lambda: self.app.download(
			"1", ["final_video:1-final_video", "mixed_audio:1-mixed_audio"]
		)
		said = self.download("1", "final_video")
		self.assertEqual(
			said,
			[
				"Downloading 1 file for clip.",
				"Downloading 1 file for clip.",
				"Saved 1 file for clip in Downloads.",
				"Saved 1 file for clip in Downloads.",
			],
		)
		self.assertEqual(self.saved(), ["clip audio-only version.m4a", "clip described video.mp4"])

	def test_a_download_that_fails_can_be_asked_for_again(self) -> None:
		self.server.fails = "final_video"
		self.download("1", "final_video")
		self.server.fails = ""
		self.assertEqual(self.download("1", "final_video")[-1], "Saved 1 file for clip in Downloads.")

	def test_a_disk_that_cannot_take_the_file_is_said_as_that(self) -> None:
		self.server.fails = "final_video"
		for error, said in (
			(
				OSError(errno.ENOSPC, "No space left on device"),
				"The disk is full, so the download was not saved in Downloads. Free some space and try again.",
			),
			(
				PermissionError(errno.EACCES, "Permission denied"),
				"Windows did not let SceneTell save in Downloads. Choose another download folder in "
				"SceneTell's settings and try again.",
			),
			(
				OSError(errno.EIO, "The device is not ready"),
				"The download could not be saved in Downloads. Windows said: The device is not ready",
			),
		):
			with self.subTest(said=said):
				self.server.disk = error
				self.assertEqual(self.download("1", "final_video"), ["Downloading 1 file for clip.", said])
		self.assertEqual(self.saved(), [])

	def test_a_full_disk_after_some_files_says_so_and_what_was_saved(self) -> None:
		self.server.fails = "script"
		self.server.disk = OSError(errno.ENOSPC, "No space left on device")
		said = self.download("1", "final_video", "script")
		self.assertEqual(
			said[1:],
			[
				"The disk is full, so the download was not saved in clip. Free some space and try again.",
				"Saved 1 file in the folder clip, in Downloads.",
			],
		)

	def test_a_download_folder_that_cannot_be_made_is_said_as_that(self) -> None:
		with mock.patch.object(app.os, "makedirs", side_effect=PermissionError(errno.EACCES, "Denied")):
			said = self.download("1", "final_video", "script")
		self.assertEqual(
			said,
			[
				"Windows did not let SceneTell save in Downloads. Choose another download folder in "
				"SceneTell's settings and try again."
			],
		)

	def test_an_earlier_runs_files_say_which_run_they_are_from(self) -> None:
		self.server.jobs["1"]["runs"] = [
			run("r2", pipeline=REVISION, outputs=outputs("r2", "final_video", "script")),
			run("r1", outputs=outputs("r1", "final_video", "script")),
		]
		self.said.clear()
		self.app.download("1", ["final_video:r1-final_video", "script:r1-script"], "r1")
		self.assertEqual(self.said[-1], "Saved 2 files in the folder clip, in Downloads.")
		self.assertEqual(
			self.saved(),
			[
				"clip/clip described video, Initial draft.mp4",
				"clip/clip description script with timestamps, Initial draft.txt",
			],
		)
		self.app.download("1", ["final_video:r2-final_video"], "r2")
		self.assertIn("clip described video, Revision 1.mp4", self.saved())
		self.download("1", "final_video")
		self.assertIn("clip described video.mp4", self.saved(), "the newest files are named as before")

	def test_one_file_goes_straight_into_the_download_folder(self) -> None:
		self.assertEqual(
			self.download("1", "final_video"),
			["Downloading 1 file for clip.", "Saved 1 file for clip in Downloads."],
		)
		self.assertEqual(self.saved(), ["clip described video.mp4"])

	def test_several_files_go_into_a_folder_named_after_the_job(self) -> None:
		self.assertEqual(
			self.download("1", "final_video", "script"),
			["Downloading 2 files for clip.", "Saved 2 files in the folder clip, in Downloads."],
		)
		self.assertEqual(
			self.saved(),
			["clip/clip described video.mp4", "clip/clip description script with timestamps.txt"],
		)

	def test_the_job_again_adds_to_its_folder_and_keeps_what_is_there(self) -> None:
		self.download("1", "final_video", "script")
		said = self.download("1", "final_video", "mixed_audio")
		self.assertEqual(said[-1], "Saved 2 files in the folder clip, in Downloads.")
		self.assertEqual(
			self.saved(),
			[
				"clip/clip audio-only version.m4a",
				"clip/clip described video (2).mp4",
				"clip/clip described video.mp4",
				"clip/clip description script with timestamps.txt",
			],
		)

	def test_another_job_of_the_same_name_shares_the_folder(self) -> None:
		self.server.add("2", "clip.mov", "final_video", "script")
		self.download("1", "final_video", "script")
		self.assertEqual(self.download("2")[-1], "Saved 2 files in the folder clip, in Downloads.")
		self.assertEqual(len(self.saved()), 4)
		self.assertEqual(os.listdir(self.folder), ["clip"])

	def test_a_folder_gets_a_name_windows_takes(self) -> None:
		self.server.add("2", 'Who? "Me": 1/2.mp4', "final_video", "script")
		self.server.add("3", "aux.mp4", "final_video", "script")
		self.assertEqual(self.download("2")[-1], "Saved 2 files in the folder Who_ _Me__ 1_2, in Downloads.")
		self.assertEqual(
			self.download("3")[-1], "Saved 2 files in the folder SceneTell download, in Downloads."
		)

	def test_a_file_with_the_jobs_name_is_left_alone(self) -> None:
		with open(os.path.join(self.folder, "clip"), "w") as f:
			f.write("mine")
		said = self.download("1", "final_video", "script")
		self.assertEqual(said[-1], "Saved 2 files in the folder clip (2), in Downloads.")
		with open(os.path.join(self.folder, "clip")) as f:
			self.assertEqual(f.read(), "mine")

	def test_a_download_that_saves_nothing_leaves_no_folder(self) -> None:
		self.server.fails = "final_video"
		said = self.download("1", "final_video", "script")
		self.assertEqual(said[0], "Downloading 2 files for clip.")
		self.assertIn("can't be reached", said[1])
		self.assertEqual(os.listdir(self.folder), [])

	def test_a_download_that_fails_takes_no_folder_away_that_was_there(self) -> None:
		os.mkdir(os.path.join(self.folder, "clip"))
		self.server.fails = "final_video"
		self.download("1", "final_video", "script")
		self.assertEqual(os.listdir(self.folder), ["clip"])
		self.server.fails = "script"
		self.download("1", "final_video", "script")
		self.assertEqual(
			self.saved(), ["clip/clip described video.mp4"], "what was saved before it failed stays"
		)

	def test_files_that_the_plan_lacks_are_not_counted(self) -> None:
		self.server.add("2", "talk.mp4", "final_video", "mixed_audio", "script", locked=("mixed_audio",))
		said = self.download("2", "final_video", "mixed_audio")
		self.assertEqual(said, ["Downloading 1 file for talk.", "Saved 1 file for talk in Downloads."])
		self.assertEqual(self.saved(), ["talk described video.mp4"], "one file, so no folder")
		self.assertEqual(
			self.download("2", "mixed_audio"), ["Your SceneTell plan doesn't include those files."]
		)

	def test_the_price_goes_back_with_the_kind_of_credit_it_is_in(self) -> None:
		message = mock.MagicMock()
		message.MessageDialog.confirm.return_value = message.ReturnCode.OK
		choices = {"preset": "standard", "pipeline": REVISION, "parent_run": "r1", "params": {}}
		with mock.patch.dict(sys.modules, {"gui.message": message}):
			sent = self.app._dispatchConfirmed("1", "clip", choices, "Send?", "Send", "&Send")
		self.assertTrue(sent)
		self.assertEqual(self.server.dispatched, [("1", choices, 1, "revision")])
		self.assertEqual(
			message.MessageDialog.confirm.call_args.args[0], "Send? This uses 1 of your 3 revisions."
		)

	def test_a_finished_job_is_downloaded_by_the_same_rule(self) -> None:
		self.app._mentionLowBalance = lambda: None
		self.said.clear()
		self.app._onChanges([app.Change("1", "clip.mp4", app.READY)])
		self.assertEqual(self.said[-1], "Saved 2 files in the folder clip, in Downloads.")
		self.conf["downloadKinds"] = ["final_video"]
		self.app._onChanges([app.Change("1", "clip.mp4", app.READY)])
		self.assertEqual(self.said[-1], "Saved 1 file for clip in Downloads.")
		self.assertEqual(
			self.saved(),
			[
				"clip described video.mp4",
				"clip/clip described video.mp4",
				"clip/clip description script with timestamps.txt",
			],
		)


class ChangesTests(AppCase):
	"""What is said when a job moves by itself, and when Enter asks how a job stands."""

	def setUp(self) -> None:
		super().setUp()
		self.conf["autoDownload"] = False
		self.app._mentionLowBalance = lambda: None

	def changed(self, *changes: Any) -> list[str]:
		self.said.clear()
		self.app._onChanges(list(changes))
		return list(self.said)

	def test_a_failed_job_is_said_with_its_reason(self) -> None:
		self.server.jobs["1"]["runs"] = [run("r1", "failed", failure_code="content_blocked")]
		self.assertEqual(
			self.changed(app.Change("1", "clip.mp4", app.FAILED)),
			[
				"SceneTell couldn't describe clip. The video's content was refused by our vision models, so "
				"no description could be produced."
			],
		)
		self.server.jobs["1"]["runs"] = [run("r1", "failed", failure_code="a_new_code")]
		self.assertEqual(
			self.changed(app.Change("1", "clip.mp4", app.FAILED)), ["SceneTell couldn't describe clip."]
		)

	def test_a_failed_job_is_still_said_when_its_reason_cannot_be_read(self) -> None:
		self.assertEqual(
			self.changed(app.Change("gone", "clip.mp4", app.FAILED)), ["SceneTell couldn't describe clip."]
		)

	def test_a_refused_upload_is_said_with_its_reason(self) -> None:
		for code, said in (
			("no_video", "SceneTell couldn't use clip. This file has no video. Please upload a video file."),
			(
				"media_too_large",
				"SceneTell couldn't use clip. The file is larger than the upload limit. Please upload a "
				"smaller file.",
			),
			("", "SceneTell couldn't use clip. The upload could not be processed. Please try again."),
			(
				"intake_failed",
				"clip: Something went wrong on our side while checking your upload. We're looking into it; "
				"there's nothing you need to do, and the description will start once it's sorted.",
			),
		):
			with self.subTest(code=code):
				self.assertEqual(self.changed(app.Change("1", "clip.mp4", app.MEDIA_FAILED, code)), [said])

	def test_a_finished_job_says_its_warning_or_how_many_it_has(self) -> None:
		warning = {"code": "visual_unavailable", "start_s": 65, "end_s": 130}
		self.server.jobs["1"]["runs"] = [run("r1", warnings=[warning])]
		self.assertEqual(
			self.changed(app.Change("1", "clip.mp4", app.READY)),
			[
				"SceneTell: clip is ready. From 1:05 to 2:10: We could not extract visual information for "
				"this time range."
			],
		)
		self.server.jobs["1"]["runs"] = [run("r1", warnings=[warning, warning, warning])]
		self.assertEqual(
			self.changed(app.Change("1", "clip.mp4", app.READY)),
			["SceneTell: clip is ready. It has 3 warnings. Details, in Jobs and downloads, lists them."],
		)
		self.server.jobs["1"]["runs"] = [run("r1")]
		self.assertEqual(self.changed(app.Change("1", "clip.mp4", app.READY)), ["SceneTell: clip is ready."])

	def test_several_finished_jobs_are_one_sentence_and_ask_nothing_more(self) -> None:
		self.server.asked.clear()
		both = [app.Change("1", "clip.mp4", app.READY), app.Change("2", "talk.mp4", app.READY)]
		self.assertEqual(self.changed(*both), ["SceneTell: 2 jobs are ready."])
		self.assertEqual(self.server.asked, [])

	def test_a_job_that_starts_waiting_is_said_with_its_numbers(self) -> None:
		entry = {"run_id": "r1", "job_id": "1", "credits": 1200}
		self.server.summary = billing(waiting=[entry], waiting_shortfall_credits=700)
		self.assertEqual(
			self.changed(app.Change("1", "clip.mp4", app.AWAITING_CREDITS)),
			[
				"clip is waiting for credits. This run costs 1,200 credits and you have 500. It starts on "
				"its own as soon as you have enough; its settings are fixed. You need 700 more credits to "
				"start it."
			],
		)
		self.server.summary = None
		self.assertEqual(
			self.changed(app.Change("1", "clip.mp4", app.AWAITING_CREDITS)), ["clip is waiting for credits."]
		)

	def test_enter_on_a_failed_job_reads_its_reason(self) -> None:
		self.server.jobs["1"]["runs"] = [run("r1", "failed", failure_code="media_duration_mismatch")]
		self.said.clear()
		self.app.sayJob(job("1", "clip.mp4", "failed"))
		self.assertEqual(
			self.said,
			[
				"clip: failed. The file's reported length doesn't match its actual content. Re-export the "
				"video and upload it again."
			],
		)

	def test_enter_on_a_waiting_job_reads_its_numbers(self) -> None:
		entry = {"run_id": "r1", "job_id": "1", "credits": 1200}
		self.server.summary = billing(waiting=[entry], waiting_shortfall_credits=700)
		self.said.clear()
		self.app.sayJob(job("1", "clip.mp4", "awaiting_credits"))
		self.assertIn("This run costs 1,200 credits and you have 500.", self.said[0])
		self.server.summary = None
		self.said.clear()
		self.app.sayJob(job("1", "clip.mp4", "awaiting_credits"))
		self.assertEqual(
			self.said, ["clip: waiting for credits. It starts on its own as soon as you have enough."]
		)


class WindowsTests(AppCase):
	"""What the app gives the revision window and the Details window to show."""

	def setUp(self) -> None:
		super().setUp()
		self.shown: list[tuple[Any, ...]] = []
		patch = mock.patch.object(app.wx, "CallAfter", lambda fn, *args: self.shown.append(args))
		patch.start()
		self.addCleanup(patch.stop)

	def revision(self, runs: list[dict[str, Any]], left: int = 3) -> tuple[Any, ...] | None:
		"""What the revision window is opened with for a job with these runs, or None if it is not opened."""
		self.server.jobs["1"]["runs"] = runs
		self.server.jobs["1"]["free_runs"] = {REVISION: left}
		self.shown.clear()
		self.said.clear()
		self.app.openRevision("1", "clip")
		if not self.shown:
			return None
		[(_app, jobId, name, *rest)] = self.shown
		self.assertEqual((jobId, name), ("1", "clip"))
		return tuple(rest)

	def test_one_run_to_revise(self) -> None:
		self.assertEqual(
			self.revision([run("r1")]),
			([("r1", "Initial draft")], 3, "This uses 1 of your 3 revisions.", False),
		)
		self.assertEqual(self.said, [], "the window says it, so nothing is spoken")

	def test_every_run_that_can_be_revised_newest_first(self) -> None:
		runs = [
			run("r4", "failed", REVISION),
			run("r3", pipeline=REVISION),
			run("r2", "withdrawn", REVISION),
			run("r1"),
		]
		self.server.summary = billing(
			expiring=[{"credit_type": "revision", "credits": 2, "expires_at": "2026-12-31T00:00:00+00:00"}]
		)
		self.assertEqual(
			self.revision(runs),
			(
				[("r3", "Revision 2"), ("r1", "Initial draft")],
				3,
				"This uses 1 of your 3 revisions. 2 of them expire on December 31, 2026.",
				False,
			),
			"a failed or withdrawn revision leaves the earlier descriptions to revise",
		)

	def test_no_revisions_left(self) -> None:
		self.assertEqual(
			self.revision([run("r1")], left=0),
			(
				[("r1", "Initial draft")],
				0,
				"You have no revisions left, so a revision costs 200 credits, whatever the length of the "
				"video.",
				False,
			),
		)

	def test_without_a_plan_the_window_is_told_so(self) -> None:
		self.server.summary = billing(plan=None)
		opened = self.revision([run("r1")], left=0)
		assert opened is not None
		self.assertTrue(opened[-1])
		self.server.billingOn = False
		opened = self.revision([run("r1")], left=0)
		assert opened is not None
		self.assertFalse(opened[-1], "where SceneTell sells no plans, none is required")

	def test_a_plan_that_cannot_be_read_counts_as_one(self) -> None:
		self.server.summary = None
		opened = self.revision([run("r1")])
		assert opened is not None
		self.assertEqual(opened[1:], (3, "This uses 1 of your 3 revisions.", False))

	def test_descriptions_too_old_to_revise_open_the_window_with_no_run(self) -> None:
		opened = self.revision([run("r1", revisable=False)])
		assert opened is not None
		self.assertEqual(opened[0], [])

	def test_a_job_with_nothing_to_revise_is_answered_in_speech(self) -> None:
		for runs, said in (
			([run("r2", "running", REVISION), run("r1")], "SceneTell is already working on that job."),
			(
				[run("r2", "cancelled", REVISION), run("r1")],
				"A run of this video was cancelled by our team, so nothing more can be run on it.",
			),
			(
				[run("r1", "failed")],
				"There is nothing to run on this job right now: a follow-up run needs a completed run to "
				"build on.",
			),
		):
			with self.subTest(said=said):
				self.assertIsNone(self.revision(runs))
				self.assertEqual(self.said, [said])

	def test_the_details_window_gets_the_job_the_voices_and_each_report(self) -> None:
		self.server.jobs["1"] |= DetailsTests.detail()
		self.server.reports["r2-revision_report"] = DetailsTests.REPORT
		self.app.openDetails("1", "clip")
		[(name, text)] = self.shown
		self.assertEqual(name, "clip")
		self.assertTrue(text.startswith("Latest run: Revision 1\nState: ready"))
		self.assertIn("Resolution: Done. Named her.", text)
		self.assertIn("Voice: Wendell", text)
		self.assertNotIn("billing", self.server.asked, "only a job that waits for credits needs it")

	def test_a_report_that_cannot_be_read_does_not_stop_the_details(self) -> None:
		self.server.jobs["1"] |= DetailsTests.detail()
		self.app.openDetails("1", "clip")
		[(_name, text)] = self.shown
		self.assertIn("Couldn't load the report.", text)

	def test_a_plan_that_ended_after_the_window_opened_is_said_in_the_websites_words(self) -> None:
		refused = transport.HttpError(403, {"code": "plan_required"}, "")
		with mock.patch.object(self.app, "_dispatchConfirmed", side_effect=refused):
			self.app.sendRevision("1", "clip", "r1", "Name Amy.", lambda sent: None)
		self.assertEqual(self.said, ["Revisions require a plan. Every plan includes revisions every month."])


if __name__ == "__main__":
	unittest.main()
