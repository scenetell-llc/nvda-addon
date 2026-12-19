"""ui/submitDialogs.py and ui/jobDefaults.py: what the windows for a new job and for its defaults say and send.

The windows themselves need wx and NVDA, and are built in NVDA by `tests/nvda/loadInNvda.py`.
What they say is plain functions of what SceneTell answered, and so is what the defaults'
window sends. Those are tested here, with stand-ins for wx and NVDA so that the modules
can be imported.
"""

from __future__ import annotations

import builtins
import importlib
import os
import sys
import types
import unittest
from typing import Any
from unittest import mock

ADDON = os.path.join(os.path.dirname(__file__), "..", "..", "addon", "globalPlugins", "sceneTell")
STAND_INS = (
	"addonHandler",
	"wx",
	"gui",
	"gui.guiHelper",
	"gui.nvdaControls",
	"winUser",
	"logHandler",
	"nvwave",
	"queueHandler",
	"ui",
	"languageHandler",
	"speech",
	"api",
)
LANGUAGES = {"en": "English", "es": "Spanish", "pt_BR": "Portuguese (Brazil)", "xx": "Unknown language (xx)"}

patches: list[Any] = []
dialogs: Any = None
defaults: Any = None
submit: Any = None
tracks: Any = None


def setUpModule() -> None:
	global dialogs, defaults, submit, tracks
	package = types.ModuleType("sceneTell")
	package.__path__ = [os.path.abspath(ADDON)]  # type: ignore[attr-defined]
	# The add-on's settings are NVDA's configuration, so they are a stand-in too.
	modules: dict[str, Any] = {"sceneTell": package, "sceneTell.settings": mock.MagicMock()}
	modules |= {name: mock.MagicMock() for name in STAND_INS}
	modules["languageHandler"].getLanguageDescription.side_effect = LANGUAGES.get
	# Leaving puts back the modules there were, so what is imported here is gone again afterwards.
	patches.append(mock.patch.dict(sys.modules, modules))
	patches.append(mock.patch.object(builtins, "_", lambda text: text, create=True))
	patches.append(
		mock.patch.object(builtins, "ngettext", lambda one, many, n: one if n == 1 else many, create=True)
	)
	for patch in patches:
		patch.start()
	dialogs = importlib.import_module("sceneTell.ui.submitDialogs")
	defaults = importlib.import_module("sceneTell.ui.jobDefaults")
	submit = importlib.import_module("sceneTell.core.submit")
	tracks = importlib.import_module("sceneTell.core.tracks")


def tearDownModule() -> None:
	while patches:
		patches.pop().stop()


def prep(videos: list[Any], quotes: list[Any], **more: Any) -> Any:
	more = {"defaults": {}, "features": {"billing": True}, "voices": [], "maxUploadBytes": 1 << 30, **more}
	return submit.Preparation(videos=videos, quotes=quotes, **more)


class PriceTests(unittest.TestCase):
	def video(self, name: str = "a.mp4", seconds: float | None = 60.0) -> Any:
		return submit.Video(os.path.join("C:\\videos", name), 1000, seconds)

	def test_no_video_has_no_price(self) -> None:
		self.assertEqual(dialogs.priceSentence(prep([], [])), "")

	def test_one_video(self) -> None:
		for quote, billing, heard in (
			(submit.Quote(120, 500, True), True, "It costs 120 credits. You have 500 credits."),
			(submit.Quote(1, 1, True), True, "It costs 1 credit. You have 1 credit."),
			(submit.Quote(0, 500, True), True, "This description is free."),
			(submit.Quote(120, None, None), True, "It costs 120 credits."),
			(
				submit.Quote(120, 50, False),
				True,
				"It costs 120 credits. You have 50 credits, "
				"so it waits until you add credits on SceneTell's website.",
			),
			(
				submit.Quote(120, 50, False),
				False,
				"It costs 120 credits. You have 50 credits, which isn't enough.",
			),
		):
			with self.subTest(heard):
				one = prep([self.video()], [quote], features={"billing": billing})
				self.assertEqual(dialogs.priceSentence(one), heard)

	def test_not_starting_the_description_charges_nothing(self) -> None:
		one = prep([self.video()], [submit.Quote(120, 50, False)])
		self.assertEqual(
			dialogs.priceSentence(one, dispatch=False),
			"Nothing is charged until you start the description from Jobs and downloads.",
		)

	def test_several_videos(self) -> None:
		videos = [self.video("a.mp4"), self.video("b.mp4")]
		both = prep(videos, [submit.Quote(120, 500, True), submit.Quote(300, 500, True)])
		self.assertEqual(dialogs.priceSentence(both), "Together they cost 420 credits. You have 500 credits.")
		short = prep(videos, [submit.Quote(120, 100, False), submit.Quote(300, 100, False)])
		self.assertEqual(
			dialogs.priceSentence(short),
			"Together they cost 420 credits. You have 100 credits, "
			"so they wait until you add credits on SceneTell's website.",
		)
		free = prep(videos, [submit.Quote(0, 5, True), submit.Quote(0, 5, True)])
		self.assertEqual(dialogs.priceSentence(free), "These descriptions are free.")

	def test_a_length_that_cannot_be_read_is_priced_by_the_second(self) -> None:
		rate = submit.Rate(perSecond=1.0, minimum=120, balanceCredits=500)
		one = prep([self.video(seconds=None)], [submit.Quote()], rate=rate)
		self.assertEqual(
			dialogs.priceSentence(one),
			"This video's length couldn't be read here, so its exact price can't be shown. "
			"Describing costs 1 credit for each second of video, and at least 120 credits. "
			"The description starts once SceneTell has checked the video. "
			"If you don't have enough credits, SceneTell emails you a link to buy them.",
		)
		half = prep([self.video(seconds=None)], [submit.Quote()], rate=submit.Rate(0.5, 60))
		self.assertIn(
			"costs 0.5 credits for each second of video, and at least 60 credits.",
			dialogs.priceSentence(half),
		)
		free = prep([self.video(seconds=None)], [submit.Quote()], rate=submit.Rate(0.0, 0))
		self.assertEqual(
			dialogs.priceSentence(free),
			"This video's length couldn't be read here, but describing it is free. "
			"The description starts once SceneTell has checked the video.",
		)

	def test_no_price_from_scenetell_starts_nothing(self) -> None:
		one = prep([self.video()], [submit.Quote()])
		self.assertEqual(
			dialogs.priceSentence(one),
			"SceneTell couldn't give the price. You can still upload, "
			"and start the description from Jobs and downloads once the video has been checked.",
		)
		# No length, and SceneTell did not say what a second costs either.
		self.assertEqual(
			dialogs.priceSentence(prep([self.video(seconds=None)], [submit.Quote()])),
			dialogs.priceSentence(one),
		)

	def test_several_videos_of_which_some_have_no_price(self) -> None:
		videos = [self.video("a.mp4"), self.video("b.mkv", None), self.video("c.mp4"), self.video("d.mp4")]
		quotes = [submit.Quote(120, 500, True), submit.Quote(), submit.Quote(300, 500, True), submit.Quote()]
		mixed = prep(videos, quotes, rate=submit.Rate(1.0, 120, 500))
		self.assertEqual(
			dialogs.priceSentence(mixed),
			"2 of the videos cost 420 credits together. You have 500 credits. "
			"The length of 1 video couldn't be read here, so its exact price can't be shown. "
			"Describing costs 1 credit for each second of video, and at least 120 credits. "
			"Its description starts once SceneTell has checked it. "
			"If you don't have enough credits, SceneTell emails you a link to buy them. "
			"SceneTell couldn't give the price of 1 video. "
			"Start its description from Jobs and downloads once it has been checked.",
		)


class FileTests(unittest.TestCase):
	def test_the_chosen_videos(self) -> None:
		a, b = submit.Video("C:\\v\\a.mp4", 1, 61.0), submit.Video("C:\\v\\b.mkv", 1, None)
		self.assertEqual(dialogs.filesText(prep([], [])), "")
		self.assertEqual(dialogs.filesText(prep([a], [submit.Quote()])), "a.mp4, 1 minute 1 second")
		self.assertEqual(dialogs.filesText(prep([b], [submit.Quote()])), "b.mkv, length unknown")
		self.assertEqual(dialogs.filesText(prep([a, b], [submit.Quote()] * 2)), "2 videos: a.mp4, b.mkv")

	def test_videos_over_the_limit(self) -> None:
		a, big = submit.Video("C:\\v\\a.mp4", 1, 61.0), submit.Video("C:\\v\\big.mp4", 3 << 30, 61.0)
		huge = submit.Video("C:\\v\\huge.mov", 30 << 30, 61.0)
		limit = 2 << 30
		self.assertEqual(dialogs.tooLargeSentence(prep([a], [submit.Quote()])), "")
		alone = prep([], [], tooLarge=[big], maxUploadBytes=limit)
		self.assertEqual(dialogs.tooLargeSentence(alone), "big.mp4 is 3.0 GB. The upload limit is 2.0 GB.")
		one = prep([a], [submit.Quote()], tooLarge=[big], maxUploadBytes=limit)
		self.assertEqual(
			dialogs.tooLargeSentence(one),
			"big.mp4 is left out: it is 3.0 GB, and the upload limit is 2.0 GB.",
		)
		two = prep([a], [submit.Quote()], tooLarge=[big, huge], maxUploadBytes=limit)
		self.assertEqual(
			dialogs.tooLargeSentence(two),
			"Left out as too large: big.mp4, huge.mov. The upload limit is 2.0 GB.",
		)

	def test_the_defaults_in_a_sentence(self) -> None:
		voices = [{"voice_id": "ava", "display_name": "Ava", "is_default": True}, {"voice_id": "leo"}]
		plain = prep([], [], voices=voices)
		self.assertEqual(dialogs.defaultsSentence(plain), "the voice Ava")
		full = prep(
			[],
			[],
			voices=voices,
			defaults={
				submit.VOICE: "leo",
				submit.OVERLAP: "talk_over",
				submit.INSTRUCTIONS: "Say less.",
				submit.AUDIO_FORMAT: "mp3",
			},
		)
		self.assertEqual(
			dialogs.defaultsSentence(full),
			"the voice leo, describing over speech set to Talk over, your description instructions, MP3 audio",
		)


class DuplicateTests(unittest.TestCase):
	def setUp(self) -> None:
		# Windows writes dates as the person has set it to. Here it is a fixed way.
		patch = mock.patch.object(dialogs, "_when", lambda iso: f"<{iso}>")
		patch.start()
		self.addCleanup(patch.stop)
		self.a, self.b = submit.Video("C:\\v\\a.mp4", 1, 61.0), submit.Video("C:\\v\\b.mp4", 2, 61.0)
		self.running = submit.Duplicate("j1", "Holiday film", "2026-12-17T21:05:00Z", notStarted=False)
		self.waiting = submit.Duplicate("j2", "Wedding", "2026-12-16T10:00:00Z", notStarted=True)

	def test_no_warning_without_a_job_that_may_be_the_same(self) -> None:
		self.assertEqual(dialogs.duplicateSentence(prep([self.a], [submit.Quote()], duplicates=[None])), "")
		self.assertEqual(dialogs.duplicateSentence(prep([], [])), "")

	def test_one_video_in_the_websites_words(self) -> None:
		one = prep([self.a], [submit.Quote()], duplicates=[self.running])
		self.assertEqual(
			dialogs.duplicateSentence(one),
			"This may be the same video as Holiday film, which you sent on <2026-12-17T21:05:00Z> "
			"and which isn't finished yet. If it is, sending it again won't finish it any sooner.",
		)
		self.assertEqual(dialogs.anywayLabel(one), "Upload this video any&way")
		one = prep([self.a], [submit.Quote()], duplicates=[self.waiting])
		self.assertEqual(
			dialogs.duplicateSentence(one),
			"This may be the same video as Wedding, which you sent on <2026-12-16T10:00:00Z>. "
			"It has been checked and is waiting for you to start its description. "
			"If it is the same, you can start it from Jobs and downloads instead of sending it again.",
		)

	def test_several_videos_name_the_ones_it_is_about(self) -> None:
		quotes = [submit.Quote(), submit.Quote()]
		one = prep([self.a, self.b], quotes, duplicates=[None, self.running])
		self.assertEqual(
			dialogs.duplicateSentence(one),
			"b.mp4 may be a video you sent before, whose job isn't finished yet. "
			"Sending it again won't finish it any sooner.",
		)
		both = prep([self.a, self.b], quotes, duplicates=[self.waiting, self.running])
		self.assertEqual(
			dialogs.duplicateSentence(both),
			"a.mp4, b.mp4 may be videos you sent before, whose jobs aren't finished yet. "
			"Sending them again won't finish them any sooner.",
		)
		self.assertEqual(dialogs.anywayLabel(both), "Upload these videos any&way")


class WhenTests(unittest.TestCase):
	def test_a_time_is_written_as_windows_writes_it_here(self) -> None:
		written = dialogs._when("2026-12-17T21:05:00Z")
		self.assertIn("2026", written)
		self.assertNotIn("T21", written)
		self.assertGreater(len(written), 10)
		# What is no time is shown as it came, and nothing fails.
		self.assertEqual(dialogs._when("soon"), "soon")


class TrackLabelTests(unittest.TestCase):
	def test_a_track_by_its_number_and_what_is_known_of_it(self) -> None:
		Track = tracks.Track
		for track, label in (
			(Track(0), "Track 1"),
			(Track(1, "eng"), "Track 2: English"),
			(Track(0, "spa", "Castellano", isDefault=True), "Track 1: Spanish, Castellano, default"),
			(Track(2, "eng", "English"), "Track 3: English"),
			(Track(0, "pt-BR", dub=True), "Track 1: Portuguese (Brazil), dub"),
			# A language NVDA has no name for, and one Windows only calls unknown, are shown as the file has them.
			(Track(0, "tlh"), "Track 1: tlh"),
			(Track(0, "xx"), "Track 1: xx"),
			(Track(0, "und", "Notes"), "Track 1: Notes"),
			(Track(1, "eng", "Commentary", commentary=True), "Track 2: English, Commentary"),
			(
				Track(3, "eng", forced=True, hearingImpaired=True, visualImpaired=True),
				"Track 4: English, foreign speech and signs only, "
				"for deaf and hard of hearing people, audio description",
			),
		):
			with self.subTest(label):
				self.assertEqual(dialogs.trackLabel(track), label)

	def test_the_choices_for_captions_are_the_websites(self) -> None:
		self.assertEqual(
			dialogs.captionsLabels(),
			{"ignore": "Off", "auto": "Let SceneTell decide", "track": "Choose a track"},
		)


class WindowTests(unittest.TestCase):
	"""Which window a command opens. The windows themselves are stand-ins here."""

	def opened(self, quick: bool, formOn: bool) -> Any:
		shown: list[Any] = []
		with (
			mock.patch.object(dialogs.settings, "conf", lambda: {"newJobForm": formOn}),
			mock.patch.object(dialogs, "QuickDialog", lambda parent, app, prep: ("the quick window", {})),
			mock.patch.object(dialogs, "FormDialog", lambda parent, app, prep, **how: ("the form", how)),
			mock.patch.object(dialogs, "_show", shown.append),
		):
			dialogs.show(mock.Mock(), prep([], []), quick)
		[window] = shown
		return window

	def test_new_job_opens_the_form_whatever_the_setting(self) -> None:
		for formOn in (True, False):
			self.assertEqual(self.opened(False, formOn), ("the form", {}))

	def test_the_quick_command_opens_the_form_until_the_person_says_it_need_not(self) -> None:
		# The form then says why it is there, and has the checkbox that brings the short window.
		self.assertEqual(self.opened(True, True), ("the form", {"surfaced": True}))
		self.assertEqual(self.opened(True, False), ("the quick window", {}))

	def test_the_forms_sentence_names_its_checkbox_as_the_checkbox_is_labelled(self) -> None:
		with open(dialogs.__file__, encoding="utf-8") as f:
			self.assertIn('_("Do &not show this form again")', f.read())
		self.assertEqual(
			dialogs.whyTheForm(),
			"This form has every setting for a new job. To get a short window that uses your "
			"organization's defaults instead, check Do not show this form again.",
		)

	def test_the_field_for_the_videos_is_named_for_one_or_several(self) -> None:
		a, b = submit.Video("C:\\v\\a.mp4", 1, 61.0), submit.Video("C:\\v\\b.mkv", 1, None)
		self.assertEqual(dialogs.filesLabel(prep([], [])), "Video &file:")
		self.assertEqual(dialogs.filesLabel(prep([a], [submit.Quote()])), "Video &file:")
		self.assertEqual(dialogs.filesLabel(prep([a, b], [submit.Quote()] * 2)), "Video &files:")


def language(code: str, name: str, nativeName: str, defaultVoice: str) -> dict[str, Any]:
	return {
		"language": code,
		"name": name,
		"native_name": nativeName,
		"beta": code != "en",
		"default_voice_id": defaultVoice,
	}


ENGLISH = language("en", "English", "English", "wendell")
SPANISH = language("es", "Spanish", "Español", "lucia")
VOICES = [
	{"voice_id": "wendell", "display_name": "Wendell", "is_default": True, "language": ENGLISH},
	{"voice_id": "ava", "display_name": "Ava", "is_default": False, "language": ENGLISH},
	{"voice_id": "lucia", "display_name": "Lucia", "is_default": False, "language": SPANISH},
]
PLAN = {"billing": True, "description_instructions": True, "mp3_downloads": True}


class DefaultsTests(unittest.TestCase):
	"""The organization's defaults: what Save sends, and what a member reads."""

	OWN = {
		"speech.voice": "wendell",
		"description.instructions": "",
		"speech.overlap": "auto",
		"output.audio_format": "m4a",
	}

	def test_save_sends_only_what_changed(self) -> None:
		self.assertEqual(defaults.changes(self.OWN, self.OWN, "wendell"), {})
		now = {**self.OWN, "speech.overlap": "avoid"}
		self.assertEqual(defaults.changes(self.OWN, now, "wendell"), {"speech.overlap": "avoid"})
		now = {
			"speech.voice": "lucia",
			"description.instructions": "Say less.",
			"speech.overlap": "talk_over",
			"output.audio_format": "mp3",
		}
		self.assertEqual(defaults.changes(self.OWN, now, "wendell"), now)
		# A change made and then undone leaves nothing to send.
		self.assertEqual(defaults.changes(now, dict(now), "wendell"), {})

	def test_a_setting_put_back_to_scenetells_own_is_cleared(self) -> None:
		before = {
			"speech.voice": "lucia",
			"description.instructions": "Say less.",
			"speech.overlap": "talk_over",
			"output.audio_format": "mp3",
		}
		self.assertEqual(defaults.changes(before, self.OWN, "wendell"), dict.fromkeys(self.OWN))
		# Only the voice that SceneTell calls its own clears the voice.
		self.assertEqual(
			defaults.changes(before, {**before, "speech.voice": "ava"}, "wendell"), {"speech.voice": "ava"}
		)
		self.assertEqual(
			defaults.changes(before, {**before, "speech.voice": "ava"}, ""), {"speech.voice": "ava"}
		)

	def test_a_setting_that_takes_a_plan_the_organization_lacks_is_left_as_it_is(self) -> None:
		# The window then has no instructions and no format among what is chosen.
		before = {"speech.voice": "wendell", "speech.overlap": "auto", "output.audio_format": "m4a"}
		now = {"speech.voice": "wendell", "speech.overlap": "avoid"}
		self.assertEqual(defaults.changes(before, now, "wendell"), {"speech.overlap": "avoid"})

	def test_scenetells_own_voice(self) -> None:
		self.assertEqual(defaults.ownVoice(prep([], [], voices=VOICES)), "wendell")
		self.assertEqual(defaults.ownVoice(prep([], [])), "")

	def test_a_member_reads_scenetells_own_where_nothing_is_saved(self) -> None:
		self.assertEqual(
			defaults.factsText(prep([], [], voices=VOICES, features=PLAN)),
			"Language: English\n"
			"Voice: Wendell\n"
			"Description instructions: None\n"
			"Describing over speech: Automatic\n"
			"Audio download format: M4A",
		)

	def test_a_member_reads_the_saved_defaults(self) -> None:
		saved = {
			"speech.voice": "lucia",
			"description.instructions": "Say less.\nName the dog.",
			"speech.overlap": "talk_over",
			"output.audio_format": "mp3",
		}
		self.assertEqual(
			defaults.factsText(prep([], [], voices=VOICES, features=PLAN, defaults=saved)),
			"Language: Español (Spanish, beta)\n"
			"Voice: Lucia\n"
			"Description instructions: Say less.\nName the dog.\n"
			"Describing over speech: Talk over\n"
			"Audio download format: MP3",
		)

	def test_one_language_is_not_listed_and_a_missing_plan_is_said_under_what_takes_one(self) -> None:
		self.assertEqual(
			defaults.factsText(prep([], [], voices=VOICES[:2], hasPlan=False)),
			"Voice: Wendell\n"
			"Description instructions: None\n"
			"Description instructions come with every plan.\n"
			"Describing over speech: Automatic\n"
			"Audio download format: M4A\n"
			"MP3 downloads come with every plan.",
		)

	def test_the_windows_sentences_are_the_websites(self) -> None:
		self.assertEqual(
			f"{defaults.startHere()} {defaults.savingKeeps()}",
			"Your organization's new jobs start with these settings, and you can still change them "
			"for any one job. Saving here doesn't change jobs that already exist.",
		)
		self.assertEqual(
			defaults.whoCanChange(), "Only your organization's owners and admins can change these settings."
		)
		self.assertEqual(defaults.title(), "Defaults for new jobs")


if __name__ == "__main__":
	unittest.main()
