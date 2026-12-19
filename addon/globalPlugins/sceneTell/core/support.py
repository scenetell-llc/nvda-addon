"""Support info: what someone helping with the add-on needs to know, and nothing private.

No tokens, no account details, and no speech or keystrokes from NVDA's log, which can hold
whatever was on the screen. Paths in the user's own folder name the folder, not the user.
"""

from __future__ import annotations

import re
import threading
import time
from collections import deque
from collections.abc import Iterable

# The first line of each entry in NVDA's log, such as
# "ERROR - globalPlugins.sceneTell.watcher.Watcher._run (21:09:07.408) - SceneTell watcher (1234):".
_HEADER = re.compile(r"^(?P<level>[A-Z_]+) - (?P<where>.*?) \(\d\d:\d\d:\d\d\.\d+\)(?: - .*)?:$")

# Never IO, which is speech, braille and keys, nor DEBUG, which can include them too.
_LEVELS = {"INFO", "DEBUGWARNING", "WARNING", "ERROR", "CRITICAL"}


def _ours(where: str, firstLine: str) -> bool:
	return "sceneTell" in where or firstLine.startswith("SceneTell")


def logEntries(text: str, limit: int = 10, maxLines: int = 20) -> list[str]:
	"""The add-on's last entries in NVDA's log text, oldest first, each cut to `maxLines` lines."""
	entries: list[tuple[str, str, list[str]]] = []
	current: list[str] | None = None
	for line in text.splitlines():
		match = _HEADER.match(line)
		if match:
			current = [line]
			entries.append((match.group("level"), match.group("where"), current))
		elif current is not None:
			current.append(line)
		# Lines before the first header are the end of an entry the text started inside.
	ours = [
		lines
		for level, where, lines in entries
		if level in _LEVELS and _ours(where, lines[1] if len(lines) > 1 else "")
	]
	return ["\n".join(_cut(lines, maxLines)) for lines in ours[-limit:]]


def _cut(lines: list[str], maxLines: int) -> list[str]:
	"""The header, the message, and the end of a traceback, which says what went wrong."""
	if len(lines) <= maxLines:
		return lines
	return [*lines[:2], "  ...", *lines[-(maxLines - 3) :]]


def tail(path: str, nbytes: int = 1 << 20) -> str:
	"""The end of a text file, from the first whole line."""
	with open(path, "rb") as f:
		f.seek(0, 2)
		size = f.tell()
		f.seek(max(0, size - nbytes))
		data = f.read()
	text = data.decode("utf-8", errors="replace")
	if size > nbytes:
		text = text.split("\n", 1)[-1]
	return text


def redact(text: str, home: str) -> str:
	"""Name the user's own folder, wherever it appears, as %USERPROFILE%."""
	home = home.rstrip("\\/")
	if len(home) < 4:
		return text
	return re.sub(re.escape(home), "%USERPROFILE%", text, flags=re.IGNORECASE)


class Problems:
	"""The last few failures, kept whatever NVDA's log level, which by default leaves most of them out."""

	def __init__(self, size: int = 20) -> None:
		self._items: deque[str] = deque(maxlen=size)
		self._lock = threading.Lock()

	def note(self, message: str, error: BaseException | None = None) -> None:
		line = f"{time.strftime('%H:%M:%S')} {message}"
		if error is not None:
			detail = str(error).strip().splitlines()
			line += f" ({type(error).__name__}{': ' + detail[0][:300] if detail else ''})"
		with self._lock:
			self._items.append(line)

	def lines(self) -> list[str]:
		with self._lock:
			return list(self._items)


def report(fields: Iterable[tuple[str, str]], problems: list[str], entries: list[str]) -> str:
	"""The text to paste into a message to SceneTell's support."""
	out = ["SceneTell for NVDA, support info", ""]
	out += [f"{name}: {value}" for name, value in fields]
	out += ["", "Recent problems:"]
	out += [f"  {line}" for line in problems] or ["  none"]
	out += ["", "From NVDA's log:"]
	if entries:
		for entry in entries:
			out += [f"  {line}" for line in entry.splitlines()]
	else:
		out.append("  nothing from SceneTell")
	return "\n".join(out) + "\n"
