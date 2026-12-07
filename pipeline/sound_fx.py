"""
Synthesized micro sound-effects engine for ReelForge.

Generates crisp WAV effects locally using NumPy + stdlib `wave` (zero external
downloads, zero extra dependencies) and schedules them cleanly across scenes.
"""

import os
import wave
import numpy as np
from moviepy.editor import AudioFileClip

_SAMPLE_RATE = 44100
_SFX_DIR = os.path.join("assets", "audio", "sfx")


def _write_wav(path, samples):
    """Write normalized mono float32 samples (-1..1) to a 16-bit PCM WAV file."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    clipped = np.clip(samples, -0.95, 0.95)
    pcm = (clipped * 32767.0).astype(np.int16)
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(_SAMPLE_RATE)
        wf.writeframes(pcm.tobytes())
    return path


def _synth_hook_boom(path):
    """Cinematic sub-bass impact at t=0.0s to arrest scroll audio immediately."""
    dur = 0.65
    t = np.linspace(0, dur, int(_SAMPLE_RATE * dur), endpoint=False)
    freq = 95.0 * np.exp(-t * 4.5) + 34.0
    phase = 2.0 * np.pi * np.cumsum(freq) / _SAMPLE_RATE
    sub = np.sin(phase) * np.exp(-t * 4.8)
    click = np.sin(2.0 * np.pi * 180.0 * t) * np.exp(-t * 45.0) * 0.45
    return _write_wav(path, (sub * 0.85 + click) * 0.7)


def _synth_whoosh(path):
    """Smooth filtered noise sweep for scene transitions."""
    dur = 0.24
    n = int(_SAMPLE_RATE * dur)
    t = np.linspace(0, dur, n, endpoint=False)
    rng = np.random.default_rng(42)
    noise = rng.normal(0, 1, n)
    # Simple moving-average lowpass for warm airy whoosh (no harsh hiss)
    kernel = np.ones(18) / 18.0
    warm = np.convolve(noise, kernel, mode="same")
    env = np.sin(np.pi * (t / dur)) ** 1.6
    return _write_wav(path, warm * env * 0.55)


def _synth_pop_msg(path):
    """Crisp iOS/WhatsApp-style pop chime for incoming message bubbles & ticks."""
    dur = 0.11
    t = np.linspace(0, dur, int(_SAMPLE_RATE * dur), endpoint=False)
    freq = 620.0 + 420.0 * np.minimum(1.0, t / 0.035)
    phase = 2.0 * np.pi * np.cumsum(freq) / _SAMPLE_RATE
    env = np.exp(-t * 32.0) * (1.0 - np.exp(-t * 400.0))
    return _write_wav(path, np.sin(phase) * env * 0.75)


def _synth_tick(path):
    """Subtle clean clock tick for 3-second countdown quizzes."""
    dur = 0.045
    t = np.linspace(0, dur, int(_SAMPLE_RATE * dur), endpoint=False)
    tone = np.sin(2.0 * np.pi * 1150.0 * t) + 0.4 * np.sin(2.0 * np.pi * 2300.0 * t)
    env = np.exp(-t * 85.0)
    return _write_wav(path, tone * env * 0.55)


def _synth_reveal_hit(path):
    """Clean harmonic chord swell + soft bass thump for twist/answer reveal."""
    dur = 0.55
    t = np.linspace(0, dur, int(_SAMPLE_RATE * dur), endpoint=False)
    chord = (
        0.5 * np.sin(2.0 * np.pi * 330.0 * t)
        + 0.35 * np.sin(2.0 * np.pi * 495.0 * t)
        + 0.25 * np.sin(2.0 * np.pi * 660.0 * t)
    )
    bass = 0.55 * np.sin(2.0 * np.pi * 75.0 * t) * np.exp(-t * 7.0)
    env = (1.0 - np.exp(-t * 90.0)) * np.exp(-t * 5.2)
    return _write_wav(path, (chord * env + bass) * 0.55)


_GENERATORS = {
    "hook_boom": _synth_hook_boom,
    "whoosh": _synth_whoosh,
    "pop_msg": _synth_pop_msg,
    "tick": _synth_tick,
    "reveal_hit": _synth_reveal_hit,
}


def ensure_sfx_assets():
    """Ensure all synthesized WAV sound effects exist on disk. Returns name -> path."""
    paths = {}
    for name, gen_fn in _GENERATORS.items():
        path = os.path.join(_SFX_DIR, f"{name}.wav")
        if not os.path.exists(path) or os.path.getsize(path) < 100:
            gen_fn(path)
        paths[name] = path
    return paths


def build_sfx_clips(scene_starts, scene_durations, total_duration, format_type="hud_decode", sfx_cues=None):
    """Build scheduled MoviePy AudioFileClip objects for sound-design pattern interrupts.

    Returns a list of AudioFileClip instances already positioned with `.set_start()` and `.volumex()`.
    """
    if os.getenv("ENABLE_SFX", "true").strip().lower() not in {"1", "true", "yes", "on"}:
        return []

    paths = ensure_sfx_assets()
    clips = []

    def _add(name, start_t, volume=0.35):
        if start_t < 0 or start_t >= max(0.1, total_duration - 0.12):
            return
        try:
            c = AudioFileClip(paths[name]).volumex(volume).set_start(start_t)
            if start_t + c.duration > total_duration:
                c = c.subclip(0, max(0.05, total_duration - start_t))
            clips.append(c)
        except Exception as exc:
            print(f"[SFX] Warning loading {name}: {exc}")

    # 1. Millisecond-0 hook impact to stop audio scrolling
    _add("hook_boom", 0.0, volume=0.45)

    # 2. Scene cut whooshes for pattern interrupts
    for idx in range(1, len(scene_starts)):
        cut_t = max(0.0, scene_starts[idx] - 0.06)
        _add("whoosh", cut_t, volume=0.28)

    # 3. Format-specific audio cues
    if format_type == "chat_simulator":
        for cue_t in (sfx_cues or []):
            _add("pop_msg", cue_t, volume=0.42)
        if len(scene_starts) >= 3:
            _add("reveal_hit", scene_starts[2], volume=0.34)
    elif format_type == "countdown_quiz":
        if len(scene_starts) >= 2 and len(scene_durations) >= 2:
            quiz_start = scene_starts[1]
            quiz_dur = scene_durations[1]
            for sec in range(3):
                tick_t = quiz_start + min(quiz_dur - 0.3, sec * (quiz_dur / 3.2))
                _add("tick", tick_t, volume=0.38)
        if len(scene_starts) >= 3:
            _add("reveal_hit", scene_starts[2], volume=0.42)
    elif format_type == "myth_vs_reality":
        if len(scene_starts) >= 2:
            _add("reveal_hit", scene_starts[1], volume=0.38)
        for cue_t in (sfx_cues or []):
            _add("pop_msg", cue_t, volume=0.34)
    elif format_type == "meter_gauge":
        for cue_t in (sfx_cues or []):
            _add("tick", cue_t, volume=0.35)
        if len(scene_starts) >= 3:
            _add("reveal_hit", scene_starts[2], volume=0.40)
    else:
        if len(scene_starts) >= 3:
            _add("pop_msg", scene_starts[1] + 0.15, volume=0.28)
            _add("reveal_hit", scene_starts[2], volume=0.32)
        for cue_t in (sfx_cues or []):
            _add("pop_msg", cue_t, volume=0.32)

    return clips
