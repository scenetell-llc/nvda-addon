"""core/describing.py: an image on its way to its description, and a press's images."""

from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "addon", "globalPlugins", "sceneTell"))

from core import describing  # noqa: E402
from core.describing import Batch, ImageChat  # noqa: E402

ANSWER = {"image_id": "ab12", "title": "Bicycle", "description": "A red bicycle.", "free_remaining": 4}


def asked(name: str = "bike.jpg", state: str = describing.DESCRIBING) -> ImageChat:
	"""An image that was asked for and has no answer yet."""
	return ImageChat(name, state=state)


def described(name: str, imageId: str, description: str = "A dog runs.") -> ImageChat:
	chat = asked(name, describing.DESCRIBED)
	chat.take({"image_id": imageId, "title": "A dog", "description": description})
	return chat


def words(chat: ImageChat) -> str:
	return describing.standIn(chat, waiting="Waiting.", describing="Describing.")


def batchOf(*names: str, windowOn: bool = True) -> Batch:
	return describing.batchOf(
		map(ImageChat, names), adult=False, language="en", length=describing.SHORT, windowOn=windowOn
	)


def openOn(batch: Batch | None, window: str, windowOn: bool, windows: list[str]) -> None:
	"""What the app does with a press's decision: add each window that opens to `windows`."""
	if batch is None or not window:
		return
	if window == describing.CONVERSATION or batch.showDescriptions(windowOn):
		windows.append(window)


def describeOne(
	windowOn: bool, read: bool, *, twice: bool = False, closeEarly: bool = False
) -> tuple[list[str], str, str, bool]:
	"""One key press on one image, through to its answer, as the app runs it.

	The windows that opened, what was read aloud, what is said at the end, and whether
	the note about free descriptions is said.
	"""
	presses = describing.Presses()
	press = presses.first()
	batch = batchOf("bike.jpg", windowOn=windowOn)
	batch.start(behind=False)
	windows: list[str] = []
	openOn(batch, describing.whenReady(batch, press), windowOn, windows)
	if twice:
		openOn(*presses.again(), windowOn, windows)
	openOn(press.batch, press.settle(), windowOn, windows)
	if closeEarly:
		batch.closed()
	chat = batch.images[0]
	batch.new = True
	said = batch.take(chat, ANSWER, read)
	chat.state = describing.DESCRIBED
	batch.note = "You have 2 free short descriptions left."
	return windows, said, batch.closing(), batch.speakNote


class ImageChatTests(unittest.TestCase):
	def test_an_answer_brings_the_description(self) -> None:
		chat = asked()
		self.assertTrue(chat.pending)
		chat.take(ANSWER)
		self.assertEqual((chat.imageId, chat.title, chat.description), ("ab12", "Bicycle", "A red bicycle."))
		# It is described only once its earlier questions are there too, which the app knows.
		self.assertTrue(chat.pending)

	def test_an_empty_part_keeps_what_was_there(self) -> None:
		chat = asked()
		chat.take(ANSWER)
		chat.take({"image_id": None, "title": "", "description": None})
		self.assertEqual((chat.imageId, chat.title, chat.description), ("ab12", "Bicycle", "A red bicycle."))

	def test_fail_keeps_the_sentence(self) -> None:
		chat = asked()
		chat.fail("SceneTell said: That file isn't an image.")
		self.assertEqual(chat.state, describing.FAILED)
		self.assertFalse(chat.pending)
		self.assertEqual(chat.error, "SceneTell said: That file isn't an image.")

	def test_records_are_told_apart_by_identity(self) -> None:
		self.assertNotEqual(asked(), asked())


class BatchTests(unittest.TestCase):
	def test_described_and_failed(self) -> None:
		good, bad, coming = described("a.jpg", "a"), asked("b.jpg"), asked("c.jpg", describing.WAITING)
		bad.fail("No.")
		batch = Batch([good, bad, coming])
		self.assertEqual(batch.described, [good])
		self.assertFalse(batch.failed)
		coming.fail("No.")
		self.assertFalse(batch.failed)
		self.assertTrue(Batch([bad, coming]).failed)

	def test_nothing_more_is_said_once_a_description_was_read(self) -> None:
		for window in ("", describing.DESCRIPTION, describing.CONVERSATION):
			batch = Batch([described("a.jpg", "a")], window=window, read=True, new=True)
			self.assertEqual(batch.closing(), describing.SAY_NOTHING)

	def test_with_a_window_and_nothing_read_it_says_the_images_are_described(self) -> None:
		for window in (describing.DESCRIPTION, describing.CONVERSATION):
			batch = Batch([described("a.jpg", "a")], window=window, new=True)
			self.assertEqual(batch.closing(), describing.SAY_DESCRIBED)

	def test_nothing_is_said_of_a_window_that_opens_on_what_the_history_has(self) -> None:
		batch = Batch([described("a.jpg", "a")], window=describing.DESCRIPTION)
		self.assertEqual(batch.closing(), describing.SAY_NOTHING)

	def test_with_no_window_and_nothing_read_it_says_where_they_are(self) -> None:
		batch = Batch([described("a.jpg", "a")])
		self.assertEqual(batch.closing(), describing.SAY_IN_HISTORY)

	def test_nothing_is_said_of_images_that_all_failed(self) -> None:
		chat = asked()
		chat.fail("No.")
		self.assertEqual(Batch([chat]).closing(), describing.SAY_NOTHING)

	def test_a_new_batch_waits_and_knows_its_window(self) -> None:
		batch = describing.batchOf(
			[ImageChat("a.jpg"), ImageChat("b.jpg")],
			adult=True,
			language="de",
			length=describing.LONG,
			windowOn=True,
		)
		self.assertEqual(
			[(chat.state, chat.adult, chat.language, chat.length) for chat in batch.images],
			[(describing.WAITING, True, "de", describing.LONG)] * 2,
		)
		self.assertEqual(batch.window, describing.DESCRIPTION)
		self.assertEqual(batchOf("a.jpg", windowOn=False).window, "")

	def test_with_nothing_ahead_the_first_image_is_described_at_once(self) -> None:
		batch = batchOf("a.jpg", "b.jpg")
		batch.start(behind=False)
		self.assertEqual([chat.state for chat in batch.images], [describing.DESCRIBING, describing.WAITING])
		self.assertEqual(words(batch.images[0]), "Describing.")

	def test_behind_others_every_image_waits_its_turn(self) -> None:
		batch = batchOf("a.jpg")
		batch.start(behind=True)
		self.assertEqual(words(batch.images[0]), "Waiting.")

	def test_take_gives_the_description_to_read_only_when_asked(self) -> None:
		for read in (True, False):
			batch = batchOf("a.jpg")
			[chat] = batch.images
			self.assertEqual(batch.take(chat, ANSWER, read), "A red bicycle." if read else "")
			self.assertEqual((batch.read, chat.description), (read, "A red bicycle."))

	def test_the_description_window_opens_only_when_on_and_something_may_come(self) -> None:
		batch = batchOf("a.jpg")
		self.assertFalse(batch.showDescriptions(False))
		self.assertEqual(batch.window, "")
		self.assertTrue(batch.showDescriptions(True))
		self.assertEqual(batch.window, describing.DESCRIPTION)
		batch.images[0].fail("No.")
		self.assertFalse(batch.showDescriptions(True))
		self.assertEqual(batch.window, "")

	def test_closing_the_description_window_leaves_the_conversation_alone(self) -> None:
		batch = batchOf("a.jpg")
		batch.closed()
		self.assertEqual(batch.window, "")
		batch.window = describing.CONVERSATION
		batch.closed()
		self.assertEqual(batch.window, describing.CONVERSATION)

	def test_at_the_end_no_image_is_still_on_its_way(self) -> None:
		done, bad = described("a.jpg", "a"), asked("b.jpg")
		bad.fail("SceneTell said: no.")
		batch = Batch([done, bad, asked("c.jpg"), asked("d.jpg", describing.WAITING)])
		batch.end("Not described.")
		self.assertEqual(
			[chat.error for chat in batch.images],
			["", "SceneTell said: no.", "Not described.", "Not described."],
		)
		self.assertEqual(
			[chat.state for chat in batch.images], [describing.DESCRIBED, *[describing.FAILED] * 3]
		)

	def test_only_the_first_failure_that_stops_the_images_is_to_be_said(self) -> None:
		batch = batchOf("a.jpg", "b.jpg")
		self.assertFalse(batch.stopped)
		self.assertEqual((batch.stop(), batch.stop(), batch.stopped), (True, False, True))

	def test_what_is_said_of_images_comes_in_the_order_of_the_list(self) -> None:
		batch = batchOf("a", "b", "c", "d")
		a, b, c, d = batch.images
		said: list[str] = []
		for chat, text, expected in (
			(c, "c is here", []),
			(b, "b is here", []),
			(b, "b failed", []),
			(a, "", ["b is here", "b failed", "c is here"]),  # nothing to say of it, and it had its turn
			(b, "", []),
			(a, "a failed", ["a failed"]),
			(c, "c failed", ["c failed"]),
			(d, "d is here", ["d is here"]),
		):
			with self.subTest(text=text):
				said.clear()
				batch.say(chat, text, said.append)
				self.assertEqual(said, expected)

	def test_several_images_are_named_and_one_is_not(self) -> None:
		self.assertTrue(batchOf("a.jpg", "b.jpg").named)
		self.assertFalse(batchOf("a.jpg").named)

	def test_the_fewest_free_descriptions_count_because_answers_come_in_any_order(self) -> None:
		batch = batchOf("a.jpg", "b.jpg", "c.jpg")
		self.assertIsNone(batch.freeLeft)
		for chat, left in zip(batch.images, (3, 2, None)):
			batch.take(chat, {**ANSWER, "free_remaining": left}, read=False)
		self.assertEqual(batch.freeLeft, 2)

	def test_the_note_is_said_only_without_a_description_window(self) -> None:
		batch = batchOf("a.jpg")
		self.assertFalse(batch.speakNote)
		batch.note = "You have 2 free short descriptions left."
		self.assertFalse(batch.speakNote)
		for window in ("", describing.CONVERSATION):
			batch.window = window
			self.assertTrue(batch.speakNote)


class PressTests(unittest.TestCase):
	def test_one_press_opens_the_description_window_once_the_double_press_time_has_passed(self) -> None:
		press = describing.Presses().first()
		batch = batchOf("a.jpg")
		self.assertEqual(describing.whenReady(batch, press), "")
		self.assertEqual(press.settle(), describing.DESCRIPTION)
		self.assertEqual(batch.window, describing.DESCRIPTION)

	def test_images_known_after_the_double_press_time_open_their_window_at_once(self) -> None:
		press = describing.Presses().first()
		self.assertEqual(press.settle(), "")
		self.assertEqual(describing.whenReady(batchOf("a.jpg"), press), describing.DESCRIPTION)

	def test_from_a_menu_the_description_window_opens_at_once(self) -> None:
		self.assertEqual(describing.whenReady(batchOf("a.jpg"), None), describing.DESCRIPTION)

	def test_a_second_press_before_the_images_are_known_opens_the_conversation_when_they_are(self) -> None:
		presses = describing.Presses()
		press = presses.first()
		self.assertEqual(presses.again(), (None, ""))
		batch = batchOf("a.jpg")
		self.assertEqual(describing.whenReady(batch, press), describing.CONVERSATION)
		self.assertEqual(batch.window, describing.CONVERSATION)
		self.assertEqual(press.settle(), "")

	def test_a_second_press_after_the_images_are_known_opens_the_conversation_at_once(self) -> None:
		presses = describing.Presses()
		press = presses.first()
		batch = batchOf("a.jpg")
		describing.whenReady(batch, press)
		self.assertEqual(presses.again(), (batch, describing.CONVERSATION))
		self.assertEqual(batch.window, describing.CONVERSATION)
		# The description window never opens in its place.
		self.assertEqual(press.settle(), "")

	def test_a_third_press_does_nothing(self) -> None:
		presses = describing.Presses()
		batch = batchOf("a.jpg")
		describing.whenReady(batch, presses.first())
		presses.again()
		self.assertEqual(presses.again(), (batch, ""))
		self.assertEqual(batch.window, describing.CONVERSATION)

	def test_a_press_counted_as_second_after_the_time_has_passed_does_nothing(self) -> None:
		presses = describing.Presses()
		press = presses.first()
		batch = batchOf("a.jpg")
		describing.whenReady(batch, press)
		press.settle()
		self.assertEqual(presses.again(), (batch, ""))
		self.assertEqual(batch.window, describing.DESCRIPTION)

	def test_a_second_press_with_no_first_does_nothing(self) -> None:
		self.assertEqual(describing.Presses().again(), (None, ""))

	def test_a_press_on_a_second_image_while_the_first_is_described(self) -> None:
		presses = describing.Presses()
		first = presses.first()
		one = batchOf("a.jpg")
		one.start(behind=False)
		describing.whenReady(one, first)
		self.assertEqual(first.settle(), describing.DESCRIPTION)
		second = presses.first()
		two = batchOf("b.jpg")
		two.start(behind=True)
		self.assertEqual(describing.whenReady(two, second), "")
		self.assertEqual(words(two.images[0]), "Waiting.")
		self.assertEqual(words(one.images[0]), "Describing.")
		# A second press is for the newest press: the conversation is about the second image.
		self.assertEqual(presses.again(), (two, describing.CONVERSATION))
		self.assertEqual(one.window, describing.DESCRIPTION)
		self.assertEqual(second.settle(), "")
		self.assertEqual(first.again(), "")

	def test_a_press_when_not_signed_in_opens_its_window_once_signed_in(self) -> None:
		# The sign-in window comes first, so the images are known only after the double-press time.
		press = describing.Presses().first()
		self.assertEqual(press.settle(), "")
		batch = batchOf("a.jpg")
		self.assertEqual(describing.whenReady(batch, press), describing.DESCRIPTION)

	def test_a_double_press_when_not_signed_in_opens_the_conversation_once_signed_in(self) -> None:
		presses = describing.Presses()
		press = presses.first()
		presses.again()
		self.assertEqual(press.settle(), "")
		batch = batchOf("a.jpg")
		self.assertEqual(describing.whenReady(batch, press), describing.CONVERSATION)


class SettingsTests(unittest.TestCase):
	"""One press on one image, with each setting of the description window and of reading it aloud."""

	def test_window_on_and_reading_on(self) -> None:
		self.assertEqual(
			describeOne(True, True),
			([describing.DESCRIPTION], "A red bicycle.", describing.SAY_NOTHING, False),
		)

	def test_window_on_and_reading_off(self) -> None:
		self.assertEqual(
			describeOne(True, False), ([describing.DESCRIPTION], "", describing.SAY_DESCRIBED, False)
		)

	def test_window_off_and_reading_on(self) -> None:
		self.assertEqual(describeOne(False, True), ([], "A red bicycle.", describing.SAY_NOTHING, True))

	def test_both_off_says_the_image_is_in_the_history(self) -> None:
		self.assertEqual(describeOne(False, False), ([], "", describing.SAY_IN_HISTORY, True))

	def test_a_double_press_opens_the_conversation_whatever_the_settings(self) -> None:
		for windowOn in (True, False):
			for read in (True, False):
				with self.subTest(windowOn=windowOn, read=read):
					windows, said, closing, speakNote = describeOne(windowOn, read, twice=True)
					self.assertEqual(windows, [describing.CONVERSATION])
					self.assertEqual(said, "A red bicycle." if read else "")
					self.assertEqual(closing, describing.SAY_NOTHING if read else describing.SAY_DESCRIBED)
					self.assertTrue(speakNote)

	def test_a_window_closed_before_the_answer_is_like_no_window(self) -> None:
		self.assertEqual(
			describeOne(True, False, closeEarly=True),
			([describing.DESCRIPTION], "", describing.SAY_IN_HISTORY, True),
		)


class TextTests(unittest.TestCase):
	def test_stand_in_says_why_a_description_is_not_there(self) -> None:
		self.assertEqual(words(asked(state=describing.WAITING)), "Waiting.")
		self.assertEqual(words(asked()), "Describing.")
		failed = asked()
		failed.fail("SceneTell said: no.")
		self.assertEqual(words(failed), "SceneTell said: no.")
		self.assertEqual(words(described("a.jpg", "a")), "")

	def test_listing_has_each_images_name_and_description_in_order(self) -> None:
		waiting = asked("c.jpg", describing.WAITING)
		failed = asked("d.jpg")
		failed.fail("SceneTell said: no.")
		self.assertEqual(
			describing.listing(
				[
					described("a.jpg", "a", "A dog runs."),
					described("b.jpg", "b", "Two cats sleep.\n\nOne is red."),
					waiting,
					failed,
				],
				words,
			),
			"a.jpg\nA dog runs.\n\n"
			"b.jpg\nTwo cats sleep.\n\nOne is red.\n\n"
			"c.jpg\nWaiting.\n\n"
			"d.jpg\nSceneTell said: no.",
		)

	def test_the_readers_place_stays_with_what_they_read(self) -> None:
		old = "a.jpg\nComing.\n\nb.jpg\nTwo cats\nTwo cats sleep."
		filled = "a.jpg\nA dog\nA dog runs.\n\nb.jpg\nTwo cats\nTwo cats sleep."
		for there, new, expected in (
			("", filled, 0),
			("a.jpg\n", filled, filled.index("A dog")),  # it changed right where they are
			("a.jpg\nCom", filled, filled.index("A dog")),
			("a.jpg\nComing.\n\n", filled, filled.index("b.jpg")),
			("a.jpg\nComing.\n\nb.jpg\nTwo cats\nTwo", filled, filled.index(" cats sleep")),
			(old, filled, len(filled)),
			(old, old + "\n\nc.jpg", len(old)),
			("a.jpg\nComing.\n\nb.jpg\nTwo", "Nothing alike", 0),
			(old, "", 0),
		):
			with self.subTest(there=there, new=new):
				self.assertEqual(describing.samePlace(old, new, len(there)), expected)

	def test_copy_of_one_image_is_its_description_alone(self) -> None:
		self.assertEqual(describing.copyText([described("a.jpg", "a", "A dog runs.")]), "A dog runs.")

	def test_copy_before_any_answer_is_empty(self) -> None:
		self.assertEqual(describing.copyText([asked()]), "")
		self.assertEqual(describing.copyText([asked("a.jpg"), asked("b.jpg", describing.WAITING)]), "")

	def test_copy_of_several_names_each_and_leaves_out_the_ones_without_a_description(self) -> None:
		failed = asked("b.jpg")
		failed.fail("SceneTell said: no.")
		self.assertEqual(
			describing.copyText(
				[described("a.jpg", "a", "A dog runs."), failed, described("c.jpg", "c", "Two cats sleep.")]
			),
			"a.jpg\nA dog runs.\n\nc.jpg\nTwo cats sleep.",
		)


if __name__ == "__main__":
	unittest.main()
