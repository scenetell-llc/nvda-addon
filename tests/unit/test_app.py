"""app.py: what a person hears and which windows open when images are described.

NVDA, wx and the windows are stand-ins here, and so is SceneTell. The app itself, its
threads, its words and its image history are the real ones. Nothing is spoken or shown.
"""

from __future__ import annotations

import builtins
import hashlib
import importlib
import os
import sys
import tempfile
import threading
import time
import types
import unittest
from collections.abc import Callable
from typing import Any
from unittest import mock

ADDON = os.path.join(os.path.dirname(__file__), "..", "..", "addon", "globalPlugins", "sceneTell")

# The modules the app imports from NVDA, and those of its own that need more of NVDA than words.
STAND_INS = (
	"addonHandler",
	"wx",
	"logHandler",
	"nvwave",
	"queueHandler",
	"ui",
	"languageHandler",
	"config",
	"speech",
)
OWN_STAND_INS = ("settings", "explorer", "screen", "clipboard", "watcher")

# Two accounts' ids.
AMY, BEN = "00000000-0000-4000-8000-00000000000a", "00000000-0000-4000-8000-00000000000b"

patches: list[Any] = []
app: Any = None
transport: Any = None


def setUpModule() -> None:
	"""Import app.py as NVDA does, as part of a package, with the stand-ins in place."""
	global app, transport
	package = types.ModuleType("sceneTell")
	package.__path__ = [os.path.abspath(ADDON)]  # type: ignore[attr-defined]
	modules: dict[str, Any] = {"sceneTell": package}
	modules |= {name: mock.MagicMock() for name in STAND_INS}
	# NVDA's configuration folder: one that is not there, so that nothing is ever found in it.
	nowhere = os.path.join(tempfile.gettempdir(), "sceneTell-test-no-such-configuration")
	modules["NVDAState"] = types.SimpleNamespace(WritePaths=types.SimpleNamespace(configDir=nowhere))
	modules |= {f"sceneTell.{name}": mock.MagicMock() for name in OWN_STAND_INS}
	modules["languageHandler"].getLanguage.return_value = "en"
	patches.append(mock.patch.dict(sys.modules, modules))
	# NVDA's translation functions, in English.
	patches.append(mock.patch.object(builtins, "_", lambda text: text, create=True))
	patches.append(
		mock.patch.object(builtins, "ngettext", lambda one, many, n: one if n == 1 else many, create=True)
	)
	for patch in patches:
		patch.start()
	app = importlib.import_module("sceneTell.app")
	transport = importlib.import_module("sceneTell.core.transport")
	# These are the tests of everything the add-on can do, whatever a release holds back.
	# `WithoutImagesTests` has what a build without images does.
	patches.append(mock.patch.object(app.features, "IMAGES", True))
	patches[-1].start()


def tearDownModule() -> None:
	while patches:
		patches.pop().stop()


def refusal(status: int, code: str, detail: str) -> Exception:
	return transport.HttpError(status, {"code": code, "detail": detail} if code else None)


class FakeSceneTell:
	"""Answers about each image as told to, and records what it was asked and how much at once.

	`answers` has an image's answers by its name: each is an answer to give, an error to
	raise, or an event to wait for. Any other image gets a description.
	"""

	def __init__(self) -> None:
		self.answers: dict[str, list[Any]] = {}
		self.sent: list[str] = []
		# The token of each request for a new description, and the length of every one.
		self.again: list[str] = []
		self.lengths: list[str] = []
		self.open = self.most = 0
		# What each request waits for before any answer, as SceneTell takes longer than a window to open.
		self.wait: Callable[[Any], None] = lambda chat: None
		# Who is signed in, or "" for nobody.
		self.who = AMY
		self._lock = threading.Lock()

	def signedIn(self) -> bool:
		return bool(self.who)

	def account(self) -> str:
		if not self.who:
			raise app.SignedOut()
		return self.who

	def setTokens(self, who: str) -> None:
		self.who = who

	def signOut(self) -> None:
		self.who = ""

	def getReady(self) -> None:
		pass

	def describeImage(self, chat: Any, data: bytes) -> dict[str, Any]:
		filename, again = chat.name, chat.again
		with self._lock:
			self.sent.append(filename)
			self.lengths.append(chat.length)
			if again:
				self.again.append(again)
			self.open += 1
			self.most = max(self.most, self.open)
		self.wait(chat)
		try:
			for step in self.answers.get(filename, [answer(filename)]):
				if isinstance(step, threading.Event):
					assert step.wait(10)
				elif isinstance(step, Exception):
					raise step
				else:
					return step
			raise AssertionError(f"no answer about {filename}")
		finally:
			with self._lock:
				self.open -= 1


def answer(name: str, **more: Any) -> dict[str, Any]:
	return {
		"image_id": f"id of {name}",
		"title": f"Title {name[0]}",
		"description": f"All of {name[0]}.",
		**more,
	}


class AppTests(unittest.TestCase):
	def setUp(self) -> None:
		folder = tempfile.TemporaryDirectory(prefix="sceneTell-test-")
		self.addCleanup(folder.cleanup)
		self.folder = folder.name
		self.conf = {
			"imageWindow": True,
			"imageRead": True,
			"imageLength": "short",
			"imageAdult": False,
			"imageHistory": True,
		}
		self.said: list[str] = []
		self.windows: list[Any] = []
		self.later: list[Callable[[], None]] = []
		# What waits a little, and what waits for the end of NVDA's double-press time.
		self.soon: list[Callable[[], None]] = []
		self.settles: list[Callable[[], None]] = []
		# What was said at once, stopping whatever NVDA was saying.
		self.interrupting: list[str] = []
		# What the focused field had in each window when NVDA came to it, and whether NVDA comes to them.
		self.read: list[str] = []
		self.seen: list[Any] = []
		self.nvdaComes = True
		self.foreground: Any = None
		api = types.SimpleNamespace(getForegroundObject=lambda: self.foreground)
		windows = types.ModuleType("sceneTell.ui")
		windows.imageDescription = mock.Mock(show=self.show)  # type: ignore[attr-defined]
		windows.imageQuestion = mock.Mock(show=self.showQuestion)  # type: ignore[attr-defined]
		for patch in (
			mock.patch.dict(sys.modules, {"sceneTell.ui": windows, "api": api}),
			mock.patch.dict(os.environ, {"LOCALAPPDATA": self.folder}),
			mock.patch.object(app.settings, "conf", lambda: self.conf),
			mock.patch.object(app.feedback, "speak", self.speak),
			mock.patch.object(app.wx, "CallAfter", lambda fn, *args: self.later.append(lambda: fn(*args))),
			mock.patch.object(app.wx, "CallLater", self.callLater),
		):
			patch.start()
			self.addCleanup(patch.stop)
		self.server = FakeSceneTell()
		self.app = app.App()
		self.server.wait = self.untilSeen
		self.app.client = lambda: self.server
		self.addCleanup(lambda: [history.close() for history in self.app._accountHistories or ()])

	def speak(self, text: str, interrupt: bool = False) -> None:
		self.said.append(text)
		if interrupt:
			self.interrupting.append(text)

	def callLater(self, ms: int, fn: Callable[..., None], *args: Any) -> None:
		(self.soon if ms == app.OPENED_EVERY_MS else self.settles).append(lambda: fn(*args))

	def show(self, theApp: Any, batch: Any) -> None:
		"""Open a window on a press's images."""
		self.windows.append(batch)
		window = mock.Mock(batch=batch)
		theApp.imageDescriptionDialogs.append(window)
		self.opens(window, batch.images)

	def showQuestion(self, theApp: Any, chat: Any) -> None:
		self.windows.append(chat)
		theApp.imageQuestionDialog = mock.Mock(chat=chat)
		self.opens(theApp.imageQuestionDialog, [chat])

	def opens(self, window: Any, images: list[Any]) -> None:
		"""NVDA comes to a new window a moment later, and reads it."""
		window.GetHandle.return_value = id(window)

		def come() -> None:
			self.foreground = mock.Mock(windowHandle=window.GetHandle())
			self.read.append(images[0].description)
			self.seen.extend(images)

		if self.nvdaComes:
			self.soon.append(come)

	def untilSeen(self, chat: Any) -> None:
		giveUp = time.monotonic() + 10
		while self.conf["imageWindow"] and not any(chat is seen for seen in self.seen):
			assert time.monotonic() < giveUp
			time.sleep(0.001)

	def files(self, *names: str) -> list[str]:
		paths = [os.path.join(self.folder, name) for name in names]
		for path in paths:
			with open(path, "wb") as f:
				f.write(os.path.basename(path).encode())
		return paths

	def describe(self, *names: str) -> threading.Thread:
		"""Press the describe key on images, or choose it from the menu, and go on at once."""
		return app.background(self.app._describePaths, self.files(*names))

	def until(self, done: Callable[[], Any]) -> None:
		"""Run NVDA's main loop until something has happened."""
		giveUp = time.monotonic() + 10
		while not done():
			self.assertLess(time.monotonic(), giveUp, f"nothing more happens. Said: {self.said}")
			self.pump()
			time.sleep(0.005)
		self.pump()

	def pump(self) -> None:
		soon, self.soon = self.soon, []
		for callback in soon:
			callback()
		while self.later:
			self.later.pop(0)()

	def hear(self, *names: str) -> list[str]:
		"""What is said when these images are described, from the press to the end."""
		self.said.clear()
		thread = self.describe(*names)
		self.until(lambda: not (thread.is_alive() or self.later or self.soon))
		return list(self.said)

	def press(self, *names: str) -> threading.Thread:
		"""Press the describe key once on images, and go on at once."""
		return app.background(self.app._describePaths, self.files(*names), "", self.app._newPress())

	def hearKnown(self, *names: str) -> list[str]:
		"""What is said when the key is pressed on images that the history has, so before the window opens."""
		self.said.clear()
		thread = self.press(*names)
		self.until(lambda: not thread.is_alive())
		self.settles.pop()()
		self.until(lambda: not (self.later or self.soon))
		return list(self.said)

	# ------------------------------------------------------------------ one image

	def test_one_image(self) -> None:
		self.assertEqual(self.hear("a.jpg"), ["Describing a.jpg.", "All of a."])
		[batch] = self.windows
		self.assertEqual([chat.description for chat in batch.images], ["All of a."])

	def test_the_setting_says_how_much_is_described_and_each_length_is_kept(self) -> None:
		for length in ("short", "long"):
			self.conf["imageLength"] = length
			self.hear("a.jpg")
			self.server.answers["a.jpg"] = [
				answer("a.jpg", image_id="long id", description="Every bit of a.")
			]
		self.assertEqual(self.server.lengths, ["short", "long"])
		self.assertEqual(self.hearKnown("a.jpg"), ["Every bit of a."])
		self.conf["imageLength"] = "short"
		self.assertEqual(self.hearKnown("a.jpg"), ["All of a."])
		self.assertEqual(len(self.server.sent), 2, "each is paid for once")

	def test_where_scenetell_has_no_image_descriptions_its_refusal_says_so_and_nothing_asks_before(
		self,
	) -> None:
		for error in (
			refusal(404, "images_unavailable", "They aren't available here."),
			refusal(404, "", ""),
		):
			with self.subTest(error=error):
				self.server.answers = {name: [error] for name in ("a.jpg", "b.jpg")}
				coming = "Image descriptions are coming to SceneTell soon."
				self.assertEqual(self.hear("a.jpg"), ["Describing a.jpg.", coming])
				self.assertEqual(self.hear("a.jpg", "b.jpg"), ["Describing 2 images.", coming])

	def test_a_second_press_opens_the_conversation_without_asking_the_server_anything(self) -> None:
		press = self.app._newPress()
		thread = app.background(self.app._describePaths, self.files("a.jpg"), "", press)
		self.until(lambda: press.batch)
		self.app._secondPress()
		self.until(lambda: not thread.is_alive())
		self.assertEqual(self.windows, press.batch.images)

	def test_a_description_is_said_over_what_nvda_still_says_of_its_window(self) -> None:
		self.hear("a.jpg")
		self.assertEqual(self.interrupting, ["All of a."])
		self.interrupting.clear()
		self.server.answers["b.jpg"] = [refusal(502, "image_unavailable", "Try again later.")]
		self.hear("b.jpg")
		self.assertEqual(self.interrupting, ["SceneTell said: Try again later."])

	def test_an_image_in_the_history_is_said_once_its_window_is_open(self) -> None:
		self.hear("a.jpg")
		self.interrupting.clear()
		self.assertEqual(self.hearKnown("a.jpg"), ["All of a."])
		self.assertEqual(self.interrupting, ["All of a."], "NVDA has begun to read its first line")
		self.assertEqual((len(self.windows), len(self.read)), (2, 2))

	def test_a_second_press_on_an_image_in_the_history_says_it_once_the_conversation_is_open(self) -> None:
		self.hear("a.jpg")
		self.said.clear()
		thread = self.press("a.jpg")
		self.until(lambda: not thread.is_alive())
		self.app._secondPress()
		self.until(lambda: len(self.read) == 2 and not self.soon)
		self.assertEqual(self.said, ["All of a."])

	def test_several_images_in_the_history_are_said_after_their_window(self) -> None:
		self.hear("a.jpg", "b.jpg")
		self.interrupting.clear()
		self.assertEqual(
			self.hearKnown("a.jpg", "b.jpg"), ["Describing 2 images.", "a.jpg: All of a.", "b.jpg: All of b."]
		)
		self.assertEqual(self.interrupting, ["a.jpg: All of a."])

	def test_a_window_that_nvda_never_comes_to_holds_nothing_back(self) -> None:
		self.hear("a.jpg")
		self.nvdaComes = False
		with mock.patch.object(app, "OPENS_WITHIN_S", 0.05):
			self.assertEqual(self.hear("a.jpg"), ["All of a."])

	# ------------------------------------------------------------------ several images

	def test_several_images_are_read_in_order_whichever_is_answered_first(self) -> None:
		gates = {name: threading.Event() for name in ("a.jpg", "b.jpg", "c.jpg", "d.jpg")}
		for name, gate in gates.items():
			self.server.answers[name] = [gate, answer(name)]
		thread = self.describe("a.jpg", "b.jpg", "c.jpg", "d.jpg", "e.jpg")
		self.until(lambda: self.server.open == 4)
		self.assertEqual(self.said, ["Describing 5 images."])
		[batch] = self.windows
		self.assertEqual([chat.state for chat in batch.images], ["describing"] * 4 + ["waiting"])
		for name in ("d.jpg", "c.jpg", "b.jpg"):
			gates[name].set()
		self.until(lambda: batch.images[4].state == "described")
		self.assertEqual(self.said, ["Describing 5 images."], "they wait for the first")
		gates["a.jpg"].set()
		self.until(lambda: not thread.is_alive())
		self.assertEqual(
			self.said[1:],
			[f"{name}.jpg: All of {name}." for name in "abcde"],
		)
		self.assertEqual(self.server.most, 4)
		self.assertEqual(
			{entry.name for entry in self.app.history().listed()}, {f"{name}.jpg" for name in "abcde"}
		)

	def test_one_image_does_not_wait_behind_a_folder(self) -> None:
		gate = threading.Event()
		folder = [f"{n}.jpg" for n in range(1, 10)]
		self.server.answers = {name: [gate, answer(name)] for name in folder}
		first = self.describe(*folder)
		self.until(lambda: self.server.open == 4)
		# Its name is said, because the folder's images are read out meanwhile.
		self.assertEqual(self.hear("z.jpg"), ["Describing z.jpg.", "z.jpg: All of z."])
		gate.set()
		self.until(lambda: not first.is_alive())
		self.assertEqual(len(self.server.sent), 10)
		self.assertLessEqual(self.server.most, 5)

	def test_with_as_many_on_their_way_as_the_add_on_sends_the_next_one_waits(self) -> None:
		gate = threading.Event()
		names = [f"{n}.jpg" for n in range(1, 6)]
		self.server.answers = {name: [gate, answer(name)] for name in names}
		threads = [self.describe(name) for name in names]
		self.until(lambda: self.server.open == 5)
		self.said.clear()
		threads.append(self.describe("z.jpg"))
		self.until(lambda: self.said)
		self.assertEqual(self.said, ["Queued. 1 image waiting."])
		self.until(lambda: len(self.windows) == 6)
		self.assertEqual([chat.state for chat in self.windows[-1].images], ["waiting"])
		self.assertNotIn("z.jpg", self.server.sent)
		gate.set()
		self.until(lambda: not any(thread.is_alive() for thread in threads))
		self.assertIn("z.jpg: All of z.", self.said)
		self.assertEqual((len(self.server.sent), self.server.most), (6, 5))
		self.assertEqual(self.app._underway, [])

	# ------------------------------------------------------------------ the history

	def test_an_image_in_the_history_is_answered_from_there_and_never_sent(self) -> None:
		for saving in (True, False):
			self.conf["imageHistory"] = saving
			with self.subTest(saving=saving):
				self.server.sent.clear()
				name = f"{saving}.jpg"
				self.hear(name)
				self.app.history().answered(f"id of {name}", "Whose?", "Amy's.")
				self.windows.clear()
				self.assertEqual(self.hearKnown(name), [f"All of {name[0]}."])
				[batch] = self.windows
				[chat] = batch.images
				self.assertEqual(chat.turns, [("Whose?", "Amy's.")])
				self.assertEqual(self.server.sent, [name])
				# The person's choices make it another description.
				self.conf["imageAdult"] = True
				self.hear(name)
				self.conf["imageAdult"] = False
				self.assertEqual(self.server.sent, [name] * 2)

	def test_an_installed_copy_keeps_the_history_with_the_windows_users_files(self) -> None:
		self.assertIsNone(app.historyFolder())
		self.hear("a.jpg")
		saved = os.path.join(self.folder, "SceneTell", "NVDA image history", f"{AMY}.db")
		self.assertEqual(self.app._histories()[0].path, saved)
		self.assertTrue(os.path.isfile(saved))

	def test_a_portable_copy_keeps_the_history_in_its_configuration_folder(self) -> None:
		"""Where NVDA keeps everything that is the person's in a portable copy, so it goes where the copy goes."""
		userConfig = os.path.join(self.folder, "portable copy", "userConfig")
		nvdaSays = types.SimpleNamespace(WritePaths=types.SimpleNamespace(configDir=userConfig))
		for patch in (
			mock.patch.object(sys.modules["config"], "isInstalledCopy", return_value=False),
			mock.patch.object(sys.modules["config"], "isAppX", False),
			mock.patch.dict(sys.modules, {"NVDAState": nvdaSays}),
		):
			patch.start()
			self.addCleanup(patch.stop)
		there = os.path.join(userConfig, "sceneTell", "imageHistory")
		self.assertEqual(app.historyFolder(), there)
		self.assertEqual(self.hear("a.jpg")[0], "Describing a.jpg.")
		self.assertEqual(os.listdir(there), [f"{AMY}.db"])
		self.assertFalse(os.path.exists(os.path.join(self.folder, "SceneTell")), "nothing stays on the PC")
		# It is read from there too: the same image is known, and is not sent again.
		self.assertEqual(self.hearKnown("a.jpg"), ["All of a."])
		self.assertEqual(self.server.sent, ["a.jpg"])
		# Each account still has a file of its own there.
		self.app.signedInWith(BEN)
		self.pump()
		self.assertEqual(self.app.history().listed(), [])
		self.assertEqual(self.app._histories()[0].path, os.path.join(there, f"{BEN}.db"))

	def test_an_installed_copy_moves_in_a_history_that_came_with_a_copied_configuration(self) -> None:
		"""As after installing NVDA from a portable copy, with its configuration copied."""
		configuration = os.path.join(self.folder, "nvda configuration")
		came = os.path.join(configuration, "sceneTell", "imageHistory")
		nvdaSays = types.SimpleNamespace(WritePaths=types.SimpleNamespace(configDir=configuration))
		patch = mock.patch.dict(sys.modules, {"NVDAState": nvdaSays})
		patch.start()
		self.addCleanup(patch.stop)
		# What the portable copy had saved for Amy: this image, described there.
		there = app.History(app.savedPath(AMY, came), self.app._historyProblem)
		saved = app.ImageChat("a.jpg", imageId="from the drive", language="en", length="short")
		saved.sha256 = hashlib.sha256(b"a.jpg").hexdigest()
		saved.title, saved.description = "T", "Described on the drive."
		there.add(saved)
		there.close()
		self.assertEqual(self.hearKnown("a.jpg"), ["Described on the drive."])
		self.assertEqual(self.server.sent, [], "the image is known, so nothing is sent or paid for again")
		self.assertTrue(
			os.path.isfile(os.path.join(self.folder, "SceneTell", "NVDA image history", f"{AMY}.db"))
		)
		self.assertFalse(os.path.exists(os.path.join(configuration, "sceneTell")), "and nothing stays behind")

	def test_a_portable_copy_leaves_its_history_where_it_is(self) -> None:
		userConfig = os.path.join(self.folder, "portable copy", "userConfig")
		nvdaSays = types.SimpleNamespace(WritePaths=types.SimpleNamespace(configDir=userConfig))
		for patch in (
			mock.patch.object(sys.modules["config"], "isInstalledCopy", return_value=False),
			mock.patch.object(sys.modules["config"], "isAppX", False),
			mock.patch.dict(sys.modules, {"NVDAState": nvdaSays}),
		):
			patch.start()
			self.addCleanup(patch.stop)
		self.hear("a.jpg")
		self.app._tookIn = False
		self.assertEqual(self.hearKnown("a.jpg"), ["All of a."])
		self.assertEqual(os.listdir(os.path.join(userConfig, "sceneTell", "imageHistory")), [f"{AMY}.db"])
		self.assertFalse(os.path.exists(os.path.join(self.folder, "SceneTell")))

	def test_a_copy_from_the_microsoft_store_is_an_installed_one(self) -> None:
		for patch in (
			mock.patch.object(sys.modules["config"], "isInstalledCopy", return_value=False),
			mock.patch.object(sys.modules["config"], "isAppX", True),
		):
			patch.start()
			self.addCleanup(patch.stop)
		self.assertIsNone(app.historyFolder())

	def test_each_account_has_its_own_history(self) -> None:
		self.hear("a.jpg")
		self.app.imageDescriptionDialogs = [amys := mock.Mock()]
		for saving in (True, False):
			with self.subTest(saving=saving):
				self.conf["imageHistory"] = saving
				self.server.sent.clear()
				self.app.signedInWith(BEN)
				self.pump()
				self.assertEqual(self.app.history().listed(), [])
				self.assertEqual(self.hear("a.jpg")[0], "Describing a.jpg.")
				self.assertEqual(self.server.sent, ["a.jpg"], "Ben's own description, not Amy's")
				self.app.history().clear()
				# Deleting his left hers alone, and it is there again when she signs in.
				self.app.signedInWith(AMY)
				self.assertEqual(self.hearKnown("a.jpg"), ["All of a."])
				self.assertEqual(self.server.sent, ["a.jpg"])
		amys.Destroy.assert_called_once_with()

	def test_signing_in_again_as_the_same_account_leaves_its_windows_open(self) -> None:
		self.hear("a.jpg")
		self.app.imageDescriptionDialogs = [window := mock.Mock()]
		self.app.signedInWith(AMY)
		self.pump()
		window.Destroy.assert_not_called()

	def signOut(self, choice: str) -> str:
		"""Sign out, choosing to "keep" or "delete" the history. What the question said."""
		buttons = mock.Mock(OK="ok", YES="keep", NO="delete")
		dialog = mock.Mock()
		dialog.ask.return_value = choice
		dialog.confirm.return_value = "ok"
		message = mock.Mock(MessageDialog=dialog, ReturnCode=buttons)
		self.said.clear()
		with mock.patch.dict(sys.modules, {"gui": mock.Mock(), "gui.message": message}):
			self.app.signOut()
			last = "Image history deleted." if choice == "delete" else "Signed out of SceneTell."
			self.until(lambda: last in self.said)
		[asked] = dialog.ask.call_args_list + dialog.confirm.call_args_list
		return str(asked.args[0])

	def test_signing_out_keeps_or_deletes_only_this_accounts_history(self) -> None:
		for who in (BEN, AMY):
			self.app.signedInWith(who)
			self.hear("a.jpg", "b.jpg")
		self.app.imageDescriptionDialogs = [window := mock.Mock()]
		self.assertIn("Your image history on this computer has 2 image descriptions.", self.signOut("keep"))
		window.Destroy.assert_called_once_with()
		self.app.signedInWith(AMY)
		self.assertEqual(len(self.app.history().listed()), 2)
		self.signOut("delete")
		self.app.signedInWith(AMY)
		self.assertEqual(self.app.history().listed(), [])
		self.assertNotIn("image history", self.signOut("keep"), "there is nothing to ask about")
		self.app.signedInWith(BEN)
		self.assertEqual(len(self.app.history().listed()), 2)

	def test_from_the_history_the_settings_work_as_for_any_image(self) -> None:
		self.hear("a.jpg")
		for window, read, expected in (
			(True, True, ["All of a."]),
			(True, False, []),
			(False, True, ["All of a."]),
			(False, False, ["Described a.jpg. It is in Image history."]),
		):
			with self.subTest(window=window, read=read):
				self.conf |= {"imageWindow": window, "imageRead": read}
				self.windows.clear()
				self.assertEqual(self.hearKnown("a.jpg"), expected)
				self.assertEqual(len(self.windows), int(window))

	def test_offline_the_images_in_the_history_are_still_described(self) -> None:
		self.hear("f.jpg")
		self.server.answers = {f"{n}.jpg": [transport.TransportError("offline")] for n in "abcde"}
		self.assertEqual(
			self.hear("a.jpg", "b.jpg", "c.jpg", "d.jpg", "e.jpg", "f.jpg"),
			[
				"Describing 6 images.",
				"SceneTell can't be reached. Check your internet connection and try again.",
				"f.jpg: All of f.",
				"5 images were not described.",
			],
		)

	def test_describe_again_makes_another_description_and_keeps_the_old_one(self) -> None:
		self.hear("a.jpg")
		[first] = self.windows[0].images
		self.server.answers["a.jpg"] = [answer("a.jpg", image_id="new id", description="All anew.")]
		self.said.clear()
		self.app.describeAgain(first)
		self.until(lambda: "All anew." in self.said)
		self.assertEqual(self.said, ["Describing a.jpg.", "All anew."])
		self.assertEqual([batch.images[0].description for batch in self.windows], ["All of a.", "All anew."])
		[token] = self.server.again
		self.assertRegex(token, "^[A-Za-z0-9-]{1,64}$")
		self.assertEqual(len(self.app.history().listed()), 2)
		# The newest is the one the key gives from now on, and it can be given back to SceneTell.
		self.until(lambda: not self.app._underway)
		self.assertEqual(self.hearKnown("a.jpg"), ["All anew."])
		self.assertEqual(self.windows[-1].images[0].again, token)

	def test_describe_again_pressed_twice_pays_once_and_a_picture_of_the_screen_can_be_too(self) -> None:
		thread = app.background(
			self.app._describeImages, [app.ImageChat("the screen", data=b"pixels", contentType="image/png")]
		)
		self.until(lambda: not thread.is_alive())
		[chat] = self.windows[0].images
		gate = threading.Event()
		self.server.answers["the screen"] = [gate, answer("the screen")]
		self.app.describeAgain(chat)
		self.app.describeAgain(chat)
		self.until(lambda: self.server.open == 1)
		self.app.describeAgain(chat)
		gate.set()
		self.until(lambda: not self.app._anew)
		self.assertEqual(len(self.server.again), 1)
		self.app.describeAgain(chat)
		self.until(lambda: not self.app._anew)
		self.assertEqual(len(self.server.again), 2)
		self.assertNotEqual(*self.server.again)

	def test_describe_again_says_when_the_file_is_not_the_same_any_more(self) -> None:
		self.hear("a.jpg")
		[chat] = self.windows[0].images
		with open(chat.path, "wb") as f:
			f.write(b"another picture")
		self.said.clear()
		self.app.describeAgain(chat)
		self.until(lambda: self.said)
		self.assertEqual(
			self.said, ["a.jpg can't be described again, because its file was moved, changed or deleted."]
		)
		self.assertEqual(self.server.again, [])

	# ------------------------------------------------------------------ failures

	def test_an_image_scenetell_cannot_read_is_said_in_its_place_and_the_rest_go_on(self) -> None:
		self.server.answers["b.jpg"] = [refusal(422, "unreadable_image", "This file isn't an image.")]
		self.assertEqual(
			self.hear("a.jpg", "b.jpg", "c.jpg"),
			[
				"Describing 3 images.",
				"a.jpg: All of a.",
				"b.jpg: SceneTell said: This file isn't an image.",
				"c.jpg: All of c.",
			],
		)

	def test_any_other_failure_leaves_out_the_images_not_sent_yet(self) -> None:
		sent, failed = threading.Event(), threading.Event()
		no = refusal(502, "image_unavailable", "This image couldn't be described right now.")
		self.server.answers = {name: [failed, answer(name)] for name in ("a.jpg", "b.jpg", "d.jpg")}
		self.server.answers["c.jpg"] = [sent, no]
		thread = self.describe("a.jpg", "b.jpg", "c.jpg", "d.jpg", "e.jpg")
		self.until(lambda: self.server.open == 4)
		sent.set()
		self.until(lambda: self.windows and self.windows[0].images[4].state == "failed")
		failed.set()
		self.until(lambda: not thread.is_alive())
		self.assertEqual(
			self.said,
			[
				"Describing 5 images.",
				"a.jpg: All of a.",
				"b.jpg: All of b.",
				"c.jpg: SceneTell said: This image couldn't be described right now.",
				"d.jpg: All of d.",
				"2 images were not described.",
			],
		)
		self.assertNotIn("e.jpg", self.server.sent)
		self.assertEqual(self.windows[0].images[4].error, "Not described.")

	def test_a_failure_that_every_image_has_is_said_once(self) -> None:
		names = [f"{n}.jpg" for n in range(1, 10)]
		self.server.answers = {name: [transport.TransportError("offline")] for name in names}
		self.assertEqual(
			self.hear(*names),
			[
				"Describing 9 images.",
				"SceneTell can't be reached. Check your internet connection and try again.",
			],
		)
		# The window opens only if it can do so before they have all failed.
		for batch in self.windows:
			self.assertTrue(all(chat.state == "failed" and chat.error for chat in batch.images))

	def test_few_free_descriptions_left_are_noted_once(self) -> None:
		self.conf["imageWindow"] = False
		for name, left in (("a.jpg", 3), ("b.jpg", 2)):
			self.server.answers[name] = [answer(name, free_remaining=left)]
		self.assertEqual(
			self.hear("b.jpg", "a.jpg"),
			[
				"Describing 2 images.",
				"b.jpg: All of b.",
				"a.jpg: All of a.",
				"You have 2 free short descriptions left.",
			],
		)


class FakeAccount:
	"""What SceneTell answers the quick window and the New job form, and what it was asked."""

	def __init__(self) -> None:
		self.who = AMY
		self.limit = 1000
		self.asked: list[str] = []
		self.failing: Exception | None = None
		self.sampled: list[str] = []
		# The organization's defaults, whether this person may change them, and each change they sent.
		self.defaults: dict[str, str] = {}
		self.canEdit = True
		self.saved: list[dict[str, str | None]] = []

	def signedIn(self) -> bool:
		return bool(self.who)

	def getReady(self) -> None:
		pass

	def features(self) -> dict[str, Any]:
		self.asked.append("features")
		return {"billing": True}

	def jobDefaults(self, fresh: bool = False) -> dict[str, str]:
		self.asked.append("defaults afresh" if fresh else "defaults")
		if fresh and self.failing:
			raise self.failing
		return dict(self.defaults)

	def canEditJobDefaults(self) -> bool:
		return self.canEdit

	def saveJobDefaults(self, params: dict[str, str | None]) -> dict[str, str]:
		self.saved.append(dict(params))
		if self.failing:
			raise self.failing
		return {}

	def voices(self) -> list[dict[str, Any]]:
		self.asked.append("voices")
		return []

	def maxUploadBytes(self) -> int:
		self.asked.append("limits")
		return self.limit

	def billing(self) -> dict[str, Any]:
		self.asked.append("billing")
		return {"plan": None, "locked": False}

	def quoteUpload(self, seconds: float) -> dict[str, Any]:
		self.asked.append("quote")
		if self.failing:
			raise self.failing
		return {"cost_credits": max(120, int(seconds)), "balance_credits": 500, "covered": True}

	def duplicates(self, size: int) -> list[dict[str, Any]]:
		self.asked.append("duplicates")
		return []

	def voiceSample(self, voiceId: str, dest: str) -> None:
		self.sampled.append(voiceId)
		if self.failing:
			raise self.failing
		with open(dest, "wb") as f:
			f.write(b"RIFF")


SCOLDING = "Select a video in File Explorer first."
CHOOSE = "Choose a video or an image for SceneTell to describe"


class VideoTests(unittest.TestCase):
	"""New job and Describe video: which window opens on which videos, and when the file dialog is shown."""

	def setUp(self) -> None:
		folder = tempfile.TemporaryDirectory(prefix="sceneTell-test-")
		self.addCleanup(folder.cleanup)
		self.folder = folder.name
		self.conf = {"uploadProgress": False, "uploadSounds": False, "lowBalance": False}
		self.said: list[str] = []
		self.later: list[Callable[[], None]] = []
		# What waits for a time to pass, as NVDA's double-press time: `wait` lets it pass.
		self.timers: list[Callable[[], None]] = []
		# Each window that opened: what it was given, and whether it is the quick one.
		self.shown: list[tuple[Any, bool]] = []
		# Each time the window with the organization's defaults opened: the window it belongs to, and what it shows.
		self.defaultsShown: list[tuple[Any, Any]] = []
		# Each time the file dialog was shown: its title and the window that asked. `picks` is what is chosen in it.
		self.dialogs: list[tuple[str, Any]] = []
		self.picks: list[str] = []
		self.selected: list[str] = []
		self.frame = mock.Mock()
		windows = types.ModuleType("sceneTell.ui")
		windows.mainFrame = lambda: self.frame  # type: ignore[attr-defined]
		windows.submitDialogs = mock.Mock(  # type: ignore[attr-defined]
			show=lambda theApp, prep, quick: self.shown.append((prep, quick)),
			tooLargeSentence=lambda prep: "Too large: " + ", ".join(v.name for v in prep.tooLarge),
		)
		windows.jobDefaults = mock.Mock(  # type: ignore[attr-defined]
			show=lambda parent, theApp, prep: self.defaultsShown.append((parent, prep)),
		)
		for patch in (
			mock.patch.dict(sys.modules, {"sceneTell.ui": windows}),
			mock.patch.object(app.settings, "conf", lambda: self.conf),
			mock.patch.object(app.feedback, "speak", lambda text, interrupt=False: self.said.append(text)),
			mock.patch.object(app.wx, "CallAfter", lambda fn, *args: self.later.append(lambda: fn(*args))),
			mock.patch.object(
				app.wx, "CallLater", lambda ms, fn, *args: self.timers.append(lambda: fn(*args))
			),
			mock.patch.object(app.explorer, "selectedPaths", lambda where: list(self.selected)),
			mock.patch.object(app.explorer, "durations", lambda paths: {p: 60.0 for p in paths}),
		):
			patch.start()
			self.addCleanup(patch.stop)
		self.server = FakeAccount()
		self.app = app.App()
		self.app.client = lambda: self.server
		self.app._ask = self.ask
		self.inExplorer = types.SimpleNamespace(inExplorer=True, focusName="")
		self.elsewhere = types.SimpleNamespace(inExplorer=False, focusName="")

	def ask(self, wildcard: str, title: str, multiple: bool, parent: Any = None) -> list[str]:
		self.assertIs(threading.current_thread(), threading.main_thread(), "a dialog off the main thread")
		self.dialogs.append((title, parent))
		return list(self.picks)

	def files(self, *names: str) -> list[str]:
		paths = [os.path.join(self.folder, name) for name in names]
		for path in paths:
			with open(path, "wb") as f:
				f.write(b"video")
		return paths

	def settle(self) -> None:
		"""Run NVDA's main loop until the app has nothing more to do."""
		giveUp = time.monotonic() + 10
		while self.later or any(t.name.startswith("SceneTell") for t in threading.enumerate()):
			self.assertLess(time.monotonic(), giveUp, f"it never ends. Said: {self.said}")
			while self.later:
				self.later.pop(0)()
			time.sleep(0.005)

	def wait(self) -> None:
		"""Let the time pass that anything waits for, NVDA's double-press time included, and then settle."""
		self.settle()
		while self.timers:
			self.timers.pop(0)()
			self.settle()

	def names(self, window: int = -1) -> list[str]:
		return [video.name for video in self.shown[window][0].videos]

	# ------------------------------------------------------------------ New job

	def test_new_job_needs_no_selection(self) -> None:
		for where in (self.inExplorer, self.elsewhere, None):
			with self.subTest(where=where):
				self.shown.clear()
				self.app.describeVideos(where, quick=False)
				self.settle()
				[(prep, quick)] = self.shown
				self.assertFalse(quick)
				self.assertEqual((prep.videos, prep.quotes), ([], []))
		self.assertEqual((self.said, self.dialogs), ([], []))
		self.assertNotIn("quote", self.server.asked)

	def test_new_job_starts_with_the_videos_that_are_selected(self) -> None:
		self.selected = self.files("a.mp4", "notes.txt", "b.mkv")
		self.app.describeVideos(self.inExplorer, quick=False)
		self.settle()
		self.assertEqual((self.names(), self.shown[0][1]), (["a.mp4", "b.mkv"], False))
		self.assertEqual([q.costCredits for q in self.shown[0][0].quotes], [120, 120])
		self.assertEqual((self.said, self.dialogs), ([], []))

	def test_new_job_with_only_other_files_selected_opens_with_no_video(self) -> None:
		self.selected = self.files("notes.txt", "picture.jpg")
		self.app.describeVideos(self.inExplorer, quick=False)
		self.settle()
		self.assertEqual((self.names(), self.said, self.dialogs), ([], [], []))

	def test_new_job_on_videos_over_the_limit_opens_and_names_them(self) -> None:
		self.server.limit = 3
		self.selected = self.files("a.mp4")
		self.app.describeVideos(self.inExplorer, quick=False)
		self.settle()
		[(prep, _quick)] = self.shown
		self.assertEqual(([v.name for v in prep.tooLarge], prep.videos), (["a.mp4"], []))
		self.assertEqual(self.said, [], "a window that opens would cut it off")

	# ------------------------------------------------------------------ Describe video

	def test_describe_video_takes_the_selected_videos_to_the_quick_window(self) -> None:
		self.selected = self.files("a.mp4", "notes.txt")
		self.app.describeVideos(self.inExplorer, quick=True)
		self.settle()
		self.assertEqual((self.names(), self.shown[0][1]), (["a.mp4"], True))
		self.assertEqual((self.said, self.dialogs), ([], []))

	def test_describe_video_asks_for_a_video_when_none_is_selected(self) -> None:
		self.picks = self.files("a.mp4")
		for selected in ([], self.files("notes.txt")):
			with self.subTest(selected=selected):
				self.selected = selected
				self.shown.clear()
				self.dialogs.clear()
				self.app.describeVideos(self.inExplorer, quick=True)
				self.settle()
				self.assertEqual(self.dialogs, [("Choose videos for SceneTell to describe", None)])
				self.assertEqual((self.names(), self.shown[0][1]), (["a.mp4"], True))
		self.assertEqual(self.said, [])

	def test_describe_video_away_from_explorer_asks_at_once(self) -> None:
		self.picks = self.files("a.mp4")
		for where in (self.elsewhere, None):
			self.app.describeVideos(where, quick=True)
			self.assertEqual(len(self.dialogs), 1, "the dialog is up before the command returns")
			self.settle()
			self.assertEqual((self.names(), self.shown[-1][1]), (["a.mp4"], True))
			self.dialogs.clear()
		self.assertEqual(self.said, [])

	def test_cancelling_the_file_dialog_does_nothing_and_says_nothing(self) -> None:
		self.app.describeVideos(self.inExplorer, quick=True)
		self.settle()
		self.app.priceCheck(self.inExplorer)
		self.settle()
		self.assertEqual((len(self.dialogs), self.shown, self.said, self.server.asked), (2, [], [], []))

	def test_a_chosen_file_that_is_no_video_is_said(self) -> None:
		self.picks = self.files("notes.txt")
		self.app.describeVideos(self.inExplorer, quick=True)
		self.settle()
		self.assertEqual((self.said, self.shown), (["That isn't a video SceneTell can describe."], []))

	def test_describe_video_on_videos_over_the_limit_says_so_and_opens_nothing(self) -> None:
		self.server.limit = 3
		self.selected = self.files("a.mp4", "b.mp4")
		self.app.describeVideos(self.inExplorer, quick=True)
		self.settle()
		self.assertEqual((self.said, self.shown), (["Too large: a.mp4, b.mp4"], []))

	def test_nobody_is_told_to_select_a_video_first(self) -> None:
		for command in (
			lambda: self.app.describeVideos(self.inExplorer, quick=True),
			lambda: self.app.describeVideos(self.inExplorer, quick=False),
			lambda: self.app.priceCheck(self.inExplorer),
		):
			command()
			self.settle()
		self.assertNotIn(SCOLDING, self.said)
		with open(app.__file__, encoding="utf-8") as f:
			source = f.read()
		start = source.index("def describeVideos")
		self.assertNotIn(SCOLDING, source[start : source.index("def startUploads")])
		start = source.index("def priceCheck")
		self.assertNotIn(SCOLDING, source[start : source.index("def _mentionLowBalance")])

	# ------------------------------------------------------------------ the one key, with nothing selected

	def test_the_one_key_asks_what_to_describe_when_nothing_is_selected(self) -> None:
		self.picks = self.files("a.mp4")
		self.app.describeSelection(self.inExplorer, 0)
		self.settle()
		self.assertEqual(self.dialogs, [], "the dialog waits out NVDA's double-press time")
		self.wait()
		self.assertEqual(self.dialogs, [(CHOOSE, None)])
		self.assertEqual((self.names(), self.shown[0][1]), (["a.mp4"], True))
		self.assertEqual(self.said, [], "nobody is told to select something first")
		with open(app.__file__, encoding="utf-8") as f:
			source = f.read()
		for scolding in ("Select a video or an image", "Select an image", "Select a video"):
			self.assertNotIn(scolding, source, "no command sends a person off to select something first")

	def test_from_the_menu_and_away_from_explorer_it_asks_at_once(self) -> None:
		self.picks = self.files("a.mp4")
		# From the menu no second press can follow, wherever the person is.
		self.app.describeSelection(self.inExplorer, None)
		self.settle()
		self.assertEqual((self.dialogs, self.timers), ([(CHOOSE, None)], []))
		self.app.describeSelection(self.elsewhere, None)
		self.assertEqual(len(self.dialogs), 2, "the dialog is up before the command returns")
		self.settle()
		self.assertEqual([quick for _prep, quick in self.shown], [True, True])
		# A key of the person's own, away from Explorer, may be pressed twice like any other.
		self.app.describeSelection(self.elsewhere, 0)
		self.assertEqual(len(self.dialogs), 2)
		self.wait()
		self.assertEqual(len(self.dialogs), 3)
		self.assertEqual(self.said, [])

	def test_a_second_quick_press_opens_no_second_dialog(self) -> None:
		self.picks = self.files("picture.jpg")
		described: list[tuple[Any, ...]] = []
		self.app._describePaths = lambda *args: described.append(args)
		self.app.describeSelection(self.inExplorer, 0)
		self.app.describeSelection(self.inExplorer, 1)
		self.wait()
		self.assertEqual(self.dialogs, [(CHOOSE, None)])
		# The image chosen is asked about, as a second press on a selected image asks about that one.
		[(paths, focusName, press)] = described
		self.assertEqual((paths, focusName, press.converse), (self.picks, "", True))
		self.assertEqual((self.said, self.shown), ([], []))

	def test_a_press_while_the_dialog_is_coming_or_open_asks_nothing_more(self) -> None:
		# Two presses too far apart to be a double press, both before the dialog is up.
		self.app.describeSelection(self.inExplorer, 0)
		self.settle()
		self.app.describeSelection(self.inExplorer, 0)
		self.wait()
		self.assertEqual(len(self.dialogs), 1)
		# And one that comes while the dialog is open, which runs NVDA's main loop meanwhile.
		ask = self.app._ask

		def askAndPressAgain(*args: Any) -> list[str]:
			self.app._choose(None)
			return ask(*args)

		self.app._ask = askAndPressAgain
		self.app.describeSelection(self.inExplorer, None)
		self.wait()
		self.assertEqual(len(self.dialogs), 2)
		# Once the dialog is closed, the key asks again.
		self.app._ask = ask
		self.app.describeSelection(self.inExplorer, None)
		self.wait()
		self.assertEqual((len(self.dialogs), self.said, self.shown), (3, [], []))

	def test_a_file_chosen_there_that_is_neither_is_said(self) -> None:
		self.picks = self.files("notes.txt")
		self.app.describeSelection(self.inExplorer, None)
		self.wait()
		self.assertEqual(self.said, ["SceneTell describes videos and images, and that isn't either."])
		self.assertEqual(len(self.dialogs), 1, "and it does not ask again")

	# ------------------------------------------------------------------ the organization's defaults

	def test_the_defaults_open_on_what_scenetell_says_now(self) -> None:
		self.server.defaults = {"speech.overlap": "avoid"}
		settings = mock.Mock()
		self.app.openJobDefaults(settings)
		self.assertEqual(self.defaultsShown, [], "the settings are not kept waiting")
		self.settle()
		[(parent, prep)] = self.defaultsShown
		self.assertIs(parent, settings)
		self.assertEqual(
			(prep.defaults, prep.videos, prep.canEditDefaults), ({"speech.overlap": "avoid"}, [], True)
		)
		self.assertIn("defaults afresh", self.server.asked)
		self.assertNotIn("quote", self.server.asked)
		self.server.canEdit = False
		self.app.openJobDefaults(settings)
		self.settle()
		self.assertFalse(self.defaultsShown[-1][1].canEditDefaults)
		self.assertEqual(self.said, [])

	def test_the_defaults_do_not_open_on_settings_that_were_closed_meanwhile(self) -> None:
		closed = mock.MagicMock()
		closed.__bool__.return_value = False
		self.app.openJobDefaults(closed)
		self.settle()
		self.assertEqual((self.defaultsShown, self.said), ([], []))

	def test_defaults_that_cannot_be_read_are_said_and_nothing_opens(self) -> None:
		self.server.failing = transport.TransportError("offline")
		self.app.openJobDefaults(mock.Mock())
		self.settle()
		self.assertEqual(self.defaultsShown, [])
		self.assertEqual(
			self.said, ["SceneTell can't be reached. Check your internet connection and try again."]
		)

	def test_changed_defaults_are_sent_as_they_are_and_the_window_says_they_are_saved(self) -> None:
		heard: list[tuple[str, bool]] = []
		changes = {"speech.voice": "ava", "speech.overlap": None}
		self.app.changeJobDefaults(changes, lambda saved, noPlan: heard.append((saved, noPlan)))
		self.assertEqual(heard, [], "the window is not kept waiting")
		self.settle()
		self.assertEqual(self.server.saved, [changes])
		# The window says it, once it has closed.
		self.assertEqual((heard, self.said), ([("Saved.", False)], []))

	def test_defaults_refused_for_want_of_a_plan_say_so_in_the_websites_words(self) -> None:
		heard: list[tuple[str, bool]] = []
		self.server.failing = refusal(403, "plan_required", "A plan is required.")
		self.app.changeJobDefaults({"output.audio_format": "mp3"}, lambda *how: heard.append(how))
		self.settle()
		self.assertEqual(heard, [("", True)])
		self.assertEqual(self.said, ["Nothing was saved, because this organization doesn't have a plan."])

	def test_defaults_that_cannot_be_saved_say_why(self) -> None:
		heard: list[tuple[str, bool]] = []
		self.server.failing = refusal(403, "role_required", "Owners and admins only.")
		self.app.changeJobDefaults({"speech.overlap": "avoid"}, lambda *how: heard.append(how))
		self.settle()
		self.assertEqual(heard, [("", False)])
		self.assertEqual(self.said, ["Only your organization's owners and admins can do that."])

	def test_someone_not_signed_in_signs_in_first_and_then_gets_the_window(self) -> None:
		self.server.who = ""
		signIns: list[Any] = []
		self.app.signIn = lambda onDone=None, then=None: signIns.append(then)
		self.app.describeVideos(None, quick=False)
		self.settle()
		self.assertEqual((len(signIns), self.shown, self.server.asked), (1, [], []))
		self.server.who = AMY
		signIns[0]()
		self.settle()
		self.assertEqual(len(self.shown), 1)

	# ------------------------------------------------------------------ the file dialog itself

	def test_the_file_dialog_goes_back_to_the_window_that_asked(self) -> None:
		del self.app._ask
		self.addCleanup(app.wx.FileDialog.reset_mock, return_value=True)
		dialog = app.wx.FileDialog.return_value.__enter__.return_value
		dialog.ShowModal.return_value = app.wx.ID_OK
		dialog.GetPaths.return_value = ["a.mp4", "b.mp4"]
		form = mock.Mock()
		self.assertEqual(self.app.askForVideos(form), ["a.mp4", "b.mp4"])
		self.assertIs(app.wx.FileDialog.call_args.args[0], form)
		self.assertEqual(app.wx.FileDialog.call_args.args[1], "Choose videos for SceneTell to describe")
		# NVDA's own window is told of a window only when it is the one that asks.
		self.frame.prePopup.assert_not_called()
		self.assertEqual(self.app.askForVideos(), ["a.mp4", "b.mp4"])
		self.assertIs(app.wx.FileDialog.call_args.args[0], self.frame)
		self.frame.prePopup.assert_called_once()
		self.frame.postPopup.assert_called_once()
		dialog.ShowModal.return_value = app.wx.ID_CANCEL
		self.assertEqual(self.app.askForVideos(form), [])

	# ------------------------------------------------------------------ Browse, in the form

	def test_browse_asks_only_what_depends_on_the_videos(self) -> None:
		self.app.describeVideos(None, quick=False)
		self.settle()
		[(prep, _quick)] = self.shown
		self.server.asked.clear()
		answers: list[Any] = []
		self.app.videosChosen(prep, self.files("a.mp4", "notes.txt"), answers.append)
		self.assertEqual(answers, [], "the form is not kept waiting")
		self.settle()
		[chosen] = answers
		self.assertEqual([v.name for v in chosen.videos], ["a.mp4"])
		self.assertEqual((chosen.videos[0].durationS, chosen.quotes[0].costCredits), (60.0, 120))
		self.assertEqual(sorted(self.server.asked), ["duplicates", "quote"])
		self.assertEqual(self.said, [], "the form says it, once it shows it")

	def test_browse_on_a_file_that_is_no_video_keeps_what_the_form_had(self) -> None:
		answers: list[Any] = []
		self.app.videosChosen(mock.Mock(), self.files("notes.txt"), answers.append)
		self.settle()
		self.assertEqual((answers, self.said), ([None], ["That isn't a video SceneTell can describe."]))

	def test_browse_that_fails_says_why_and_keeps_what_the_form_had(self) -> None:
		self.app.describeVideos(None, quick=False)
		self.settle()
		self.server.failing = transport.TransportError("offline")
		answers: list[Any] = []
		self.app.videosChosen(self.shown[0][0], self.files("a.mp4"), answers.append)
		self.settle()
		self.assertEqual(answers, [None])
		self.assertEqual(
			self.said, ["SceneTell can't be reached. Check your internet connection and try again."]
		)

	# ------------------------------------------------------------------ the price check

	def test_price_check_asks_for_a_video_when_none_is_selected(self) -> None:
		self.picks = self.files("a.mp4")
		self.app.priceCheck(self.inExplorer)
		self.settle()
		self.assertEqual(self.dialogs, [("Choose videos to price", None)])
		self.assertEqual(self.said, ["a.mp4, 1 minute: 120 credits. Your balance is 500 credits."])

	def test_price_check_on_the_selected_videos_shows_no_dialog(self) -> None:
		self.selected = self.files("a.mp4", "b.mp4", "notes.txt")
		self.app.priceCheck(self.inExplorer)
		self.settle()
		self.assertEqual(self.dialogs, [])
		self.assertEqual(self.said, ["2 videos, 2 minutes: 240 credits. Your balance is 500 credits."])

	# ------------------------------------------------------------------ uploading

	def test_an_upload_carries_what_the_person_was_shown(self) -> None:
		self.selected = self.files("a.mp4")
		self.app.describeVideos(self.inExplorer, quick=True)
		self.settle()
		[(prep, _quick)] = self.shown
		choices = app.submit.Choices({}, True)
		with mock.patch.object(self.app, "_uploadOne") as uploadOne:
			self.app.startUploads(prep, choices)
			self.settle()
		[call] = uploadOne.call_args_list
		self.assertEqual(call.args[1:], (prep.quotes[0], choices, False, prep.rate, prep.billing))
		self.assertEqual(self.app.uploads, [])

	def test_what_is_said_after_an_upload_is_what_happens_next(self) -> None:
		[path] = self.files("a.mp4")
		timed, noLength = app.submit.Video(path, 5, 60.0), app.submit.Video(path, 5, None)
		covered, short = app.submit.Quote(120, 500, True), app.submit.Quote(120, 50, False)
		rate = app.submit.Rate(perSecond=1.0, minimum=120)
		ready = "a.mp4 is uploaded. SceneTell will tell you when it's ready."
		waits = "a.mp4 is uploaded. Start it from Jobs and downloads when you're ready."
		for video, quote, dispatch, theRate, billing, heard in (
			(timed, covered, True, None, True, ready),
			(timed, covered, False, None, True, waits),
			(
				timed,
				short,
				True,
				None,
				True,
				"a.mp4 is uploaded. Its description starts once you have enough credits.",
			),
			(
				timed,
				short,
				True,
				None,
				False,
				"a.mp4 is uploaded. Start it from Jobs and downloads once you have enough credits.",
			),
			# SceneTell gave no price, so nothing starts by itself.
			(timed, app.submit.Quote(), True, None, True, waits),
			# No length could be read here: the person was shown the price of a second.
			(noLength, app.submit.Quote(), True, rate, True, ready),
			(noLength, app.submit.Quote(), True, None, True, waits),
		):
			with self.subTest(heard=heard), mock.patch.object(app.submit, "upload") as upload:
				self.said.clear()
				choices = app.submit.Choices({}, dispatch)
				self.app._uploadOne(app.Upload(video), quote, choices, False, theRate, billing)
				self.assertEqual(self.said, ["Uploading a.mp4 to SceneTell.", heard])
				self.assertIs(upload.call_args.kwargs["rate"], theRate)

	# ------------------------------------------------------------------ a voice's sample

	def test_a_voices_sample_is_played_by_nvda_and_its_file_removed(self) -> None:
		played: list[tuple[str, bool, bool]] = []
		nvwave = sys.modules["nvwave"]
		ended: list[bool] = []
		with (
			mock.patch.object(nvwave, "fileWavePlayer", None),
			mock.patch.object(
				nvwave,
				"playWaveFile",
				lambda path, asynchronous=True: played.append((path, os.path.exists(path), asynchronous)),
			),
		):
			self.app.playSample("ava", lambda: ended.append(True))
			self.settle()
		[(path, existed, asynchronous)] = played
		self.assertTrue(existed and not asynchronous, "it is waited for, on a thread of its own")
		self.assertFalse(os.path.exists(path))
		self.assertEqual((self.server.sampled, ended, self.said), (["ava"], [True], []))

	def test_a_sample_that_cannot_be_had_is_said(self) -> None:
		self.server.failing = transport.HttpError(404, None)
		ended: list[bool] = []
		self.app.playSample("ava", lambda: ended.append(True))
		self.settle()
		self.assertEqual((ended, self.said), ([True], ["The sample couldn't be played."]))

	def test_stopping_a_sample_asks_nvdas_player_until_it_lets_go(self) -> None:
		nvwave = sys.modules["nvwave"]
		playing, heard = threading.Event(), threading.Event()
		stops: list[int] = []

		class Player:
			def stop(self) -> None:
				stops.append(1)
				# NVDA says the first request can come too early to be heard.
				if len(stops) == 2:
					heard.set()

		def play(path: str, asynchronous: bool = True) -> None:
			nvwave.fileWavePlayer = Player()
			playing.set()
			heard.wait(5)
			nvwave.fileWavePlayer = None

		ended: list[bool] = []
		with (
			mock.patch.object(nvwave, "fileWavePlayer", None),
			mock.patch.object(nvwave, "playWaveFile", play),
		):
			self.app.playSample("ava", lambda: ended.append(True))
			self.assertTrue(playing.wait(5))
			started = time.monotonic()
			self.app.stopSample()
			self.assertLess(time.monotonic() - started, 2)
			self.settle()
			self.assertIsNone(nvwave.fileWavePlayer)
		self.assertGreaterEqual(len(stops), 2)
		self.assertEqual((ended, self.said), ([], []), "the form already knows it stopped it")
		# With nothing playing, nothing of NVDA's is touched.
		other = mock.Mock()
		with mock.patch.object(nvwave, "fileWavePlayer", other):
			self.app.stopSample()
		other.stop.assert_not_called()

	def test_a_sample_stopped_on_its_way_here_is_never_played(self) -> None:
		nvwave = sys.modules["nvwave"]
		asked, stopped = threading.Event(), threading.Event()

		def fetch(voiceId: str, dest: str) -> None:
			asked.set()
			stopped.wait(5)

		self.server.voiceSample = fetch
		ended: list[bool] = []
		other = mock.Mock()
		with (
			mock.patch.object(nvwave, "fileWavePlayer", other),
			mock.patch.object(nvwave, "playWaveFile") as play,
		):
			self.app.playSample("ava", lambda: ended.append(True))
			self.assertTrue(asked.wait(5))
			self.app.stopSample()
			stopped.set()
			self.settle()
		play.assert_not_called()
		other.stop.assert_not_called()
		self.assertEqual((ended, self.said), ([], []))


class WithoutImagesTests(unittest.TestCase):
	"""A build that holds image descriptions back (`features.IMAGES`): NVDA+Alt+D is about videos only."""

	ask = VideoTests.ask
	files = VideoTests.files
	settle = VideoTests.settle
	wait = VideoTests.wait
	names = VideoTests.names

	def setUp(self) -> None:
		VideoTests.setUp(self)  # type: ignore[arg-type]
		patch = mock.patch.object(app.features, "IMAGES", False)
		patch.start()
		self.addCleanup(patch.stop)
		# Nothing may reach the parts that are about images.
		self.images: list[str] = []
		for name in ("_describePaths", "_newPress", "_secondPress"):
			setattr(self.app, name, lambda *args, name=name: self.images.append(name))

	def test_the_key_opens_the_window_on_the_selected_videos_and_waits_for_nothing(self) -> None:
		self.selected = self.files("a.mp4", "b.mp4")
		self.app.describeSelection(self.inExplorer, 0)
		self.settle()
		self.assertEqual((self.names(), self.shown[0][1]), (["a.mp4", "b.mp4"], True))
		self.assertEqual((self.said, self.dialogs, self.timers, self.images), ([], [], [], []))

	def test_an_image_is_not_a_video(self) -> None:
		self.selected = self.files("picture.jpg")
		self.app.describeSelection(self.inExplorer, 0)
		self.wait()
		self.assertEqual(self.said, ["That isn't a video SceneTell can describe."])
		self.assertEqual((self.shown, self.dialogs, self.images), ([], [], []))

	def test_with_videos_and_images_selected_the_videos_go_ahead_and_nothing_is_said_of_the_rest(
		self,
	) -> None:
		self.selected = self.files("a.mp4", "picture.jpg")
		self.app.describeSelection(self.inExplorer, 0)
		self.settle()
		self.assertEqual((self.names(), self.said, self.images), (["a.mp4"], [], []))

	def test_with_nothing_selected_it_asks_for_videos_at_once(self) -> None:
		self.picks = self.files("a.mp4")
		for where in (self.inExplorer, self.elsewhere):
			with self.subTest(where=where):
				self.dialogs.clear()
				self.shown.clear()
				self.app.describeSelection(where, 0)
				self.settle()
				self.assertEqual(self.dialogs, [("Choose videos for SceneTell to describe", None)])
				self.assertEqual((self.names(), self.shown[0][1]), (["a.mp4"], True))
		self.assertEqual((self.said, self.timers, self.images), ([], [], []))

	def test_a_file_chosen_there_that_is_no_video_is_said(self) -> None:
		self.picks = self.files("picture.jpg")
		self.app.describeSelection(self.inExplorer, 0)
		self.wait()
		self.assertEqual(self.said, ["That isn't a video SceneTell can describe."])
		self.assertEqual((len(self.dialogs), self.shown, self.images), (1, [], []))

	def test_a_second_quick_press_does_nothing(self) -> None:
		self.selected = self.files("picture.jpg")
		self.app.describeSelection(self.inExplorer, 1)
		self.wait()
		self.assertEqual((self.said, self.shown, self.dialogs, self.images), ([], [], [], []))

	def test_a_press_while_the_dialog_is_coming_or_open_asks_nothing_more(self) -> None:
		ask = self.app._ask

		def askAsADialogDoes(*args: Any) -> list[str]:
			# A dialog that is open runs NVDA's main loop: what waited for it runs now, and so does a new press.
			self.app.describeSelection(self.elsewhere, 0)
			while self.later:
				self.later.pop(0)()
			return ask(*args)

		self.app._ask = askAsADialogDoes
		# Two presses too far apart to be a double press, both before the dialog is up.
		self.app.describeSelection(self.inExplorer, 0)
		self.app.describeSelection(self.inExplorer, 0)
		giveUp = time.monotonic() + 10
		while any(t.name.startswith("SceneTell") for t in threading.enumerate()):
			self.assertLess(time.monotonic(), giveUp, "Explorer's selection was never read")
			time.sleep(0.005)
		self.assertEqual(len(self.later), 2, "each press has read that nothing is selected")
		self.wait()
		self.assertEqual(len(self.dialogs), 1)
		# Once the dialog is closed, the key asks again.
		self.app._ask = ask
		self.app.describeSelection(self.inExplorer, 0)
		self.wait()
		self.assertEqual((len(self.dialogs), self.said, self.shown), (2, [], []))


if __name__ == "__main__":
	unittest.main()
