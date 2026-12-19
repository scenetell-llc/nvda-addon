"""Signing in: OAuth's device flow, token refresh and revocation.

The add-on is a public client that holds no secret. It never sees a password: the user
approves a short code in their browser, behind SceneTell's full sign-in, second factor
included.

The add-on signs in under a name of its own, so the approval page names it. Tokens
remember the name they were issued to, because a refresh or a revoke must give it.

A sign-in is renewed a minute before its access token runs out. A renewal may answer
without a new refresh token, and then the one in hand is kept. When SceneTell refuses
the refresh token, the sign-in is over, and the person signs in again.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, replace

from . import transport

CLIENT_ID = "scenetell-nvda"
DEVICE_CODE_PATH = "/identity/o/api/device/code"
TOKEN_PATH = "/identity/o/api/token"
REVOKE_PATH = "/identity/o/api/revoke"
DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"

# Renew this long before the stated expiry, so a request sent just before the deadline
# does not arrive just after it.
EXPIRY_MARGIN_S = 60
# RFC 8628 section 3.5: on `slow_down` add five seconds to the interval.
SLOW_DOWN_STEP_S = 5
POLL_MAX_FAILS = 5


class SignInError(Exception):
	"""Signing in failed. `reason` is one of the constants below."""

	EXPIRED = "expired"
	DENIED = "denied"
	REVOKED = "revoked"
	CANCELLED = "cancelled"
	FAILED = "failed"

	def __init__(self, reason: str, message: str = "") -> None:
		self.reason = reason
		super().__init__(message or reason)


@dataclass
class Tokens:
	accessToken: str
	refreshToken: str
	expiresAt: float
	clientId: str = CLIENT_ID
	# The ids of the account, and of the organization to act for, once they are known. See `client.Client`.
	account: str = ""
	organization: str = ""

	def fresh(self, now: float | None = None) -> bool:
		return (now or time.time()) < self.expiresAt - EXPIRY_MARGIN_S

	def toDict(self) -> dict[str, object]:
		return {
			"access": self.accessToken,
			"refresh": self.refreshToken,
			"expires": self.expiresAt,
			"client": self.clientId,
			"account": self.account,
			"organization": self.organization,
		}

	@classmethod
	def fromDict(cls, data: dict[str, object]) -> Tokens | None:
		try:
			return cls(
				str(data["access"]),
				str(data["refresh"]),
				float(data["expires"]),  # type: ignore[arg-type]
				str(data.get("client") or CLIENT_ID),
				str(data.get("account") or ""),
				str(data.get("organization") or ""),
			)
		except (KeyError, TypeError, ValueError):
			return None


@dataclass
class DeviceCode:
	deviceCode: str
	userCode: str
	verificationUri: str
	verificationUriComplete: str
	expiresAt: float
	interval: float
	clientId: str = CLIENT_ID


def _post(baseUrl: str, path: str, form: dict[str, str]) -> dict[str, object]:
	_status, body = transport.request("POST", baseUrl.rstrip("/") + path, form=form)
	return body if isinstance(body, dict) else {}


def _tokens(body: dict[str, object], clientId: str, previousRefresh: str = "") -> Tokens:
	return Tokens(
		accessToken=str(body["access_token"]),
		refreshToken=str(body.get("refresh_token") or previousRefresh),
		expiresAt=time.time() + float(body.get("expires_in", 3600)),  # type: ignore[arg-type]
		clientId=clientId,
	)


def startDeviceFlow(baseUrl: str) -> DeviceCode:
	body = _post(baseUrl, DEVICE_CODE_PATH, {"client_id": CLIENT_ID})
	uri = str(body["verification_uri"])
	return DeviceCode(
		deviceCode=str(body["device_code"]),
		userCode=str(body["user_code"]),
		verificationUri=uri,
		verificationUriComplete=str(body.get("verification_uri_complete") or uri),
		expiresAt=time.time() + float(body["expires_in"]),  # type: ignore[arg-type]
		interval=float(body.get("interval", 5)),  # type: ignore[arg-type]
		clientId=CLIENT_ID,
	)


def pollDeviceFlow(baseUrl: str, code: DeviceCode, cancel: threading.Event) -> Tokens:
	"""Wait for the user to approve or deny the code. `cancel` stops the wait."""
	interval = code.interval
	fails = 0
	form = {"grant_type": DEVICE_GRANT, "device_code": code.deviceCode, "client_id": code.clientId}
	while True:
		if cancel.wait(interval):
			raise SignInError(SignInError.CANCELLED)
		if time.time() > code.expiresAt:
			raise SignInError(SignInError.EXPIRED)
		try:
			return _tokens(_post(baseUrl, TOKEN_PATH, form), code.clientId)
		except transport.TransportError:
			fails += 1
			if fails >= POLL_MAX_FAILS:
				raise
		except transport.HttpError as e:
			fails = 0
			if e.code == "authorization_pending":
				continue
			if e.code == "slow_down":
				interval += SLOW_DOWN_STEP_S
				continue
			if e.code == "access_denied":
				raise SignInError(SignInError.DENIED) from None
			if e.code in ("expired_token", "invalid_grant"):
				raise SignInError(SignInError.EXPIRED) from None
			raise


def refresh(baseUrl: str, tokens: Tokens) -> Tokens:
	"""Trade the refresh token for a new access token, from the client that issued it.

	A refused refresh token raises `SignInError` with reason REVOKED.
	"""
	form = {"grant_type": "refresh_token", "refresh_token": tokens.refreshToken, "client_id": tokens.clientId}
	try:
		renewed = _tokens(
			_post(baseUrl, TOKEN_PATH, form), tokens.clientId, previousRefresh=tokens.refreshToken
		)
		return replace(renewed, account=tokens.account, organization=tokens.organization)
	except transport.HttpError as e:
		if e.code in ("invalid_grant", "invalid_token"):
			raise SignInError(SignInError.REVOKED) from None
		raise


def revoke(baseUrl: str, token: str, hint: str, clientId: str = CLIENT_ID) -> None:
	"""Revoke one token. An unknown or already revoked token succeeds (RFC 7009)."""
	_post(baseUrl, REVOKE_PATH, {"token": token, "token_type_hint": hint, "client_id": clientId})
