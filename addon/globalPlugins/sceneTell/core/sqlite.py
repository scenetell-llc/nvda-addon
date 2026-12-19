"""SQLite, from the copy Windows has, because NVDA ships no `sqlite3` module.

Only what the image history needs: open a database, run one statement with bound
values, and read its rows. A failure is an `Error` with SQLite's code and message.

It comes with Windows, so its version does too, and an old Windows 10 has an old one.
CI therefore runs the unit tests on SQLite 3.8.5 as well, which is from 2014 and older
than Windows 10 (`tests/oldSqlite.py`). Use no SQL and no function that it lacks: no
upserts, window functions, `RETURNING`, `STRICT` or JSON.

Every call lets go of Python's lock while SQLite works, so a slow disk never holds up
NVDA. A `Database` is for one thread at a time, which its owner sees to.
"""

from __future__ import annotations

import contextlib
import ctypes
from collections.abc import Iterator
from typing import Any

Value = str | int | float | None

# The result codes that callers tell apart.
BUSY = 5
IOERR = 10
FULL = 13
_ROW = 100
_DONE = 101
_OPEN_READWRITE_CREATE = 0x2 | 0x4
# How long to wait for another program that is writing to the same file.
_BUSY_TIMEOUT_MS = 5000
_LOAD_LIBRARY_SEARCH_SYSTEM32 = 0x800


class Error(Exception):
	"""SQLite refused. `code` is its primary result code."""

	def __init__(self, code: int, message: str) -> None:
		super().__init__(f"SQLite error {code}: {message}")
		self.code = code & 0xFF


class Unavailable(Exception):
	"""Windows' SQLite won't load on this PC."""


_lib: Any = None


def _api() -> Any:
	"""Windows' SQLite, through a handle of our own, so its types touch no other add-on's."""
	global _lib
	if _lib is None:
		try:
			lib = ctypes.WinDLL("winsqlite3.dll", winmode=_LOAD_LIBRARY_SEARCH_SYSTEM32)
		except OSError as e:
			raise Unavailable(str(e)) from None
		handle, text, size = ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int
		for name, result, arguments in (
			("open_v2", size, (text, ctypes.POINTER(handle), size, text)),
			("close", size, (handle,)),
			("busy_timeout", size, (handle, size)),
			("errmsg", text, (handle,)),
			("prepare_v2", size, (handle, text, size, ctypes.POINTER(handle), handle)),
			("finalize", size, (handle,)),
			("step", size, (handle,)),
			("bind_null", size, (handle, size)),
			("bind_int64", size, (handle, size, ctypes.c_int64)),
			("bind_double", size, (handle, size, ctypes.c_double)),
			("bind_text", size, (handle, size, text, size, handle)),
			("column_count", size, (handle,)),
			("column_type", size, (handle, size)),
			("column_int64", ctypes.c_int64, (handle, size)),
			("column_double", ctypes.c_double, (handle, size)),
			# As a pointer, because a text can hold a NUL character, where a C string ends.
			("column_text", handle, (handle, size)),
			("column_bytes", size, (handle, size)),
			("backup_init", handle, (handle, text, handle, text)),
			("backup_step", size, (handle, size)),
			("backup_finish", size, (handle,)),
		):
			function = getattr(lib, f"sqlite3_{name}")
			function.restype, function.argtypes = result, arguments
		_lib = lib
	return _lib


class Database:
	"""One open database. ``:memory:`` as the path keeps it off the disk."""

	def __init__(self, path: str) -> None:
		self._lib = _api()
		self._db = ctypes.c_void_p()
		code = self._lib.sqlite3_open_v2(
			path.encode("utf-8"), ctypes.byref(self._db), _OPEN_READWRITE_CREATE, None
		)
		try:
			self._check(code)
			self._check(self._lib.sqlite3_busy_timeout(self._db, _BUSY_TIMEOUT_MS))
		except Error:
			self.close()
			raise

	def close(self) -> None:
		self._lib.sqlite3_close(self._db)
		self._db = ctypes.c_void_p()

	def run(self, sql: str, *values: Value) -> list[tuple[Any, ...]]:
		"""Run one statement, with `values` for its question marks, and give its rows."""
		lib, statement = self._lib, ctypes.c_void_p()
		self._check(lib.sqlite3_prepare_v2(self._db, sql.encode("utf-8"), -1, ctypes.byref(statement), None))
		# SQLite reads texts where they are, so they must outlive the statement. A file's name
		# can hold half a character, which UTF-8 has no bytes for: it becomes "?".
		kept = [v.encode("utf-8", "replace") if isinstance(v, str) else v for v in values]
		try:
			for i, value in enumerate(kept, 1):
				if isinstance(value, bytes):
					code = lib.sqlite3_bind_text(statement, i, value, len(value), None)
				elif isinstance(value, int):
					code = lib.sqlite3_bind_int64(statement, i, value)
				elif value is None:
					code = lib.sqlite3_bind_null(statement, i)
				else:
					code = lib.sqlite3_bind_double(statement, i, value)
				self._check(code)
			columns = range(lib.sqlite3_column_count(statement))
			rows: list[tuple[Any, ...]] = []
			while (code := lib.sqlite3_step(statement)) == _ROW:
				rows.append(tuple([self._column(statement, i) for i in columns]))
			if code != _DONE:
				self._check(code)
			return rows
		finally:
			lib.sqlite3_finalize(statement)

	def copy(self, path: str) -> None:
		"""Take over everything in the database at `path`, which is only read."""
		lib, other = self._lib, Database(path)
		try:
			backup = lib.sqlite3_backup_init(self._db, b"main", other._db, b"main")
			if backup:
				code = lib.sqlite3_backup_step(backup, -1)
				lib.sqlite3_backup_finish(backup)
				if code == _DONE:
					return
				raise Error(code, "the file could not be copied")
			self._check(1)
		finally:
			other.close()

	@contextlib.contextmanager
	def transaction(self) -> Iterator[None]:
		"""All of the statements inside happen, or none do."""
		self.run("BEGIN IMMEDIATE")
		try:
			yield
			self.run("COMMIT")
		except BaseException:
			with contextlib.suppress(Error):
				self.run("ROLLBACK")
			raise

	def _column(self, statement: ctypes.c_void_p, i: int) -> Any:
		lib = self._lib
		kind = lib.sqlite3_column_type(statement, i)
		if kind == 1:
			return lib.sqlite3_column_int64(statement, i)
		if kind == 2:
			return lib.sqlite3_column_double(statement, i)
		if kind == 5:
			return None
		# The pointer first, because asking for it can change the length.
		pointer = lib.sqlite3_column_text(statement, i)
		return ctypes.string_at(pointer, lib.sqlite3_column_bytes(statement, i)).decode("utf-8", "replace")

	def _check(self, code: int) -> None:
		if code:
			message = self._lib.sqlite3_errmsg(self._db) if self._db else b""
			raise Error(code, (message or b"").decode("utf-8", "replace"))
