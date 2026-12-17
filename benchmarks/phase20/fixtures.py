"""Synthetic inputs for the public Phase 20 runner; no media binaries required."""

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import struct
import wave
import zlib

FPS = 10
SIZE = 64
FRAMES_PER_SHOT = 4
SHOT_COUNT = 5
FRAME_COUNT = FRAMES_PER_SHOT * SHOT_COUNT
SAMPLE_RATE = 48_000
SAMPLES_PER_FRAME = SAMPLE_RATE // FPS
CUE_PERIODS = (96, 80, 64, 60, 48)
SHARED_SHOTS = (1, 3)


def bounds(index):
    return index * FRAMES_PER_SHOT + 1, (index + 1) * FRAMES_PER_SHOT


def rgb(frame, style, palette):
    # Red encodes global frame position; green and blue expose independent edits.
    return 32 + 10 * (frame - 1), style, palette


def png(frame, style, palette):
    def chunk(tag, data):
        return (struct.pack('>I', len(data)) + tag + data
                + struct.pack('>I', zlib.crc32(tag + data)))

    row = b'\0' + bytes(rgb(frame, style, palette)) * SIZE
    return (b'\x89PNG\r\n\x1a\n'
            + chunk(b'IHDR', struct.pack('>IIBBBBB', SIZE, SIZE, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(row * SIZE)) + chunk(b'IEND', b''))


def marker_frames():
    # Zero-based: one pulse starts a full frame after each shot boundary.
    return tuple(bounds(index)[0] for index in range(SHOT_COUNT))


def write_master(path):
    # Two extra frames and a tail pulse make passing the whole WAV observably wrong.
    samples = bytearray((FRAME_COUNT + 2) * SAMPLES_PER_FRAME * 2)
    for frame, period in zip((*marker_frames(), FRAME_COUNT + 1), (*CUE_PERIODS, 40)):
        for i in range(SAMPLES_PER_FRAME):
            triangle = 4 * abs(i % period - period // 2) - period
            envelope = min(i, SAMPLES_PER_FRAME - 1 - i, 96)
            value = 12_000 * triangle * envelope // (period * 96)
            struct.pack_into('<h', samples, 2 * (frame * SAMPLES_PER_FRAME + i), value)
    with wave.open(str(path), 'wb') as master:
        master.setparams((1, 2, SAMPLE_RATE, 0, 'NONE', 'not compressed'))
        master.writeframes(samples)


@dataclass(frozen=True)
class Edit:
    label: str
    shot: int
    field: str
    value: int


EDITS = (
    Edit('opening palette', 0, 'palette', 172),
    Edit('first interior style', 1, 'style', 160),
    Edit('middle palette', 2, 'palette', 188),
    Edit('last interior style', 3, 'style', 192),
    Edit('closing palette', 4, 'palette', 204),
    Edit('opening style', 0, 'style', 144),
    Edit('first interior palette', 1, 'palette', 180),
    Edit('middle style', 2, 'style', 176),
    Edit('last interior palette', 3, 'palette', 196),
    Edit('closing style', 4, 'style', 208),
)


class Authoring:
    """Callback inputs and real on-disk assets, separate from declared digests."""

    def __init__(self, directory: Path):
        self.styles = [48 + 12 * i for i in range(SHOT_COUNT)]
        self.palettes = [directory / f'palette-{i}.bin' for i in range(SHOT_COUNT)]
        self.notes = [directory / f'note-{i}.bin' for i in range(SHOT_COUNT)]
        self.grade_source = directory / 'grade-source.bin'
        self.grade_source.write_bytes(b'\0')
        for i, (palette, note) in enumerate(zip(self.palettes, self.notes)):
            palette.write_bytes(bytes([64 + 12 * i]))
            note.write_bytes(b'initial')

    def edit(self, case):
        if case.field == 'style':
            self.styles[case.shot] = case.value
        else:
            self.palettes[case.shot].write_bytes(bytes([case.value]))

    def palette(self, index):
        base = self.palettes[index].read_bytes()[0]
        return base + (self.grade_source.read_bytes()[0] if index in SHARED_SHOTS else 0)

    def dependencies(self, index):
        roles = {'palette': self.palettes[index], 'review-note': self.notes[index]}
        if index in SHARED_SHOTS:
            # Caller declares the shared source behind the palette transformation.
            roles['grade-source'] = self.grade_source
        return {role: sha256(path.read_bytes()).hexdigest() for role, path in roles.items()}

    def colors(self):
        return [rgb(frame, self.styles[i], self.palette(i))
                for i in range(SHOT_COUNT) for frame in range(bounds(i)[0], bounds(i)[1] + 1)]
