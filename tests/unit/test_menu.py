"""plugin.py: the SceneTell menu, its letters, and the names of the commands.

The letters work as keys after NVDA+Alt+A, so they are tested as what people press.
NVDA and wx are stand-ins here. The menu is the real one, built as NVDA builds it.

A build can hold image descriptions back (`features.IMAGES`). plugin.py decides what it
offers as it is imported, so it is imported here twice: as a build with images has it,
and as one without.
"""

from __future__ import annotations

import builtins
import importlib
import os
import re
import sys
import types
import unittest
from collections.abc import Callable, Iterator
from typing import Any
from unittest import mock

ADDON = os.path.join(os.path.dirname(__file__), "..", "..", "addon", "globalPlugins", "sceneTell")

# The whole menu: each item's label, and a submenu's items. None is the separator.
MENU: list[tuple[str, list[str] | None] | None] = [
	("&New job...", None),
	("&Jobs and downloads...", None),
	(
		"&Videos",
		[
			"&Describe video...",
			"&New job from a link, on the website",
			"&Price check",
			"&Check for finished jobs now",
		],
	),
	(
		"&Images",
		[
			"Describe &file...",
			"Describe &screen",
			"Describe &navigator object",
			"Describe &clipboard",
			"&Ask about last image...",
			"&History...",
		],
	),
	("&Status", None),
	None,
	(
		"&Account",
		[
			"Sign &in...",
			"&Settings...",
			"&Redeem coupon...",
			"&Copy referral link",
			"Open SceneTell's &website",
		],
	),
	("&Help", ["&User guide", "&What's new", "&Copy support info"]),
]

# A build without images has no Images submenu, and everything else as it is.
MENU_WITHOUT_IMAGES = [entry for entry in MENU if entry is None or entry[0] != "&Images"]

# The commands that are about images, which a build without images does not have.
IMAGE_SCRIPTS = {
	"script_askAboutImage",
	"script_describeClipboard",
	"script_describeImage",
	"script_describeNavigator",
	"script_describeScreen",
	"script_recentImages",
}

# NVDA keeps a person's own keys by these names, so none of them may ever change.
SCRIPTS = {
	"script_account",
	"script_askAboutImage",
	"script_checkNow",
	"script_copyReferralLink",
	"script_copySupportInfo",
	"script_describeClipboard",
	"script_describeImage",
	"script_describeNavigator",
	"script_describeScreen",
	"script_describeSelection",
	"script_describeVideos",
	"script_menu",
	"script_newJob",
	"script_newJobFromLink",
	"script_openSettings",
	"script_openWebsite",
	"script_priceCheck",
	"script_recentImages",
	"script_redeemCoupon",
	"script_reportUploads",
	"script_showJobs",
	"script_status",
	"script_whatsNew",
}

patches: list[Any] = []
# plugin.py as a build with images has it, and as a build without them has it.
plugin: Any = None
videoOnly: Any = None


def accessKey(label: str) -> str:
	"""The letter a label is chosen by, in upper case, or "" if it has none."""
	found = re.search("&([^&])", label.replace("&&", ""))
	return found.group(1).upper() if found else ""


class Item:
	def __init__(self, label: str, submenu: Menu | None = None) -> None:
		self.label = label
		self.submenu = submenu
		self.enabled = True
		self.choose: Callable[[], None] = lambda: None

	def SetItemLabel(self, label: str) -> None:
		self.label = label

	def Enable(self, enable: bool = True) -> None:
		self.enabled = enable


class Menu:
	"""A wx.Menu, as far as the plugin uses one."""

	def __init__(self) -> None:
		self.items: list[Item | None] = []

	def Append(self, itemId: int, label: str) -> Item:
		self.items.append(item := Item(label))
		return item

	def AppendSubMenu(self, submenu: Menu, label: str) -> Item:
		self.items.append(item := Item(label, submenu))
		return item

	def AppendSeparator(self) -> None:
		self.items.append(None)

	def shape(self) -> list[tuple[str, list[str] | None] | None]:
		"""The menu as `MENU` writes it."""
		return [
			item
			and (item.label, item.submenu and [sub.label for sub in item.submenu.items if sub is not None])
			for item in self.items
		]

	def menus(self, name: str = "SceneTell") -> Iterator[tuple[str, list[str]]]:
		"""This menu and each one inside it, with its items' labels."""
		yield name, [item.label for item in self.items if item is not None]
		for item in self.items:
			if item is not None and item.submenu is not None:
				yield from item.submenu.menus(item.label)

	def find(self, *path: str) -> Item:
		"""The item with these labels, without their access keys, from the top."""
		[item] = [i for i in self.items if i is not None and i.label.replace("&", "") == path[0]]
		if len(path) == 1:
			return item
		assert item.submenu is not None
		return item.submenu.find(*path[1:])


class Tray:
	"""NVDA's tray icon, which gets a chosen item's event."""

	def __init__(self) -> None:
		self.toolsMenu = Menu()

	def Bind(self, event: Any, handler: Callable[[Any], None], item: Item) -> None:
		item.choose = lambda: handler(None)


def script(**about: Any) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
	"""NVDA's decorator for a command, keeping what it was told about it."""

	def mark(function: Callable[..., Any]) -> Callable[..., Any]:
		function.about = about  # type: ignore[attr-defined]
		return function

	return mark


def load(images: bool) -> Any:
	"""plugin.py, imported anew for a build with images or for one without."""
	sys.modules["sceneTell.features"] = types.SimpleNamespace(IMAGES=images)  # type: ignore[assignment]
	sys.modules.pop("sceneTell.plugin", None)
	return importlib.import_module("sceneTell.plugin")


def scripts(module: Any) -> dict[str, Any]:
	"""The commands a build has in Input Gestures."""
	return {name: value for name, value in vars(module.GlobalPlugin).items() if name.startswith("script_")}


def setUpModule() -> None:
	"""Import plugin.py as NVDA does, as part of a package, with the stand-ins in place."""
	global plugin, videoOnly
	package = types.ModuleType("sceneTell")
	package.__path__ = [os.path.abspath(ADDON)]  # type: ignore[attr-defined]
	modules: dict[str, Any] = {"sceneTell": package}
	modules |= {name: mock.MagicMock() for name in ("addonHandler", "gui", "gui.settingsDialogs", "winUser")}
	modules |= {f"sceneTell.{name}": mock.MagicMock() for name in ("feedback", "settings", "app", "ui")}
	modules["wx"] = types.SimpleNamespace(
		Menu=Menu, ID_ANY=-1, EVT_MENU=object(), CallAfter=lambda function, *args: function(*args)
	)
	modules["globalPluginHandler"] = types.SimpleNamespace(GlobalPlugin=object)
	modules["inputCore"] = types.SimpleNamespace(normalizeGestureIdentifier=lambda gesture: gesture)
	modules["scriptHandler"] = types.SimpleNamespace(script=script, getLastScriptRepeatCount=lambda: 0)
	patches.append(mock.patch.dict(sys.modules, modules))
	patches.append(mock.patch.object(builtins, "_", lambda text: text, create=True))
	for patch in patches:
		patch.start()
	plugin = load(images=True)
	videoOnly = load(images=False)


def tearDownModule() -> None:
	while patches:
		patches.pop().stop()


def build(test: Any, module: Any) -> None:
	"""Give a test the plugin of this build, with its menus built and a stand-in for the app."""
	test.tray = Tray()
	test.app = mock.Mock(signedIn=False)
	sys.modules["sceneTell.ui"].mainFrame = lambda: types.SimpleNamespace(sysTrayIcon=test.tray)
	sys.modules["sceneTell.app"].get = lambda: test.app
	sys.modules["gui"].mainFrame.prevFocus = "focus before NVDA's menu"
	test.plugin = module.GlobalPlugin.__new__(module.GlobalPlugin)
	test.plugin._accountItems = []
	test.plugin._docPath = "guide.html"
	test.plugin._popupWhere = "where the key was pressed"
	test.plugin._popupNavigator = "navigator"
	test.plugin._buildMenus()
	# The menu for NVDA+Alt+A, and the same one in NVDA's Tools menu.
	test.menu = test.plugin._popupMenu
	test.tools = test.plugin._toolsMenu


class MenuTests(unittest.TestCase):
	"""The menu of a build with images."""

	menu: Menu
	tools: Menu

	def setUp(self) -> None:
		build(self, plugin)

	def test_the_menu_is_short_with_a_submenu_for_each_kind_of_thing(self) -> None:
		self.assertEqual(self.menu.shape(), MENU)
		self.assertEqual(self.tools.shape(), MENU)
		[item] = self.tray.toolsMenu.items
		assert item is not None
		self.assertEqual((item.label, item.submenu), ("Scene&Tell", self.tools))

	def test_every_item_has_a_letter_and_no_menu_has_one_twice(self) -> None:
		for name, labels in self.menu.menus():
			keys = [accessKey(label) for label in labels]
			with self.subTest(menu=name):
				self.assertNotIn("", keys, f"an item without a letter among {labels}")
				self.assertEqual(len(keys), len(set(keys)), f"a letter twice among {labels}")

	def test_a_letter_starts_a_word_of_its_label(self) -> None:
		"""The first word, or the word that tells the item apart. Never a letter from inside a word."""
		for _name, labels in self.menu.menus():
			for label in labels:
				with self.subTest(label=label):
					self.assertRegex(label, r"(^| )&\w")

	def test_each_item_does_what_its_command_does(self) -> None:
		where, navigator = "where the key was pressed", "navigator"
		for path, call in (
			(("New job...",), mock.call.describeVideos(where, quick=False)),
			(("Jobs and downloads...",), mock.call.openJobs()),
			(("Videos", "Describe video..."), mock.call.describeVideos(where, quick=True)),
			(("Videos", "New job from a link, on the website"), mock.call.openOnWeb("new")),
			(("Videos", "Price check"), mock.call.priceCheck(where)),
			(("Videos", "Check for finished jobs now"), mock.call.checkNow()),
			(("Images", "Describe file..."), mock.call.describeImage(where)),
			# The navigator here is no window, so the screen is the one NVDA's focus is on.
			(("Images", "Describe screen"), mock.call.describeScreen(None)),
			(("Images", "Describe navigator object"), mock.call.describeNavigator(navigator)),
			(("Images", "Describe clipboard"), mock.call.describeClipboard()),
			(("Images", "Ask about last image..."), mock.call.openImageQuestion()),
			(("Images", "History..."), mock.call.openImageHistory()),
			(("Status",), mock.call.status()),
			(("Account", "Sign in..."), mock.call.toggleAccount()),
			(("Account", "Redeem coupon..."), mock.call.openCoupon()),
			(("Account", "Copy referral link"), mock.call.copyReferralLink()),
			(("Account", "Open SceneTell's website"), mock.call.openOnWeb()),
			(("Help", "What's new"), mock.call.whatsNew()),
			(("Help", "Copy support info"), mock.call.copySupportInfo()),
		):
			with self.subTest(item=path):
				self.app.reset_mock()
				self.menu.find(*path).choose()
				self.assertEqual(self.app.mock_calls, [call])

	def test_from_nvdas_own_menu_nothing_is_selected_and_the_navigator_is_the_last_focus(self) -> None:
		self.tools.find("Videos", "Describe video...").choose()
		self.tools.find("Images", "Describe navigator object").choose()
		self.assertEqual(
			self.app.mock_calls,
			[
				mock.call.describeVideos(None, quick=True),
				mock.call.describeNavigator("focus before NVDA's menu"),
			],
		)

	def test_the_account_item_reads_as_the_settings_panels_button_does(self) -> None:
		for menu in (self.menu, self.tools):
			self.assertEqual(menu.find("Account", "Sign in...").label, "Sign &in...")
		self.plugin._signInChanged(True)
		for menu in (self.menu, self.tools):
			self.assertEqual(menu.find("Account", "Sign out").label, "Sign &out")
			labels = dict(menu.menus())["&Account"]
			self.assertEqual(sorted(accessKey(label) for label in labels), ["C", "O", "R", "S", "W"])

	def test_the_user_guide_is_disabled_when_its_file_is_not_there(self) -> None:
		self.assertTrue(self.menu.find("Help", "User guide").enabled)
		self.plugin._docPath = ""
		self.plugin._accountItems = []
		self.plugin._buildMenus()
		self.assertFalse(self.plugin._popupMenu.find("Help", "User guide").enabled)
		self.assertTrue(self.plugin._popupMenu.find("Help", "Copy support info").enabled)


class WithoutImagesTests(unittest.TestCase):
	"""A build that holds image descriptions back: no menu for them, no command, and no word of them."""

	menu: Menu
	tools: Menu

	def setUp(self) -> None:
		build(self, videoOnly)

	def test_the_menu_has_no_images_and_everything_else(self) -> None:
		self.assertEqual(self.menu.shape(), MENU_WITHOUT_IMAGES)
		self.assertEqual(self.tools.shape(), MENU_WITHOUT_IMAGES)
		self.assertEqual(len(MENU_WITHOUT_IMAGES), len(MENU) - 1)

	def test_every_item_has_a_letter_and_no_menu_has_one_twice(self) -> None:
		for name, labels in self.menu.menus():
			keys = [accessKey(label) for label in labels]
			with self.subTest(menu=name):
				self.assertNotIn("", keys, f"an item without a letter among {labels}")
				self.assertEqual(len(keys), len(set(keys)), f"a letter twice among {labels}")

	def test_what_is_left_does_what_it_did(self) -> None:
		where = "where the key was pressed"
		for path, call in (
			(("New job...",), mock.call.describeVideos(where, quick=False)),
			(("Jobs and downloads...",), mock.call.openJobs()),
			(("Videos", "Describe video..."), mock.call.describeVideos(where, quick=True)),
			(("Videos", "Price check"), mock.call.priceCheck(where)),
			(("Status",), mock.call.status()),
			(("Help", "Copy support info"), mock.call.copySupportInfo()),
		):
			with self.subTest(item=path):
				self.app.reset_mock()
				self.menu.find(*path).choose()
				self.assertEqual(self.app.mock_calls, [call])

	def test_input_gestures_lists_no_command_about_images(self) -> None:
		self.assertEqual(set(scripts(videoOnly)), SCRIPTS - IMAGE_SCRIPTS)

	def test_no_command_speaks_of_images(self) -> None:
		for name, function in scripts(videoOnly).items():
			with self.subTest(script=name):
				self.assertNotIn("image", function.about["description"].lower())

	def test_the_two_keys_are_the_same(self) -> None:
		found = scripts(videoOnly)
		taken = {name: f.about["gesture"] for name, f in found.items() if "gesture" in f.about}
		self.assertEqual(taken, {"script_describeSelection": "kb:NVDA+alt+d", "script_menu": "kb:NVDA+alt+a"})
		self.assertIn("videos", found["script_describeSelection"].about["description"])


class ScriptTests(unittest.TestCase):
	def scripts(self) -> dict[str, Any]:
		return scripts(plugin)

	def test_no_command_was_renamed(self) -> None:
		self.assertLessEqual(SCRIPTS, set(self.scripts()), "NVDA would drop the keys people gave these")
		self.assertLessEqual(IMAGE_SCRIPTS, SCRIPTS)

	def test_every_command_says_what_it_does_in_input_gestures(self) -> None:
		for module in (plugin, videoOnly):
			for name, function in scripts(module).items():
				with self.subTest(script=name, images=module is plugin):
					self.assertTrue(function.about.get("description"))

	def test_only_two_keys_are_taken(self) -> None:
		taken = {name: f.about["gesture"] for name, f in self.scripts().items() if "gesture" in f.about}
		self.assertEqual(taken, {"script_describeSelection": "kb:NVDA+alt+d", "script_menu": "kb:NVDA+alt+a"})


if __name__ == "__main__":
	unittest.main()
