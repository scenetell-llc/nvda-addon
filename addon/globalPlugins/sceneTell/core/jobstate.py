"""What changed between two looks at the job list, and what is worth saying.

The watcher keeps each job's last status, so a job that finished while NVDA was off is
still announced after the next start. The very first look has nothing to compare with,
so it only records.

Worth saying:
- a job became ``complete``: its files are ready. A revision finishing says so again.
- a job became ``failed``, or its media failed the check: it will not be described.
- a job started waiting for credits: the user has something to do.

``stuck`` is not announced: nothing about it is the person's to do.

It also reads a job's runs as the job's page on SceneTell's website does: what each
run is called, and whether the job can be started or revised.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

ACTIVE_STATES = frozenset({"running", "awaiting_credits"})

# The two kinds of run the add-on names: the first description of a video, and its revisions.
INITIAL_PIPELINE = "pipeline_v1"
REVISION_PIPELINE = "pipeline_v1_revision"
# A run's kind, for its name.
INITIAL = "initial"
REVISION = "revision"
OTHER = "other"
# The upload check that failed on SceneTell's side, which SceneTell sees to itself.
INTAKE_FAILED = "intake_failed"

READY = "ready"
FAILED = "failed"
MEDIA_FAILED = "media_failed"
AWAITING_CREDITS = "awaiting_credits"


@dataclass(frozen=True)
class Change:
	"""A job that moved. `code` says why its upload was refused, or why it failed, once that is known.

	`warnings` are those of a finished job's newest run, as SceneTell gives them.
	"""

	jobId: str
	name: str
	kind: str
	code: str = ""
	warnings: tuple[Mapping[str, Any], ...] = ()


def status(job: Mapping[str, Any]) -> str:
	return f"{job.get('state', '')}/{job.get('media_state', '')}"


def isActive(job: Mapping[str, Any]) -> bool:
	"""Whether the job is still moving: uploading's intake, describing, or waiting for credits."""
	return job.get("state") in ACTIVE_STATES or job.get("media_state") == "pending"


def anyActive(jobs: Iterable[Mapping[str, Any]]) -> bool:
	return any(isActive(job) for job in jobs)


def _kind(before: str | None, job: Mapping[str, Any]) -> str | None:
	state = job.get("state")
	media = job.get("media_state")
	oldState, _, oldMedia = (before or "/").partition("/")
	if media == "failed" and oldMedia != "failed":
		return MEDIA_FAILED
	if state == oldState:
		return None
	if state == "complete":
		return READY
	if state == "failed":
		return FAILED
	if state == "awaiting_credits":
		return AWAITING_CREDITS
	return None


def diff(
	previous: Mapping[str, str] | None,
	jobs: Iterable[Mapping[str, Any]],
) -> tuple[list[Change], dict[str, str]]:
	"""The changes worth saying, and the statuses to remember for next time.

	With no `previous`, this is the first look ever, which records without announcing.
	A job seen for the first time after that is compared with nothing, so one created
	on the web and finished between two looks is still announced.
	"""
	current: dict[str, str] = {}
	changes: list[Change] = []
	for job in jobs:
		jobId = str(job.get("job_id", ""))
		if not jobId:
			continue
		current[jobId] = status(job)
		if previous is None:
			continue
		kind = _kind(previous.get(jobId), job)
		if kind is not None:
			# The list says why an upload was refused. Why a run failed is in the job's own detail.
			code = str(job.get("media_error") or "") if kind == MEDIA_FAILED else ""
			changes.append(Change(jobId, str(job.get("name") or ""), kind, code))
	return changes, current


@dataclass(frozen=True)
class Moved:
	"""What a second look at the jobs shows that the first did not: the jobs window's Refresh says it."""

	new: list[Mapping[str, Any]]
	changed: list[Mapping[str, Any]]
	gone: int

	def __bool__(self) -> bool:
		return bool(self.new or self.changed or self.gone)


def moved(before: Iterable[Mapping[str, Any]], after: Iterable[Mapping[str, Any]]) -> Moved:
	"""The jobs that are new, those whose status is another, and how many are no longer there.

	Unlike `diff`, this is for a person who asked, so every change of status counts.
	"""
	old = {str(job.get("job_id", "")): status(job) for job in before}
	new: list[Mapping[str, Any]] = []
	changed: list[Mapping[str, Any]] = []
	seen: set[str] = set()
	for job in after:
		jobId = str(job.get("job_id", ""))
		seen.add(jobId)
		if jobId not in old:
			new.append(job)
		elif old[jobId] != status(job):
			changed.append(job)
	return Moved(new, changed, len(old.keys() - seen))


# ---------------------------------------------------------------------- a job's runs
#
# A job's detail lists its runs newest first. These follow the job page of SceneTell's
# website, so the add-on offers what the page offers.


def runNames(runs: Iterable[Mapping[str, Any]]) -> dict[str, tuple[str, int]]:
	"""Each run's kind and its number within that kind, by run id: the initial draft, revision 1, revision 2.

	Runs are counted here, oldest first, and failed, delayed and withdrawn ones count
	too, so a name never changes.
	"""
	counts = {INITIAL: 0, REVISION: 0, OTHER: 0}
	names: dict[str, tuple[str, int]] = {}
	for run in reversed(list(runs)):
		pipeline = run.get("pipeline")
		kind = (
			INITIAL if pipeline == INITIAL_PIPELINE else REVISION if pipeline == REVISION_PIPELINE else OTHER
		)
		counts[kind] += 1
		names[str(run.get("run_id"))] = (kind, counts[kind])
	return names


def inFlight(runs: Iterable[Mapping[str, Any]]) -> bool:
	"""Whether a run is being described or waits for credits. Nothing more can be asked of the job meanwhile."""
	return any(run.get("state") in ACTIVE_STATES for run in runs)


def neverRan(runs: Iterable[Mapping[str, Any]]) -> bool:
	"""Whether the job has yet to be described: it has no run, or only runs withdrawn while they waited for credits."""
	return all(run.get("state") == "withdrawn" for run in runs)


def isFrozen(runs: Iterable[Mapping[str, Any]]) -> bool:
	"""Whether SceneTell's team cancelled a run of the job. Nothing more can be run on it then."""
	return any(run.get("state") == "cancelled" for run in runs)


def finishedDescriptions(runs: Iterable[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
	"""The job's finished descriptions: its complete runs that a revision can follow, newest first."""
	follows = (INITIAL_PIPELINE, REVISION_PIPELINE)
	return [run for run in runs if run.get("state") == "complete" and run.get("pipeline") in follows]


def revisionParents(runs: Iterable[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
	"""The runs that can be revised, newest first. One from before SceneTell could revise them can't be."""
	return [run for run in finishedDescriptions(runs) if run.get("revisable")]


def canStart(job: Mapping[str, Any], runs: Iterable[Mapping[str, Any]] | None) -> bool:
	"""Whether the job's first description can be started: its upload is checked, and it has never run.

	`runs` are the job's, or None while they are not known. The list of jobs alone can't
	tell a withdrawn first description from a withdrawn revision.
	"""
	if job.get("media_state") != "ready":
		return False
	return job.get("state") == "new" if runs is None else neverRan(runs)


def canRevise(job: Mapping[str, Any], runs: Iterable[Mapping[str, Any]] | None) -> bool:
	"""Whether a revision can be asked for: no run is in flight, and there is a finished description.

	`runs` as for `canStart`. A finished description that can't be revised still counts:
	the person is then told so, and where to ask.
	"""
	if runs is None:
		return job.get("state") == "complete"
	runs = list(runs)
	return not inFlight(runs) and not isFrozen(runs) and bool(finishedDescriptions(runs))


class StateFile:
	"""The last statuses seen, per server and organization, in one small JSON file."""

	def __init__(self, path: str) -> None:
		self._path = path

	def _all(self) -> dict[str, Any]:
		try:
			with open(self._path, encoding="utf-8") as f:
				data = json.load(f)
		except (OSError, ValueError):
			return {}
		return data if isinstance(data, dict) else {}

	def load(self, key: str) -> dict[str, str] | None:
		entry = self._all().get(key)
		return {str(k): str(v) for k, v in entry.items()} if isinstance(entry, dict) else None

	def save(self, key: str, statuses: Mapping[str, str]) -> None:
		data = self._all()
		data[key] = dict(statuses)
		tmp = self._path + ".tmp"
		with open(tmp, "w", encoding="utf-8") as f:
			json.dump(data, f, separators=(",", ":"))
		os.replace(tmp, self._path)
