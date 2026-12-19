"""Checks on the add-on's source as files, including the modules that import NVDA.

Most of the add-on can't be imported outside NVDA, so ruff and pyright are the only
other tools that read it, and neither compiles it. A file Python refuses to compile
stops the whole add-on from loading.
"""

from __future__ import annotations

import pathlib
import re
import unittest

REPOSITORY = pathlib.Path(__file__).resolve().parents[2]
ADDON = REPOSITORY / "addon"

# Anyone can read what is written here: see "What belongs here" in AGENTS.md. These are two
# slips that are easy to make.
PUBLIC_HOSTS = {"app.scenetell.ai", "www.scenetell.ai"}
SLIPS = {
	"another repository": re.compile(r"scenetell-llc/(?!nvda-addon\b)[\w.-]+"),
	"an issue or a pull request of another repository": re.compile(r"\b[\w.-]+/[\w.-]+#\d+"),
}
HOST = re.compile(r"\b[\w.-]+\.scenetell\.ai\b")
WRITTEN = ("addon", "docs", "tests", "tools", ".github")
KINDS = {".py", ".md", ".yml", ".yaml", ".toml", ".ini", ".txt", ".tpl"}


def sources() -> list[pathlib.Path]:
	return sorted(p for p in ADDON.rglob("*.py") if "__pycache__" not in p.parts)


class SourceTests(unittest.TestCase):
	def test_found_the_add_on(self) -> None:
		names = {p.name for p in sources()}
		self.assertIn("app.py", names)
		self.assertIn("plugin.py", names)

	def test_every_file_compiles(self) -> None:
		for path in sources():
			with self.subTest(path=str(path.relative_to(ADDON))):
				compile(path.read_bytes(), str(path), "exec", dont_inherit=True)

	def test_no_control_characters(self) -> None:
		allowed = {9, 10, 13}
		for path in sources():
			data = path.read_bytes()
			bad = [i for i, c in enumerate(data) if c < 32 and c not in allowed]
			with self.subTest(path=str(path.relative_to(ADDON))):
				self.assertEqual(bad, [], "control characters at byte offsets")


def written() -> list[pathlib.Path]:
	"""The files people wrote for this repository: its code, tests, tools, guide, notes and CI."""
	found = [p for p in REPOSITORY.iterdir() if p.is_file()]
	for folder in WRITTEN:
		found += [p for p in (REPOSITORY / folder).rglob("*") if p.is_file()]
	own = pathlib.Path(__file__).resolve()
	return sorted(
		p
		for p in found
		if p.suffix in KINDS and "__pycache__" not in p.parts and p != own and p.name != "COPYING.txt"
	)


class PublicTests(unittest.TestCase):
	"""Nothing here names what is not the add-on's to tell."""

	def test_found_what_is_written(self) -> None:
		names = {str(p.relative_to(REPOSITORY)).replace("\\", "/") for p in written()}
		for name in (
			"AGENTS.md",
			"docs/readme.md",
			"addon/globalPlugins/sceneTell/app.py",
			"tests/unit/test_app.py",
		):
			self.assertIn(name, names)

	def test_no_slip_of_the_easiest_kinds(self) -> None:
		for path in written():
			text = path.read_text(encoding="utf-8", errors="replace")
			with self.subTest(path=str(path.relative_to(REPOSITORY))):
				for what, slip in SLIPS.items():
					self.assertEqual(slip.findall(text), [], what)
				others = sorted(set(HOST.findall(text)) - PUBLIC_HOSTS)
				self.assertEqual(others, [], "a server other than the public one")

	def test_the_check_knows_a_slip_when_it_sees_one(self) -> None:
		owner = "scenetell-llc"
		for what, text in (
			("another repository", f"see {owner}/elsewhere for it"),
			("an issue or a pull request of another repository", f"as {owner}/nvda-addon#12 says"),
		):
			self.assertTrue(SLIPS[what].search(text), what)
		self.assertFalse(SLIPS["another repository"].search(f"https://github.com/{owner}/nvda-addon"))
		self.assertEqual(HOST.findall("at https://other.scenetell" + ".ai/x"), ["other.scenetell.ai"])


if __name__ == "__main__":
	unittest.main()
