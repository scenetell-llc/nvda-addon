"""Files: which are videos or images, and where downloads are saved.

The content types are a small table, not the `mimetypes` module, which reads the
registry on first use and can take a noticeable time doing it.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterable, Mapping
from typing import Any

# Every type the new-job page of SceneTell's website offers in its file dialog. SceneTell itself judges a file
# by what is in it, once it is uploaded.
VIDEO_TYPES: dict[str, str] = {
	".mp4": "video/mp4",
	".m4v": "video/x-m4v",
	".mov": "video/quicktime",
	".mkv": "video/x-matroska",
	".webm": "video/webm",
	".avi": "video/x-msvideo",
	".wmv": "video/x-ms-wmv",
	".mpg": "video/mpeg",
	".mpeg": "video/mpeg",
	".ts": "video/mp2t",
	".mts": "video/mp2t",
	".m2ts": "video/mp2t",
	".3gp": "video/3gpp",
	".flv": "video/x-flv",
	".ogv": "video/ogg",
	".f4v": "video/x-f4v",
	".asf": "video/x-ms-asf",
	".vob": "video/mpeg",
	".dv": "video/x-dv",
	".mxf": "application/mxf",
}

IMAGE_TYPES: dict[str, str] = {
	".jpg": "image/jpeg",
	".jpeg": "image/jpeg",
	".png": "image/png",
	".gif": "image/gif",
	".webp": "image/webp",
	".bmp": "image/bmp",
	".tif": "image/tiff",
	".tiff": "image/tiff",
	".heic": "image/heic",
	".heif": "image/heif",
}

# The largest image sent for description.
MAX_IMAGE_BYTES = 20 * 1024 * 1024

# The order the web app lists downloads in. The revision report is not a download.
OUTPUT_ORDER = ("final_video", "mixed_audio", "narration_audio", "script")
# What a revision did about each thing it was asked. It is an output, shown with its run and never downloaded.
REVISION_REPORT = "revision_report"
# A job's files as the web app lists them. Two are not among its outputs: the script
# without timestamps and the enhanced transcript. Each is asked for at an address of its
# own (`Client.downloadFile`).
SCRIPT_UNTIMED = "script_untimed"
ENHANCED_TRANSCRIPT = "enhanced_transcript"
FILE_ORDER = (*OUTPUT_ORDER[:4], SCRIPT_UNTIMED, ENHANCED_TRANSCRIPT)


def extension(path: str) -> str:
	return os.path.splitext(path)[1].lower()


def isVideo(path: str) -> bool:
	return extension(path) in VIDEO_TYPES


def isImage(path: str) -> bool:
	return extension(path) in IMAGE_TYPES


def videos(paths: Iterable[str]) -> list[str]:
	return [p for p in paths if isVideo(p) and os.path.isfile(p)]


def images(paths: Iterable[str]) -> list[str]:
	return [p for p in paths if isImage(p) and os.path.isfile(p)]


def focusedFirst(paths: list[str], focusName: str) -> list[str]:
	"""Put the path that names the focused item first.

	NVDA gives the focused item's name as Explorer shows it, which leaves out the
	extension when Explorer hides extensions.
	"""
	for path in paths:
		base = os.path.basename(path)
		if focusName and focusName in (base, os.path.splitext(base)[0]):
			return [path] + [p for p in paths if p != path]
	return list(paths)


def contentType(path: str) -> str:
	ext = extension(path)
	return VIDEO_TYPES.get(ext) or IMAGE_TYPES.get(ext) or "application/octet-stream"


def downloadable(outputs: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
	"""A job's outputs that are downloads, in the web app's order."""
	listed = [o for o in outputs if o.get("kind") in OUTPUT_ORDER]
	return sorted(listed, key=lambda o: OUTPUT_ORDER.index(str(o.get("kind"))))


def jobFiles(detail: Mapping[str, Any]) -> list[dict[str, Any]]:
	"""A job's files, from its detail, in the web app's order. One of its runs has its own files the same way.

	Each is ``{"key", "kind", "allowed", "size_bytes"}`` with either ``output_id`` or,
	for the enhanced transcript, ``run_id``. ``key`` is unique within the job.
	"""
	files: list[dict[str, Any]] = []
	for output in downloadable(detail.get("outputs") or []):
		outputId = str(output.get("output_id"))
		allowed = bool(output.get("download_allowed"))
		kind = str(output.get("kind"))
		files.append(
			{
				"key": f"{kind}:{outputId}",
				"kind": kind,
				"output_id": outputId,
				"allowed": allowed,
				"size_bytes": output.get("size_bytes"),
			},
		)
		if kind == "script":
			files.append(
				{
					"key": f"{SCRIPT_UNTIMED}:{outputId}",
					"kind": SCRIPT_UNTIMED,
					"output_id": outputId,
					"allowed": allowed,
					"size_bytes": None,
				},
			)
	transcript = detail.get("enhanced_transcript")
	if isinstance(transcript, dict) and transcript.get("run_id"):
		runId = str(transcript["run_id"])
		files.append(
			{
				"key": f"{ENHANCED_TRANSCRIPT}:{runId}",
				"kind": ENHANCED_TRANSCRIPT,
				"run_id": runId,
				"allowed": bool(transcript.get("download_allowed")),
				"size_bytes": None,
			},
		)
	return files


def runsWithFiles(detail: Mapping[str, Any]) -> list[Mapping[str, Any]]:
	"""The job's runs that have files to download, newest first. Only a finished run has any.

	A revision makes a whole new set of files, and the earlier sets stay downloadable.
	"""
	return [run for run in detail.get("runs") or [] if run.get("state") == "complete" and jobFiles(run)]


def revisionReport(run: Mapping[str, Any]) -> Mapping[str, Any] | None:
	"""The output that is a run's revision report, if the run made one."""
	return next((o for o in run.get("outputs") or [] if o.get("kind") == REVISION_REPORT), None)


_UNSAFE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED = frozenset(
	{"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))},
)


# The name for a download whose own name Windows can't take.
_FALLBACK = "SceneTell download"
# Windows takes no path as long as this from a program that has not declared it can use longer ones,
# and NVDA has not.
MAX_PATH = 260
# Kept free at the end of a path: for the number that a name gets when it is taken, and
# for the ".part" that a download is written to first.
_SPARE = len(" (99).part")
# Room for the extension of a file whose name SceneTell has yet to give.
_EXTENSION = len(".webm")
# No name is cut shorter than this to make its path fit.
_SHORTEST = 8
# The longest name of a file or folder that is kept whole.
_LONGEST = 200
# What counts as a name's extension when the name is cut: a dot and a few letters or digits.
_EXTENSION_OF = re.compile(r"\.[A-Za-z0-9]{1,8}$")


def safeFilename(name: str, fallback: str = _FALLBACK) -> str:
	"""A name Windows accepts, kept readable. A name that is too long loses its end, and keeps its extension."""
	cleaned = _UNSAFE.sub("_", name).strip().rstrip(".")
	if not cleaned or os.path.splitext(cleaned)[0].lower() in _RESERVED:
		cleaned = fallback
	if len(cleaned) <= _LONGEST:
		return cleaned
	# A job's name can end in a sentence with a full stop in it, which is no extension.
	found = _EXTENSION_OF.search(cleaned)
	ext = found.group() if found else ""
	return cleaned[: _LONGEST - len(ext)].rstrip(" .") + ext


def uniquePath(folder: str, filename: str) -> str:
	"""`folder/filename`, or `filename (2)` and so on when that name is taken.

	A name too long for a path in `folder` loses its end, and keeps its extension.
	"""
	stem, ext = os.path.splitext(safeFilename(filename))
	stem = stem[: max(_SHORTEST, MAX_PATH - 1 - len(folder) - 1 - len(ext) - _SPARE)]
	candidate = os.path.join(folder, stem + ext)
	n = 2
	while os.path.exists(candidate) or os.path.exists(candidate + ".part"):
		candidate = os.path.join(folder, f"{stem} ({n}){ext}")
		n += 1
	return candidate


def jobFolder(folder: str, job: str, longest: int = 0) -> str:
	"""The folder in `folder` for a job's files when several are saved at once, named after the job.

	It is the same folder every time, so what is downloaded of a job stays together. The
	job downloaded again, and another job of the same name, add to it, and `uniquePath`
	keeps the files that are there. Only if a file has the name does the folder get a
	number.

	`longest` is the length of the longest name, without its extension, of the files that
	will go into it. A long job name is cut so that such a file's path is still one Windows
	takes. A folder's name can't end with a space or a full stop.
	"""
	room = MAX_PATH - 1 - len(folder) - 2 - longest - _EXTENSION - _SPARE
	name = safeFilename(job)[: max(_SHORTEST, room)].rstrip(" .")
	if not name or name.split(".")[0].rstrip().lower() in _RESERVED:
		name = _FALLBACK
	candidate = os.path.join(folder, name)
	n = 2
	while os.path.exists(candidate) and not os.path.isdir(candidate):
		candidate = os.path.join(folder, f"{name} ({n})")
		n += 1
	return candidate


def jobStem(name: str) -> str:
	"""A job's name without the file extension it usually still carries."""
	stem, ext = os.path.splitext(name)
	return stem if ext.lower() in VIDEO_TYPES else name
