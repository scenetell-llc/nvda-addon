"""The global plugin: SceneTell's commands, its menus and its settings panel.

Startup costs NVDA nothing it would notice. `__init__` registers the settings and the
panel and returns. The menus and the background watcher start once NVDA's main loop
runs, and the watcher waits a little more before its first look.

Keys. Only two gestures are bound by default, so the add-on takes as few keys from
NVDA, other add-ons and future NVDA releases as it can:
- NVDA+Alt+D describes what is selected in File Explorer or on the desktop. A video opens
  the window that starts its description, and an image is described at once. A second
  quick press opens the conversation about that image. Elsewhere the key is left alone.
  In a build without images (`features.IMAGES`), it describes videos only.
- NVDA+Alt+A shows the SceneTell menu. Each item has a letter, so a letter right after
  the key runs it, or opens its submenu for the next letter. Every command also has its
  own entry in Input Gestures, unassigned.

Script names are part of the add-on's interface: NVDA stores a user's own gestures by
script name, so renaming a script silently drops them. Never rename one after a
release.

A feature that a build does not offer (`features`) has no menu item and no script, so
Input Gestures does not list a command that would do nothing.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from typing import Any

import addonHandler
import globalPluginHandler
import gui
import inputCore
import wx
from gui.settingsDialogs import NVDASettingsDialog
from scriptHandler import getLastScriptRepeatCount, script

from . import features, feedback, settings

addonHandler.initTranslation()

# Translators: The category of SceneTell's commands in NVDA's Input Gestures dialog.
CATEGORY = _("SceneTell")

# Default gestures that apply only where there is a selected file.
EXPLORER_GESTURES = frozenset(inputCore.normalizeGestureIdentifier(g) for g in ("kb:NVDA+alt+d",))

if features.IMAGES:
	# Translators: Describes a command in Input Gestures.
	DESCRIBE_SELECTION = _(
		"Describes what is selected in File Explorer, and asks what to describe when nothing is. "
		"A video opens the window that starts its description, and an image is described at once. "
		"Press twice quickly to ask about the image instead.",
	)
	# Translators: Describes a command in Input Gestures.
	SHOW_MENU = _(
		"Shows the SceneTell menu: New job, Jobs and downloads, Videos, Images, Status, Account and Help",
	)
else:
	# Translators: Describes a command in Input Gestures.
	DESCRIBE_SELECTION = _(
		"Describes the videos selected in File Explorer, and asks which videos to describe when none is selected. "
		"It opens the window that starts their description.",
	)
	# Translators: Describes a command in Input Gestures.
	SHOW_MENU = _("Shows the SceneTell menu: New job, Jobs and downloads, Videos, Status, Account and Help")

# The website's New job page, as `Client.webUrl` takes it. A video is described from a link there, which
# the add-on can't do, so the menu sends a person there for a link.
NEW_JOB_PAGE = "new"


def _app() -> Any:
	from . import app

	return app.get()


def _where() -> Any:
	from . import explorer

	return explorer.capture()


def _focusBeforeNvdaMenu() -> Any:
	"""What had focus before NVDA's own menu opened, for the SceneTell submenu of its Tools menu."""
	return getattr(gui.mainFrame, "prevFocus", None)


def _windowOf(obj: Any) -> int | None:
	"""The top-level window an object is in, to find its monitor."""
	if obj is None:
		return None
	import winUser

	handle = getattr(obj, "windowHandle", 0)
	return winUser.getAncestor(handle, winUser.GA_ROOT) if handle else None


def _frame() -> gui.MainFrame:
	from .ui import mainFrame

	return mainFrame()


def _tray() -> Any:
	return _frame().sysTrayIcon


def _inExplorer() -> bool:
	import api

	return getattr(api.getFocusObject().appModule, "appName", "") == "explorer"


class GlobalPlugin(globalPluginHandler.GlobalPlugin):
	scriptCategory = CATEGORY

	def __init__(self) -> None:
		super().__init__()
		self._toolsMenu: wx.Menu | None = None
		self._toolsItem: wx.MenuItem | None = None
		self._popupMenu: wx.Menu | None = None
		# Where the user was when they opened the SceneTell menu, so its commands act on
		# Explorer's selection. None from NVDA's own menu.
		self._popupWhere: Any = None
		self._popupNavigator: Any = None
		self._accountItems: list[wx.MenuItem] = []
		self._docPath = ""
		settings.register()
		NVDASettingsDialog.categoryClasses.append(settings.SceneTellPanel)
		wx.CallAfter(self._start)

	def _start(self) -> None:
		app = _app()
		try:
			self._docPath = addonHandler.getCodeAddon().getDocFilePath() or ""
		except Exception:
			feedback.problem("SceneTell: could not find the help file")
		self._buildMenus()
		app.onSignInChanged.append(self._signInChanged)
		app.start()

	def terminate(self) -> None:
		from . import app

		if settings.SceneTellPanel in NVDASettingsDialog.categoryClasses:
			NVDASettingsDialog.categoryClasses.remove(settings.SceneTellPanel)
		if self._toolsItem is not None:
			try:
				_tray().toolsMenu.Remove(self._toolsItem)
			except (RuntimeError, AttributeError):
				pass
		if self._popupMenu is not None:
			try:
				self._popupMenu.Destroy()
			except RuntimeError:
				pass
		app.shutdown()
		super().terminate()

	# ------------------------------------------------------------------ menus

	def _buildMenus(self) -> None:
		"""Build the same menu twice: in NVDA's Tools menu, and for NVDA+Alt+A."""
		tray = _tray()
		self._toolsMenu = self._fillMenu(wx.Menu(), lambda: None)
		# Translators: The SceneTell submenu in the NVDA menu's Tools menu.
		self._toolsItem = tray.toolsMenu.AppendSubMenu(self._toolsMenu, _("Scene&Tell"))
		self._popupMenu = self._fillMenu(wx.Menu(), lambda: self._popupWhere, lambda: self._popupNavigator)

	def _fillMenu(
		self, menu: wx.Menu, where: Callable[[], Any], navigator: Callable[[], Any] = _focusBeforeNvdaMenu
	) -> wx.Menu:
		"""The SceneTell menu: few items at the top, and a submenu for each kind of thing.

		Every label's access key is the first letter of its first word, or of the word that
		tells it apart when that letter is taken, and no menu has a letter twice. The letters
		work as keys after NVDA+Alt+A, so a change to one changes what people press.
		"""
		tray = _tray()

		def add(to: wx.Menu, label: str, handler: Callable[[], None]) -> wx.MenuItem:
			item = to.Append(wx.ID_ANY, label)
			# Commands run after the menu has closed and focus has gone back.
			tray.Bind(wx.EVT_MENU, lambda evt: wx.CallAfter(handler), item)
			return item

		# Translators: An item in the SceneTell menu: the full form, as SceneTell's website names it.
		add(menu, _("&New job..."), lambda: _app().describeVideos(where(), quick=False))
		# Translators: An item in the SceneTell menu.
		add(menu, _("&Jobs and downloads..."), lambda: _app().openJobs())

		videos = wx.Menu()
		# Translators: An item in the SceneTell menu's Videos submenu. It starts describing the selected video,
		# or several, with the user's defaults.
		add(videos, _("&Describe video..."), lambda: _app().describeVideos(where(), quick=True))
		# Translators: An item in the SceneTell menu's Videos submenu. It opens the website's New job page
		# in the browser, where a video can be described from a link to it, which the add-on can't do.
		add(videos, _("&New job from a link, on the website"), lambda: _app().openOnWeb(NEW_JOB_PAGE))
		# Translators: An item in the SceneTell menu's Videos submenu. It says what the selected video would cost.
		add(videos, _("&Price check"), lambda: _app().priceCheck(where()))
		# Translators: An item in the SceneTell menu's Videos submenu.
		add(videos, _("&Check for finished jobs now"), lambda: _app().checkNow())
		# Translators: A submenu of the SceneTell menu, with the commands for videos.
		menu.AppendSubMenu(videos, _("&Videos"))

		if features.IMAGES:
			images = wx.Menu()
			# Translators: An item in the SceneTell menu's Images submenu. It describes an image file.
			add(images, _("Describe &file..."), lambda: _app().describeImage(where()))
			# Translators: An item in the SceneTell menu's Images submenu.
			add(images, _("Describe &screen"), lambda: _app().describeScreen(_windowOf(navigator())))
			# Translators: An item in the SceneTell menu's Images submenu. The navigator object is NVDA's review position.
			add(images, _("Describe &navigator object"), lambda: _app().describeNavigator(navigator()))
			# Translators: An item in the SceneTell menu's Images submenu.
			add(images, _("Describe &clipboard"), lambda: _app().describeClipboard())
			# Translators: An item in the SceneTell menu's Images submenu. It asks a question about the last image described.
			add(images, _("&Ask about last image..."), lambda: _app().openImageQuestion())
			# Translators: An item in the SceneTell menu's Images submenu. It lists the images described before.
			add(images, _("&History..."), lambda: _app().openImageHistory())
			# Translators: A submenu of the SceneTell menu, with the commands that describe images.
			menu.AppendSubMenu(images, _("&Images"))

		# Translators: An item in the SceneTell menu. It says what's happening now.
		add(menu, _("&Status"), lambda: _app().status())
		menu.AppendSeparator()

		account = wx.Menu()
		self._accountItems.append(add(account, self._accountLabel(_app().signedIn), self._toggleAccount))
		# Translators: An item in the SceneTell menu's Account submenu.
		add(account, _("&Settings..."), self._openSettings)
		# Translators: An item in the SceneTell menu's Account submenu. It opens a window for a coupon's
		# code, which adds credits or revisions to the account.
		add(account, _("&Redeem coupon..."), lambda: _app().openCoupon())
		# Translators: An item in the SceneTell menu's Account submenu. It copies the link that the user
		# shares to refer other people to SceneTell.
		add(account, _("&Copy referral link"), lambda: _app().copyReferralLink())
		# Translators: An item in the SceneTell menu's Account submenu.
		add(account, _("Open SceneTell's &website"), lambda: _app().openOnWeb())
		# Translators: A submenu of the SceneTell menu, with signing in and out, the settings, coupons,
		# the referral link and the website.
		menu.AppendSubMenu(account, _("&Account"))

		helpMenu = wx.Menu()
		# Translators: An item in the SceneTell menu's Help submenu. It opens the add-on's user guide.
		guide = add(helpMenu, _("&User guide"), self._openHelp)
		# Without the guide's file there is nothing to open.
		guide.Enable(bool(self._docPath))
		# Translators: An item in the SceneTell menu's Help submenu. It shows SceneTell's news, and
		# is the name of that page on SceneTell's website.
		add(helpMenu, _("&What's new"), lambda: _app().whatsNew())
		# Translators: An item in the SceneTell menu's Help submenu. It copies versions, settings and recent
		# problems, to paste into a message to SceneTell's support.
		add(helpMenu, _("&Copy support info"), lambda: _app().copySupportInfo())
		# Translators: A submenu of the SceneTell menu, with the user guide, SceneTell's news and the support info.
		menu.AppendSubMenu(helpMenu, _("&Help"))
		return menu

	def _popUp(self) -> None:
		menu = self._popupMenu
		if menu is None:
			return
		frame = _frame()
		frame.prePopup()
		try:
			from .ui import selectFirstMenuItem

			selectFirstMenuItem(frame)
			_tray().PopupMenu(menu)
		finally:
			frame.postPopup()

	@staticmethod
	def _accountLabel(signedIn: bool | None) -> str:
		"""The one item that signs in or out, with the same words and keys as the settings panel's button."""
		if signedIn:
			# Translators: An item in the SceneTell menu's Account submenu.
			return _("Sign &out")
		# Translators: An item in the SceneTell menu's Account submenu.
		return _("Sign &in...")

	def _signInChanged(self, signedIn: bool) -> None:
		for item in self._accountItems:
			try:
				item.SetItemLabel(self._accountLabel(signedIn))
			except RuntimeError:
				pass

	@staticmethod
	def _toggleAccount() -> None:
		_app().toggleAccount()

	@staticmethod
	def _openSettings() -> None:
		_frame().popupSettingsDialog(NVDASettingsDialog, settings.SceneTellPanel)

	def _openHelp(self) -> None:
		from .app import background

		path = self._docPath
		if not path:
			return

		def run() -> None:
			try:
				os.startfile(path)
			except OSError:
				feedback.problem("SceneTell: could not open the help file")

		background(run, name="SceneTell help")

	# ------------------------------------------------------------------ gestures

	def getScript(self, gesture: inputCore.InputGesture) -> Any:
		"""Find the script for a key. NVDA asks this for every key, so it stays cheap."""
		found = super().getScript(gesture)
		if found is not None and any(i in EXPLORER_GESTURES for i in gesture.normalizedIdentifiers):
			if not _inExplorer():
				return None
		return found

	@script(
		description=DESCRIBE_SELECTION,
		gesture="kb:NVDA+alt+d",
		speakOnDemand=True,
	)
	def script_describeSelection(self, gesture: inputCore.InputGesture) -> None:
		_app().describeSelection(_where(), getLastScriptRepeatCount())

	@script(
		description=SHOW_MENU,
		gesture="kb:NVDA+alt+a",
	)
	def script_menu(self, gesture: inputCore.InputGesture) -> None:
		import api

		self._popupWhere = _where()
		# The menu takes the navigator, so commands on it use the one from before.
		self._popupNavigator = api.getNavigatorObject()
		wx.CallAfter(self._popUp)

	@script(
		# Translators: Describes a command in Input Gestures.
		description=_(
			"Describes the video selected in File Explorer, or several, and asks which video when none is. "
			"Opens the New job form, or a short window that uses your organization's defaults once you "
			"have chosen that.",
		),
	)
	def script_describeVideos(self, gesture: inputCore.InputGesture) -> None:
		_app().describeVideos(_where(), quick=True)

	@script(
		# Translators: Describes a command in Input Gestures.
		description=_("Opens SceneTell's New job form, as on its website"),
	)
	def script_newJob(self, gesture: inputCore.InputGesture) -> None:
		_app().describeVideos(_where(), quick=False)

	@script(
		# Translators: Describes a command in Input Gestures.
		description=_("Opens SceneTell's New job page in your browser, to describe a video from a link"),
	)
	def script_newJobFromLink(self, gesture: inputCore.InputGesture) -> None:
		_app().openOnWeb(NEW_JOB_PAGE)

	if features.IMAGES:

		@script(
			# Translators: Describes a command in Input Gestures.
			description=_(
				"Describes the image selected in File Explorer. "
				"Press twice quickly to ask about the image instead.",
			),
			speakOnDemand=True,
		)
		def script_describeImage(self, gesture: inputCore.InputGesture) -> None:
			_app().describeImage(_where(), getLastScriptRepeatCount())

		@script(
			# Translators: Describes a command in Input Gestures.
			description=_(
				"Describes what's on the screen, on the monitor of the window you're in. "
				"Press twice quickly to ask about it instead.",
			),
			speakOnDemand=True,
		)
		def script_describeScreen(self, gesture: inputCore.InputGesture) -> None:
			_app().describeScreen(repeat=getLastScriptRepeatCount())

		@script(
			# Translators: Describes a command in Input Gestures.
			description=_(
				"Describes what NVDA's navigator object shows on the screen, such as a picture or an unlabeled "
				"button. Press twice quickly to ask about it instead.",
			),
			speakOnDemand=True,
		)
		def script_describeNavigator(self, gesture: inputCore.InputGesture) -> None:
			_app().describeNavigator(repeat=getLastScriptRepeatCount())

		@script(
			# Translators: Describes a command in Input Gestures.
			description=_(
				"Describes the image on the clipboard, or the image files copied there. "
				"Press twice quickly to ask about it instead.",
			),
			speakOnDemand=True,
		)
		def script_describeClipboard(self, gesture: inputCore.InputGesture) -> None:
			_app().describeClipboard(repeat=getLastScriptRepeatCount())

	@script(
		# Translators: Describes a command in Input Gestures.
		description=_("Shows your SceneTell jobs, to download their files"),
	)
	def script_showJobs(self, gesture: inputCore.InputGesture) -> None:
		_app().openJobs()

	@script(
		# Translators: Describes a command in Input Gestures.
		description=_("Checks SceneTell for finished jobs now"),
		speakOnDemand=True,
	)
	def script_checkNow(self, gesture: inputCore.InputGesture) -> None:
		_app().checkNow()

	@script(
		# Translators: Describes a command in Input Gestures.
		description=_(
			"Says what's happening on SceneTell: uploads, jobs in progress, and your balance, revisions and plan"
		),
		speakOnDemand=True,
	)
	def script_status(self, gesture: inputCore.InputGesture) -> None:
		_app().status()

	@script(
		# Translators: Describes a command in Input Gestures.
		description=_(
			"Copies what SceneTell's support needs to know, such as versions, settings and recent problems"
		),
		speakOnDemand=True,
	)
	def script_copySupportInfo(self, gesture: inputCore.InputGesture) -> None:
		_app().copySupportInfo()

	if features.IMAGES:

		@script(
			# Translators: Describes a command in Input Gestures.
			description=_("Opens a window to ask SceneTell about the last image it described"),
		)
		def script_askAboutImage(self, gesture: inputCore.InputGesture) -> None:
			_app().openImageQuestion()

		@script(
			# Translators: Describes a command in Input Gestures.
			description=_(
				"Opens your image history: every image SceneTell described, to read or ask about again"
			),
		)
		def script_recentImages(self, gesture: inputCore.InputGesture) -> None:
			_app().openImageHistory()

	@script(
		# Translators: Describes a command in Input Gestures.
		description=_(
			"Says what the video selected in File Explorer would cost, or several, without uploading anything"
		),
		speakOnDemand=True,
	)
	def script_priceCheck(self, gesture: inputCore.InputGesture) -> None:
		_app().priceCheck(_where())

	@script(
		# Translators: Describes a command in Input Gestures.
		description=_("Reports SceneTell uploads in progress"),
		speakOnDemand=True,
	)
	def script_reportUploads(self, gesture: inputCore.InputGesture) -> None:
		_app().reportUploads()

	@script(
		# Translators: Describes a command in Input Gestures.
		description=_("Signs in to SceneTell, or out"),
	)
	def script_account(self, gesture: inputCore.InputGesture) -> None:
		self._toggleAccount()

	@script(
		# Translators: Describes a command in Input Gestures.
		description=_("Opens SceneTell's settings"),
	)
	def script_openSettings(self, gesture: inputCore.InputGesture) -> None:
		wx.CallAfter(self._openSettings)

	@script(
		# Translators: Describes a command in Input Gestures.
		description=_("Opens SceneTell's website in your browser"),
	)
	def script_openWebsite(self, gesture: inputCore.InputGesture) -> None:
		_app().openOnWeb()

	@script(
		# Translators: Describes a command in Input Gestures.
		description=_("Opens a window to redeem a SceneTell coupon"),
	)
	def script_redeemCoupon(self, gesture: inputCore.InputGesture) -> None:
		_app().openCoupon()

	@script(
		# Translators: Describes a command in Input Gestures.
		description=_("Copies your SceneTell referral link, and says what it has earned you"),
		speakOnDemand=True,
	)
	def script_copyReferralLink(self, gesture: inputCore.InputGesture) -> None:
		_app().copyReferralLink()

	@script(
		# Translators: Describes a command in Input Gestures.
		description=_("Shows what's new on SceneTell, to read in a window"),
	)
	def script_whatsNew(self, gesture: inputCore.InputGesture) -> None:
		_app().whatsNew()
