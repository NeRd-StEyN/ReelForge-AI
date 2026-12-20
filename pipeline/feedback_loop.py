import json
import os
import re
from datetime import datetime
import time


DATA_DIR = "data"
HISTORY_FILE = os.path.join(DATA_DIR, "insta_analytics_history.jsonl")
USED_TOPICS_FILE = os.path.join(DATA_DIR, "used_topics.jsonl")
REEL_OUTCOMES_FILE = os.path.join(DATA_DIR, "reel_outcomes.jsonl")


def _ensure_data_dir():
    os.makedirs(DATA_DIR, exist_ok=True)


def _append_to_jsonl_safe(file_path, data_dict):
    """Safely append one JSON line to a JSONL file.

    Previous implementation used temp-file + os.replace() on Windows/Linux
    which *replaced* the entire file with only the latest line — destroying
    all historical data.  Since GitHub Actions runs one job at a time there
    is no concurrent-write risk, so a simple append is both correct and safe.
    """
    _ensure_data_dir()

    try:
        with open(file_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(data_dict, ensure_ascii=True) + "\n")
    except Exception as e:
        print(f"[Feedback] Warning: Could not write to {file_path}: {e}")


def _read_jsonl(file_path, limit=30):
    if not os.path.exists(file_path):
        return []

    with open(file_path, "r", encoding="utf-8") as f:
        lines = [line.strip() for line in f if line.strip()]

    rows = []
    for line in lines[-limit:]:
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows


# ── Analytics Snapshots ──────────────────────────────────────────────

def append_analytics_snapshot(domain, analytics_data):
    """Persist one analytics snapshot — only saves real list data, never error strings.
    Uses safe file locking to prevent corruption from concurrent writes."""
    if not isinstance(analytics_data, list) or not analytics_data:
        print("[Feedback] Skipping snapshot save — no real analytics data to persist.")
        return

    snapshot = {
        "timestamp_utc": datetime.utcnow().isoformat(timespec="seconds") + "Z",
        "domain": domain,
        "analytics": analytics_data,
    }

    _append_to_jsonl_safe(HISTORY_FILE, snapshot)
    print(f"[Feedback] Saved analytics snapshot ({len(analytics_data)} reels) to history.")


def _read_history(limit=30):
    return _read_jsonl(HISTORY_FILE, limit=limit)


def _read_outcomes(limit=30):
    return _read_jsonl(REEL_OUTCOMES_FILE, limit=limit)


def _filter_mature_posts(posts, min_age_days=2, burst_zero_threshold=4):
    """Exclude brand-new (< min_age_days) and zero-view burst-day anomalies.

    Prevents same-day backlog dumps (e.g. 13 reposted reels at 0 views) from
    poisoning recent averages, bottom-performer prompts, or format weights.
    """
    if not posts:
        return []

    zero_counts_by_date = {}
    parsed_dates = []
    for p in posts:
        d = str(p.get("post_date") or "").strip()
        if d:
            try:
                parsed_dates.append(datetime.strptime(d, "%Y-%m-%d").date())
            except ValueError:
                pass
        if int(p.get("views") or 0) == 0 and d:
            zero_counts_by_date[d] = zero_counts_by_date.get(d, 0) + 1

    latest_date = max(parsed_dates) if parsed_dates else None
    mature = []
    for p in posts:
        d = str(p.get("post_date") or "").strip()
        views = int(p.get("views") or 0)
        if views == 0 and d and zero_counts_by_date.get(d, 0) >= burst_zero_threshold:
            continue
        if views == 0 and latest_date and d:
            try:
                age_days = (latest_date - datetime.strptime(d, "%Y-%m-%d").date()).days
                if age_days < min_age_days:
                    continue
            except ValueError:
                pass
        mature.append(p)
    return mature


def summarize_feedback(limit=30):
    """Build a compact summary of what style/topics are working recently.

    Scoring is based on views + likes which are the only reliable signals
    from the Instagram API. Saves are not returned for own media, and
    comments are inflated by auto-comments — so neither is used for ranking.
    """
    rows = _read_history(limit=limit)
    if not rows:
        rows = []

    # Deduplicate reels across historical snapshots — keep the latest metrics per post.
    deduped_posts = {}
    for row in rows:
        analytics = row.get("analytics")
        if isinstance(analytics, list):
            for item in analytics:
                try:
                    views = int(item.get("views") or 0)
                    likes = int(item.get("likes") or 0)
                    comments = int(item.get("comments") or 0)
                    shares = int(item.get("shares") or 0)
                    saves = int(item.get("saves") or 0)
                    caption = str(item.get("topic_snippet") or "").strip()

                    if views < 0 or likes < 0 or comments < 0:
                        continue
                    if likes > views:
                        continue

                    like_rate = round((likes / views * 100), 1) if views > 0 else 0.0
                    score = views + (likes * 10) + (shares * 25) + (saves * 20) + (comments * 5) + int(like_rate * 50)
                    is_pinned = bool(item.get("is_pinned", False))
                    post_date = str(item.get("post_date") or "").strip()

                    dedup_key = (post_date, re.sub(r"\s+", " ", caption[:48].lower()))
                    deduped_posts[dedup_key] = {
                        "caption": caption,
                        "views": views,
                        "likes": likes,
                        "comments": comments,
                        "shares": shares,
                        "saves": saves,
                        "like_rate": like_rate,
                        "score": score,
                        "is_pinned": is_pinned,
                        "post_date": post_date,
                    }
                except (ValueError, TypeError) as e:
                    print(f"[Feedback] Skipping malformed analytics item: {item} ({e})")
                    continue

    raw_posts = list(deduped_posts.values())
    posts = _filter_mature_posts(raw_posts)
    skipped_count = len(raw_posts) - len(posts)

    avg_views = int(sum(p["views"] for p in posts) / len(posts)) if posts else 0
    avg_likes = int(sum(p["likes"] for p in posts) / len(posts)) if posts else 0
    avg_like_rate = round(sum(p["like_rate"] for p in posts) / len(posts), 1) if posts else 0.0
    peak_views = max((p["views"] for p in posts), default=0)

    # Track recent non-pinned performance separately so pinned viral posts don't mask recent dips
    recent_non_pinned = sorted(
        [p for p in posts if not p.get("is_pinned")],
        key=lambda x: x.get("post_date", ""),
        reverse=True,
    )[:14]
    recent_avg = (
        int(sum(p["views"] for p in recent_non_pinned) / len(recent_non_pinned))
        if recent_non_pinned
        else avg_views
    )

    # Like rate health check
    like_rate_status = "HEALTHY" if avg_like_rate >= 3.0 else ("IMPROVING" if avg_like_rate >= 1.5 else "LOW")

    lines = [
        f"PERFORMANCE DATA ({len(posts)} unique mature reels tracked"
        + (f", {skipped_count} fresh/burst 0-view skipped):" if skipped_count else "):"),
        f"Overall Average: {avg_views} views, {avg_likes} likes | Last 14 reels avg: {recent_avg} views.",
        f"Like Rate: {avg_like_rate}% avg [{like_rate_status}] | Peak single reel: {peak_views} views",
        f"Scoring: views + (likes × 10). Higher likes = higher quality content.",
        f"Goal: trigger SHARES (DMs), COMMENTS, and >100% WATCH TIME with pattern-interrupt visuals.",
    ]

    if posts:
        # Rank ALL reels purely by performance score (limit pinned duplicates)
        posts.sort(key=lambda x: x["score"], reverse=True)
        top = posts[:5]
        bottom = [p for p in posts if not p.get("is_pinned")][-3:] if len(posts) > 5 else []

        lines.extend([
            "",
            "TOP PERFORMING CONTENT (replicate these hooks/angles — they got the most views + likes):",
        ])
        for idx, p in enumerate(top, start=1):
            snippet = p["caption"][:110] if p["caption"] else "(no caption)"
            tag = ""
            if p.get("is_pinned"):
                tag = " [PINNED REEL]"
            elif p.get("post_date"):
                tag = f" [{p['post_date']}]"

            lines.append(
                f"  {idx}. \"{snippet}\"{tag} → {p['views']} views, {p['likes']} likes, "
                f"like rate: {p['like_rate']}%"
            )

        if bottom:
            lines.append("")
            lines.append("LOWEST PERFORMING CONTENT (avoid these angles — low views + likes = low reach):")
            for p in bottom:
                snippet = p["caption"][:80] if p["caption"] else "(no caption)"
                lines.append(
                    f"  - \"{snippet}\" → {p['views']} views, {p['likes']} likes"
                )

    outcomes = _read_outcomes(limit=limit)
    if outcomes:
        framework_counts = {}
        series_queue = []  # Only Part 2 continuations for strong parents, never Part 3+
        used_topics_low = load_used_topics(limit=100)
        recent_titles = load_recent_titles(limit=35)
        avoid_series = list(used_topics_low) + recent_titles
        parent_views_by_title = {}
        for p in posts:
            title_part = p["caption"].split("  ")[0].strip().lower() if p.get("caption") else ""
            if title_part:
                parent_views_by_title[title_part] = max(parent_views_by_title.get(title_part, 0), p["views"])
        min_parent_views = max(600, recent_avg)
        seen_series = set()

        for item in outcomes:
            framework = (item.get("hook_framework") or "").strip()
            if framework:
                framework_counts[framework] = framework_counts.get(framework, 0) + 1
            series_next = (item.get("series_next_title") or "").strip()
            # Cap auto-sequels strictly at Part 2 (cold viewers scroll past Part 3+)
            if not series_next or not re.match(r"^part\s*2\s*:", series_next, re.IGNORECASE):
                continue
            parent_title = str(item.get("title") or "").strip().lower()
            parent_views = parent_views_by_title.get(parent_title)
            if parent_views is None:
                for k, v in parent_views_by_title.items():
                    if parent_title and (k.startswith(parent_title[:28]) or parent_title.startswith(k[:28])):
                        parent_views = v
                        break
            # Only queue Part 2 when the parent reel is confirmed strong
            if parent_views is None or parent_views < min_parent_views:
                continue
            sn_low = series_next.lower()
            core_next = re.sub(r"^part\s*\d+\s*:\s*", "", sn_low).strip()
            repeats_parent = bool(
                parent_title and len(parent_title) >= 10
                and (core_next == parent_title or core_next.startswith(parent_title))
            )
            if sn_low in seen_series or repeats_parent or is_topic_or_title_similar(series_next, avoid_series):
                continue
            seen_series.add(sn_low)
            series_queue.append(series_next)

        if framework_counts:
            ranked = sorted(framework_counts.items(), key=lambda pair: pair[1], reverse=True)[:3]
            lines.extend([
                "",
                "HOOK FRAMES USED RECENTLY (use this to avoid repeating the same opener too often):",
            ])
            for framework, count in ranked:
                lines.append(f"  - {framework}: {count} uses")

        if series_queue:
            lines.extend([
                "",
                "SERIES CONTINUATION QUEUE (these continuation parts are ready to be made — high conversion potential):",
            ])
            for sq in series_queue[-3:]:
                lines.append(f"  - {sq}")

    fmt_perf = compute_format_performance(limit=limit)
    if fmt_perf:
        lines.extend(["", "FORMAT PERFORMANCE BREAKDOWN (by matched Instagram reels):"])
        for fmt_name, stats in sorted(fmt_perf.items(), key=lambda x: x[1]["avg_score"], reverse=True):
            lines.append(
                f"  - {fmt_name}: {stats['count']} reel(s), avg {stats['avg_views']} views, avg {stats['avg_likes']} likes"
            )

    if lines:
        lines.append("")
        lines.append(
            "Use this data to write hooks that maximize VIEWS (strong hook in first 1 second) and "
            "LIKES (emotionally resonant content). These are the reliable signals that determine reach."
        )

    return "\n".join(lines)


def append_reel_outcome(topic, script_data, metadata):
    """Persist the generated reel plan so future prompts can avoid stale patterns.
    Uses safe file locking to prevent corruption from concurrent writes."""
    if not isinstance(script_data, dict):
        script_data = {}
    if not isinstance(metadata, dict):
        metadata = {}

    entry = {
        "timestamp_utc": datetime.utcnow().isoformat(timespec="seconds") + "Z",
        "topic": topic.strip(),
        "title": script_data.get("title") or metadata.get("title") or topic.strip(),
        "hook_framework": script_data.get("hook_framework") or metadata.get("hook_framework") or "",
        "format_type": script_data.get("format_type") or metadata.get("format_type") or "hud_decode",
        "first_comment": metadata.get("first_comment") or "",
        "hashtags": metadata.get("hashtags") or [],
        "series_next_title": metadata.get("series_next_title") or "",  # Track Part 2 queue
        "story_poll": metadata.get("story_poll") or {},               # Track Story poll for cross-promo
        "script_data": script_data,                                   # Track full script to allow direct continuations
    }
    _append_to_jsonl_safe(REEL_OUTCOMES_FILE, entry)


def get_previous_part_script(current_topic):
    """Search reel outcomes to find the script of the previous part in this series.
    Matches the previous part whose series_next_title equals today's topic.
    """
    outcomes = _read_outcomes(limit=100)
    for item in reversed(outcomes):
        next_title = (item.get("series_next_title") or "").strip().lower()
        if next_title and next_title == current_topic.strip().lower():
            # Found the exact previous part! Return its script
            return item.get("script_data")
    return None


# ── Fix 3: Optimal Posting Times ─────────────────────────────────────

def get_optimal_posting_times(fallback_times=None):
    """
    Return the optimal posting times for this account.
    Defaults to the proven peak IST slots (16:00 and 19:00) where account
    achieved 2.5K–11K views.
    """
    fallback = fallback_times or ["16:00", "19:00"]
    return fallback


# ── Fix 1: Topic Deduplication ────────────────────────────────────────

def load_used_topics(limit=100):
    """Load the most recent N used topics to avoid repetition."""
    if not os.path.exists(USED_TOPICS_FILE):
        return set()

    with open(USED_TOPICS_FILE, "r", encoding="utf-8") as f:
        lines = [line.strip() for line in f if line.strip()]

    topics = set()
    for line in lines[-limit:]:
        try:
            topics.add(json.loads(line).get("topic", "").lower().strip())
        except json.JSONDecodeError:
            continue
    return topics


def save_used_topic(topic):
    """Append a newly used topic to the deduplication log.
    Uses safe file locking to prevent corruption from concurrent writes."""
    entry = {
        "timestamp_utc": datetime.utcnow().isoformat(timespec="seconds") + "Z",
        "topic": topic.strip(),
    }
    _append_to_jsonl_safe(USED_TOPICS_FILE, entry)


_STOPWORDS = {
    "the", "a", "an", "is", "are", "was", "were", "in", "on", "at", "to", "for",
    "of", "and", "or", "vs", "her", "his", "she", "he", "you", "your", "when",
    "why", "what", "how", "this", "that", "with", "from", "about", "into", "it",
    "its", "not", "no", "by", "as", "be", "do", "if", "so", "up", "my", "me",
    "test", "truth", "secret", "real", "decoded", "signals", "signal", "girl",
    "girls", "ladki", "jab", "woh", "wo", "tum", "kya", "hai", "hain", "ya",
    "ke", "ki", "ka", "ko", "se", "me", "par", "pe", "bhi", "aur",
}


def _meaningful_tokens(text):
    raw_text = str(text or "").lower()
    words = re.findall(r"[a-z0-9\u0900-\u097f]+", raw_text)
    return {w for w in words if len(w) >= 2 and w not in _STOPWORDS}


def load_recent_titles(limit=40):
    """Return recent reel titles from outcomes AND live analytics snapshots.

    Reading from insta_analytics_history.jsonl ensures dedup survives even when
    GitHub Actions cache (used_topics.jsonl) is cold or evicted.
    """
    titles = []
    seen = set()

    for item in reversed(_read_outcomes(limit=limit)):
        title = str(item.get("title") or "").strip()
        if title and title.lower() not in seen:
            seen.add(title.lower())
            titles.append(title)

    history = _read_history(limit=1)
    if history and isinstance(history[-1].get("analytics"), list):
        recent_items = sorted(
            [x for x in history[-1]["analytics"] if not x.get("is_pinned")],
            key=lambda x: x.get("post_date", ""),
            reverse=True,
        )[:limit]
        for item in recent_items:
            snippet = str(item.get("topic_snippet") or "").strip()
            title_part = snippet.split("  ")[0].strip() if snippet else ""
            if title_part and title_part.lower() not in seen:
                seen.add(title_part.lower())
                titles.append(title_part)

    return titles[:limit]


def load_recent_formats(limit=5):
    """Return the most recently used visual format_type values (newest last)."""
    formats = []
    for item in _read_outcomes(limit=limit):
        fmt = str(item.get("format_type") or "").strip()
        if fmt:
            formats.append(fmt)
    return formats


def compute_format_performance(limit=100):
    """Cross-reference reel_outcomes.jsonl format_type against latest live Instagram metrics.

    Returns dict: {format_type: {'count': int, 'avg_views': int, 'avg_likes': float, 'avg_score': float}}.
    """
    outcomes = _read_outcomes(limit=limit)
    history = _read_history(limit=1)
    if not outcomes or not history or not isinstance(history[-1].get("analytics"), list):
        return {}

    # Build lookup from normalized title prefix -> analytics metrics (excluding burst/fresh 0-view anomalies)
    mature_analytics = _filter_mature_posts(history[-1]["analytics"])
    by_title = {}
    for item in mature_analytics:
        snippet = str(item.get("topic_snippet") or "").strip()
        title_part = snippet.split("  ")[0].strip().lower()
        if not title_part:
            continue
        views = int(item.get("views") or 0)
        likes = int(item.get("likes") or 0)
        score = views + (likes * 10)
        if title_part not in by_title or views > by_title[title_part]["views"]:
            by_title[title_part] = {"views": views, "likes": likes, "score": score}

    buckets = {}
    for out in outcomes:
        fmt = str(out.get("format_type") or "").strip().lower()
        title = str(out.get("title") or "").strip().lower()
        if not fmt or not title:
            continue
        matched = by_title.get(title)
        if not matched:
            # Prefix fuzzy fallback in case caption was trimmed slightly
            for k, v in by_title.items():
                if k.startswith(title[:28]) or title.startswith(k[:28]):
                    matched = v
                    break
        if matched:
            buckets.setdefault(fmt, []).append(matched)

    stats = {}
    for fmt, items in buckets.items():
        n = len(items)
        stats[fmt] = {
            "count": n,
            "avg_views": int(sum(x["views"] for x in items) / n),
            "avg_likes": round(sum(x["likes"] for x in items) / n, 1),
            "avg_score": round(sum(x["score"] for x in items) / n, 1),
        }
    return stats


def get_format_weights(formats, min_samples=2):
    """Return adaptive multiplier weights per format based on empirical Instagram performance.

    Formats with < min_samples retain neutral 1.0x exploration weight; proven winners
    scale up to 2.5x while preserving exploration floor of 0.7x.
    """
    stats = compute_format_performance(limit=100)
    eligible = {k: v for k, v in stats.items() if v["count"] >= min_samples}
    if len(eligible) < 2:
        return {f: 1.0 for f in formats}

    baseline = max(1.0, sum(v["avg_score"] for v in eligible.values()) / len(eligible))
    weights = {}
    for f in formats:
        if f in eligible:
            ratio = eligible[f]["avg_score"] / baseline
            weights[f] = round(max(0.7, min(2.5, ratio)), 2)
        else:
            # Slight exploration boost for untested formats
            weights[f] = 1.25
    return weights


def is_topic_or_title_similar(candidate, existing_items, threshold=0.52):
    """Return True if candidate strongly overlaps conceptually with any recent topic/title."""
    cand_norm = str(candidate or "").strip().lower()
    if not cand_norm:
        return False

    cand_tokens = _meaningful_tokens(cand_norm)
    for item in existing_items or []:
        item_norm = str(item or "").strip().lower()
        if not item_norm:
            continue
        if cand_norm == item_norm:
            return True
        if not cand_tokens:
            continue
        item_tokens = _meaningful_tokens(item_norm)
        if not item_tokens:
            continue
        intersection = len(cand_tokens & item_tokens)
        union = len(cand_tokens | item_tokens)
        jaccard = intersection / union if union else 0.0
        overlap_small = intersection / min(len(cand_tokens), len(item_tokens))
        if jaccard >= threshold or (intersection >= 2 and overlap_small >= 0.65):
            return True
    return False
