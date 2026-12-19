"""SceneTell's API, as the add-on uses it.

One `Client` per server. It holds the sign-in, renews the access token a minute before
it expires and once more on a 401, and writes renewed tokens back to the store.

SceneTell's answers are the source of truth. Nothing here works out a price, a limit or
what an account may do. Where SceneTell does not offer image descriptions it refuses
the request, so nothing asks beforehand.
"""

from __future__ import annotations

import contextlib
import json
import os
import threading
import time
import urllib.parse
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import replace
from typing import Any, Protocol

from . import media, oauth, picture, transport
from .describing import LONG, SHORT, ImageChat
from .oauth import SignInError, Tokens

ORGANIZATIONS_PATH = "/api/v1/organizations/"
# How long the rarely changing answers are reused, so a second submit opens at once.
CACHE_S = 600
# How many jobs are asked for in a page.
JOBS_PAGE = 200
# An image or a question is waited for no longer than this.
ANSWER_WITHIN_S = 90
# An image or a question whose connection was lost is sent again this often, until this
# long after the loss.
RESEND_EVERY_S = 2
RESEND_FOR_S = 10
# When SceneTell answers that it is still busy with this account's images, the image is sent
# again after each of these pauses, and then no more. Few tries, on purpose.
BUSY_PAUSES_S = (3, 6, 12, 24)
# A long description is asked for this often, and none comes sooner than the first check.
CHECK_EVERY_S = 0.5
FIRST_CHECK_S = 3
CHECK_WITHIN_S = 10
# The most of a conversation that the add-on gives back with an image.
RESTORED_TURNS = 49
RESTORED_CHARS = 200_000
JPEG = "image/jpeg"
# How large a copy a description of each length is made from.
MEGAPIXELS = {SHORT: picture.SMALL_MEGAPIXELS, LONG: picture.FULL_MEGAPIXELS}


# How SceneTell answers a version of the add-on that it no longer serves.
OUTDATED_STATUS = 426
OUTDATED_CODE = "client_outdated"


class SignedOut(Exception):
	"""There is no sign-in, or the server revoked it."""


class Outdated(Exception):
	"""SceneTell refused the request because this version of the add-on is too old for it.

	It is not an `HttpError`, so nothing that goes on without an answer goes on without
	this one: a price that can't be asked is no price, but a version that is refused is
	the end of the command.
	"""


class TokenStore(Protocol):
	def load(self) -> Tokens | None: ...

	def save(self, tokens: Tokens | None) -> None: ...


class CredentialStore:
	"""Tokens in Windows Credential Manager, one credential per server."""

	def __init__(self, host: str) -> None:
		from . import credstore

		self._credstore = credstore
		self._name = credstore.target(host)

	def load(self) -> Tokens | None:
		data = self._credstore.read(self._name)
		return Tokens.fromDict(data) if data else None

	def save(self, tokens: Tokens | None) -> None:
		if tokens is None:
			self._credstore.delete(self._name)
		else:
			self._credstore.write(self._name, tokens.toDict())


class Client:
	def __init__(self, baseUrl: str, store: TokenStore) -> None:
		self.baseUrl = baseUrl.rstrip("/")
		self.host = urllib.parse.urlsplit(self.baseUrl).netloc
		self._store = store
		self._lock = threading.Lock()
		self._tokens: Tokens | None = None
		self._loaded = False
		self._cache: dict[str, tuple[float, Any]] = {}
		# The id of the organization to act for, or the answer being waited for, for `organization`.
		self._organization: Future[str] | None = None
		# Each page of the job list by its path: its ETag and its body, for `jobs`. Set and read
		# whole, so threads that ask at once never pair one page's tag with another page.
		self._jobsSeen: dict[str, tuple[str, dict[str, Any]]] = {}

	# ------------------------------------------------------------------ sign-in

	def signedIn(self) -> bool:
		with self._lock:
			self._load()
			return self._tokens is not None

	def _load(self) -> None:
		if not self._loaded:
			self._tokens = self._store.load()
			self._loaded = True
			# A sign-in saved without its account asks again, and learns both.
			if self._tokens is not None and self._tokens.account and self._tokens.organization:
				self._organization = Future()
				self._organization.set_result(self._tokens.organization)

	def setTokens(self, tokens: Tokens | None) -> None:
		with self._lock:
			self._tokens = tokens
			self._loaded = True
			self._cache.clear()
			self._organization = None
			self._jobsSeen = {}
			self._store.save(tokens)

	def signOut(self) -> None:
		"""Revoke this machine's tokens on the server, then forget them here.

		The tokens are forgotten even when the server cannot be reached.
		"""
		with self._lock:
			self._load()
			tokens = self._tokens
		try:
			if tokens is not None:
				oauth.revoke(self.baseUrl, tokens.refreshToken, "refresh_token", tokens.clientId)
				oauth.revoke(self.baseUrl, tokens.accessToken, "access_token", tokens.clientId)
		finally:
			self.setTokens(None)

	def _accessToken(self, forceRefresh: bool = False) -> str:
		with self._lock:
			self._load()
			tokens = self._tokens
			if tokens is None:
				raise SignedOut()
			if forceRefresh or not tokens.fresh():
				try:
					tokens = oauth.refresh(self.baseUrl, tokens)
				except SignInError:
					self._tokens = None
					self._store.save(None)
					raise SignedOut() from None
				self._tokens = tokens
				self._store.save(tokens)
			return tokens.accessToken

	# ------------------------------------------------------------------ requests

	def call(
		self, method: str, path: str, jsonBody: Any = None, *, timeout: float = transport.TIMEOUT_S
	) -> Any:
		return self.callWithHeaders(method, path, jsonBody, timeout=timeout)[0]

	def callWithHeaders(
		self,
		method: str,
		path: str,
		jsonBody: Any = None,
		headers: dict[str, str] | None = None,
		*,
		data: bytes | None = None,
		timeout: float = transport.TIMEOUT_S,
		resend: bool = False,
	) -> tuple[Any, dict[str, str]]:
		"""`call`, sending `headers` too, and giving the response's headers, named in lower case.

		`data` is a body to send as it is, and `resend` is for `transport`. Every request names
		the organization it acts for, and this is the one place that adds it.
		"""
		url = self.baseUrl + path
		if path != ORGANIZATIONS_PATH:
			url += ("&" if "?" in path else "?") + urllib.parse.urlencode(
				{"organization": self.organization()}
			)

		def send(auth: dict[str, str]) -> tuple[Any, dict[str, str]]:
			_status, body, responseHeaders = transport.requestWithHeaders(
				method,
				url,
				headers={**(headers or {}), **auth},
				jsonBody=jsonBody,
				data=data,
				timeout=timeout,
				resend=resend,
			)
			return body, responseHeaders

		try:
			return self._withAuth(send)
		except transport.HttpError as e:
			if e.code == "organization_not_found":
				# The person is no longer in it. The next request asks which one they are in now. This
				# one is not sent again by itself, since it could spend the other one's credits.
				with self._lock:
					self._organization = None
					self._remember(organization="")
				self._cache.clear()
			raise

	def organization(self) -> str:
		"""The id of the organization to act for: the person's default, as on the website.

		It is asked for once in each sign-in, and saved with it, so NVDA's restart doesn't ask
		again. Threads that need it at once share one answer, or one failure, after which the
		next request asks again.
		"""
		with self._lock:
			self._load()
			known = self._organization
			answer = self._organization = known or Future()
		if known is None:
			try:
				body = self.call("GET", ORGANIZATIONS_PATH) or {}
				account, found = str(body.get("account_id") or ""), body.get("organizations")
				if not found:
					raise transport.HttpError(404, {"code": "organization_not_found"})
				organization = str(found[0]["id"])
				with self._lock:
					# Not if someone else has signed in meanwhile.
					if self._organization is answer:
						self._remember(account=account, organization=organization)
				answer.set_result(organization)
			except BaseException as e:
				self._organization = None
				answer.set_exception(e)
		return answer.result()

	def account(self) -> str:
		"""The id of the account that is signed in, whose image history this is.

		It is learned and saved with the organization, so it is known offline too.
		"""
		for ask in (True, False):
			with self._lock:
				self._load()
				if self._tokens is None:
					raise SignedOut()
				if self._tokens.account:
					return self._tokens.account
			if ask:
				self.organization()
		# Without an account's id there is nothing to keep a history under. It is said as image
		# descriptions not being offered.
		raise transport.HttpError(404, {"code": "images_unavailable"})

	def _remember(self, **ids: str) -> None:
		"""Save the account's or the organization's id with the sign-in, or "" to forget it. Call it with the lock held."""
		if self._tokens is not None:
			self._tokens = replace(self._tokens, **ids)
			self._store.save(self._tokens)

	def _cached(self, key: str, fetch: Callable[[], Any]) -> Any:
		hit = self._cache.get(key)
		if hit is not None and time.monotonic() - hit[0] < CACHE_S:
			return hit[1]
		value = fetch()
		self._cache[key] = (time.monotonic(), value)
		return value

	# ------------------------------------------------------------------ endpoints

	def features(self) -> dict[str, Any]:
		return self._cached("features", lambda: self.call("GET", "/api/v1/features/") or {})

	def jobDefaults(self, fresh: bool = False) -> dict[str, str]:
		"""The organization's defaults for new jobs.

		`fresh` asks SceneTell again, for the window that changes them: someone else may
		have changed them a minute ago.
		"""
		if fresh:
			self._cache.pop("defaults", None)
		body = self._cached("defaults", lambda: self.call("GET", "/api/v1/organization/job_defaults/") or {})
		return dict(body.get("params") or {})

	def canEditJobDefaults(self) -> bool:
		"""Whether the person may change the organization's defaults. Only its owners and admins may."""
		body = self._cached("defaults", lambda: self.call("GET", "/api/v1/organization/job_defaults/") or {})
		return body.get("can_edit") is not False

	def voices(self) -> list[dict[str, Any]]:
		"""The voices a job can have. Each one's `language` is all SceneTell says of it, not only its code."""
		body = self._cached("voices", lambda: self.call("GET", "/api/v1/voices/") or {})
		languages = {language["language"]: language for language in body.get("languages") or []}
		return [{**v, "language": languages.get(v.get("language"))} for v in body.get("voices") or []]

	def voiceSample(self, voiceId: str, dest: str) -> None:
		"""Save a short passage read in a voice, a WAV file, as `dest`."""
		query = urllib.parse.urlencode({"organization": self.organization()})
		url = f"{self.baseUrl}/api/v1/voices/{urllib.parse.quote(voiceId, safe='')}/sample/?{query}"
		# The answer is the file itself, so the sign-in goes with the request.
		self._withAuth(lambda headers: transport.download(url, dest, headers=headers))

	def duplicates(self, sizeBytes: int) -> list[dict[str, Any]]:
		"""The organization's unfinished jobs that may be of the same video as a file of this size, newest first."""
		body = self.call("POST", "/api/v1/ingress/duplicates/", {"size_bytes": sizeBytes}) or {}
		return list(body.get("jobs") or [])

	def maxUploadBytes(self) -> int:
		body = self._cached("limits", lambda: self.call("GET", "/api/v1/limits/") or {})
		return int(body.get("max_upload_bytes") or 0)

	def jobs(self) -> list[dict[str, Any]]:
		"""Every job, newest first, read a page at a time.

		Each page's ETag is kept and sent back, so while nothing on it has changed SceneTell
		answers 304, with no body, and the page is the one from before. The watcher asks every
		minute while a job is in progress.
		"""
		seen = self._jobsSeen
		pages: dict[str, tuple[str, dict[str, Any]]] = {}
		query: dict[str, Any] = {"limit": JOBS_PAGE}
		while True:
			path = "/api/v1/jobs/?" + urllib.parse.urlencode(query)
			etag, body = seen.get(path, ("", {}))
			try:
				answer, headers = self.callWithHeaders(
					"GET", path, headers={"If-None-Match": etag} if etag else None
				)
				etag, body = headers.get("etag", ""), answer or {}
			except transport.HttpError as e:
				if e.status != 304 or not etag:
					raise
			pages[path] = (etag, body)
			if not body.get("next"):
				self._jobsSeen = pages
				return [dict(job) for _etag, page in pages.values() for job in page.get("jobs") or []]
			query["cursor"] = body["next"]

	def job(self, jobId: str) -> dict[str, Any]:
		return self.call("GET", f"/api/v1/jobs/{jobId}/") or {}

	def quoteUpload(self, durationS: float) -> dict[str, Any]:
		return self.call("POST", "/api/v1/quote/", {"media_duration_s": durationS}) or {}

	def createIngress(self, filename: str, contentType: str, size: int) -> dict[str, Any]:
		body = {"filename": filename, "content_type": contentType, "size_bytes": size}
		return self.call("POST", "/api/v1/ingress/", body) or {}

	def processIngress(self, ingressId: str, body: dict[str, Any]) -> None:
		self.call("POST", f"/api/v1/ingress/{ingressId}/process/", body)

	def _authHeaders(self, forceRefresh: bool = False) -> dict[str, str]:
		return {"Authorization": f"Bearer {self._accessToken(forceRefresh=forceRefresh)}"}

	def _withAuth(self, send: Callable[[dict[str, str]], Any]) -> Any:
		"""Call `send` with the auth headers, once more after a 401 with a renewed token."""
		for attempt in (0, 1):
			try:
				return send(self._authHeaders(forceRefresh=attempt == 1))
			except transport.HttpError as e:
				if e.status == OUTDATED_STATUS or e.code == OUTDATED_CODE:
					raise Outdated() from None
				if e.status == 401 and attempt == 0:
					continue
				if e.status == 401:
					self.setTokens(None)
					raise SignedOut() from None
				raise
		raise AssertionError("unreachable")

	def balance(self) -> int | None:
		"""The credits left for describing videos, as the web app shows them."""
		body = self.call("GET", "/api/v1/billing/balances/") or {}
		value = (body.get("balances") or {}).get("describe_video")
		return int(value) if isinstance(value, (int, float)) else None

	def billing(self) -> dict[str, Any]:
		"""The organization's billing summary, as SceneTell sends it.

		It has the balances of credits and of revisions, the revisions that expire and when,
		the plan if there is one, and whether the organization is locked. The jobs' side
		reads there too which runs wait for credits, and how many credits they lack.
		"""
		return self.call("GET", "/api/v1/billing/") or {}

	def redeemCoupon(self, code: str) -> dict[str, Any]:
		"""Redeem a coupon for the organization, and give what it gave: credits, revisions or both.

		It is never sent again by itself: a second try of a coupon that the first redeemed
		would be told that it was redeemed before.
		"""
		return self.call("POST", "/api/v1/coupons/redeem/", {"code": code}) or {}

	def referral(self) -> dict[str, Any]:
		"""The organization's referral code and what it has earned. An account that gets no link has no code."""
		return self.call("GET", "/api/v1/referral/") or {}

	def referralUrl(self, code: str) -> str:
		"""The link a referral code makes, on the server the add-on is signed in to."""
		return self.webUrl(f"signup/referral/{code}")

	def announcements(self) -> list[dict[str, Any]]:
		"""SceneTell's news, newest first. A post has no title, and its body comes as HTML."""
		body = self.call("GET", "/api/v1/announcements/") or {}
		return [dict(post) for post in body.get("announcements") or []]

	def quoteJob(self, jobId: str, choices: dict[str, Any]) -> dict[str, Any]:
		return self.call("POST", f"/api/v1/jobs/{jobId}/quote/", choices) or {}

	def dispatchJob(
		self, jobId: str, choices: dict[str, Any], expectedCost: int, expectedCreditType: str = ""
	) -> dict[str, Any]:
		"""Start a run at the price that was shown: the amount, and the kind of credit it is in.

		Both come from the quote and go back as they came. If either has changed since,
		SceneTell refuses and charges nothing.
		"""
		body = dict(choices, expected_cost_credits=expectedCost)
		if expectedCreditType:
			body["expected_credit_type"] = expectedCreditType
		return self.call("POST", f"/api/v1/jobs/{jobId}/dispatch/", body) or {}

	def cancelWaiting(self, jobId: str) -> dict[str, Any]:
		return self.call("POST", f"/api/v1/jobs/{jobId}/cancel_waiting/") or {}

	def saveJobDefaults(self, params: dict[str, str | None]) -> dict[str, str]:
		"""Change the organization's defaults for new jobs, and give them all as they are then.

		Only the settings named change. None clears one, so that it follows SceneTell's own
		default from then on. SceneTell refuses a change from someone who may not make it,
		and a setting that takes a plan the organization doesn't have.
		"""
		body = self.call("PATCH", "/api/v1/organization/job_defaults/", {"params": params}) or {}
		self._cache.pop("defaults", None)
		return dict(body.get("params") or {})

	def downloadFile(self, file: dict[str, Any], name: str, folder: str) -> str:
		"""Save one of `media.jobFiles` in `folder`, and return its path.

		`name` is the file's name without its extension.
		"""
		kind = file["kind"]
		if kind == media.ENHANCED_TRANSCRIPT:
			path = f"/api/v1/runs/{file['run_id']}/enhanced_transcript/"
			query = urllib.parse.urlencode({"name": name})
		elif kind == media.SCRIPT_UNTIMED:
			path = f"/api/v1/outputs/{file['output_id']}/file/"
			query = urllib.parse.urlencode({"timestamps": "false", "name": name})
		else:
			link = self.outputDownload(str(file["output_id"]), name)
			dest = media.uniquePath(folder, str(link.get("filename") or name))
			transport.download(str(link["url"]), dest)
			return dest
		# The answer to these two is the file itself, so the sign-in goes with the request.
		dest = media.uniquePath(folder, name + ".txt")
		url = f"{self.baseUrl}{path}?{query}"
		self._withAuth(lambda headers: transport.download(url, dest, headers=headers))
		return dest

	def scriptText(self, outputId: str) -> str:
		"""A description script's text, with its timestamps."""
		link = self.outputDownload(outputId)
		return transport.fetchText(str(link["url"]))

	def outputDownload(self, outputId: str, name: str = "") -> dict[str, Any]:
		"""A download link and a filename for one output. `name` is the file's name."""
		query = "?" + urllib.parse.urlencode({"name": name}) if name else ""
		return self.call("GET", f"/api/v1/outputs/{outputId}/download/{query}") or {}

	# ------------------------------------------------------------------ a revision's report

	def revisionReport(self, outputId: str) -> dict[str, Any]:
		"""What a revision was asked for, and what it did about each item: the run's ``revision_report`` output.

		It is read as the script is, through the output's download link.
		"""
		link = self.outputDownload(outputId)
		report = json.loads(transport.fetchText(str(link["url"])))
		if not isinstance(report, dict):
			raise ValueError("the revision report is not an object")
		return report

	def getReady(self) -> None:
		"""Open a connection, and renew the sign-in if it is ending, for a request that will come soon.

		It blocks, so it gets a thread of its own. A failure is left to that request to tell.
		"""
		with contextlib.suppress(Exception):
			self._accessToken()
			transport.openAhead(self.baseUrl)

	def describeImage(self, chat: ImageChat, data: bytes) -> dict[str, Any]:
		"""Describe one image. `data` is its bytes. The answer has the description, and a title of a few words.

		A copy of the image goes up, with the choices it is to be described with. The language
		is NVDA's, so the description comes in the language the user hears. The SHA-256 of the
		image's own file goes too, so that the image itself can be given back later
		(`restoreImage`).

		A long description takes a while. So its request is answered at once, and quick checks
		ask whether the description is in (`_whenDescribed`). No connection is held meanwhile.
		An image that Windows couldn't read is waited for instead, because only then can
		SceneTell say what is wrong with it.

		``again`` is a token of the person's own request for a new description of an image
		that had one. Sent twice with the same token, as after a lost connection, the image is
		still described and paid for once.
		"""
		copy = self._copy(chat, data)
		query = self._choices(chat) | {"source": chat.sha256}
		if chat.length == LONG and copy:
			query["wait"] = "off"
		path = f"/api/v1/images/describe/?{urllib.parse.urlencode(query)}"
		pauses = iter(BUSY_PAUSES_S)
		while True:
			try:
				answer = self._postImage(path, JPEG if copy else chat.contentType, copy or data)
				break
			except transport.HttpError as e:
				pause = next(pauses, None) if e.code == "image_in_progress" else None
				if pause is None:
					raise
				time.sleep(pause)
		return self._whenDescribed(str(answer["image_id"])) if answer.get("pending") else answer

	@staticmethod
	def _copy(chat: ImageChat, data: bytes) -> bytes | None:
		"""The JPEG to send of an image for its description, or None if Windows can't make it."""
		if chat.length == LONG and not chat.path and chat.contentType == JPEG:
			return data  # A picture of the screen is a large copy already.
		try:
			return picture.jpeg(data, MEGAPIXELS[chat.length])
		except picture.NoCopy:
			return None

	def _whenDescribed(self, imageId: str) -> dict[str, Any]:
		"""SceneTell's answer about an image it is describing, once the description is in."""
		path = f"/api/v1/images/{urllib.parse.quote(imageId, safe='')}/"
		giveUp = time.monotonic() + ANSWER_WITHIN_S
		pause = FIRST_CHECK_S
		lostAt: float | None = None
		while True:
			time.sleep(pause)
			pause = CHECK_EVERY_S
			now = time.monotonic()
			try:
				answer = self.call("GET", path, timeout=CHECK_WITHIN_S) or {}
			except transport.TransportError as e:
				# A check costs nothing, so a connection that drops for a moment is only asked again.
				lostAt = lostAt or now
				if e.certificate or now - lostAt >= RESEND_FOR_S:
					raise
				continue
			lostAt = None
			if not answer.get("pending"):
				return answer
			if now >= giveUp:
				raise transport.TransportError("the description never came")

	@staticmethod
	def _choices(chat: ImageChat) -> dict[str, str]:
		"""The query with the choices an image is described with."""
		choices = {"adult": "on" if chat.adult else "off", "length": chat.length}
		if chat.language:
			choices["lang"] = chat.language
		if chat.again:
			choices["again"] = chat.again
		return choices

	def askAboutImage(self, imageId: str, question: str, *, language: str = "") -> dict[str, Any]:
		"""Ask about an image SceneTell described. Only the question is sent.

		SceneTell has the image and its conversation for a while after describing it. Once it
		has let the image go, it answers ``image_expired``, and the image can be given back
		(`restoreImage`).
		"""
		query = "?" + urllib.parse.urlencode({"lang": language}) if language else ""
		path = f"/api/v1/images/{urllib.parse.quote(imageId, safe='')}/ask/{query}"
		body = {"question": question}
		return self._untilAnswered(
			lambda timeout: self.callWithHeaders("POST", path, body, timeout=timeout, resend=True)[0] or {}
		)

	def restoreImage(self, chat: ImageChat, data: bytes) -> None:
		"""Give SceneTell back an image it described and has let go since, with its conversation.

		It is free, and questions can then be asked again. The image's bytes go up with the
		choices it was described with. Of a long conversation, only the newest part is sent.
		SceneTell refuses an image that it never described for this organization.
		"""
		room = RESTORED_CHARS - len(chat.title) - len(chat.description)
		turns: list[tuple[str, str]] = []
		for turn in reversed(chat.turns[-RESTORED_TURNS:]):
			room -= sum(map(len, turn))
			if room < 0:
				break
			turns.insert(0, turn)
		conversation = {"title": chat.title, "description": chat.description, "turns": turns}
		boundary = os.urandom(16).hex()
		body = b"".join(
			(
				f'--{boundary}\r\nContent-Disposition: form-data; name="conversation"\r\n\r\n'.encode(),
				json.dumps(conversation).encode(),
				f'\r\n--{boundary}\r\nContent-Disposition: form-data; name="image"; filename="image"\r\n'.encode(),
				f"Content-Type: {chat.contentType}\r\n\r\n".encode(),
				data,
				f"\r\n--{boundary}--\r\n".encode(),
			)
		)
		query = urllib.parse.urlencode(self._choices(chat))
		path = f"/api/v1/images/{urllib.parse.quote(chat.imageId, safe='')}/restore/?{query}"
		self._postImage(path, f"multipart/form-data; boundary={boundary}", body)

	def _untilAnswered(self, send: Callable[[float], dict[str, Any]]) -> dict[str, Any]:
		"""Send an image, a question or a conversation, and again if the connection is lost on the way.

		Sending it again is safe: it is answered, and paid for, once. So the user still
		hears the answer. `send` takes how long it may wait.

		A connection that never opened is not tried again, so someone who is offline hears
		so at once.
		"""
		giveUp = time.monotonic() + ANSWER_WITHIN_S
		resendUntil: float | None = None
		while True:
			try:
				return send(max(1, giveUp - time.monotonic()))
			except transport.TransportError as e:
				now = time.monotonic()
				if resendUntil is None:
					if not e.lost:
						raise
					resendUntil = min(now + RESEND_FOR_S, giveUp)
				if e.certificate or now + RESEND_EVERY_S >= resendUntil:
					raise
				time.sleep(RESEND_EVERY_S)

	def _postImage(self, path: str, contentType: str, body: bytes) -> dict[str, Any]:
		"""POST an image. SceneTell may get it twice (`_untilAnswered`)."""

		def send(timeout: float) -> dict[str, Any]:
			headers = {"Content-Type": contentType}
			answer, _headers = self.callWithHeaders(
				"POST", path, headers=headers, data=body, timeout=timeout, resend=True
			)
			return answer or {}

		return self._untilAnswered(send)

	def webUrl(self, path: str = "") -> str:
		"""A page of the web app, such as ``job/<id>``."""
		return f"{self.baseUrl}/frontend/{path}"
