import argparse
import os
import random
import time
from datetime import datetime

from dotenv import load_dotenv

from main import main as run_pipeline
from pipeline.feedback_loop import (
    append_analytics_snapshot,
    append_reel_outcome,
    summarize_feedback,
    get_optimal_posting_times,
    load_used_topics,
    load_recent_titles,
    is_topic_or_title_similar,
    save_used_topic,
)
from pipeline.make_handler import retry_pending_posts, check_make_webhook_health, fetch_analytics_from_make
from pipeline.insta_handler import get_insta_client, get_performance_data
from pipeline.script_gen import generate_topic_from_domain


# ── Niche guard: keywords that MUST appear in topics for this account ──
_NICHE_KEYWORDS = [
    "attract", "girl", "ladki", "psychology", "signal", "eye contact",
    "mixed signal", "texting", "text", "body language", "friendzone", "relationship",
    "behavior", "chase", "interest", "test", "decode", "hide", "feelings",
    "emotion", "dating", "conversation", "silence", "pull", "mirror",
    "reply", "message", "baat", "pyar", "dost", "ignore", "like", "zone",
    "gaze", "glance", "touch", "tension", "boundar", "distance", "availab",
    "scarcity", "respect", "attention", "ghost", "flirt", "smile", "feet",
    "stare", "pupil", "voice", "cancel", "unread", "seen", "dm", "story",
]
_OFF_NICHE_SIGNALS = [
    "mountain", "himalay", "diwali", "deepawali", "monsoon", "barsaat",
    "farmer", "kisan", "driving", "gaon", "village", "budhe", "purana",
    "safar", "yatra journey", "subah ka sankalp", "rasika", "mumbai ka",
    "panchayat", "bachche", "prakriti", "sanskritik",
]


def _is_on_niche(topic: str) -> bool:
    """Return True only if the topic is clearly about attraction/psychology/relationships."""
    t = topic.lower()
    # Reject if off-niche signals dominate
    off_hits = sum(1 for sig in _OFF_NICHE_SIGNALS if sig in t)
    if off_hits >= 1:
        return False
    # Accept if any niche keyword is present
    return any(kw in t for kw in _NICHE_KEYWORDS)


load_dotenv()


def _env_flag(name, default="false"):
    return os.getenv(name, default).strip().lower() in {"1", "true", "yes", "on"}


def _get_domain():
    return (os.getenv("CONTENT_DOMAIN") or "female psychology, attraction secrets, body language signals, eye contact secrets, and relationship dynamics").strip()


def _default_times_for_count(count):
    # Peak IST posting times based on account analytics:
    # 16:00 = proven best slot (Friendzone reels got 2.5K views here)
    # 19:00 = prime evening scroll | 21:00 = backup third slot
    presets = {
        1: ["19:00"],
        2: ["16:00", "19:00"],
        3: ["16:00", "19:00", "21:00"],
    }
    return presets.get(count, ["16:00", "19:00", "21:00", "21:30"][:count])


def _read_schedule_times(reels_per_day):
    raw = (os.getenv("REEL_SCHEDULE_TIMES") or "").strip()
    if not raw:
        return _default_times_for_count(reels_per_day)

    times = [t.strip() for t in raw.split(",") if t.strip()]
    if len(times) < reels_per_day:
        defaults = _default_times_for_count(reels_per_day)
        for t in defaults:
            if t not in times:
                times.append(t)
            if len(times) == reels_per_day:
                break

    return times[:reels_per_day]


# TTS voice pool — Edge TTS only has 2 Hindi voices available
# Persisted across GitHub Actions runs via data/voice_index.txt
_TTS_VOICES = [
    "hi-IN-MadhurNeural",   # Male — deep, authoritative
    "hi-IN-SwaraNeural",    # Female — warm, engaging
]
_VOICE_INDEX_FILE = os.path.join("data", "voice_index.txt")


def _load_voice_index():
    """Load the current voice rotation index from disk."""
    try:
        if os.path.exists(_VOICE_INDEX_FILE):
            with open(_VOICE_INDEX_FILE, "r") as f:
                return int(f.read().strip())
    except (ValueError, OSError):
        pass
    return 0


def _save_voice_index(index):
    """Persist voice index to disk so rotation survives across runs."""
    try:
        os.makedirs(os.path.dirname(_VOICE_INDEX_FILE), exist_ok=True)
        with open(_VOICE_INDEX_FILE, "w") as f:
            f.write(str(index))
    except OSError:
        pass


def _pick_next_voice():
    """Rotate TTS voice each reel. Persisted to disk — works across GitHub Actions runs."""
    idx = _load_voice_index()
    voice = _TTS_VOICES[idx % len(_TTS_VOICES)]
    _save_voice_index(idx + 1)
    print(f"[Voice] Using TTS voice: {voice} (slot {idx % len(_TTS_VOICES) + 1}/{len(_TTS_VOICES)})")
    return voice



# ---------------------------------------------------------------------------
# Analytics failure tracking — warn when feedback loop has been broken too long
# ---------------------------------------------------------------------------
_ANALYTICS_FAIL_FILE = os.path.join("data", "analytics_fail_count.txt")


def _increment_analytics_fail_counter():
    """Increment consecutive analytics failure count and warn if too many."""
    count = 0
    try:
        if os.path.exists(_ANALYTICS_FAIL_FILE):
            with open(_ANALYTICS_FAIL_FILE, "r") as f:
                count = int(f.read().strip())
    except (ValueError, OSError):
        pass

    count += 1
    try:
        os.makedirs("data", exist_ok=True)
        with open(_ANALYTICS_FAIL_FILE, "w") as f:
            f.write(str(count))
    except OSError:
        pass

    if count >= 3:
        print(f"[Analytics] [WARN] Analytics fetch has failed {count} times in a row!")
        print("[Analytics] Your feedback loop is running on stale data.")
        print("[Analytics] Fix: Set up MAKE_ANALYTICS_WEBHOOK_URL in .env / GitHub Secrets.")
        print("[Analytics] See implementation_plan.md -> Scenario B for setup instructions.")


def _reset_analytics_fail_counter():
    """Reset the consecutive failure counter after a successful fetch."""
    try:
        if os.path.exists(_ANALYTICS_FAIL_FILE):
            os.remove(_ANALYTICS_FAIL_FILE)
    except OSError:
        pass


def _should_fetch_analytics_today() -> bool:
    """Returns True if we haven't fetched analytics today yet."""
    fetch_file = os.path.join("data", "last_analytics_fetch.txt")
    today = datetime.now().strftime("%Y-%m-%d")
    
    try:
        if os.path.exists(fetch_file):
            with open(fetch_file, "r") as f:
                last_fetch = f.read().strip()
                if last_fetch == today:
                    return False
    except OSError:
        pass
        
    return True


def _mark_analytics_fetched_today():
    """Records that we fetched analytics today."""
    fetch_file = os.path.join("data", "last_analytics_fetch.txt")
    today = datetime.now().strftime("%Y-%m-%d")
    
    try:
        os.makedirs("data", exist_ok=True)
        with open(fetch_file, "w") as f:
            f.write(today)
    except OSError:
        pass


def create_and_post_one_reel():
    # ✅ Retry any reels that failed to reach Make.com in a previous run
    # before spending time generating a brand-new reel.
    try:
        retried = retry_pending_posts()
        if retried:
            print(f"[Pending] {retried} previously failed reel(s) posted successfully via retry.")
    except Exception as retry_err:
        print(f"[Pending] Retry step failed (non-fatal): {retry_err}")

    max_retries = 3
    for attempt in range(1, max_retries + 1):
        try:
            domain = _get_domain()
            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            print(f"[{now}] Starting automated reel cycle for domain: {domain} (Attempt {attempt}/{max_retries})")

            # Health-check Make.com before spending time generating a reel
            health = check_make_webhook_health()
            if not health["healthy"]:
                print(f"[Health] [WARN] Make.com issue detected: {health['message']}")
                print("[Health] The reel will still be generated and queued, but may fail to post.")
            for k, v in health.get("details", {}).items():
                print(f"[Health] {k}: {v}")

            # Fetch live analytics only if the feature flag is on AND we haven't fetched today
            analytics_data = None
            insta_cl = None  # Keep the client alive for story posting later
            if _env_flag("ENABLE_INSTAGRAM_ANALYTICS", "true"):
                if _should_fetch_analytics_today():
                    # ── Priority 1: Make.com analytics (official Graph API, no cloud IP blocks) ──
                    print("[Analytics] Trying Make.com analytics first (cloud-IP-safe)...")
                    analytics_data = fetch_analytics_from_make()
                    if analytics_data:
                        print(f"[Analytics] ✅ Make.com analytics fetched: {len(analytics_data)} reels.")
                    else:
                        # ── Priority 2: Direct instagrapi (works if session is fresh & IP not blocked) ──
                        print("[Analytics] Make.com returned no data. Trying direct instagrapi fallback...")
                        insta_cl = get_insta_client()
                        if insta_cl:
                            print("[Analytics] Instagram client authenticated. Fetching live analytics...")
                            analytics_data = get_performance_data(insta_cl)
                        else:
                            print("[Analytics] Instagram client not available (session missing/expired).")
                            print("[Analytics] To fix: Run 'python generate_session.py' locally, then update INSTA_SESSION GitHub Secret.")
                    # Always mark fetched after first attempt (success or fail).
                    # No retry on 2nd run — prevents double Make.com credit usage.
                    _mark_analytics_fetched_today()
                else:
                    print("[Analytics] Already fetched analytics today. Skipping to avoid rate limits.")
                    # Still try to get an insta client for story posting even if we skip analytics
                    insta_cl = get_insta_client()
            else:
                print("Skipping Instagram analytics fetch (ENABLE_INSTAGRAM_ANALYTICS=false).")

            # Only persist real analytics — never save error strings
            if isinstance(analytics_data, list) and analytics_data:
                append_analytics_snapshot(domain, analytics_data)
                _reset_analytics_fail_counter()
            elif analytics_data is None and not _should_fetch_analytics_today():
                # 2nd run of the day — load today's already-saved snapshot from history
                # so main.py gets real data and doesn't try instagrapi again.
                from pipeline.feedback_loop import _read_history
                recent = _read_history(limit=1)
                if recent and isinstance(recent[-1].get("analytics"), list):
                    analytics_data = recent[-1]["analytics"]
                    print(f"[Analytics] 2nd run: using today's cached snapshot ({len(analytics_data)} reels) — no extra API call.")
            else:
                _increment_analytics_fail_counter()
                print("[Feedback] No live data to save. Will rely on existing history for feedback.")

            # Build enriched feedback summary from all saved history
            feedback_summary = summarize_feedback(limit=30)
            if feedback_summary:
                print(f"[Feedback] History loaded: {feedback_summary.splitlines()[0]}")
            else:
                print("[Feedback] No history yet — starting fresh.")

            # Fix 1: Load used topics for deduplication
            used_topics = load_used_topics(limit=100)
            print(f"[Dedup] {len(used_topics)} topics in history — will avoid repeats.")

            # Series continuation: only allow unused Part 2 candidates (never Part 3+ spam)
            series_topic = None
            avoid_pool = list(used_topics) + load_recent_titles(limit=35)
            if feedback_summary and "SERIES CONTINUATION QUEUE" in feedback_summary:
                import re
                in_series_section = False
                for line in feedback_summary.splitlines():
                    clean_line = line.strip()
                    if "SERIES CONTINUATION QUEUE" in clean_line:
                        in_series_section = True
                        continue
                    if not in_series_section:
                        continue
                    if not clean_line.startswith("-"):
                        if clean_line:
                            break
                        continue
                    if re.match(r'^-\s*[Pp]art\s*2\s*:', clean_line):
                        candidate_series = clean_line.lstrip("- ").strip()
                        if not is_topic_or_title_similar(candidate_series, avoid_pool):
                            series_topic = candidate_series
                            print(f"[Series] Auto-continuing strong Part 2: {series_topic}")
                            break

            # Generate topic informed by real feedback + dedup
            if series_topic:
                topic = series_topic
                print(f"[Series] Using continuation topic: {topic}")
            else:
                topic = generate_topic_from_domain(
                    domain=domain,
                    analytics_data=analytics_data,
                    feedback_summary=feedback_summary,
                    used_topics=used_topics,
                )
            print(f"Selected topic: {topic}")

            # ── Niche guard: re-generate topic if it drifted off-niche ───────
            MAX_NICHE_RETRIES = 3
            for niche_attempt in range(MAX_NICHE_RETRIES):
                if _is_on_niche(topic):
                    break
                print(f"[NicheGuard] Topic '{topic}' appears off-niche (attempt {niche_attempt+1}/{MAX_NICHE_RETRIES}). Re-generating...")
                topic = generate_topic_from_domain(
                    domain=domain,
                    analytics_data=analytics_data,
                    feedback_summary=feedback_summary,
                    used_topics=used_topics,
                )
                print(f"[NicheGuard] New topic: {topic}")
            if not _is_on_niche(topic):
                fallback_topics = [
                    "what it means when she breaks eye contact and looks down vs sideways",
                    "why pulling back slightly makes her start chasing your attention",
                    "how her feet direction and body angle reveal hidden attraction",
                    "why going calm and silent after a cold signal reverses the dynamic",
                    "the difference between polite laughter and genuine attraction body language",
                    "what sudden nervousness and fidgeting around you actually signals",
                    "why matching her exact investment level creates instant attraction tension",
                    "micro-glances and eye contact in a crowded room when she thinks you are not looking",
                    "why setting one calm boundary flips friendzone energy into respect",
                    "how prolonged eye contact during group talk reveals her real focus",
                ]
                random.shuffle(fallback_topics)
                picked_fallback = next(
                    (ft for ft in fallback_topics if not is_topic_or_title_similar(ft, avoid_pool)),
                    fallback_topics[0],
                )
                print(f"[NicheGuard] Could not get on-niche topic after {MAX_NICHE_RETRIES} tries. Using rotated fallback: '{picked_fallback}'")
                topic = picked_fallback

            # Fix 4: Pick rotating TTS voice
            voice = _pick_next_voice()

            # Run full pipeline — pass feedback_summary, voice, pre-fetched analytics,
            # and the authenticated Instagram client so main.py doesn't make duplicate
            # API calls or fail to post stories due to missing session.
            result = run_pipeline(
                topic,
                feedback_summary=feedback_summary,
                tts_voice_override=voice,
                insta_client=insta_cl,
                analytics_data=analytics_data,
            )

            if isinstance(result, dict):
                append_reel_outcome(
                    topic=topic,
                    script_data=result.get("script") or {},
                    metadata=result.get("metadata") or {},
                )
                output_file = result.get("output_file", "output_video.mp4")
                print(f"[Pipeline] ✅ Reel generated: {output_file}")
                print(f"[Pipeline] ✅ Topic: '{topic}'")
                print(f"[Pipeline] ✅ Webhook payload sent to Make.com (comment posts in ~90s)")
            else:
                print(f"[Pipeline] ⚠️ Pipeline returned unexpected result type: {type(result)}")

            # Fix 1: Save used topic after successful run
            save_used_topic(topic)
            print(f"[Dedup] Topic saved to history: '{topic}'")

            print("Automated reel cycle finished successfully.")
            return  # Success!

        except Exception as e:
            import traceback
            err_type = type(e).__name__
            print(f"\n[ERROR] ❌ Pipeline crashed on attempt {attempt}/{max_retries}")
            print(f"[ERROR] Type : {err_type}")
            print(f"[ERROR] Message: {e}")
            traceback.print_exc()

            if attempt < max_retries:
                print(f"[ERROR] Waiting 60 seconds before retry {attempt + 1}/{max_retries}...")
                time.sleep(60)
            else:
                print("[FATAL ERROR] Max retries reached. Pipeline failed permanently.")
                raise e



def run_scheduler_loop():
    reels_per_day = int(os.getenv("REELS_PER_DAY", "2"))

    # Fix 3: Use analytics-optimal times if available, else fall back to .env
    fallback_times = _read_schedule_times(reels_per_day)
    times_to_run = get_optimal_posting_times(fallback_times=fallback_times)
    # Ensure we have exactly reels_per_day slots
    times_to_run = times_to_run[:reels_per_day]
    if len(times_to_run) < reels_per_day:
        times_to_run = fallback_times[:reels_per_day]

    print(f"Scheduler configured for {reels_per_day} reels/day")
    print(f"Posting times: {times_to_run}")


    run_now = _env_flag("RUN_FIRST_REEL_NOW", "false")
    if run_now:
        create_and_post_one_reel()

    last_run_by_time = {}
    print("Scheduler running. Press Ctrl+C to stop.")
    while True:
        now = datetime.now()
        now_hhmm = now.strftime("%H:%M")
        today = now.strftime("%Y-%m-%d")

        for run_time in times_to_run:
            already_ran_today = last_run_by_time.get(run_time) == today
            if now_hhmm == run_time and not already_ran_today:
                create_and_post_one_reel()
                last_run_by_time[run_time] = today

        time.sleep(20)


def run_immediate_batch(count):
    print(f"Running immediate batch: {count} reels")
    for idx in range(1, count + 1):
        print(f"\n--- Reel {idx}/{count} ---")
        create_and_post_one_reel()


def parse_args():
    parser = argparse.ArgumentParser(
        description="Automate domain-focused Reel creation/posting with feedback loop."
    )
    parser.add_argument(
        "--mode",
        choices=["scheduler", "batch"],
        default="scheduler",
        help="scheduler: run daily at scheduled times, batch: run N reels immediately",
    )
    parser.add_argument(
        "--count",
        type=int,
        default=2,
        help="How many reels to run immediately in batch mode",
    )
    return parser.parse_args()


if __name__ == "__main__":
    args = parse_args()

    if args.mode == "batch":
        run_immediate_batch(max(1, args.count))
    else:
        run_scheduler_loop()
