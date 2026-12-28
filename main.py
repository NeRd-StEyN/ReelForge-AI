import os
import json
import re
import glob

# CRITICAL FIX for MoviePy 1.x crashing on modern Pillow 10+
import PIL.Image
if not hasattr(PIL.Image, 'ANTIALIAS'):
    PIL.Image.ANTIALIAS = PIL.Image.LANCZOS

from pipeline.script_gen import generate_script_payload
from pipeline.voice_gen import (
    run_generate_voiceover,
    run_generate_voiceover_with_timestamps,
    run_generate_dual_voiceover_with_timestamps,
)
from pipeline.visual_gen import fetch_pexels_video, fetch_pexels_image, create_placeholder_image
from pipeline.video_editor import create_video
from pipeline.seo_gen import generate_seo_metadata, save_metadata
from pipeline.insta_handler import get_insta_client, get_performance_data
from pipeline.feedback_loop import append_analytics_snapshot, summarize_feedback
from dotenv import load_dotenv

load_dotenv()

def clean_json_response(response_text):
    """Extracts JSON from a response string that might contain markdown blocks."""
    match = re.search(r'\{.*\}', response_text, re.DOTALL)
    if match:
        return match.group(0)
    return response_text


def _env_flag(name, default="false"):
    return os.getenv(name, default).strip().lower() in {"1", "true", "yes", "on"}


def _get_tts_voice():
    return (os.getenv("TTS_VOICE") or "hi-IN-SwaraNeural").strip()


def _get_tts_rate():
    return (os.getenv("TTS_RATE") or "+12%").strip()


def cleanup_generated_assets():
    """Remove old generated scene files so each run starts clean."""
    patterns = [
        "assets/audio/scene_*.mp3",
        "assets/audio/_dual_seg_*.mp3",
        "assets/audio/full_narration.mp3",
        "assets/video/scene_*.mp4",
        "assets/images/scene_*.jpg",
        "assets/images/placeholder_*.jpg",
        "output_videoTEMP_MPY_wvf_snd.mp4",
    ]

    removed = 0
    for pattern in patterns:
        for path in glob.glob(pattern):
            try:
                os.remove(path)
                removed += 1
            except OSError:
                pass

    print(f"Cleanup complete. Removed {removed} old generated files.")

def main(topic, feedback_summary="", tts_voice_override=None, insta_client=None, analytics_data=None):
    print(f"Starting pipeline...")
    tts_voice = tts_voice_override or _get_tts_voice()
    tts_rate = _get_tts_rate()
    print(f"[Voice] TTS voice: {tts_voice} | Rate: {tts_rate}")

    if _env_flag("AUTO_CLEANUP_ASSETS", "true"):
        cleanup_generated_assets()

    # 0. Optional: Fetch Instagram analytics directly via Python (0 Make.com credits).
    # If analytics_data was already provided by the caller (e.g. auto_scheduler),
    # skip the duplicate fetch entirely to avoid double API calls & double errors.
    if analytics_data is not None:
        print(f"[Analytics] Using pre-fetched analytics data ({len(analytics_data)} reels).")
    elif _env_flag("ENABLE_INSTAGRAM_ANALYTICS", "true"):
        cl = insta_client or get_insta_client()
        analytics_data = get_performance_data(cl) if cl else None
        if analytics_data:
            print(f"[Analytics] Live data fetched via Python: {len(analytics_data)} reels.")
            domain = os.getenv(
                "CONTENT_DOMAIN",
                "female psychology, attraction secrets, body language signals, eye contact secrets, and relationship dynamics",
            )
            append_analytics_snapshot(domain, analytics_data)
        else:
            print("[Analytics] Live fetch failed — script will use saved history if available.")
    else:
        print("Skipping Instagram analytics fetch (ENABLE_INSTAGRAM_ANALYTICS=false).")

    # Build feedback summary from saved history if not passed in.
    # This ensures direct `python main.py "topic"` runs get the same
    # analytics intelligence as the scheduler path.
    if not feedback_summary:
        feedback_summary = summarize_feedback(limit=30)
        if feedback_summary:
            print(f"[Feedback] Built summary from saved history: {feedback_summary.splitlines()[0]}")
        else:
            print("[Feedback] No saved history yet — running without performance context.")

    # 1. Generate Script using AI Feedback
    print(f"Brainstorming script using topic: '{topic}' and past performance data...")
    script_json = generate_script_payload(topic, analytics_data=analytics_data, feedback_summary=feedback_summary)

    scenes = script_json['scenes']
    print(f"Done Script generated with {len(scenes)} scenes.")
    
    use_single_narration = _env_flag("SINGLE_NARRATION_MODE", "true")
    voiceover_paths = []
    visual_paths = []
    alt_visual_paths = []
    word_timeline = None
    
    # Create asset folders if they don't exist
    os.makedirs("assets/audio", exist_ok=True)
    os.makedirs("assets/video", exist_ok=True)
    os.makedirs("assets/images", exist_ok=True)
    
    for i, scene in enumerate(scenes):
        print(f"Processing scene {i+1}/{len(scenes)}...")
        if not use_single_narration:
            # Legacy mode: generate one voice clip per scene.
            vo_path = f"assets/audio/scene_{i+1}.mp3"
            run_generate_voiceover(scene['text'], vo_path, voice=tts_voice, rate=tts_rate)
            voiceover_paths.append(vo_path)
        
        # Get visual mood from scene data (new field from updated script_gen)
        visual_mood = scene.get('visual_mood', 'neutral')

        # 3. Fetch Visuals — with mood and scene index for diversity
        visual_path = f"assets/video/scene_{i+1}.mp4"
        # Try video first
        res = fetch_pexels_video(
            scene['visual_keyword'],
            visual_path,
            visual_mood=visual_mood,
            scene_index=i,
        )
        if not res:
            # Fallback to image
            visual_path = f"assets/images/scene_{i+1}.jpg"
            res = fetch_pexels_image(
                scene['visual_keyword'],
                visual_path,
                visual_mood=visual_mood,
                scene_index=i,
            )
        
        if not res:
            print(f"No visual found for scene {i+1}. Using placeholder.")
            visual_path = f"assets/images/placeholder_{i+1}.jpg"
            create_placeholder_image(visual_path, scene['visual_keyword'])
            visual_paths.append(visual_path)
        else:
            visual_paths.append(visual_path)

        # Optional split-screen dual-POV secondary visual (skipped for classic_clean full-screen Reels)
        is_classic = str(script_json.get("format_type") or "classic_clean").strip().lower() == "classic_clean"
        alt_kw = "" if is_classic else str(scene.get("visual_keyword_alt") or "").strip()
        alt_res = None
        if alt_kw:
            alt_path = f"assets/video/scene_{i+1}_alt.mp4"
            alt_res = fetch_pexels_video(alt_kw, alt_path, visual_mood=visual_mood, scene_index=i + 4)
            if not alt_res:
                alt_path = f"assets/images/scene_{i+1}_alt.jpg"
                alt_res = fetch_pexels_image(alt_kw, alt_path, visual_mood=visual_mood, scene_index=i + 4)
        alt_visual_paths.append(alt_res)
            
    if use_single_narration:
        full_narration_path = "assets/audio/full_narration.mp3"
        is_classic = str(script_json.get("format_type") or "classic_clean").strip().lower() == "classic_clean"
        has_dual_speaker = (not is_classic) and any(
            str(s.get("speaker") or "").strip().lower() in {"her", "she", "female", "girl"}
            for s in scenes
        )
        if has_dual_speaker:
            print("[Voice] Dual-speaker script detected — stitching female/male dialogue track...")
            try:
                _, word_timeline = run_generate_dual_voiceover_with_timestamps(
                    scenes,
                    full_narration_path,
                    rate=tts_rate,
                )
            except Exception as dual_err:
                print(f"[Voice] Dual-voice fallback to single voice ({dual_err})")
                has_dual_speaker = False

        if not has_dual_speaker:
            print("Generating one continuous narration track for smoother voice flow...")
            full_narration_text = " ".join(
                " ".join(str(scene.get('text', '')).replace("\n", " ").split())
                for scene in scenes
            ).strip()
            _, word_timeline = run_generate_voiceover_with_timestamps(
                full_narration_text,
                full_narration_path,
                voice=tts_voice,
                rate=tts_rate,
            )
        voice_input = full_narration_path
    else:
        voice_input = voiceover_paths

    # 5. Generate SEO Metadata (generate first to get title with part numbers for video overlay)
    print("Generating SEO metadata...")
    metadata = generate_seo_metadata(topic, script_json)
    save_metadata(metadata, "video_metadata.json")

    print("Assembling final video...")
    output_file = "output_video.mp4"
    # Pass content theme and full script_data for multi-format visual overlays + SFX
    create_video(
        scenes,
        voice_input,
        visual_paths,
        output_file,
        word_timeline=word_timeline,
        content_theme="default",  # Auto-detected from scenes + domain inside create_video
        title=metadata.get('title', ''),  # Pass title to allow dynamic header banners for series
        script_data=script_json,
        alt_visuals=alt_visual_paths,
    )
    
    # 6. Auto Send to Make.com
    caption_tags = metadata.get('hashtags') or metadata.get('tags') or []
    caption_text = f"{metadata.get('description', '')}".strip()
    from pipeline.make_handler import send_to_make_webhook
    thumb_path = output_file.replace(".mp4", "_thumbnail.jpg")
    webhook_success = send_to_make_webhook(
        output_file,
        metadata.get('title', 'AI Video'),
        caption_text,
        thumbnail_path=thumb_path,
        metadata=metadata,
    )
    
    # 7. Auto Share to Story (Delegated to Make.com in Cloud execution)
    if _env_flag("AUTO_POST_STORY", "true"):
        try:
            if os.path.exists(thumb_path):
                from pipeline.insta_handler import post_poll_story
                story_poll = metadata.get("story_poll")
                cl = insta_client or get_insta_client()
                if cl:
                    print(f"[Story] Attempting direct story post...")
                    success = post_poll_story(cl, thumb_path, story_poll=story_poll)
                    if success:
                        print("[Story] ✅ Story posted directly!")
                    else:
                        print("[Story] Note: Direct story skipped (Instagram cloud IP block). Story payload sent to Make.com.")
                else:
                    print("[Story] Note: Direct story skipped (Session unavailable in cloud). Story payload sent to Make.com.")
            else:
                print(f"[Story] Thumbnail not found at {thumb_path} — skipping story post.")
        except Exception as story_err:
            print(f"[Story] Note: Direct story skipped ({story_err}). Story payload sent to Make.com.")

    # Ensure topic is recorded in deduplication log
    try:
        from pipeline.feedback_loop import save_used_topic
        save_used_topic(topic)
    except Exception:
        pass

    print(f"Pipeline complete! Video saved to: {output_file}")
    print(f"Metadata saved to: video_metadata.json")
    return {
        "topic": topic,
        "script": script_json,
        "metadata": metadata,
        "output_file": output_file,
    }

if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1:
        topic = " ".join(sys.argv[1:])
    else:
        # On-niche fallback: always use an attraction/psychology topic
        # so direct `python main.py` runs never generate off-niche content
        topic = "why girls suddenly lose interest when you're always available"
    main(topic)
