"""features.py: what a build offers, and everything that has to agree with it.

A feature that is held back must leave nothing behind that leads to it. The menu and
the commands are in test_menu.py, and NVDA+Alt+D in test_app.py. Here are the settings
panel, with stand-ins for NVDA and wx, and the user guide and the changelog, which
tools/makeGuide.py writes for what the build offers.
"""

from __future__ import annotations

import builtins
import importlib
import importlib.util
import os
import runpy
import sys
import types
import unittest
from typing import Any
from unittest import mock

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
ADDON = os.path.join(ROOT, "addon", "globalPlugins", "sceneTell")

# What the settings panel has for images, and the settings they save.
IMAGE_CONTROLS = {"imageLength", "imageWindow", "imageRead", "adult", "imageHistory", "deleteHistory"}
IMAGE_SETTINGS = {
	"imageLength": "long",
	"imageWindow": False,
	"imageRead": False,
	"imageAdult": True,
	"imageHistory": False,
}

patches: list[Any] = []
settings: Any = None
makeGuide: Any = None


def setUpModule() -> None:
	"""Import settings.py as NVDA does, as part of a package, with stand-ins for NVDA and wx."""
	global settings, makeGuide
	package = types.ModuleType("sceneTell")
	package.__path__ = [os.path.abspath(ADDON)]  # type: ignore[attr-defined]
	modules: dict[str, Any] = {"sceneTell": package}
	modules |= {name: mock.MagicMock() for name in ("addonHandler", "config", "wx", "gui")}
	modules |= {f"sceneTell.{name}": mock.MagicMock() for name in ("app", "ui")}
	modules["gui.settingsDialogs"] = types.SimpleNamespace(SettingsPanel=object)
	patches.append(mock.patch.dict(sys.modules, modules))
	patches.append(mock.patch.object(builtins, "_", lambda text: text, create=True))
	for patch in patches:
		patch.start()
	settings = importlib.import_module("sceneTell.settings")
	spec = importlib.util.spec_from_file_location("makeGuide", os.path.join(ROOT, "tools", "makeGuide.py"))
	assert spec is not None and spec.loader is not None
	makeGuide = importlib.util.module_from_spec(spec)
	spec.loader.exec_module(makeGuide)


def tearDownModule() -> None:
	while patches:
		patches.pop().stop()


class FeaturesTests(unittest.TestCase):
	def test_a_feature_is_there_or_it_is_not(self) -> None:
		found = {name: value for name, value in runpy.run_path(os.path.join(ADDON, "features.py")).items()}
		features = {name: value for name, value in found.items() if name.isupper()}
		self.assertEqual(set(features), {"IMAGES"})
		for name, value in features.items():
			self.assertIsInstance(value, bool, name)

	def test_the_file_imports_nothing_so_the_build_can_read_it(self) -> None:
		with open(os.path.join(ADDON, "features.py"), encoding="utf-8") as f:
			lines = [line for line in f if line.startswith(("import ", "from "))]
		self.assertEqual(lines, ["from __future__ import annotations\n"])

	def test_every_mark_in_the_guide_is_about_a_feature_there_is(self) -> None:
		offered = makeGuide.offered()
		for mark, (feature, _wanted) in makeGuide.BLOCKS.items():
			self.assertIn(feature, offered, mark)


class SettingsPanelTests(unittest.TestCase):
	"""The settings panel of a build with images, and of one without."""

	def panel(self, images: bool, signedIn: bool = True) -> tuple[Any, dict[str, Any]]:
		"""The panel as NVDA makes it, and the settings it reads and saves."""
		conf: dict[str, Any] = {
			"server": settings.DEFAULT_SERVER,
			"downloadFolder": "",
			"downloadKinds": [],
			**{name: mock.sentinel.unchanged for name in settings.CONFSPEC if name.startswith("image")},
			"imageLength": "short",
		}
		conf = {name: conf.get(name, True) for name in settings.CONFSPEC} | conf
		sys.modules["wx"].reset_mock()
		self.given: list[str] = []

		def control(*args: Any, **kwargs: Any) -> Any:
			"""What NVDA's helper gives back: each time a control of its own, or a helper for a group."""
			self.given += [value for value in (*args, *kwargs.values()) if isinstance(value, str)]
			made = mock.MagicMock()
			made.addItem.side_effect = made.addLabeledControl.side_effect = control
			return made

		settings.guiHelper.BoxSizerHelper.side_effect = control
		sys.modules["sceneTell.app"].get.return_value = mock.Mock(signedIn=signedIn)
		for patch in (
			mock.patch.object(settings.features, "IMAGES", images),
			mock.patch.object(settings, "conf", lambda: conf),
			mock.patch.object(settings, "systemDownloads", lambda: "C:\\Downloads"),
		):
			patch.start()
			self.addCleanup(patch.stop)
		panel = settings.SceneTellPanel()
		panel.makeSettings(mock.Mock())
		return panel, conf

	def labels(self) -> list[str]:
		"""Every label the panel gave a control, a group or a button."""
		found = list(self.given)
		for _name, args, kwargs in sys.modules["wx"].mock_calls:
			found += [value for value in (*args, *kwargs.values()) if isinstance(value, str)]
		return found

	def test_a_build_with_images_has_their_settings(self) -> None:
		panel, conf = self.panel(images=True)
		self.assertLessEqual(IMAGE_CONTROLS, set(vars(panel)))
		self.assertIn("Image descriptions", self.labels())
		panel.deleteHistory.Enable.assert_called_with(True)
		panel.folder.Value = ""
		panel.imageLength.Selection = 1
		panel.imageWindow.Value = panel.imageRead.Value = panel.imageHistory.Value = False
		panel.adult.Value = True
		panel.onSave()
		self.assertEqual({name: conf[name] for name in IMAGE_SETTINGS}, IMAGE_SETTINGS)

	def test_a_build_without_images_has_none_of_them(self) -> None:
		panel, conf = self.panel(images=False)
		self.assertEqual(IMAGE_CONTROLS & set(vars(panel)), set())
		labels = self.labels()
		self.assertTrue(labels, "the panel's labels were not found")
		for label in labels:
			self.assertNotIn("image", label.lower())
		# The rest of the panel is there, and follows the sign-in as ever.
		panel.jobDefaults.Enable.assert_called_with(True)
		self.assertIn("Sign &out", [panel.accountButton.Label])

	def test_saving_in_a_build_without_images_leaves_their_settings_as_they_were(self) -> None:
		"""A build without images leaves the image settings as they are, for a build that has them."""
		panel, conf = self.panel(images=False)
		conf |= IMAGE_SETTINGS
		panel.folder.Value = ""
		panel.onSave()
		self.assertEqual({name: conf[name] for name in IMAGE_SETTINGS}, IMAGE_SETTINGS)
		self.assertEqual(conf["watch"], panel.watch.Value)

	def test_the_panel_is_made_signed_out_too(self) -> None:
		for images in (True, False):
			with self.subTest(images=images):
				panel, _conf = self.panel(images=images, signedIn=False)
				self.assertEqual(panel.accountButton.Label, "Sign &in...")


class GuideTests(unittest.TestCase):
	"""The user guide and the changelog, written for what a build offers."""

	def test_a_block_is_kept_for_its_build_and_left_out_of_the_other(self) -> None:
		source = (
			"Always.\n"
			"<!-- images -->\nWith images.\n<!-- end -->\n"
			"<!-- no images -->\nWithout them.\n<!-- end -->\n"
			"Always too.\n"
		)
		self.assertEqual(makeGuide.made(source, {"IMAGES": True}), "Always.\nWith images.\nAlways too.\n")
		self.assertEqual(makeGuide.made(source, {"IMAGES": False}), "Always.\nWithout them.\nAlways too.\n")

	def test_a_mark_that_is_out_of_place_stops_the_tool(self) -> None:
		for name, source in (
			("a block inside a block", "<!-- images -->\n<!-- no images -->\n<!-- end -->\n<!-- end -->\n"),
			("an end with no block", "Text.\n<!-- end -->\n"),
			("a block that never ends", "<!-- images -->\nText.\n"),
		):
			with self.subTest(name), self.assertRaises(ValueError):
				makeGuide.made(source, {"IMAGES": True})

	def test_the_guide_and_the_changelog_are_the_ones_for_this_build(self) -> None:
		self.assertEqual(
			makeGuide.stale(),
			[],
			"readme.md or changelog.md is not what docs/ makes for features.py. "
			"Run: uv run python tools/makeGuide.py",
		)

	def test_no_mark_reaches_a_page(self) -> None:
		for images in (True, False):
			for name, text in makeGuide.texts({"IMAGES": images}).items():
				with self.subTest(file=name, images=images):
					for mark in (*makeGuide.BLOCKS, makeGuide.END):
						self.assertNotIn(mark, text)
					self.assertNotIn("\n\n\n", text, "a block that was left out left a gap")

	def test_without_images_neither_page_has_a_word_of_them(self) -> None:
		for name, text in makeGuide.texts({"IMAGES": False}).items():
			with self.subTest(file=name):
				for word in ("image", "navigator object", "describe screen", "describe clipboard"):
					self.assertNotIn(word, text.lower())

	def test_with_images_the_guide_has_their_sections_and_the_menu(self) -> None:
		texts = makeGuide.texts({"IMAGES": True})
		for expected in (
			"## Describing images\n",
			"## Image history\n",
			"- I: Images\n",
			"For images, you can",
		):
			self.assertIn(expected, texts["readme.md"])
		self.assertIn("History, in the Images submenu", texts["changelog.md"])

	def test_both_guides_keep_everything_else(self) -> None:
		for images in (True, False):
			guide = makeGuide.texts({"IMAGES": images})["readme.md"]
			with self.subTest(images=images):
				for heading in (
					"# SceneTell for NVDA\n",
					"## Getting started\n",
					"## Describing videos\n",
					"## Your account\n",
					"## Keys\n",
					"## Settings\n",
					"## When the add-on is out of date\n",
					"## Privacy and security\n",
					"## Getting help\n",
				):
					self.assertEqual(guide.count(heading), 1, heading)
				self.assertIn("NVDA+Alt+D", guide)


if __name__ == "__main__":
	unittest.main()
