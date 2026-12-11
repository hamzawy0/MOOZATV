"""
MOOZATV — Subtle Apple TV / Morph Tactile UI Sound Effects (Pure stdlib + Windows winsound).
Generates a tiny gentle ~22ms acoustic tap WAV once into %LOCALAPPDATA%/MOOZATV/cache/ and
plays asynchronously with zero frame drops or blocking.
"""
from __future__ import annotations

import math
import struct
import sys
import time
import wave
from pathlib import Path

from app.history import get_app_data_dir
from app.preferences import preferences

_LAST_PLAY_TS: float = 0.0
_HOVER_WAV: Path | None = None
_SELECT_WAV: Path | None = None

try:
    import winsound as _winsound
except Exception:
    _winsound = None


def _build_tick_wav(path: Path, freq_start: float, freq_end: float, ms: float = 22.0, gain: float = 0.14):
    """Synthesize a crisp, ultra-soft rounded woody/glass UI click WAV."""
    path.parent.mkdir(parents=True, exist_ok=True)
    sr = 22050
    n_samples = max(128, int(sr * (ms / 1000.0)))
    frames = bytearray()
    phase = 0.0
    attack = max(12, int(n_samples * 0.08))
    for i in range(n_samples):
        t = i / n_samples
        freq = freq_start + (freq_end - freq_start) * (t ** 0.7)
        phase += 2.0 * math.pi * freq / sr
        env = math.exp(-5.8 * t)
        if i < attack:
            env *= (i / attack)
        sample = math.sin(phase) * env * gain
        val = max(-32767, min(32767, int(sample * 32767)))
        frames += struct.pack("<h", val)

    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(bytes(frames))


def _ensure_wavs() -> tuple[Path | None, Path | None]:
    global _HOVER_WAV, _SELECT_WAV
    try:
        cdir = get_app_data_dir() / "cache"
        hpath = cdir / "ui_hover_tick_v1.wav"
        spath = cdir / "ui_select_tick_v1.wav"
        if not hpath.exists():
            _build_tick_wav(hpath, freq_start=1050.0, freq_end=560.0, ms=18.0, gain=0.13)
        if not spath.exists():
            _build_tick_wav(spath, freq_start=820.0, freq_end=430.0, ms=24.0, gain=0.18)
        _HOVER_WAV, _SELECT_WAV = hpath, spath
    except Exception:
        pass
    return _HOVER_WAV, _SELECT_WAV


def play_hover_tick():
    """Play soft Apple TV-style subtle navigation tick on poster focus/hover."""
    global _LAST_PLAY_TS
    if _winsound is None or sys.platform != "win32":
        return
    if not preferences.get("ui_sounds", True):
        return
    now = time.monotonic()
    if (now - _LAST_PLAY_TS) < 0.068:
        return
    _LAST_PLAY_TS = now
    hw, _ = _ensure_wavs()
    if hw and hw.exists():
        try:
            _winsound.PlaySound(
                str(hw),
                _winsound.SND_FILENAME | _winsound.SND_ASYNC | _winsound.SND_NODEFAULT,
            )
        except Exception:
            pass


def play_select_tick():
    """Play slightly fuller soft tap sound when clicking/selecting an item."""
    global _LAST_PLAY_TS
    if _winsound is None or sys.platform != "win32":
        return
    if not preferences.get("ui_sounds", True):
        return
    _LAST_PLAY_TS = time.monotonic()
    _, sw = _ensure_wavs()
    if sw and sw.exists():
        try:
            _winsound.PlaySound(
                str(sw),
                _winsound.SND_FILENAME | _winsound.SND_ASYNC | _winsound.SND_NODEFAULT,
            )
        except Exception:
            pass
