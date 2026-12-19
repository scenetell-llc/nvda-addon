"""Access keys: each once in a window, and the same command by the same key everywhere.

The windows need NVDA and wx, so this reads their labels from the source instead, as
`test_source` does: every `_("...")` with an `&` in a window's class, or in the function
that asks a question. The load test in `tests/nvda` checks the real controls.

AGENTS.md has the rules, under "Menus and access keys".
"""

from __future__ import annotations

import ast
import pathlib
import re
import unittest

ADDON = pathlib.Path(__file__).resolve().parents[2] / "addon" / "globalPlugins" / "sceneTell"

# The settings that the New job form and the organization's defaults share, each made once.
JOB_SETTINGS = ("ui/jobSettings.py", "labels", "SettingsDialog")

# Each window, and each question with buttons of its own: its file, and the classes or functions with its labels.
# A window whose labels are in several files has a list of them. Add a window here when it is made. A menu's
# letters are checked in `test_menu`.
WINDOWS: dict[str, tuple[str, ...] | list[tuple[str, ...]]] = {
	"the image description window": ("ui/imageDescription.py", "ImageDescriptionDialog"),
	"the image history window": ("ui/imageHistory.py", "ImageHistoryDialog"),
	"the image question window": ("ui/imageQuestion.py", "ImageQuestionDialog"),
	# The Download button's label is made outside the class, since it changes with the files checked.
	"the Jobs and downloads window": ("ui/jobsDialog.py", "JobsDialog", "downloadLabel"),
	"the job details window": ("ui/jobDetails.py", "JobDetailsDialog"),
	"the revision window": ("ui/revision.py", "RevisionDialog"),
	"the sign-in window": ("ui/signIn.py", "SignInDialog"),
	"the coupon window": ("ui/coupon.py", "CouponDialog"),
	"the settings panel": ("settings.py", "SceneTellPanel"),
	"the sign-out question": ("app.py", "signOut"),
	"the delete image history question": ("app.py", "deleteHistory"),
	"the describe again question": ("app.py", "_confirmDescribeAgain"),
	"the SceneTell menu's account item": ("plugin.py", "_accountLabel"),
	# The quick window and the New job form share the labels that are made outside their classes.
	"the quick window for a video": ("ui/submitDialogs.py", "QuickDialog", "anywayLabel", "buyLabel"),
	"the New job form": [
		("ui/submitDialogs.py", "FormDialog", "filesLabel", "anywayLabel", "buyLabel"),
		JOB_SETTINGS,
	],
	"the defaults for new jobs": [("ui/jobDefaults.py", "DefaultsDialog"), JOB_SETTINGS],
	"the defaults for new jobs, to read": ("ui/jobDefaults.py", "DefaultsListDialog"),
}

# Labels that one control has at different times, so they are never there together.
ALTERNATES = [
	{"&Description:", "&Descriptions:"},
	{"Sign &in...", "Sign &out"},
	{"&Play sample", "Sto&p sample"},
	{"Video &file:", "Video &files:"},
	{"Upload this video any&way", "Upload these videos any&way"},
	{"&Upload", "&Upload and describe"},
]

# NVDA's settings window has these for its Categories list and its Apply button, around every panel.
NVDA_SETTINGS_KEYS = {"C", "A"}

# A label that starts with one of these words has this key, in every window. Filter has L and not its
# first letter, because the Jobs and downloads window gives F to Files, and the image history I to Images.
COMMANDS = {"Ask": "A", "Copy": "C", "Filter": "L", "Refresh": "R"}


def accessKey(label: str) -> str:
	"""The letter a label is chosen by, in upper case, or "" if it has none."""
	found = re.search("&([^&])", label.replace("&&", ""))
	return found.group(1).upper() if found else ""


def labels(file: str, *names: str) -> list[str]:
	"""The translated strings with an access key in a file's classes or functions of those names."""
	tree = ast.parse((ADDON / file).read_text(encoding="utf-8"))
	found: list[str] = []
	for name in names:
		[inside] = [
			node
			for node in ast.walk(tree)
			if isinstance(node, (ast.ClassDef, ast.FunctionDef)) and node.name == name
		]
		for node in ast.walk(inside):
			if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "_"):
				continue
			[text] = node.args
			if isinstance(text, ast.Constant) and isinstance(text.value, str) and accessKey(text.value):
				found.append(text.value)
	return found


def windowLabels(where: tuple[str, ...] | list[tuple[str, ...]]) -> list[str]:
	"""A window's labels, from each file that has some of them."""
	places = where if isinstance(where, list) else [where]
	return [label for place in places for label in labels(*place)]


def together(found: list[str]) -> list[list[str]]:
	"""A window's labels, with those that are never there together as one."""
	groups = [[label for label in found if label in group] for group in ALTERNATES]
	alone = [[label] for label in found if not any(label in group for group in ALTERNATES)]
	return [group for group in groups if group] + alone


class AccessKeyTests(unittest.TestCase):
	def windows(self) -> dict[str, list[str]]:
		return {window: windowLabels(where) for window, where in WINDOWS.items()}

	def test_found_the_labels(self) -> None:
		for window, found in self.windows().items():
			with self.subTest(window=window):
				self.assertTrue(found)
		self.assertIn("&Copy", self.windows()["the image description window"])
		self.assertEqual(len(self.windows()["the settings panel"]), 21)
		self.assertEqual(len(self.windows()["the New job form"]), 23)
		self.assertEqual(len(self.windows()["the Jobs and downloads window"]), 15)
		self.assertIn("&Download", self.windows()["the Jobs and downloads window"])

	def test_no_window_has_a_key_twice(self) -> None:
		for window, found in self.windows().items():
			users: dict[str, list[list[str]]] = {}
			for group in together(found):
				for key in {accessKey(label) for label in group}:
					users.setdefault(key, []).append(group)
			with self.subTest(window=window):
				self.assertEqual({key: groups for key, groups in users.items() if len(groups) > 1}, {})

	def test_the_settings_panel_leaves_nvdas_own_keys_alone(self) -> None:
		keys = {accessKey(label) for label in self.windows()["the settings panel"]}
		self.assertEqual(keys & NVDA_SETTINGS_KEYS, set())

	def test_the_same_words_have_the_same_key_everywhere(self) -> None:
		keys: dict[str, set[str]] = {}
		for found in self.windows().values():
			for label in found:
				keys.setdefault(label.replace("&", ""), set()).add(accessKey(label))
		self.assertEqual({words: key for words, key in keys.items() if len(key) > 1}, {})
		for words, key in (
			("Copy", "C"),
			("Ask a question...", "A"),
			("Delete", "D"),
			("Describe again", "G"),
			("Sign out", "O"),
		):
			with self.subTest(words=words):
				self.assertEqual(keys[words], {key})

	def test_a_command_has_its_key_wherever_it_is(self) -> None:
		seen: set[str] = set()
		for window, found in self.windows().items():
			for label in found:
				word = re.split(r"\W", label.replace("&", ""), maxsplit=1)[0]
				if word in COMMANDS:
					seen.add(word)
					with self.subTest(window=window, label=label):
						self.assertEqual(accessKey(label), COMMANDS[word])
		self.assertEqual(seen, set(COMMANDS))

	def test_filter_is_l_and_files_is_f(self) -> None:
		jobs = self.windows()["the Jobs and downloads window"]
		self.assertIn("Fi&lter by name:", jobs)
		self.assertIn("&Files:", jobs)
		self.assertIn("Files fro&m:", jobs)
		self.assertIn("Fi&lter:", self.windows()["the image history window"])

	def test_details_leaves_d_to_download_in_the_jobs_window(self) -> None:
		jobs = self.windows()["the Jobs and downloads window"]
		self.assertIn("D&etails", jobs)
		self.assertIn(
			"&Details:", self.windows()["the job details window"], "the box has D where it is alone"
		)

	def test_a_video_command_has_the_same_key_in_the_quick_window_and_the_form(self) -> None:
		quick, form = (
			set(self.windows()[window]) for window in ("the quick window for a video", "the New job form")
		)
		self.assertEqual(
			quick - form,
			{"&Customize...", "&Upload and describe"},
			"only what the form doesn't have is the quick window's alone",
		)
		# Browse chooses files in the settings panel too, and is B wherever it is.
		self.assertIn("&Browse...", form & set(self.windows()["the settings panel"]))

	def test_a_job_setting_has_the_same_key_in_the_form_and_in_the_defaults(self) -> None:
		form, defaults = (
			set(self.windows()[window]) for window in ("the New job form", "the defaults for new jobs")
		)
		self.assertEqual(
			form & defaults,
			{
				"&Language:",
				"&Voice:",
				"&Play sample",
				"Sto&p sample",
				"Description &instructions:",
				"Describing &over speech:",
				"&Audio download format:",
			},
		)
		self.assertEqual(defaults - form, {"&Save"})

	def test_deleting_the_whole_history_has_the_same_key_in_its_window_and_in_settings(self) -> None:
		window = [label for label in self.windows()["the image history window"] if "history" in label]
		panel = [label for label in self.windows()["the settings panel"] if label.startswith("Delete")]
		self.assertEqual((window, panel), (["Delete &history..."], ["Delete image &history..."]))


if __name__ == "__main__":
	unittest.main()
