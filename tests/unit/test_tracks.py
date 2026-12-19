"""core/tracks.py: a video's audio and caption tracks, read from files built here byte by byte.

The reader was checked against ffprobe on real files, which are too large to keep. These
are the smallest files that have each thing it looks at, and each thing it must refuse.
"""

from __future__ import annotations

import os
import struct
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "addon", "globalPlugins", "sceneTell"))

from core import tracks  # noqa: E402
from core.tracks import Track, Tracks  # noqa: E402

# ------------------------------------------------------------------------------ MP4


def box(kind: bytes, *content: bytes) -> bytes:
	data = b"".join(content)
	return struct.pack(">I4s", 8 + len(data), kind) + data


def language(code: str) -> bytes:
	"""Three letters as a media header packs them."""
	a, b, c = (ord(letter) - 0x60 for letter in code)
	return struct.pack(">H", a << 10 | b << 5 | c)


def trak(
	trackId: int,
	handler: bytes,
	entry: bytes,
	lang: bytes = language("und"),
	*,
	enabled: bool = True,
	more: bytes = b"",
) -> bytes:
	"""One track: its header, its media with a language, a handler and one sample entry, and anything more."""
	tkhd = box(b"tkhd", bytes([0, 0, 0, int(enabled)]), bytes(8), struct.pack(">I", trackId), bytes(8))
	mdhd = box(b"mdhd", bytes(20), lang, bytes(2))
	hdlr = box(b"hdlr", bytes(8), handler, bytes(12))
	stsd = box(b"stsd", bytes(4), struct.pack(">I", 1), box(entry, bytes(8)))
	return box(b"trak", tkhd, box(b"mdia", mdhd, hdlr, box(b"minf", box(b"stbl", stsd))), more)


def mp4(*traks: bytes) -> bytes:
	return box(b"ftyp", b"isom", bytes(4)) + box(b"moov", box(b"mvhd", bytes(100)), *traks)


VIDEO = trak(1, b"vide", b"avc1")

# ------------------------------------------------------------------------------ Matroska


def vint(n: int) -> bytes:
	"""A size, in as few bytes as hold it."""
	for length in range(1, 9):
		if n < (1 << 7 * length) - 1:
			return (n | 1 << 7 * length).to_bytes(length, "big")
	raise ValueError(n)


def element(ident: int, *content: bytes) -> bytes:
	data = b"".join(content)
	return ident.to_bytes((ident.bit_length() + 7) // 8, "big") + vint(len(data)) + data


def number(ident: int, value: int) -> bytes:
	return element(ident, bytes([value]))


def entry(kind: int, codec: str, *more: bytes) -> bytes:
	return element(0xAE, number(0x83, kind), element(0x86, codec.encode()), *more)


EBML_HEAD = element(0x1A45DFA3, element(0x4282, b"matroska"))
TRACKS, CLUSTER, SEEK_HEAD = 0x1654AE6B, 0x1F43B675, 0x114D9B74
LANGUAGE, NAME = 0x22B59C, 0x536E
AUDIO, SUBTITLE = 2, 0x11


def matroska(*inSegment: bytes) -> bytes:
	return EBML_HEAD + element(0x18538067, *inSegment)


class Reads(unittest.TestCase):
	def setUp(self) -> None:
		folder = tempfile.TemporaryDirectory(prefix="sceneTell-tracks-")
		self.addCleanup(folder.cleanup)
		self.folder = folder.name

	def read(self, data: bytes, name: str = "video.bin") -> Tracks | None:
		path = os.path.join(self.folder, name)
		with open(path, "wb") as f:
			f.write(data)
		return tracks.read(path)


class Mp4Tests(Reads):
	def test_audio_tracks_are_counted_in_the_files_order_with_their_languages(self) -> None:
		found = self.read(
			mp4(
				VIDEO,
				trak(2, b"soun", b"mp4a", language("eng")),
				trak(3, b"soun", b"mp4a", language("spa"), enabled=False),
				trak(4, b"soun", b"ac-3"),
			)
		)
		self.assertEqual(
			found,
			Tracks(audio=(Track(0, "eng", isDefault=True), Track(1, "spa"), Track(2, "", isDefault=True))),
		)

	def test_captions_that_are_pictures_are_counted_and_marked(self) -> None:
		found = self.read(
			mp4(
				VIDEO,
				trak(2, b"soun", b"mp4a"),
				trak(3, b"subp", b"mp4s", language("eng")),
				trak(4, b"sbtl", b"tx3g", language("fra")),
				trak(5, b"clcp", b"c608"),
				trak(6, b"text", b"text"),
			)
		)
		assert found is not None
		self.assertEqual([(t.number, t.language, t.text) for t in found.captions], [
			(0, "eng", False),
			(1, "fra", True),
			(2, "", False),
			(3, "", True),
		])  # fmt: skip
		# The numbers that go to SceneTell count the picture tracks too.
		self.assertEqual([t.number for t in found.readable], [1, 3])

	def test_a_chapter_track_is_not_captions(self) -> None:
		chapters = box(b"tref", box(b"chap", struct.pack(">I", 3)))
		found = self.read(
			mp4(
				trak(1, b"vide", b"avc1", more=chapters),
				trak(2, b"soun", b"mp4a"),
				trak(3, b"text", b"text"),
				trak(4, b"sbtl", b"tx3g"),
			)
		)
		assert found is not None
		self.assertEqual(len(found.captions), 1)
		self.assertEqual(found.captions[0].number, 0)

	def test_a_tracks_name_and_what_it_is_for(self) -> None:
		role = b"urn:mpeg:dash:role:2011\0"
		more = box(
			b"udta",
			box(b"name", "Director's notes".encode()),
			box(b"kind", bytes(4), role, b"commentary\0"),
			box(b"kind", bytes(4), b"urn:else\0", b"dub\0"),
		)
		found = self.read(mp4(VIDEO, trak(2, b"soun", b"mp4a", language("eng"), more=more)))
		self.assertEqual(
			found, Tracks(audio=(Track(0, "eng", "Director's notes", isDefault=True, commentary=True),))
		)
		for value, flag in (
			(b"caption", "hearingImpaired"),
			(b"description", "visualImpaired"),
			(b"dub", "dub"),
		):
			more = box(b"udta", box(b"kind", bytes(4), role, value + b"\0"))
			found = self.read(mp4(trak(2, b"soun", b"mp4a", more=more)))
			assert found is not None
			self.assertTrue(getattr(found.audio[0], flag), flag)

	def test_quicktimes_numbered_languages(self) -> None:
		found = self.read(
			mp4(trak(1, b"soun", b"sowt", struct.pack(">H", 6)), trak(2, b"soun", b"sowt", bytes(2)))
		)
		assert found is not None
		self.assertEqual([t.language for t in found.audio], ["spa", "eng"])
		found = self.read(mp4(trak(1, b"soun", b"mp4a", struct.pack(">H", 0x7FFF))))
		assert found is not None
		self.assertEqual(found.audio[0].language, "")

	def test_the_header_may_come_after_the_picture_and_sound_however_large(self) -> None:
		large = struct.pack(">I4sQ", 1, b"mdat", 16 + 40) + bytes(40)
		data = box(b"ftyp", b"isom", bytes(4)) + large + box(b"moov", VIDEO, trak(2, b"soun", b"mp4a"))
		found = self.read(data)
		assert found is not None
		self.assertEqual(len(found.audio), 1)
		# A QuickTime file may start with the header, with no type box before it.
		found = self.read(box(b"moov", trak(2, b"soun", b"mp4a")))
		assert found is not None
		self.assertEqual(len(found.audio), 1)

	def test_a_video_with_no_sound_has_no_audio_tracks(self) -> None:
		self.assertEqual(self.read(mp4(VIDEO)), Tracks())

	def test_what_ffmpeg_may_read_otherwise_is_not_guessed_at(self) -> None:
		for what, data in (
			("captions FFmpeg has read two ways", mp4(VIDEO, trak(2, b"text", b"wvtt"))),
			("sound in a track that does not say it is sound", mp4(VIDEO, trak(2, b"data", b"mp4a"))),
			("a compressed header", box(b"ftyp", b"qt  ") + box(b"moov", box(b"cmov", bytes(8)))),
			("no header at all", box(b"ftyp", b"isom") + box(b"mdat", bytes(8))),
			("a file that was cut off", mp4(VIDEO, trak(2, b"soun", b"mp4a"))[:-20]),
			("a box longer than its file", box(b"ftyp", b"isom") + struct.pack(">I4s", 500, b"moov")),
		):
			with self.subTest(what):
				self.assertIsNone(self.read(data))


class MatroskaTests(Reads):
	def test_tracks_with_what_they_say_of_themselves(self) -> None:
		found = self.read(
			matroska(
				element(
					TRACKS,
					entry(1, "V_VP9"),
					entry(AUDIO, "A_OPUS", element(LANGUAGE, b"jpn")),
					entry(
						AUDIO,
						"A_AAC",
						element(NAME, "English dub".encode()),
						number(0x55AE, 0),
						number(0x88, 0),
					),
					entry(AUDIO, "A_AAC", element(LANGUAGE, b"und"), number(0x55AF, 1), number(0x55AC, 1)),
					entry(SUBTITLE, "S_TEXT/UTF8", number(0x55AB, 1)),
					entry(SUBTITLE, "S_HDMV/PGS", element(LANGUAGE, b"fre"), number(0x55AA, 1)),
					entry(SUBTITLE, "S_TEXT/ASS", element(LANGUAGE, b"pt-BR"), number(0x55AE, 1)),
				),
				element(CLUSTER, bytes(4)),
			)
		)
		self.assertEqual(
			found,
			Tracks(
				audio=(
					Track(0, "jpn", isDefault=True),
					# A track that names no language is in English, and one marked as not the original is a dub.
					Track(1, "eng", "English dub", dub=True),
					Track(2, "", isDefault=True, commentary=True, visualImpaired=True),
				),
				captions=(
					Track(0, "eng", isDefault=True, hearingImpaired=True),
					Track(1, "fre", text=False, isDefault=True, forced=True),
					Track(2, "pt-BR", isDefault=True),
				),
			),
		)

	def test_what_ffmpeg_makes_no_stream_of_is_not_counted(self) -> None:
		found = self.read(
			matroska(
				element(
					TRACKS,
					element(0xAE, number(0x83, AUDIO)),  # no codec
					entry(0x10, "A_OPUS"),  # a kind there is none of
					entry(0x21, "D_WEBVTT/SUBTITLES"),  # WebM's captions, which are kept as metadata
					entry(0x21, "D_OTHER"),
					entry(AUDIO, "A_OPUS"),
					element(0xEC, bytes(3)),  # padding between the tracks
				)
			)
		)
		assert found is not None
		self.assertEqual((len(found.audio), len(found.captions)), (1, 1))
		self.assertTrue(found.captions[0].text)

	def test_tracks_listed_after_the_picture_are_found_through_the_files_index(self) -> None:
		listed = element(TRACKS, entry(AUDIO, "A_OPUS"), entry(AUDIO, "A_OPUS"))
		cluster = element(CLUSTER, bytes(50))

		def seekHead(position: int) -> bytes:
			seek = element(
				0x4DBB, element(0x53AB, TRACKS.to_bytes(4, "big")), element(0x53AC, bytes([position]))
			)
			other = element(0x4DBB, element(0x53AB, CLUSTER.to_bytes(4, "big")), element(0x53AC, bytes([0])))
			return element(SEEK_HEAD, other, seek)

		position = len(seekHead(0)) + len(cluster)
		found = self.read(matroska(seekHead(position), cluster, listed))
		assert found is not None
		self.assertEqual(len(found.audio), 2)
		# With no index, or one that points at something else, nothing is said of the file.
		self.assertIsNone(self.read(matroska(cluster, listed)))
		self.assertIsNone(self.read(matroska(seekHead(len(seekHead(0))), cluster, listed)))

	def test_a_file_written_as_it_was_streamed_has_no_length_of_its_own(self) -> None:
		unending = (0x18538067).to_bytes(4, "big") + b"\x01" + b"\xff" * 7
		data = EBML_HEAD + unending + element(TRACKS, entry(AUDIO, "A_OPUS")) + element(CLUSTER, bytes(4))
		found = self.read(data)
		assert found is not None
		self.assertEqual(len(found.audio), 1)

	def test_a_damaged_file_is_not_guessed_at(self) -> None:
		whole = matroska(element(TRACKS, entry(AUDIO, "A_OPUS"), entry(SUBTITLE, "S_TEXT/UTF8")))
		self.assertIsNotNone(self.read(whole))
		self.assertIsNone(self.read(whole[:-5]))
		self.assertIsNone(self.read(EBML_HEAD + element(0x1F43B675, bytes(4))))
		self.assertIsNone(self.read(EBML_HEAD))


class OtherFileTests(Reads):
	def test_other_kinds_of_file_are_left_to_scenetell(self) -> None:
		for name, data in (
			("clip.avi", b"RIFF" + bytes(4) + b"AVI LIST" + bytes(40)),
			("clip.ts", b"\x47" + bytes(187)),
			("notes.txt", b"These are words."),
			("empty.mp4", b""),
		):
			with self.subTest(name):
				self.assertIsNone(self.read(data, name))
		self.assertIsNone(tracks.read(os.path.join(self.folder, "there is no such file.mp4")))

	def test_a_file_that_is_only_in_the_cloud_is_not_opened(self) -> None:
		"""Reading it would have OneDrive download the whole video, for a look at a form."""
		path = os.path.join(self.folder, "cloud.mp4")
		with open(path, "wb") as f:
			f.write(mp4(VIDEO, trak(2, b"soun", b"mp4a")))
		self.assertIsNotNone(tracks.read(path))
		real = os.stat(path)
		for mark in (0x1000, 0x40000, 0x400000):
			there = mock.Mock(wraps=real, st_file_attributes=mark | 0x20)
			with (
				mock.patch.object(tracks.os, "stat", return_value=there),
				mock.patch("builtins.open", side_effect=AssertionError("opened")) as opened,
			):
				self.assertIsNone(tracks.read(path))
				opened.assert_not_called()


class LanguageTests(unittest.TestCase):
	def test_a_files_language_tag_as_windows_knows_it(self) -> None:
		for tag, code in (
			("eng", "en"),
			("ENG", "en"),
			("fre", "fr"),
			("fra", "fr"),
			("es-MX", "es-MX"),
			("pt_BR", "pt-BR"),
			("por-BR", "pt-BR"),
			("zh-Hant", "zh-Hant"),
			("tlh", "tlh"),
			("und", ""),
			("zxx", ""),
			("", ""),
			("  ", ""),
		):
			with self.subTest(tag):
				self.assertEqual(tracks.languageCode(tag), code)


if __name__ == "__main__":
	unittest.main()
