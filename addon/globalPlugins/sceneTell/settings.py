"""The add-on's settings: NVDA's configuration section, and its settings panel.

Settings live in NVDA's configuration, so they follow configuration profiles like any
other NVDA setting. The sign-in does not: it is in Windows Credential Manager
(core/credstore.py).
"""

from __future__ import annotations

import os
from typing import Any

import addonHandler
import config
import wx
from gui import guiHelper, nvdaControls
from gui.settingsDialogs import SettingsPanel

from . import features
from .core.describing import LONG, SHORT
from .ui import CheckListBox

addonHandler.initTranslation()

SECTION = "sceneTell"
DEFAULT_SERVER = "https://app.scenetell.ai"
DOWNLOADS_FOLDER_ID = "{374DE290-123F-4565-9164-39C4925E467B}"

CONFSPEC = {
	"server": f'string(default="{DEFAULT_SERVER}")',
	"watch": "boolean(default=True)",
	"watchMinutes": "integer(default=1, min=1, max=60)",
	"chime": "boolean(default=True)",
	"announce": "boolean(default=True)",
	"autoDownload": "boolean(default=False)",
	"downloadFolder": 'string(default="")',
	"downloadKinds": 'string_list(default=list("final_video", "script"))',
	"uploadProgress": "boolean(default=True)",
	"uploadSounds": "boolean(default=True)",
	"lowBalance": "boolean(default=True)",
	"newJobForm": "boolean(default=True)",
	"imageWindow": "boolean(default=True)",
	"imageRead": "boolean(default=True)",
	"imageLength": f'option("{SHORT}", "{LONG}", default="{SHORT}")',
	"imageAdult": "boolean(default=False)",
	"imageHistory": "boolean(default=True)",
}


def register() -> None:
	config.conf.spec[SECTION] = CONFSPEC


def conf() -> Any:
	return config.conf[SECTION]


def server() -> str:
	return (str(conf()["server"]).strip() or DEFAULT_SERVER).rstrip("/")


def systemDownloads() -> str:
	"""The user's Downloads folder, wherever they have moved it."""
	try:
		import shlobj

		return shlobj.SHGetKnownFolderPath(DOWNLOADS_FOLDER_ID)
	except Exception:
		return os.path.join(os.path.expanduser("~"), "Downloads")


def downloadFolder() -> str:
	"""Where files are saved: the chosen folder, or Downloads when none is chosen or it is gone."""
	folder = str(conf()["downloadFolder"]).strip()
	if folder and os.path.isdir(folder):
		return folder
	return systemDownloads()


def kindLabels() -> dict[str, str]:
	"""The web app's names for the files a job makes, in its order."""
	return {
		# Translators: A SceneTell output: the video with the description mixed in.
		"final_video": _("Described video"),
		# Translators: A SceneTell output: the original sound with the description mixed in, no picture.
		"mixed_audio": _("Audio-only version"),
		# Translators: A SceneTell output: the description alone, for mixing into one's own edit.
		"narration_audio": _("Description audio"),
		# Translators: A SceneTell output: each description with its timestamp.
		"script": _("Description script with timestamps"),
		# Translators: A SceneTell file: the description script as its text alone.
		"script_untimed": _("Description script without timestamps"),
		# Translators: A SceneTell file: everything said in the video with the description woven in, as text.
		"enhanced_transcript": _("Enhanced transcript"),
	}


def lengthLabels() -> dict[str, str]:
	"""How much an image's description tells, as the person chooses it."""
	return {
		# Translators: A choice of how much an image's description tells.
		SHORT: _("Short: one paragraph"),
		# Translators: A choice of how much an image's description tells.
		LONG: _("Long: everything in the image, and all its text. Uses credits."),
	}


class SceneTellPanel(SettingsPanel):
	# Translators: The title of the SceneTell category in NVDA's settings.
	title = _("SceneTell")

	def makeSettings(self, sizer: wx.BoxSizer) -> None:
		"""Build the panel. Main thread.

		Access keys: the first letter of the label, or of the word that tells it apart when
		that letter is taken, and each letter once. NVDA's settings window has C for its
		Categories list and A for its Apply button, and the account button has I or O.
		"""
		from . import app

		c = conf()
		# NVDA annotates BoxSizerHelper as taking a dialog, though its own panels pass themselves too.
		sHelper = guiHelper.BoxSizerHelper(self, sizer=sizer)  # pyright: ignore[reportArgumentType]

		self.accountText = sHelper.addItem(wx.StaticText(self, label=""))
		self.accountButton = sHelper.addItem(wx.Button(self, label=""))
		self.accountButton.Bind(wx.EVT_BUTTON, self._onAccount)

		# Translators: A group of settings about jobs finishing.
		watchSizer = wx.StaticBoxSizer(wx.VERTICAL, self, label=_("Finished jobs"))
		watchBox = watchSizer.GetStaticBox()
		watch = sHelper.addItem(guiHelper.BoxSizerHelper(self, sizer=watchSizer))  # pyright: ignore[reportArgumentType]
		self.watch = watch.addItem(
			# Translators: A setting: whether the add-on checks SceneTell for finished jobs.
			wx.CheckBox(watchBox, label=_("Chec&k SceneTell for finished jobs")),
		)
		self.watch.Value = c["watch"]
		self.watchMinutes = watch.addLabeledControl(
			# Translators: A setting: how often to check while jobs are in progress.
			_("&Minutes between checks while a job is in progress:"),
			nvdaControls.SelectOnFocusSpinCtrl,
			min=1,
			max=60,
			initial=c["watchMinutes"],
		)
		# Translators: A setting: play a sound when a job finishes.
		self.chime = watch.addItem(wx.CheckBox(watchBox, label=_("Play a chime when a &job finishes")))
		self.chime.Value = c["chime"]
		# Translators: A setting: speak a message when a job finishes.
		self.announce = watch.addItem(wx.CheckBox(watchBox, label=_("Announce &when a job finishes")))
		self.announce.Value = c["announce"]

		# Translators: A group of settings about downloading a job's files.
		dlSizer = wx.StaticBoxSizer(wx.VERTICAL, self, label=_("Download folder"))
		dlBox = dlSizer.GetStaticBox()
		dl = sHelper.addItem(guiHelper.BoxSizerHelper(self, sizer=dlSizer))  # pyright: ignore[reportArgumentType]
		# Translators: The button to choose a folder, and the title of the folder dialog.
		folder = guiHelper.PathSelectionHelper(
			dlBox, _("&Browse..."), _("Choose where SceneTell saves files")
		)
		self.folder = dl.addItem(folder).pathControl
		self.folder.Value = c["downloadFolder"] or downloadFolder()
		labels = kindLabels()
		self._kinds = list(labels)
		self.kinds = sHelper.addLabeledControl(
			# Translators: A setting: which of a finished job's files are downloaded automatically.
			_("&Files to download automatically:"),
			CheckListBox,
			choices=list(labels.values()),
		)
		self.kinds.CheckedItems = [i for i, k in enumerate(self._kinds) if k in c["downloadKinds"]]
		self.kinds.Selection = 0
		self.autoDownload = sHelper.addItem(
			# Translators: A setting: download a job's files as soon as it finishes.
			wx.CheckBox(self, label=_("Download files au&tomatically when a job finishes")),
		)
		self.autoDownload.Value = c["autoDownload"]

		# Translators: A group of settings about making new jobs, named as SceneTell's website names the page.
		newSizer = wx.StaticBoxSizer(wx.VERTICAL, self, label=_("New jobs"))
		newBox = newSizer.GetStaticBox()
		new = sHelper.addItem(guiHelper.BoxSizerHelper(self, sizer=newSizer))  # pyright: ignore[reportArgumentType]
		self.newJobForm = new.addItem(
			# Translators: A setting: the Describe video command opens the New job form, which has every setting
			# of a job. Turned off, it opens a short window that uses the organization's defaults.
			wx.CheckBox(newBox, label=_("Show the New job form when I describe a &video")),
		)
		self.newJobForm.Value = c["newJobForm"]
		# Translators: The button that opens the window with the organization's defaults for new jobs.
		self.jobDefaults = new.addItem(wx.Button(newBox, label=_("D&efaults for new jobs...")))
		self.jobDefaults.Bind(wx.EVT_BUTTON, lambda evt: app.get().openJobDefaults(self.TopLevelParent))

		self.uploadProgress = sHelper.addItem(
			# Translators: A setting: speak upload progress every quarter.
			wx.CheckBox(self, label=_("Announce &upload progress")),
		)
		self.uploadProgress.Value = c["uploadProgress"]
		self.uploadSounds = sHelper.addItem(
			# Translators: A setting: a short sound when an upload finishes, and another when one fails.
			wx.CheckBox(self, label=_("&Play a sound when an upload finishes or fails")),
		)
		self.uploadSounds.Value = c["uploadSounds"]
		self.lowBalance = sHelper.addItem(
			# Translators: A setting: mention once per sign-in when the balance runs low.
			wx.CheckBox(self, label=_("Mention it once when my balance runs &low")),
		)
		self.lowBalance.Value = c["lowBalance"]

		if features.IMAGES:
			# Translators: A group of settings about image descriptions.
			imgSizer = wx.StaticBoxSizer(wx.VERTICAL, self, label=_("Image descriptions"))
			imgBox = imgSizer.GetStaticBox()
			img = sHelper.addItem(guiHelper.BoxSizerHelper(self, sizer=imgSizer))  # pyright: ignore[reportArgumentType]
			lengths = lengthLabels()
			self._lengths = list(lengths)
			self.imageLength = img.addLabeledControl(
				# Translators: A setting: how much an image's description tells, short or long.
				_("&Description length:"),
				wx.Choice,
				choices=list(lengths.values()),
			)
			self.imageLength.Selection = self._lengths.index(c["imageLength"])
			self.imageWindow = img.addItem(
				# Translators: A setting: a window opens with an image's description.
				wx.CheckBox(imgBox, label=_("&Show the description window")),
			)
			self.imageWindow.Value = c["imageWindow"]
			self.imageRead = img.addItem(
				# Translators: A setting: NVDA reads an image's description aloud as soon as SceneTell has it.
				wx.CheckBox(imgBox, label=_("&Read the description when it is ready")),
			)
			self.imageRead.Value = c["imageRead"]
			self.adult = img.addItem(
				# Translators: A setting: describe adult content in images frankly.
				wx.CheckBox(imgBox, label=_("Describe adult content in ima&ges")),
			)
			self.adult.Value = c["imageAdult"]
			self.imageHistory = img.addItem(
				# Translators: A setting: new image descriptions, and the questions and answers about them, are
				# saved on this computer. Turned off, what was saved before stays.
				wx.CheckBox(imgBox, label=_("Save &new image descriptions in the image history")),
			)
			self.imageHistory.Value = c["imageHistory"]
			# Translators: The button that deletes every image description saved for the account, after a question.
			# The Image history window's Delete history button has the same key.
			self.deleteHistory = img.addItem(wx.Button(imgBox, label=_("Delete image &history...")))
			self.deleteHistory.Bind(wx.EVT_BUTTON, lambda evt: app.get().deleteHistory(self.TopLevelParent))

		self.server = sHelper.addLabeledControl(
			# Translators: The address of the SceneTell server the add-on talks to. Almost nobody needs to change it.
			_("SceneTell server (change only if SceneTell asks &you to):"),
			wx.TextCtrl,
		)
		self.server.Value = c["server"]
		self._showAccount(app.get().signedIn)

	def _showAccount(self, signedIn: bool | None) -> None:
		if features.IMAGES:
			# The history is the account's, so without one there is none to delete.
			self.deleteHistory.Enable(bool(signedIn))
		# The defaults are the organization's, and only a sign-in says which one that is.
		self.jobDefaults.Enable(bool(signedIn))
		if signedIn:
			# Translators: Shown in settings when signed in to SceneTell.
			self.accountText.Label = _("Signed in to SceneTell.")
			# Translators: The button that signs out of SceneTell.
			self.accountButton.Label = _("Sign &out")
		else:
			# Translators: Shown in settings when not signed in to SceneTell.
			self.accountText.Label = _("Not signed in to SceneTell.")
			# Translators: The button that signs in to SceneTell.
			self.accountButton.Label = _("Sign &in...")

	def _onAccount(self, evt: wx.CommandEvent) -> None:
		from . import app

		a = app.get()

		def done(signedIn: bool) -> None:
			try:
				self._showAccount(signedIn)
			except RuntimeError:
				pass  # The panel was closed meanwhile.

		if a.signedIn:
			a.signOut(onDone=done)
		else:
			a.signIn(onDone=done)

	def onSave(self) -> None:
		from . import app

		c = conf()
		before = server()
		c["watch"] = self.watch.Value
		c["watchMinutes"] = self.watchMinutes.Value
		c["chime"] = self.chime.Value
		c["announce"] = self.announce.Value
		c["autoDownload"] = self.autoDownload.Value
		chosen = self.folder.Value.strip()
		c["downloadFolder"] = (
			"" if os.path.normcase(chosen) == os.path.normcase(systemDownloads()) else chosen
		)
		c["downloadKinds"] = [self._kinds[i] for i in self.kinds.CheckedItems]
		c["uploadProgress"] = self.uploadProgress.Value
		c["uploadSounds"] = self.uploadSounds.Value
		c["lowBalance"] = self.lowBalance.Value
		c["newJobForm"] = self.newJobForm.Value
		if features.IMAGES:
			c["imageWindow"] = self.imageWindow.Value
			c["imageRead"] = self.imageRead.Value
			c["imageLength"] = self._lengths[self.imageLength.Selection]
			c["imageAdult"] = self.adult.Value
			c["imageHistory"] = self.imageHistory.Value
		c["server"] = self.server.Value.strip() or DEFAULT_SERVER
		app.get().settingsChanged(serverChanged=server() != before)
