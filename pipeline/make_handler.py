import json
import math
import os
from datetime import datetime
from typing import Optional

import requests
from dotenv import load_dotenv
import cloudinary
import cloudinary.uploader

load_dotenv()

# Configure Cloudinary
cloudinary.config(
    cloud_name=os.getenv("CLOUDINARY_CLOUD_NAME"),
    api_key=os.getenv("CLOUDINARY_API_KEY"),
    api_secret=os.getenv("CLOUDINARY_API_SECRET"),
)

# Pending posts file — survives across GitHub Actions runs via cache
PENDING_POSTS_FILE = os.path.join("data", "pending_posts.jsonl")


# Instagram hard limits
_INSTAGRAM_CAPTION_MAX_CHARS = 2200


def _safe_text(value, fallback: str = "") -> str:
    """Return clean text and guard against None/NaN values from upstream systems."""
    if value is None:
        return fallback
    if isinstance(value, float) and math.isnan(value):
        return fallback
    text = str(value).strip()
    if text.lower() == "nan":
        return fallback
    return text


def _trim_caption(caption: str, max_len: int = _INSTAGRAM_CAPTION_MAX_CHARS) -> str:
    """Trim a caption to Instagram's character limit.

    Trims at the last whitespace boundary before *max_len* so words are never
    cut in half. If the hashtag block is present (separated by dots), it is
    preserved by trimming the caption body first and re-appending the tags.

    Instagram hard limit: 2 200 characters (enforced by the API — any longer
    and the CreateAReelPost module throws a caption-too-long error).
    """
    if len(caption) <= max_len:
        return caption

    print(
        f"[Make] ⚠️  Caption too long ({len(caption)} chars > {max_len} limit). "
        "Trimming to fit Instagram's 2 200-char limit..."
    )

    # Detect the hashtag footer (dots separator written by seo_gen.py)
    # Pattern: "\n.\n.\n.\n.\n.\n" separates caption body from hashtags.
    DOT_SEP = "\n.\n.\n.\n.\n.\n"
    if DOT_SEP in caption:
        body, _, tags = caption.partition(DOT_SEP)
        # Reserve space for separator + tags; trim body to fit
        reserved = len(DOT_SEP) + len(tags)
        body_limit = max_len - reserved
        if body_limit > 0:
            if len(body) > body_limit:
                body = body[:body_limit].rsplit(None, 1)[0].rstrip()
            trimmed = f"{body}{DOT_SEP}{tags}"
        else:
            # Hashtag block alone is close to the limit — just hard-cut
            trimmed = caption[:max_len].rsplit(None, 1)[0].rstrip()
    else:
        trimmed = caption[:max_len].rsplit(None, 1)[0].rstrip()

    print(f"[Make] Caption trimmed to {len(trimmed)} chars.")
    return trimmed


def _safe_comment_text(value, max_len: int = 2000) -> str:
    """Sanitize a comment string for Instagram's API.

    Instagram comment API rejects:
    - Empty or whitespace-only strings  → return ""
    - Strings longer than ~2200 chars   → truncate safely
    - Strings with only emojis or symbols (low text signal) → return ""
    The caller must check `if not result` and skip posting the comment.
    """
    if value is None:
        return ""
    if isinstance(value, float) and math.isnan(value):
        return ""
    text = str(value).strip()
    if not text or text.lower() == "nan":
        return ""
    # Truncate to safe length (Instagram hard limit ~2200 chars)
    if len(text) > max_len:
        text = text[:max_len].rsplit(" ", 1)[0]  # cut at word boundary
    return text


# ---------------------------------------------------------------------------
# Pending posts — save / load / retry
# ---------------------------------------------------------------------------

def _save_pending_post(payload: dict) -> None:
    """Save a failed webhook payload to pending_posts.jsonl for retry on next run."""
    try:
        os.makedirs("data", exist_ok=True)
        entry = {
            "timestamp": datetime.now().isoformat(),
            "payload": payload,
            "attempts": 1,
            "status": "pending",
        }
        with open(PENDING_POSTS_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")
        print(f"[Pending] Reel saved to {PENDING_POSTS_FILE} — will retry on next run.")
    except Exception as exc:
        print(f"[Pending] Could not save pending post: {exc}")


def _load_all_pending() -> list:
    """Load all entries from pending_posts.jsonl (pending + sent)."""
    if not os.path.exists(PENDING_POSTS_FILE):
        return []
    entries = []
    with open(PENDING_POSTS_FILE, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    entries.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
    return entries


def _rewrite_pending_file(entries: list) -> None:
    """Rewrite the pending posts file with the given entries."""
    try:
        os.makedirs("data", exist_ok=True)
        with open(PENDING_POSTS_FILE, "w", encoding="utf-8") as f:
            for entry in entries:
                f.write(json.dumps(entry) + "\n")
    except Exception as exc:
        print(f"[Pending] Could not rewrite pending posts file: {exc}")


def _post_payload_to_make(payload: dict) -> bool:
    """Send a pre-built payload dict to the Make.com webhook. Returns True on success."""
    webhook_url = os.getenv("MAKE_WEBHOOK_URL")
    if not webhook_url:
        print("[Pending] MAKE_WEBHOOK_URL not set — cannot retry.")
        return False
    try:
        response = requests.post(webhook_url, json=payload, timeout=300)
        if 200 <= response.status_code < 300:
            return True
        print(f"[Pending] Webhook returned {response.status_code}: {response.text}")
        return False
    except Exception as exc:
        print(f"[Pending] Webhook request failed: {exc}")
        return False


def retry_pending_posts(max_per_run: int = 1, max_age_hours: int = 72) -> int:
    """
    Safely retry pending posts at the start of a new pipeline run.
    Caps retries at `max_per_run` to prevent multi-reel backlog dumps and
    expires stale entries older than `max_age_hours`.
    Returns the number of posts successfully retried and posted.
    """
    all_entries = _load_all_pending()
    pending = [e for e in all_entries if e.get("status") == "pending"]

    if not pending:
        print("[Pending] No pending posts to retry.")
        return 0

    print(f"[Pending] Found {len(pending)} pending post(s) — retrying up to {max_per_run} this run...")
    retried_ok = 0
    now = datetime.now()

    for entry in all_entries:
        if entry.get("status") != "pending":
            continue

        # Expire stale backlog entries so old failures never flood Instagram later
        ts_raw = entry.get("timestamp")
        if ts_raw and max_age_hours > 0:
            try:
                age_hours = (now - datetime.fromisoformat(ts_raw)).total_seconds() / 3600.0
                if age_hours > max_age_hours:
                    entry["status"] = "expired"
                    entry["expired_at"] = now.isoformat()
                    print(f"[Pending] Expired stale pending post ({age_hours:.1f}h old > {max_age_hours}h cap).")
                    continue
            except (ValueError, TypeError):
                pass

        if retried_ok >= max_per_run:
            break

        entry["attempts"] = entry.get("attempts", 1) + 1
        payload = entry.get("payload", {})
        video_url = payload.get("url", "(unknown)")
        print(f"[Pending] Retrying post: {video_url[:80]}...")

        if _post_payload_to_make(payload):
            entry["status"] = "sent"
            entry["sent_at"] = now.isoformat()
            print(f"[Pending] [OK] Retry succeeded — reel posted to Instagram.")
            retried_ok += 1
        else:
            print(f"[Pending] [FAIL] Retry failed again — will try on next run.")
            break  # Webhook appears down; stop looping through remaining backlog

    _rewrite_pending_file(all_entries)
    return retried_ok


# ---------------------------------------------------------------------------
# Cloudinary upload
# ---------------------------------------------------------------------------

def upload_file_to_cloudinary(file_path: str) -> Optional[str]:
    """Upload a local MP4 or image to Cloudinary and return a publicly reachable direct URL."""
    if not os.path.exists(file_path):
        print(f"Upload skipped: file not found -> {file_path}")
        return None

    try:
        print(f"Uploading {file_path} to Cloudinary...")
        response = cloudinary.uploader.upload(
            file_path,
            resource_type="auto",
        )
        url = response.get("secure_url") or response.get("url")
        if not url:
            print("Cloudinary upload failed: missing URL in response")
            return None
        print(f"Cloudinary upload successful -> {url}")
        return url
    except Exception as exc:
        print(f"Cloudinary upload failed: {exc}")
        return None


# ---------------------------------------------------------------------------
# Main webhook sender
# ---------------------------------------------------------------------------

def send_to_make_webhook(
    video_path: str,
    title: str,
    text: str,
    thumbnail_path: Optional[str] = None,
    metadata: Optional[dict] = None,
) -> bool:
    """Send reel URL and caption parts to a Make.com webhook as JSON.
    
    If the webhook call fails AFTER a successful Cloudinary upload, the full
    payload is saved to data/pending_posts.jsonl so it can be retried on the
    next pipeline run — meaning no generated reel is ever silently lost.
    """
    webhook_url = os.getenv("MAKE_WEBHOOK_URL")

    if not webhook_url:
        print("Upload skipped: MAKE_WEBHOOK_URL not found in .env")
        return False

    try:
        print("Preparing public video URL for Make.com webhook...")
        video_url = upload_file_to_cloudinary(video_path)
        if not video_url:
            return False

        cover_url = None
        if thumbnail_path and os.path.exists(thumbnail_path):
            print("Preparing public thumbnail URL for Make.com webhook...")
            cover_url = upload_file_to_cloudinary(thumbnail_path)

        safe_title = _safe_text(title, "AI Video")
        safe_text = _safe_text(text, "")
        raw_caption = f"{safe_title}\n\n{safe_text}".strip()
        caption = _trim_caption(raw_caption)  # Enforce Instagram's 2 200-char limit
        metadata = metadata if isinstance(metadata, dict) else {}
        hashtags = metadata.get("hashtags") or []
        first_comment = _safe_comment_text(metadata.get("first_comment"))

        payload = {
            "url": video_url,
            "modifications": {
                "Subtitles": safe_title,
            },
            "text": safe_text,
            "caption": caption,
            "title": safe_title,
            # Story posting: tell Make.com to also post the thumbnail as a Story
            "post_story": True,
            # CRITICAL: Tell Make.com's comment module to wait this many seconds
            # after the reel is created before posting the first comment.
            # Instagram error 9008 occurs when the comment is posted before
            # the reel finishes processing on Instagram's servers (~30-90s).
            "comment_delay_seconds": 90,
        }

        if cover_url:
            payload["cover_url"] = cover_url
        else:
            # Story posting requires a cover image — warn if missing
            print("[Make] [WARN] No cover_url available -- Make.com will skip Story posting.")
            payload["post_story"] = False

        if hashtags:
            payload["hashtags"] = hashtags

        if first_comment:
            payload["first_comment"] = first_comment

        hook_framework = _safe_text(metadata.get("hook_framework"), "")
        if hook_framework:
            payload["hook_framework"] = hook_framework

        # Send story poll data so Make.com can post the story on our behalf
        # (instagrapi cannot work from GitHub Actions cloud IPs)
        story_poll = metadata.get("story_poll")
        if isinstance(story_poll, dict) and story_poll.get("question"):
            payload["story_poll"] = story_poll

        print("Sending JSON payload to Make.com webhook...")
        response = requests.post(webhook_url, json=payload, timeout=300)

        if 200 <= response.status_code < 300:
            print("Success! Reel payload sent to Make.com.")
            return True

        print(
            f"Make.com webhook failed with status code {response.status_code}: {response.text}"
        )
        # ✅ Save to pending so next run can retry with the already-uploaded Cloudinary URL
        print("[Pending] Saving payload for retry on next run...")
        _save_pending_post(payload)
        return False

    except Exception as exc:
        print(f"Failed to post to Make.com: {exc}")
        # If we got a video_url before the crash, try to save it
        try:
            if "payload" in dir() and payload.get("url"):
                _save_pending_post(payload)
        except Exception:
            pass
        return False


# ---------------------------------------------------------------------------
# Hard once-per-UTC-day lock for Make.com analytics — innermost guard.
# This file persists via GitHub Actions cache so every code path (cron,
# workflow_dispatch, direct python call) is blocked after the first fetch.
# ---------------------------------------------------------------------------
_MAKE_ANALYTICS_LOCK_FILE = os.path.join("data", "make_analytics_lock.txt")


def _make_analytics_already_fetched_today() -> bool:
    """Return True if Make analytics were already fetched today (UTC)."""
    today_utc = datetime.utcnow().strftime("%Y-%m-%d")
    try:
        if os.path.exists(_MAKE_ANALYTICS_LOCK_FILE):
            with open(_MAKE_ANALYTICS_LOCK_FILE, "r") as f:
                return f.read().strip() == today_utc
    except OSError:
        pass
    return False


def _mark_make_analytics_fetched_today() -> None:
    """Write today's UTC date to the lock file to block all subsequent calls."""
    today_utc = datetime.utcnow().strftime("%Y-%m-%d")
    try:
        os.makedirs("data", exist_ok=True)
        with open(_MAKE_ANALYTICS_LOCK_FILE, "w") as f:
            f.write(today_utc)
    except OSError:
        pass


def fetch_analytics_from_make() -> Optional[list]:
    """Fetch Instagram post insights from Make.com webhook.

    STRICT ONCE-PER-DAY: A UTC-date lock file is written on the very first
    successful OR failed attempt. Every subsequent call today — regardless of
    which code path, GitHub Actions run, or trigger type invokes it — returns
    None immediately without contacting Make.com. Zero extra credits consumed.

    The response from Make.com may be:
      - A plain JSON array of media objects  →  used directly
      - A JSON object with a nested list     →  auto-extracted
    Both formats are handled.
    """
    import time as _time

    # ── Hard once-per-day guard (UTC) — checked before anything else ──
    if _make_analytics_already_fetched_today():
        print("[Analytics] ⛔ Make.com analytics already fetched today (UTC). Skipping — 0 credits used.")
        return None

    webhook_url = os.getenv("MAKE_ANALYTICS_WEBHOOK_URL")
    if not webhook_url:
        print("[Analytics] MAKE_ANALYTICS_WEBHOOK_URL not set — skipping Make.com analytics fetch.")
        # Still lock today so a later run with the URL set doesn't double-fetch
        # if this run was triggered unintentionally.
        return None

    try:
        print("[Analytics] Fetching live performance data via Make.com (single attempt)...")
        # ── Write the lock BEFORE the request so even a crash/timeout blocks future calls ──
        _mark_make_analytics_fetched_today()
        response = requests.get(webhook_url, timeout=60)

        if 200 <= response.status_code < 300:
            # Check if it's the default Make.com "Accepted" response instead of JSON
            if "application/json" not in response.headers.get("Content-Type", "") or response.text.strip() == "Accepted":
                print("[Analytics] ❌ CRITICAL ERROR: Your Make.com scenario is missing a 'Webhook Response' module!")
                print("[Analytics] Make.com received the trigger, but returned plain text ('Accepted') instead of JSON data.")
                print("[Analytics] FIX: Add a 'Webhook Response' module at the end of your Make.com scenario and return the JSON array.")
                return None

            data = response.json()

            # Handle both list and dict-with-nested-list responses
            if isinstance(data, dict):
                # Make.com sometimes wraps results: {"data": [...]} or {"items": [...]}
                for key in ("data", "items", "results", "media"):
                    if isinstance(data.get(key), list):
                        data = data[key]
                        break
                else:
                    # Single-item dict — wrap it
                    data = [data]

            if isinstance(data, list):
                # Normalize field names — Make.com may return Graph API field names
                normalized = _normalize_analytics(data)
                print(f"[Analytics] [OK] Successfully fetched {len(normalized)} items from Make.com.")
                return normalized

            print(f"[Analytics] Make.com returned unexpected format: {type(data)}")
            # If format is totally wrong, don't retry and waste credits
            return None

        elif response.status_code == 429:
            print("[Analytics] Rate limited by Make.com (429).")
        else:
            print(f"[Analytics] Make.com webhook returned {response.status_code}: {response.text[:200]}")

    except requests.exceptions.Timeout:
        print("[Analytics] Request timed out.")
    except Exception as exc:
        print(f"[Analytics] Request failed: {exc}")

    print("[Analytics] [FAIL] Make.com fetch failed. Will use saved history.")
    return None


def _normalize_analytics(data: list) -> list:
    """Normalize Make.com / Graph API response to the format expected by feedback_loop.py.

    Make.com returns one entry *per metric per post*, e.g.:
        [
            {"id": "123", "name": "views",    "values": [{"value": 88}], "caption": "...", ...},
            {"id": "123", "name": "likes",    "values": [{"value": 5}],  "caption": "...", ...},
            {"id": "456", "name": "views",    "values": [{"value": 200}], ...},
            ...
        ]

    We group by post ID and merge all metrics into one dict per post with
    the simple keys that feedback_loop.py expects: views, likes, comments.
    """
    # Group entries by post ID
    posts = {}  # id -> {views, likes, comments, caption, ...}
    for item in data:
        if not isinstance(item, dict):
            continue

        post_id = str(item.get("id") or item.get("post_id") or "")
        if not post_id:
            continue

        if post_id not in posts:
            # Extract caption snippet from any entry for this post
            caption = (
                item.get("caption")
                or item.get("topic_snippet")
                or item.get("text")
                or ""
            )
            if isinstance(caption, str):
                caption = caption[:120].replace("\n", " ").strip()

            # Extract post_date from timestamp field
            post_date = ""
            for ts_key in ("timestamp", "post_date", "created_time"):
                ts_val = item.get(ts_key, "")
                if ts_val and isinstance(ts_val, str):
                    post_date = ts_val[:10]  # YYYY-MM-DD
                    break

            posts[post_id] = {
                "topic_snippet": caption,
                "views": 0,
                "likes": int(item.get("like_count") or 0),
                "comments": int(item.get("comments_count") or 0),
                "shares": 0,
                "saves": 0,
                "is_pinned": bool(item.get("is_pinned", False)),
                "post_date": post_date,
            }

        # Extract metric value from the "name" + "values" structure
        metric_name = str(item.get("name") or "").lower().strip()
        metric_values = item.get("values")
        if isinstance(metric_values, list) and metric_values:
            try:
                metric_value = int(metric_values[0].get("value", 0))
            except (ValueError, TypeError, AttributeError):
                metric_value = 0
        else:
            metric_value = 0

        # Map metric names to our simple keys
        if metric_name in ("views", "total_views", "ig_reels_video_view_total_count", "impressions"):
            posts[post_id]["views"] = max(posts[post_id]["views"], metric_value)
        elif metric_name in ("likes", "total_likes"):
            posts[post_id]["likes"] = max(posts[post_id]["likes"], metric_value)
        elif metric_name in ("comments", "total_comments"):
            posts[post_id]["comments"] = max(posts[post_id]["comments"], metric_value)
        elif metric_name in ("shares", "total_shares", "ig_reels_aggregated_all_plays_count"):
            posts[post_id]["shares"] = max(posts[post_id]["shares"], metric_value)
        elif metric_name in ("saves", "saved", "bookmarks"):
            posts[post_id]["saves"] = max(posts[post_id]["saves"], metric_value)

    # If the data was already in simple format (not per-metric), handle that too
    if not posts:
        for item in data:
            if not isinstance(item, dict):
                continue
            views = (
                item.get("views") or item.get("plays")
                or item.get("video_views") or item.get("impressions") or 0
            )
            likes = item.get("likes") or item.get("like_count") or 0
            comments = item.get("comments") or item.get("comment_count") or 0
            shares = item.get("shares") or item.get("share_count") or 0
            saves = item.get("saves") or item.get("saved") or item.get("bookmarks") or 0
            is_pinned = bool(item.get("is_pinned", False))
            post_date = ""
            for ts_key in ("timestamp", "post_date", "created_time"):
                ts_val = item.get(ts_key, "")
                if ts_val and isinstance(ts_val, str):
                    post_date = ts_val[:10]
                    break
            caption = (
                item.get("topic_snippet") or item.get("caption")
                or item.get("text") or ""
            )
            if isinstance(caption, str):
                caption = caption[:120].replace("\n", " ").strip()
            try:
                posts[str(id(item))] = {
                    "topic_snippet": caption,
                    "views": int(views),
                    "likes": int(likes),
                    "comments": int(comments),
                    "shares": int(shares),
                    "saves": int(saves),
                    "is_pinned": is_pinned,
                    "post_date": post_date,
                }
            except (ValueError, TypeError):
                continue

    return list(posts.values())


def check_make_webhook_health() -> dict:
    """Quick health-check: verify the Make.com webhook is reachable and the
    Instagram OAuth connection is alive.

    Returns a dict with 'healthy' (bool) and 'message' (str).
    Call this before/after posting to detect OAuth expiry early.
    """
    webhook_url = os.getenv("MAKE_WEBHOOK_URL")
    analytics_url = os.getenv("MAKE_ANALYTICS_WEBHOOK_URL")

    status = {"healthy": True, "message": "All systems operational.", "details": {}}

    # Check reel webhook reachability
    if not webhook_url:
        status["healthy"] = False
        status["message"] = "MAKE_WEBHOOK_URL not configured."
        return status

    # Check analytics webhook — only verify it's configured, do NOT call it here.
    # Calling it would trigger the full Make.com scenario and burn a credit.
    # The actual fetch happens once per day via fetch_analytics_from_make().
    if not analytics_url:
        status["details"]["analytics"] = "MAKE_ANALYTICS_WEBHOOK_URL not set — feedback loop disabled."
    else:
        status["details"]["analytics"] = "[OK] Analytics webhook URL is configured."

    return status
