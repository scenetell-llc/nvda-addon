"""Write the user guide and the changelog for what this build of the add-on offers.

    uv run python tools/makeGuide.py           writes readme.md and changelog.md
    uv run python tools/makeGuide.py --check   says which of them is out of date, and changes nothing

A feature can be held back from a release (`addon/globalPlugins/sceneTell/features.py`).
The user guide ships inside the add-on as its help page, and the changelog is the
release's notes, so neither may speak of a feature the build does not have. Both are
therefore written from sources under docs/, which say everything, with marks around
what belongs to a feature:

    <!-- images -->
    Only in a build with images.
    <!-- end -->
    <!-- no images -->
    Only in a build without them.
    <!-- end -->

A mark is a line of its own. The lines between a pair are kept or left out whole, and
the marks themselves never reach the file. Blocks do not nest.

Change docs/readme.md and docs/changelog.md, never readme.md and changelog.md, and run
this afterwards. `tests/unit/test_features.py` fails when the files and their sources
disagree.
"""

from __future__ import annotations

import argparse
import os
import runpy
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FEATURES = os.path.join(ROOT, "addon", "globalPlugins", "sceneTell", "features.py")

# Each source, and the file that is written from it.
FILES = {"docs/readme.md": "readme.md", "docs/changelog.md": "changelog.md"}

# The mark that opens a block: the feature it is about, and whether the block is for a build with it.
BLOCKS = {"<!-- images -->": ("IMAGES", True), "<!-- no images -->": ("IMAGES", False)}
END = "<!-- end -->"


def offered() -> dict[str, bool]:
	"""What the build offers, as features.py has it."""
	return {name: bool(value) for name, value in runpy.run_path(FEATURES).items() if name.isupper()}


def made(source: str, features: dict[str, bool], name: str = "the source") -> str:
	"""The text of `source` for a build with these features: its blocks kept or left out, and no marks."""
	out: list[str] = []
	keep, opened = True, 0
	for number, line in enumerate(source.splitlines(keepends=True), 1):
		mark = line.strip()
		if mark in BLOCKS:
			if opened:
				raise ValueError(f"{name}, line {number}: a block opens inside the one from line {opened}")
			feature, wanted = BLOCKS[mark]
			keep, opened = features[feature] is wanted, number
		elif mark == END:
			if not opened:
				raise ValueError(f"{name}, line {number}: a block ends that never opened")
			keep, opened = True, 0
		elif keep:
			out.append(line)
	if opened:
		raise ValueError(f"{name}: the block from line {opened} never ends")
	return "".join(out)


def notice(source: str) -> str:
	"""The first line of a written file, which a reader of the page never sees."""
	return f"<!-- Written by tools/makeGuide.py from {source}. Change that file, not this one. -->\n\n"


def texts(features: dict[str, bool] | None = None) -> dict[str, str]:
	"""Every written file's name, and what it should hold for these features, or for the build's own."""
	features = offered() if features is None else features
	out: dict[str, str] = {}
	for source, target in FILES.items():
		with open(os.path.join(ROOT, source), encoding="utf-8") as f:
			out[target] = notice(source) + made(f.read(), features, source)
	return out


def stale() -> list[str]:
	"""The written files that are not what their sources make for this build."""
	out: list[str] = []
	for target, text in texts().items():
		try:
			with open(os.path.join(ROOT, target), encoding="utf-8", newline="") as f:
				current = f.read()
		except OSError:
			current = ""
		if current != text:
			out.append(target)
	return out


def main() -> int:
	parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
	parser.add_argument(
		"--check", action="store_true", help="change nothing, and fail if a file is out of date"
	)
	if parser.parse_args().check:
		for target in (old := stale()):
			print(f"{target} is out of date. Run: uv run python tools/makeGuide.py")
		return 1 if old else 0
	for target, text in texts().items():
		with open(os.path.join(ROOT, target), "w", encoding="utf-8", newline="\n") as f:
			f.write(text)
		print(f"wrote {target}")
	return 0


if __name__ == "__main__":
	sys.exit(main())
