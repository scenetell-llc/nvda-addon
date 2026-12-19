"""Jobs and downloads: uploads in progress, the jobs, each job's files, and what can be done with a job.

It opens at once and fills in from a background thread, so opening it never waits
on the network. A job's detail, which has its runs and its files, is fetched when the
job is selected, and a slow answer for a job the user has already moved past is dropped.

What can be done depends on the job, by the conditions of the job's page on SceneTell's
website (`core.jobstate`): the files of a finished run are downloaded and its script
read, a revision is asked for when no run is in flight and there is a finished
description, a job that never ran is started, and a job waiting for credits stops
waiting. Buttons that do not apply are disabled, so Tab skips them. Enter does the
selected job's main action, and the Applications key lists the buttons that apply,
under the same names and with the same access keys.

A job's files are those of its newest finished run. When earlier runs have files too,
"Files from" appears above the Files list, and the list follows it as the person
arrows through the runs. No file is ever checked for the person: they check what they
want, and the settings' kinds of file are for automatic downloads only.

What the person does is answered in speech, since nothing else tells them. Narrowing
the list says how many jobs it shows, in the words and at the pace of the job list on
SceneTell's website. Refresh says what changed. Enter on a job with nothing to
download or start says its state and, in the website's words, why (`ui.jobWords`). The
Download button's label says how many files it will download, and that is not spoken:
it is there to be found.

Access keys. A label's key is the first letter of its first word. Where two labels
would have the same key, the command used more keeps it, and the other takes the first
letter of its most meaningful word, or else another letter. A command has the same key
in every window: Filter is L, Refresh is R, Ask is A. The standard Close and Cancel
buttons have no key on Windows, where Escape does what they do, so C is not taken by them.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Mapping
from typing import Any

import addonHandler
import wx
from gui import guiHelper

from . import CheckListBox, Settled, jobWords, mainFrame, popupMenu
from .jobWords import jobName, stateLabel, stateText

from .. import feedback, settings
from ..app import background
from ..core import jobstate, media

addonHandler.initTranslation()


def isReady(job: Mapping[str, Any]) -> bool:
	return job.get("state") == "complete"


def isWaiting(job: Mapping[str, Any]) -> bool:
	return job.get("state") == "awaiting_credits"


def downloadLabel(count: int) -> str:
	"""The Download button's label, which says what the button will do: download so many files."""
	if not count:
		# Translators: The button that downloads the checked files of the selected job, while no file
		# is checked. It is unavailable then.
		return _("&Download")
	# Translators: The button that downloads the checked files of the selected job. {n} is how many
	# files are checked.
	return ngettext("&Download {n} file", "&Download {n} files", count).format(n=count)


def noJobs() -> str:
	# Translators: Shown in the jobs list when there are no jobs.
	return _("No jobs yet.")


def noMatch(words: str) -> str:
	# Translators: Shown in the jobs list, and spoken, when no job's name contains what is typed in
	# "Filter by name". {filter} is what was typed, in quotation marks.
	return _("No job names contain {filter}.").format(filter=f"\u201c{words}\u201d")


def countText(shown: int, total: int, narrowed: bool, unmatched: str = "") -> str:
	"""How many jobs the list shows, in the words of the job list on SceneTell's website.

	`narrowed` says whether the person has it show less than every job, and `unmatched` is
	what "Filter by name" has when no job's name contains it.
	"""
	if not total:
		return noJobs()
	if unmatched:
		return noMatch(unmatched)
	if narrowed:
		# Translators: Spoken once typing in "Filter by name" has paused, and when "Show only ready jobs"
		# is checked. {shown} is how many jobs the list shows now, and {n} how many jobs there are.
		text = ngettext("{shown} of {n} job shown.", "{shown} of {n} jobs shown.", total)
		return text.format(shown=shown, n=total)
	# Translators: Spoken when the jobs list shows every job again, because "Filter by name" was emptied
	# or "Show only ready jobs" unchecked. {n} is how many jobs there are.
	return ngettext("{n} job shown.", "All {n} jobs shown.", total).format(n=total)


def refreshText(before: list[dict[str, Any]] | None, after: list[dict[str, Any]], count: str) -> str:
	"""What Refresh says once it is done: what changed, or that nothing did and how many jobs the list shows.

	`count` is the list's count, as `countText` words it. `before` is None when the jobs
	had not loaded until now. Then, and when there are no jobs, the count is all there is to say.
	"""
	if before is None or not after:
		return count
	moved = jobstate.moved(before, after)
	parts: list[str] = []
	if moved.new:
		n = len(moved.new)
		# Translators: Spoken after Refresh. {n} is how many jobs the list has that it did not have before.
		parts.append(ngettext("{n} new job.", "{n} new jobs.", n).format(n=n))
	if len(moved.changed) == 1:
		parts.append(stateText(moved.changed[0]))
	elif moved.changed:
		n = len(moved.changed)
		# Translators: Spoken after Refresh. {n} is how many jobs are in another state than before.
		parts.append(ngettext("{n} job changed.", "{n} jobs changed.", n).format(n=n))
	if moved.gone:
		# Translators: Spoken after Refresh. {n} is how many jobs the list had before and has no longer.
		text = ngettext("{n} job is no longer here.", "{n} jobs are no longer here.", moved.gone)
		parts.append(text.format(n=moved.gone))
	if not parts:
		# Translators: Spoken after Refresh when nothing has changed. How many jobs the list shows follows it.
		parts = [_("No changes."), count]
	return " ".join(parts)


class JobsDialog(wx.Dialog):
	def __init__(self, parent: wx.Window, app: Any) -> None:
		# Translators: The title of the window with the jobs and their files, named as in the SceneTell menu.
		super().__init__(parent, title=_("Jobs and downloads"))
		self._app = app
		self._jobs: list[dict[str, Any]] = []
		self._loaded = False
		# Whether the last try at loading the jobs, or the selected job's files, failed.
		self._failed = False
		self._filesFailed = False
		# Whether Refresh is at work.
		self._refreshing = False
		# Each job's detail as it was last read, and the jobs whose detail was read since the
		# jobs were last loaded. An older one still says what the job's buttons are until the
		# new one is in, so they don't come and go.
		self._details: dict[str, dict[str, Any]] = {}
		self._fresh: set[str] = set()
		self._files: list[dict[str, Any]] = []
		# The job whose files the Files list shows or is loading, or "".
		self._filesOf = ""
		# The job's runs that have files, newest first, when there is more than one: "Files
		# from" lists them. And the run chosen there, where "" is the newest.
		self._runIds: list[str] = []
		self._fromRun = ""
		# The job and the run whose files the Files list shows now.
		self._shown: tuple[str, str] | None = None
		self._rows: list[tuple[str, Any]] = []
		# What "Filter by name" has, when no job's name contains it.
		self._unmatched = ""
		# The buttons that act on the selection or the list, each with what it does. The context menu lists them.
		self._commands: list[tuple[wx.Button, Callable[[], None]]] = []
		self._count = Settled(self, feedback.speak)

		sHelper = guiHelper.BoxSizerHelper(self, orientation=wx.VERTICAL)
		self.filter = sHelper.addLabeledControl(
			# Translators: A box that narrows the jobs list to the jobs whose names contain what is typed,
			# named as on SceneTell's website. Files has F, and Filter has L in every window.
			_("Fi&lter by name:"),
			wx.TextCtrl,
		)
		self.filter.Bind(wx.EVT_TEXT, lambda evt: self._fill(tell=True))
		self.readyOnly = sHelper.addItem(
			# Translators: A checkbox that shows only finished jobs in the jobs list.
			wx.CheckBox(self, label=_("&Show only ready jobs")),
		)
		self.readyOnly.Bind(wx.EVT_CHECKBOX, lambda evt: self._fill(tell=True))
		self.list = sHelper.addLabeledControl(
			# Translators: The list of jobs in the Jobs and downloads window.
			_("&Jobs:"),
			wx.ListBox,
			size=self.FromDIP(wx.Size(520, 240)),
		)
		self.list.Bind(wx.EVT_LISTBOX, self._onSelect)
		self.list.Bind(wx.EVT_CONTEXT_MENU, self._onContextMenu)
		# NVDA's own helper for a label and its control would drop the label's access key the
		# first time the two were hidden, so these two are put together here.
		# Translators: The list that chooses which run of the job the Files list shows the files of.
		# It is there only for a job with files from more than one run. Files has F.
		self._fromLabel = wx.StaticText(self, label=_("Files fro&m:"))
		self.fromRun = wx.Choice(self, size=self.FromDIP(wx.Size(220, -1)))
		self.fromRun.Bind(wx.EVT_CHOICE, self._onFromRun)
		chosen = wx.BoxSizer(wx.HORIZONTAL)
		# The room stays when they are hidden, so the window is laid out once.
		chosen.Add(self._fromLabel, flag=wx.ALIGN_CENTER_VERTICAL | wx.RESERVE_SPACE_EVEN_IF_HIDDEN)
		chosen.AddSpacer(guiHelper.SPACE_BETWEEN_ASSOCIATED_CONTROL_HORIZONTAL)
		chosen.Add(self.fromRun, flag=wx.RESERVE_SPACE_EVEN_IF_HIDDEN)
		sHelper.addItem(chosen)
		self.files = sHelper.addLabeledControl(
			# Translators: The list of a job's files in the Jobs and downloads window.
			_("&Files:"),
			CheckListBox,
			size=self.FromDIP(wx.Size(520, 140)),
		)
		self.files.Bind(wx.EVT_CONTEXT_MENU, self._onContextMenu)
		# Bound here and not on the list, where NVDA's own handler tells NVDA of the new state.
		self.Bind(wx.EVT_CHECKLISTBOX, lambda evt: self._syncButtons(), self.files)

		# Three rows, so the window stays narrow enough for any screen: what is done with a
		# finished job, what is done with one that is not, and what is about the whole list.
		buttons = guiHelper.ButtonHelper(wx.HORIZONTAL)

		def button(label: str, handler: Callable[[], None]) -> wx.Button:
			made = buttons.addButton(self, label=label)
			made.Bind(wx.EVT_BUTTON, lambda evt: handler())
			self._commands.append((made, handler))
			return made

		self.downloadButton = button(downloadLabel(0), self._download)
		# Wide enough for the longest of its labels, so the window is laid out once.
		best = self.downloadButton.BestSize
		widths = [
			self.downloadButton.GetTextExtent(downloadLabel(n)).Width
			for n in range(len(media.FILE_ORDER) + 1)
		]
		self.downloadButton.SetMinSize(wx.Size(best.Width + max(widths) - widths[0], best.Height))
		# Translators: The button that shows a finished job's description script in a window, to read it.
		self.scriptButton = button(_("&View the script"), self._readScript)
		# Translators: The button that opens a window with everything about the selected job: how its
		# newest run ended, its details and settings, and its earlier runs. Download has D.
		self.detailsButton = button(_("D&etails"), self._openDetails)
		# Translators: The button that opens the form for asking SceneTell to revise a finished description.
		self.reviseButton = button(_("&Ask for a revision..."), self._revise)
		# Translators: The button that opens the selected job on SceneTell's website.
		self.webButton = button(_("Open on the &website"), self._web)
		sHelper.addItem(buttons)
		buttons = guiHelper.ButtonHelper(wx.HORIZONTAL)
		# Translators: The button that starts the description of a job uploaded without starting.
		self.startButton = button(_("S&tart the description..."), self._start)
		# Translators: The button that stops a job waiting for credits. Nothing was charged.
		self.cancelWaitButton = button(_("&Cancel credit wait..."), self._cancelWait)
		# Translators: The button that cancels the selected upload.
		self.cancelUploadButton = button(_("Cancel &upload"), self._cancelUpload)
		sHelper.addItem(buttons)
		buttons = guiHelper.ButtonHelper(wx.HORIZONTAL)
		# Translators: The button that opens the folder that downloads are saved in.
		button(_("&Open Downloads"), self._app.openDownloadFolder)
		# Translators: The button that loads the jobs again, and says what has changed.
		button(_("&Refresh"), self._refresh)
		close = buttons.addButton(self, id=wx.ID_CLOSE)
		close.Bind(wx.EVT_BUTTON, lambda evt: self.Close())
		sHelper.addDialogDismissButtons(buttons, separated=True)
		self.EscapeId = wx.ID_CLOSE
		self.Bind(wx.EVT_CLOSE, self._onClose)
		self.Bind(wx.EVT_CHAR_HOOK, self._onCharHook)

		main = wx.BoxSizer(wx.VERTICAL)
		main.Add(sHelper.sizer, border=guiHelper.BORDER_FOR_DIALOGS, flag=wx.ALL)
		self.SetSizer(main)
		main.Fit(self)
		self.CentreOnScreen()
		self._showFrom(False)
		self.list.SetFocus()
		self.reload()

	# ------------------------------------------------------------------ loading

	def reload(self, asked: bool = True) -> None:
		"""Load the jobs, and the selected job's files. Main thread.

		A failure is spoken only if the user `asked`, by opening the window or choosing Refresh.
		"""
		if not self:
			return
		self._failed = False
		if not self._loaded:
			self._fill()

		def run() -> None:
			jobs = None
			try:
				jobs = self._app.client().jobs()
			except Exception as e:
				if asked:
					feedback.reportError(e)
				else:
					feedback.problem("SceneTell: the jobs window could not be brought up to date")
			wx.CallAfter(self._setJobs, jobs)

		threading.Thread(target=run, name="SceneTell jobs", daemon=True).start()

	def _refresh(self) -> None:
		"""Load the jobs again because the person asked, offering to sign in first if need be.

		It is answered in speech: that it is refreshing, if that takes more than a moment,
		and then what changed. A failure is said in its place.
		"""

		def run() -> None:
			# One press is one answer, also when the key repeats.
			if self._refreshing:
				return
			self._refreshing = True
			jobs = None
			try:
				jobs = self._app.client().jobs()
			finally:
				wx.CallAfter(self._refreshed, jobs)

		# Translators: Spoken when Refresh in the jobs window takes more than a moment.
		background(self._app.requireSignIn, run, _("Refreshing..."), name="SceneTell jobs")

	def _refreshed(self, jobs: list[dict[str, Any]] | None) -> None:
		"""Show the jobs that Refresh loaded, and say what changed. None as for `_setJobs`. Main thread."""
		if not self:
			return
		self._refreshing = False
		before = self._jobs if self._loaded else None
		self._setJobs(jobs)
		if jobs is not None:
			feedback.speak(refreshText(before, jobs, self._countText()))

	def _setJobs(self, jobs: list[dict[str, Any]] | None) -> None:
		"""Show the jobs. None means they could not be loaded: jobs from before stay. Main thread."""
		if not self:
			return
		if jobs is None:
			self._failed = True
			self._fill()
			return
		self._jobs = jobs
		self._loaded = True
		here = {str(job.get("job_id")) for job in jobs}
		self._details = {jobId: detail for jobId, detail in self._details.items() if jobId in here}
		self._fresh.clear()
		self._fill(again=True)

	def uploadsChanged(self) -> None:
		if self:
			self._fill()

	def _narrowed(self) -> bool:
		"""Whether the person has the list show less than every job."""
		return bool(self.filter.Value.strip()) or self.readyOnly.Value

	def _visibleRows(self) -> list[tuple[str, Any]]:
		words = self.filter.Value.strip()
		rows: list[tuple[str, Any]] = [
			("upload", u) for u in self._app.uploads if words.lower() in u.video.name.lower()
		]
		rows += [("job", j) for j in self._jobs if words.lower() in str(j.get("name") or "").lower()]
		self._unmatched = "" if rows else words
		if self.readyOnly.Value:
			rows = [row for row in rows if row[0] == "job" and isReady(row[1])]
		return rows

	def _countText(self) -> str:
		"""How many of the jobs the list shows, uploads among them. Nothing until the jobs have loaded."""
		if not self._loaded:
			return ""
		total = len(self._app.uploads) + len(self._jobs)
		return countText(len(self._rows), total, self._narrowed(), self._unmatched)

	def _fill(self, again: bool = False, tell: bool = False) -> None:
		"""Bring the jobs up to date, then the selected job's files. `again` as for `_showFiles`.

		`tell` is for when the person narrowed the list: then they hear how many jobs it shows.
		"""
		keep = self._selected()
		rows = self._visibleRows()
		labels = []
		for kind, item in rows:
			if kind == "upload":
				# Translators: An upload in the jobs list. {name} is the file, {percent} a number.
				uploading = _("Uploading {name}, {percent} percent")
				labels.append(uploading.format(name=item.video.name, percent=item.percent))
			else:
				made = jobWords.when(str(item.get("created_at") or ""))
				labels.append(f"{jobName(item)}, {stateLabel(item)}, {made}")
		if not self._loaded:
			if self._failed:
				# Translators: Shown in the jobs list when the jobs could not be loaded. Refresh is a button.
				labels.append(_("Couldn't load your jobs. Choose Refresh to try again."))
			else:
				# Translators: Shown in the jobs list while the jobs load.
				labels.append(_("Loading..."))
		elif not rows:
			if not self._jobs and not self._app.uploads:
				labels = [noJobs()]
			elif self._unmatched:
				labels = [noMatch(self._unmatched)]
			else:
				# Translators: Shown in the jobs list when "Show only ready jobs" leaves no jobs.
				labels = [_("No jobs match.")]
		self._rows = rows
		if tell:
			self._count.tell(self._countText())
		else:
			self._count.know(self._countText())
		index = 0
		if keep is not None:
			for i, row in enumerate(rows):
				if row[1] is keep[1] or (
					row[0] == "job" == keep[0] and row[1].get("job_id") == keep[1].get("job_id")
				):
					index = i
					break
		if self.list.Count == len(labels):
			# Only the rows that changed, so NVDA doesn't read the selected job again because of another.
			for i, label in enumerate(labels):
				if self.list.GetString(i) != label:
					self.list.SetString(i, label)
		else:
			self.list.Set(labels)
		if self.list.Selection != index:
			self.list.Selection = index
		self._showFiles(again)

	def _selected(self) -> tuple[str, Any] | None:
		i = self.list.Selection
		return self._rows[i] if 0 <= i < len(self._rows) else None

	def _selectedJob(self) -> dict[str, Any] | None:
		row = self._selected()
		return row[1] if row is not None and row[0] == "job" else None

	def _onSelect(self, evt: wx.CommandEvent) -> None:
		self._showFiles()

	def _showFiles(self, again: bool = False) -> None:
		"""Have the Files list show the selected job's files, and learn what can be done with the job.

		Both come from the job's detail. Files already there stay, with what the user
		checked. `again` asks SceneTell for the detail once more, and the list changes only
		if the files did.
		"""
		job = self._selectedJob()
		jobId = str(job["job_id"]) if job is not None else ""
		if jobId != self._filesOf or (again and self._filesFailed):
			self._filesOf = jobId
			self._fromRun = ""
			self._files = []
			self._shown = None
			self._filesFailed = False
			self._setRuns([], {})
			# Only a finished job is sure to have files. Another may have an earlier run's.
			# Translators: Shown in the files list while a job's files load.
			self.files.Set([_("Loading...")] if job is not None and isReady(job) else [])
			again = True
		self._syncButtons()
		if not jobId or not again:
			return
		if jobId in self._fresh:
			self._setDetail(jobId, self._details[jobId])
			return
		shown = bool(self._files)
		ready = job is not None and isReady(job)

		def run() -> None:
			detail = None
			try:
				detail = self._app.client().job(jobId)
			except Exception as e:
				if shown or not ready:
					feedback.problem("SceneTell: a job could not be brought up to date")
				else:
					feedback.reportError(e)
			wx.CallAfter(self._setDetail, jobId, detail)

		threading.Thread(target=run, name="SceneTell job", daemon=True).start()

	def _setDetail(self, jobId: str, detail: dict[str, Any] | None) -> None:
		"""Take in a job's detail, and show its files. None means it could not be loaded. Main thread."""
		if not self:
			return
		if detail is not None:
			self._details[jobId] = detail
			self._fresh.add(jobId)
		if jobId != self._filesOf:
			return
		if detail is None:
			job = self._selectedJob()
			if not self._files and job is not None and isReady(job):
				# A finished job's files are what the person came for, so the list says they are not there.
				self._filesFailed = True
				# Translators: Shown in the files list when a job's files could not be loaded. Refresh is a button.
				self.files.Set([_("Couldn't load the files. Choose Refresh to try again.")])
				self.files.Selection = 0
			self._syncButtons()
			return
		self._filesFailed = False
		self._setRuns(media.runsWithFiles(detail), jobstate.runNames(detail.get("runs") or []))
		self._showRunFiles()

	def _setRuns(self, runs: list[Mapping[str, Any]], names: Mapping[str, tuple[str, int]]) -> None:
		""" "Files from" lists these runs, the job's runs that have files, when there is more than one."""
		ids = [str(run.get("run_id")) for run in runs] if len(runs) > 1 else []
		if self._fromRun not in ids[1:]:
			# The run that was chosen is gone, or is the newest now.
			self._fromRun = ""
		self._runIds = ids
		titles = [jobWords.runTitle(names.get(runId)) for runId in ids]
		if list(self.fromRun.Items) != titles:
			self.fromRun.Set(titles)
		if ids:
			index = ids.index(self._fromRun) if self._fromRun else 0
			if self.fromRun.Selection != index:
				self.fromRun.Selection = index
		self._showFrom(bool(ids))

	def _showFrom(self, on: bool) -> None:
		"""Show "Files from" and its label, or hide them. Hidden, Tab and NVDA pass them by."""
		if self.fromRun.IsShown() == on:
			return
		if not on and wx.Window.FindFocus() is self.fromRun:
			self.list.SetFocus()
		self._fromLabel.Show(on)
		self.fromRun.Show(on)

	def _onFromRun(self, evt: wx.CommandEvent) -> None:
		"""Another run was chosen in "Files from": the Files list shows its files at once."""
		index = self.fromRun.Selection
		if not 0 <= index < len(self._runIds):
			return
		self._fromRun = self._runIds[index] if index else ""
		self._showRunFiles()

	def _runTitle(self) -> str:
		"""The name of the run chosen in "Files from", when it is not the newest."""
		return self.fromRun.StringSelection if self._fromRun else ""

	def _showRunFiles(self) -> None:
		"""Fill the Files list with the files of the run chosen in "Files from", or the job's newest.

		Nothing is checked for the person. What they checked stays checked while the list
		is of the same job and run, also when Refresh finds other files there.
		"""
		detail = self._details.get(self._filesOf) or {}
		source: Mapping[str, Any] = detail
		if self._fromRun:
			runs = detail.get("runs") or []
			source = next((run for run in runs if str(run.get("run_id")) == self._fromRun), {})
		files = media.jobFiles(source)
		shown = (self._filesOf, self._fromRun)
		same = shown == self._shown
		if same and files == self._files:
			self._syncButtons()
			return
		wanted: set[str] = set()
		selected = 0
		if same and self._files:
			# Other files than at the last look, as after a revision.
			wanted = {str(self._files[i]["kind"]) for i in self.files.CheckedItems}
			selected = max(self.files.Selection, 0)
		self._files = files
		self._shown = shown
		labels = settings.kindLabels()
		items: list[str] = []
		for file in files:
			label = labels.get(str(file["kind"]), str(file["kind"]))
			if file.get("size_bytes"):
				label += ", " + feedback.size(int(file["size_bytes"]))
			if not file["allowed"]:
				if file["kind"] == media.ENHANCED_TRANSCRIPT:
					# Translators: Added to the enhanced transcript when the plan does not include it.
					label += ", " + _("needs a plan, or free for deafblind people from support@scenetell.ai")
				else:
					# Translators: Added to a file the user's plan does not include.
					label += ", " + _("needs a plan")
			items.append(label)
		self.files.Set(items)
		self.files.CheckedItems = [i for i, f in enumerate(files) if f["kind"] in wanted and f["allowed"]]
		if items:
			self.files.Selection = min(selected, len(items) - 1)
		self._syncButtons()

	def _script(self) -> dict[str, Any] | None:
		"""The description script among the files shown, when the plan allows it."""
		return next((f for f in self._files if f["kind"] == "script" and f["allowed"]), None)

	def _checked(self) -> list[dict[str, Any]]:
		"""The files shown that are checked."""
		return [self._files[i] for i in self.files.CheckedItems] if self._files else []

	def _runs(self, job: Mapping[str, Any]) -> list[Mapping[str, Any]] | None:
		"""The job's runs, newest first, or None while its detail has not been read."""
		detail = self._details.get(str(job.get("job_id")))
		return None if detail is None else list(detail.get("runs") or [])

	# ------------------------------------------------------------------ what applies

	def _syncButtons(self) -> None:
		"""Disable what has nothing to act on, so Tab skips it, and have Download say how many files it is for."""
		row = self._selected()
		job = self._selectedJob()
		runs = self._runs(job) if job is not None else None
		# Only the checked files that the plan includes are downloaded.
		downloads = sum(1 for file in self._checked() if file["allowed"])
		label = downloadLabel(downloads)
		if self.downloadButton.Label != label:
			# NVDA says nothing of a new label on a button that the person is not on.
			self.downloadButton.Label = label
		self._enable(self.files, bool(self._files) or self._filesFailed)
		self._enable(self.downloadButton, downloads > 0)
		self._enable(self.scriptButton, self._script() is not None)
		self._enable(self.detailsButton, job is not None)
		self._enable(self.reviseButton, job is not None and jobstate.canRevise(job, runs))
		self._enable(self.webButton, job is not None)
		self._enable(self.startButton, job is not None and jobstate.canStart(job, runs))
		self._enable(self.cancelWaitButton, job is not None and isWaiting(job))
		self._enable(self.cancelUploadButton, row is not None and row[0] == "upload")

	def _enable(self, control: wx.Window, on: bool) -> None:
		if control.IsEnabled() == on:
			return
		if not on and wx.Window.FindFocus() is control:
			# Windows drops the focus of a control that is disabled, so move it first.
			self.list.SetFocus()
		control.Enable(on)

	def _onCharHook(self, evt: wx.KeyEvent) -> None:
		focus = wx.Window.FindFocus()
		if evt.KeyCode in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and focus in (self.list, self.files):
			self._mainAction()
			return
		evt.Skip()

	def _mainAction(self) -> None:
		"""Enter on a job or on one of its files: the one thing that most likely is meant.

		In the Files list it downloads the checked files, or the file it is on if none is
		checked. On a job it downloads the checked files. With none checked it goes to
		the files of a finished job, since which of them to download is the person's to
		say. It starts a job that never ran. And it says how any other job stands, and why.
		"""
		row = self._selected()
		if row is None:
			return
		if row[0] == "upload":
			# Translators: Spoken when Enter is pressed on a video that is being uploaded. {name} is the
			# file, and {percent} a number.
			text = _("{name}: {percent} percent uploaded.")
			feedback.speak(text.format(name=row[1].video.name, percent=row[1].percent))
			return
		job = row[1]
		jobId = str(job["job_id"])
		downloads = [file for file in self._checked() if file["allowed"]]
		inFiles = wx.Window.FindFocus() is self.files
		if downloads:
			self._download()
		elif inFiles and self._files:
			on = self.files.Selection
			if 0 <= on < len(self._files):
				self._app.download(jobId, [str(self._files[on]["key"])], self._fromRun)
		elif isReady(job) and self._files:
			# NVDA reads the list and the file it is on, which says what there is to choose from.
			self.files.SetFocus()
		elif isReady(job) and (self._filesFailed or jobId not in self._details):
			# Translators: Spoken when Enter is pressed on a finished job whose files are loading.
			feedback.speak(_("Its files are loading."))
			if self._filesFailed:
				self._showFiles(again=True)
		elif jobstate.canStart(job, self._runs(job)):
			self._start()
		elif job.get("state") == "running" or job.get("media_state") == "pending":
			# Translators: Enter on a job still being checked or described. {state} is its state, such as "describing".
			still = _("Still {state}. SceneTell will tell you when it's ready.")
			feedback.speak(still.format(state=stateLabel(job)))
		else:
			# A job with nothing to download or start: failed, refused, waiting for credits, and the like.
			self._app.sayJob(job, self._details.get(jobId))

	def _onContextMenu(self, evt: wx.ContextMenuEvent) -> None:
		"""List the buttons that apply now, each under its own label and with its own access key."""
		menu = wx.Menu()
		ids: list[int] = []
		for button, handler in self._commands:
			if not button.IsEnabled():
				continue
			item = menu.Append(wx.ID_ANY, button.Label)
			self.Bind(wx.EVT_MENU, lambda e, h=handler: wx.CallAfter(h), item)
			ids.append(item.GetId())
		popupMenu(self, menu)
		for itemId in ids:
			self.Unbind(wx.EVT_MENU, id=itemId)
		menu.Destroy()

	# ------------------------------------------------------------------ actions

	def _download(self) -> None:
		"""Download the checked files. The button is disabled while none is checked."""
		job = self._selectedJob()
		chosen = [str(file["key"]) for file in self._checked()]
		if job is not None and chosen:
			self._app.download(str(job["job_id"]), chosen, self._fromRun)

	def _readScript(self) -> None:
		job = self._selectedJob()
		script = self._script()
		if job is None or script is None:
			return
		name = jobName(job)
		if self._fromRun:
			name = jobWords.ofRun(name, self._runTitle())
		self._app.readScript(str(script["output_id"]), name)

	def _openDetails(self) -> None:
		job = self._selectedJob()
		if job is not None:
			self._app.openDetails(str(job["job_id"]), jobName(job))

	def _revise(self) -> None:
		job = self._selectedJob()
		if job is not None:
			self._app.openRevision(str(job["job_id"]), jobName(job))

	def _start(self) -> None:
		job = self._selectedJob()
		if job is not None:
			self._app.startJob(str(job["job_id"]), jobName(job))

	def _cancelWait(self) -> None:
		job = self._selectedJob()
		if job is not None:
			self._app.cancelWait(str(job["job_id"]), jobName(job))

	def _web(self) -> None:
		"""Open the job's page on the website: its credits page while it waits for credits, where they are bought."""
		job = self._selectedJob()
		if job is None:
			return
		path = f"job/{job['job_id']}"
		self._app.openOnWeb(f"{path}/credits" if isWaiting(job) else path)

	def _cancelUpload(self) -> None:
		row = self._selected()
		if row is not None and row[0] == "upload":
			row[1].cancel.set()

	def _onClose(self, evt: wx.CloseEvent) -> None:
		self._app.jobsDialog = None
		self.Destroy()


def show(app: Any) -> None:
	if app.jobsDialog:
		app.jobsDialog.Raise()
		app.jobsDialog.list.SetFocus()
		app.jobsDialog.reload()
		return
	mainFrame().prePopup()
	dialog = JobsDialog(mainFrame(), app)
	app.jobsDialog = dialog
	dialog.Show()
	mainFrame().postPopup()
