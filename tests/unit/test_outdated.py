"""A version of the add-on that SceneTell no longer serves: every request is refused, and what is heard.

SceneTell is a local server that refuses as the real one does: everything under /api/
with 426 `client_outdated`, and nothing else. The add-on's own client talks to it. NVDA
and wx are stand-ins, and nothing is spoken or shown.
"""

from __future__ import annotations

import builtins
import http.server
import importlib
import json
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
	"NVDAState",
)
OWN_STAND_INS = ("settings", "explorer", "screen", "clipboard")

UPDATE = (
	"This version of the SceneTell add-on is out of date and can't be used. "
	"Update it in the Add-on Store, in NVDA's Tools menu."
)
# The sentence that comes with the refusal. The add-on says its own instead.
REFUSAL = {"detail": "Too old, in the server's words.", "code": "client_outdated"}

# An account's id. The image history's file is named by it.
AMY = "00000000-0000-4000-8000-00000000000a"

patches: list[Any] = []
folder: Any = None
app: Any = None
client: Any = None
describing: Any = None
feedback: Any = None
oauth: Any = None
submit: Any = None
transport: Any = None
watcher: Any = None


def setUpModule() -> None:
	"""Import app.py as NVDA does, as part of a package, with the stand-ins in place."""
	global folder, app, client, describing, feedback, oauth, submit, transport, watcher
	folder = tempfile.TemporaryDirectory(prefix="sceneTell-test-")
	package = types.ModuleType("sceneTell")
	package.__path__ = [os.path.abspath(ADDON)]  # type: ignore[attr-defined]
	modules: dict[str, Any] = {"sceneTell": package}
	modules |= {name: mock.MagicMock() for name in STAND_INS}
	# NVDA's configuration folder: one that is not there, so that nothing is ever found in it.
	nowhere = os.path.join(tempfile.gettempdir(), "sceneTell-test-no-such-configuration")
	modules["NVDAState"] = types.SimpleNamespace(WritePaths=types.SimpleNamespace(configDir=nowhere))
	modules |= {f"sceneTell.{name}": mock.MagicMock() for name in OWN_STAND_INS}
	modules["languageHandler"].getLanguage.return_value = "en"
	modules["NVDAState"].WritePaths.configDir = folder.name
	patches.append(mock.patch.dict(sys.modules, modules))
	# NVDA's translation functions, in English.
	patches.append(mock.patch.object(builtins, "_", lambda text: text, create=True))
	patches.append(
		mock.patch.object(builtins, "ngettext", lambda one, many, n: one if n == 1 else many, create=True)
	)
	for patch in patches:
		patch.start()
	app = importlib.import_module("sceneTell.app")
	feedback = importlib.import_module("sceneTell.feedback")
	client = importlib.import_module("sceneTell.core.client")
	describing = importlib.import_module("sceneTell.core.describing")
	oauth = importlib.import_module("sceneTell.core.oauth")
	submit = importlib.import_module("sceneTell.core.submit")
	transport = importlib.import_module("sceneTell.core.transport")
	watcher = importlib.import_module("sceneTell.watcher")


def tearDownModule() -> None:
	while patches:
		patches.pop().stop()
	folder.cleanup()


class Server:
	"""SceneTell, refusing a version of the add-on as `answer` says. It keeps each request's method and path."""

	def __init__(self, answer: tuple[int, Any] = (426, REFUSAL)) -> None:
		outer = self
		self.answer = answer
		self.requests: list[tuple[str, str]] = []

		class Handler(http.server.BaseHTTPRequestHandler):
			def _any(self) -> None:
				length = int(self.headers.get("Content-Length") or 0)
				if length:
					self.rfile.read(length)
				outer.requests.append((self.command, self.path.partition("?")[0]))
				# Signing in, renewing a token and signing out are not the API, and are never refused.
				status, payload = outer.answer if self.path.startswith("/api/") else (200, {})
				data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
				self.send_response(status)
				self.send_header("Content-Length", str(len(data)))
				self.end_headers()
				self.wfile.write(data)

			do_GET = do_POST = do_PUT = do_PATCH = _any

			def log_message(self, *args: Any) -> None:
				pass

		self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
		self.url = f"http://127.0.0.1:{self.server.server_port}"
		threading.Thread(target=self.server.serve_forever, daemon=True).start()

	def close(self) -> None:
		self.server.shutdown()
		self.server.server_close()


class MemoryStore:
	def __init__(self, tokens: Any) -> None:
		self.tokens = tokens

	def load(self) -> Any:
		return self.tokens

	def save(self, tokens: Any) -> None:
		self.tokens = tokens


class Refused(unittest.TestCase):
	"""A sign-in from before SceneTell stopped serving this version, and the server that refuses it."""

	def setUp(self) -> None:
		self.server = Server()
		self.addCleanup(self.server.close)
		# The account and the organization came with the sign-in, so neither is asked for again.
		tokens = oauth.Tokens("A", "R", time.time() + 3600, account=AMY, organization="org1")
		self.store = MemoryStore(tokens)
		self.client = client.Client(self.server.url, self.store)


class ClientTests(Refused):
	def test_every_request_ends_as_the_one_error_and_is_sent_once(self) -> None:
		chat = describing.ImageChat("a.jpg", sha256="0" * 64, contentType="image/jpeg", language="en")
		video = submit.Video("clip.mp4", 1000, 60.0)
		with tempfile.TemporaryDirectory() as d:
			requests: dict[str, Callable[[], Any]] = {
				"jobs": self.client.jobs,
				"job": lambda: self.client.job("j1"),
				"billing": self.client.billing,
				"balance": self.client.balance,
				"features": self.client.features,
				"defaults": lambda: self.client.jobDefaults(fresh=True),
				"voices": self.client.voices,
				"price": lambda: self.client.quoteUpload(60),
				"same upload": lambda: self.client.duplicates(1000),
				"upload": lambda: self.client.createIngress("clip.mp4", "video/mp4", 1000),
				"job from an upload": lambda: self.client.processIngress("i1", {}),
				"coupon": lambda: self.client.redeemCoupon("SPRING"),
				"referral": self.client.referral,
				"news": self.client.announcements,
				"download": lambda: self.client.downloadFile({"kind": "video", "output_id": "o1"}, "clip", d),
				"image": lambda: self.client.describeImage(chat, b"not a picture Windows can copy"),
				"question": lambda: self.client.askAboutImage("i1", "What colour is it?"),
				# What goes on without an answer, as when a price can't be asked, does not go on without this.
				"one price": lambda: submit.quote(self.client, video),
				"the price of a second": lambda: submit.rate(self.client),
				"a job of the same upload": lambda: submit.duplicate(self.client, video),
				"everything a New job window shows": lambda: submit.prepare(self.client, [video]),
				"an upload": lambda: submit.upload(self.client, video, submit.Quote(), mock.Mock()),
			}
			for name, request in requests.items():
				with self.subTest(name):
					self.server.requests.clear()
					with self.assertRaises(client.Outdated):
						request()
					self.assertTrue(self.server.requests, "SceneTell was asked")
					for asked in set(self.server.requests):
						self.assertEqual(self.server.requests.count(asked), 1, f"{asked} was sent again")
		self.assertTrue(self.client.signedIn(), "and the sign-in is kept for after the update")
		self.assertEqual(self.store.tokens.accessToken, "A")

	def test_the_refusal_is_known_by_its_status_or_by_its_code(self) -> None:
		for answer in ((426, REFUSAL), (426, b"<html>not ours to read</html>"), (403, REFUSAL)):
			with self.subTest(answer=answer):
				self.server.answer = answer
				with self.assertRaises(client.Outdated):
					self.client.billing()

	def test_any_other_refusal_is_what_it_always_was(self) -> None:
		self.server.answer = (403, {"detail": "That takes a plan.", "code": "plan_required"})
		with self.assertRaises(transport.HttpError) as raised:
			self.client.billing()
		self.assertEqual((raised.exception.status, raised.exception.code), (403, "plan_required"))

	def test_signing_out_is_not_refused(self) -> None:
		self.client.signOut()
		self.assertFalse(self.client.signedIn())
		self.assertIn(("POST", oauth.REVOKE_PATH), self.server.requests)
		self.assertFalse([path for _method, path in self.server.requests if path.startswith("/api/")])


class WordsTests(unittest.TestCase):
	def test_it_is_said_the_same_way_wherever_an_error_is_put_into_words(self) -> None:
		refused = client.Outdated()
		self.assertEqual(feedback.errorText(refused), UPDATE)
		self.assertEqual(feedback.errorText(refused, serverWords=True), UPDATE)
		self.assertEqual(feedback.couponErrorText(refused), UPDATE)
		self.assertEqual(feedback.updateText(), UPDATE)


class AppTests(Refused):
	def setUp(self) -> None:
		super().setUp()
		home = tempfile.TemporaryDirectory(prefix="sceneTell-test-")
		self.addCleanup(home.cleanup)
		self.said: list[str] = []
		self.later: list[Callable[[], None]] = []
		self.threads: list[threading.Thread] = []
		started = app.background

		def background(*args: Any, **more: Any) -> threading.Thread:
			self.threads.append(thread := started(*args, **more))
			return thread

		for patch in (
			mock.patch.dict(os.environ, {"LOCALAPPDATA": home.name}),
			mock.patch.object(app, "background", background),
			mock.patch.object(app.feedback, "speak", lambda text, interrupt=False: self.said.append(text)),
			mock.patch.object(app.feedback, "problem", lambda *args, **more: None),
			mock.patch.object(app.wx, "CallAfter", lambda fn, *args: self.later.append(lambda: fn(*args))),
		):
			patch.start()
			self.addCleanup(patch.stop)
		self.app = app.App()
		self.app.client = lambda: self.client

	def hear(self, command: Callable[[], None]) -> list[str]:
		"""What a command says, once its threads and NVDA's main loop have nothing more to do."""
		self.said.clear()
		command()
		giveUp = time.monotonic() + 10
		while self.threads or self.later:
			self.assertLess(time.monotonic(), giveUp, f"nothing more happens. Said: {self.said}")
			while self.threads:
				self.threads.pop(0).join(10)
			while self.later:
				self.later.pop(0)()
		return list(self.said)

	def test_a_command_says_to_update_once_and_nothing_else(self) -> None:
		told: list[Any] = []
		for name, command in (
			("status", self.app.status),
			("referral link", self.app.copyReferralLink),
			("what's new", self.app.whatsNew),
			("coupon", lambda: self.app.redeemCoupon("SPRING", lambda gave, wrongCode: told.append(gave))),
		):
			with self.subTest(name):
				self.assertEqual(self.hear(command), [UPDATE])
		self.assertEqual(told, [""], "the coupon's window is told that nothing was given")

	def test_signing_out_still_works(self) -> None:
		buttons = mock.Mock(OK="ok", YES="keep", NO="delete")
		dialog = mock.Mock()
		dialog.ask.return_value = dialog.confirm.return_value = "ok"
		message = mock.Mock(MessageDialog=dialog, ReturnCode=buttons)
		with mock.patch.dict(sys.modules, {"gui": mock.Mock(), "gui.message": message}):
			self.assertEqual(self.hear(self.app.signOut), ["Signed out of SceneTell."])
		self.assertFalse(self.client.signedIn())


class WatcherTests(Refused):
	def setUp(self) -> None:
		super().setUp()
		self.said: list[str] = []
		self.changes: list[Any] = []
		for patch in (
			mock.patch.object(
				watcher.feedback, "speak", lambda text, interrupt=False: self.said.append(text)
			),
			mock.patch.object(watcher.feedback, "problem", lambda *args, **more: None),
			mock.patch.object(watcher.settings, "conf", lambda: {"watch": True, "watchMinutes": 2}),
		):
			patch.start()
			self.addCleanup(patch.stop)
		self.watcher = watcher.Watcher(lambda: self.client, self.changes.append)

	def test_the_background_check_says_nothing_and_asks_less_and_less_often(self) -> None:
		waits = []
		for _ in range(6):
			self.watcher._check(False)
			waits.append(self.watcher._interval())
		self.assertEqual((self.said, self.changes), ([], []))
		self.assertEqual(waits, [120, 240, 480, 960, 1800, 1800])
		self.assertEqual(len(self.server.requests), 6, "one small request each time, and nothing downloaded")

	def test_a_check_the_person_asked_for_says_to_update(self) -> None:
		self.watcher._check(True)
		self.assertEqual(self.said, [UPDATE])


if __name__ == "__main__":
	unittest.main()
