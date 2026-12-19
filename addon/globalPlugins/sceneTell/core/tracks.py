"""A video file's audio tracks and closed caption tracks, read from the file's own header.

The add-on can ship no compiled code, so it reads the header itself, for the two
families of file that hold nearly every video with a choice of tracks: MP4, with MOV,
M4V and 3GP, and Matroska, with WebM. Only the header is read, a few seeks whatever the
file's size.

A track is chosen by its number among the tracks of its kind, from 0, and a job is told
that number. The numbers are those FFmpeg gives the tracks (``0:a:N`` and ``0:s:N``).
So this must find the same tracks in the same order, and each rule here is FFmpeg's
own, from its `mov` and `matroska` demuxers, checked against ffprobe on real files.

`read` gives None for anything else, and for a file it is not sure of. The job is then
made from the first audio track, and SceneTell chooses the captions itself if asked to,
as the website does for a file it can't read. A wrong number would be worse
than none, because the job would be made from the wrong track.
"""

from __future__ import annotations

import os
import struct
from collections.abc import Iterator
from dataclasses import dataclass
from typing import BinaryIO


@dataclass(frozen=True)
class Track:
	"""One audio or caption track, as its file describes it."""

	# Its number among the tracks of its kind, from 0.
	number: int
	# The file's own language tag, such as "eng" or "es-MX", or "" for none.
	language: str = ""
	title: str = ""
	# Whether a caption track holds words. Pictures, as on a DVD, can't be read aloud. It says nothing of audio.
	text: bool = True
	isDefault: bool = False
	dub: bool = False
	commentary: bool = False
	forced: bool = False
	hearingImpaired: bool = False
	visualImpaired: bool = False


@dataclass(frozen=True)
class Tracks:
	audio: tuple[Track, ...] = ()
	captions: tuple[Track, ...] = ()

	@property
	def readable(self) -> tuple[Track, ...]:
		"""The caption tracks that hold words."""
		return tuple(track for track in self.captions if track.text)


class _Unsure(Exception):
	"""The file is not one of the two families, is damaged, or holds something not known here."""


# Windows' marks on a file whose content is not on this computer, as OneDrive and Dropbox leave them:
# FILE_ATTRIBUTE_OFFLINE, FILE_ATTRIBUTE_RECALL_ON_OPEN and FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS.
_NOT_HERE = 0x1000 | 0x40000 | 0x400000


def read(path: str) -> Tracks | None:
	"""The tracks of the video at `path`, or None if they can't be told for certain.

	A file that is only in the cloud is left alone, because reading it would download the whole of it,
	for a look at a form. Uploading it downloads it, and that is asked for.
	"""
	try:
		if getattr(os.stat(path), "st_file_attributes", 0) & _NOT_HERE:
			return None
		with open(path, "rb") as f:
			start = f.read(12)
			f.seek(0, 2)
			size = f.tell()
			if start[:4] == _EBML:
				return _matroska(f, size)
			if start[4:8] in _MP4_FIRST:
				return _mp4(f, size)
	except (OSError, _Unsure, struct.error, ValueError, IndexError, UnicodeDecodeError):
		pass
	return None


def _numbered(found: list[Track]) -> tuple[Track, ...]:
	return tuple(Track(**{**track.__dict__, "number": number}) for number, track in enumerate(found))


# ---------------------------------------------------------------------------- MP4 and MOV

# The boxes a file of this family starts with.
_MP4_FIRST = frozenset({b"ftyp", b"moov", b"mdat", b"free", b"skip", b"wide", b"pnot"})
# The most of one small box that is read into memory.
_SMALL = 1 << 20
# Sample entries that are captions when the track's handler says neither picture nor sound, by FFmpeg's
# `ff_codec_movsubtitle_tags`. The first three hold words, and `c608` is drawn by the player.
_MP4_TEXT = frozenset({b"text", b"tx3g", b"stpp"})
_MP4_CAPTIONS = _MP4_TEXT | {b"c608"}
# Sample entries FFmpeg has read as captions in some releases and as data in others.
_MP4_UNSURE = frozenset({b"wvtt", b"dfxp", b"sbtt", b"stxt"})
# Sample entries that hold sound. FFmpeg counts a track of these as audio whatever its handler says, which
# no ordinary file relies on. The list is of the common ones, so such a track makes the file one not to be sure of.
_MP4_SOUND = frozenset(
	b"mp4a ac-3 ec-3 ac-4 alac Opus fLaC .mp3 samr sawb sowt twos lpcm ipcm fpcm in24 in32 fl32 fl64 ulaw alaw "
	b"ima4 QDM2 QDMC dtsc dtsh dtsl dtse dtsx mlpa agsm sqcp sevc NONE".split()
) | {b"raw ", b"mp3 "}
# What a track is for, from its `kind` box, by FFmpeg's `ff_mov_track_kind_table`.
_KINDS = {
	"urn:mpeg:dash:role:2011": {
		"caption": ("hearingImpaired",),
		"commentary": ("commentary",),
		"description": ("visualImpaired",),
		"dub": ("dub",),
		"forced-subtitle": ("forced",),
	},
}
# Languages from before MP4, which QuickTime numbered. FFmpeg's `mov_mdhd_language_map`, the common ones.
_MAC_LANGUAGES = {
	0: "eng",
	1: "fra",
	2: "ger",
	3: "ita",
	4: "dut",
	5: "sve",
	6: "spa",
	7: "dan",
	8: "por",
	9: "nor",
	10: "heb",
	11: "jpn",
	12: "ara",
	13: "fin",
	14: "gre",
	15: "isl",
	17: "tur",
	19: "chi",
	21: "hin",
	22: "tha",
	23: "kor",
	25: "pol",
	26: "hun",
	32: "rus",
	33: "chi",
}


def _boxes(f: BinaryIO, start: int, end: int) -> Iterator[tuple[bytes, int, int]]:
	"""Each box between two places in the file: its type, and where its content starts and ends."""
	at = start
	while at + 8 <= end:
		f.seek(at)
		size, kind = struct.unpack(">I4s", f.read(8))
		header = 8
		if size == 1:
			(size,) = struct.unpack(">Q", f.read(8))
			header = 16
		elif size == 0:
			size = end - at
		if size < header or at + size > end:
			raise _Unsure()
		yield kind, at + header, at + size
		at += size


def _box(f: BinaryIO, start: int, end: int) -> bytes:
	if end - start > _SMALL:
		raise _Unsure()
	f.seek(start)
	data = f.read(end - start)
	if len(data) != end - start:
		raise _Unsure()
	return data


def _mp4(f: BinaryIO, size: int) -> Tracks:
	moov = next(((start, end) for kind, start, end in _boxes(f, 0, size) if kind == b"moov"), None)
	if moov is None:
		raise _Unsure()
	found: list[tuple[int, str, Track]] = []
	chapters: set[int] = set()
	for kind, start, end in _boxes(f, *moov):
		if kind == b"cmov":
			raise _Unsure()  # A compressed header, from old QuickTime.
		if kind == b"trak":
			trackId, what, track, refs = _trak(f, start, end)
			found.append((trackId, what, track))
			if refs is not None:
				# FFmpeg keeps the last list of chapter tracks it meets.
				chapters = refs
	# A text track that another track names as its chapters is data to FFmpeg, not captions.
	return Tracks(
		audio=_numbered([track for _id, what, track in found if what == "audio"]),
		captions=_numbered(
			[track for trackId, what, track in found if what == "captions" and trackId not in chapters]
		),
	)


def _trak(f: BinaryIO, start: int, end: int) -> tuple[int, str, Track, set[int] | None]:
	"""One track: its id, whether it is "audio", "captions" or anything else, and the chapter tracks it names."""
	trackId, enabled = 0, False
	handler = entry = b""
	language = title = ""
	flags: dict[str, bool] = {}
	chapters: set[int] | None = None
	for kind, a, b in _boxes(f, start, end):
		if kind == b"tkhd":
			data = _box(f, a, b)
			enabled = bool(data[3] & 1)
			(trackId,) = struct.unpack_from(">I", data, 20 if data[0] == 1 else 12)
		elif kind == b"tref":
			for ref, c, d in _boxes(f, a, b):
				if ref == b"chap":
					data = _box(f, c, d)
					chapters = {struct.unpack_from(">I", data, i)[0] for i in range(0, len(data) - 3, 4)}
		elif kind == b"udta":
			for item, c, d in _boxes(f, a, b):
				if item == b"name":
					title = _box(f, c, d).decode("utf-8", "replace").strip("\0 ")
				elif item == b"kind":
					scheme, _sep, value = _box(f, c, d)[4:].partition(b"\0")
					for flag in _KINDS.get(scheme.decode("utf-8", "replace"), {}).get(
						value.rstrip(b"\0").decode("utf-8", "replace"), ()
					):
						flags[flag] = True
		elif kind == b"mdia":
			for item, c, d in _boxes(f, a, b):
				if item == b"mdhd":
					data = _box(f, c, d)
					(code,) = struct.unpack_from(">H", data, 32 if data[0] == 1 else 20)
					language = _mp4Language(code)
				elif item == b"hdlr" and not handler:
					handler = _box(f, c, d)[8:12]
				elif item == b"minf":
					entry = _sampleEntry(f, c, d)
	if handler == b"soun":
		what = "audio"
	elif handler in (b"subp", b"clcp") or (handler != b"vide" and entry in _MP4_CAPTIONS):
		what = "captions"
	elif handler != b"vide" and (entry in _MP4_UNSURE or entry in _MP4_SOUND or entry[:2] == b"ms"):
		raise _Unsure()
	else:
		what = ""
	text = what != "captions" or entry in _MP4_TEXT
	return trackId, what, Track(0, language, title, text, isDefault=enabled, **flags), chapters


def _sampleEntry(f: BinaryIO, start: int, end: int) -> bytes:
	"""The format of a track's first sample entry, which says what its samples are."""
	for kind, a, b in _boxes(f, start, end):
		if kind == b"stbl":
			for item, c, d in _boxes(f, a, b):
				if item == b"stsd" and d - c >= 16:
					f.seek(c + 12)
					return f.read(4)
	return b""


def _mp4Language(code: int) -> str:
	"""A track's language from its media header: three letters packed into 15 bits, or QuickTime's number."""
	if code >= 0x400 and code != 0x7FFF:
		letters = [((code >> shift) & 0x1F) + 0x60 for shift in (10, 5, 0)]
		if not all(0x61 <= c <= 0x7A for c in letters):
			return ""
		language = bytes(letters).decode("ascii")
		return "" if language == "und" else language
	return _MAC_LANGUAGES.get(code, "")


# ---------------------------------------------------------------------------- Matroska and WebM

_EBML = b"\x1a\x45\xdf\xa3"
_SEGMENT = 0x18538067
_SEEK_HEAD, _SEEK, _SEEK_ID, _SEEK_POSITION = 0x114D9B74, 0x4DBB, 0x53AB, 0x53AC
_TRACKS, _TRACK_ENTRY, _CLUSTER = 0x1654AE6B, 0xAE, 0x1F43B675
_TYPE, _CODEC, _NAME, _LANGUAGE = 0x83, 0x86, 0x536E, 0x22B59C
_DEFAULT, _FORCED, _HEARING, _VISUAL, _ORIGINAL, _COMMENTARY = 0x88, 0x55AA, 0x55AB, 0x55AC, 0x55AE, 0x55AF
_VIDEO, _AUDIO, _SUBTITLE, _METADATA = 1, 2, 0x11, 0x21
# The caption codecs that hold words. FFmpeg reads each as SubRip, ASS or WebVTT.
_MATROSKA_TEXT = frozenset(
	{"S_TEXT/UTF8", "S_TEXT/ASCII", "S_TEXT/ASS", "S_TEXT/SSA", "S_ASS", "S_SSA", "S_TEXT/WEBVTT"}
)
# The most of the list of tracks that is read into memory. A film with a hundred tracks needs far less.
_TRACKS_MOST = 8 << 20


def _vint(data: bytes, at: int, *, keepMarker: bool) -> tuple[int, int, bool]:
	"""A number of variable length at `at`: its value, where the next thing starts, and whether it says "unknown"."""
	first = data[at]
	length = 9 - first.bit_length()
	if not 1 <= length <= 8 or at + length > len(data):
		raise _Unsure()
	raw = int.from_bytes(data[at : at + length], "big")
	value = raw if keepMarker else raw & ((1 << (7 * length)) - 1)
	return value, at + length, not keepMarker and value == (1 << (7 * length)) - 1


def _element(f: BinaryIO, at: int) -> tuple[int, int, int | None]:
	"""The element at a place in the file: its id, where its content starts, and where it ends, if it says."""
	f.seek(at)
	head = f.read(12)
	if len(head) < 2:
		raise _Unsure()
	ident, after, _unknown = _vint(head, 0, keepMarker=True)
	size, after, unknown = _vint(head, after, keepMarker=False)
	return ident, at + after, None if unknown else at + after + size


def _children(data: bytes) -> Iterator[tuple[int, bytes]]:
	"""Each element in the content of another: its id and its own content."""
	at = 0
	while at < len(data):
		ident, at, _unknown = _vint(data, at, keepMarker=True)
		size, at, unknown = _vint(data, at, keepMarker=False)
		if unknown or at + size > len(data):
			raise _Unsure()
		yield ident, data[at : at + size]
		at += size


def _matroska(f: BinaryIO, size: int) -> Tracks:
	ident, start, end = _element(f, 0)
	if end is None:
		raise _Unsure()
	ident, start, end = _element(f, end)
	if ident != _SEGMENT:
		raise _Unsure()
	segment, at, stop = start, start, min(end or size, size)
	listed: int | None = None
	while at < stop:
		ident, start, end = _element(f, at)
		if ident == _TRACKS:
			return _matroskaTracks(_content(f, start, end))
		if ident == _CLUSTER or end is None:
			break
		if ident == _SEEK_HEAD and listed is None:
			listed = _tracksPlace(_content(f, start, end))
		at = end
	# The list of tracks comes after the picture and sound only if the file's index says where.
	if listed is None:
		raise _Unsure()
	ident, start, end = _element(f, segment + listed)
	if ident != _TRACKS:
		raise _Unsure()
	return _matroskaTracks(_content(f, start, end))


def _content(f: BinaryIO, start: int, end: int | None) -> bytes:
	if end is None or end - start > _TRACKS_MOST:
		raise _Unsure()
	f.seek(start)
	data = f.read(end - start)
	if len(data) != end - start:
		raise _Unsure()
	return data


def _tracksPlace(seekHead: bytes) -> int | None:
	"""Where the file's index says its list of tracks is, counted from the start of the segment's content."""
	for ident, seek in _children(seekHead):
		if ident == _SEEK:
			fields = dict(_children(seek))
			if int.from_bytes(fields.get(_SEEK_ID, b""), "big") == _TRACKS and _SEEK_POSITION in fields:
				return int.from_bytes(fields[_SEEK_POSITION], "big")
	return None


def _matroskaTracks(data: bytes) -> Tracks:
	audio: list[Track] = []
	captions: list[Track] = []
	for ident, entry in _children(data):
		if ident != _TRACK_ENTRY:
			continue
		fields = dict(_children(entry))
		kind = int.from_bytes(fields.get(_TYPE, b""), "big")
		codec = fields.get(_CODEC, b"").rstrip(b"\0").decode("ascii", "replace")
		# FFmpeg makes no stream of a track with no codec, or of a kind it does not know.
		if not codec or kind not in (_VIDEO, _AUDIO, _SUBTITLE, _METADATA):
			continue
		webvtt = codec.startswith("D_WEBVTT/")
		if kind == _AUDIO:
			into = audio
		elif kind == _SUBTITLE or webvtt:
			into = captions
		else:
			continue

		def flag(ident: int, default: int = 0) -> bool:
			return bool(int.from_bytes(fields[ident], "big") if ident in fields else default)

		# A track that does not name its language is in English, by Matroska's rule, which FFmpeg follows.
		language = fields.get(_LANGUAGE, b"eng").rstrip(b"\0").decode("ascii", "replace")
		into.append(
			Track(
				0,
				"" if language == "und" else language,
				fields.get(_NAME, b"").rstrip(b"\0").decode("utf-8", "replace"),
				text=kind == _AUDIO or codec in _MATROSKA_TEXT or webvtt,
				isDefault=flag(_DEFAULT, 1),
				dub=_ORIGINAL in fields and not flag(_ORIGINAL),
				commentary=flag(_COMMENTARY),
				forced=flag(_FORCED),
				hearingImpaired=flag(_HEARING),
				visualImpaired=flag(_VISUAL),
			)
		)
	return Tracks(_numbered(audio), _numbered(captions))


# ---------------------------------------------------------------------------- languages

# The three-letter codes that files use for languages, as the two-letter ones Windows and NVDA know. Both
# forms are here where a language has two. Any other code is shown as it is.
_TWO_LETTER: dict[str, str] = {
	pair[:3]: pair[4:]
	for pair in (
		"afr:af alb:sq sqi:sq amh:am ara:ar arm:hy hye:hy aze:az baq:eu eus:eu bel:be ben:bn bos:bs bul:bg "
		"bur:my mya:my cat:ca chi:zh zho:zh cze:cs ces:cs dan:da dut:nl nld:nl eng:en epo:eo est:et fin:fi "
		"fre:fr fra:fr geo:ka kat:ka ger:de deu:de gle:ga glg:gl gre:el ell:el guj:gu heb:he hin:hi hrv:hr "
		"hun:hu ice:is isl:is ind:id ita:it jpn:ja kan:kn kaz:kk khm:km kor:ko lao:lo lat:la lav:lv lit:lt "
		"ltz:lb mac:mk mkd:mk mal:ml mar:mr may:ms msa:ms mlt:mt mon:mn nep:ne nno:nn nob:nb nor:no pan:pa "
		"per:fa fas:fa pol:pl por:pt rum:ro ron:ro rus:ru sin:si slo:sk slk:sk slv:sl spa:es srp:sr swa:sw "
		"swe:sv tam:ta tel:te tgl:tl tha:th tur:tr ukr:uk urd:ur uzb:uz vie:vi wel:cy cym:cy xho:xh yid:yi "
		"zul:zu"
	).split()
}
# Tags that say the language is not known, or that there is none, as SceneTell's website has them.
_NO_LANGUAGE = frozenset({"", "und", "unk", "mis", "mul", "zxx"})


def languageCode(tag: str) -> str:
	"""A track's language tag as a code Windows and NVDA can name, such as "en" or "es-MX", or "" for none."""
	tag = tag.strip().replace("_", "-")
	primary, sep, rest = tag.partition("-")
	if primary.lower() in _NO_LANGUAGE:
		return ""
	return _TWO_LETTER.get(primary.lower(), primary) + sep + rest
