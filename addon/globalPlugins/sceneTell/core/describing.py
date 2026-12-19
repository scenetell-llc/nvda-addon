"""Images being described: what is known of each so far, and what follows from it.

A press of a describe command makes a `Batch`: an `ImageChat` for each image, in order,
the focused image first. Each is made when its image is asked for and filled in as
SceneTell answers, so a window can open on it at once and fill in when the description
arrives.

A description is `SHORT`, one paragraph in about three seconds, or `LONG`, everything in
the image in about eight. The person's setting says which. Each comes with a ``title`` of
a few words, which the history lists the image by.

Several images are described at the same time, on a few threads. `Batch.say` puts what is
said of them in the order of the list.

A `Press` is a press of a describe command's key. It decides which window opens on its
images and when: the description window once NVDA's double-press time has passed, or
the conversation at once if a second press came. The app keeps the timer and opens the
windows. The decisions are here, so they are tested without NVDA.

`ask` asks a question about an image, however long ago it was described.

This module makes no sentences, because it is tested without NVDA and its translations.
The functions that need words are given them.
"""

from __future__ import annotations

import hashlib
import math
import os
import threading
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from . import media, transport

if TYPE_CHECKING:
	from .client import Client

# How much a description tells, as SceneTell names it.
SHORT = "short"
LONG = "long"

# The add-on sends at most this many images at once. One press takes fewer, so an image
# asked for while a folder is described does not wait behind the folder.
AT_ONCE = 5
AT_ONCE_IN_A_PRESS = 4

# Where an image is on its way to a description.
WAITING = "waiting"  # asked for, and behind other images
DESCRIBING = "describing"  # sent to SceneTell
DESCRIBED = "described"
FAILED = "failed"

# The window that shows a press's images.
DESCRIPTION = "description"
CONVERSATION = "conversation"

# What to say once a press's images are described. See `Batch.closing`.
SAY_NOTHING = ""
SAY_DESCRIBED = "described"
SAY_IN_HISTORY = "in_history"


@dataclass(eq=False)
class ImageChat:
	"""An image: its description, and the questions about it. `history.History` keeps it.

	SceneTell keeps the image too, for an hour after its last use, and knows it by `imageId`,
	so a question sends only its words. The same image described with the same choices
	(`adult`, `language` and `length`) has the same id. `again` is "", or a token of the person's
	own request for a new description of an image that had one. `path` is the image's file,
	whose bytes are never kept here, and `sha256` tells whether the file still holds what was
	described. `data` is an image that never was a file, such as a picture of the screen. The
	history never has it.

	`title` is the `description` in a few words. Both are named as SceneTell's answer names
	them. `turns` holds each question and its answer, oldest first. `error`
	is the sentence that says why an image that failed has no description.
	"""

	name: str
	path: str = ""
	sha256: str = ""
	contentType: str = ""
	data: bytes = field(default=b"", repr=False)
	imageId: str = ""
	adult: bool = False
	language: str = ""
	length: str = SHORT
	again: str = ""
	turns: list[tuple[str, str]] = field(default_factory=list)
	title: str = ""
	description: str = ""
	state: str = DESCRIBED
	error: str = ""

	@property
	def pending(self) -> bool:
		"""Whether SceneTell may still answer about it."""
		return self.state in (WAITING, DESCRIBING)

	def load(self) -> bytes:
		"""The image's bytes, to describe. `sha256` notes them, to know them again. Background thread."""
		data = self._bytes()
		self.sha256 = hashlib.sha256(data).hexdigest()
		return data

	def read(self) -> bytes | None:
		"""The bytes that were described, or None if they aren't there any more. Background thread."""
		try:
			if self.path and os.path.getsize(self.path) > media.MAX_IMAGE_BYTES:
				return None
			data = self._bytes()
		except OSError:
			return None
		return data if hashlib.sha256(data).hexdigest() == self.sha256 else None

	def _bytes(self) -> bytes:
		if not self.path:
			return self.data
		with open(self.path, "rb") as f:
			return f.read()

	def take(self, answer: Mapping[str, Any]) -> None:
		"""Take its description from SceneTell's answer."""
		self.imageId = str(answer.get("image_id") or self.imageId)
		self.title = str(answer.get("title") or self.title)
		self.description = str(answer.get("description") or self.description)

	def recall(self, found: ImageChat) -> dict[str, Any]:
		"""Go on from what the history has of the same image. What to `take`, as if SceneTell had answered."""
		self.again, self.turns = found.again, found.turns
		return {"image_id": found.imageId, "title": found.title, "description": found.description}

	def fail(self, error: str) -> None:
		"""SceneTell did not describe it. `error` says why, in a sentence."""
		self.state = FAILED
		self.error = error


@dataclass(eq=False)
class Batch:
	"""The images of one press of a describe command, in order, the focused image first.

	A few of them are described at the same time, so `take`, `say` and `stop` are for any thread.
	"""

	images: list[ImageChat]
	# A sentence for after the descriptions, such as how many free ones are left.
	note: str = ""
	# The window that shows these images: DESCRIPTION, CONVERSATION, or "" for none.
	window: str = ""
	# Whether the description of one of them was read aloud.
	read: bool = False
	# Whether SceneTell described one of them now. The history had the others at once.
	new: bool = False
	# Whether what is said of an image starts with its name, because others are described meanwhile.
	named: bool = False
	# Something went wrong that would stop every image, so no more of them are sent.
	stopped: bool = False
	# Whether the history has every one that was described.
	kept: bool = True
	# How many free descriptions are left, or None. The fewest, because the answers come in any order.
	freeLeft: int | None = None
	# What is to be said once the window that is opening on these images can't cut it off.
	held: list[str] = field(default_factory=list)
	# Whether NVDA has come to their window, or no window is to wait for any more.
	opened: bool = False
	# When to stop waiting for NVDA to come to it, by `time.monotonic`.
	opensBy: float = math.inf

	def __post_init__(self) -> None:
		self.named = len(self.images) > 1
		self._lock = threading.Lock()
		# What is still to be said of each image, and how many of them, from the first, have had their turn.
		self._unsaid: list[list[str]] = [[] for _chat in self.images]
		self._reached = 0

	@property
	def described(self) -> list[ImageChat]:
		return [chat for chat in self.images if chat.state == DESCRIBED]

	@property
	def failed(self) -> bool:
		"""Whether none was described and none will be."""
		return all(chat.state == FAILED for chat in self.images)

	def start(self, behind: bool) -> None:
		"""The images are on their way. Unless they wait `behind` others, the first is described now.

		Call it before any window can open on them, so that no window says the first
		image is waiting for its turn when nothing is ahead of it.
		"""
		if not behind and self.images:
			self.images[0].state = DESCRIBING

	def take(self, chat: ImageChat, answer: Mapping[str, Any], read: bool) -> str:
		"""Add SceneTell's answer about `chat`, one of these images. What to read aloud, or "".

		That is its description, if the person has `read` on.
		"""
		chat.take(answer)
		left = answer.get("free_remaining")
		with self._lock:
			if isinstance(left, int):
				self.freeLeft = left if self.freeLeft is None else min(left, self.freeLeft)
			self.read = self.read or read
		return chat.description if read else ""

	def say(self, chat: ImageChat, text: str, speak: Callable[[str], None]) -> None:
		"""Say something of one image, after what there is to say of every image before it in the list.

		SceneTell can answer about a later image first. Then the text waits until each image
		before it has had its turn, which it has once this was called for it. With no text, it
		had its turn and there is nothing to say.
		"""
		with self._lock:
			self._unsaid[self.images.index(chat)].append(text)
			while self._reached < len(self._unsaid) and self._unsaid[self._reached]:
				self._reached += 1
			for texts in self._unsaid[: self._reached]:
				for ready in filter(None, texts):
					speak(ready)
				texts.clear()

	def showDescriptions(self, windowOn: bool) -> bool:
		"""Whether the description window opens on these images now that it may. It is noted in `window`.

		Not when the person has the window off, nor when every image has failed already:
		that was said, and a window would add nothing.
		"""
		self.window = DESCRIPTION if windowOn and not self.failed else ""
		return bool(self.window)

	def closed(self) -> None:
		"""The description window was closed. If it showed these images, no window shows them now."""
		if self.window == DESCRIPTION:
			self.window = ""

	def stop(self) -> bool:
		"""Send no more of these images. True the first time, so that the reason is said once."""
		with self._lock:
			first = not self.stopped
			self.stopped = True
			return first

	def end(self, error: str) -> None:
		"""No more answers will come. Every image still on its way fails, so no window waits on it."""
		for chat in self.images:
			if chat.pending:
				chat.fail(error)

	def closing(self) -> str:
		"""What to say once the images are described, so that a press always tells the person something.

		Nothing more if a description was read aloud. Otherwise that they are described, and
		where to find them when no window shows them. A window on images that the history had
		opens with their descriptions in it, so nothing has to be said of those.
		"""
		if not self.described or self.read:
			return SAY_NOTHING
		if not self.window:
			return SAY_IN_HISTORY
		return SAY_DESCRIBED if self.new else SAY_NOTHING

	@property
	def speakNote(self) -> bool:
		"""Whether the note is said aloud: when no description window shows it."""
		return bool(self.note) and self.window != DESCRIPTION


def batchOf(images: Iterable[ImageChat], adult: bool, language: str, length: str, windowOn: bool) -> Batch:
	"""The images of one press, in order, to describe with these choices. None is on its way yet."""
	batch = Batch(list(images), window=DESCRIPTION if windowOn else "")
	for chat in batch.images:
		chat.adult, chat.language, chat.length, chat.state = adult, language, length, WAITING
	return batch


@dataclass(eq=False)
class Press:
	"""A press of a describe command's key, which a second quick press turns into a conversation.

	What it describes is sent at once. Only the description window waits, for NVDA's
	double-press time: the window takes the focus, and NVDA+Alt+D works only in File
	Explorer, so a second press after the window opened would never be heard.

	Each method returns the window to open on the press's images now: DESCRIPTION,
	CONVERSATION, or "" for none yet. The description window then opens only if
	`Batch.showDescriptions` agrees. Only NVDA's main thread uses a press.
	"""

	# The images it asked for, once they are known and on their way.
	batch: Batch | None = None
	# A second press came: open the conversation about the image, not its descriptions.
	converse: bool = False
	# NVDA's double-press time has passed, so no second press can follow.
	settled: bool = False

	def ready(self, batch: Batch) -> str:
		"""Its images are known and on their way to SceneTell."""
		self.batch = batch
		if self.converse:
			batch.window = CONVERSATION
			return CONVERSATION
		return DESCRIPTION if self.settled else ""

	def again(self) -> str:
		"""A second quick press of the key. It sends nothing. It opens the conversation instead.

		A third press, or one after the double-press time, does nothing.
		"""
		if self.converse or self.settled:
			return ""
		self.converse = True
		if self.batch is None:
			return ""
		self.batch.window = CONVERSATION
		return CONVERSATION

	def settle(self) -> str:
		"""NVDA's double-press time has passed, so no second press can follow."""
		self.settled = True
		return DESCRIPTION if self.batch is not None and not self.converse else ""


def whenReady(batch: Batch, press: Press | None) -> str:
	"""The window to open now that a press's images are known, as `Press` returns it.

	From a menu `press` is None. No second press can follow, so the description window
	opens at once.
	"""
	return DESCRIPTION if press is None else press.ready(batch)


@dataclass(eq=False)
class Presses:
	"""The newest press of a describe command's key, the only one a second press can be for."""

	last: Press | None = None

	def first(self) -> Press:
		"""A first press of a describe command's key."""
		self.last = Press()
		return self.last

	def again(self) -> tuple[Batch | None, str]:
		"""A second quick press: the newest press's images, if known, and the window to open on them."""
		press = self.last
		if press is None:
			return None, ""
		window = press.again()
		return press.batch, window


def standIn(chat: ImageChat, waiting: str, describing: str) -> str:
	"""What stands in for a description that is not there: a sentence that says why not."""
	if chat.state == FAILED:
		return chat.error
	if chat.state == WAITING:
		return waiting
	if chat.state == DESCRIBING:
		return describing
	return ""


def listing(images: Iterable[ImageChat], missing: Callable[[ImageChat], str]) -> str:
	"""Each image's name and description, in order.

	Each is on a line of its own, with an empty line between images. An image with no
	description gets `missing`'s sentence, which is `standIn` with the words filled in.
	"""
	return "\n\n".join(f"{chat.name}\n{chat.description or missing(chat)}" for chat in images)


def samePlace(old: str, new: str, at: int) -> int:
	"""Where someone who is reading at `at` in a text belongs once `old` has become `new`.

	They stay with what they read, also when only the text before it has changed, as when an
	earlier image's description comes in after a later one's. If the text they are in has
	changed itself, they go to where the texts first differ.
	"""
	if old[:at] == new[:at]:
		return at
	start = len(os.path.commonprefix((old, new)))
	ending = len(os.path.commonprefix((old[start:][::-1], new[start:][::-1])))
	left = len(old) - at
	return len(new) - left if left <= ending else start


def copyText(images: Sequence[ImageChat]) -> str:
	"""What Copy puts on the clipboard: an image's description.

	Several images give each one's name first, as `listing` does, and leave out an image
	with nothing to copy.
	"""
	if len(images) == 1:
		return images[0].description
	return listing((chat for chat in images if chat.description), lambda chat: "")


class ImageGone(Exception):
	"""SceneTell has let an image go, and it isn't on this PC any more to give back."""


def ask(
	client: Client,
	chat: ImageChat,
	question: str,
	language: str,
	confirm: Callable[[], bool],
	describedAgain: Callable[[str], Any],
) -> dict[str, Any] | None:
	"""Ask SceneTell about an image, however long ago it was described. Background thread.

	SceneTell lets an image go an hour after its last use. Then the image, from its file,
	and the conversation go back first, which is free. If SceneTell won't take them, only
	describing the image again helps, and that is paid for. So `confirm` asks the person,
	and on their no, nothing is sent and the answer is None. On their yes, `describedAgain`
	hears the id the image had until then, to keep the new description.
	"""
	try:
		return client.askAboutImage(chat.imageId, question, language=language)
	except transport.HttpError as e:
		if e.code != "image_expired":
			raise
	data = chat.read()
	if data is None:
		raise ImageGone
	try:
		client.restoreImage(chat, data)
	except transport.HttpError as e:
		# SceneTell won't take this image back, or can't go on with its conversation.
		if e.status not in (400, 404):
			raise
		if not confirm():
			return None
		was = chat.imageId
		chat.take(client.describeImage(chat, data))
		describedAgain(was)
	return client.askAboutImage(chat.imageId, question, language=language)
