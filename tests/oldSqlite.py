"""Run the unit tests on an old SQLite, as an old Windows has one.

    uv run python tests/oldSqlite.py                                 downloads the old SQLite, and runs the tests on it
    uv run python tests/oldSqlite.py --dll <file> --version <x.y.z>  runs them on a SQLite that is at hand

The add-on uses the SQLite that comes with Windows (`core/sqlite.py`), so its version is
whatever that Windows has, and the tests otherwise only ever meet the newest. This
runs the whole unit test suite with another SQLite in the place of Windows' own: SQLite's
own build for 64-bit Windows of a version from 2014, which is older than Windows 10, and
so older than any SQLite that a Windows the add-on can run on ever had.

The download is checked against the SHA-256 written here before anything is taken out
of it. CI runs this. Run it on a PC of your own only if you are happy to load that file.
With `--dll`, nothing is downloaded: for a copy from a Windows you want to be sure of.
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.request
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# SQLite 3.8.5, of June 2014, as sqlite.org has it. Windows 10 came out in July 2015.
VERSION = "3.8.5"
URL = "https://www.sqlite.org/2014/sqlite-dll-win64-x64-3080500.zip"
SHA256 = "42d54d6fcb3efff9a16acd3eaf5ed3fd50695a2042ac347f1da248b95ef63a08"
MEMBER = "sqlite3.dll"

# The name the add-on asks Windows for.
WINDOWS_SQLITE = "winsqlite3.dll"
# The name the tests' SQLite is loaded under. Never "sqlite3.dll": that is the one Python's own `sqlite3`
# module asks Windows for, which test_history.py reads the files with, and Windows would hand it this one.
LOADED_AS = "sceneTellTestSqlite.dll"


def fetch(folder: str) -> str:
	"""Download the old SQLite into `folder`, and give the path of its DLL. Nothing is kept that fails the check."""
	request = urllib.request.Request(URL, headers={"User-Agent": "SceneTell-NVDA-tests"})
	with urllib.request.urlopen(request, timeout=60) as response:
		data = response.read()
	found = hashlib.sha256(data).hexdigest()
	if found != SHA256:
		raise SystemExit(f"{URL} is not the file this test was written for: its SHA-256 is {found}")
	archive = os.path.join(folder, "sqlite.zip")
	with open(archive, "wb") as f:
		f.write(data)
	dll = os.path.join(folder, LOADED_AS)
	with zipfile.ZipFile(archive) as z, z.open(MEMBER) as member, open(dll, "wb") as f:
		shutil.copyfileobj(member, f)
	return dll


def use(dll: str) -> None:
	"""From now on in this process, whoever asks for Windows' SQLite gets `dll`."""
	real = ctypes.WinDLL

	class Stand(real):  # type: ignore[misc, valid-type]
		def __init__(self, name: str | None = None, *args: object, **kwargs: object) -> None:
			if name == WINDOWS_SQLITE:
				super().__init__(dll)
			else:
				super().__init__(name, *args, **kwargs)  # type: ignore[arg-type]

	ctypes.WinDLL = Stand  # type: ignore[misc]


def runTests(dll: str, version: str) -> int:
	"""Run every unit test in this process on `dll`, having checked that it is the version expected."""
	use(dll)
	sys.path.insert(0, os.path.join(ROOT, "addon", "globalPlugins", "sceneTell"))
	from core import sqlite

	db = sqlite.Database(":memory:")
	try:
		[[found]] = db.run("SELECT sqlite_version()")
	finally:
		db.close()
	if found != version:
		print(f"FAIL: the tests would run on SQLite {found}, not on {version}")
		return 1
	print(f"Running the unit tests on SQLite {found}, from {dll}", flush=True)
	os.chdir(ROOT)
	program = unittest.main(module=None, argv=["unittest", "discover", "-s", "tests"], exit=False)
	result = program.result
	if result.testsRun == 0:
		print("FAIL: no test ran")
		return 1
	return 0 if result.wasSuccessful() else 1


def main() -> int:
	parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
	parser.add_argument("--dll", help="a SQLite to run the tests on, in place of the download")
	parser.add_argument("--version", default=VERSION, help="the version that SQLite must say it is")
	parser.add_argument("--here", action="store_true", help=argparse.SUPPRESS)
	args = parser.parse_args()
	if args.here:
		return runTests(args.dll, args.version)
	# The tests run in a process of their own, which loads no other SQLite first.
	with tempfile.TemporaryDirectory(prefix="sceneTell-old-sqlite-") as folder:
		if args.dll:
			dll = shutil.copyfile(args.dll, os.path.join(folder, LOADED_AS))
		else:
			dll = fetch(folder)
		command = [
			sys.executable,
			os.path.abspath(__file__),
			"--here",
			"--dll",
			dll,
			"--version",
			args.version,
		]
		return subprocess.run(command, check=False).returncode


if __name__ == "__main__":
	sys.exit(main())
