"""Tests for the add-on's core package, which imports nothing from NVDA.

Run from the repository root: uv run python -m unittest discover -s tests -v
"""

from __future__ import annotations

import contextlib
import email
import email.policy
import gzip
import hashlib
import http.server
import json
import os
import re
import socket
import ssl
import sys
import tempfile
import threading
import time
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from unittest import mock
from urllib.parse import parse_qs, urlencode

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "addon", "globalPlugins", "sceneTell"))

from core import client, jobstate, media, oauth, submit, transport  # noqa: E402
from core import tracks as trackReader  # noqa: E402
from core.describing import ImageChat  # noqa: E402


# The SHA-256 of b"photo".
PHOTO = hashlib.sha256(b"photo").hexdigest()


def photo(**more: Any) -> ImageChat:
	"""An image about to be described. Windows can't copy its bytes, b"photo", so they go as they are."""
	return ImageChat("a.jpg", sha256=PHOTO, contentType="image/jpeg", language="en", **more)


def job(jobId: str, state: str, mediaState: str = "ready", name: str = "clip.mp4") -> dict[str, Any]:
	return {"job_id": jobId, "state": state, "media_state": mediaState, "name": name}


def run(
	runId: str, state: str = "complete", pipeline: str = jobstate.INITIAL_PIPELINE, **more: Any
) -> dict[str, Any]:
	"""A run as a job's detail lists it."""
	return {"run_id": runId, "state": state, "pipeline": pipeline, "revisable": True, **more}


class JobStateTests(unittest.TestCase):
	def test_first_look_records_without_announcing(self) -> None:
		changes, current = jobstate.diff(None, [job("a", "complete"), job("b", "running")])
		self.assertEqual(changes, [])
		self.assertEqual(current, {"a": "complete/ready", "b": "running/ready"})

	def test_finishing_failing_and_waiting_are_announced(self) -> None:
		before = {"a": "running/ready", "b": "running/ready", "c": "new/pending", "d": "running/ready"}
		jobs = [
			job("a", "complete"),
			job("b", "failed"),
			job("c", "new", "failed"),
			job("d", "awaiting_credits"),
		]
		changes, _ = jobstate.diff(before, jobs)
		self.assertEqual(
			[(c.jobId, c.kind) for c in changes],
			[
				("a", jobstate.READY),
				("b", jobstate.FAILED),
				("c", jobstate.MEDIA_FAILED),
				("d", jobstate.AWAITING_CREDITS),
			],
		)

	def test_unchanged_and_stuck_are_quiet(self) -> None:
		changes, _ = jobstate.diff(
			{"a": "complete/ready", "b": "running/ready"}, [job("a", "complete"), job("b", "stuck")]
		)
		self.assertEqual(changes, [])

	def test_a_new_job_that_finished_between_looks_is_announced(self) -> None:
		changes, _ = jobstate.diff({}, [job("web", "complete")])
		self.assertEqual([c.kind for c in changes], [jobstate.READY])

	def test_a_revision_finishing_is_announced_again(self) -> None:
		changes, _ = jobstate.diff({"a": "running/ready"}, [job("a", "complete")])
		self.assertEqual(len(changes), 1)

	def test_active(self) -> None:
		self.assertTrue(jobstate.anyActive([job("a", "new", "pending")]))
		self.assertTrue(jobstate.anyActive([job("a", "awaiting_credits")]))
		self.assertFalse(jobstate.anyActive([job("a", "new"), job("b", "complete"), job("c", "stuck")]))

	def test_a_second_look_shows_what_is_new_what_changed_and_how_many_are_gone(self) -> None:
		before = [job("a", "running"), job("b", "new", "pending"), job("c", "complete"), job("d", "new")]
		after = [job("e", "running"), job("a", "complete"), job("b", "new", "failed"), job("c", "complete")]
		moved = jobstate.moved(before, after)
		self.assertEqual([j["job_id"] for j in moved.new], ["e"])
		self.assertEqual([j["job_id"] for j in moved.changed], ["a", "b"], "every change of status counts")
		self.assertEqual(moved.gone, 1)
		self.assertTrue(moved)

	def test_a_second_look_that_shows_the_same_shows_nothing(self) -> None:
		jobs = [job("a", "running"), job("b", "complete")]
		self.assertFalse(jobstate.moved(jobs, [dict(j) for j in jobs]))
		self.assertFalse(jobstate.moved([], []))

	def test_a_refused_upload_carries_why(self) -> None:
		refused = dict(job("c", "new", "failed"), media_error="no_video")
		changes, _ = jobstate.diff({"c": "new/pending"}, [refused, job("d", "failed")])
		self.assertEqual(
			[(c.kind, c.code) for c in changes], [(jobstate.MEDIA_FAILED, "no_video"), (jobstate.FAILED, "")]
		)

	def test_runs_are_numbered_within_their_kind_oldest_first(self) -> None:
		runs = [
			run("r5", "running", jobstate.REVISION_PIPELINE),
			run("r4", "failed", jobstate.REVISION_PIPELINE),
			run("r3", "complete", "something_new"),
			run("r2"),
			run("r1", "withdrawn"),
		]
		self.assertEqual(
			jobstate.runNames(runs),
			{
				"r1": (jobstate.INITIAL, 1),
				"r2": (jobstate.INITIAL, 2),
				"r3": (jobstate.OTHER, 1),
				"r4": (jobstate.REVISION, 1),
				"r5": (jobstate.REVISION, 2),
			},
		)

	def test_a_job_can_be_started_again_once_every_run_was_withdrawn(self) -> None:
		new, withdrawn = job("a", "new"), job("a", "withdrawn")
		self.assertTrue(jobstate.canStart(new, None))
		self.assertTrue(jobstate.canStart(new, []))
		self.assertFalse(jobstate.canStart(withdrawn, None), "the list can't tell which run was withdrawn")
		self.assertTrue(jobstate.canStart(withdrawn, [run("r1", "withdrawn")]))
		self.assertTrue(jobstate.canStart(withdrawn, [run("r2", "withdrawn"), run("r1", "withdrawn")]))
		revision = run("r2", "withdrawn", jobstate.REVISION_PIPELINE)
		self.assertFalse(
			jobstate.canStart(withdrawn, [revision, run("r1")]), "a withdrawn revision is not that"
		)
		self.assertFalse(jobstate.canStart(job("a", "new", "pending"), []))
		self.assertFalse(jobstate.canStart(job("a", "new", "failed"), []))
		self.assertFalse(jobstate.canStart(job("a", "running"), [run("r1", "running")]))

	def test_a_revision_can_be_asked_for_whenever_a_finished_description_is_there(self) -> None:
		revision = jobstate.REVISION_PIPELINE
		self.assertTrue(jobstate.canRevise(job("a", "complete"), None))
		self.assertFalse(jobstate.canRevise(job("a", "failed"), None), "the list alone can't tell")
		for state in ("failed", "withdrawn", "stuck"):
			with self.subTest(state=state):
				runs = [run("r2", state, revision), run("r1")]
				self.assertTrue(jobstate.canRevise(job("a", state), runs))
				self.assertEqual([r["run_id"] for r in jobstate.revisionParents(runs)], ["r1"])
		for state in ("running", "awaiting_credits"):
			with self.subTest(state=state):
				self.assertFalse(jobstate.canRevise(job("a", state), [run("r2", state, revision), run("r1")]))
		frozen = [run("r2", "cancelled", revision), run("r1")]
		self.assertFalse(jobstate.canRevise(job("a", "cancelled"), frozen))
		self.assertFalse(jobstate.canRevise(job("a", "failed"), [run("r1", "failed")]))
		self.assertFalse(jobstate.canRevise(job("a", "complete"), [run("r1", "complete", "something_new")]))

	def test_a_description_too_old_to_revise_still_opens_the_way_to_ask(self) -> None:
		runs = [run("r2", "complete", jobstate.REVISION_PIPELINE), run("r1", revisable=False)]
		self.assertEqual([r["run_id"] for r in jobstate.revisionParents(runs)], ["r2"])
		old = [run("r1", revisable=False)]
		self.assertEqual(jobstate.revisionParents(old), [])
		self.assertEqual(len(jobstate.finishedDescriptions(old)), 1)
		self.assertTrue(jobstate.canRevise(job("a", "complete"), old))

	def test_state_file_keeps_servers_apart(self) -> None:
		with tempfile.TemporaryDirectory() as d:
			f = jobstate.StateFile(os.path.join(d, "s.json"))
			self.assertIsNone(f.load("a server"))
			f.save("a server", {"a": "complete/ready"})
			f.save("another server", {"b": "running/ready"})
			self.assertEqual(f.load("a server"), {"a": "complete/ready"})
			self.assertEqual(f.load("another server"), {"b": "running/ready"})


class MediaTests(unittest.TestCase):
	def test_types(self) -> None:
		self.assertTrue(media.isVideo("C:/x/Clip.MOV"))
		self.assertTrue(media.isImage("a.jpeg"))
		self.assertFalse(media.isVideo("a.txt"))
		self.assertEqual(media.contentType("a.mkv"), "video/x-matroska")

	def test_safe_filename(self) -> None:
		self.assertEqual(media.safeFilename("a:b/c?.txt"), "a_b_c_.txt")
		self.assertEqual(media.safeFilename("CON.txt"), "SceneTell download")
		self.assertEqual(media.safeFilename("  ..  "), "SceneTell download")

	def test_a_name_that_is_too_long_is_cut_and_keeps_its_extension(self) -> None:
		cut = media.safeFilename("y" * 300 + " described video.mp4")
		self.assertEqual(len(cut), 200)
		self.assertTrue(cut.endswith("y.mp4"), cut[-12:])
		self.assertEqual(media.safeFilename("y" * 200), "y" * 200, "as long as it may be")
		self.assertEqual(len(media.safeFilename("y" * 300)), 200, "one with no extension is only cut")
		self.assertEqual(
			media.safeFilename("y" * 190 + ". Then a sentence that is no extension"),
			"y" * 190 + ". Then a s",
		)

	def test_unique_path(self) -> None:
		with tempfile.TemporaryDirectory() as d:
			first = media.uniquePath(d, "x.txt")
			open(first, "w").close()
			self.assertEqual(os.path.basename(media.uniquePath(d, "x.txt")), "x (2).txt")

	def test_unique_path_cuts_a_name_that_is_too_long_for_its_folder_and_keeps_the_extension(self) -> None:
		with tempfile.TemporaryDirectory() as d:
			folder = os.path.join(d, "f" * 100)
			os.mkdir(folder)
			path = media.uniquePath(folder, "y" * 190 + ".mp4")
			self.assertTrue(path.endswith("y.mp4"))
			# With room for the number of a name that is taken, and for the ".part" it is written to.
			self.assertLess(len(path) + len(" (99).part"), media.MAX_PATH)
			open(path + ".part", "w").close()
			second = media.uniquePath(folder, "y" * 190 + ".mp4")
			self.assertTrue(second.endswith("y (2).mp4"))
			open(second, "w").close()

	def test_job_folder_is_named_after_the_job_and_is_the_same_every_time(self) -> None:
		with tempfile.TemporaryDirectory() as d:
			folder = media.jobFolder(d, "clip")
			self.assertEqual(folder, os.path.join(d, "clip"))
			self.assertFalse(os.path.exists(folder), "naming it makes nothing")
			os.mkdir(folder)
			open(os.path.join(folder, "clip described video.mp4"), "w").close()
			self.assertEqual(media.jobFolder(d, "clip"), folder, "the job again, or another of its name")

	def test_job_folder_gets_a_number_only_where_a_file_has_its_name(self) -> None:
		with tempfile.TemporaryDirectory() as d:
			open(os.path.join(d, "clip"), "w").close()
			self.assertEqual(media.jobFolder(d, "clip"), os.path.join(d, "clip (2)"))
			os.mkdir(os.path.join(d, "clip (2)"))
			self.assertEqual(media.jobFolder(d, "clip"), os.path.join(d, "clip (2)"))

	def test_job_folder_has_a_name_windows_takes(self) -> None:
		with tempfile.TemporaryDirectory() as d:
			for job, name in (
				('What? A "test": part 1/2', "What_ A _test__ part 1_2"),
				("v1.2 final", "v1.2 final"),
				("dots... ", "dots"),
				("con", "SceneTell download"),
				("LPT1.backup.old", "SceneTell download"),
				("...", "SceneTell download"),
				("  ", "SceneTell download"),
			):
				with self.subTest(job=job):
					folder = media.jobFolder(d, job)
					self.assertEqual(os.path.basename(folder), name)
					os.makedirs(folder, exist_ok=True)
					self.assertTrue(os.path.isdir(folder))

	def test_a_long_job_name_is_cut_so_that_the_paths_of_its_files_fit(self) -> None:
		with tempfile.TemporaryDirectory() as d:
			for length in (60, 100, 120, 150, 190):
				with self.subTest(length=length):
					job = ("abc. " * 40)[:length].strip()
					name = job + " description audio"
					folder = media.jobFolder(d, job, len(name))
					self.assertGreaterEqual(len(os.path.basename(folder)), 8)
					self.assertTrue(job.startswith(os.path.basename(folder)))
					self.assertFalse(folder.endswith((" ", ".")), "Windows takes no such folder name")
					os.makedirs(folder, exist_ok=True)
					path = media.uniquePath(folder, name + ".m4a")
					self.assertLess(len(path) + len(" (99).part"), media.MAX_PATH)
					open(path + ".part", "w").close()
			short = media.jobFolder(d, "a short name", len("a short name description audio"))
			self.assertEqual(os.path.basename(short), "a short name", "one with room stays whole")

	def test_downloadable_order_leaves_out_the_report(self) -> None:
		outputs = [
			{"kind": k}
			for k in ("script", "revision_report", "final_video", "narration_audio", "mixed_audio")
		]
		self.assertEqual(
			[o["kind"] for o in media.downloadable(outputs)],
			["final_video", "mixed_audio", "narration_audio", "script"],
		)

	def test_focused_first(self) -> None:
		paths = ["C:/p/a.jpg", "C:/p/b.png", "C:/p/c.gif"]
		self.assertEqual(media.focusedFirst(paths, "b.png")[0], "C:/p/b.png")
		self.assertEqual(media.focusedFirst(paths, "c")[0], "C:/p/c.gif")  # extensions hidden
		self.assertEqual(media.focusedFirst(paths, "elsewhere"), paths)
		self.assertEqual(media.focusedFirst(paths, ""), paths)

	def test_job_files_add_the_untimed_script_and_the_transcript(self) -> None:
		detail = {
			"outputs": [
				{"kind": "script", "output_id": "s", "download_allowed": True, "size_bytes": 10},
				{"kind": "final_video", "output_id": "v", "download_allowed": False, "size_bytes": 99},
				{"kind": "revision_report", "output_id": "r", "download_allowed": True},
			],
			"enhanced_transcript": {"run_id": "run1", "download_allowed": False},
		}
		files = media.jobFiles(detail)
		self.assertEqual(
			[(f["kind"], f["allowed"]) for f in files],
			[
				("final_video", False),
				("script", True),
				("script_untimed", True),
				("enhanced_transcript", False),
			],
		)
		self.assertEqual(len({f["key"] for f in files}), 4)
		self.assertEqual(files[3]["run_id"], "run1")
		self.assertEqual(media.jobFiles({"outputs": [], "enhanced_transcript": None}), [])

	def test_a_run_has_files_of_its_own_and_only_finished_runs_have_any(self) -> None:
		def made(runId: str, *kinds: str) -> list[dict[str, Any]]:
			return [{"kind": k, "output_id": f"{runId}-{k}", "download_allowed": True} for k in kinds]

		detail = {
			"runs": [
				run("r4", "running", outputs=[]),
				run("r3", outputs=made("r3", "final_video", "script", "revision_report")),
				run("r2", "failed", outputs=made("r2", "final_video")),
				run("r1", outputs=made("r1", "final_video"), enhanced_transcript={"run_id": "r1"}),
				run("r0", outputs=made("r0", "revision_report")),
			]
		}
		runs = media.runsWithFiles(detail)
		self.assertEqual([r["run_id"] for r in runs], ["r3", "r1"])
		self.assertEqual(
			[f["key"] for f in media.jobFiles(runs[0])],
			["final_video:r3-final_video", "script:r3-script", "script_untimed:r3-script"],
		)
		self.assertEqual([f["kind"] for f in media.jobFiles(runs[1])], ["final_video", "enhanced_transcript"])
		self.assertEqual(media.runsWithFiles({}), [])

	def test_a_revisions_report_is_found_among_its_outputs(self) -> None:
		report = {"kind": "revision_report", "output_id": "rep"}
		self.assertEqual(media.revisionReport({"outputs": [{"kind": "script"}, report]}), report)
		self.assertIsNone(media.revisionReport({"outputs": [{"kind": "script"}]}))
		self.assertIsNone(media.revisionReport({}))

	def test_job_stem(self) -> None:
		self.assertEqual(media.jobStem("holiday.mov"), "holiday")
		self.assertEqual(media.jobStem("Episode 1.5"), "Episode 1.5")


class SubmitTests(unittest.TestCase):
	def test_the_languages_are_the_voices_own_in_order(self) -> None:
		english, spanish = {"language": "en", "name": "English"}, {"language": "es", "name": "Spanish"}
		voices = [
			{"voice_id": v, "language": lang} for v, lang in (("a", english), ("b", english), ("c", spanish))
		]
		self.assertEqual(
			submit.languagesOf([*voices, {"voice_id": "odd", "language": None}]), [english, spanish]
		)
		self.assertEqual(submit.languagesOf([]), [])

	def test_defaults_needing_a_plan_are_dropped(self) -> None:
		defaults = {submit.VOICE: "ava", submit.INSTRUCTIONS: "be brief", submit.AUDIO_FORMAT: "mp3"}
		self.assertEqual(submit.usableDefaults(defaults, {}), {submit.VOICE: "ava"})
		allowed = {"description_instructions": True, "mp3_downloads": True}
		self.assertEqual(submit.usableDefaults(defaults, allowed), defaults)
		# A plan bought a minute ago counts, though what the plan allows is remembered from before.
		self.assertEqual(submit.usableDefaults(defaults, {}, True), defaults)
		self.assertEqual(submit.usableDefaults(defaults, {}, False), {submit.VOICE: "ava"})

	def test_a_plan_or_a_grant_allows_a_setting(self) -> None:
		self.assertTrue(submit.allowed({"mp3_downloads": True}, False, "mp3_downloads"))
		self.assertTrue(submit.allowed({}, True, "mp3_downloads"))
		self.assertFalse(submit.allowed({"mp3_downloads": False}, None, "mp3_downloads"))

	def test_process_body_echoes_the_price_only_with_a_known_length(self) -> None:
		choices = submit.Choices(params={"x": "y"}, dispatch=True)
		known = submit.processBody(submit.Video("a.mp4", 1, 60.0), submit.Quote(120, 500, True), choices)
		self.assertEqual(known["declared_duration_s"], 60.0)
		self.assertEqual(known["expected_cost_credits"], 120)
		unknown = submit.processBody(submit.Video("a.mp4", 1, None), submit.Quote(), choices)
		self.assertNotIn("declared_duration_s", unknown)
		undispatched = submit.processBody(
			submit.Video("a.mp4", 1, 60.0),
			submit.Quote(120, 500, True),
			submit.Choices(params={}, dispatch=False),
		)
		self.assertNotIn("expected_cost_credits", undispatched)
		self.assertNotIn("expected_credit_type", known)
		typed = submit.Quote(120, 500, True, "describe_video")
		body = submit.processBody(submit.Video("a.mp4", 1, 60.0), typed, choices)
		self.assertEqual(body["expected_credit_type"], "describe_video")

	def test_a_description_starts_by_itself_only_at_a_price_that_was_shown(self) -> None:
		choices = submit.Choices(params={}, dispatch=True)
		rate = submit.Rate(perSecond=1.0, minimum=120)
		noLength, timed = submit.Video("a.mkv", 1, None), submit.Video("a.mp4", 1, 60.0)
		# No length could be read: the price of a second was shown, and SceneTell measures the video.
		self.assertEqual(
			submit.processBody(noLength, submit.Quote(), choices, rate),
			{"name": "", "params": {}, "dispatch": True},
		)
		# SceneTell said neither.
		self.assertFalse(submit.processBody(noLength, submit.Quote(), choices)["dispatch"])
		# The length is known and SceneTell gave no price for it: the price of a second is not this video's.
		unpriced = submit.processBody(timed, submit.Quote(), choices, rate)
		self.assertEqual(unpriced, {"name": "", "params": {}, "dispatch": False})
		self.assertFalse(submit.consents(timed, submit.Quote(), rate))
		self.assertTrue(submit.consents(timed, submit.Quote(120), None))

	def test_a_job_name_is_cut_to_what_scenetell_takes(self) -> None:
		choices = submit.Choices(params={}, name="n" * 200)
		body = submit.processBody(submit.Video("a.mp4", 1, 60.0), submit.Quote(120), choices)
		self.assertEqual(body["name"], "n" * submit.NAME_MAX)

	def test_track_params_leave_out_what_scenetell_does_anyway(self) -> None:
		self.assertEqual(submit.trackParams(0, submit.CAPTIONS_OFF, None, False), {})
		self.assertEqual(submit.trackParams(2, submit.CAPTIONS_OFF, 1, True), {submit.AUDIO_TRACK: "2"})
		self.assertEqual(
			submit.trackParams(0, submit.CAPTIONS_TRACK, 3, False),
			{submit.CAPTIONS: "track", submit.CAPTION_TRACK: "3"},
		)
		self.assertEqual(
			submit.trackParams(1, submit.CAPTIONS_AUTO, None, True),
			{submit.AUDIO_TRACK: "1", submit.CAPTIONS: "auto", submit.CLEAN_CAPTIONS: "false"},
		)
		# A track is to be read and none was chosen: nothing is read.
		self.assertEqual(submit.trackParams(0, submit.CAPTIONS_TRACK, None, True), {})
		# The first caption track is number 0, which is a choice all the same.
		self.assertEqual(
			submit.trackParams(0, submit.CAPTIONS_TRACK, 0, False),
			{submit.CAPTIONS: "track", submit.CAPTION_TRACK: "0"},
		)

	def test_prepare(self) -> None:
		fake = mock.Mock()
		fake.features.return_value = {"mp3_downloads": False}
		fake.jobDefaults.return_value = {submit.AUDIO_FORMAT: "mp3", submit.VOICE: "ava"}
		fake.voices.return_value = [{"voice_id": "ava", "display_name": "Ava", "is_default": True}]
		fake.maxUploadBytes.return_value = 100
		fake.quoteUpload.return_value = {"cost_credits": 50, "balance_credits": 70, "covered": True}
		videos = [
			submit.Video("a.mp4", 10, 30.0),
			submit.Video("b.mp4", 200, 30.0),
			submit.Video("c.mkv", 5, None),
		]
		prep = submit.prepare(fake, videos)
		self.assertEqual(prep.defaults, {submit.VOICE: "ava"})
		self.assertEqual([v.path for v in prep.tooLarge], ["b.mp4"])
		self.assertEqual([v.path for v in prep.videos], ["a.mp4", "c.mkv"])
		self.assertEqual([q.costCredits for q in prep.quotes], [50, None])
		self.assertEqual(prep.duplicates, [None, None])
		self.assertIsNone(prep.totalCost)  # c.mkv's length is unknown
		self.assertEqual(prep.balance, 70)
		# Two videos' prices, and for the one of unknown length, the price of an hour and the least price.
		self.assertEqual(
			sorted(c.args[0] for c in fake.quoteUpload.mock_calls), [0, 30.0, 30.0, submit.RATE_PROBE_S]
		)
		self.assertEqual(prep.rate, submit.Rate(perSecond=50 / 3600, minimum=50, balanceCredits=70))
		self.assertTrue(prep.shown(0) and prep.shown(1))
		self.assertFalse(prep.short)
		# SceneTell said nothing of a plan, or of who may change the defaults.
		self.assertIsNone(prep.hasPlan)
		self.assertTrue(prep.canEditDefaults)
		self.assertIsNone(prep.tracks)

	def _account(self, **summary: Any) -> mock.Mock:
		fake = mock.Mock()
		fake.features.return_value = {"billing": True}
		fake.jobDefaults.return_value = {submit.AUDIO_FORMAT: "mp3"}
		fake.canEditJobDefaults.return_value = False
		fake.voices.return_value = []
		fake.maxUploadBytes.return_value = 100
		fake.billing.return_value = summary
		fake.quoteUpload.side_effect = lambda s: {
			"cost_credits": max(120, int(s)),
			"balance_credits": 100,
			"covered": False,
			"credit_type": "describe_video",
		}
		fake.duplicates.return_value = []
		return fake

	def test_prepare_with_no_video_asks_only_about_the_organization(self) -> None:
		fake = self._account(plan={"key": "pro"}, locked=False)
		prep = submit.prepare(fake, [])
		self.assertEqual((prep.videos, prep.quotes, prep.duplicates, prep.tracks), ([], [], [], None))
		self.assertEqual((prep.totalCost, prep.balance, prep.short), (None, None, False))
		# The plan allows MP3, though the features did not say so.
		self.assertEqual(prep.defaults, {submit.AUDIO_FORMAT: "mp3"})
		self.assertTrue(prep.hasPlan and prep.allows("mp3_downloads") and prep.billing)
		self.assertFalse(prep.canEditDefaults)
		fake.quoteUpload.assert_not_called()
		fake.duplicates.assert_not_called()

	def test_the_defaults_window_is_given_the_defaults_as_they_are_now_and_no_video(self) -> None:
		fake = self._account(plan={"key": "pro"}, locked=True)
		prep = submit.organizationDefaults(fake)
		fake.jobDefaults.assert_called_once_with(True)
		self.assertEqual((prep.videos, prep.quotes, prep.defaults), ([], [], {submit.AUDIO_FORMAT: "mp3"}))
		self.assertTrue(prep.hasPlan and prep.allows("mp3_downloads"))
		# A member may read them, and so may a locked organization.
		self.assertFalse(prep.canEditDefaults)
		fake.quoteUpload.assert_not_called()
		fake.maxUploadBytes.assert_not_called()
		# A default that takes a plan the organization no longer has is not shown as one.
		fake = self._account(plan=None, locked=False)
		fake.canEditJobDefaults.return_value = True
		prep = submit.organizationDefaults(fake)
		self.assertEqual((prep.defaults, prep.hasPlan, prep.canEditDefaults), ({}, False, True))

	def test_no_plan_and_no_plans_to_buy(self) -> None:
		fake = self._account(plan=None, locked=False)
		prep = submit.prepare(fake, [submit.Video("a.mp4", 10, 300.0)])
		self.assertIs(prep.hasPlan, False)
		self.assertEqual(prep.defaults, {})
		self.assertEqual((prep.totalCost, prep.balance, prep.short), (300, 100, True))
		self.assertEqual(prep.quotes[0].creditType, "describe_video")
		# Where SceneTell has no summary to give, that is not a failure.
		fake.billing.side_effect = transport.HttpError(404, {"code": "billing_disabled"})
		fake.features.return_value = {"billing": False, "mp3_downloads": True}
		prep = submit.prepare(fake, [])
		self.assertIsNone(prep.hasPlan)
		self.assertFalse(prep.billing)
		self.assertEqual(prep.defaults, {submit.AUDIO_FORMAT: "mp3"})

	def test_a_locked_organization_is_told_before_anything_is_shown(self) -> None:
		fake = self._account(plan={"key": "pro"}, locked=True)
		with self.assertRaises(transport.HttpError) as raised:
			submit.prepare(fake, [])
		self.assertEqual((raised.exception.status, raised.exception.code), (423, "account_locked"))

	def test_the_newest_unfinished_job_of_the_same_size_is_the_warning(self) -> None:
		fake = self._account(plan=None, locked=False)
		fake.duplicates.side_effect = lambda size: {
			10: [
				{
					"job_id": "new",
					"name": "Film",
					"created_at": "2026-12-17T21:05:00Z",
					"status": "not_started",
				},
				{
					"job_id": "old",
					"name": "Older",
					"created_at": "2026-12-01T21:05:00Z",
					"status": "in_progress",
				},
			]
		}.get(size, [])
		prep = submit.prepare(fake, [submit.Video("a.mp4", 10, 30.0), submit.Video("b.mp4", 11, 30.0)])
		self.assertEqual(
			prep.duplicates, [submit.Duplicate("new", "Film", "2026-12-17T21:05:00Z", notStarted=True), None]
		)
		# It is advice. With no answer there is no warning, and nothing fails.
		for failure in (transport.HttpError(500, None), transport.TransportError("lost")):
			fake.duplicates.side_effect = failure
			self.assertIsNone(submit.duplicate(fake, submit.Video("a.mp4", 10, 30.0)))

	def test_the_price_of_a_second_is_an_hours_price_divided_out(self) -> None:
		fake = mock.Mock()
		fake.quoteUpload.side_effect = lambda s: {"cost_credits": max(120, int(s)), "balance_credits": 9}
		self.assertEqual(submit.rate(fake), submit.Rate(perSecond=1.0, minimum=120, balanceCredits=9))
		fake.quoteUpload.side_effect = lambda s: {"cost_credits": 0}
		self.assertEqual(submit.rate(fake), submit.Rate(perSecond=0.0, minimum=0))
		fake.quoteUpload.side_effect = transport.HttpError(500, None)
		self.assertIsNone(submit.rate(fake))
		fake.quoteUpload.side_effect = lambda s: {}
		self.assertIsNone(submit.rate(fake))

	def test_one_videos_tracks_are_read_and_several_videos_are_not(self) -> None:
		fake = self._account(plan=None, locked=False)
		found = submit.Tracks(audio=(trackReader.Track(0), trackReader.Track(1)))
		read: list[str] = []

		def readTracks(path: str) -> submit.Tracks | None:
			read.append(path)
			return found

		one = submit.prepare(fake, [submit.Video("a.mp4", 10, 30.0)], readTracks=readTracks)
		self.assertIs(one.tracks, found)
		two = [submit.Video("a.mp4", 10, 30.0), submit.Video("b.mp4", 10, 30.0)]
		self.assertIsNone(submit.prepare(fake, two, readTracks=readTracks).tracks)
		self.assertEqual(read, ["a.mp4"])
		# One is left of two, because the other is too large. Its tracks are read then.
		left = [submit.Video("big.mp4", 500, 30.0), submit.Video("b.mp4", 10, 30.0)]
		prep = submit.prepare(fake, left, readTracks=readTracks)
		self.assertIs(prep.tracks, found)
		self.assertEqual(read, ["a.mp4", "b.mp4"])
		self.assertEqual(
			([v.path for v in prep.videos], [v.path for v in prep.tooLarge]), (["b.mp4"], ["big.mp4"])
		)
		self.assertEqual((len(prep.quotes), len(prep.duplicates)), (1, 1))

	def test_tracks_that_take_too_long_are_not_waited_for(self) -> None:
		gate = threading.Event()
		with mock.patch.object(trackReader, "read", side_effect=lambda path: gate.wait(5)):
			started = time.monotonic()
			self.assertIsNone(submit.tracksWithin("a.mp4", 0.05))
			self.assertLess(time.monotonic() - started, 2)
		gate.set()
		found = submit.Tracks()
		with mock.patch.object(trackReader, "read", return_value=found):
			self.assertIs(submit.tracksWithin("a.mp4"), found)

	def test_other_videos_ask_only_about_the_videos(self) -> None:
		fake = self._account(plan={"key": "pro"}, locked=False)
		first = submit.prepare(fake, [submit.Video("big.mp4", 500, 30.0)], readTracks=lambda path: None)
		self.assertEqual(([v.path for v in first.tooLarge], first.videos), (["big.mp4"], []))
		asked = {name: getattr(fake, name).call_count for name in ("features", "voices", "billing")}
		found = submit.Tracks(audio=(trackReader.Track(0),))
		second = submit.choose(fake, first, [submit.Video("c.mkv", 5, None)], readTracks=lambda path: found)
		self.assertEqual(
			asked, {name: getattr(fake, name).call_count for name in ("features", "voices", "billing")}
		)
		self.assertEqual(([v.path for v in second.videos], second.tooLarge), (["c.mkv"], []))
		self.assertEqual((second.quotes, second.duplicates), ([submit.Quote()], [None]))
		self.assertEqual(second.rate, submit.Rate(perSecond=1.0, minimum=120, balanceCredits=100))
		self.assertIs(second.tracks, found)
		self.assertEqual(second.balance, 100)
		self.assertEqual(
			(second.defaults, second.hasPlan, second.canEditDefaults), (first.defaults, True, False)
		)
		# The first is as it was, for a form that still shows it.
		self.assertEqual((first.videos, [v.path for v in first.tooLarge]), ([], ["big.mp4"]))

	def test_one_video_gathers_everything_at_once(self) -> None:
		"""Every answer waits until all eight are asked for, so one that waits its turn breaks this."""
		together = threading.Barrier(8, timeout=5)

		def answer(value: Any) -> Any:
			return lambda *args: (together.wait(), value)[1]

		fake = mock.Mock()
		fake.features.side_effect = answer({})
		fake.jobDefaults.side_effect = answer({})
		fake.voices.side_effect = answer([])
		fake.maxUploadBytes.side_effect = answer(0)
		fake.quoteUpload.side_effect = answer({"cost_credits": 50})
		fake.billing.side_effect = answer({"plan": None})
		fake.duplicates.side_effect = answer([])
		prep = submit.prepare(fake, [submit.Video("a.mp4", 10, 30.0)], readTracks=answer(None))
		self.assertEqual(prep.totalCost, 50)

	def test_quotes_overlap_up_to_a_limit_and_keep_their_order(self) -> None:
		lock = threading.Lock()
		now, most = 0, 0

		def quoteUpload(durationS: float) -> dict[str, Any]:
			nonlocal now, most
			with lock:
				now += 1
				most = max(most, now)
			time.sleep(0.05)
			with lock:
				now -= 1
			return {"cost_credits": int(durationS)}

		fake = mock.Mock()
		fake.quoteUpload.side_effect = quoteUpload
		videos = [submit.Video(f"{n}.mp4", 1, float(n)) for n in range(1, 21)]
		self.assertEqual([q.costCredits for q in submit.quotes(fake, videos)], list(range(1, 21)))
		self.assertEqual(most, submit.QUOTES_AT_ONCE)


class MakeJobTests(unittest.TestCase):
	"""The last call of an upload, which makes the job, when its answers go missing."""

	def _upload(self, process: Any, job: Any = None, cancel: threading.Event | None = None) -> str:
		"""Upload against a server that answers `process` in turn, and `job` when asked for the job."""
		fake = mock.Mock()
		fake.createIngress.return_value = {"ingress_id": "i", "job_id": "j", "upload": {"url": "u"}}
		fake.processIngress.side_effect = process
		fake.job.side_effect = [job]
		self.fake = fake
		with (
			mock.patch.object(transport, "putFile"),
			mock.patch.object(submit, "PROCESS_PAUSES_S", (0.01, 0.01)),
		):
			return submit.upload(
				fake,
				submit.Video("a.mp4", 1, 60.0),
				submit.Quote(),
				submit.Choices(params={}),
				cancel=cancel,
			)

	lost = transport.TransportError("lost")
	gone = transport.HttpError(404, None)

	def test_a_lost_answer_and_a_failing_server_are_asked_again(self) -> None:
		self.assertEqual(self._upload([self.lost, transport.HttpError(502, None), None]), "j")
		self.assertEqual(self.fake.processIngress.call_count, 3)
		self.assertEqual(len({repr(c) for c in self.fake.processIngress.mock_calls}), 1, "the same each time")

	def test_a_job_the_first_try_made_is_found(self) -> None:
		# The first try made the job and only its answer was lost: the upload is no longer there to ask about.
		self.assertEqual(self._upload([self.lost, self.gone], job={"job_id": "j"}), "j")

	def test_an_upload_that_is_gone_with_no_job_fails(self) -> None:
		with self.assertRaises(transport.HttpError):
			self._upload([self.lost, self.gone], job=self.gone)

	def test_a_refusal_is_not_asked_again(self) -> None:
		with self.assertRaises(transport.HttpError) as e:
			self._upload([transport.HttpError(403, {"code": "plan_required"})])
		self.assertEqual(e.exception.code, "plan_required")
		self.assertEqual(self.fake.processIngress.call_count, 1)

	def test_it_gives_up_in_the_end(self) -> None:
		with self.assertRaises(transport.TransportError):
			self._upload([self.lost] * 3)

	def test_cancelling_meanwhile(self) -> None:
		for job, made in ((self.gone, False), ({"job_id": "j"}, True)):
			with self.subTest(made=made):
				cancel = threading.Event()

				def lose() -> Any:
					cancel.set()
					yield self.lost

				if made:
					self.assertEqual(self._upload(lose(), job, cancel), "j", "too late to cancel")
				else:
					with self.assertRaises(transport.Cancelled):
						self._upload(lose(), job, cancel)
				self.assertEqual(self.fake.processIngress.call_count, 1)


SCRIPT_BYTES = "First line.{0}Second line.{0}".format(chr(10)).encode()


class FakeServer:
	"""A local HTTP server whose handler is a function of the request.

	It says who the `account` is and lists its `organizations` by itself, and counts how often it is asked.
	The organization a request names goes in `named`, and is left out of the path that
	`handle` and `requests` have.
	"""

	def __init__(self, handle: Any) -> None:
		outer = self
		self.requests: list[tuple[str, str, dict[str, str], bytes]] = []
		self.named: list[str] = []
		self.organizations = [{"id": "org1"}, {"id": "org2"}]
		self.account = "amy"
		self.organizationsAsked = 0

		def answer(method: str, path: str, headers: dict[str, str], body: bytes) -> tuple[int, Any, Any]:
			if path == client.ORGANIZATIONS_PATH:
				outer.organizationsAsked += 1
				return 200, {"account_id": outer.account, "organizations": outer.organizations}, None
			path, _, organization = path.partition("organization=")
			outer.named.append(organization)
			outer.requests.append((method, path.rstrip("?&"), headers, body))
			return handle(method, path.rstrip("?&"), body)

		class Handler(http.server.BaseHTTPRequestHandler):
			def _any(self) -> None:
				length = int(self.headers.get("Content-Length") or 0)
				body = self.rfile.read(length) if length else b""
				status, payload, headers = answer(self.command, self.path, dict(self.headers), body)
				data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
				self.send_response(status)
				for k, v in (headers or {}).items():
					self.send_header(k, v)
				self.send_header("Content-Length", str(len(data)))
				self.end_headers()
				try:
					self.wfile.write(data)
				except ConnectionError:
					pass  # The client hung up, as a cancelled upload does.

			do_GET = do_POST = do_PUT = do_PATCH = _any

			def log_message(self, *args: Any) -> None:
				pass

		self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
		self.url = f"http://127.0.0.1:{self.server.server_port}"
		threading.Thread(target=self.server.serve_forever, daemon=True).start()

	def close(self) -> None:
		self.server.shutdown()
		self.server.server_close()


class DroppingServer:
	"""Reads each request, and closes the first `drops` connections without an answer.

	It always answers which organizations the person has, and does not count that.
	"""

	def __init__(self, drops: int, answer: dict[str, Any] | None = None) -> None:
		self.requests: list[bytes] = []
		self._drops = drops
		self._answer = json.dumps(answer or {}).encode()
		self._listener = socket.create_server(("127.0.0.1", 0))
		self.url = f"http://127.0.0.1:{self._listener.getsockname()[1]}"
		threading.Thread(target=self._serve, daemon=True).start()

	def _serve(self) -> None:
		while True:
			try:
				conn, _address = self._listener.accept()
			except OSError:
				return
			with conn:
				head, _, body = conn.recv(65536).partition(b"\r\n\r\n")
				length = next(
					(
						int(h.split(b":")[1])
						for h in head.split(b"\r\n")
						if h.lower().startswith(b"content-length:")
					),
					0,
				)
				while len(body) < length:
					body += conn.recv(65536)
				answer = b'{"organizations": [{"id": "org1"}]}'
				if client.ORGANIZATIONS_PATH.encode() not in head:
					self.requests.append(body)
					answer = self._answer
					if len(self.requests) <= self._drops:
						continue
				conn.sendall(
					b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\nConnection: close\r\n\r\n%s"
					% (len(answer), answer)
				)

	def close(self) -> None:
		self._listener.close()


class TransportTests(unittest.TestCase):
	def test_json_and_errors(self) -> None:
		def handle(method: str, path: str, body: bytes) -> tuple[int, Any, None]:
			if path == "/ok":
				return 200, {"echo": json.loads(body)}, None
			return 423, {"code": "account_locked", "detail": "Locked."}, None

		srv = FakeServer(handle)
		try:
			status, body = transport.request("POST", srv.url + "/ok", jsonBody={"a": 1})
			self.assertEqual((status, body), (200, {"echo": {"a": 1}}))
			self.assertEqual(srv.requests[0][2]["User-Agent"], transport.USER_AGENT)
			with self.assertRaises(transport.HttpError) as e:
				transport.request("GET", srv.url + "/locked")
			self.assertEqual(
				(e.exception.status, e.exception.code, e.exception.detail), (423, "account_locked", "Locked.")
			)
		finally:
			srv.close()

	def test_asks_for_gzip_and_unzips_answers_and_errors(self) -> None:
		def handle(method: str, path: str, body: bytes) -> tuple[int, Any, dict[str, str]]:
			zipped = {"Content-Encoding": "gzip"}
			if path == "/ok":
				return 200, gzip.compress(json.dumps({"jobs": ["a"] * 50}).encode()), zipped
			if path == "/broken":
				return 200, b"not gzip", zipped
			return 404, gzip.compress(b'{"code": "image_expired", "detail": "Gone."}'), zipped

		srv = FakeServer(handle)
		try:
			self.assertEqual(transport.request("GET", srv.url + "/ok"), (200, {"jobs": ["a"] * 50}))
			self.assertEqual(srv.requests[0][2]["Accept-Encoding"], "gzip")
			self.assertEqual(transport.request("GET", srv.url + "/broken"), (200, None))
			with self.assertRaises(transport.HttpError) as e:
				transport.request("GET", srv.url + "/gone")
			self.assertEqual((e.exception.code, e.exception.detail), ("image_expired", "Gone."))
		finally:
			srv.close()

	def test_unreachable(self) -> None:
		with self.assertRaises(transport.TransportError) as e:
			transport.request("GET", "http://127.0.0.1:9/", timeout=2)
		self.assertFalse(e.exception.lost, "it never opened")

	def test_a_connection_that_breaks_after_it_opened_is_lost(self) -> None:
		srv = DroppingServer(drops=1)
		try:
			with self.assertRaises(transport.TransportError) as e:
				transport.request("POST", srv.url + "/", jsonBody={})
			self.assertTrue(e.exception.lost)
		finally:
			srv.close()

	def test_an_open_connection_is_watched_and_waits_the_whole_timeout(self) -> None:
		seen: list[tuple[float | None, int]] = []
		real = transport._watch

		def watch(sock: socket.socket) -> None:
			real(sock)
			seen.append((sock.gettimeout(), sock.getsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE)))

		srv = FakeServer(lambda m, p, b: (200, {}, None))
		try:
			with mock.patch.object(transport, "_watch", watch):
				transport.request("GET", srv.url + "/", timeout=77)
			[(timeout, keepalive)] = seen
			self.assertEqual(timeout, 77, "not the short time a connection has to open")
			self.assertTrue(keepalive)
		finally:
			srv.close()

	def test_put_sends_exact_headers_and_reports_progress(self) -> None:
		srv = FakeServer(lambda m, p, b: (200, b"", None))
		try:
			with tempfile.TemporaryDirectory() as d:
				path = os.path.join(d, "v.mp4")
				with open(path, "wb") as f:
					f.write(os.urandom(transport.CHUNK + 123))
				progress: list[tuple[int, int]] = []
				transport.putFile(
					srv.url + "/upload?sig=1",
					path,
					{"Content-Type": "video/mp4"},
					onProgress=lambda a, b: progress.append((a, b)),
				)
				method, target, headers, body = srv.requests[0]
				self.assertEqual((method, target), ("PUT", "/upload?sig=1"))
				self.assertEqual(headers["Content-Type"], "video/mp4")
				self.assertEqual(int(headers["Content-Length"]), transport.CHUNK + 123)
				self.assertEqual(len(body), transport.CHUNK + 123)
				self.assertEqual(progress[-1], (transport.CHUNK + 123, transport.CHUNK + 123))
				self.assertEqual(len(progress), 2)
		finally:
			srv.close()

	def test_cancelled_put_raises(self) -> None:
		srv = FakeServer(lambda m, p, b: (200, b"", None))
		try:
			with tempfile.TemporaryDirectory() as d:
				path = os.path.join(d, "v.mp4")
				with open(path, "wb") as f:
					f.write(b"x" * 10)
				cancel = threading.Event()
				cancel.set()
				with self.assertRaises(transport.Cancelled):
					transport.putFile(srv.url + "/u", path, {}, cancel=cancel)
		finally:
			srv.close()

	def test_download_and_failed_download_leave_no_part_file(self) -> None:
		srv = FakeServer(
			lambda m, p, b: (200, b"hello", None) if p == "/f" else (404, {"detail": "gone"}, None)
		)
		try:
			with tempfile.TemporaryDirectory() as d:
				dest = os.path.join(d, "out.txt")
				transport.download(srv.url + "/f", dest)
				with open(dest, "rb") as f:
					self.assertEqual(f.read(), b"hello")
				with self.assertRaises(transport.HttpError):
					transport.download(srv.url + "/missing", os.path.join(d, "x.txt"))
				self.assertEqual(sorted(os.listdir(d)), ["out.txt"])
		finally:
			srv.close()

	def test_a_download_that_cannot_be_written_is_the_disks_failure_not_the_connections(self) -> None:
		srv = FakeServer(lambda m, p, b: (200, b"hello", None))
		try:
			with tempfile.TemporaryDirectory() as d:
				gone = os.path.join(d, "no such folder", "out.txt")
				with self.assertRaises(transport.DiskError) as e:
					transport.download(srv.url + "/f", gone)
				self.assertIsInstance(e.exception.error, FileNotFoundError)
				self.assertEqual(e.exception.path, gone)
				self.assertNotIsInstance(e.exception, transport.TransportError)
				dest = os.path.join(d, "out.txt")
				full = OSError(28, "No space left on device")
				with mock.patch.object(transport.os, "replace", side_effect=full):
					with self.assertRaises(transport.DiskError) as e:
						transport.download(srv.url + "/f", dest)
				self.assertIs(e.exception.error, full)
				self.assertEqual(os.listdir(d), [], "no part of the file is left")
		finally:
			srv.close()

	def test_a_download_that_is_cut_off_fails_and_leaves_no_file(self) -> None:
		listener = socket.create_server(("127.0.0.1", 0))

		def serve() -> None:
			conn, _address = listener.accept()
			with conn:
				conn.recv(65536)
				conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 10\r\n\r\nhello")

		threading.Thread(target=serve, daemon=True).start()
		with listener, tempfile.TemporaryDirectory() as d:
			with self.assertRaises(transport.TransportError):
				transport.download(
					f"http://127.0.0.1:{listener.getsockname()[1]}/f", os.path.join(d, "out.txt")
				)
			self.assertEqual(os.listdir(d), [])


class KeepingServer:
	"""Keeps each connection open for more requests, and does on each as `act` says.

	`act` gets the request's number on its connection, from 0, and says whether to
	"answer" it, "answer and close" the connection without a word of it, "close" it
	unanswered, or "wait", which never answers. The answer names the request's path.
	`requests` holds the number of each request's connection, its first line and its body.
	"""

	def __init__(self, act: Any = lambda number: "answer") -> None:
		self.requests: list[tuple[int, str, bytes]] = []
		self.heads: list[bytes] = []
		self.connections = 0
		self.closed = threading.Semaphore(0)
		self._act = act
		self._listener = socket.create_server(("127.0.0.1", 0))
		self.port = self._listener.getsockname()[1]
		self.url = f"http://127.0.0.1:{self.port}"
		threading.Thread(target=self._accept, daemon=True).start()

	def _accept(self) -> None:
		while True:
			try:
				conn, _address = self._listener.accept()
			except OSError:
				return
			self.connections += 1
			threading.Thread(target=self._serve, args=(conn, self.connections), daemon=True).start()

	def _serve(self, conn: socket.socket, name: int) -> None:
		number = 0
		with conn, conn.makefile("rb") as sent:
			while True:
				head = b""
				try:
					while line := sent.readline():
						head += line
						if line == b"\r\n":
							break
				except ConnectionError:
					pass
				if not head.endswith(b"\r\n\r\n"):
					break
				length = re.search(rb"(?i)content-length: (\d+)", head)
				body = sent.read(int(length[1])) if length else b""
				first = head.split(b"\r\n")[0].decode()
				self.heads.append(head)
				if first.startswith("CONNECT"):
					conn.sendall(b"HTTP/1.1 200 OK\r\n\r\n")
					continue
				self.requests.append((name, first.removesuffix(" HTTP/1.1"), body))
				act = self._act(number)
				number += 1
				if act == "wait":
					continue
				if act == "close":
					break
				answer = json.dumps({"path": first.split()[1]}).encode()
				conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n%s" % (len(answer), answer))
				if act == "answer and close":
					break
		self.closed.release()

	def __enter__(self) -> KeepingServer:
		return self

	def __exit__(self, *error: object) -> None:
		self._listener.close()
		transport.closeConnections()


class ConnectionTests(unittest.TestCase):
	"""Which connection a request goes out on."""

	def test_requests_in_a_row_share_a_connection(self) -> None:
		with KeepingServer() as srv:
			for n in range(3):
				self.assertEqual(transport.request("GET", f"{srv.url}/{n}"), (200, {"path": f"/{n}"}))
			self.assertEqual(srv.connections, 1)

	def test_only_what_may_be_sent_twice_goes_on_a_connection_that_was_open(self) -> None:
		with KeepingServer() as srv:
			transport.request("GET", srv.url + "/a")
			transport.request("POST", srv.url + "/b", jsonBody={})
			transport.requestWithHeaders("POST", srv.url + "/c", jsonBody={}, resend=True)
			self.assertEqual([name for name, _first, _body in srv.requests], [1, 2, 1])

	def test_one_that_the_server_closed_meanwhile_is_not_used(self) -> None:
		with KeepingServer(lambda number: "answer and close") as srv:
			for n in range(3):
				transport.request("GET", f"{srv.url}/{n}")
				self.assertTrue(srv.closed.acquire(timeout=5))
			self.assertEqual([first for _name, first, _body in srv.requests], ["GET /0", "GET /1", "GET /2"])

	def test_one_that_closes_as_the_request_goes_out_is_replaced(self) -> None:
		with KeepingServer(lambda number: "close" if number else "answer") as srv:
			transport.request("GET", srv.url + "/a")
			self.assertEqual(transport.request("GET", srv.url + "/b"), (200, {"path": "/b"}))
			answer = transport.requestWithHeaders("POST", srv.url + "/c", data=b"photo", resend=True)
			self.assertEqual(answer[1], {"path": "/c"})
			self.assertEqual(
				srv.requests,
				[
					(1, "GET /a", b""),
					(1, "GET /b", b""),
					(2, "GET /b", b""),
					(2, "POST /c", b"photo"),
					(3, "POST /c", b"photo"),
				],
			)

	def test_a_new_connection_that_closes_is_lost_and_not_replaced(self) -> None:
		with KeepingServer(lambda number: "close") as srv:
			with self.assertRaises(transport.TransportError) as e:
				transport.request("GET", srv.url + "/a")
			self.assertTrue(e.exception.lost)
			self.assertEqual(len(srv.requests), 1)

	def test_a_silent_server_is_not_asked_again(self) -> None:
		with KeepingServer(lambda number: "wait" if number else "answer") as srv:
			transport.request("GET", srv.url + "/a")
			with self.assertRaises(transport.TransportError) as e:
				transport.request("GET", srv.url + "/b", timeout=0.3)
			self.assertTrue(e.exception.lost)
			self.assertEqual(len(srv.requests), 2)

	def test_each_request_has_its_own_timeout(self) -> None:
		with KeepingServer() as srv, mock.patch.object(transport, "_watch") as watch:
			timeouts: list[float | None] = []
			watch.side_effect = lambda sock: timeouts.append(sock.gettimeout())
			for timeout in (77, 5, 33):
				transport.request("GET", srv.url, timeout=timeout)
			self.assertEqual((timeouts, srv.connections), ([77, 5, 33], 1))

	def test_requests_at_once_never_share(self) -> None:
		with KeepingServer() as srv, ThreadPoolExecutor(8) as pool:

			def ask(n: int) -> None:
				self.assertEqual(transport.request("GET", f"{srv.url}/{n}")[1], {"path": f"/{n}"})

			list(pool.map(ask, range(200)))
			self.assertEqual(len(srv.requests), 200)
			self.assertLessEqual(srv.connections, 8)

	def test_opened_ahead(self) -> None:
		with KeepingServer() as srv:
			transport.openAhead(srv.url + "/")
			transport.openAhead(srv.url + "/")
			transport.request("GET", srv.url + "/a")
			self.assertEqual((srv.connections, len(srv.requests)), (1, 1))

	def test_a_request_waits_for_the_one_that_is_opening(self) -> None:
		go = threading.Event()
		real = transport._watch

		def slow(sock: socket.socket) -> None:
			if threading.current_thread().name == "ahead":
				go.wait(5)
			real(sock)

		with (
			KeepingServer() as srv,
			mock.patch.object(transport, "_watch", slow),
			ThreadPoolExecutor() as pool,
		):
			ahead = threading.Thread(target=transport.openAhead, args=(srv.url,), name="ahead")
			ahead.start()
			while not transport._spares:
				time.sleep(0.001)
			answer = pool.submit(transport.request, "GET", srv.url + "/a")
			time.sleep(0.1)
			self.assertEqual((answer.done(), len(srv.requests)), (False, 0))
			go.set()
			self.assertEqual(answer.result(5)[0], 200)
			ahead.join()
			self.assertEqual(srv.connections, 1)

	def test_one_that_cannot_be_opened_is_told_to_the_request_that_waits(self) -> None:
		def refuse(conn: Any, timeout: float) -> None:
			refused.wait(5)
			raise ConnectionRefusedError("no one there")

		refused = threading.Event()
		with (
			mock.patch.object(transport, "_ready", side_effect=refuse) as ready,
			ThreadPoolExecutor() as pool,
		):
			pool.submit(transport.openAhead, "http://127.0.0.1:9")
			while not transport._spares:
				time.sleep(0.001)
			answer = pool.submit(transport.request, "GET", "http://127.0.0.1:9/a")
			time.sleep(0.05)
			refused.set()
			with self.assertRaises(transport.TransportError) as e:
				answer.result(5)
			self.assertFalse(e.exception.lost)
			self.assertEqual(ready.call_count, 1)
			transport.openAhead("http://127.0.0.1:9")
		self.assertEqual(transport._spares, {}, "with no request waiting, nothing is left of it")
		transport.openAhead("not an address")

	def test_an_idle_one_is_closed_soon(self) -> None:
		with KeepingServer() as srv, mock.patch.object(transport, "IDLE_S", 0.1):
			transport.request("GET", srv.url)
			transport.openAhead(srv.url.replace("127.0.0.1", "localhost"))
			for _ in range(2):
				self.assertTrue(srv.closed.acquire(timeout=5))
			self.assertEqual(transport._spares, {})

	def test_all_are_closed_when_the_add_on_stops(self) -> None:
		with KeepingServer() as srv:
			with ThreadPoolExecutor(3) as pool:
				list(pool.map(lambda n: transport.request("POST", srv.url, jsonBody={}), range(3)))
			transport.closeConnections()
			for _ in range(3):
				self.assertTrue(srv.closed.acquire(timeout=5))
			self.assertEqual(transport._spares, {})

	def test_a_redirect_is_an_error_and_the_sign_in_goes_nowhere(self) -> None:
		with KeepingServer() as other:
			srv = FakeServer(lambda m, p, b: (302, {}, {"Location": other.url + "/b"}))
			try:
				with self.assertRaises(transport.HttpError) as e:
					transport.request("GET", srv.url + "/a", headers={"Authorization": "Bearer A"})
				self.assertEqual((e.exception.status, other.connections), (302, 0))
			finally:
				srv.close()

	def test_a_certificate_that_cannot_be_checked_is_said(self) -> None:
		bad = ssl.SSLCertVerificationError(1, "self-signed certificate")
		bad.reason = "CERTIFICATE_VERIFY_FAILED"
		with mock.patch("http.client.HTTPSConnection.connect", side_effect=bad):
			with self.assertRaises(transport.TransportError) as e:
				transport.request("GET", "https://127.0.0.1:9/")
		self.assertTrue(e.exception.certificate)
		self.assertFalse(e.exception.lost)

	def test_the_systems_proxy_and_its_exceptions(self) -> None:
		with KeepingServer() as proxy:
			proxies = {"http": f"http://user:p%40ss@127.0.0.1:{proxy.port}"}
			with (
				mock.patch("urllib.request.getproxies", return_value=proxies),
				mock.patch("urllib.request.proxy_bypass", side_effect=lambda host: host == "127.0.0.1"),
			):
				for n in range(2):
					self.assertEqual(transport.request("GET", "http://far.example/a")[0], 200)
				self.assertTrue(proxy.heads[0].startswith(b"CONNECT far.example:80 "))
				self.assertIn(b"Proxy-Authorization: Basic dXNlcjpwQHNz\r\n", proxy.heads[0])
				self.assertNotIn(b"Proxy-Authorization", proxy.heads[1])
				self.assertEqual(len(proxy.heads), 3, "the tunnel is kept too")
				transport.request("GET", proxy.url + "/b")
				self.assertTrue(proxy.heads[3].startswith(b"GET /b "))
			transport.closeConnections()


class MemoryStore:
	def __init__(self, tokens: oauth.Tokens | None) -> None:
		self.tokens = tokens

	def load(self) -> oauth.Tokens | None:
		return self.tokens

	def save(self, tokens: oauth.Tokens | None) -> None:
		self.tokens = tokens


class OAuthAndClientTests(unittest.TestCase):
	def test_device_flow_waits_slows_down_and_succeeds(self) -> None:
		answers = iter(
			[
				(400, {"error": "authorization_pending"}),
				(400, {"error": "slow_down"}),
				(200, {"access_token": "A", "refresh_token": "R", "expires_in": 3600}),
			],
		)

		def handle(method: str, path: str, body: bytes) -> tuple[int, Any, None]:
			status, payload = next(answers)
			return status, payload, None

		srv = FakeServer(handle)
		try:
			code = oauth.DeviceCode("dc", "ABCD-EFGH", "u", "u?code", time.time() + 60, 0.01)
			with mock.patch.object(oauth, "SLOW_DOWN_STEP_S", 0.01):
				tokens = oauth.pollDeviceFlow(srv.url, code, threading.Event())
			self.assertEqual((tokens.accessToken, tokens.refreshToken), ("A", "R"))
		finally:
			srv.close()

	def test_device_flow_denied_and_cancelled(self) -> None:
		srv = FakeServer(lambda m, p, b: (400, {"error": "access_denied"}, None))
		try:
			code = oauth.DeviceCode("dc", "X", "u", "u", time.time() + 60, 0.01)
			with self.assertRaises(oauth.SignInError) as e:
				oauth.pollDeviceFlow(srv.url, code, threading.Event())
			self.assertEqual(e.exception.reason, oauth.SignInError.DENIED)
			cancel = threading.Event()
			cancel.set()
			with self.assertRaises(oauth.SignInError) as e:
				oauth.pollDeviceFlow(srv.url, code, cancel)
			self.assertEqual(e.exception.reason, oauth.SignInError.CANCELLED)
		finally:
			srv.close()

	def test_client_refreshes_an_expired_token_and_retries_a_401(self) -> None:
		seen: list[str] = []

		def handle(method: str, path: str, body: bytes) -> tuple[int, Any, None]:
			if path == oauth.TOKEN_PATH:
				return 200, {"access_token": f"new{len(seen)}", "expires_in": 3600}, None
			auth = srv.requests[-1][2].get("Authorization", "")
			seen.append(auth)
			if auth == "Bearer new0":
				return 401, {"detail": "expired"}, None
			return 200, {"jobs": [job("a", "complete")]}, None

		srv = FakeServer(handle)
		try:
			store = MemoryStore(oauth.Tokens("old", "R", time.time() - 10))
			c = client.Client(srv.url, store)
			self.assertEqual(len(c.jobs()), 1)
			self.assertEqual(seen, ["Bearer new0", "Bearer new1"])
			assert store.tokens is not None
			self.assertEqual(store.tokens.refreshToken, "R")  # not rotated: kept
		finally:
			srv.close()

	def test_jobs_sends_the_etag_back_and_keeps_the_list_on_304(self) -> None:
		lists = {'"v1"': [job("a", "running")], '"v2"': [job("a", "complete")]}
		current = ['"v1"']

		def handle(method: str, path: str, body: bytes) -> tuple[int, Any, dict[str, str]]:
			tag = current[0]
			if srv.requests[-1][2].get("If-None-Match") == tag:
				return 304, b"", {"ETag": tag}
			return 200, {"jobs": lists[tag]}, {"ETag": tag}

		srv = FakeServer(handle)
		try:
			c = client.Client(srv.url, MemoryStore(oauth.Tokens("A", "R", time.time() + 3600)))
			self.assertEqual([j["state"] for j in c.jobs()], ["running"])
			self.assertNotIn("If-None-Match", srv.requests[-1][2])
			self.assertEqual([j["state"] for j in c.jobs()], ["running"])
			self.assertEqual(srv.requests[-1][2].get("If-None-Match"), '"v1"')
			current[0] = '"v2"'
			self.assertEqual([j["state"] for j in c.jobs()], ["complete"])
			self.assertEqual([j["state"] for j in c.jobs()], ["complete"])
			self.assertEqual(srv.requests[-1][2].get("If-None-Match"), '"v2"')
			# A sign-in change forgets the tag.
			c.setTokens(oauth.Tokens("B", "R", time.time() + 3600))
			c.jobs()
			self.assertNotIn("If-None-Match", srv.requests[-1][2])
		finally:
			srv.close()

	def test_jobs_reads_every_page_and_each_page_has_its_own_etag(self) -> None:
		first = "/api/v1/jobs/?" + urlencode({"limit": 200})
		second = "/api/v1/jobs/?" + urlencode({"limit": 200, "cursor": "older=="})
		pages = {
			first: {"jobs": [job("a", "running")], "next": "older=="},
			second: {"jobs": [job("b", "complete")], "next": None},
		}
		answered: list[tuple[str, int]] = []

		def handle(method: str, path: str, body: bytes) -> tuple[int, Any, dict[str, str]]:
			page = pages[path]
			tag = json.dumps(page)
			status = 304 if srv.requests[-1][2].get("If-None-Match") == tag else 200
			answered.append((path, status))
			return status, page if status == 200 else b"", {"ETag": tag}

		srv = FakeServer(handle)
		try:
			c = client.Client(srv.url, MemoryStore(oauth.Tokens("A", "R", time.time() + 3600)))
			self.assertEqual([j["job_id"] for j in c.jobs()], ["a", "b"])
			pages[second] = {"jobs": [job("b", "running")], "next": None}
			self.assertEqual([j["state"] for j in c.jobs()], ["running", "running"])
			self.assertEqual(answered, [(first, 200), (second, 200), (first, 304), (second, 200)])
		finally:
			srv.close()

	def test_revoked_refresh_signs_out(self) -> None:
		srv = FakeServer(lambda m, p, b: (400, {"error": "invalid_grant"}, None))
		try:
			store = MemoryStore(oauth.Tokens("old", "R", time.time() - 10))
			c = client.Client(srv.url, store)
			with self.assertRaises(client.SignedOut):
				c.jobs()
			self.assertIsNone(store.tokens)
			self.assertFalse(c.signedIn())
		finally:
			srv.close()

	def test_untimed_script_downloads_signed_in_and_retries_a_401(self) -> None:
		auths: list[str] = []

		def handle(method: str, path: str, body: bytes) -> tuple[int, Any, dict[str, str] | None]:
			if path == oauth.TOKEN_PATH:
				return 200, {"access_token": "renewed", "expires_in": 3600}, None
			auths.append(srv.requests[-1][2].get("Authorization", ""))
			if len(auths) == 1:
				return 401, {"detail": "expired"}, None
			self.assertIn("timestamps=false", path)
			return 200, SCRIPT_BYTES, None

		srv = FakeServer(handle)
		try:
			store = MemoryStore(oauth.Tokens("A", "R", time.time() + 3600))
			c = client.Client(srv.url, store)
			with tempfile.TemporaryDirectory() as d:
				file = {"kind": media.SCRIPT_UNTIMED, "output_id": "o1"}
				dest = c.downloadFile(file, "clip description script without timestamps", d)
				self.assertEqual(os.path.basename(dest), "clip description script without timestamps.txt")
				with open(dest, "rb") as f:
					self.assertEqual(f.read(), SCRIPT_BYTES)
			self.assertEqual(auths, ["Bearer A", "Bearer renewed"])
		finally:
			srv.close()

	def test_dispatch_sends_the_price_and_the_kind_of_credit_it_is_in(self) -> None:
		srv = FakeServer(lambda m, p, b: (200, {"state": "running"}, None))
		try:
			c = client.Client(srv.url, MemoryStore(oauth.Tokens("A", "R", time.time() + 3600)))
			choices = {
				"preset": "standard",
				"pipeline": "pipeline_v1_revision",
				"parent_run": "r1",
				"params": {},
			}
			c.dispatchJob("j1", choices, 1, "revision")
			c.dispatchJob("j1", choices, 1200)
			[first, second] = [(path, json.loads(body)) for _m, path, _h, body in srv.requests]
			self.assertEqual(first[0], "/api/v1/jobs/j1/dispatch/")
			self.assertEqual(
				first[1], dict(choices, expected_cost_credits=1, expected_credit_type="revision")
			)
			self.assertEqual(second[1], dict(choices, expected_cost_credits=1200))
		finally:
			srv.close()

	def test_billing_is_the_summary_as_it_comes(self) -> None:
		summary = {"balances": {"describe_video": 500}, "plan": None, "waiting": [], "something_new": 1}
		srv = FakeServer(lambda m, p, b: (200, summary, None))
		try:
			c = client.Client(srv.url, MemoryStore(oauth.Tokens("A", "R", time.time() + 3600)))
			self.assertEqual(c.billing(), summary)
			self.assertEqual([(m, p) for m, p, _h, _b in srv.requests], [("GET", "/api/v1/billing/")])
		finally:
			srv.close()

	def test_a_revisions_report_is_read_through_its_outputs_link(self) -> None:
		report = {"version": 1, "request": "Name Amy.", "items": [{"id": 1, "outcome": "done"}]}
		answers: list[Any] = [report]

		def handle(method: str, path: str, body: bytes) -> tuple[int, Any, None]:
			if path == "/api/v1/outputs/rep/download/":
				return 200, {"url": srv.url + "/storage/rep.json", "filename": "rep.json"}, None
			return 200, answers[0], None

		srv = FakeServer(handle)
		try:
			c = client.Client(srv.url, MemoryStore(oauth.Tokens("A", "R", time.time() + 3600)))
			self.assertEqual(c.revisionReport("rep"), report)
			self.assertNotIn("Authorization", srv.requests[-1][2], "the link is signed, and gets no sign-in")
			answers[0] = ["not", "a", "report"]
			with self.assertRaises(ValueError):
				c.revisionReport("rep")
		finally:
			srv.close()

	def test_sign_out_forgets_tokens_even_when_offline(self) -> None:
		store = MemoryStore(oauth.Tokens("A", "R", time.time() + 3600))
		c = client.Client("http://127.0.0.1:9", store)
		with self.assertRaises(transport.TransportError):
			c.signOut()
		self.assertIsNone(store.tokens)

	def test_tokens_round_trip(self) -> None:
		t = oauth.Tokens("A", "R", 123.0)
		self.assertEqual(t.clientId, oauth.CLIENT_ID)
		self.assertEqual(oauth.Tokens.fromDict(t.toDict()), t)
		self.assertIsNone(oauth.Tokens.fromDict({"access": "A"}))
		t.account, t.organization = "amy", "org1"
		self.assertEqual(oauth.Tokens.fromDict(t.toDict()), t)
		# A saved sign-in without the account and the organization still loads.
		old = oauth.Tokens.fromDict({"access": "A", "refresh": "R", "expires": 123.0})
		assert old is not None
		self.assertEqual((old.clientId, old.account, old.organization), (oauth.CLIENT_ID, "", ""))

	def _deviceFlow(self, known: set[str]) -> tuple[oauth.DeviceCode, oauth.Tokens, list[str]]:
		"""Sign in against a server that knows the clients in `known`; return what each request named."""
		named: list[str] = []

		def handle(method: str, path: str, body: bytes) -> tuple[int, Any, None]:
			clientId = parse_qs(body.decode())["client_id"][0]
			named.append(clientId)
			if clientId not in known:
				return (
					400,
					{"error": "invalid_request", "error_description": "Not known."},
					None,
				)
			if path == oauth.DEVICE_CODE_PATH:
				return (
					200,
					{"device_code": "dc", "user_code": "X", "verification_uri": "u", "expires_in": 60},
					None,
				)
			return 200, {"access_token": "A", "refresh_token": "R", "expires_in": 3600}, None

		srv = FakeServer(handle)
		try:
			code = oauth.startDeviceFlow(srv.url)
			code.interval = 0.01
			tokens = oauth.pollDeviceFlow(srv.url, code, threading.Event())
			return code, tokens, named
		finally:
			srv.close()

	def test_device_flow_uses_the_add_ons_own_client(self) -> None:
		code, tokens, named = self._deviceFlow({oauth.CLIENT_ID})
		self.assertEqual((code.clientId, tokens.clientId), (oauth.CLIENT_ID, oauth.CLIENT_ID))
		self.assertEqual(named, [oauth.CLIENT_ID, oauth.CLIENT_ID])

	def test_a_sign_in_that_is_refused_is_asked_for_once(self) -> None:
		named: list[str] = []

		def handle(method: str, path: str, body: bytes) -> tuple[int, Any, None]:
			named.append(parse_qs(body.decode())["client_id"][0])
			return 400, {"error": "invalid_request", "error_description": "Not known."}, None

		srv = FakeServer(handle)
		try:
			with self.assertRaises(transport.HttpError):
				oauth.startDeviceFlow(srv.url)
		finally:
			srv.close()
		self.assertEqual(named, [oauth.CLIENT_ID])

	def test_refresh_and_sign_out_name_the_tokens_client(self) -> None:
		# A sign-in is renewed and ended under the name that was saved with it.
		issuedTo = "another-name"
		named: list[tuple[str, str]] = []

		def handle(method: str, path: str, body: bytes) -> tuple[int, Any, None]:
			if path in (oauth.TOKEN_PATH, oauth.REVOKE_PATH):
				named.append((path, parse_qs(body.decode())["client_id"][0]))
				return 200, {"access_token": "new", "expires_in": 3600}, None
			return 200, {"jobs": []}, None

		srv = FakeServer(handle)
		try:
			store = MemoryStore(oauth.Tokens("old", "R", time.time() - 10, issuedTo))
			c = client.Client(srv.url, store)
			c.jobs()
			assert store.tokens is not None
			self.assertEqual(store.tokens.clientId, issuedTo)
			c.signOut()
			self.assertEqual(
				named,
				[
					(oauth.TOKEN_PATH, issuedTo),
					(oauth.REVOKE_PATH, issuedTo),
					(oauth.REVOKE_PATH, issuedTo),
				],
			)
		finally:
			srv.close()


class OrganizationTests(unittest.TestCase):
	def _signedIn(self, srv: FakeServer) -> client.Client:
		return client.Client(srv.url, MemoryStore(oauth.Tokens("A", "R", time.time() + 3600)))

	def test_every_call_names_the_default_organization_asked_for_once(self) -> None:
		srv = FakeServer(lambda m, p, b: (200, {}, None))
		try:
			c = self._signedIn(srv)
			c.features()
			c.jobs()
			c.createIngress("a.mp4", "video/mp4", 5)
			c.saveJobDefaults({})
			c.describeImage(photo(), b"photo")
			c.askAboutImage("ab12", "What does it say?")
			self.assertEqual(srv.named, ["org1"] * 6)
			self.assertEqual(srv.organizationsAsked, 1)
		finally:
			srv.close()

	def test_who_is_signed_in_is_saved_with_the_sign_in_and_not_asked_for_after_a_restart(self) -> None:
		def handle(method: str, path: str, body: bytes) -> tuple[int, Any, None]:
			if path == oauth.TOKEN_PATH:
				return 200, {"access_token": "new", "expires_in": 3600}, None
			return 200, {}, None

		srv = FakeServer(handle)
		try:
			# A saved sign-in that has neither the account nor the organization.
			old = oauth.Tokens.fromDict({"access": "A", "refresh": "R", "expires": time.time() + 3600})
			store = MemoryStore(old)
			client.Client(srv.url, store).jobs()
			client.Client(srv.url, store).jobs()
			self.assertEqual((srv.named, srv.organizationsAsked), (["org1"] * 2, 1))
			# Renewing the access token keeps it.
			assert store.tokens is not None
			store.tokens.expiresAt = 0
			client.Client(srv.url, store).jobs()
			self.assertEqual((store.tokens.accessToken, store.tokens.organization), ("new", "org1"))
			client.Client(srv.url, store).jobs()
			self.assertEqual((srv.named[-1], srv.organizationsAsked), ("org1", 1))
			self.assertEqual(client.Client(srv.url, store).account(), "amy")
			self.assertEqual(srv.organizationsAsked, 1)
		finally:
			srv.close()

	def test_the_account_is_the_one_signed_in_and_known_offline(self) -> None:
		srv = FakeServer(lambda m, p, b: (200, {}, None))
		try:
			c = self._signedIn(srv)
			self.assertEqual(c.account(), "amy")
			srv.account = "ben"
			c.setTokens(oauth.Tokens("B", "R", time.time() + 3600))
			self.assertEqual(c.account(), "ben")
			self.assertEqual(srv.organizationsAsked, 2)
			# With no account id in the answer, the add-on takes it that image descriptions are not offered.
			srv.account = ""
			c.setTokens(oauth.Tokens("C", "R", time.time() + 3600))
			with self.assertRaises(transport.HttpError) as e:
				c.account()
			self.assertEqual(e.exception.code, "images_unavailable")
			c.jobs()
			store = MemoryStore(oauth.Tokens("A", "R", 0, account="amy"))
			self.assertEqual(client.Client("http://127.0.0.1:9", store).account(), "amy")
			with self.assertRaises(client.SignedOut):
				client.Client("http://127.0.0.1:9", MemoryStore(None)).account()
		finally:
			srv.close()

	def test_an_answer_for_someone_who_has_signed_out_meanwhile_is_not_saved(self) -> None:
		store = MemoryStore(oauth.Tokens("A", "R", time.time() + 3600))
		c = client.Client("http://127.0.0.1:9", store)
		theirs = oauth.Tokens("B", "R", time.time() + 3600)

		def signInMeanwhile(*args: Any) -> Any:
			c.setTokens(theirs)
			return {"organizations": [{"id": "org1"}]}

		with mock.patch.object(c, "call", side_effect=signInMeanwhile):
			self.assertEqual(c.organization(), "org1")
		self.assertEqual(store.tokens, theirs)

	def test_threads_that_ask_at_once_share_one_answer(self) -> None:
		srv = FakeServer(lambda m, p, b: (200, {}, None))
		try:
			c = self._signedIn(srv)
			with ThreadPoolExecutor(5) as pool:
				for call in [pool.submit(c.call, "GET", "/api/v1/limits/") for _ in range(5)]:
					call.result()
			self.assertEqual((srv.named, srv.organizationsAsked), (["org1"] * 5, 1))
		finally:
			srv.close()

	def test_threads_that_ask_at_once_share_one_failure_and_the_next_asks_again(self) -> None:
		c = client.Client("http://127.0.0.1:9", MemoryStore(oauth.Tokens("A", "R", time.time() + 3600)))

		def fail(*args: Any, **options: Any) -> Any:
			time.sleep(0.3)
			raise transport.TransportError("offline")

		with mock.patch.object(transport, "requestWithHeaders", side_effect=fail) as asked:
			with ThreadPoolExecutor(5) as pool:
				for call in [pool.submit(c.jobs) for _ in range(5)]:
					self.assertIsInstance(call.exception(), transport.TransportError)
			self.assertEqual(asked.call_count, 1)
			with self.assertRaises(transport.TransportError):
				c.jobs()
			self.assertEqual(asked.call_count, 2)

	def test_signing_in_as_someone_else_asks_again(self) -> None:
		srv = FakeServer(lambda m, p, b: (200, {}, None))
		try:
			c = self._signedIn(srv)
			c.jobs()
			srv.organizations = [{"id": "theirs"}]
			c.setTokens(oauth.Tokens("B", "R", time.time() + 3600))
			c.jobs()
			self.assertEqual(srv.named, ["org1", "theirs"])
		finally:
			srv.close()

	def test_leaving_the_organization_is_told_and_the_next_call_uses_the_one_left(self) -> None:
		def handle(method: str, path: str, body: bytes) -> tuple[int, Any, None]:
			if srv.named[-1] not in [o["id"] for o in srv.organizations]:
				return 404, {"code": "organization_not_found", "detail": "no such organization"}, None
			return 200, {"of": srv.named[-1]}, None

		srv = FakeServer(handle)
		try:
			c = self._signedIn(srv)
			self.assertEqual(c.features(), {"of": "org1"})
			srv.organizations = [{"id": "org2"}]
			with self.assertRaises(transport.HttpError) as e:
				c.jobs()
			self.assertEqual(e.exception.code, "organization_not_found")
			saved = c._store.load()
			assert saved is not None
			self.assertEqual(saved.organization, "", "forgotten in the saved sign-in too")
			self.assertEqual(c.features(), {"of": "org2"}, "not what was kept for the one they left")
			srv.organizations = []
			with self.assertRaises(transport.HttpError):
				c.jobs()
			with self.assertRaises(transport.HttpError) as e:
				c.jobs()
			self.assertEqual(e.exception.code, "organization_not_found", "they are in none at all")
		finally:
			srv.close()


class VoicesTests(unittest.TestCase):
	def test_each_voice_comes_with_its_language(self) -> None:
		spanish = {"language": "es", "name": "Spanish", "native_name": "Español", "beta": True}
		voices = [
			{"voice_id": "mateo", "display_name": "Mateo", "language": "es", "is_default": False},
			{"voice_id": "odd", "display_name": "Odd", "language": "xx", "is_default": False},
		]
		srv = FakeServer(lambda m, p, b: (200, {"languages": [spanish], "voices": voices}, None))
		try:
			c = client.Client(srv.url, MemoryStore(oauth.Tokens("A", "R", time.time() + 3600)))
			self.assertEqual([v["language"] for v in c.voices()], [spanish, None])
			self.assertEqual([v["voice_id"] for v in c.voices()], ["mateo", "odd"])
		finally:
			srv.close()


class BalanceTests(unittest.TestCase):
	def test_balance_uses_the_light_read(self) -> None:
		srv = FakeServer(lambda m, p, b: (200, {"balances": {"describe_video": 750}}, None))
		try:
			c = client.Client(srv.url, MemoryStore(oauth.Tokens("A", "R", time.time() + 3600)))
			self.assertEqual((c.balance(), c.balance()), (750, 750))
			self.assertEqual([r[1] for r in srv.requests], ["/api/v1/billing/balances/"] * 2)
		finally:
			srv.close()


class NewJobClientTests(unittest.TestCase):
	"""What the New job form asks SceneTell beyond the price, as the web app's page does."""

	def _client(self, handle: Any) -> tuple[FakeServer, client.Client]:
		srv = FakeServer(handle)
		self.addCleanup(srv.close)
		return srv, client.Client(srv.url, MemoryStore(oauth.Tokens("A", "R", time.time() + 3600)))

	def test_who_may_change_the_defaults_comes_with_the_defaults(self) -> None:
		body = {"params": {"speech.voice": "ava"}, "can_edit": False}
		srv, c = self._client(lambda m, p, b: (200, body, None))
		self.assertEqual(c.jobDefaults(), {"speech.voice": "ava"})
		self.assertFalse(c.canEditJobDefaults())
		self.assertEqual([r[1] for r in srv.requests], ["/api/v1/organization/job_defaults/"])
		# When the answer doesn't say, the person may try, and SceneTell refuses if it must.
		srv, c = self._client(lambda m, p, b: (200, {"params": {}}, None))
		self.assertTrue(c.canEditJobDefaults())

	def test_the_window_that_changes_the_defaults_asks_for_them_afresh(self) -> None:
		body = {"params": {"speech.voice": "ava"}, "can_edit": True}
		srv, c = self._client(lambda m, p, b: (200, body, None))
		c.jobDefaults()
		c.jobDefaults()
		self.assertEqual(len(srv.requests), 1, "the New job form's windows share one answer")
		body["params"] = {"speech.voice": "leo"}
		self.assertEqual(c.jobDefaults(fresh=True), {"speech.voice": "leo"})
		self.assertEqual(len(srv.requests), 2)
		# Who may change them came with that answer.
		self.assertTrue(c.canEditJobDefaults())
		self.assertEqual(len(srv.requests), 2)

	def test_a_default_is_cleared_with_a_null_and_only_what_is_named_is_sent(self) -> None:
		srv, c = self._client(lambda m, p, b: (200, {"params": {"speech.voice": "ava"}}, None))
		c.jobDefaults()
		changes = {"speech.voice": "ava", "speech.overlap": None}
		self.assertEqual(c.saveJobDefaults(changes), {"speech.voice": "ava"})
		method, path, _headers, sent = srv.requests[-1]
		self.assertEqual((method, path), ("PATCH", "/api/v1/organization/job_defaults/"))
		self.assertEqual(json.loads(sent), {"params": {"speech.voice": "ava", "speech.overlap": None}})
		# The next window asks what the defaults are now.
		c.jobDefaults()
		self.assertEqual([r[0] for r in srv.requests], ["GET", "PATCH", "GET"])

	def test_the_billing_summary_is_asked_for_each_time(self) -> None:
		srv, c = self._client(lambda m, p, b: (200, {"plan": {"key": "pro"}, "locked": False}, None))
		self.assertEqual(c.billing(), {"plan": {"key": "pro"}, "locked": False})
		c.billing()
		self.assertEqual([r[:2] for r in srv.requests], [("GET", "/api/v1/billing/")] * 2)
		srv, c = self._client(lambda m, p, b: (404, {"code": "billing_disabled"}, None))
		with self.assertRaises(transport.HttpError):
			c.billing()

	def test_duplicates_are_asked_for_by_the_files_size(self) -> None:
		jobs = [
			{"job_id": "j", "name": "Film", "created_at": "2026-12-17T21:05:00Z", "status": "in_progress"}
		]
		srv, c = self._client(lambda m, p, b: (200, {"jobs": jobs}, None))
		self.assertEqual(c.duplicates(1234), jobs)
		method, path, _headers, sent = srv.requests[0]
		self.assertEqual(
			(method, path, json.loads(sent)), ("POST", "/api/v1/ingress/duplicates/", {"size_bytes": 1234})
		)
		srv, c = self._client(lambda m, p, b: (200, {}, None))
		self.assertEqual(c.duplicates(1), [])

	def test_a_voices_sample_is_saved_as_the_person_signed_in(self) -> None:
		wav = b"RIFF" + bytes(40)
		srv, c = self._client(lambda m, p, b: (200, wav, None))
		with tempfile.TemporaryDirectory() as folder:
			dest = os.path.join(folder, "sample.wav")
			c.voiceSample("ava/1", dest)
			with open(dest, "rb") as f:
				self.assertEqual(f.read(), wav)
			self.assertEqual(os.listdir(folder), ["sample.wav"])
		method, path, headers, _sent = srv.requests[0]
		self.assertEqual((method, path), ("GET", "/api/v1/voices/ava%2F1/sample/"))
		self.assertEqual(headers.get("Authorization"), "Bearer A")
		self.assertEqual(srv.named, ["org1"])


class ImageQuestionTests(unittest.TestCase):
	def test_describe_sends_a_copy_and_names_the_image_itself_and_the_persons_choices(self) -> None:
		answer = {"image_id": "ab12", "description": "A red bicycle.", "title": "Bicycle"}
		srv = FakeServer(lambda m, p, b: (200, answer, None))
		screen = ImageChat("the screen", data=b"photo", contentType="image/jpeg")
		screen.load()
		try:
			c = self._client(srv.url)
			heic = ImageChat("a.heic", "a.heic", PHOTO, "image/heic")
			for chat, length, copied, body, contentType in (
				(photo(path="bike.png"), "short", True, b"1.0 of photo", "image/jpeg"),
				(photo(path="bike.png"), "long", True, b"8.0 of photo", "image/jpeg"),
				# A picture of the screen is a large copy already.
				(screen, "short", True, b"1.0 of photo", "image/jpeg"),
				(screen, "long", True, b"photo", "image/jpeg"),
				# Windows can't copy these. SceneTell can tell what is wrong only while it is waited for.
				(heic, "short", False, b"photo", "image/heic"),
				(heic, "long", False, b"photo", "image/heic"),
				(photo(path="bike.jpg"), "long", False, b"photo", "image/jpeg"),
			):
				chat.adult, chat.language, chat.length = True, "pt_BR", length
				with (
					self.subTest(chat.name, length=length),
					self._copies() if copied else contextlib.nullcontext(),
				):
					self.assertEqual(c.describeImage(chat, b"photo")["title"], "Bicycle")
					_method, path, headers, sent = srv.requests[-1]
					wait = "&wait=off" if length == "long" and copied else ""
					self.assertEqual(
						path,
						f"/api/v1/images/describe/?adult=on&length={length}&lang=pt_BR&source={PHOTO}{wait}",
					)
					self.assertEqual((sent, headers["Content-Type"]), (body, contentType))
					self.assertNotIn("bike", str(headers), "the file's name is the person's own")
		finally:
			srv.close()

	def _copies(self) -> Any:
		return mock.patch.object(client.picture, "jpeg", lambda data, size: f"{size} of ".encode() + data)

	def test_the_persons_request_for_a_new_description_goes_along_each_time(self) -> None:
		srv = DroppingServer(drops=1, answer={"image_id": "cd34"})
		heads: list[bytes] = []
		real = transport.requestWithHeaders

		def request(method: str, url: str, **options: Any) -> Any:
			heads.append(url.partition("?")[2].encode())
			return real(method, url, **options)

		try:
			with (
				mock.patch.object(client, "RESEND_EVERY_S", 0.01),
				mock.patch.object(transport, "requestWithHeaders", request),
			):
				c = self._client(srv.url)
				chat = photo(again="t0ken", imageId="cd34")
				c.describeImage(chat, b"photo")
				c.restoreImage(chat, b"photo")
		finally:
			srv.close()
		described, resent, restored = heads[1:]
		self.assertEqual(
			described,
			f"adult=off&length=short&lang=en&again=t0ken&source={PHOTO}&organization=org1".encode(),
		)
		self.assertEqual(resent, described, "with the same token, so it is paid for once")
		self.assertEqual(restored, b"adult=off&length=short&lang=en&again=t0ken&organization=org1")

	WAITING = {"image_id": "ab12", "pending": True, "title": "", "description": ""}
	DONE = {"image_id": "ab12", "pending": False, "title": "Red bike", "description": "A red bicycle."}

	def _described(self, length: str, *answers: tuple[int, Any]) -> tuple[Any, list[str]]:
		"""What `describeImage` gives when SceneTell answers so, or the refusal's code, and what it was sent."""
		left = list(answers)
		srv = FakeServer(lambda m, p, b: (*left.pop(0), None))
		try:
			with (
				self._copies(),
				mock.patch.object(client, "CHECK_EVERY_S", 0.01),
				mock.patch.object(client, "FIRST_CHECK_S", 0.02),
			):
				found: Any = self._client(srv.url).describeImage(photo(path="a.jpg", length=length), b"photo")
		except transport.HttpError as e:
			found = e.code
		finally:
			srv.close()
		return found, [f"{method} {path.partition('?')[0]}" for method, path, _headers, _body in srv.requests]

	def test_a_short_description_is_waited_for(self) -> None:
		describe = "POST /api/v1/images/describe/"
		self.assertEqual(self._described("short", (200, self.DONE)), (self.DONE, [describe]))

	def test_a_long_description_is_checked_for_until_it_is_in(self) -> None:
		describe, check = "POST /api/v1/images/describe/", "GET /api/v1/images/ab12/"
		waiting, done = (200, self.WAITING), (200, self.DONE)
		self.assertEqual(
			self._described("long", waiting, waiting, done), (self.DONE, [describe, check, check])
		)
		# SceneTell has it already.
		self.assertEqual(self._described("long", done), (self.DONE, [describe]))
		failed = (502, {"code": "image_unavailable", "detail": "No."})
		self.assertEqual(self._described("long", waiting, failed)[0], "image_unavailable")

	def test_a_check_whose_connection_drops_for_a_moment_is_made_again(self) -> None:
		c = self._client("http://127.0.0.1:9")
		gone = transport.TransportError("no network")
		with (
			self._copies(),
			mock.patch.object(client, "CHECK_EVERY_S", 0.01),
			mock.patch.object(client, "FIRST_CHECK_S", 0),
			mock.patch.object(client, "RESEND_FOR_S", 0.1),
			mock.patch.object(c, "_postImage", return_value=self.WAITING),
			mock.patch.object(c, "call", side_effect=[gone, gone, self.DONE]) as call,
		):
			self.assertEqual(c.describeImage(photo(length="long"), b"photo"), self.DONE)
			call.side_effect = gone
			with self.assertRaises(transport.TransportError):
				c.describeImage(photo(length="long"), b"photo")

	def test_getting_ready_renews_the_sign_in_opens_a_connection_and_never_fails(self) -> None:
		srv = FakeServer(lambda m, p, b: (200, {"access_token": "new", "expires_in": 3600}, None))
		self.addCleanup(transport.closeConnections)
		try:
			store = MemoryStore(oauth.Tokens("old", "R", 0))
			with mock.patch.object(transport, "openAhead") as openAhead:
				client.Client(srv.url, store).getReady()
				openAhead.assert_called_once_with(srv.url)
				assert store.tokens is not None
				self.assertEqual(store.tokens.accessToken, "new")
				client.Client(srv.url, MemoryStore(None)).getReady()
				openAhead.assert_called_once()
			self._client("http://127.0.0.1:9").getReady()
		finally:
			srv.close()

	def test_ask_sends_only_the_question_for_the_kept_image(self) -> None:
		seen: dict[str, Any] = {}

		def handle(method: str, path: str, body: bytes) -> tuple[int, Any, None]:
			seen["path"] = path
			seen["body"] = json.loads(body)
			return 200, {"answer": "It says Stop.", "free_remaining": 2}, None

		srv = FakeServer(handle)
		try:
			c = client.Client(srv.url, MemoryStore(oauth.Tokens("A", "R", time.time() + 3600)))
			result = c.askAboutImage("ab12/cd", "What does it say?", language="fr")
			self.assertEqual(result["answer"], "It says Stop.")
			self.assertEqual(seen["path"], "/api/v1/images/ab12%2Fcd/ask/?lang=fr")
			self.assertEqual(seen["body"], {"question": "What does it say?"})
			self.assertEqual(srv.requests[-1][2]["Authorization"], "Bearer A")
		finally:
			srv.close()

	def test_restore_sends_the_image_and_its_conversation_as_one_form(self) -> None:
		chat = ImageChat("Möwe.png", contentType="image/png", imageId="ab12", adult=True, language="de")
		chat.title, chat.description, chat.turns = (
			"Gull",
			"A gull.",
			[("Wo?", "Am Möwenfels."), ("Who?", "It.")],
		)
		image = b"\x89PNG\r\n\0\xff--\r\n"
		srv = DroppingServer(drops=1, answer={"image_id": "ab12"})
		try:
			with mock.patch.object(client, "RESEND_EVERY_S", 0.01):
				self._client(srv.url).restoreImage(chat, image)
			self.assertEqual(len(set(srv.requests)), 1, "the same bytes after a lost connection")
			body = srv.requests[-1]
		finally:
			srv.close()
		seen: dict[str, Any] = {}

		def handle(method: str, path: str, sent: bytes) -> tuple[int, Any, None]:
			seen.update(path=path, body=sent)
			return 200, {"image_id": "ab12"}, None

		server = FakeServer(handle)
		try:
			self._client(server.url).restoreImage(chat, image)
			contentType = server.requests[-1][2]["Content-Type"]
		finally:
			server.close()
		self.assertEqual(seen["path"], "/api/v1/images/ab12/restore/?adult=on&length=short&lang=de")
		form = email.message_from_bytes(
			f"Content-Type: {contentType}\r\n\r\n".encode() + seen["body"], policy=email.policy.HTTP
		)
		parts = {part.get_param("name", header="content-disposition"): part for part in form.iter_parts()}
		self.assertEqual(set(parts), {"image", "conversation"})
		self.assertEqual(len(body), len(seen["body"]))
		self.assertTrue(parts["image"].get_filename(), "without a name, it would be taken for text")
		self.assertEqual(parts["image"].get_content_type(), "image/png")
		self.assertIn(b"\r\n\r\n" + image + b"\r\n--", seen["body"])
		self.assertEqual(
			json.loads(parts["conversation"].get_payload(decode=True)),
			{
				"title": "Gull",
				"description": "A gull.",
				"turns": [["Wo?", "Am Möwenfels."], ["Who?", "It."]],
			},
		)

	def test_restore_sends_the_newest_of_a_conversation_that_is_too_long(self) -> None:
		"""The add-on sends at most 50 questions, the next one included, and 200,000 characters."""
		short = [(f"{n}?", "Yes.") for n in range(80)]
		long = [(f"{n}?", "x" * 9000) for n in range(40)]
		for turns, count in ((short, 49), (long, 22), ([("?", "x" * 200_000)], 0)):
			with self.subTest(count=count):
				chat = ImageChat("a.png", imageId="ab12", description="A gull.", turns=turns)
				srv = DroppingServer(drops=0, answer={"image_id": "ab12"})
				try:
					self._client(srv.url).restoreImage(chat, b"photo")
				finally:
					srv.close()
				sent = json.loads(re.search(rb"\{.*\}", srv.requests[-1])[0])  # type: ignore[index]
				self.assertEqual(sent["turns"], [list(turn) for turn in turns[len(turns) - count :]])

	def _client(self, url: str) -> client.Client:
		return client.Client(url, MemoryStore(oauth.Tokens("A", "R", time.time() + 3600)))

	def test_a_lost_connection_sends_the_same_thing_again(self) -> None:
		"""SceneTell answers it with what the first one brought, paid for once."""
		for ask in (False, True):
			with self.subTest(ask=ask), mock.patch.object(client, "RESEND_EVERY_S", 0.01):
				srv = DroppingServer(drops=2, answer={"answer": "Stop.", "description": "A sign."})
				try:
					c = self._client(srv.url)
					if ask:
						self.assertEqual(c.askAboutImage("ab12", "What does it say?")["answer"], "Stop.")
					else:
						found = c.describeImage(photo(), b"photo")
						self.assertEqual(found["description"], "A sign.")
					self.assertEqual(len(srv.requests), 3)
					self.assertEqual(len(set(srv.requests)), 1, "the same bytes each time")
				finally:
					srv.close()

	def test_a_connection_that_stays_lost_is_given_up_soon(self) -> None:
		srv = DroppingServer(drops=10**6)
		try:
			with (
				mock.patch.object(client, "RESEND_EVERY_S", 0.05),
				mock.patch.object(client, "RESEND_FOR_S", 0.3),
				self.assertRaises(transport.TransportError),
			):
				began = time.monotonic()
				self._client(srv.url).askAboutImage("ab12", "What does it say?")
			self.assertLess(time.monotonic() - began, 5)
			self.assertGreater(len(srv.requests), 1)
		finally:
			srv.close()

	def test_someone_offline_hears_so_at_once(self) -> None:
		with mock.patch.object(client.time, "sleep") as slept, self.assertRaises(transport.TransportError):
			self._client("http://127.0.0.1:9").describeImage(photo(), b"photo")
		slept.assert_not_called()

	def test_a_silent_server_is_waited_for_once(self) -> None:
		"""A live server that never answers uses up the wait, and is not asked again."""
		answered = threading.Event()

		def handle(method: str, path: str, body: bytes) -> tuple[int, Any, None]:
			answered.wait(5)
			return 200, {}, None

		srv = FakeServer(handle)
		try:
			with (
				mock.patch.object(client, "ANSWER_WITHIN_S", 0.3),
				self.assertRaises(transport.TransportError),
			):
				self._client(srv.url).askAboutImage("ab12", "What does it say?")
			self.assertEqual(len(srv.requests), 1)
		finally:
			answered.set()
			srv.close()

	def test_while_another_device_has_images_described_one_is_sent_again_a_few_times(self) -> None:
		busy = (429, {"code": "image_in_progress", "detail": "Others are."}, None)
		done = (200, {"description": "A sign."}, None)
		for answers, expected in (([busy, busy, done], "A sign."), ([busy] * 9, "image_in_progress")):
			with self.subTest(expected=expected):
				left = list(answers)
				srv = FakeServer(lambda m, p, b: left.pop(0))
				try:
					with mock.patch.object(client, "BUSY_PAUSES_S", (0.01, 0.02)):
						found = self._client(srv.url).describeImage(photo(), b"photo")
					self.assertEqual(found["description"], expected)
				except transport.HttpError as e:
					self.assertEqual(e.code, expected)
				finally:
					srv.close()
				self.assertEqual(len(srv.requests), 3)

	def test_a_refusal_is_not_sent_again(self) -> None:
		srv = FakeServer(lambda m, p, b: (402, {"code": "insufficient_credits", "detail": "No."}, None))
		try:
			with self.assertRaises(transport.HttpError):
				self._client(srv.url).askAboutImage("ab12", "What does it say?")
			self.assertEqual(len(srv.requests), 1)
		finally:
			srv.close()

	def test_an_expired_image_is_said_by_its_code(self) -> None:
		srv = FakeServer(
			lambda m, p, b: (404, {"code": "image_expired", "detail": "Describe it again."}, None)
		)
		try:
			c = client.Client(srv.url, MemoryStore(oauth.Tokens("A", "R", time.time() + 3600)))
			with self.assertRaises(transport.HttpError) as e:
				c.askAboutImage("ab12", "What does it say?")
			self.assertEqual(e.exception.code, "image_expired")
		finally:
			srv.close()


@unittest.skipUnless(sys.platform == "win32", "Windows Credential Manager")
class CredStoreTests(unittest.TestCase):
	def test_round_trip(self) -> None:
		from core import credstore

		name = f"SceneTell NVDA add-on test {uuid.uuid4()}"
		try:
			self.assertIsNone(credstore.read(name))
			credstore.write(name, {"access": "A" * 300, "refresh": "R" * 300, "expires": 1.5})
			self.assertEqual(
				credstore.read(name), {"access": "A" * 300, "refresh": "R" * 300, "expires": 1.5}
			)
		finally:
			credstore.delete(name)
		self.assertIsNone(credstore.read(name))
		credstore.delete(name)  # deleting what is not there is fine


if __name__ == "__main__":
	unittest.main()
