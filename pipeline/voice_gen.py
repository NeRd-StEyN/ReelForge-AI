import asyncio
import os
import wave
import edge_tts
import numpy as np


def _ticks_to_seconds(ticks):
    """Convert 100ns ticks used by Edge events into seconds."""
    return float(ticks or 0) / 10_000_000.0


def _get_default_tts_rate():
    return (os.getenv("TTS_RATE") or "+12%").strip()


async def generate_voiceover(text, output_path, voice="hi-IN-MadhurNeural", rate=None):
    """Generates a high-energy, fast-paced, high-retention voiceover file using edge-tts."""
    rate = rate or _get_default_tts_rate()
    communicate = edge_tts.Communicate(text, voice, rate=rate)
    await communicate.save(output_path)
    return output_path


async def generate_voiceover_with_timestamps(text, output_path, voice="hi-IN-MadhurNeural", rate=None):
    """Generate voiceover and return word timing events for subtitle sync."""
    rate = rate or _get_default_tts_rate()
    communicate = edge_tts.Communicate(text, voice, rate=rate)
    word_timeline = []

    with open(output_path, "wb") as audio_file:
        async for chunk in communicate.stream():
            chunk_type = chunk.get("type")
            if chunk_type == "audio":
                audio_file.write(chunk.get("data", b""))
            elif chunk_type == "WordBoundary":
                word_text = str(chunk.get("text", "")).strip()
                if not word_text:
                    continue
                start = _ticks_to_seconds(chunk.get("offset"))
                duration = _ticks_to_seconds(chunk.get("duration"))
                word_timeline.append(
                    {
                        "word": word_text,
                        "start": start,
                        "end": start + max(0.05, duration),
                    }
                )

    return output_path, word_timeline


def run_generate_voiceover(text, output_path, voice="hi-IN-MadhurNeural", rate=None):
    """Wrapper to run the async voiceover generation."""
    return asyncio.run(generate_voiceover(text, output_path, voice, rate=rate))


def run_generate_voiceover_with_timestamps(text, output_path, voice="hi-IN-MadhurNeural", rate=None):
    """Wrapper to generate voiceover plus word-level timestamps."""
    return asyncio.run(generate_voiceover_with_timestamps(text, output_path, voice, rate=rate))


def _create_silence_wav(path, duration_sec=0.22, sample_rate=44100):
    """Create a clean silent stereo/mono WAV clip for speaker-turn pauses."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    n_frames = max(1, int(sample_rate * duration_sec))
    pcm = np.zeros(n_frames, dtype=np.int16)
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())
    return path


def stitch_voice_segments(segment_specs, output_path, pause_sec=0.22):
    """Stitch per-scene audio files + timelines into one continuous narration track.

    `segment_specs`: list of dicts `{"path": str, "timeline": list, "speaker": str}`.
    Inserts a short dramatic pause whenever speaker changes (e.g. 'her' -> 'host')
    and shifts WordBoundary timestamps using exact AudioFileClip durations.
    """
    from moviepy.editor import AudioFileClip, concatenate_audioclips

    audio_clips = []
    full_timeline = []
    offset_sec = 0.0
    prev_speaker = None

    silence_path = None
    if pause_sec > 0:
        silence_path = output_path + ".pause.wav"
        _create_silence_wav(silence_path, duration_sec=pause_sec)

    opened_clips = []
    try:
        for idx, spec in enumerate(segment_specs):
            seg_path = spec["path"]
            speaker = str(spec.get("speaker") or "host").strip().lower()
            if idx > 0 and prev_speaker is not None and speaker != prev_speaker and silence_path:
                pause_clip = AudioFileClip(silence_path)
                opened_clips.append(pause_clip)
                audio_clips.append(pause_clip)
                offset_sec += float(pause_clip.duration)

            clip = AudioFileClip(seg_path)
            opened_clips.append(clip)
            audio_clips.append(clip)

            for ev in spec.get("timeline") or []:
                full_timeline.append(
                    {
                        "word": ev["word"],
                        "start": float(ev["start"]) + offset_sec,
                        "end": float(ev["end"]) + offset_sec,
                    }
                )

            offset_sec += float(clip.duration)
            prev_speaker = speaker

        if not audio_clips:
            raise ValueError("No audio segments provided to stitch_voice_segments")

        stitched = concatenate_audioclips(audio_clips)
        os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)
        stitched.write_audiofile(output_path, fps=44100, logger=None)
        stitched.close()
    finally:
        for c in opened_clips:
            try:
                c.close()
            except Exception:
                pass
        if silence_path and os.path.exists(silence_path):
            try:
                os.remove(silence_path)
            except OSError:
                pass

    return output_path, full_timeline


def run_generate_dual_voiceover_with_timestamps(
    scenes,
    output_path,
    male_voice="hi-IN-MadhurNeural",
    female_voice="hi-IN-SwaraNeural",
    rate=None,
    pause_sec=0.22,
):
    """Generate a two-speaker ('her' vs 'host') stitched narration track with exact timestamps.

    Falls back to single-voice generation cleanly if all scenes share one speaker.
    """
    speakers = {str(s.get("speaker") or "host").strip().lower() for s in (scenes or [])}
    if len(speakers) <= 1:
        full_text = " ".join(
            " ".join(str(s.get("text", "")).replace("\n", " ").split())
            for s in (scenes or [])
        ).strip()
        only_voice = female_voice if next(iter(speakers), "host") in {"her", "she", "female", "girl"} else male_voice
        return run_generate_voiceover_with_timestamps(full_text, output_path, voice=only_voice, rate=rate)

    seg_dir = os.path.dirname(output_path) or "."
    os.makedirs(seg_dir, exist_ok=True)
    segment_specs = []
    temp_paths = []
    try:
        for idx, scene in enumerate(scenes):
            text = " ".join(str(scene.get("text", "")).replace("\n", " ").split()).strip()
            if not text:
                continue
            speaker = str(scene.get("speaker") or "host").strip().lower()
            is_female = speaker in {"her", "she", "female", "girl"}
            voice = female_voice if is_female else male_voice
            seg_rate = "+8%" if is_female else (rate or _get_default_tts_rate())
            seg_path = os.path.join(seg_dir, f"_dual_seg_{idx}.mp3")
            temp_paths.append(seg_path)
            _, tl = run_generate_voiceover_with_timestamps(text, seg_path, voice=voice, rate=seg_rate)
            segment_specs.append({"path": seg_path, "timeline": tl, "speaker": speaker})

        return stitch_voice_segments(segment_specs, output_path, pause_sec=pause_sec)
    finally:
        for p in temp_paths:
            if os.path.exists(p):
                try:
                    os.remove(p)
                except OSError:
                    pass
