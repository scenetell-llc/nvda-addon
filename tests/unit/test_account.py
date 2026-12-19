"""The account's commands: what the status says of the account, coupons, the referral link and What's new.

The sentences are the website's, so each is written out here as it must be heard. NVDA,
wx and Windows' date formats are stand-ins, and SceneTell is a local server or a fake.
Nothing is spoken, shown or copied.
"""

from __future__ import annotations

import builtins
import datetime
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
)
OWN_STAND_INS = ("settings", "explorer", "screen", "clipboard", "watcher")

# Midday in UTC, so the day is the same in every time zone the tests may run in.
JAN_15, FEB_1, MAR_9 = "2027-01-15T12:00:00+00:00", "2027-02-01T12:00:00Z", "2027-03-09T12:00:00+00:00"

patches: list[Any] = []
app: Any = None
client: Any = None
feedback: Any = None
oauth: Any = None
transport: Any = None


def longDate(locale: Any, flags: int, moment: datetime.datetime, form: Any) -> str:
	"""Windows' long date, as it is for English in the United States."""
	return f"{moment:%A}, {moment:%B} {moment.day}, {moment.year}"


def shortTime(locale: Any, flags: int, moment: datetime.datetime, form: Any) -> str:
	return f"{moment.hour % 12 or 12}:{moment:%M} {moment:%p}"


def setUpModule() -> None:
	"""Import app.py as NVDA does, as part of a package, with the stand-ins in place."""
	global app, client, feedback, oauth, transport
	package = types.ModuleType("sceneTell")
	package.__path__ = [os.path.abspath(ADDON)]  # type: ignore[attr-defined]
	modules: dict[str, Any] = {"sceneTell": package}
	modules |= {name: mock.MagicMock() for name in STAND_INS}
	# NVDA's configuration folder: one that is not there, so that nothing is ever found in it.
	nowhere = os.path.join(tempfile.gettempdir(), "sceneTell-test-no-such-configuration")
	modules["NVDAState"] = types.SimpleNamespace(WritePaths=types.SimpleNamespace(configDir=nowhere))
	modules |= {f"sceneTell.{name}": mock.MagicMock() for name in OWN_STAND_INS}
	modules["languageHandler"].getLanguage.return_value = "en"
	modules["winKernel"] = types.SimpleNamespace(
		LOCALE_NAME_USER_DEFAULT=None,
		DATE_LONGDATE=2,
		TIME_NOSECONDS=2,
		GetDateFormatEx=longDate,
		GetTimeFormatEx=shortTime,
	)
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
	oauth = importlib.import_module("sceneTell.core.oauth")
	transport = importlib.import_module("sceneTell.core.transport")


def tearDownModule() -> None:
	while patches:
		patches.pop().stop()


def refusal(status: int, code: str = "", detail: str = "") -> Exception:
	return transport.HttpError(status, {"code": code, "detail": detail} if code else None)


def summary(credits: int | None = 1000, revisions: int = 0, plan: Any = None, **more: Any) -> dict[str, Any]:
	"""SceneTell's billing summary, as `GET /api/v1/billing/` answers."""
	balances = {"revision": revisions} | ({} if credits is None else {"describe_video": credits})
	return {"balances": balances, "expiring": [], "plan": plan, "locked": False, **more}


def plan(name: str = "Pro", **more: Any) -> dict[str, Any]:
	"""A plan that is paid for each month and renews, unless told otherwise."""
	return {
		"name": name,
		"term": "monthly",
		"status": "active",
		"current_term_end": JAN_15,
		"cancel_at_period_end": False,
		"granted": False,
		"granted_until": None,
		**more,
	}


def expiring(count: int, when: str, kind: str = "revision") -> dict[str, Any]:
	return {"credit_type": kind, "credits": count, "expires_at": when}


class DateTests(unittest.TestCase):
	def test_a_day_is_written_out_as_windows_writes_a_long_date(self) -> None:
		self.assertEqual(feedback.date(JAN_15), "Friday, January 15, 2027")
		self.assertEqual(feedback.date(FEB_1), "Monday, February 1, 2027")

	def test_a_day_is_the_one_in_this_computers_time_zone_unless_scenetell_counts_it_in_utc(self) -> None:
		late = "2027-01-15T23:30:00-12:00"
		here = datetime.datetime.fromisoformat(late).astimezone()
		self.assertEqual(feedback.date(late), longDate(None, 0, here, None))
		self.assertEqual(feedback.date(late, utc=True), "Saturday, January 16, 2027")

	def test_a_time_is_the_day_and_the_time_of_day_here(self) -> None:
		here = datetime.datetime.fromisoformat(JAN_15).astimezone()
		self.assertEqual(
			feedback.dateTime(JAN_15), f"{longDate(None, 0, here, None)}, {shortTime(None, 0, here, None)}"
		)
		self.assertRegex(feedback.dateTime(JAN_15), r"^Friday, January 15, 2027, \d+:\d\d [AP]M$")

	def test_what_cannot_be_read_as_a_time_is_nothing(self) -> None:
		for value in ("", "soon", "2027-13-45"):
			with self.subTest(value=value):
				self.assertEqual((feedback.date(value), feedback.dateTime(value)), ("", ""))


class AccountSentenceTests(unittest.TestCase):
	"""What the status says after the jobs: the website's Billing page, a sentence for each thing."""

	def test_no_plan_and_no_revisions_is_the_balance_alone(self) -> None:
		self.assertEqual(app.accountSentences(summary(1000)), ["Balance: 1,000 credits."])
		self.assertEqual(app.accountSentences(summary(1)), ["Balance: 1 credit."])
		self.assertEqual(app.accountSentences(summary(0)), ["Balance: 0 credits."])

	def test_nothing_is_said_of_what_scenetell_did_not_send(self) -> None:
		self.assertEqual(app.accountSentences({}), [])
		locked = "This organization is locked. Nothing can be dispatched or bought until support unlocks it."
		self.assertEqual(
			app.accountSentences(summary(1000, locked=True)),
			[locked, "Balance: 1,000 credits."],
			"a locked organization is told so first",
		)
		self.assertEqual(app.accountSentences(summary(None)), [])
		self.assertEqual(app.accountSentences({"balances": None, "plan": None, "expiring": None}), [])

	def test_a_plan_paid_each_month_renews(self) -> None:
		self.assertEqual(
			app.accountSentences(summary(6200, 5, plan())),
			[
				"Balance: 6,200 credits.",
				"You have 5 revisions.",
				"Plan: Pro, billed monthly.",
				"Renews on Friday, January 15, 2027.",
			],
		)

	def test_a_plan_paid_each_year(self) -> None:
		said = app.accountSentences(summary(0, 0, plan("Standard", term="yearly", current_term_end=MAR_9)))
		self.assertEqual(
			said,
			[
				"Balance: 0 credits.",
				"You have no revisions.",
				"Plan: Standard, billed yearly.",
				"Renews on Tuesday, March 9, 2027.",
			],
		)

	def test_a_cancelled_plan_ends(self) -> None:
		said = app.accountSentences(summary(10, 0, plan("Basic", cancel_at_period_end=True)))
		self.assertEqual(
			said[2:], ["Plan: Basic, billed monthly.", "Cancelled; ends on Friday, January 15, 2027."]
		)

	def test_a_plan_whose_payment_failed_says_so_in_a_few_words(self) -> None:
		said = app.accountSentences(summary(10, 2, plan(status="past_due")))
		self.assertEqual(
			said[2:],
			["Plan: Pro, billed monthly.", "The last payment failed.", "Renews on Friday, January 15, 2027."],
		)

	def test_a_plan_with_no_day_says_no_day(self) -> None:
		for end in (None, "", "not a time"):
			with self.subTest(end=end):
				said = app.accountSentences(summary(10, 0, plan(current_term_end=end)))
				self.assertEqual(said[2:], ["Plan: Pro, billed monthly."])

	def test_a_plan_that_scenetell_provides(self) -> None:
		given = plan(granted=True, term=None, current_term_end=None)
		self.assertEqual(
			app.accountSentences(summary(500, 5, given))[2:],
			["Plan: Pro, provided by SceneTell at no charge."],
		)
		# Its last day is counted in UTC, as the website shows it, whatever the time zone here.
		until = plan(granted=True, term=None, current_term_end=None, granted_until="2027-02-01T00:30:00Z")
		self.assertEqual(
			app.accountSentences(summary(500, 5, until))[2:],
			["Plan: Pro, provided by SceneTell at no charge until Monday, February 1, 2027."],
		)

	def test_one_revision_that_expires(self) -> None:
		said = app.accountSentences(summary(10, 1, plan(), expiring=[expiring(1, FEB_1)]))
		self.assertEqual(said[1:3], ["You have 1 revision.", "It expires on Monday, February 1, 2027."])

	def test_revisions_that_expire_on_different_days_soonest_first(self) -> None:
		entries = [expiring(1, JAN_15), expiring(4, FEB_1)]
		said = app.accountSentences(summary(10, 7, plan(), expiring=entries))
		self.assertEqual(
			said[1:4],
			[
				"You have 7 revisions.",
				"1 of them expires on Friday, January 15, 2027.",
				"4 of them expire on Monday, February 1, 2027.",
			],
		)

	def test_revisions_that_never_expire_say_no_day(self) -> None:
		self.assertEqual(
			app.accountSentences(summary(10, 3, plan()))[1:3],
			["You have 3 revisions.", "Plan: Pro, billed monthly."],
		)

	def test_credits_that_expire_are_not_revisions(self) -> None:
		entries = [expiring(600, JAN_15, "describe_video"), expiring(2, FEB_1)]
		said = app.accountSentences(summary(10, 2, plan(), expiring=entries))
		self.assertEqual(
			said[1:3], ["You have 2 revisions.", "2 of them expire on Monday, February 1, 2027."]
		)

	def test_revisions_without_a_plan_wait_for_one(self) -> None:
		said = app.accountSentences(summary(40, 2, expiring=[expiring(2, FEB_1)]))
		self.assertEqual(
			said,
			[
				"Balance: 40 credits.",
				"You have 2 revisions.",
				"2 of them expire on Monday, February 1, 2027.",
				"Revisions can be used while you have a plan.",
			],
		)

	def test_a_day_that_cannot_be_read_is_left_out(self) -> None:
		said = app.accountSentences(summary(10, 2, plan(), expiring=[expiring(2, "soon")]))
		self.assertEqual(said[1:3], ["You have 2 revisions.", "Plan: Pro, billed monthly."])


class CouponWordTests(unittest.TestCase):
	def test_what_a_coupon_gave(self) -> None:
		for reward, said in (
			(
				{"credits": 1500, "revisions": 2},
				"Coupon redeemed: Spring. 1,500 credits and 2 revisions were added to your balance.",
			),
			(
				{"credits": 1500, "revisions": 1},
				"Coupon redeemed: Spring. 1,500 credits and 1 revision were added to your balance.",
			),
			(
				{"credits": 500, "revisions": None},
				"Coupon redeemed: Spring. 500 credits were added to your balance.",
			),
			(
				{"credits": None, "revisions": 1},
				"Coupon redeemed: Spring. 1 revision was added to your balance.",
			),
			(
				{"credits": None, "revisions": 3},
				"Coupon redeemed: Spring. 3 revisions were added to your balance.",
			),
			({"credits": None, "revisions": None}, "Coupon redeemed: Spring."),
			({}, "Coupon redeemed: Spring."),
		):
			with self.subTest(reward=reward):
				self.assertEqual(app.couponText({"name": "Spring", "reward": reward}), said)

	def test_why_a_coupon_was_not_redeemed(self) -> None:
		unavailable = (
			"That code can't be redeemed. Check it and try again; a coupon can also expire or be used up."
		)
		locked = "This organization is locked. Coupons can't be redeemed until support unlocks it."
		for error, said in (
			(refusal(404, "coupon_unavailable", "No."), unavailable),
			(
				refusal(409, "coupon_already_redeemed", "already redeemed"),
				"This coupon has already been redeemed on this account.",
			),
			(refusal(423, "account_locked", "This organization is locked."), locked),
			(refusal(423), locked),
			(
				refusal(429, "slow_down", "Slow down."),
				"Too many tries. Wait a while before trying another code.",
			),
			(refusal(429), "Too many tries. Wait a while before trying another code."),
			(refusal(400, "refused", "No."), "That coupon was refused."),
			(refusal(403, "forbidden", "No."), "That coupon was refused."),
		):
			with self.subTest(error=error):
				self.assertEqual(feedback.couponErrorText(error), said)

	def test_what_is_not_about_the_coupon_is_told_as_everywhere_else(self) -> None:
		for error in (
			refusal(500),
			refusal(502, "bad_gateway", "Try later."),
			refusal(404, "organization_not_found", "No such organization."),
			transport.TransportError("no route"),
			app.SignedOut(),
		):
			with self.subTest(error=error):
				self.assertEqual(feedback.couponErrorText(error), feedback.errorText(error))
				self.assertNotIn("coupon", feedback.couponErrorText(error).lower())


class LockedTests(unittest.TestCase):
	def test_a_locked_organization_is_sent_to_support_and_not_to_the_billing_page(self) -> None:
		said = (
			"This organization's billing is locked while a payment problem is looked into, "
			"so this is not available. Contact support."
		)
		for error in (refusal(423, "account_locked", "This organization is locked."), refusal(423)):
			with self.subTest(error=error):
				self.assertEqual(feedback.errorText(error), said)
				self.assertEqual(feedback.errorText(error, serverWords=True), said)


class ReferralWordTests(unittest.TestCase):
	def test_what_the_link_has_earned(self) -> None:
		self.assertEqual(
			app.referralEarned({"credits_earned": 3000}), "Your referrals have earned you 3,000 credits."
		)
		for nothing in ({"credits_earned": 0}, {"credits_earned": None}, {}):
			with self.subTest(summary=nothing):
				self.assertEqual(app.referralEarned(nothing), "")


class NewsTests(unittest.TestCase):
	SERVER = "https://app.scenetell.ai"

	def post(self, when: str, body: str) -> dict[str, Any]:
		return {"announcement_id": "id", "published_at": when, "body_html": body}

	def heading(self, when: str) -> str:
		return feedback.dateTime(when)

	def test_each_post_is_headed_by_its_day_and_time_in_scenetells_order(self) -> None:
		posts = [self.post(FEB_1, "<p>Newer.</p>"), self.post(JAN_15, "<h3>Languages</h3>\n<p>Older.</p>")]
		self.assertEqual(
			app.newsHtml(posts, self.SERVER),
			f"<h2>{self.heading(FEB_1)}</h2>\n<p>Newer.</p>\n"
			f"<h2>{self.heading(JAN_15)}</h2>\n<h3>Languages</h3>\n<p>Older.</p>",
		)
		self.assertRegex(self.heading(FEB_1), r"^\w+, February 1, 2027, \d+:\d\d [AP]M$")

	def test_no_posts_says_so_in_the_websites_words(self) -> None:
		self.assertEqual(app.newsHtml([], self.SERVER), "<p>No announcements yet.</p>")

	def test_a_link_to_a_page_of_scenetells_gets_its_server(self) -> None:
		body = (
			'<p><a href="/frontend/billing">Plans</a>, <a href="https://example.org/a">elsewhere</a>, '
			'<a href="//example.org/b">there</a> and <a href="#top">here</a>.</p>'
		)
		page = app.newsHtml([self.post(JAN_15, body)], self.SERVER)
		self.assertIn('<a href="https://app.scenetell.ai/frontend/billing">Plans</a>', page)
		for kept in ('href="https://example.org/a"', 'href="//example.org/b"', 'href="#top"'):
			self.assertIn(kept, page)

	def test_a_time_that_cannot_be_read_is_shown_as_it_came_and_cannot_be_markup(self) -> None:
		page = app.newsHtml([self.post("<b>soon</b>", "<p>News.</p>")], self.SERVER)
		self.assertEqual(page, "<h2>&lt;b&gt;soon&lt;/b&gt;</h2>\n<p>News.</p>")

	def test_nvda_keeps_what_is_there_to_read(self) -> None:
		"""NVDA cleans the page with nh3 before it shows it. The headings, lists and links must still be there."""
		try:
			import nh3
		except ImportError:
			self.skipTest("nh3, which NVDA cleans the page with, is not installed")
		body = (
			'<h3>Languages</h3>\n<p>Now <strong>forty</strong>, with <a href="/frontend/billing">plans</a>.</p>\n'
			"<ul>\n<li>One</li>\n</ul>\n<script>alert(1)</script>"
		)
		cleaned = nh3.clean(app.newsHtml([self.post(JAN_15, body)], self.SERVER))
		for kept in (
			f"<h2>{self.heading(JAN_15)}</h2>",
			"<h3>Languages</h3>",
			"<strong>forty</strong>",
			"<li>One</li>",
			'<a href="https://app.scenetell.ai/frontend/billing"',
		):
			with self.subTest(kept=kept):
				self.assertIn(kept, cleaned)
		self.assertNotIn("alert", cleaned)


class FakeServer:
	"""A local HTTP server that answers as `handle` says, and keeps each request's method, path and body.

	It lists the person's organizations by itself. The organization that a request names
	goes in `named`, and is left out of the path.
	"""

	def __init__(self, handle: Callable[[str, str, bytes], tuple[int, Any]]) -> None:
		outer = self
		self.requests: list[tuple[str, str, bytes]] = []
		self.named: list[str] = []

		class Handler(http.server.BaseHTTPRequestHandler):
			def _any(self) -> None:
				length = int(self.headers.get("Content-Length") or 0)
				body = self.rfile.read(length) if length else b""
				if self.path == client.ORGANIZATIONS_PATH:
					status, payload = 200, {"account_id": "amy", "organizations": [{"id": "org1"}]}
				else:
					path, _, organization = self.path.partition("organization=")
					outer.named.append(organization)
					outer.requests.append((self.command, path.rstrip("?&"), body))
					status, payload = handle(self.command, path.rstrip("?&"), body)
				data = json.dumps(payload).encode()
				self.send_response(status)
				self.send_header("Content-Type", "application/json")
				self.send_header("Content-Length", str(len(data)))
				self.end_headers()
				self.wfile.write(data)

			do_GET = do_POST = _any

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


class ClientTests(unittest.TestCase):
	def serve(self, handle: Callable[[str, str, bytes], tuple[int, Any]]) -> tuple[FakeServer, Any]:
		server = FakeServer(handle)
		self.addCleanup(server.close)
		tokens = oauth.Tokens("A", "R", time.time() + 3600)
		return server, client.Client(server.url, MemoryStore(tokens))

	def test_the_billing_summary_comes_as_scenetell_sends_it(self) -> None:
		sent = summary(6200, 5, plan(), expiring=[expiring(5, FEB_1)], waiting=[], something_new=1)
		server, c = self.serve(lambda method, path, body: (200, sent))
		self.assertEqual(c.billing(), sent)
		self.assertEqual(server.requests, [("GET", "/api/v1/billing/", b"")])
		self.assertEqual(server.named, ["org1"])

	def test_a_coupon_is_redeemed_by_its_code_for_the_organization(self) -> None:
		answer = {"name": "Spring", "reward": {"credits": 500, "revisions": None}, "balances": {}}
		server, c = self.serve(lambda method, path, body: (200, answer))
		self.assertEqual(c.redeemCoupon("EXAMPLE-CODE"), answer)
		[(method, path, body)] = server.requests
		self.assertEqual(
			(method, path, json.loads(body)), ("POST", "/api/v1/coupons/redeem/", {"code": "EXAMPLE-CODE"})
		)
		self.assertEqual(server.named, ["org1"])

	def test_a_refused_coupon_is_not_sent_again(self) -> None:
		for status, code in (
			(404, "coupon_unavailable"),
			(409, "coupon_already_redeemed"),
			(423, "account_locked"),
		):
			server, c = self.serve(lambda method, path, body: (status, {"code": code, "detail": "No."}))
			with self.subTest(code=code):
				with self.assertRaises(transport.HttpError) as raised:
					c.redeemCoupon("X")
				self.assertEqual((raised.exception.status, raised.exception.code), (status, code))
				self.assertEqual(len(server.requests), 1)

	def test_the_referral_link_is_built_as_the_web_app_builds_it(self) -> None:
		answer = {
			"code": "abc123",
			"credits_earned": 1000,
		}
		server, c = self.serve(lambda method, path, body: (200, answer))
		self.assertEqual(c.referral(), answer)
		self.assertEqual(server.requests, [("GET", "/api/v1/referral/", b"")])
		self.assertEqual(c.referralUrl("abc123"), f"{server.url}/frontend/signup/referral/abc123")
		public = client.Client("https://app.scenetell.ai/", MemoryStore(None))
		self.assertEqual(
			public.referralUrl("abc123"), "https://app.scenetell.ai/frontend/signup/referral/abc123"
		)

	def test_the_news_comes_in_scenetells_order(self) -> None:
		posts = [
			{"announcement_id": "b", "published_at": FEB_1, "body_html": "<p>Newer.</p>"},
			{"announcement_id": "a", "published_at": JAN_15, "body_html": "<p>Older.</p>"},
		]
		server, c = self.serve(lambda method, path, body: (200, {"announcements": posts}))
		self.assertEqual(c.announcements(), posts)
		self.assertEqual(server.requests, [("GET", "/api/v1/announcements/", b"")])

	def test_no_news_is_an_empty_list(self) -> None:
		_server, c = self.serve(lambda method, path, body: (200, {"announcements": []}))
		self.assertEqual(c.announcements(), [])


class FakeSceneTell:
	"""SceneTell as the account's commands ask it: each answer is a value to give or an error to raise."""

	baseUrl = "https://app.scenetell.ai"

	def __init__(self) -> None:
		self.who = "amy"
		self.asked: list[Any] = []
		self.answers: dict[str, Any] = {
			"jobs": [],
			"billing": summary(1000),
			"referral": {"code": "abc123", "credits_earned": 0},
			"announcements": [],
			"redeemCoupon": {"name": "Spring", "reward": {"credits": 500, "revisions": None}},
		}

	def signedIn(self) -> bool:
		return bool(self.who)

	def _answer(self, name: str, *args: Any) -> Any:
		self.asked.append((name, *args) if args else name)
		answer = self.answers[name]
		if isinstance(answer, Exception):
			raise answer
		return answer

	def jobs(self) -> Any:
		return self._answer("jobs")

	def billing(self) -> Any:
		return self._answer("billing")

	def balance(self) -> Any:
		raise AssertionError("the status reads the billing summary, which has the balance")

	def referral(self) -> Any:
		return self._answer("referral")

	def referralUrl(self, code: str) -> str:
		return f"{self.baseUrl}/frontend/signup/referral/{code}"

	def announcements(self) -> Any:
		return self._answer("announcements")

	def redeemCoupon(self, code: str) -> Any:
		return self._answer("redeemCoupon", code)


class AppTests(unittest.TestCase):
	"""The commands themselves: what is asked of SceneTell, and what is heard, shown and copied."""

	def setUp(self) -> None:
		folder = tempfile.TemporaryDirectory(prefix="sceneTell-test-")
		self.addCleanup(folder.cleanup)
		self.said: list[str] = []
		self.later: list[Callable[[], None]] = []
		self.soon: list[Callable[[], None]] = []
		self.threads: list[threading.Thread] = []
		self.copied: list[str] = []
		self.clipboardWorks = True
		self.foreground: Any = None
		self.shown: list[Any] = []
		api = types.SimpleNamespace(getForegroundObject=lambda: self.foreground, copyToClip=self.copy)
		windows = types.ModuleType("sceneTell.ui")
		windows.coupon = mock.Mock(show=lambda theApp: self.shown.append("coupon"))  # type: ignore[attr-defined]
		started = app.background

		def background(*args: Any, **more: Any) -> threading.Thread:
			self.threads.append(thread := started(*args, **more))
			return thread

		self.page = sys.modules["ui"].browseableMessage
		self.page.reset_mock()
		for patch in (
			mock.patch.dict(sys.modules, {"sceneTell.ui": windows, "api": api}),
			mock.patch.dict(os.environ, {"LOCALAPPDATA": folder.name}),
			mock.patch.object(app, "background", background),
			mock.patch.object(app.feedback, "speak", lambda text, interrupt=False: self.said.append(text)),
			mock.patch.object(app.wx, "CallAfter", lambda fn, *args: self.later.append(lambda: fn(*args))),
			mock.patch.object(app.wx, "CallLater", lambda ms, fn, *args: self.soon.append(lambda: fn(*args))),
		):
			patch.start()
			self.addCleanup(patch.stop)
		self.server = FakeSceneTell()
		self.app = app.App()
		self.app.client = lambda: self.server

	def copy(self, text: str) -> bool:
		if self.clipboardWorks:
			self.copied.append(text)
		return self.clipboardWorks

	def settle(self) -> None:
		"""Run the threads and NVDA's main loop until nothing more happens. What waits a little goes on waiting."""
		giveUp = time.monotonic() + 10
		while self.threads or self.later:
			self.assertLess(time.monotonic(), giveUp, f"nothing more happens. Said: {self.said}")
			while self.threads:
				self.threads.pop(0).join(10)
			while self.later:
				self.later.pop(0)()

	def hear(self, command: Callable[[], None]) -> list[str]:
		self.said.clear()
		command()
		self.settle()
		return list(self.said)

	# ------------------------------------------------------------------ status

	def test_the_status_ends_with_what_the_account_has(self) -> None:
		self.assertEqual(
			self.hear(self.app.status), ["SceneTell: Nothing in progress. Balance: 1,000 credits."]
		)
		self.assertEqual(self.server.asked, ["jobs", "billing"])
		self.server.answers["billing"] = summary(6200, 5, plan(), expiring=[expiring(5, FEB_1)])
		self.assertEqual(
			self.hear(self.app.status),
			[
				"SceneTell: Nothing in progress. Balance: 6,200 credits. You have 5 revisions. "
				"5 of them expire on Monday, February 1, 2027. Plan: Pro, billed monthly. "
				"Renews on Friday, January 15, 2027."
			],
		)

	def test_the_status_says_the_jobs_first(self) -> None:
		self.server.answers["jobs"] = [
			{"job_id": "a", "state": "running", "media_state": "ready", "name": "a"}
		]
		[said] = self.hear(self.app.status)
		self.assertTrue(said.startswith("SceneTell: "))
		self.assertTrue(said.endswith(" Balance: 1,000 credits."))
		self.assertNotIn("Nothing in progress.", said)

	def test_a_status_that_scenetell_refuses_says_why_and_nothing_else(self) -> None:
		self.server.answers["billing"] = refusal(500)
		self.assertEqual(self.hear(self.app.status), [feedback.errorText(refusal(500))])

	# ------------------------------------------------------------------ coupons

	def redeem(self, code: str = "EXAMPLE-CODE") -> tuple[list[str], list[tuple[str, bool]]]:
		"""What is said while a coupon is redeemed, and what its window is told then."""
		told: list[tuple[str, bool]] = []
		said = self.hear(
			lambda: self.app.redeemCoupon(code, lambda gave, wrongCode: told.append((gave, wrongCode)))
		)
		return said, told

	def test_the_coupon_command_opens_its_window(self) -> None:
		self.assertEqual(self.hear(self.app.openCoupon), [])
		self.assertEqual(self.shown, ["coupon"])

	def test_a_redeemed_coupon_is_left_for_its_window_to_say(self) -> None:
		said, told = self.redeem()
		self.assertEqual(said, [], "the window closes first, and that would cut it off")
		self.assertEqual(told, [("Coupon redeemed: Spring. 500 credits were added to your balance.", False)])
		self.assertEqual(self.server.asked, [("redeemCoupon", "EXAMPLE-CODE")])

	def test_a_code_that_scenetell_refuses_is_said_and_is_the_code_to_put_right(self) -> None:
		for error, sentence in (
			(
				refusal(404, "coupon_unavailable", "No."),
				"That code can't be redeemed. Check it and try again; a coupon can also expire or be used up.",
			),
			(
				refusal(409, "coupon_already_redeemed", "already redeemed"),
				"This coupon has already been redeemed on this account.",
			),
		):
			with self.subTest(error=error):
				self.server.answers["redeemCoupon"] = error
				self.assertEqual(self.redeem(), ([sentence], [("", True)]))

	def test_any_other_failure_is_said_and_leaves_the_code_alone(self) -> None:
		for error, sentence in (
			(
				refusal(423, "account_locked", "This organization is locked."),
				"This organization is locked. Coupons can't be redeemed until support unlocks it.",
			),
			(refusal(429), "Too many tries. Wait a while before trying another code."),
			(refusal(400, "refused", "No."), "That coupon was refused."),
			(transport.TransportError("no route"), feedback.errorText(transport.TransportError("no route"))),
			(refusal(503), feedback.errorText(refusal(503))),
		):
			with self.subTest(error=error):
				self.server.answers["redeemCoupon"] = error
				self.assertEqual(self.redeem(), ([sentence], [("", False)]))

	def test_a_refusal_is_kept_for_the_support_info(self) -> None:
		self.server.answers["redeemCoupon"] = refusal(404, "coupon_unavailable", "No.")
		with mock.patch.object(feedback.problems, "note") as note:
			self.redeem()
		[(message, error)] = [call.args for call in note.call_args_list]
		self.assertTrue(message.startswith("Said: That code can't be redeemed."))
		self.assertIs(error, self.server.answers["redeemCoupon"])

	def test_what_a_coupon_gave_is_said_once_nvda_has_left_its_window(self) -> None:
		window = mock.Mock()
		window.GetHandle.return_value = 77
		self.foreground = mock.Mock(windowHandle=77)
		self.app.closeAndSay(window, "Coupon redeemed: Spring.")
		window.Destroy.assert_called_once_with()
		self.assertEqual(self.said, [], "NVDA is still in the window, and leaving it stops what it says")
		self.soon.pop()()
		self.assertEqual(self.said, [])
		self.foreground = mock.Mock(windowHandle=12)
		self.soon.pop()()
		self.assertEqual((self.said, self.soon), (["Coupon redeemed: Spring."], []))

	def test_what_a_coupon_gave_is_said_at_once_when_nvda_is_elsewhere(self) -> None:
		window = mock.Mock()
		window.GetHandle.return_value = 77
		for foreground in (mock.Mock(windowHandle=12), None):
			with self.subTest(foreground=foreground):
				self.said.clear()
				self.foreground = foreground
				self.app.closeAndSay(window, "Coupon redeemed: Spring.")
				self.assertEqual((self.said, self.soon), (["Coupon redeemed: Spring."], []))

	def test_what_a_coupon_gave_does_not_wait_for_long(self) -> None:
		window = mock.Mock()
		window.GetHandle.return_value = 77
		self.foreground = mock.Mock(windowHandle=77)
		clock = types.SimpleNamespace(monotonic=lambda: 100.0)
		with mock.patch.object(app, "time", clock):
			self.app.closeAndSay(window, "Coupon redeemed: Spring.")
			clock.monotonic = lambda: 100.0 + app.OPENS_WITHIN_S
			self.soon.pop()()
		self.assertEqual((self.said, self.soon), (["Coupon redeemed: Spring."], []))

	# ------------------------------------------------------------------ the referral link

	def test_the_referral_link_is_copied_and_said(self) -> None:
		self.assertEqual(self.hear(self.app.copyReferralLink), ["Link copied."])
		self.assertEqual(self.copied, ["https://app.scenetell.ai/frontend/signup/referral/abc123"])

	def test_what_the_link_has_earned_is_said_after_it(self) -> None:
		self.server.answers["referral"] = {
			"code": "abc123",
			"credits_earned": 2000,
		}
		self.assertEqual(
			self.hear(self.app.copyReferralLink),
			["Link copied. Your referrals have earned you 2,000 credits."],
		)

	def test_an_account_without_a_link_hears_the_websites_sentence(self) -> None:
		for answer in (
			{"code": None, "credits_earned": 0},
			{},
			refusal(404, "billing_disabled", "No."),
		):
			with self.subTest(answer=answer):
				self.server.answers["referral"] = answer
				self.assertEqual(
					self.hear(self.app.copyReferralLink),
					["A referral link isn't available for your account right now."],
				)
				self.assertEqual(self.copied, [])

	def test_a_link_that_cannot_be_asked_for_or_copied_says_so(self) -> None:
		self.server.answers["referral"] = refusal(500)
		self.assertEqual(self.hear(self.app.copyReferralLink), [feedback.errorText(refusal(500))])
		self.server.answers["referral"] = {"code": "abc123", "credits_earned": 2000}
		self.clipboardWorks = False
		self.assertEqual(
			self.hear(self.app.copyReferralLink), ["Couldn't copy the referral link. Try again."]
		)

	# ------------------------------------------------------------------ what's new

	def test_whats_new_shows_the_news_in_nvdas_window_and_says_nothing(self) -> None:
		self.server.answers["announcements"] = [
			{
				"announcement_id": "b",
				"published_at": FEB_1,
				"body_html": '<p><a href="/frontend/jobs">Jobs</a></p>',
			},
			{"announcement_id": "a", "published_at": JAN_15, "body_html": "<p>Older.</p>"},
		]
		self.assertEqual(self.hear(self.app.whatsNew), [])
		page = (
			f'<h2>{feedback.dateTime(FEB_1)}</h2>\n<p><a href="https://app.scenetell.ai/frontend/jobs">Jobs</a></p>\n'
			f"<h2>{feedback.dateTime(JAN_15)}</h2>\n<p>Older.</p>"
		)
		self.page.assert_called_once_with(page, "What's new", isHtml=True, closeButton=True, copyButton=True)

	def test_whats_new_with_no_posts_says_so_in_the_window(self) -> None:
		self.assertEqual(self.hear(self.app.whatsNew), [])
		self.page.assert_called_once_with(
			"<p>No announcements yet.</p>", "What's new", isHtml=True, closeButton=True, copyButton=True
		)

	def test_news_that_cannot_be_read_opens_no_window(self) -> None:
		self.server.answers["announcements"] = transport.TransportError("no route")
		self.assertEqual(
			self.hear(self.app.whatsNew), [feedback.errorText(transport.TransportError("no route"))]
		)
		self.page.assert_not_called()

	def test_nothing_asks_for_the_news_unless_the_person_does(self) -> None:
		self.hear(self.app.status)
		self.hear(self.app.copyReferralLink)
		self.assertNotIn("announcements", self.server.asked)

	# ------------------------------------------------------------------ signed out

	def test_signed_out_each_command_asks_to_sign_in_and_nothing_of_scenetell(self) -> None:
		self.server.who = ""
		with mock.patch.object(self.app, "signIn") as signIn:
			for command in (
				self.app.status,
				self.app.openCoupon,
				self.app.copyReferralLink,
				self.app.whatsNew,
			):
				with self.subTest(command=command.__name__):
					signIn.reset_mock()
					self.assertEqual(self.hear(command), [])
					signIn.assert_called_once()
		self.assertEqual((self.server.asked, self.shown, self.copied), ([], [], []))


if __name__ == "__main__":
	unittest.main()
