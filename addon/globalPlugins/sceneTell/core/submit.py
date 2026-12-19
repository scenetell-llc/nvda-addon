"""Describing a video: everything between choosing a file and SceneTell taking it.

It follows the New job page of SceneTell's website, step for step:

1. `prepare` gathers what the windows need at once, in parallel. Of the organization:
   its defaults, what its plan allows, the voices and the upload limit. Of each video:
   its price, and whether an unfinished job may already be of it. Of one video alone:
   its audio and caption tracks, read from the file. `choose` asks only the videos'
   part again, for videos chosen in the New job form.
2. `upload` sends the file, and then asks SceneTell to make the job of it. Uploading is
   the owner's consent to the description's price, as on the website: the price that
   was shown goes with the request, and the job does not start if it has risen since.

A video whose length can't be read here has no price to show. The person is then shown
what a description costs by the second, as on the website, and SceneTell charges for
the length it measures. A video whose price SceneTell could not give is uploaded and
not started, since nobody has agreed to a price.

The organization's defaults are sent with the job. A default that needs a plan the
organization no longer has is left out, as the website leaves it out, so that the
whole job is not refused for it.
"""

from __future__ import annotations

import os
import threading
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from typing import Any

from . import media, transport
from . import tracks as trackReader
from .client import Client
from .tracks import Tracks

ADULT = "content.adult"
VOICE = "speech.voice"
OVERLAP = "speech.overlap"
AUDIO_FORMAT = "output.audio_format"
INSTRUCTIONS = "description.instructions"
AUDIO_TRACK = "source.audio_track"
CAPTIONS = "source.captions"
CAPTION_TRACK = "source.caption_track"
CLEAN_CAPTIONS = "source.clean_captions"
INSTRUCTIONS_MAX_CHARS = 2000
# The longest name a job can have.
NAME_MAX = 128
# What SceneTell does with a video's closed captions: nothing, what it chooses itself, or the track the person chose.
CAPTIONS_OFF, CAPTIONS_AUTO, CAPTIONS_TRACK = "ignore", "auto", "track"
# The pauses before asking again for an uploaded video's job, about a minute in all, as the web app has them.
PROCESS_PAUSES_S = (1, 2, 4, 8, 15, 30)
# How many videos' prices are asked for at once, as many requests as a browser sends one site.
QUOTES_AT_ONCE = 6
# The rate shown when no length could be read is the price of an hour, divided out, as the web app works it out.
RATE_PROBE_S = 3600
# How long a video's tracks may take to read. A disk that was asleep, or a network folder, can take longer,
# and the windows don't wait for it.
TRACKS_WITHIN_S = 3.0


@dataclass
class Video:
	path: str
	size: int
	durationS: float | None = None

	@property
	def name(self) -> str:
		return os.path.basename(self.path)


@dataclass
class Quote:
	"""The price of describing one video. All None when SceneTell gave none, as for a length that can't be read."""

	costCredits: int | None = None
	balanceCredits: int | None = None
	covered: bool | None = None
	# The kind of credit the price is in, which goes back to SceneTell with the price.
	creditType: str | None = None


@dataclass(frozen=True)
class Rate:
	"""What a description costs when a video's length can't be read here."""

	# Credits for each second of video.
	perSecond: float
	# The least any description costs.
	minimum: int
	balanceCredits: int | None = None


@dataclass(frozen=True)
class Duplicate:
	"""An unfinished job that may be of the same video as one about to be sent. A guess, by the file's size."""

	jobId: str
	name: str
	# When the job's video was sent, as SceneTell writes times.
	createdAt: str
	# Whether the job was checked and waits to be started, and is not being described.
	notStarted: bool


def languagesOf(voices: list[dict[str, Any]]) -> list[dict[str, Any]]:
	"""The languages the voices speak, each once, in the voices' order, which puts the default first."""
	languages = {v["language"]["language"]: v["language"] for v in voices if v.get("language")}
	return list(languages.values())


@dataclass
class Preparation:
	"""What the windows show. The first six say what there is to describe and what the organization may choose."""

	videos: list[Video]
	quotes: list[Quote]
	defaults: dict[str, str]
	features: dict[str, Any]
	voices: list[dict[str, Any]]
	maxUploadBytes: int
	# The videos left out of `videos` because they are larger than SceneTell takes.
	tooLarge: list[Video] = field(default_factory=lambda: [])
	# Whether the person may change the organization's defaults.
	canEditDefaults: bool = True
	# Whether the organization has a plan, or None when SceneTell didn't say.
	hasPlan: bool | None = None
	# What a description costs by the second. Asked for only when a video's length could not be read.
	rate: Rate | None = None
	# For each video, the newest unfinished job that may be of the same video, or None.
	duplicates: list[Duplicate | None] = field(default_factory=lambda: [])
	# The one video's tracks. None for several videos, and for a file whose tracks can't be read here.
	tracks: Tracks | None = None

	@property
	def totalCost(self) -> int | None:
		"""What the videos cost together, or None when there are none or any has no price."""
		costs = [q.costCredits for q in self.quotes]
		if not costs or any(c is None for c in costs):
			return None
		return sum(c for c in costs if c is not None)

	@property
	def balance(self) -> int | None:
		for q in self.quotes:
			if q.balanceCredits is not None:
				return q.balanceCredits
		return self.rate.balanceCredits if self.rate is not None else None

	@property
	def billing(self) -> bool:
		"""Whether credits can be bought. Only a plain no from SceneTell counts as one."""
		return self.features.get("billing") is not False

	@property
	def short(self) -> bool:
		"""Whether the balance is known to be less than the prices that are known."""
		known = [q.costCredits for q in self.quotes if q.costCredits is not None]
		balance = self.balance
		return bool(known) and balance is not None and balance < sum(known)

	def allows(self, feature: str) -> bool:
		"""Whether the organization may use a setting that takes a plan."""
		return allowed(self.features, self.hasPlan, feature)

	def shown(self, index: int) -> bool:
		"""Whether the person was shown what describing a video costs, so that uploading it may start that."""
		return consents(self.videos[index], self.quotes[index], self.rate)


@dataclass
class Choices:
	"""What the user chose for the job. An empty name means the file's name."""

	params: dict[str, str]
	dispatch: bool = True
	name: str = ""


def allowed(features: Mapping[str, Any], hasPlan: bool | None, feature: str) -> bool:
	"""Whether an organization may use a setting that takes a plan, as the new-job page works it out.

	`features` says which settings that take a plan the organization may use, and is kept
	for some minutes. `hasPlan` is read each time, so a plan bought a minute ago counts.
	"""
	return bool(features.get(feature)) or hasPlan is True


def usableDefaults(
	defaults: Mapping[str, str], features: Mapping[str, Any], hasPlan: bool | None = None
) -> dict[str, str]:
	params = dict(defaults)
	if not allowed(features, hasPlan, "description_instructions"):
		params.pop(INSTRUCTIONS, None)
	if not allowed(features, hasPlan, "mp3_downloads") and params.get(AUDIO_FORMAT) == "mp3":
		params.pop(AUDIO_FORMAT, None)
	return params


def trackParams(audio: int, captions: str, captionTrack: int | None, asides: bool) -> dict[str, str]:
	"""The job params for a choice of tracks, leaving out what SceneTell does by default.

	`audio` and `captionTrack` count the tracks of their kind from 0. `asides` has the
	speaker names and sounds that captions write out read aloud too.
	"""
	if captions == CAPTIONS_TRACK and captionTrack is None:
		captions = CAPTIONS_OFF
	params: dict[str, str] = {}
	if audio:
		params[AUDIO_TRACK] = str(audio)
	if captions != CAPTIONS_OFF:
		params[CAPTIONS] = captions
		if captions == CAPTIONS_TRACK:
			params[CAPTION_TRACK] = str(captionTrack)
		if asides:
			params[CLEAN_CAPTIONS] = "false"
	return params


def consents(video: Video, quote: Quote, rate: Rate | None) -> bool:
	"""Whether a person who uploads this video has been shown what its description costs.

	That is its price, or for a video whose length can't be read here, the price by the
	second. Without either, the upload must not start the description.
	"""
	if video.durationS:
		return quote.costCredits is not None
	return rate is not None


def quote(client: Client, video: Video) -> Quote:
	"""The price of one video, from its length. All None when the length is unknown."""
	if not video.durationS:
		return Quote()
	try:
		body = client.quoteUpload(video.durationS)
	except transport.HttpError:
		return Quote()
	return Quote(
		costCredits=int(body["cost_credits"]) if "cost_credits" in body else None,
		balanceCredits=int(body["balance_credits"]) if "balance_credits" in body else None,
		covered=bool(body["covered"]) if "covered" in body else None,
		creditType=str(body["credit_type"]) if body.get("credit_type") else None,
	)


def quotes(client: Client, videos: list[Video]) -> list[Quote]:
	"""The price of each video, several asked for at once."""
	with ThreadPoolExecutor(QUOTES_AT_ONCE, thread_name_prefix="SceneTell quotes") as pool:
		return list(pool.map(lambda video: quote(client, video), videos))


def rate(client: Client) -> Rate | None:
	"""What a description costs by the second and at the least, or None if SceneTell didn't say.

	SceneTell prices lengths, so both are asked as lengths: an hour, divided out, as the
	website shows it, and no length at all, which costs the least there is.
	"""
	try:
		hour, least = client.quoteUpload(RATE_PROBE_S), client.quoteUpload(0)
	except transport.HttpError:
		return None
	if "cost_credits" not in hour or "cost_credits" not in least:
		return None
	balance = hour.get("balance_credits")
	return Rate(
		perSecond=int(hour["cost_credits"]) / RATE_PROBE_S,
		minimum=int(least["cost_credits"]),
		balanceCredits=int(balance) if isinstance(balance, (int, float)) else None,
	)


def duplicate(client: Client, video: Video) -> Duplicate | None:
	"""The newest unfinished job that may be of the same video, if there is one.

	It is advice, as on the web, and nothing waits on it. So no answer is no warning.
	"""
	try:
		found = client.duplicates(video.size)
	except (transport.HttpError, transport.TransportError):
		return None
	for job in found if isinstance(found, list) else []:
		return Duplicate(
			jobId=str(job.get("job_id") or ""),
			name=str(job.get("name") or ""),
			createdAt=str(job.get("created_at") or ""),
			notStarted=job.get("status") == "not_started",
		)
	return None


def tracksWithin(path: str, seconds: float = TRACKS_WITHIN_S) -> Tracks | None:
	"""A video's tracks, or None if they can't be read, or not within `seconds`."""
	read: list[Tracks | None] = []
	thread = threading.Thread(
		target=lambda: read.append(trackReader.read(path)), name="SceneTell tracks", daemon=True
	)
	thread.start()
	thread.join(seconds)
	return read[0] if read else None


TrackReader = Callable[[str], Tracks | None]


@dataclass
class _Chosen:
	quotes: list[Quote]
	rate: Rate | None
	duplicates: list[Duplicate | None]
	tracks: Tracks | None


def _chosen(client: Client, videos: list[Video], readTracks: TrackReader) -> _Chosen:
	"""What depends on the videos. For one video all of it is asked at once, and for many, a few things at a time."""
	with ThreadPoolExecutor(QUOTES_AT_ONCE, thread_name_prefix="SceneTell videos") as pool:
		priced = [pool.submit(quote, client, video) for video in videos]
		sent = [pool.submit(duplicate, client, video) for video in videos]
		rated = pool.submit(rate, client) if any(not v.durationS for v in videos) else None
		read = pool.submit(readTracks, videos[0].path) if len(videos) == 1 else None
		return _Chosen(
			quotes=[asked.result() for asked in priced],
			rate=rated.result() if rated is not None else None,
			duplicates=[found.result() for found in sent],
			tracks=read.result() if read is not None else None,
		)


def _summary(client: Client) -> dict[str, Any]:
	"""The billing summary, for the plan and the lock, or nothing when SceneTell has none to give.

	It is asked for each time, because a plan may have been bought a minute ago.
	"""
	try:
		body = client.billing()
	except transport.HttpError:
		return {}
	return body if isinstance(body, dict) else {}


def prepare(client: Client, videos: list[Video], *, readTracks: TrackReader = tracksWithin) -> Preparation:
	"""Everything the windows show for these videos, which may be none.

	Raises for a locked organization what SceneTell answers its upload.
	"""
	with ThreadPoolExecutor(max_workers=5, thread_name_prefix="SceneTell prepare") as pool:
		features = pool.submit(client.features)
		defaults = pool.submit(client.jobDefaults)
		voices = pool.submit(client.voices)
		limit = pool.submit(client.maxUploadBytes)
		summary = pool.submit(_summary, client)
		chosen = _chosen(client, videos, readTracks)
		if summary.result().get("locked") is True:
			# What SceneTell answers an upload from a locked organization, before any byte is sent.
			raise transport.HttpError(423, {"code": "account_locked"})
		hasPlan = summary.result()["plan"] is not None if "plan" in summary.result() else None
		prep = Preparation(
			videos=videos,
			quotes=chosen.quotes,
			defaults=usableDefaults(defaults.result(), features.result(), hasPlan),
			features=features.result(),
			voices=voices.result(),
			maxUploadBytes=limit.result(),
			# The defaults are in the client's memory by now, so this asks nothing.
			canEditDefaults=client.canEditJobDefaults() is not False,
			hasPlan=hasPlan,
			rate=chosen.rate,
			duplicates=chosen.duplicates,
			tracks=chosen.tracks,
		)
	return _fitting(prep, readTracks)


def organizationDefaults(client: Client) -> Preparation:
	"""What the window with an organization's defaults for new jobs shows. There are no videos in it.

	The defaults are asked for afresh, because the window changes them. A default that
	takes a plan the organization no longer has is left out, as `prepare` leaves it out.
	A locked organization may still read its defaults.
	"""
	with ThreadPoolExecutor(max_workers=4, thread_name_prefix="SceneTell defaults") as pool:
		features = pool.submit(client.features)
		defaults = pool.submit(client.jobDefaults, True)
		voices = pool.submit(client.voices)
		summary = pool.submit(_summary, client).result()
		hasPlan = summary["plan"] is not None if "plan" in summary else None
		return Preparation(
			videos=[],
			quotes=[],
			defaults=usableDefaults(defaults.result(), features.result(), hasPlan),
			features=features.result(),
			voices=voices.result(),
			maxUploadBytes=0,
			# The defaults are in the client's memory by now, so this asks nothing.
			canEditDefaults=client.canEditJobDefaults() is not False,
			hasPlan=hasPlan,
		)


def choose(
	client: Client, prep: Preparation, videos: list[Video], *, readTracks: TrackReader = tracksWithin
) -> Preparation:
	"""`prep` for other videos: what depends on the videos is asked afresh, and the rest is kept."""
	chosen = _chosen(client, videos, readTracks)
	return _fitting(
		replace(
			prep,
			videos=videos,
			quotes=chosen.quotes,
			rate=chosen.rate,
			duplicates=chosen.duplicates,
			tracks=chosen.tracks,
			tooLarge=[],
		),
		readTracks,
	)


def _fitting(prep: Preparation, readTracks: TrackReader) -> Preparation:
	"""`prep` without the videos that are larger than SceneTell takes, which go to `tooLarge`."""
	limit = prep.maxUploadBytes
	keep = [i for i, video in enumerate(prep.videos) if not limit or video.size <= limit]
	if len(keep) == len(prep.videos):
		return prep
	left = replace(
		prep,
		videos=[prep.videos[i] for i in keep],
		quotes=[prep.quotes[i] for i in keep],
		duplicates=[prep.duplicates[i] for i in keep] if prep.duplicates else [],
		tooLarge=[video for i, video in enumerate(prep.videos) if i not in keep],
	)
	# One video is left of several, whose tracks nobody read.
	if len(left.videos) == 1:
		left.tracks = readTracks(left.videos[0].path)
	return left


def processBody(video: Video, quote: Quote, choices: Choices, rate: Rate | None = None) -> dict[str, Any]:
	"""What `process` is sent. The description starts by itself only at a price the person was shown."""
	body: dict[str, Any] = {
		"name": choices.name[:NAME_MAX],
		"params": dict(choices.params),
		"dispatch": choices.dispatch and consents(video, quote, rate),
	}
	if body["dispatch"] and video.durationS and quote.costCredits is not None:
		body["declared_duration_s"] = video.durationS
		body["expected_cost_credits"] = quote.costCredits
		if quote.creditType:
			body["expected_credit_type"] = quote.creditType
	return body


def _makeJob(
	client: Client, ingressId: str, jobId: str, body: dict[str, Any], cancel: threading.Event
) -> None:
	"""Have SceneTell make an uploaded video's job, asking again when no answer comes.

	The upload may have taken an hour, so a brief failure must not lose it. Asking again is
	safe: an upload makes one job, paid for once, however often it is asked for. An earlier
	try may have made the job with only its answer lost. So the job is looked for when the
	upload is no longer there to ask about, and on a cancel.
	"""

	def made() -> bool:
		try:
			client.job(jobId)
		except (transport.HttpError, transport.TransportError):
			return False
		return True

	for pause in (*PROCESS_PAUSES_S, None):
		try:
			return client.processIngress(ingressId, body)
		except transport.TransportError:
			if pause is None:
				raise
		except transport.HttpError as e:
			if e.status == 404 and made():
				return
			if e.status < 500 or pause is None:
				raise
		if cancel.wait(pause):
			if made():
				return
			raise transport.Cancelled()


def upload(
	client: Client,
	video: Video,
	quote: Quote,
	choices: Choices,
	*,
	rate: Rate | None = None,
	onProgress: Callable[[int, int], None] | None = None,
	cancel: threading.Event | None = None,
) -> str:
	"""Upload one video and make its job. Returns the job's id."""
	cancel = cancel or threading.Event()
	created = client.createIngress(video.name, media.contentType(video.path), video.size)
	put = created["upload"]
	transport.putFile(put["url"], video.path, put.get("headers") or {}, onProgress=onProgress, cancel=cancel)
	jobId = str(created["job_id"])
	_makeJob(client, str(created["ingress_id"]), jobId, processBody(video, quote, choices, rate), cancel)
	return jobId
