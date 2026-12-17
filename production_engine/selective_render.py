"""Opt-in, host-only selective rendering with transactional MP4 publication."""

from collections.abc import Mapping
from dataclasses import dataclass
import errno
import math
import os
from pathlib import Path
import shutil
import stat
import subprocess
from tempfile import TemporaryDirectory

from ._shot_frames import (InvalidFrames, MAX_FRAME, MAX_PIXELS, check_frames,
                           move_frames, pack_frames, unpack_frames)
from .render_cache import RenderCache, shot_fingerprint


_RATE = 48_000
_MAX_TIMESCALE = (1 << 31) - 1


@dataclass(frozen=True)
class Shot:
    """An inclusive global range and the adapter's effective render inputs."""

    start_frame: int
    end_frame: int
    inputs: object
    dependencies: Mapping[str, str | None] | None


@dataclass(frozen=True)
class RenderResult:
    """One ordered 'hit' or 'rendered' decision per input shot."""

    decisions: tuple[str, ...]


class _FFmpegError(RuntimeError):
    pass


def _plan(shots, fps, renderer_id):
    if type(fps) is not int or not 1 <= fps <= _MAX_TIMESCALE:
        raise ValueError('fps must be a positive integer FFmpeg timebase')
    if type(renderer_id) is not str or not renderer_id.strip():
        raise ValueError('renderer_id must be a nonempty string')
    plan = []
    next_frame = 1
    for shot in shots:
        if not isinstance(shot, Shot):
            raise TypeError('shots must contain Shot instances')
        if type(shot.start_frame) is not int or type(shot.end_frame) is not int:
            raise ValueError('shot frame bounds must be integers')
        if shot.start_frame != next_frame or shot.end_frame < shot.start_frame:
            raise ValueError('shots must be ordered and contiguous starting at frame 1')
        if shot.end_frame > MAX_FRAME:
            raise ValueError('shot bounds must fit six-digit frame names')
        identity = shot_fingerprint(start_frame=shot.start_frame, end_frame=shot.end_frame,
                                    inputs={'runner': 'selective-png-v1', 'fps': fps,
                                            'renderer_id': renderer_id, 'local': shot.inputs},
                                    dependencies=shot.dependencies)
        plan.append((shot, identity))
        next_frame = shot.end_frame + 1
    if not plan:
        raise ValueError('at least one shot is required')
    return plan


def _output_path(output):
    requested = Path(output).absolute()
    parent = requested.parent.resolve(strict=True)
    if not parent.is_dir():
        raise NotADirectoryError(parent)
    target = parent / requested.name
    try:
        target.lstat()
    except FileNotFoundError:
        return target
    raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), target)


def _audio_path(audio):
    path = Path(audio).resolve(strict=True)
    if not stat.S_ISREG(path.stat().st_mode):
        raise ValueError('audio master must be a regular local file')
    return path


def _ffmpeg(tool, phase, *args, cwd=None, frames=None):
    progress = ('-stats_period', '3600', '-progress', 'pipe:1') if frames is not None else ()
    completed = subprocess.run(
        [tool, '-nostdin', '-hide_banner', '-loglevel', 'error', '-nostats', '-xerror', '-n',
         '-filter_threads', '1', '-filter_complex_threads', '1', *progress, *args], cwd=cwd,
        stdout=subprocess.PIPE if progress else subprocess.DEVNULL, stderr=subprocess.PIPE)
    if completed.returncode:
        detail = completed.stderr.decode('utf-8', errors='replace').strip()
        raise _FFmpegError(f'{phase}: FFmpeg exit {completed.returncode}: {detail}')
    if frames is not None:
        lines = completed.stdout.splitlines()
        actual = next((line[6:].strip() for line in reversed(lines) if line.startswith(b'frame=')), b'')
        if lines[-1:] != [b'progress=end'] or actual != str(frames).encode():
            raise _FFmpegError(f'{phase}: expected {frames} decoded frames, got {actual.decode(errors="replace")}')


def _input(path):
    return ('-threads', '2', '-err_detect', 'crccheck+explode', '-protocol_whitelist', 'file', '-i', path)


def _images(fps, first):
    return ('-f', 'image2', '-pattern_type', 'sequence', '-framerate', str(fps),
            '-start_number', str(first), '-start_number_range', '1', '-c:v', 'png',
            '-max_pixels', str(MAX_PIXELS), *_input('%06d.png'))


def _video_encoder():
    return ('-c:v', 'libx264', '-threads:v', '2', '-pix_fmt', 'yuv420p', '-crf', '20')


def _audio_encoder():
    return ('-c:a', 'aac', '-threads:a', '1', '-b:a', '192k')


def _mp4(fps, destination):
    movie_scale = math.lcm(fps, _RATE)
    return ('-video_track_timescale', str(fps),
            '-movie_timescale', str(movie_scale if movie_scale <= _MAX_TIMESCALE else fps),
            '-movflags', '+faststart', '-f', 'mp4', destination)


def _check_encoders(tool, fps, with_audio, destination):
    # Actually open the selected encoders and muxer, not just their help entries.
    audio = ('-f', 'lavfi', '-i', f'anullsrc=r={_RATE}:cl=stereo') if with_audio else ()
    audio_options = ('-map', '1:a:0', '-frames:a', '1', *_audio_encoder()) if with_audio else ()
    _ffmpeg(tool, 'encoder preflight', '-f', 'lavfi', '-i', f'color=size=16x16:rate={fps}',
            *audio, '-map', '0:v:0', '-frames:v', '1', *_video_encoder(), *audio_options,
            *_mp4(fps, destination))


def _prepare_audio(tool, source, destination, count, fps):
    samples = max(1, (count * _RATE + fps // 2) // fps)
    # The check branch drains the whole master (even beyond the video end).
    # The other branch writes an exact, bounded-length PCM snapshot for muxing.
    _ffmpeg(tool, 'audio master preflight', *_input(source), '-filter_complex',
            f'[0:a:0]asplit[check][master];[master]asetpts=PTS-STARTPTS,'
            f'aresample={_RATE}:out_chlayout=stereo:async=1:first_pts=0,'
            f'atrim=end_sample={samples},apad=whole_len={samples}[pcm]',
            '-map', '[check]', '-threads:a', '1', '-f', 'null', '-',
            '-map', '[pcm]', '-threads:a', '1', '-c:a', 'pcm_s16le', '-f', 's16le', destination)
    if destination.stat().st_size != samples * 4:
        raise _FFmpegError('audio master preflight: expected a decoded audio master')


def _decode_shot(tool, shot, frames, fps):
    count = shot.end_frame - shot.start_frame + 1
    try:
        _ffmpeg(tool, 'shot decode', *_images(fps, shot.start_frame), '-map', '0:v:0',
                '-fps_mode', 'passthrough', '-threads:v', '1', '-f', 'null', '-', cwd=frames, frames=count)
    except _FFmpegError as exc:
        raise InvalidFrames(f'invalid shot frames: {exc}') from exc


def _restore(cache, key, package):
    try:
        return cache.restore(key, package)
    except OSError as exc:
        # T2 copies before verifying; an oversized corrupt blob can fill disk.
        # Its failed temporary copy is removed by T2, so a clean render may fit.
        if exc.errno != errno.ENOSPC:
            raise
        return False


def _assemble(tool, timeline, audio, output, fps, count):
    audio_input = () if audio is None else ('-f', 's16le', '-ar', str(_RATE), '-ac', '2', *_input(audio))
    audio_encode = () if audio is None else ('-map', '1:a:0', *_audio_encoder())
    _ffmpeg(tool, 'timeline encode', *_images(fps, 1), *audio_input, '-map', '0:v:0',
            '-vf', 'pad=ceil(iw/2)*2:ceil(ih/2)*2', '-fps_mode', 'passthrough',
            *_video_encoder(), *audio_encode, *_mp4(fps, output), cwd=timeline)
    audio_decode = () if audio is None else ('-map', '0:a:0', '-threads:a', '1')
    _ffmpeg(tool, 'final MP4 decode', *_input(output), '-map', '0:v:0', *audio_decode,
            '-fps_mode', 'passthrough', '-threads:v', '1', '-f', 'null', '-', frames=count)


def render_sequence(shots, *, fps, renderer_id, render_shot, output, audio=None, cache=None,
                    force_clean=False):
    """Render or reuse shots in order, then decode and publish a new local MP4.

    The adapter is trusted, isolated, and synchronous. It must leave only the
    shot's named PNGs in its empty frame directory and leave inputs unchanged.
    """
    plan = _plan(shots, fps, renderer_id)
    if not callable(render_shot):
        raise TypeError('render_shot must be callable')
    if type(force_clean) is not bool:
        raise TypeError('force_clean must be a boolean')
    if isinstance(cache, (str, os.PathLike)):
        cache = RenderCache(cache)
    elif cache is not None and not isinstance(cache, RenderCache):
        raise TypeError('cache must be a RenderCache instance, a root path, or None')
    if cache is not None and not force_clean:
        cache.validate_root()
    target = _output_path(output)
    master = _audio_path(audio) if audio is not None else None
    ffmpeg = shutil.which('ffmpeg')
    if ffmpeg is None:
        raise RuntimeError('FFmpeg not found on PATH')
    tool = str(Path(ffmpeg).absolute())
    count = plan[-1][0].end_frame
    decisions = []
    with TemporaryDirectory(prefix='.selective-render-', dir=target.parent) as scratch:
        work = Path(scratch)
        _check_encoders(tool, fps, master is not None, work / 'probe.mp4')
        pcm = None
        if master is not None:
            pcm = work / 'master.pcm'
            _prepare_audio(tool, master, pcm, count, fps)
        timeline = work / 'timeline'
        timeline.mkdir()
        for shot, key in plan:
            usable = cache is not None and key is not None and not force_clean
            if usable:
                with TemporaryDirectory(prefix='restore-', dir=work) as temp:
                    candidate = Path(temp)
                    if _restore(cache, key, candidate / 'shot.pack'):
                        frames = candidate / 'frames'
                        frames.mkdir()
                        try:
                            unpack_frames(shot, candidate / 'shot.pack', frames)
                            _decode_shot(tool, shot, frames, fps)
                        except InvalidFrames:
                            pass  # Do not promote any of a failed candidate's files.
                        else:
                            move_frames(shot, frames, timeline)
                            decisions.append('hit')
                            continue
            with TemporaryDirectory(prefix='render-', dir=work) as temp:
                fresh = Path(temp)
                frames = fresh / 'frames'
                frames.mkdir()
                original_directory = frames.lstat()
                render_shot(shot, frames)
                try:
                    current_directory = frames.lstat()
                except FileNotFoundError as exc:
                    raise InvalidFrames('shot frames directory was removed by the adapter') from exc
                if (not stat.S_ISDIR(current_directory.st_mode)
                        or not os.path.samestat(original_directory, current_directory)):
                    raise InvalidFrames('shot frames directory was replaced by the adapter')
                check_frames(shot, frames)
                _decode_shot(tool, shot, frames, fps)
                if usable:
                    package = fresh / 'shot.pack'
                    pack_frames(shot, frames, package)
                    try:
                        cache.store(key, package)
                    except ValueError:
                        # Key and source are already validated. T2 refuses to
                        # repair unsafe paths (e.g. a symlink in the cache).
                        pass
                move_frames(shot, frames, timeline)
                decisions.append('rendered')
        movie = work / 'sequence.mp4'
        _assemble(tool, timeline, pcm, movie, fps, count)
        with movie.open('rb') as media:
            os.fsync(media.fileno())
        # Same filesystem by construction; hard-link publication must never
        # replace an existing pathname, including one created after preflight.
        os.link(movie, target, follow_symlinks=False)
    return RenderResult(tuple(decisions))
