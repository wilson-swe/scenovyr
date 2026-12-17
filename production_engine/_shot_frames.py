"""Internal bounded, path-free format for one shot's staged PNG sequence."""

import os
import re
import struct


MAX_FRAME = 999_999
MAX_PIXELS = 33_554_432
_MAX_PNG_BYTES = 256 * 1024 * 1024
_CHUNK = 1024 * 1024
_HEADER = struct.Struct('>8sII')
_LENGTH = struct.Struct('>I')
_MAGIC = b'SCVRPNG1'
_FILENAME = re.compile(r'[0-9]{6}\.png')
_PNG = b'\x89PNG\r\n\x1a\n'


class InvalidFrames(ValueError):
    """The staged files or shot package do not represent the exact PNG range."""


def _range(shot):
    return range(shot.start_frame, shot.end_frame + 1)


def _name(number):
    return f'{number:06d}.png'


def _copy_png(source, target, length):
    prefix = source.read(len(_PNG))
    if prefix != _PNG:
        raise InvalidFrames('shot frames must be PNG images')
    target.write(prefix)
    remaining = length - len(prefix)
    while remaining:
        block = source.read(min(remaining, _CHUNK))
        if not block:
            raise InvalidFrames('shot frames package is truncated')
        target.write(block)
        remaining -= len(block)


def _valid_size(length):
    if not len(_PNG) < length <= _MAX_PNG_BYTES:
        raise InvalidFrames('shot frames exceed PNG size limits or are empty')


def check_frames(shot, directory):
    count = 0
    with os.scandir(directory) as entries:
        for entry in entries:
            if (not _FILENAME.fullmatch(entry.name) or int(entry.name[:6]) not in _range(shot)
                    or not entry.is_file(follow_symlinks=False)):
                raise InvalidFrames(f'unexpected entry in shot frames: {entry.name!r}')
            _valid_size(entry.stat(follow_symlinks=False).st_size)
            with open(entry.path, 'rb') as frame:
                if frame.read(len(_PNG)) != _PNG:
                    raise InvalidFrames('shot frames must be PNG images')
            count += 1
    if count != len(_range(shot)):
        raise InvalidFrames('shot frames are missing from the requested range')


def pack_frames(shot, directory, package):
    with package.open('xb') as target:
        target.write(_HEADER.pack(_MAGIC, shot.start_frame, shot.end_frame))
        for number in _range(shot):
            with (directory / _name(number)).open('rb') as source:
                length = os.fstat(source.fileno()).st_size
                _valid_size(length)
                target.write(_LENGTH.pack(length))
                _copy_png(source, target, length)


def unpack_frames(shot, package, directory):
    # The package has no member names, paths, compression, or links. Only
    # synthesize filenames from the preflighted shot range.
    with package.open('rb') as source:
        if source.read(_HEADER.size) != _HEADER.pack(_MAGIC, shot.start_frame, shot.end_frame):
            raise InvalidFrames('shot frames package has an invalid header or range')
        available = os.fstat(source.fileno()).st_size
        for number in _range(shot):
            encoded = source.read(_LENGTH.size)
            if len(encoded) != _LENGTH.size:
                raise InvalidFrames('shot frames package is truncated')
            length, = _LENGTH.unpack(encoded)
            _valid_size(length)
            if length > available - source.tell():
                raise InvalidFrames('shot frames package is truncated')
            with (directory / _name(number)).open('xb') as target:
                _copy_png(source, target, length)
        if source.read(1):
            raise InvalidFrames('shot frames package has trailing data')


def move_frames(shot, source, timeline):
    for number in _range(shot):
        name = _name(number)
        (source / name).rename(timeline / name)
