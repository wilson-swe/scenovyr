"""Offline cinematic audio: local assets, event scheduling and AAC mastering.

No downloads, TTS inference, or render jobs are triggered on import.
"""
from .library import AssetLibrary, UsePolicy
from .schedule import build_timeline
from .narration import load_narration
from .mixer import mix

__all__ = ['AssetLibrary', 'UsePolicy', 'build_timeline', 'load_narration', 'mix']
