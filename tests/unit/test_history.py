"""core/history.py and core/sqlite.py: the images kept on this PC, and asking about an old one.

Each test has a database in a temporary folder of its own, never the person's.
"""

from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
import threading
import unittest
import uuid
from typing import Any
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "addon", "globalPlugins", "sceneTell"))

from core import describing, history, media, sqlite, transport  # noqa: E402
from core.describing import ImageChat  # noqa: E402
from core.history import History  # noqa: E402


def described(name: str, imageId: str, title: str = "Title", description: str = "Full.") -> ImageChat:
	return ImageChat(name, imageId=imageId, language="en", title=title, description=description)


@unittest.skipUnless(sys.platform == "win32", "Windows' own SQLite")
class StoreTests(unittest.TestCase):
	def setUp(self) -> None:
		folder = tempfile.TemporaryDirectory(prefix="sceneTell-test-")
		self.addCleanup(folder.cleanup)
		self.path = os.path.join(folder.name, "SceneTell", "history.db")
		self.problems: list[tuple[str, BaseException]] = []
		self.store = self.open()

	def open(self, save: bool = True) -> History:
		store = History(self.path, lambda message, error: self.problems.append((message, error)), save)
		self.addCleanup(store.close)
		return store

	def add(self, store: History, *names: str, description: str = "Full.") -> None:
		for name in names:
			store.add(described(name, f"id of {name}", description=description))

	def names(self, store: History, words: str = "") -> list[str]:
		return [entry.name for entry in store.listed(words)]

	def raw(self) -> bytes:
		with open(self.path, "rb") as f:
			return f.read()


class SqliteTests(StoreTests):
	def test_every_kind_of_value_comes_back_as_it_went(self) -> None:
		db = sqlite.Database(":memory:")
		self.addCleanup(db.close)
		values = ("", "a\0b", "Ünï 犬 🐕", 0, -(2**63), 2**63 - 1, 1.5, None)
		marks = ", ".join("?" * len(values))
		self.assertEqual(db.run(f"SELECT {marks}", *values), [values])

	def test_half_a_character_in_a_file_name_is_kept_as_a_question_mark(self) -> None:
		db = sqlite.Database(":memory:")
		self.addCleanup(db.close)
		self.assertEqual(db.run("SELECT ?", "a\ud83d.png"), [("a?.png",)])

	def test_a_mistake_raises_with_sqlites_words(self) -> None:
		db = sqlite.Database(":memory:")
		self.addCleanup(db.close)
		with self.assertRaisesRegex(sqlite.Error, "no such table: nowhere"):
			db.run("SELECT * FROM nowhere")

	def test_a_transaction_that_fails_changes_nothing(self) -> None:
		db = sqlite.Database(":memory:")
		self.addCleanup(db.close)
		db.run("CREATE TABLE t (x UNIQUE)")
		with self.assertRaises(sqlite.Error), db.transaction():
			db.run("INSERT INTO t VALUES (1)")
			db.run("INSERT INTO t VALUES (1)")
		self.assertEqual(db.run("SELECT * FROM t"), [])


class HistoryTests(StoreTests):
	def test_everything_about_an_image_is_there_after_a_restart(self) -> None:
		chat = ImageChat("bike.jpg", contentType="image/jpeg", adult=True, language="pt_BR")
		chat.data = b"\xff\xd8 photo"
		chat.load()
		chat.path = "C:\\Pictures\\bike.jpg"
		chat.take({"image_id": "ab12", "title": "Bicycle", "description": "A red bicycle."})
		self.store.add(chat)
		self.store.answered("ab12", "What colour?", "Red.")
		self.store.answered("ab12", "Whose?", "It doesn't say.")
		self.store.close()
		found = self.open().read("ab12")
		assert found is not None
		chat.turns = [("What colour?", "Red."), ("Whose?", "It doesn't say.")]
		chat.state, chat.data = describing.DESCRIBED, b""
		self.assertEqual(vars(found), vars(chat))
		self.assertNotIn(b"photo", self.raw())

	def test_newest_first_and_the_newest_is_read_without_an_id(self) -> None:
		self.assertEqual((self.store.listed(), self.store.read()), ([], None))
		self.add(self.store, "a.png", "b.png", "c.png")
		self.assertEqual(self.names(self.store), ["c.png", "b.png", "a.png"])
		newest = self.store.read()
		assert newest is not None
		self.assertEqual(newest.name, "c.png")
		self.assertIsNone(self.store.read("nowhere"))

	def test_words_are_looked_for_in_names_descriptions_and_conversations(self) -> None:
		self.store.add(described("Möwe.png", "1", "Gull", "A gull stands on a pier."))
		self.store.add(described("sign.png", "2", "Sign", "A sign that says 100% off."))
		self.store.answered("2", "WHERE IS IT?", "Next to the СОБАКА café.")
		for words, expected in (
			("", ["sign.png", "Möwe.png"]),
			("möWE", ["Möwe.png"]),
			("  pier ", ["Möwe.png"]),
			("gull", ["Möwe.png"]),
			("where is", ["sign.png"]),
			("собака CAFÉ", ["sign.png"]),
			("0% o", ["sign.png"]),
			("%", ["sign.png"]),
			("_", []),
			("zebra", []),
		):
			with self.subTest(words=words):
				self.assertEqual(self.names(self.store, words), expected)

	def test_the_same_image_again_stays_one_entry_and_keeps_its_conversation(self) -> None:
		self.store.add(described("photo.jpg", "same", "Old", "Old full."))
		self.store.answered("same", "What colour?", "Red.")
		self.add(self.store, "other.png")
		again = described("copy.jpg", "same", "New", "New full.")
		self.store.add(again)
		self.assertEqual(self.names(self.store), ["copy.jpg", "other.png"])
		self.assertEqual(again.turns, [("What colour?", "Red.")])
		self.assertEqual(self.names(self.store, "colour"), ["copy.jpg"])
		self.assertEqual(self.names(self.store, "old full"), [])

	def test_an_image_described_again_under_another_id_takes_its_conversation_along(self) -> None:
		self.add(self.store, "photo.jpg")
		self.store.answered("id of photo.jpg", "What colour?", "Red.")
		chat = self.store.read()
		assert chat is not None
		was, chat.imageId = chat.imageId, "new id"
		self.store.add(chat, was)
		self.assertEqual([entry.imageId for entry in self.store.listed()], ["new id"])
		found = self.store.read("new id")
		assert found is not None
		self.assertEqual(found.turns, [("What colour?", "Red.")])

	def test_the_same_image_with_the_same_choices_is_found_and_the_newest_one_wins(self) -> None:
		def image(name: str, data: bytes, imageId: str = "", **choices: Any) -> ImageChat:
			chat = ImageChat(name, data=data, imageId=imageId, **{"language": "en", **choices})
			chat.load()
			return chat

		self.assertIsNone(self.store.find(image("bike.jpg", b"photo")))
		self.assertFalse(os.path.exists(self.path), "looking makes no file")
		self.store.add(image("bike.jpg", b"photo", "first"))
		self.store.answered("first", "Whose?", "Amy's.")
		self.store.add(image("bike.jpg", b"photo", "anew", again="token"))
		self.store.add(image("other.jpg", b"other", "other"))
		self.store.add(image("bike.jpg", b"photo", "adult", adult=True))
		self.store.add(image("bike.jpg", b"photo", "german", language="de"))
		self.store.add(image("bike.jpg", b"photo", "long", length=describing.LONG))
		for wanted, expected in (
			(image("copy.jpg", b"photo"), "anew"),
			(image("bike.jpg", b"photo", adult=True), "adult"),
			(image("bike.jpg", b"photo", language="de"), "german"),
			(image("bike.jpg", b"photo", length=describing.LONG), "long"),
			(image("bike.jpg", b"photo", language="fr"), None),
			(image("bike.jpg", b"photo, changed"), None),
		):
			with self.subTest(expected=expected):
				found = self.store.find(wanted)
				self.assertEqual(found and found.imageId, expected)
		self.store.close()
		found = self.open().find(image("bike.jpg", b"photo"))
		assert found is not None
		self.assertEqual((found.imageId, found.again, found.turns), ("anew", "token", []))
		self.store.delete("anew")
		found = self.store.find(image("bike.jpg", b"photo"))
		assert found is not None
		self.assertEqual((found.imageId, found.again, found.turns), ("first", "", [("Whose?", "Amy's.")]))

	def test_a_file_from_an_earlier_version_keeps_its_images_and_gains_what_is_new(self) -> None:
		self.add(self.store, "bike.jpg")
		self.store.close()
		more = ("ALTER TABLE images ADD COLUMN colour TEXT NOT NULL DEFAULT 'red'",)
		with mock.patch.object(history, "_STEPS", (*history._STEPS, more)):
			self.assertEqual(self.names(self.store), ["bike.jpg"])
			self.store.close()
			db = sqlite.Database(self.path)
			self.addCleanup(db.close)
			self.assertEqual(db.run("SELECT colour FROM images"), [("red",)])
		self.assertEqual(self.problems, [])

	def test_the_descriptions_from_before_there_were_short_ones_are_long(self) -> None:
		os.makedirs(os.path.dirname(self.path))
		db = sqlite.Database(self.path)
		for statement in history._STEPS[0]:
			db.run(statement)
		db.run(
			"INSERT INTO images VALUES ('old', 1, 'a.jpg', '', 'hash', 'image/jpeg', 0, 'en', 'T', 'D', 't', '')"
		)
		db.run("PRAGMA user_version = 1")
		db.close()
		found = self.store.read("old")
		assert found is not None
		self.assertEqual((found.length, found.again), (describing.LONG, ""))
		self.assertEqual(self.problems, [])

	def test_each_account_has_a_file_of_its_own(self) -> None:
		amy, ben = (history.savedPath(str(uuid.UUID(int=n))) for n in (1, 2))
		self.assertNotEqual(amy, ben)
		self.assertEqual(os.path.dirname(amy), os.path.dirname(ben))
		with self.assertRaises(ValueError):
			history.savedPath("..\\..\\elsewhere")

	def test_a_copy_of_nvda_can_keep_the_files_in_a_folder_of_its_own(self) -> None:
		account = str(uuid.UUID(int=1))
		there = os.path.join(os.path.dirname(self.path), "userConfig", "sceneTell", "imageHistory")
		self.assertEqual(history.savedPath(account, there), os.path.join(there, f"{account}.db"))
		self.assertEqual(history.savedPath(account), os.path.join(history.localFolder(), f"{account}.db"))
		with self.assertRaises(ValueError):
			history.savedPath("..\\..\\elsewhere", there)

	def test_an_answer_about_an_image_deleted_meanwhile_is_not_kept(self) -> None:
		self.add(self.store, "a.png")
		self.store.delete("id of a.png")
		self.store.answered("id of a.png", "What colour?", "Red.")
		self.assertEqual(self.store.listed(), [])

	def test_what_is_deleted_is_gone_from_the_file(self) -> None:
		for n in range(120):
			chat = described(
				f"name{n:03}.png", f"id{n:03}", f"title{n:03}", f"description{n:03} " * (n % 9 * 80)
			)
			chat.path = f"path{n:03}"
			self.store.add(chat)
			self.store.answered(f"id{n:03}", f"question{n:03}", f"answer{n:03}")
		gone = [n for n in range(120) if n % 3]
		for n in gone:
			self.store.delete(f"id{n:03}")
		raw = self.raw()
		for n in range(120):
			kept = [
				part
				for part in ("name", "id", "path", "title", "description", "question", "answer")
				if f"{part}{n:03}".encode() in raw
			]
			with self.subTest(n=n):
				self.assertEqual(bool(kept), n not in gone, kept)

	def test_clear_removes_the_file_and_the_next_image_starts_another(self) -> None:
		self.add(self.store, "a.png")
		self.assertEqual(self.store.count(), 1)
		self.store.clear()
		self.assertEqual(os.listdir(os.path.dirname(self.path)), [])
		self.assertEqual(self.store.count(), 0)
		self.add(self.store, "c.png")
		self.assertEqual(self.names(self.store), ["c.png"])

	def test_clear_empties_a_file_that_another_nvda_has_open(self) -> None:
		self.add(self.store, "a.png", "b.png", description="A red bicycle. " * 50000)
		self.assertGreater(os.path.getsize(self.path), 1 << 20)
		other = self.open()
		self.assertEqual(len(other.listed()), 2)
		self.store.clear()
		self.assertLess(os.path.getsize(self.path), 1 << 16)
		self.assertNotIn(b"bicycle", self.raw())
		self.assertEqual(other.listed(), [])
		self.add(other, "c.png")
		self.assertEqual(self.names(self.store), ["c.png"])

	def test_clear_says_so_when_it_can_do_neither(self) -> None:
		self.add(self.store, "a.png")
		holder = sqlite3.connect(self.path, isolation_level=None)
		try:
			holder.execute("BEGIN EXCLUSIVE")
			with mock.patch.object(sqlite, "_BUSY_TIMEOUT_MS", 10):
				self.store.close()
				with self.assertRaises(OSError):
					self.store.clear()
			holder.execute("ROLLBACK")
		finally:
			holder.close()
		self.assertEqual(self.names(self.store), ["a.png"])

	def test_counting_and_deleting_make_no_file_where_there_was_none(self) -> None:
		self.assertEqual(self.store.count(), 0)
		self.store.clear()
		self.store.delete("ab12")
		self.assertFalse(os.path.exists(os.path.dirname(self.path)))

	def test_with_saving_off_everything_works_and_nothing_is_written(self) -> None:
		store = self.open(save=False)
		self.add(store, "a.png")
		self.assertEqual((self.names(store), store.count()), (["a.png"], 1))
		self.assertFalse(os.path.exists(os.path.dirname(self.path)))
		store.close()
		# What was saved before is there too.
		self.add(self.store, "old.png")
		self.store.answered("id of old.png", "What colour?", "Red.")
		before = self.raw()
		self.add(store, "b.png")
		store.answered("id of old.png", "Whose?", "Amy's.")
		store.delete("id of b.png")
		self.assertEqual(self.names(store, "amy"), ["old.png"])
		self.assertEqual(self.raw(), before)
		self.assertEqual(self.problems, [])

	def test_with_saving_off_a_damaged_file_is_left_out(self) -> None:
		os.makedirs(os.path.dirname(self.path))
		with open(self.path, "wb") as f:
			f.write(b"not a database at all" * 100)
		store = self.open(save=False)
		self.add(store, "a.png")
		self.assertEqual((self.names(store), store.broken, len(self.problems)), (["a.png"], True, 1))

	def test_without_windows_sqlite_there_is_no_history_and_the_reason_comes_once(self) -> None:
		with (
			mock.patch.object(sqlite, "_lib", None),
			mock.patch.object(sqlite.ctypes, "WinDLL", side_effect=OSError("not found")),
		):
			for attempt in (self.store.listed, self.store.read, lambda: self.store.read("ab12")):
				with self.assertRaises(sqlite.Unavailable):
					attempt()
		self.assertEqual([str(error) for _message, error in self.problems], ["not found"])
		self.assertFalse(self.store.broken)

	def test_a_damaged_file_is_said_once_and_memory_stands_in(self) -> None:
		for content in (b"not a database at all" * 100, None):
			with self.subTest(content=content):
				self.problems.clear()
				if content is None:
					# Its first page is whole, and the rest is not.
					whole = self.open()
					self.add(whole, *(f"{n}.png" for n in range(50)), description="A red bicycle. " * 300)
					whole.close()
					content = self.raw()[:4096] + b"\xa5" * (os.path.getsize(self.path) - 4096)
				os.makedirs(os.path.dirname(self.path), exist_ok=True)
				with open(self.path, "wb") as f:
					f.write(content)
				store = self.open()
				self.add(store, "a.png", "b.png")
				self.assertEqual(self.names(store), ["b.png", "a.png"])
				self.assertTrue(store.broken)
				self.assertEqual(len(self.problems), 1)
				self.assertEqual(self.raw(), content, "the file is left as it is")
				# Delete history starts a new file.
				store.clear()
				self.assertFalse(store.broken)
				self.assertFalse(os.path.exists(self.path))
				self.add(store, "c.png")
				self.assertEqual(self.names(store), ["c.png"])
				self.assertTrue(os.path.exists(self.path))
				store.close()
				os.remove(self.path)

	def test_a_file_from_a_newer_version_is_left_alone(self) -> None:
		self.add(self.store, "a.png")
		self.store.close()
		db = sqlite.Database(self.path)
		db.run("PRAGMA user_version = 99")
		db.close()
		before = self.raw()
		store = self.open()
		self.assertEqual((store.listed(), store.broken), ([], True))
		self.assertEqual(self.raw(), before)

	def test_a_busy_file_is_not_a_damaged_one(self) -> None:
		self.add(self.store, "a.png")
		with mock.patch.object(sqlite, "_BUSY_TIMEOUT_MS", 10):
			other = self.open()
			self.assertEqual(self.names(other), ["a.png"])
		holder = sqlite3.connect(self.path, isolation_level=None)
		try:
			holder.execute("BEGIN EXCLUSIVE")
			with self.assertRaises(sqlite.Error):
				self.add(other, "b.png")
			self.assertFalse(other.broken)
			holder.execute("ROLLBACK")
		finally:
			holder.close()
		self.add(other, "b.png")
		self.assertEqual(self.names(self.store), ["b.png", "a.png"])

	def test_two_copies_of_nvda_and_several_threads_share_the_file(self) -> None:
		stores = [self.store, self.open()]
		failures: list[BaseException] = []

		def work(store: History, who: int) -> None:
			try:
				for n in range(10):
					self.add(store, f"{who} {n}.png", description="A red bicycle. " * 100)
					store.answered("id of 0 0.png", f"{who} {n}?", "Yes.")
					store.listed("png")
			except BaseException as e:
				failures.append(e)

		threads = [threading.Thread(target=work, args=(stores[n % 2], n)) for n in range(4)]
		for thread in threads:
			thread.start()
		for thread in threads:
			thread.join()
		self.assertEqual(failures, [])
		self.assertEqual(len(stores[0].listed()), 40)
		stores[1].clear()
		self.assertEqual(stores[0].listed(), [])


def refusal(status: int, code: str) -> transport.HttpError:
	return transport.HttpError(status, {"code": code, "detail": "No."})


class TakeInTests(StoreTests):
	"""Histories that came along with a copied configuration, brought to where an installed NVDA keeps its own."""

	AMY, BEN = str(uuid.UUID(int=1)), str(uuid.UUID(int=2))

	def setUp(self) -> None:
		super().setUp()
		home = os.path.dirname(os.path.dirname(self.path))
		# Where the files came to, and where this copy of NVDA keeps its own.
		self.came = os.path.join(home, "config", "sceneTell", "imageHistory")
		self.kept = os.path.join(home, "local", "SceneTell", "NVDA image history")

	def at(self, folder: str, account: str) -> History:
		store = History(history.savedPath(account, folder), lambda m, e: self.problems.append((m, e)))
		self.addCleanup(store.close)
		return store

	def takeIn(self) -> int:
		return history.takeIn(self.came, self.kept, lambda m, e: self.problems.append((m, e)))

	def test_a_history_that_came_along_is_moved_with_its_questions(self) -> None:
		came = self.at(self.came, self.AMY)
		self.add(came, "a.png", "b.png")
		came.answered("id of a.png", "Whose?", "Amy's.")
		came.close()
		self.assertEqual(self.takeIn(), 1)
		kept = self.at(self.kept, self.AMY)
		self.assertEqual(self.names(kept), ["b.png", "a.png"])
		found = kept.read("id of a.png")
		assert found is not None
		self.assertEqual((found.description, found.turns), ("Full.", [("Whose?", "Amy's.")]))
		self.assertEqual(self.names(kept, "amy's"), ["a.png"], "and it is found by its answer, as before")
		self.assertFalse(os.path.exists(self.came), "nothing stays in the configuration folder")
		self.assertEqual(self.problems, [])

	def test_it_is_added_to_a_history_that_is_already_there(self) -> None:
		kept = self.at(self.kept, self.AMY)
		self.add(kept, "mine.png", "both.png")
		kept.answered("id of both.png", "Here?", "Yes.")
		kept.close()
		came = self.at(self.came, self.AMY)
		self.add(came, "both.png", "theirs.png")
		came.answered("id of both.png", "There?", "No.")
		came.answered("id of theirs.png", "What?", "A dog.")
		came.close()
		self.assertEqual(self.takeIn(), 1)
		kept = self.at(self.kept, self.AMY)
		self.assertEqual(sorted(self.names(kept)), ["both.png", "mine.png", "theirs.png"])
		# An image that both have stays as this copy had it. The rest comes whole.
		both, theirs = kept.read("id of both.png"), kept.read("id of theirs.png")
		assert both is not None and theirs is not None
		self.assertEqual((both.turns, theirs.turns), ([("Here?", "Yes.")], [("What?", "A dog.")]))
		self.assertFalse(os.path.exists(self.came))
		self.assertEqual(self.problems, [])

	def test_each_account_keeps_a_file_of_its_own(self) -> None:
		for account, name in ((self.AMY, "amy.png"), (self.BEN, "ben.png")):
			store = self.at(self.came, account)
			self.add(store, name)
			store.close()
		self.assertEqual(self.takeIn(), 2)
		self.assertEqual(self.names(self.at(self.kept, self.AMY)), ["amy.png"])
		self.assertEqual(self.names(self.at(self.kept, self.BEN)), ["ben.png"])

	def test_nothing_of_it_can_be_read_in_the_folder_it_came_to(self) -> None:
		came = self.at(self.came, self.AMY)
		self.add(came, "a.png", description="A very red bicycle. " * 200)
		came.close()
		# A file that Windows won't remove, as when another NVDA has it open, is emptied all the same.
		real = os.remove
		with mock.patch.object(os, "remove", side_effect=PermissionError("in use")):
			self.assertEqual(self.takeIn(), 1)
		with open(history.savedPath(self.AMY, self.came), "rb") as f:
			self.assertNotIn(b"red bicycle", f.read())
		self.assertEqual(self.names(self.at(self.kept, self.AMY)), ["a.png"])
		# The next time it is found empty, adds nothing twice, and goes.
		self.assertIs(os.remove, real)
		self.assertEqual(self.takeIn(), 1)
		self.assertEqual(self.names(self.at(self.kept, self.AMY)), ["a.png"])
		self.assertFalse(os.path.exists(self.came))

	def test_a_file_from_an_older_version_of_the_add_on_is_brought_up_to_date_first(self) -> None:
		os.makedirs(self.came)
		db = sqlite.Database(history.savedPath(self.AMY, self.came))
		for statement in history._STEPS[0]:
			db.run(statement)
		db.run(
			"INSERT INTO images VALUES ('old', 1, 'a.jpg', '', 'hash', 'image/jpeg', 0, 'en', 'T', 'D', 't', '')"
		)
		db.run("PRAGMA user_version = 1")
		db.close()
		self.assertEqual(self.takeIn(), 1)
		found = self.at(self.kept, self.AMY).read("old")
		assert found is not None
		self.assertEqual((found.name, found.length), ("a.jpg", describing.LONG))
		self.assertEqual(self.problems, [])

	def test_a_file_that_cannot_be_read_stays_where_it_is(self) -> None:
		os.makedirs(self.came)
		damaged = history.savedPath(self.AMY, self.came)
		with open(damaged, "wb") as f:
			f.write(b"not a database at all" * 100)
		newer = history.savedPath(self.BEN, self.came)
		db = sqlite.Database(newer)
		db.run(f"PRAGMA user_version = {len(history._STEPS) + 1}")
		db.close()

		def content() -> list[bytes]:
			found = []
			for path in (damaged, newer):
				with open(path, "rb") as f:
					found.append(f.read())
			return found

		before = content()
		self.assertEqual(self.takeIn(), 0)
		self.assertEqual(content(), before)
		self.assertEqual(len(self.problems), 2)
		for message, _error in self.problems:
			self.assertIn("stays where it is", message)

	def test_only_histories_are_touched(self) -> None:
		os.makedirs(self.came)
		others = ("notes.txt", "elsewhere.db", f"{self.AMY}.db.bak")
		for name in others:
			with open(os.path.join(self.came, name), "wb") as f:
				f.write(b"someone else's")
		store = self.at(self.came, self.AMY)
		self.add(store, "a.png")
		store.close()
		self.assertEqual(self.takeIn(), 1)
		self.assertEqual(sorted(os.listdir(self.came)), sorted(others))
		self.assertEqual(self.problems, [])

	def test_with_no_such_folder_there_is_nothing_to_do(self) -> None:
		self.assertEqual(self.takeIn(), 0)
		self.assertFalse(os.path.exists(self.kept))
		self.assertEqual(self.problems, [])


class FakeSceneTell:
	"""Answers what it is told to, and records what it was asked to do, in order."""

	def __init__(self, restore: BaseException | None = None, newId: str = "ab12") -> None:
		self.has = False
		self.restore = restore
		self.newId = newId
		self.calls: list[Any] = []

	def askAboutImage(self, imageId: str, question: str, *, language: str = "") -> dict[str, Any]:
		self.calls.append(("ask", imageId, question, language))
		if not self.has:
			raise refusal(404, "image_expired")
		return {"answer": "Red."}

	def restoreImage(self, chat: ImageChat, data: bytes) -> None:
		self.calls.append(("restore", chat.imageId, list(chat.turns), data))
		if self.restore is not None:
			raise self.restore
		self.has = True

	def describeImage(self, chat: ImageChat, data: bytes) -> dict[str, Any]:
		self.calls.append(("describe", data, chat.imageId))
		self.has = True
		return {"image_id": self.newId, "title": "New title", "description": "New full."}


class AskTests(StoreTests):
	def setUp(self) -> None:
		super().setUp()
		os.makedirs(os.path.dirname(self.path))
		self.file = os.path.join(os.path.dirname(self.path), "bike.jpg")
		with open(self.file, "wb") as f:
			f.write(b"photo")
		first = ImageChat(
			"bike.jpg", self.file, contentType="image/jpeg", adult=True, language="de", again="token"
		)
		self.assertEqual(first.load(), b"photo")
		first.take({"image_id": "ab12", "title": "Bicycle", "description": "A red bicycle."})
		self.store.add(first)
		self.store.answered("ab12", "Whose?", "Amy's.")
		found = self.store.read()
		assert found is not None
		self.chat = found
		self.confirmed = 0

	def ask(self, server: FakeSceneTell, yes: bool = True) -> dict[str, Any] | None:
		def confirm() -> bool:
			self.confirmed += 1
			self.assertNotIn("describe", self.did(server))
			return yes

		def describedAgain(was: str) -> None:
			self.store.add(self.chat, was)

		return describing.ask(server, self.chat, "What colour?", "en", confirm, describedAgain)

	def did(self, server: FakeSceneTell) -> list[str]:
		return [call[0] for call in server.calls]

	def test_an_image_scenetell_still_has_is_only_asked_about(self) -> None:
		server = FakeSceneTell()
		server.has = True
		os.remove(self.file)
		self.assertEqual(self.ask(server), {"answer": "Red."})
		self.assertEqual(server.calls, [("ask", "ab12", "What colour?", "en")])

	def test_an_image_let_go_is_put_back_and_asked_about_for_nothing(self) -> None:
		server = FakeSceneTell()
		self.assertEqual(self.ask(server), {"answer": "Red."})
		self.assertEqual(self.did(server), ["ask", "restore", "ask"])
		self.assertEqual(server.calls[1], ("restore", "ab12", [("Whose?", "Amy's.")], b"photo"))
		self.assertEqual(self.confirmed, 0)

	def test_an_image_scenetell_wont_take_back_is_described_again_only_on_a_yes(self) -> None:
		for refused in (
			refusal(404, "image_expired"),
			transport.HttpError(404, None),
			refusal(400, "refused"),
		):
			with self.subTest(refused=refused):
				self.confirmed = 0
				server = FakeSceneTell(refused)
				self.assertIsNone(self.ask(server, yes=False))
				self.assertEqual((self.did(server), self.confirmed), (["ask", "restore"], 1))
				server = FakeSceneTell(refused)
				self.assertEqual(self.ask(server), {"answer": "Red."})
				self.assertEqual(self.did(server), ["ask", "restore", "describe", "ask"])
				# With the choices it was first described with, which its id stands for.
				self.assertEqual(server.calls[2], ("describe", b"photo", "ab12"))

	def test_an_image_described_again_stays_one_entry_with_its_conversation(self) -> None:
		for newId in ("ab12", "cd34"):
			with self.subTest(newId=newId):
				server = FakeSceneTell(refusal(400, "refused"), newId)
				self.ask(server)
				self.assertEqual(server.calls[-1][1], newId)
				found = self.store.read()
				assert found is not None
				self.assertEqual((found.imageId, found.title), (newId, "New title"))
				self.assertEqual(found.turns, [("Whose?", "Amy's.")])
				self.assertEqual(len(self.store.listed()), 1)

	def test_without_the_same_file_nothing_is_sent_or_paid_for(self) -> None:
		def changed() -> None:
			with open(self.file, "wb") as f:
				f.write(b"other")

		def large() -> None:
			with open(self.file, "wb") as f:
				f.truncate(media.MAX_IMAGE_BYTES + 1)

		def never() -> None:
			self.chat.path = ""

		for spoil in (changed, large, lambda: os.remove(self.file), never):
			spoil()
			server = FakeSceneTell()
			with self.assertRaises(describing.ImageGone):
				self.ask(server)
			self.assertEqual((self.did(server), self.confirmed), (["ask"], 0))

	def test_any_other_refusal_goes_to_the_person_as_it_is(self) -> None:
		for error in (
			refusal(429, "busy"),
			refusal(423, "account_locked"),
			transport.TransportError("gone"),
		):
			with self.subTest(error=error):
				server = FakeSceneTell(error)
				with self.assertRaises(type(error)):
					self.ask(server)
				self.assertEqual((self.did(server), self.confirmed), (["ask", "restore"], 0))


if __name__ == "__main__":
	unittest.main()
