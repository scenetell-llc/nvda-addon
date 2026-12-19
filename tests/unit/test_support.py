"""core/support.py: support info, and what it keeps out."""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "addon", "globalPlugins", "sceneTell"))

from core import support  # noqa: E402

LOG = r"""end of an entry the tail started inside
INFO - core.main (21:09:07.463) - MainThread (36656):
NVDA starting
IO - speech.speech.speak (21:09:08.001) - MainThread (36656):
Speaking ['SceneTell: my secret document']
DEBUGWARNING - globalPlugins.sceneTell.explorer.selectedPaths (21:09:09.100) - MainThread (36656):
SceneTell: could not read Explorer's selection
Traceback (most recent call last):
  File "C:\Users\Someone\AppData\Roaming\nvda\addons\sceneTell\explorer.py", line 9, in selectedPaths
OSError: boom
ERROR - unhandled exception (21:09:10.000) - MainThread (36656):
SceneTell: watcher failed
INFO - globalPluginHandler.listPlugins (21:09:11.000) - MainThread (36656):
Loading plugin sceneTell
WARNING - gui.something (21:09:12.000) - MainThread (36656):
Not ours
"""


class LogEntriesTest(unittest.TestCase):
	def test_keeps_only_ours_and_never_speech(self) -> None:
		entries = support.logEntries(LOG)
		self.assertEqual(len(entries), 2)
		self.assertTrue(entries[0].startswith("DEBUGWARNING - globalPlugins.sceneTell.explorer"))
		self.assertIn("OSError: boom", entries[0])
		self.assertTrue(entries[1].startswith("ERROR - unhandled exception"))
		self.assertNotIn("secret", "".join(entries))
		self.assertNotIn("Not ours", "".join(entries))
		self.assertNotIn("Loading plugin", "".join(entries))

	def test_limit_keeps_the_newest(self) -> None:
		entries = support.logEntries(LOG, limit=1)
		self.assertEqual(len(entries), 1)
		self.assertIn("watcher failed", entries[0])

	def test_long_entries_keep_the_message_and_the_end(self) -> None:
		body = "\n".join(f"  line {i}" for i in range(50))
		text = (
			"ERROR - globalPlugins.sceneTell.app.x (01:02:03.004) - T (1):\n"
			f"SceneTell: failed\n{body}\nValueError: last\n"
		)
		(entry,) = support.logEntries(text, maxLines=8)
		lines = entry.splitlines()
		self.assertEqual(len(lines), 8)
		self.assertEqual(lines[1], "SceneTell: failed")
		self.assertEqual(lines[2], "  ...")
		self.assertEqual(lines[-1], "ValueError: last")


class TailTest(unittest.TestCase):
	def test_starts_at_a_whole_line(self) -> None:
		with tempfile.TemporaryDirectory() as folder:
			path = os.path.join(folder, "nvda.log")
			with open(path, "w", encoding="utf-8", newline="\n") as f:
				f.write("first line\nsecond line\nthird line\n")
			self.assertEqual(support.tail(path, 15), "third line\n")
			self.assertEqual(support.tail(path), "first line\nsecond line\nthird line\n")


class RedactTest(unittest.TestCase):
	def test_hides_the_user_folder_in_any_case(self) -> None:
		text = r'File "c:\Users\Someone\AppData\x.py" and C:\Users\Someone\Videos'
		self.assertEqual(
			support.redact(text, "C:\\Users\\Someone"),
			r'File "%USERPROFILE%\AppData\x.py" and %USERPROFILE%\Videos',
		)

	def test_too_short_a_home_is_left_alone(self) -> None:
		self.assertEqual(support.redact("C:\\x", "C:\\"), "C:\\x")


class ProblemsTest(unittest.TestCase):
	def test_keeps_the_last_few_with_the_error_type(self) -> None:
		problems = support.Problems(size=2)
		problems.note("one")
		problems.note("two", ValueError("bad value\nmore"))
		problems.note("three", OSError())
		lines = problems.lines()
		self.assertEqual(len(lines), 2)
		self.assertTrue(lines[0].endswith("two (ValueError: bad value)"))
		self.assertTrue(lines[1].endswith("three (OSError)"))


class ReportTest(unittest.TestCase):
	def test_report(self) -> None:
		text = support.report([("Add-on", "0.1.0")], [], [])
		self.assertIn("Add-on: 0.1.0", text)
		self.assertIn("Recent problems:\n  none", text)
		self.assertIn("From NVDA's log:\n  nothing from SceneTell", text)


if __name__ == "__main__":
	unittest.main()
