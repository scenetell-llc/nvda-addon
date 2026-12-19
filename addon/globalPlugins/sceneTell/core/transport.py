"""HTTP for the add-on: JSON requests, and file transfers that never hog NVDA.

Standard library only, because NVDA bundles no HTTP library. Every function here
blocks, so it runs on a background thread, never on NVDA's main thread.

Big transfers move CHUNK bytes per Python step. http.client's default is 8 KiB, which
at broadband speed is thousands of loop turns a second, each taking the interpreter
lock from NVDA's main thread. A mebibyte makes it a few dozen.

This package imports nothing from NVDA, so the tests run it under plain Python.
"""

from __future__ import annotations

import base64
import contextlib
import gzip
import http.client
import json
import os
import socket
import ssl
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
import zlib
from collections.abc import Callable, Iterator, Mapping
from concurrent.futures import Future
from typing import Any

TIMEOUT_S = 30
# How long a connection may take to open, at each address the server has.
CONNECT_TIMEOUT_S = 5
# An open connection that nothing uses waits this long for the next request, and is closed.
IDLE_S = 10
# A connection that has been quiet this long is asked for a sign of life, this often and
# this many times, and is lost if none comes.
QUIET_S = 4
SIGN_OF_LIFE_EVERY_S = 1
SIGNS_OF_LIFE = 5
# Bytes sent on a connection that go unacknowledged for this long mean it is lost.
UNACKNOWLEDGED_S = 10
# Windows' TCP_MAXRT, which Python does not name.
_TCP_MAXRT = 5
# A transfer waits this long for the next block before it gives up.
TRANSFER_TIMEOUT_S = 120
CHUNK = 1 << 20

Progress = Callable[[int, int], None]

# Sent on every request. It names the add-on and its version, which SceneTell goes by, so
# never fall back to Python's own agent.
USER_AGENT = "SceneTell-NVDA"


def setUserAgent(agent: str) -> None:
	global USER_AGENT
	USER_AGENT = agent


class TransportError(Exception):
	"""The server could not be reached, or the connection broke.

	`certificate` is set when the server's TLS certificate could not be checked, which
	on a work network usually means a proxy that inspects HTTPS. `lost` is set when the
	connection had opened, so the server may have had the request.
	"""

	def __init__(self, message: str, certificate: bool = False, lost: bool = False) -> None:
		super().__init__(message)
		self.certificate = certificate
		self.lost = lost


def _transportError(e: BaseException, lost: bool = False) -> TransportError:
	reason = e.reason if isinstance(e, urllib.error.URLError) else e
	return TransportError(
		str(reason), certificate=isinstance(reason, ssl.SSLCertVerificationError), lost=lost
	)


class Cancelled(Exception):
	"""The user cancelled the transfer."""


class DiskError(Exception):
	"""A download could not be written where it was to be saved: the disk is full, or Windows refuses the path.

	`error` is what Windows said, and `path` the file. It is not a `TransportError`:
	SceneTell was reached, and trying again will not help.
	"""

	def __init__(self, error: OSError, path: str) -> None:
		super().__init__(f"{path}: {error}")
		self.error = error
		self.path = path


@contextlib.contextmanager
def _onDisk(path: str) -> Iterator[None]:
	"""What runs inside writes `path`. A failure of that is the disk's, not the connection's."""
	try:
		yield
	except OSError as e:
		raise DiskError(e, path) from None


class HttpError(Exception):
	"""The server answered with an error status.

	`body` is the parsed JSON body when there was one. SceneTell's API errors carry a
	`code`, such as ``account_locked``, and a `detail`.
	"""

	def __init__(self, status: int, body: Any, text: str = "") -> None:
		self.status = status
		self.body = body if isinstance(body, dict) else None
		self.text = text
		super().__init__(f"HTTP {status}: {self.code or text[:200]}")

	@property
	def code(self) -> str:
		if self.body is None:
			return ""
		return str(self.body.get("code") or self.body.get("error") or "")

	@property
	def detail(self) -> str:
		if self.body is None:
			return ""
		return str(self.body.get("detail") or self.body.get("error_description") or "")


_contextLock = threading.Lock()
_context: ssl.SSLContext | None = None


def sslContext() -> ssl.SSLContext:
	"""One TLS context for the process, built on first use from the Windows store."""
	global _context
	with _contextLock:
		if _context is None:
			_context = ssl.create_default_context()
		return _context


def _watch(sock: socket.socket) -> None:
	"""Have Windows notice, in about ten seconds, that the other end can't be reached.

	Wi-Fi can drop without closing a connection. Nothing says so to a program waiting for
	an answer, which then waits out its whole timeout. The machine at the other end
	answers a sign of life by itself, so a server that is only slow is never given up.
	"""
	options = [
		(socket.TCP_KEEPIDLE, QUIET_S),
		(socket.TCP_KEEPINTVL, SIGN_OF_LIFE_EVERY_S),
		(socket.TCP_KEEPCNT, SIGNS_OF_LIFE),
	]
	if sys.platform == "win32":
		options.append((_TCP_MAXRT, UNACKNOWLEDGED_S))
	try:
		sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
		for option, value in options:
			sock.setsockopt(socket.IPPROTO_TCP, option, value)
	except OSError:
		pass  # The timeout still ends the wait.


def _ready(conn: http.client.HTTPConnection, timeout: float) -> None:
	"""Open a connection that isn't open yet, quickly or not at all, and watch it.

	From then on the server may be silent for `timeout`.
	"""
	if conn.sock is None:
		conn.timeout = min(timeout, CONNECT_TIMEOUT_S)
		try:
			conn.connect()
		except BaseException:
			conn.close()
			raise
	conn.sock.settimeout(timeout)
	_watch(conn.sock)


_Spare = Future[http.client.HTTPConnection]
_sparesLock = threading.Lock()
# Connections for requests still to come, open or opening: the server each leads to, and the
# timer that closes it. A request takes one out of here, so no two ever share one.
_spares: dict[_Spare, tuple[str, threading.Timer]] = {}


def _server(url: str) -> str:
	parts = urllib.parse.urlsplit(url)
	return f"{parts.scheme}://{parts.netloc}"


def _newSpare(server: str) -> _Spare:
	"""A place for a connection, which is closed in `IDLE_S` unless a request takes it."""
	spare = _Spare()
	timer = threading.Timer(IDLE_S, _drop, (spare,))
	timer.daemon = True
	with _sparesLock:
		_spares[spare] = server, timer
	timer.start()
	return spare


def _drop(spare: _Spare) -> None:
	"""Close a connection that no request has taken, or as soon as it opens if it is opening."""

	def close(opened: _Spare) -> None:
		if opened.exception() is None:
			opened.result().close()

	with _sparesLock:
		found = _spares.pop(spare, None)
	if found is not None:
		found[1].cancel()
		spare.add_done_callback(close)


def _takeSpare(server: str) -> http.client.HTTPConnection | None:
	"""A connection that is open and that nothing uses, or None.

	Waits for one that is opening, and raises its error if it can't be opened.
	"""
	while True:
		with _sparesLock:
			spare = next((one for one, (to, _timer) in _spares.items() if to == server), None)
			if spare is None:
				return None
			_spares.pop(spare)[1].cancel()
		conn = spare.result()
		# All that can have come on it is word that the server closed it.
		conn.sock.settimeout(0)
		try:
			conn.sock.recv(1)
		except (BlockingIOError, ssl.SSLWantReadError):
			return conn
		except OSError:
			pass
		conn.close()


def openAhead(url: str) -> None:
	"""Open a connection to `url`'s server for a request that will come soon, if none is ready.

	It blocks until that is open, so it gets a thread of its own. A request that comes sooner
	waits for it. Only such a request hears of a failure.
	"""
	server = _server(url)
	with _sparesLock:
		if any(to == server for to, _timer in _spares.values()):
			return
	spare = _newSpare(server)
	try:
		conn, _target = _connection(url)
		_ready(conn, CONNECT_TIMEOUT_S)
	except Exception as e:
		spare.set_exception(e)
		_drop(spare)
	else:
		spare.set_result(conn)


def closeConnections() -> None:
	"""Close every connection that no request is using, when the add-on stops."""
	with _sparesLock:
		spares = list(_spares)
	for spare in spares:
		_drop(spare)


def _decoded(raw: bytes, encoding: str | None) -> bytes:
	"""A body as sent, unzipped if the server gzipped it. A broken one reads as empty."""
	if raw and (encoding or "").strip().lower() == "gzip":
		try:
			return gzip.decompress(raw)
		except (OSError, EOFError, zlib.error):
			return b""
	return raw


def _parse(raw: bytes) -> Any:
	if not raw:
		return None
	try:
		return json.loads(raw.decode("utf-8"))
	except (UnicodeDecodeError, ValueError):
		return None


def request(
	method: str,
	url: str,
	*,
	headers: Mapping[str, str] | None = None,
	jsonBody: Any = None,
	form: Mapping[str, str] | None = None,
	data: bytes | None = None,
	timeout: float = TIMEOUT_S,
) -> tuple[int, Any]:
	"""Send one request and return its status and parsed JSON body.

	An error status raises `HttpError`, and a network failure `TransportError`.
	"""
	status, body, _headers = requestWithHeaders(
		method, url, headers=headers, jsonBody=jsonBody, form=form, data=data, timeout=timeout
	)
	return status, body


def requestWithHeaders(
	method: str,
	url: str,
	*,
	headers: Mapping[str, str] | None = None,
	jsonBody: Any = None,
	form: Mapping[str, str] | None = None,
	data: bytes | None = None,
	timeout: float = TIMEOUT_S,
	resend: bool = False,
) -> tuple[int, Any, dict[str, str]]:
	"""`request`, with the response's headers too, their names in lower case.

	Any status but 2xx raises `HttpError`, 304 Not Modified and redirects included, so the
	sign-in goes to no other server. It asks for gzip, which makes an answer about a tenth
	of the size.

	`timeout` is how long the server may be silent. A connection that is lost meanwhile
	ends the wait much sooner (`_watch`).

	`resend` says that the request may reach the server twice, as a GET always may. Only
	then does it use a connection that is open already, because the server may close that
	just as the request goes out, and then it is sent again on another.
	"""
	allHeaders = {"Accept": "application/json", "Accept-Encoding": "gzip", "User-Agent": USER_AGENT}
	allHeaders.update(headers or {})
	body = data
	if jsonBody is not None:
		body = json.dumps(jsonBody).encode("utf-8")
		allHeaders["Content-Type"] = "application/json"
	elif form is not None:
		body = urllib.parse.urlencode(form).encode("ascii")
		allHeaders["Content-Type"] = "application/x-www-form-urlencoded"
	server = _server(url)
	opened = False
	try:
		new, target = _connection(url)
		while True:
			spare = _takeSpare(server) if resend or method == "GET" else None
			conn = spare or new
			_ready(conn, timeout)
			opened = True
			try:
				conn.request(method, target, body, allHeaders)
				resp = conn.getresponse()
				raw = resp.read()
				break
			except (OSError, http.client.HTTPException) as e:
				conn.close()
				# A server that was silent for the whole timeout is only slow.
				if spare is None or (isinstance(e, TimeoutError) and e.errno is None):
					raise
	except (OSError, http.client.HTTPException) as e:
		raise _transportError(e, lost=opened) from None
	if conn.sock is not None:  # Otherwise the server asked for it to be closed.
		_newSpare(server).set_result(conn)
	responseHeaders = {name.lower(): value for name, value in resp.headers.items()}
	raw = _decoded(raw, responseHeaders.get("content-encoding"))
	if not 200 <= resp.status < 300:
		raise HttpError(resp.status, _parse(raw), raw.decode("utf-8", "replace"))
	return resp.status, _parse(raw), responseHeaders


def _connection(url: str) -> tuple[http.client.HTTPConnection, str]:
	"""A connection for `url` and the request target, through the system proxy if any."""
	parts = urllib.parse.urlsplit(url)
	secure = parts.scheme == "https"
	host = parts.hostname or ""
	port = parts.port or (443 if secure else 80)
	target = parts.path or "/"
	if parts.query:
		target += "?" + parts.query
	if not host:
		raise http.client.InvalidURL(f"not a web address: {url}")
	proxy = urllib.request.getproxies().get(parts.scheme)
	if proxy and urllib.request.proxy_bypass(host):
		proxy = None
	connectHost, connectPort = host, port
	tunnelHeaders: dict[str, str] = {}
	if proxy:
		proxyParts = urllib.parse.urlsplit(proxy if "://" in proxy else "http://" + proxy)
		connectHost = proxyParts.hostname or host
		connectPort = proxyParts.port or 8080
		if proxyParts.username:
			login = urllib.parse.unquote(f"{proxyParts.username}:{proxyParts.password or ''}")
			tunnelHeaders["Proxy-Authorization"] = "Basic " + base64.b64encode(login.encode()).decode()
	conn: http.client.HTTPConnection
	if secure:
		conn = http.client.HTTPSConnection(
			connectHost,
			connectPort,
			timeout=TRANSFER_TIMEOUT_S,
			context=sslContext(),
			blocksize=CHUNK,
		)
	else:
		conn = http.client.HTTPConnection(
			connectHost, connectPort, timeout=TRANSFER_TIMEOUT_S, blocksize=CHUNK
		)
	if proxy:
		conn.set_tunnel(host, port, tunnelHeaders)
	return conn, target


def putFile(
	url: str,
	path: str,
	headers: Mapping[str, str],
	*,
	onProgress: Progress | None = None,
	cancel: threading.Event | None = None,
) -> None:
	"""PUT a file's bytes to the upload link SceneTell gave, sending `headers` exactly as given.

	The link takes those headers and no others, so nothing is added but the length
	itself when it was not named.
	"""
	size = os.path.getsize(path)
	sendHeaders = {"User-Agent": USER_AGENT, **headers}
	if not any(k.lower() == "content-length" for k in sendHeaders):
		sendHeaders["Content-Length"] = str(size)
	conn, target = _connection(url)
	try:
		conn.putrequest("PUT", target, skip_accept_encoding=True)
		for key, value in sendHeaders.items():
			conn.putheader(key, value)
		conn.endheaders()
		sent = 0
		with open(path, "rb") as f:
			while True:
				if cancel is not None and cancel.is_set():
					raise Cancelled()
				chunk = f.read(CHUNK)
				if not chunk:
					break
				conn.send(chunk)
				sent += len(chunk)
				if onProgress is not None:
					onProgress(sent, size)
		resp = conn.getresponse()
		raw = resp.read()
		if resp.status >= 300:
			raise HttpError(resp.status, _parse(raw), raw.decode("utf-8", "replace"))
	except (OSError, http.client.HTTPException) as e:
		raise _transportError(e) from None
	finally:
		conn.close()


def fetchText(url: str, *, headers: Mapping[str, str] | None = None, maxBytes: int = 4 * 1024 * 1024) -> str:
	"""Read a small text file into memory, such as a description script."""
	allHeaders = {"User-Agent": USER_AGENT}
	allHeaders.update(headers or {})
	req = urllib.request.Request(url, headers=allHeaders, method="GET")
	try:
		with urllib.request.urlopen(req, timeout=TIMEOUT_S, context=sslContext()) as resp:
			return resp.read(maxBytes).decode("utf-8", "replace")
	except urllib.error.HTTPError as e:
		raw = e.read() if e.fp is not None else b""
		raise HttpError(e.code, _parse(raw), raw.decode("utf-8", "replace")) from None
	except (urllib.error.URLError, OSError, http.client.HTTPException) as e:
		raise _transportError(e) from None


def download(
	url: str,
	dest: str,
	*,
	headers: Mapping[str, str] | None = None,
	onProgress: Progress | None = None,
	cancel: threading.Event | None = None,
) -> None:
	"""Save what `url` serves to `dest`, through a `.part` file renamed at the end.

	A cancelled, failed or cut-off download leaves no file behind under `dest`'s name. Pass
	`headers` only to a URL that answers itself: a redirect would carry them along.

	A file that can't be written raises `DiskError`, so that a full disk is not taken for
	a lost connection.
	"""
	part = dest + ".part"
	allHeaders = {"User-Agent": USER_AGENT}
	allHeaders.update(headers or {})
	req = urllib.request.Request(url, headers=allHeaders, method="GET")
	try:
		with urllib.request.urlopen(req, timeout=TRANSFER_TIMEOUT_S, context=sslContext()) as resp:
			total = int(resp.headers.get("Content-Length") or 0)
			got = 0
			with _onDisk(dest):
				out = open(part, "wb")
			try:
				while True:
					if cancel is not None and cancel.is_set():
						raise Cancelled()
					chunk = resp.read(CHUNK)
					if not chunk:
						break
					with _onDisk(dest):
						out.write(chunk)
					got += len(chunk)
					if onProgress is not None:
						onProgress(got, total)
				# What is still in memory is written now, and a full disk shows here too.
				with _onDisk(dest):
					out.flush()
			finally:
				with contextlib.suppress(OSError):
					out.close()
		# urllib ends quietly when the connection closes early.
		if total and got != total:
			raise TransportError(f"the download stopped at {got} of {total} bytes", lost=True)
		with _onDisk(dest):
			os.replace(part, dest)
	except urllib.error.HTTPError as e:
		raw = e.read() if e.fp is not None else b""
		raise HttpError(e.code, _parse(raw), raw.decode("utf-8", "replace")) from None
	except (urllib.error.URLError, OSError, http.client.HTTPException) as e:
		raise _transportError(e) from None
	finally:
		if os.path.exists(part):
			try:
				os.remove(part)
			except OSError:
				pass
