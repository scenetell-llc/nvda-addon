"""Write the add-on's sounds: soft bell-like notes, made here, so their licence is the add-on's.

Run from the repository root: python tools/makeSounds.py

- finished.wav: a job finished. Two notes, rising.
- uploaded.wav: an upload finished. One short, high note.
- failed.wav: an upload or a job failed. Two duller notes, falling.
"""

import math
import struct
import wave

RATE = 44100
PEAK = 0.25  # about -12 dBFS: noticeable, never startling
FOLDER = "addon/globalPlugins/sceneTell/sounds"

# name: (notes as (start seconds, frequency), length in seconds, decay rate, overtone strength)
SOUNDS = {
	"finished": (((0.0, 659.25), (0.12, 987.77)), 0.6, 7.0, 0.3),  # E5, then B5
	"uploaded": (((0.0, 880.0),), 0.3, 12.0, 0.3),  # A5
	"failed": (((0.0, 329.63), (0.16, 261.63)), 0.6, 6.0, 0.1),  # E4, then C4
}


def sample(t: float, notes: tuple[tuple[float, float], ...], decayRate: float, overtone: float) -> float:
	total = 0.0
	for start, freq in notes:
		if t < start:
			continue
		u = t - start
		attack = min(1.0, u / 0.005)
		decay = math.exp(-u * decayRate)
		# A bell: the fundamental plus a quieter, faster-decaying overtone.
		total += (
			attack
			* decay
			* (
				math.sin(2 * math.pi * freq * u)
				+ overtone * math.exp(-u * 9) * math.sin(2 * math.pi * freq * 2.76 * u)
			)
		)
	return total


def write(name: str) -> None:
	notes, length, decayRate, overtone = SOUNDS[name]
	n = int(RATE * length)
	raw = [sample(i / RATE, notes, decayRate, overtone) for i in range(n)]
	scale = PEAK / max(abs(x) for x in raw)
	fade = int(RATE * 0.02)
	frames = bytearray()
	for i, x in enumerate(raw):
		if i > n - fade:
			x *= (n - i) / fade
		frames += struct.pack("<h", int(x * scale * 32767))
	with wave.open(f"{FOLDER}/{name}.wav", "wb") as w:
		w.setnchannels(1)
		w.setsampwidth(2)
		w.setframerate(RATE)
		w.writeframes(bytes(frames))


def main() -> None:
	for name in SOUNDS:
		write(name)


if __name__ == "__main__":
	main()
