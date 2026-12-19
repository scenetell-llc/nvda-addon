"""Load the built add-on the way NVDA does at startup, from NVDA's own source.

	python tests/nvda/loadInNvda.py <NVDA source folder> <NVDA program folder> <built .nvda-addon>

The source folder is NVDA's git checkout at a release tag. The program folder is that
same release as installed, or unpacked from its installer: it gives what the source
tree gets only from a build, such as NVDA's compiled helpers, liblouis and the
generated COM interfaces.

Run it with a Python that has NVDA's runtime packages, wxPython above all, at the
versions NVDA pins. It follows the order of NVDA's `core.main`: config, language, the
add-on handler finding the add-on in a throwaway config folder, the wx app, NVDA's GUI,
then the global plugin handler importing and creating our plugin. Then it builds the
SceneTell menu, the settings panel and the windows, and terminates the plugin.

Any exception, and any error NVDA logs, fails it. Unit tests can't reach this far,
because most of the add-on imports NVDA, and pyright reads code without running it.

Nothing here talks to a server or reads a real sign-in or image history: the credential
store is empty, sockets refuse to connect, and the image history is in the throwaway
config folder. It adds the release's compiled parts to the source
folder it is given, beside what is there and without replacing any of it, so give it
a checkout made for the purpose, as CI does.
"""

from __future__ import annotations

import dataclasses
import faulthandler
import logging
import os
import re
import shutil
import socket
import sys
import tempfile
import traceback
import zipfile
from typing import Any


class _Recorder(logging.Handler):
	"""Keeps every error NVDA logs, to fail on."""

	def __init__(self) -> None:
		super().__init__(logging.ERROR)
		self.records: list[logging.LogRecord] = []

	def emit(self, record: logging.LogRecord) -> None:
		self.records.append(record)


def _noNetwork() -> None:
	def refuse(*args: Any, **kwargs: Any) -> None:
		raise OSError("the load test makes no network connections")

	socket.socket.connect = refuse  # type: ignore[method-assign]
	socket.create_connection = refuse  # type: ignore[assignment]


def _step(name: str) -> None:
	print(f"- {name}", flush=True)


# The SceneTell menu's items, and what NVDA's settings window has around every panel:
# C for its Categories list and A for its Apply button.
MENU = ["New job...", "Jobs and downloads...", "Videos", "Images", "Status", "Account", "Help"]

# What only a build with images has (`features.IMAGES`): the menu's Images submenu, these commands
# in Input Gestures, and these controls in the settings panel.
IMAGE_SCRIPTS = [
	"script_askAboutImage",
	"script_describeClipboard",
	"script_describeImage",
	"script_describeNavigator",
	"script_describeScreen",
	"script_recentImages",
]
IMAGE_CONTROLS = ["adult", "deleteHistory", "imageHistory", "imageLength", "imageRead", "imageWindow"]
NVDA_SETTINGS_KEYS = "CA"


def _accessKey(label: str) -> str:
	"""The letter a label is chosen by, in upper case, or "" if it has none."""
	found = re.search("&([^&])", label.replace("&&", ""))
	return found.group(1).upper() if found else ""


def _checkKeys(window: Any, name: str, taken: str = "") -> None:
	"""No access key is there twice among a window's buttons, checkboxes and labels.

	`taken` are the keys of what is around it. Windows gives its own Close and Cancel
	buttons none.
	"""
	import wx

	users: dict[str, list[str]] = {key: ["NVDA's own"] for key in taken}

	def walk(parent: Any) -> None:
		for child in parent.GetChildren():
			if isinstance(child, (wx.Button, wx.CheckBox, wx.StaticText)):
				key = _accessKey(child.GetLabel())
				if key:
					users.setdefault(key, []).append(child.GetLabel())
			walk(child)

	walk(window)
	twice = {key: labels for key, labels in users.items() if len(labels) > 1}
	if twice:
		raise AssertionError(f"{name} has an access key twice: {twice}")


def _checkMenu(menu: Any, name: str = "the SceneTell menu") -> None:
	"""Every item of a menu has a letter, no letter is there twice, and the same goes for its submenus."""
	users: dict[str, list[str]] = {}
	for item in menu.GetMenuItems():
		if item.IsSeparator():
			continue
		users.setdefault(_accessKey(item.GetItemLabel()), []).append(item.GetItemLabel())
		if item.GetSubMenu():
			_checkMenu(item.GetSubMenu(), f"{name}'s {item.GetItemLabelText()} submenu")
	twice = {key: labels for key, labels in users.items() if len(labels) > 1 or not key}
	if twice:
		raise AssertionError(f"{name} has an item with no letter, or a letter twice: {twice}")


# Packages NVDA's build generates, which a source checkout lacks.
BUILT_PACKAGES = {"louis", "comInterfaces"}


def _buildProducts(nvdaSource: str, programDir: str) -> None:
	"""Give the source tree what only a build makes, from the same release's program folder."""
	libs = os.path.join(programDir, "lib")
	versions = [d for d in os.listdir(libs) if os.path.isdir(os.path.join(libs, d, "x64"))]
	if not versions:
		raise SystemExit(f"no versioned lib folder in {libs}")
	# An installed NVDA can keep the previous version's folder too: take the newest.
	newest = max(versions, key=lambda v: tuple(int(p) for p in v.split(".") if p.isdigit()))
	target = os.path.join(nvdaSource, "lib", "x64")
	os.makedirs(target, exist_ok=True)
	source = os.path.join(libs, newest, "x64")
	for name in os.listdir(source):
		if not os.path.exists(os.path.join(target, name)):
			shutil.copy2(os.path.join(source, name), target)
	# Only the packages a build generates. The rest of library.zip, third-party packages
	# included, comes from the source tree and this Python's own packages instead.
	# They are merged into the source tree's own folders for them, which hold only stubs,
	# and never overwrite a file the source has.
	with zipfile.ZipFile(os.path.join(programDir, "library.zip")) as z:
		for name in z.namelist():
			if name.split("/", 1)[0] in BUILT_PACKAGES and not name.endswith("/"):
				dest = os.path.join(nvdaSource, *name.split("/"))
				if not os.path.exists(dest) and not os.path.exists(dest[:-1]):
					z.extract(name, nvdaSource)
	os.add_dll_directory(programDir)
	os.environ["PATH"] = programDir + os.pathsep + os.environ.get("PATH", "")


def main(nvdaSource: str, programDir: str, bundle: str) -> int:
	# A crash in NVDA's or wx's own code would end this with nothing but an exit code. This has Python
	# say where every thread was.
	faulthandler.enable()
	nvdaSource = os.path.abspath(nvdaSource)
	_buildProducts(nvdaSource, os.path.abspath(programDir))
	configDir = tempfile.mkdtemp(prefix="sceneTell-load-")
	try:
		with zipfile.ZipFile(bundle) as z:
			z.extractall(os.path.join(configDir, "addons", "sceneTell"))
		return _run(nvdaSource, configDir)
	finally:
		shutil.rmtree(configDir, ignore_errors=True)


def _run(nvdaSource: str, configDir: str) -> int:
	_noNetwork()
	# Where the add-on keeps the image history.
	os.environ["LOCALAPPDATA"] = configDir
	sys.path.insert(0, nvdaSource)
	os.chdir(nvdaSource)

	import monkeyPatches.comtypesMonkeyPatches as comtypesPatches

	comtypesPatches.replace_check_version()
	comtypesPatches.appendComInterfacesToGenSearchPath()

	import globalVars

	globalVars.appDir = nvdaSource
	globalVars.appArgs.configPath = configDir
	globalVars.appArgs.disableAddons = False
	globalVars.appArgs.secure = False

	from logHandler import log

	recorder = _Recorder()
	log.addHandler(recorder)
	log.setLevel(logging.WARNING)

	_step("config")
	import config

	config.initialize()
	_step("language")
	import languageHandler

	languageHandler.setLanguage("en")

	# NVDA imports its modules in this order long before any plugin loads, as its own
	# unit tests do. Imported in another order, some of them import each other in a circle.
	_step("NVDA's core modules")
	import appModuleHandler

	appModuleHandler.initialize()
	import characterProcessing

	characterProcessing.initialize()
	import braille  # noqa: F401
	import speech  # noqa: F401

	_step("add-on handler")
	import addonHandler
	from addonStore import dataManager

	dataManager.initialize()
	addonHandler.initialize()
	running = [a.name for a in addonHandler.getRunningAddons()]
	if "sceneTell" not in running:
		print(f"FAIL: NVDA did not load the add-on. Running add-ons: {running}")
		blocked = [
			(a.name, a.minimumNVDAVersion, a.lastTestedNVDAVersion) for a in addonHandler.getAvailableAddons()
		]
		print(f"Available add-ons: {blocked}")
		return 1

	_step("wx app and NVDA's GUI")
	import wx

	app = wx.App(redirect=False)
	import gui

	gui.initialize()

	# A fresh machine: no sign-in stored, and nothing written to the real store.
	import importlib

	credstore = importlib.import_module("globalPlugins.sceneTell.core.credstore")
	credstore.read = lambda name: None
	credstore.write = lambda name, data: None
	credstore.delete = lambda name: None

	_step("global plugins")
	import globalPluginHandler

	globalPluginHandler.initialize()
	ours = [
		p
		for p in globalPluginHandler.runningPlugins
		if type(p).__module__.startswith("globalPlugins.sceneTell")
	]
	if not ours:
		print("FAIL: the global plugin handler did not create SceneTell's plugin")
		return 1
	plugin: Any = ours[0]
	# What the plugin left for NVDA's main loop to do, such as building its menus.
	for _ in range(5):
		app.ProcessPendingEvents()
		wx.SafeYield()

	images = bool(importlib.import_module("globalPlugins.sceneTell.features").IMAGES)
	_step("a build with images" if images else "a build without images")
	# NVDA lists a plugin's commands in Input Gestures by their names on its class.
	commands = [name for name in IMAGE_SCRIPTS if hasattr(type(plugin), name)]
	if commands != (IMAGE_SCRIPTS if images else []):
		print(f"FAIL: the build's commands about images are {commands}")
		return 1

	_step("the SceneTell menu")
	expected = [label for label in MENU if images or label != "Images"]
	for menu in (plugin._popupMenu, plugin._toolsMenu):
		labels = [item.GetItemLabelText() for item in menu.GetMenuItems() if not item.IsSeparator()]
		if labels != expected:
			print(f"FAIL: unexpected menu items: {labels}")
			return 1
		_checkMenu(menu)

	_step("the settings panel")
	settings = importlib.import_module("globalPlugins.sceneTell.settings")
	frame = wx.Frame(None)
	panel = settings.SceneTellPanel(frame)
	_checkKeys(panel, "the settings panel", NVDA_SETTINGS_KEYS)
	controls = [name for name in IMAGE_CONTROLS if hasattr(panel, name)]
	if controls != (IMAGE_CONTROLS if images else []):
		print(f"FAIL: the settings panel's controls about images are {controls}")
		return 1
	panel.onDiscard()

	_step("the windows")
	_buildWindows(importlib, frame)

	_step("the news page")
	_newsPage(importlib)

	_step("support info")
	if not _supportInfo(importlib, log, images):
		return 1

	_step("where the image history is kept")
	# NVDA run from its source is no installed copy, so it keeps the history as a portable copy does:
	# in its configuration folder, which here is the throwaway one.
	kept = importlib.import_module("globalPlugins.sceneTell.app").historyFolder()
	if kept != os.path.join(configDir, "sceneTell", "imageHistory"):
		print(f"FAIL: this copy of NVDA would keep the image history in {kept}")
		return 1

	_step("terminate: the plugins")
	globalPluginHandler.terminate()
	_step("terminate: the windows")
	frame.Destroy()
	wx.SafeYield()
	_step("terminate: wx")
	del app
	_step("terminated")

	errors = [r for r in recorder.records if r.levelno >= logging.ERROR]
	if errors:
		print(f"FAIL: NVDA logged {len(errors)} error(s):")
		for record in errors:
			print(f"  {record.getMessage()}")
			if record.exc_info:
				print("".join(traceback.format_exception(*record.exc_info)))
		return 1
	print("OK: NVDA loaded SceneTell, made its plugin, menus, settings and windows, and terminated it.")
	return 0


def _supportInfo(importlib: Any, log: Any, images: bool) -> bool:
	"""A problem is logged under its caller's name and kept, and the support info is built from NVDA."""
	feedback = importlib.import_module("globalPlugins.sceneTell.feedback")
	appModule = importlib.import_module("globalPlugins.sceneTell.app")
	seen: list[logging.LogRecord] = []
	catcher = logging.Handler(logging.WARNING)
	catcher.emit = seen.append  # type: ignore[method-assign]
	log.addHandler(catcher)
	try:
		raise ValueError("planted")
	except ValueError:
		feedback.problem("SceneTell: load test problem", level=logging.WARNING)
	finally:
		log.removeHandler(catcher)
	codepaths = [getattr(r, "codepath", "") for r in seen if "load test problem" in r.getMessage()]
	if not codepaths or "feedback" in codepaths[0]:
		print(f"FAIL: the problem was logged as coming from {codepaths}, not from its caller")
		return False
	text = appModule.get()._supportInfo()
	for expected in (
		"Add-on: ",
		"Image descriptions: in this build" if images else "Image descriptions: not in this build",
		"NVDA: ",
		"Windows: ",
		"Signed in: ",
		"load test problem (ValueError: planted)",
	):
		if expected not in text:
			print(f"FAIL: the support info lacks {expected!r}:\n{text}")
			return False
	return True


def _buildWindows(importlib: Any, parent: Any) -> None:
	"""Make each window from made-up data, as the app would after gathering it."""
	submit = importlib.import_module("globalPlugins.sceneTell.core.submit")
	submitDialogs = importlib.import_module("globalPlugins.sceneTell.ui.submitDialogs")
	jobsDialog = importlib.import_module("globalPlugins.sceneTell.ui.jobsDialog")

	class FakeApp:
		uploads: list[Any] = []

		def __getattr__(self, name: str) -> Any:
			return lambda *args, **kwargs: None

	video = submit.Video(os.path.join(tempfile.gettempdir(), "clip.mp4"), 1_000_000, 6.0)
	prep = submit.Preparation(
		videos=[video],
		quotes=[submit.Quote(costCredits=120, balanceCredits=1000, covered=True)],
		defaults={},
		features={},
		voices=[
			{"voice_id": v, "display_name": v.title(), "is_default": v == "wendell", "language": language}
			for language, names in (
				(_language("en", "English", "English", "wendell"), ("wendell", "ava")),
				(_language("es", "Spanish", "Español", "lucia"), ("mateo", "lucia")),
			)
			for v in names
		],
		maxUploadBytes=10_000_000_000,
	)
	quick = submitDialogs.QuickDialog(parent, FakeApp(), prep)
	_checkKeys(quick, "the quick window for a video")
	quick.Destroy()
	_useForm(submitDialogs.FormDialog(parent, FakeApp(), prep))
	_surfacedForm(importlib, submitDialogs, parent, FakeApp(), prep)
	_chooseVideos(importlib, submitDialogs, parent, FakeApp(), prep)
	_buildDefaultsWindows(importlib, parent, FakeApp(), prep)
	_buildRevisionWindows(importlib, parent, FakeApp())
	jobDetails = importlib.import_module("globalPlugins.sceneTell.ui.jobDetails")
	details = jobDetails.JobDetailsDialog(parent, "clip", "Latest run: Initial draft\nState: ready")
	if details.Title != "clip: details" or not details.text.Value.startswith("Latest run: Initial draft"):
		raise AssertionError(f"the job details window shows {details.Title!r} and {details.text.Value!r}")
	_checkKeys(details, "the job details window")
	details.Destroy()
	_buildJobsWindow(jobsDialog, parent, FakeApp())
	imageQuestion = importlib.import_module("globalPlugins.sceneTell.ui.imageQuestion")
	appModule = importlib.import_module("globalPlugins.sceneTell.app")
	chat = appModule.ImageChat(
		"sign.png",
		imageId="ab12",
		title="A red sign",
		description="A red sign on a post.",
		turns=[("What does it say?", "Stop.")],
	)
	question = imageQuestion.ImageQuestionDialog(parent, FakeApp(), chat)
	if "What does it say?" not in question.conversation.Value:
		raise AssertionError(f"the question window shows {question.conversation.Value!r}")
	_checkKeys(question, "the question window")
	# Ask has something to send only once a question is written.
	asks = [question.ask.IsEnabled()]
	question.question.Value = "And below it?"
	asks.append(question.ask.IsEnabled())
	if asks != [False, True]:
		raise AssertionError(f"with no question and with one, the question window's Ask is enabled: {asks}")
	question.Destroy()
	_buildHistoryWindow(importlib, parent, FakeApp(), chat)
	_buildDescriptionWindows(importlib, parent, FakeApp(), chat)
	_buildCouponWindow(importlib, parent, FakeApp())


def _buildCouponWindow(importlib: Any, parent: Any, fakeApp: Any) -> None:
	"""The coupon window. Redeem has something to send only while a code is written."""
	coupon = importlib.import_module("globalPlugins.sceneTell.ui.coupon")
	window = coupon.CouponDialog(parent, fakeApp)
	_checkKeys(window, "the coupon window")
	redeems = [window.redeem.IsEnabled()]
	for code in ("EXAMPLE-CODE", "  "):
		window.code.Value = code
		redeems.append(window.redeem.IsEnabled())
	if redeems != [False, True, False]:
		raise AssertionError(
			f"with no code, with one and with only spaces, the coupon window's Redeem is enabled: {redeems}"
		)
	window.Destroy()


def _newsPage(importlib: Any) -> None:
	"""What's new, with its dates as Windows writes them, once NVDA has cleaned it as it does before showing it.

	The window itself is NVDA's own, and is not opened here.
	"""
	import nh3

	appModule = importlib.import_module("globalPlugins.sceneTell.app")
	body = '<h3>Languages</h3>\n<p><a href="/frontend/billing">Plans</a></p>'
	posts = [{"announcement_id": "a", "published_at": "2026-12-12T20:04:00Z", "body_html": body}]
	page = nh3.clean(appModule.newsHtml(posts, "https://app.scenetell.ai"))
	heading = re.search("<h2>(.*?)</h2>", page)
	if heading is None or "2026" not in heading.group(1) or "T20:04" in heading.group(1):
		raise AssertionError(f"a post is not headed by its day and time as Windows writes them: {page!r}")
	for kept in ("<h3>Languages</h3>", 'href="https://app.scenetell.ai/frontend/billing"'):
		if kept not in page:
			raise AssertionError(f"the news page lacks {kept!r} once NVDA has cleaned it: {page!r}")


def _buildHistoryWindow(importlib: Any, parent: Any, fakeApp: Any, chat: Any) -> None:
	"""The image history window, on the add-on's own history with one image in it, and then emptied."""
	imageHistory = importlib.import_module("globalPlugins.sceneTell.ui.imageHistory")
	core = importlib.import_module("globalPlugins.sceneTell.core.history")
	path = core.savedPath("00000000-0000-4000-8000-00000000000a")
	if not path.startswith(os.environ["LOCALAPPDATA"]):
		raise AssertionError(f"the image history is not in the throwaway folder, but {path}")
	# The app's own is an account's, and nobody is signed in here.
	history = core.History(path, importlib.import_module("globalPlugins.sceneTell.app").App._historyProblem)
	history.add(chat)
	rows = imageHistory.read(history, "stop")
	window = imageHistory.ImageHistoryDialog(parent, fakeApp, rows, history.read(), history.broken)
	shown = (window.list.GetString(0), window.text.Value)
	if not shown[0].startswith("sign.png: A red sign, ") or "What does it say?" not in shown[1]:
		raise AssertionError(f"the image history window shows {shown!r}")
	_checkKeys(window, "the image history window")
	counted = (
		imageHistory.countText(1, 2, "stop"),
		imageHistory.countText(2, 2),
		imageHistory.countText(1, 1),
	)
	if counted != ("1 of 2 images shown.", "All 2 images shown.", "1 image shown."):
		raise AssertionError(f"the image history counts its images as {counted!r}")
	if not window.deleteAllButton.IsEnabled():
		raise AssertionError(
			"the image history window does not offer to delete a history with an image in it"
		)
	history.clear()
	if os.path.exists(path) or imageHistory.read(history):
		raise AssertionError("the image history is still there after it was deleted")
	window.emptied()
	shown = (window.list.GetString(0), window.text.Value)
	if shown != ("No images described yet.", "") or window.askButton.IsEnabled():
		raise AssertionError(f"the image history window shows {shown!r} once it is empty")
	if window.deleteAllButton.IsEnabled():
		raise AssertionError("the image history window offers to delete a history with nothing in it")
	window.Destroy()


def _language(code: str, name: str, nativeName: str, defaultVoice: str) -> dict[str, Any]:
	return {
		"language": code,
		"name": name,
		"native_name": nativeName,
		"beta": code != "en",
		"default_voice_id": defaultVoice,
	}


def _useForm(form: Any) -> None:
	"""The New job form's voices are the chosen language's, with its default voice selected."""
	_checkKeys(form, "the New job form")
	if form.hide.IsShown():
		raise AssertionError("the New job form asks not to be shown again, though it was asked for")
	shown = []
	for language in (0, 1, 2):
		if language:
			form.language.Selection = language
			form._onLanguage(None)
		shown.append((form.language.StringSelection, form.voice.Strings, form.voice.StringSelection))
	spanish = "Español (Spanish, beta)"
	if shown != [
		("English", ["Wendell", "Ava"], "Wendell"),
		(spanish, ["Mateo", "Lucia"], "Lucia"),
		(
			"All languages",
			["Wendell, English", "Ava, English", f"Mateo, {spanish}", f"Lucia, {spanish}"],
			f"Lucia, {spanish}",
		),
	]:
		raise AssertionError(f"the New job form lists {shown!r}")
	form.Destroy()


def _surfacedForm(importlib: Any, submitDialogs: Any, parent: Any, fakeApp: Any, prep: Any) -> None:
	"""The New job form as the quick command shows it: it says why it is there, and can be told not to come."""
	import wx

	conf = importlib.import_module("globalPlugins.sceneTell.settings").conf()
	before = bool(conf["newJobForm"])
	form = submitDialogs.FormDialog(parent, fakeApp, prep, surfaced=True)
	_checkKeys(form, "the New job form on the quick command")
	first = next(child for child in form.GetChildren() if isinstance(child, wx.StaticText))
	# The sentence is wrapped to the form's width.
	shown: Any = (" ".join(first.GetLabel().split()), form.hide.IsShown(), form.hide.Value)
	if shown != (submitDialogs.whyTheForm(), True, not before):
		raise AssertionError(f"the New job form on the quick command shows {shown!r}")
	try:
		for checked in (True, False):
			form.hide.Value = checked
			form._onHide(None)
			if bool(conf["newJobForm"]) is checked:
				raise AssertionError(
					f"Do not show this form again, at {checked}, left the setting at {checked}"
				)
	finally:
		conf["newJobForm"] = before
	form.Destroy()


def _buildDefaultsWindows(importlib: Any, parent: Any, fakeApp: Any, prep: Any) -> None:
	"""The organization's defaults for new jobs, for someone who may change them and for someone who may not."""
	jobDefaults = importlib.import_module("globalPlugins.sceneTell.ui.jobDefaults")
	saved = {"speech.voice": "lucia", "speech.overlap": "avoid", "output.audio_format": "mp3"}
	prep = dataclasses.replace(
		prep, videos=[], quotes=[], defaults=saved, features={"mp3_downloads": True}, hasPlan=True
	)
	window = jobDefaults.DefaultsDialog(parent, fakeApp, prep)
	_checkKeys(window, "the defaults for new jobs")
	shown: Any = (
		window.language.StringSelection,
		window.voice.StringSelection,
		window.overlap.StringSelection,
		window.format.StringSelection,
		window.save.IsEnabled(),
	)
	if shown != ("Español (Spanish, beta)", "Lucia", "Avoid", "MP3", False):
		raise AssertionError(f"the defaults for new jobs show {shown!r}")
	# One changed, and one put back to SceneTell's own, which clears it.
	window.overlap.Selection = 2
	window.format.Selection = 0
	window._settingChanged()
	changed = (window.unsaved(), window.save.IsEnabled())
	if changed != ({"speech.overlap": "talk_over", "output.audio_format": None}, True):
		raise AssertionError(f"the defaults for new jobs would save {changed!r}")
	window.Destroy()
	listed = jobDefaults.DefaultsListDialog(parent, dataclasses.replace(prep, canEditDefaults=False))
	_checkKeys(listed, "the defaults for new jobs, to read")
	text = listed.text.Value.split("\n")
	if text != [
		"Language: Español (Spanish, beta)",
		"Voice: Lucia",
		"Description instructions: None",
		"Describing over speech: Avoid",
		"Audio download format: MP3",
	]:
		raise AssertionError(f"the defaults for new jobs, to read, show {text!r}")
	listed.Destroy()


def _chooseVideos(importlib: Any, submitDialogs: Any, parent: Any, fakeApp: Any, prep: Any) -> None:
	"""The New job form with no video, and then on a video with tracks to choose and a job that may be of it."""
	submit = importlib.import_module("globalPlugins.sceneTell.core.submit")
	tracks = importlib.import_module("globalPlugins.sceneTell.core.tracks")
	form = submitDialogs.FormDialog(parent, fakeApp, dataclasses.replace(prep, videos=[], quotes=[]))
	shown: Any = (form.files.Value, form.upload.IsEnabled(), form.name.IsShown(), form.audioTrack.IsShown())
	if shown != ("", False, False, False):
		raise AssertionError(f"the New job form with no video shows {shown!r}")
	# What Browse leaves, once SceneTell has answered about the video.
	form._prep = dataclasses.replace(
		prep,
		tracks=tracks.Tracks(
			audio=(tracks.Track(0, "eng"), tracks.Track(1, "spa", "Castellano")),
			captions=(tracks.Track(0, "eng"), tracks.Track(1, "fre", text=False)),
		),
		duplicates=[submit.Duplicate("job", "Clip", "2026-12-01T12:00:00Z", notStarted=False)],
	)
	form._showVideos()
	shown = (
		form.files.Value,
		[label.split(":")[0] for label in form.audioTrack.Strings],
		list(form.captions.Strings),
		form.captionTrack.IsShown(),
		form.anyway.IsShown(),
		form.upload.IsEnabled(),
	)
	if shown != (
		"clip.mp4, 6 seconds",
		["Track 1", "Track 2"],
		["Off", "Choose a track"],
		False,
		True,
		False,
	):
		raise AssertionError(f"the New job form on a video shows {shown!r}")
	form.captions.Selection = 1
	form._onCaptions(None)
	# The first track is the only one with words, so the only one that can be read aloud.
	chosen = (form.captionTrack.IsShown(), len(form.captionTrack.Strings), form.asides.IsShown())
	if chosen != (True, 1, True):
		raise AssertionError(f"the New job form's choice of a caption track shows {chosen!r}")
	if form._trackParams() != {"source.captions": "track", "source.caption_track": "0"}:
		raise AssertionError(f"the New job form sends {form._trackParams()!r} for the tracks")
	form.Destroy()


def _buildRevisionWindows(importlib: Any, parent: Any, fakeApp: Any) -> None:
	"""The revision window in each of its shapes.

	The form, without and with a choice of run, says first what the revision will use.
	An organization without a plan gets no form, and neither does a job whose
	descriptions are all too old to revise.
	"""
	revision = importlib.import_module("globalPlugins.sceneTell.ui.revision")
	uses = "This uses 1 of your 3 revisions."
	form = revision.RevisionDialog(parent, fakeApp, "job", "clip", [("run", "Initial draft")], 3, uses)
	if form.notice.Label != uses or form.run is not None or form.text is None or form.send is None:
		raise AssertionError("the revision window for one run is not the form, with what it uses said first")
	if form.send.IsEnabled():
		raise AssertionError("the revision window's Send is there before anything is written")
	form.text.Value = "Call the dog Biscuit."
	if not form.send.IsEnabled():
		raise AssertionError("the revision window's Send is not there once something is written")
	_checkKeys(form, "the revision window")
	form.Destroy()
	runs = [("r2", "Revision 1"), ("r1", "Initial draft")]
	several = revision.RevisionDialog(parent, fakeApp, "job", "clip", runs, 3, uses)
	if several.run is None or several.run.GetStrings() != ["Revision 1", "Initial draft"]:
		raise AssertionError("the revision window for two runs does not offer them")
	if several.run.Selection != 0:
		raise AssertionError("the revision window does not start on the newest run")
	_checkKeys(several, "the revision window with a choice of run")
	several.Destroy()
	noPlan = revision.RevisionDialog(parent, fakeApp, "job", "clip", runs, 0, "", True)
	said = " ".join(noPlan.notice.Label.split())
	if noPlan.text is not None or noPlan.send is not None or "Revisions require a plan." not in said:
		raise AssertionError(f"the revision window without a plan has a form, or says {said!r}")
	_checkKeys(noPlan, "the revision window without a plan")
	noPlan.Destroy()
	tooOld = revision.RevisionDialog(parent, fakeApp, "job", "clip", [])
	if tooOld.text is not None or "support@scenetell.ai" not in tooOld.notice.Label:
		raise AssertionError(f"the revision window for an old description says {tooOld.notice.Label!r}")
	_checkKeys(tooOld, "the revision window for an old description")
	tooOld.Destroy()


def _buildJobsWindow(jobsDialog: Any, parent: Any, fakeApp: Any) -> None:
	"""The Jobs and downloads window on one finished job: loading, failing to load, and loaded.

	No file is checked for the person. A refresh that changes nothing keeps what they
	checked, and the Download button says how many files that is. A job with files from
	two runs gets the choice of run, and the Files list follows it.
	"""
	job = {"job_id": "1", "name": "clip.mp4", "state": "complete", "created_at": "2026-12-01T12:00:00Z"}
	outputs = [{"output_id": k, "kind": k, "download_allowed": True} for k in ("final_video", "script")]

	class FakeClient:
		def jobs(self) -> list[dict[str, Any]]:
			return [job]

		def job(self, jobId: str) -> dict[str, Any]:
			return {"outputs": outputs}

	fakeApp.client = FakeClient
	window = jobsDialog.JobsDialog(parent, fakeApp)
	if window.Title != "Jobs and downloads":
		raise AssertionError(f"the jobs window is named {window.Title!r}, and the menu Jobs and downloads")
	if window.list.GetString(0) != "Loading...":
		raise AssertionError(f"the jobs window opens with {window.list.GetString(0)!r}")
	window._setJobs(None)
	if "Couldn't load" not in window.list.GetString(0):
		raise AssertionError(f"the jobs window shows {window.list.GetString(0)!r} when loading failed")
	window._setJobs([job])
	window._setDetail("1", None)
	if "Couldn't load" not in window.files.GetString(0) or not window.files.IsEnabled():
		raise AssertionError(f"the files list shows {window.files.GetString(0)!r} when loading failed")
	window._setDetail("1", {"outputs": outputs})
	if tuple(window.files.CheckedItems) or window.downloadButton.IsEnabled():
		raise AssertionError("the jobs window checks a file that the person did not check")
	if window.fromRun.IsShown():
		raise AssertionError("the jobs window offers a choice of run for a job with files from one")
	window.files.CheckedItems = [1]
	window._setJobs([dict(job)])
	window._setDetail("1", {"outputs": outputs})
	shown = (window.list.GetString(0), window.files.Count, tuple(window.files.CheckedItems))
	if not shown[0].startswith("clip, ready") or shown[1:] != (3, (1,)):
		raise AssertionError(f"the jobs window shows {shown!r} after a refresh")
	for checked, expected in (
		([1], ("&Download 1 file", True)),
		([0, 1], ("&Download 2 files", True)),
		([], ("&Download", False)),
	):
		window.files.CheckedItems = checked
		window._syncButtons()
		button = (window.downloadButton.Label, window.downloadButton.IsEnabled())
		if button != expected:
			raise AssertionError(f"the Download button is {button!r} with {len(checked)} files checked")
	runs = [
		{"run_id": "r2", "state": "complete", "pipeline": "pipeline_v1_revision", "outputs": outputs[:1]},
		{"run_id": "r1", "state": "complete", "pipeline": "pipeline_v1", "outputs": outputs},
	]
	window._setDetail("1", {"outputs": outputs[:1], "runs": runs})
	offered = (window.fromRun.IsShown(), window.fromRun.GetStrings(), window.fromRun.Selection)
	if offered != (True, ["Revision 1", "Initial draft"], 0) or window.files.Count != 1:
		raise AssertionError(f"the jobs window offers {offered!r} for a job with files from two runs")
	window.fromRun.Selection = 1
	window._onFromRun(None)
	if window.files.Count != 3 or tuple(window.files.CheckedItems):
		raise AssertionError("the files list does not follow the run chosen, or checks a file by itself")
	_checkKeys(window, "the Jobs and downloads window")
	window.Destroy()


def _buildDescriptionWindows(importlib: Any, parent: Any, fakeApp: Any, described: Any) -> None:
	"""The description window, and the question window, on an image SceneTell is still describing.

	Each opens saying so, and fills in when the app tells it that the answer has arrived.
	"""
	describing = importlib.import_module("globalPlugins.sceneTell.core.describing")
	imageDescription = importlib.import_module("globalPlugins.sceneTell.ui.imageDescription")
	imageQuestion = importlib.import_module("globalPlugins.sceneTell.ui.imageQuestion")
	answer = {"image_id": "cd34", "title": "A blue door", "description": "A blue door with a brass handle."}

	coming = describing.ImageChat("door.png", state=describing.DESCRIBING)
	batch = describing.Batch([coming])
	window = imageDescription.ImageDescriptionDialog(parent, fakeApp, batch)
	if "describing this image" not in window.text.Value:
		raise AssertionError(f"the description window opens with {window.text.Value!r}")
	if window.again.IsEnabled() or window.copy.IsEnabled():
		raise AssertionError("Describe again or Copy is there before the image is described")
	if not window.ask.IsEnabled():
		raise AssertionError("Ask a question is not there while the image is described")
	_checkKeys(window, "the description window")
	coming.take(answer)
	coming.state = describing.DESCRIBED
	batch.note = "You have 2 free image descriptions left."
	window.refresh()
	if window.text.Value != f"A blue door with a brass handle.\n\n{batch.note}":
		raise AssertionError(f"the description window shows {window.text.Value!r}")
	if not (window.again.IsEnabled() and window.copy.IsEnabled()):
		raise AssertionError("Describe again or Copy is not there once the image is described")
	window.Destroy()

	waiting = describing.ImageChat("gate.png", state=describing.WAITING)
	several = imageDescription.ImageDescriptionDialog(parent, fakeApp, describing.Batch([coming, waiting]))
	expected = "door.png\nA blue door with a brass handle.\n\ngate.png\nThis image is waiting for its turn."
	if several.text.Value != expected:
		raise AssertionError(f"the description window for several images shows {several.text.Value!r}")
	_checkKeys(several, "the description window for several images")
	several.Destroy()

	early = describing.ImageChat("gate.png", state=describing.DESCRIBING)
	question = imageQuestion.ImageQuestionDialog(parent, fakeApp, early)
	if question.status is None or "describing this image" not in question.conversation.Value:
		raise AssertionError(f"the question window opens early with {question.conversation.Value!r}")
	early.take(answer)
	early.state = describing.DESCRIBED
	question.refresh()
	if question.conversation.Value != "A blue door with a brass handle.":
		raise AssertionError(f"the question window fills in with {question.conversation.Value!r}")
	question.Destroy()
	# A question typed early stays in its box when the image is not described, and the window says why.
	failing = describing.ImageChat("hedge.png", state=describing.DESCRIBING)
	unsent = imageQuestion.ImageQuestionDialog(parent, fakeApp, failing)
	unsent.question.Value = "What colour is it?"
	unsent._queued = True  # as Ask does while the image is described, without speaking
	failing.fail("SceneTell said: That file isn't an image.")
	unsent.refresh()
	shown = unsent.conversation.Value
	if (
		unsent.question.Value != "What colour is it?"
		or "isn't an image" not in shown
		or "not sent" not in shown
	):
		raise AssertionError(f"the question window shows {shown!r} for a question it did not send")
	if unsent.ask.IsEnabled():
		raise AssertionError("the question window's Ask is there for an image that was not described")
	_checkKeys(unsent, "the question window on an image that was not described")
	unsent.Destroy()
	# An image described before the window opened has nothing to wait for.
	late = imageQuestion.ImageQuestionDialog(parent, fakeApp, described)
	if late.status is not None:
		raise AssertionError("the question window says a described image is still on its way")
	late.Destroy()


if __name__ == "__main__":
	if len(sys.argv) != 4:
		print(__doc__)
		sys.exit(2)
	sys.exit(main(sys.argv[1], sys.argv[2], sys.argv[3]))
