"""The images described before: their descriptions, and their questions and answers.

Each SceneTell account has a history of its own, in a SQLite file of its own, so nobody
else who signs in on the PC is ever shown it. The files are in the Windows user's local
app data folder, not in NVDA's configuration folder, which NVDA copies to the sign-in
screen's profile. A portable copy of NVDA has no such profile, and keeps the files with
its configuration, as it keeps everything else (`app.historyFolder`). A history is kept
until the person deletes it, however much there is.
The pictures themselves are never saved, only where each one's file was and a SHA-256 of it. Those let an old image
be asked about without paying for a new description (`describing.ask`), and the same
image be described again from here, at once and for nothing (`History.find`).

With `save` off, a `History` is in memory, starts with a copy of the file, and is gone
when NVDA stops. Nothing is written. A file that can't be used is left as it is, and an
empty history in memory stands in for it. So everything else works the same in each case.

Every method waits on the disk, so call them on a background thread. Any thread will do.
"""

from __future__ import annotations

import contextlib
import os
import threading
import time
import uuid
from collections.abc import Callable
from typing import NamedTuple, TypeVar

from . import sqlite
from .describing import DESCRIBED, LONG, ImageChat

T = TypeVar("T")

# What brings a file from each version to the next. A file records its version, so to
# store more, add a step, and never change one that has been released.
_STEPS = (
	(
		# `path` is empty for an image that never was a file, such as the screen's. `search` is
		# everything there is to find an image by, case folded.
		"CREATE TABLE images (image_id TEXT PRIMARY KEY, described REAL NOT NULL, name TEXT NOT NULL,"
		" path TEXT NOT NULL, sha256 TEXT NOT NULL, content_type TEXT NOT NULL,"
		" adult INTEGER NOT NULL, language TEXT NOT NULL,"
		" title TEXT NOT NULL, description TEXT NOT NULL, search TEXT NOT NULL, again TEXT NOT NULL)",
		"CREATE INDEX images_by_sha256 ON images (sha256)",
		"CREATE TABLE turns (id INTEGER PRIMARY KEY,"
		" image_id TEXT NOT NULL REFERENCES images ON DELETE CASCADE,"
		" question TEXT NOT NULL, answer TEXT NOT NULL)",
		"CREATE INDEX turns_by_image ON turns (image_id)",
	),
	# Before there were short ones, every description was long.
	(f"ALTER TABLE images ADD COLUMN length TEXT NOT NULL DEFAULT '{LONG}'",),
)


def localFolder() -> str:
	"""Where the histories are for this Windows user on this PC."""
	local = os.environ.get("LOCALAPPDATA") or os.path.expanduser(r"~\AppData\Local")
	return os.path.join(local, "SceneTell", "NVDA image history")


def savedPath(account: str, folder: str | None = None) -> str:
	"""The file of one account, by its id, in `folder`, or for this Windows user on this PC."""
	# The id comes from the server, so only a real id may become part of a path.
	return os.path.join(folder or localFolder(), f"{uuid.UUID(account)}.db")


def takeIn(fromFolder: str, toFolder: str, onProblem: Callable[[str, BaseException], None]) -> int:
	"""Bring every account's history in `fromFolder` into `toFolder`, and give how many were brought.

	This is for an installed copy of NVDA whose configuration was copied from a portable
	copy. That copy's histories came along, into a folder where an installed copy keeps none.

	Each file is added to the same account's history in `toFolder`: the images that one
	lacks, each with its questions and answers. An image that both have stays as it is in
	`toFolder`. Then the file in `fromFolder` is deleted as Delete history deletes one, so
	nothing of it can be read there afterwards.

	A file that can't be read, or that a newer version of the add-on wrote, is left where
	it is, and `onProblem` hears why. Nothing here is ever lost to make room.
	"""
	try:
		names = sorted(os.listdir(fromFolder))
	except OSError:
		return 0
	brought = 0
	for name in names:
		account, extension = os.path.splitext(name)
		try:
			target = savedPath(account, toFolder)
		except ValueError:
			continue  # Not a history: the name is no account's id.
		if extension.lower() != ".db" or os.path.basename(target) != name.lower():
			continue
		source = os.path.join(fromFolder, name)
		try:
			_bring(source, target)
			History(source, onProblem).clear()
		except (OSError, sqlite.Error, sqlite.Unavailable) as e:
			onProblem("an image history that came with NVDA's configuration stays where it is", e)
			continue
		brought += 1
	# The folder goes too, once nothing is left in it.
	with contextlib.suppress(OSError):
		os.rmdir(fromFolder)
	return brought


def _bring(source: str, target: str) -> None:
	"""Add to the history file `target` every image that the file `source` has and it lacks."""
	# First the file is brought to this version of the add-on, so that both have the same columns.
	old = sqlite.Database(source)
	try:
		History._upgrade(old)
	finally:
		old.close()
	os.makedirs(os.path.dirname(target), exist_ok=True)
	db = sqlite.Database(target)
	try:
		db.run("PRAGMA foreign_keys = ON")
		History._upgrade(db)
		db.run("ATTACH DATABASE ? AS other", source)
		try:
			with db.transaction():
				lacking = db.run(
					"SELECT image_id FROM other.images WHERE image_id NOT IN (SELECT image_id FROM main.images)"
				)
				for (imageId,) in lacking:
					db.run("INSERT INTO main.images SELECT * FROM other.images WHERE image_id = ?", imageId)
					db.run(
						"INSERT INTO main.turns (image_id, question, answer)"
						" SELECT image_id, question, answer FROM other.turns WHERE image_id = ? ORDER BY id",
						imageId,
					)
		finally:
			with contextlib.suppress(sqlite.Error):
				db.run("DETACH DATABASE other")
	finally:
		db.close()


def _folded(*texts: str) -> str:
	return "\n".join(texts).casefold()


class Entry(NamedTuple):
	"""An image as the history lists it. `described` is when, in seconds since 1970."""

	imageId: str
	name: str
	title: str
	described: float


class History:
	"""One account's images. `onProblem` hears, once, why the file can't be used: a message for the log, and the error."""

	def __init__(self, path: str, onProblem: Callable[[str, BaseException], None], save: bool = True) -> None:
		self.path = path
		self._onProblem = onProblem
		self._told = False
		self._save = save
		self._lock = threading.Lock()
		self._db: sqlite.Database | None = None
		# The file can't be used, and memory stands in for it.
		self.broken = False

	def add(self, chat: ImageChat, was: str = "") -> None:
		"""Put a described image first.

		The same image has the same id. Described again, it stays one entry and keeps its
		conversation, which `chat` takes over. `was` is the id `chat` had until now, if
		describing it again gave it another.
		"""

		def work(db: sqlite.Database) -> None:
			with db.transaction():
				chat.turns = self._turns(db, chat.imageId) or chat.turns
				db.run("DELETE FROM images WHERE image_id IN (?, ?)", chat.imageId, was)
				db.run(
					"INSERT INTO images VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
					*(chat.imageId, time.time(), chat.name, chat.path, chat.sha256, chat.contentType),
					*(int(chat.adult), chat.language, chat.title, chat.description),
					*(_folded(chat.name, chat.title, chat.description), chat.again, chat.length),
				)
				for turn in chat.turns:
					self._addTurn(db, chat.imageId, *turn)

		self._use(work)

	def answered(self, imageId: str, question: str, answer: str) -> None:
		"""Add a question and its answer, unless the image has been deleted meanwhile."""

		def work(db: sqlite.Database) -> None:
			with db.transaction():
				if db.run("SELECT 1 FROM images WHERE image_id = ?", imageId):
					self._addTurn(db, imageId, question, answer)

		self._use(work)

	def listed(self, words: str = "") -> list[Entry]:
		"""The images whose name, description or conversation contains `words`, newest first."""
		sql = (
			"SELECT image_id, name, title, described FROM images WHERE instr(search, ?)"
			" ORDER BY described DESC"
		)
		return [Entry(*row) for row in self._use(lambda db: db.run(sql, _folded(words.strip())))]

	def read(self, imageId: str = "") -> ImageChat | None:
		"""One image, with its conversation. Without an id, the newest."""

		def work(db: sqlite.Database) -> ImageChat | None:
			if imageId:
				return self._one(db, "WHERE image_id = ?", imageId)
			return self._one(db, "ORDER BY described DESC LIMIT 1")

		return self._use(work)

	def find(self, chat: ImageChat) -> ImageChat | None:
		"""The newest description of the same image: the same bytes, described with the same choices."""
		if self._missing:
			return None
		return self._use(
			lambda db: self._one(
				db,
				"WHERE sha256 = ? AND adult = ? AND language = ? AND length = ?"
				" ORDER BY described DESC LIMIT 1",
				*(chat.sha256, int(chat.adult), chat.language, chat.length),
			)
		)

	def count(self) -> int:
		"""How many images there are. If the file can't be used, only those in memory are counted."""
		return 0 if self._missing else self._use(lambda db: db.run("SELECT count(*) FROM images")[0][0])

	def delete(self, imageId: str) -> None:
		if not self._missing:
			self._use(lambda db: db.run("DELETE FROM images WHERE image_id = ?", imageId))

	def clear(self) -> None:
		"""Delete everything in it: overwrite it, and then remove the file.

		While another NVDA has the file open, Windows won't remove it, but it is empty. A
		file that can't be used can only be removed. It raises `OSError` if neither works.
		"""
		if self._missing:
			return

		def work(db: sqlite.Database) -> None:
			with db.transaction():
				db.run("DELETE FROM turns")
				db.run("DELETE FROM images")
			db.run("VACUUM")

		try:
			self._use(work)
			emptied = not self.broken
		except sqlite.Error:
			emptied = False
		self.close()
		try:
			for suffix in ("", "-journal", "-wal", "-shm"):
				with contextlib.suppress(FileNotFoundError):
					os.remove(self.path + suffix)
		except OSError:
			if not emptied:
				raise

	def close(self) -> None:
		"""Let go of the file, or of what is in memory. The next use opens it afresh."""
		with self._lock:
			self._close()
			self.broken = False

	# ------------------------------------------------------------------ inside

	@property
	def _missing(self) -> bool:
		"""Whether nothing was ever saved here, so that there is no need to make a file."""
		return self._save and self._db is None and not os.path.exists(self.path)

	def _use(self, work: Callable[[sqlite.Database], T]) -> T:
		"""Do `work` with the open database. If the file turns out unusable, do it in memory instead."""
		with self._lock:
			try:
				return work(self._opened())
			except sqlite.Unavailable as e:
				self._tell("there is no image history, because Windows' SQLite won't load", e)
				raise
			except (OSError, sqlite.Error) as e:
				# A disk that is full, or busy with another NVDA's work, says nothing about the file.
				passing = isinstance(e, sqlite.Error) and e.code in (sqlite.BUSY, sqlite.FULL, sqlite.IOERR)
				if self.broken or passing:
					raise
				self._close()
				self.broken = True
				self._tell("the image history file can't be used, so images are kept until NVDA stops", e)
				return work(self._opened())

	def _tell(self, message: str, error: BaseException) -> None:
		if not self._told:
			self._told = True
			self._onProblem(message, error)

	def _opened(self) -> sqlite.Database:
		if self._db is None:
			inFile = self._save and not self.broken
			if inFile:
				os.makedirs(os.path.dirname(self.path), exist_ok=True)
			db = sqlite.Database(self.path if inFile else ":memory:")
			try:
				if not self._save and not self.broken and os.path.exists(self.path):
					db.copy(self.path)
				# What is deleted is overwritten, so it can't be read from the file afterwards.
				db.run("PRAGMA secure_delete = ON")
				db.run("PRAGMA temp_store = MEMORY")
				db.run("PRAGMA foreign_keys = ON")
				self._upgrade(db)
			except BaseException:
				db.close()
				raise
			self._db = db
		return self._db

	def _close(self) -> None:
		if self._db is not None:
			self._db.close()
			self._db = None

	@staticmethod
	def _upgrade(db: sqlite.Database) -> None:
		def version() -> int:
			return db.run("PRAGMA user_version")[0][0]

		if version() == len(_STEPS):
			return
		with db.transaction():
			# Read again, because another NVDA may have done it meanwhile.
			found = version()
			if found > len(_STEPS):
				raise sqlite.Error(1, "the image history is from a newer version of the add-on")
			for step in _STEPS[found:]:
				for statement in step:
					db.run(statement)
			db.run(f"PRAGMA user_version = {len(_STEPS)}")

	def _one(self, db: sqlite.Database, which: str, *values: sqlite.Value) -> ImageChat | None:
		"""The image that `which` picks, with its conversation, or None."""
		rows = db.run(
			"SELECT image_id, name, path, sha256, content_type, adult, language, title, description, again,"
			f" length FROM images {which}",
			*values,
		)
		if not rows:
			return None
		imageId, name, path, sha256, contentType, adult, language, title, description, again, length = rows[0]
		return ImageChat(
			name,
			path,
			sha256,
			contentType,
			imageId=imageId,
			adult=bool(adult),
			language=language,
			length=length,
			title=title,
			description=description,
			again=again,
			turns=self._turns(db, imageId),
			state=DESCRIBED,
		)

	@staticmethod
	def _turns(db: sqlite.Database, imageId: str) -> list[tuple[str, str]]:
		rows = db.run("SELECT question, answer FROM turns WHERE image_id = ? ORDER BY id", imageId)
		return [(question, answer) for question, answer in rows]

	@staticmethod
	def _addTurn(db: sqlite.Database, imageId: str, question: str, answer: str) -> None:
		db.run("INSERT INTO turns (image_id, question, answer) VALUES (?, ?, ?)", imageId, question, answer)
		added = "\n" + _folded(question, answer)
		db.run("UPDATE images SET search = search || ? WHERE image_id = ?", added, imageId)
