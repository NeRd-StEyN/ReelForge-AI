import requests
import os
import json
import random
from dotenv import load_dotenv
from PIL import Image, ImageDraw

load_dotenv()

_USED_PEXELS_VIDEO_IDS = set()
_USED_PEXELS_IMAGE_IDS = set()

# Persistent blacklist file to avoid repeating visuals across runs
_BLACKLIST_FILE = os.path.join("data", "pexels_used_ids.json")


def _load_persistent_blacklist():
    """Load previously used Pexels IDs from disk to avoid visual repetition."""
    global _USED_PEXELS_VIDEO_IDS, _USED_PEXELS_IMAGE_IDS
    try:
        if os.path.exists(_BLACKLIST_FILE):
            with open(_BLACKLIST_FILE, "r") as f:
                data = json.load(f)
            _USED_PEXELS_VIDEO_IDS.update(data.get("video_ids", []))
            _USED_PEXELS_IMAGE_IDS.update(data.get("image_ids", []))
    except Exception:
        pass


def _save_persistent_blacklist():
    """Save used Pexels IDs to disk for cross-run deduplication."""
    try:
        os.makedirs(os.path.dirname(_BLACKLIST_FILE), exist_ok=True)
        # Keep only the last 500 IDs to prevent the list from growing forever
        video_ids = list(_USED_PEXELS_VIDEO_IDS)[-500:]
        image_ids = list(_USED_PEXELS_IMAGE_IDS)[-500:]
        with open(_BLACKLIST_FILE, "w") as f:
            json.dump({"video_ids": video_ids, "image_ids": image_ids}, f)
    except Exception:
        pass


# Load blacklist on module import
_load_persistent_blacklist()


# ── Diverse visual fallback queries with cinematic situational storytelling ──────────
_DIVERSE_FALLBACK_QUERIES = [
    # Situational & Relatable Moments
    "man looking at phone in dark room moody cinematic",
    "person texting on smartphone night street cinematic",
    "couple sitting together cafe awkward silence cinematic",
    "woman checking phone notification subtle expression cinematic",
    "person walking away down empty street night lights",
    "thoughtful person looking out window rain cinematic",
    "subtle eye contact across room crowd slow motion",
    "hands holding coffee cup tension conversation",
    # Eye contact & intense glances
    "intense eye contact woman portrait close up cinematic",
    "confident woman subtle smile camera golden hour portrait",
    "mysterious woman neon lighting close up eyes cinematic",
    "attractive woman dark moody shadow eye contact portrait",
    "man deep thought urban street night cinematic",
    "woman silhouette intense eyes dramatic lighting portrait",
    "couple talking evening city aesthetic slow motion",
]

# Mood-specific visual modifiers for deep emotional alignment
_MOOD_MODIFIERS = {
    "mysterious": ["dark lighting", "mysterious shadows", "neon reflection", "fog atmosphere"],
    "confident": ["direct gaze camera", "golden hour", "confident smile", "urban street cinematic"],
    "dramatic": ["dramatic spotlight", "high contrast", "rain cinematic", "silhouette backlit"],
    "warm": ["golden hour warm tones", "intimate setting", "soft candlelight", "cozy coffee shop"],
    "dark": ["dark moody aesthetic", "shadow play", "night city neon", "low key lighting"],
    "energetic": ["dynamic motion", "fast zoom eye contact", "vibrant colors", "city lights"],
    "elegant": ["studio lighting", "luxury aesthetic", "minimalist portrait", "cinematic film look"],
    "neutral": ["cinematic lighting", "aesthetic composition", "natural street look", "shallow depth of field"],
}

# Words that indicate completely off-topic stock footage (must be stripped)
_OFF_TOPIC_BLACKLIST = [
    "prosthetic", "balloon", "party", "hospital", "office", "laptop",
    "sports", "group", "gym", "workout", "abandoned", "zombie", "monster"
]


def _build_realistic_query(query, visual_mood="neutral", scene_index=0):
    """Build a realistic, highly relevant stock search query supporting both facial and situational b-roll."""
    base = " ".join(str(query or "").split()).lower()

    # Remove off-topic blacklisted words
    for bad_word in _OFF_TOPIC_BLACKLIST:
        if bad_word in base:
            base = base.replace(bad_word, "").strip()

    # Remove cartoon/anime/illustration terms
    for remove_term in ["cartoon", "anime", "illustration", "drawing", "sketch"]:
        if remove_term in base:
            base = base.replace(remove_term, "").strip()

    if not base:
        return random.choice(_DIVERSE_FALLBACK_QUERIES)

    # Situational context check
    situational_terms = [
        "phone", "text", "cafe", "street", "walking", "sitting", "couple",
        "night", "dark", "silence", "conversation", "hands", "window",
        "shadow", "room", "city", "crowd", "car"
    ]
    has_situation = any(term in base for term in situational_terms)
    has_anchor = any(w in base for w in ["eye", "face", "portrait", "glance", "gaze", "close up", "looking"])
    has_person = any(w in base for w in ["woman", "girl", "female", "lady", "model", "man", "guy", "couple", "person", "someone", "people"])

    # If neither person nor situation is specified, add natural subject
    if not has_person and not has_situation:
        base = f"person {base}"
    
    # If no facial anchor and no situation, anchor to expressive portrait
    if not has_anchor and not has_situation:
        base = f"{base} close up portrait"

    # Mood-specific modifiers — avoid extra darkness on Scene 0 so faces stay clearly visible
    if scene_index == 0 and visual_mood in {"mysterious", "dark", "dramatic"}:
        selected_mod = random.choice(["direct gaze camera", "natural street look", "shallow depth of field", "cinematic close up portrait"])
    else:
        mood_mods = _MOOD_MODIFIERS.get(visual_mood, _MOOD_MODIFIERS["neutral"])
        selected_mod = random.choice(mood_mods)

    # Color variety per scene
    color_variety = ["", "warm tones", "cool tones", "high contrast", "soft light"][scene_index % 5]

    return f"{base} {selected_mod} {color_variety} cinematic".strip()


def _pick_diverse_pexels_item(items, used_ids):
    """Prefer unseen assets first, then fall back to any item if exhausted."""
    unseen = [item for item in items if item.get("id") not in used_ids]
    pool = unseen if unseen else items
    if not pool:
        return None
    choice = random.choice(pool)
    item_id = choice.get("id")
    if item_id is not None:
        used_ids.add(item_id)
        _save_persistent_blacklist()  # Persist after each pick
    return choice

def _try_fetch_pexels_video(search_query, output_path, headers):
    """Internal helper: attempt to fetch a video for a single search query (most relevant pages first)."""
    for page in (1, 2, 3):
        url = f"https://api.pexels.com/videos/search?query={search_query}&per_page=15&page={page}&orientation=portrait&size=large"

        response = requests.get(url, headers=headers, timeout=25)
        if response.status_code != 200:
            continue

        data = response.json()
        if data.get('total_results', 0) <= 0:
            continue

        picked_video = _pick_diverse_pexels_item(data.get('videos', []), _USED_PEXELS_VIDEO_IDS)
        if not picked_video:
            continue

        video_files = picked_video.get('video_files', [])
        if not video_files:
            continue

        # Prioritize portrait/vertical videos (height >= width) first
        portrait_files = [v for v in video_files if (v.get('height', 0) or 0) >= (v.get('width', 0) or 0)]
        candidate_files = portrait_files if portrait_files else video_files

        # Find the highest resolution video among candidates
        best_video = max(candidate_files, key=lambda v: (v.get('width', 0) or 0) * (v.get('height', 0) or 0))
        video_url = best_video['link']
        # Download the video
        video_data = requests.get(video_url, timeout=60).content
        with open(output_path, 'wb') as f:
            f.write(video_data)
        return output_path
    return None


def fetch_pexels_video(query, output_path, visual_mood="neutral", scene_index=0):
    """Fetches a stock video from Pexels with mood-aware diversity. Falls back to varied queries."""
    api_key = os.getenv("PEXELS_API_KEY")
    if not api_key:
        print("PEXELS_API_KEY not found. Skipping video fetch.")
        return None
    
    headers = {"Authorization": api_key}
    search_query = _build_realistic_query(query, visual_mood, scene_index)
    print(f"  Pexels video search: '{search_query}' (mood: {visual_mood})")

    # Try primary query first
    result = _try_fetch_pexels_video(search_query, output_path, headers)
    if result:
        return result

    # Fallback: try 2 random diverse queries (mood-filtered if possible)
    mood_filtered = [q for q in _DIVERSE_FALLBACK_QUERIES if any(m in q.lower() for m in _MOOD_MODIFIERS.get(visual_mood, ["cinematic"]))]
    fallback_pool = mood_filtered if mood_filtered else _DIVERSE_FALLBACK_QUERIES
    for fallback_q in random.sample(fallback_pool, min(2, len(fallback_pool))):
        print(f"  Primary video query failed. Retrying with fallback: '{fallback_q}'")
        result = _try_fetch_pexels_video(fallback_q, output_path, headers)
        if result:
            return result

    return None

def _try_fetch_pexels_image(search_query, output_path, headers):
    """Internal helper: attempt to fetch an image for a single search query (most relevant pages first)."""
    for page in (1, 2, 3):
        url = f"https://api.pexels.com/v1/search?query={search_query}&per_page=15&page={page}&orientation=portrait"

        response = requests.get(url, headers=headers, timeout=25)
        if response.status_code != 200:
            continue

        data = response.json()
        if data.get('total_results', 0) <= 0:
            continue

        picked_photo = _pick_diverse_pexels_item(data.get('photos', []), _USED_PEXELS_IMAGE_IDS)
        if not picked_photo:
            continue

        image_url = picked_photo['src']['large']
        image_data = requests.get(image_url, timeout=30).content
        with open(output_path, 'wb') as f:
            f.write(image_data)
        return output_path
    return None


def fetch_pexels_image(query, output_path, visual_mood="neutral", scene_index=0):
    """Fetches a stock image from Pexels with mood-aware diversity."""
    api_key = os.getenv("PEXELS_API_KEY")
    if not api_key:
        print("PEXELS_API_KEY not found. Skipping image fetch.")
        return None
    
    headers = {"Authorization": api_key}
    search_query = _build_realistic_query(query, visual_mood, scene_index)
    print(f"  Pexels image search: '{search_query}' (mood: {visual_mood})")

    # Try primary query first
    result = _try_fetch_pexels_image(search_query, output_path, headers)
    if result:
        return result

    # Fallback: try 2 random diverse queries
    mood_filtered = [q for q in _DIVERSE_FALLBACK_QUERIES if any(m in q.lower() for m in _MOOD_MODIFIERS.get(visual_mood, ["cinematic"]))]
    fallback_pool = mood_filtered if mood_filtered else _DIVERSE_FALLBACK_QUERIES
    for fallback_q in random.sample(fallback_pool, min(2, len(fallback_pool))):
        print(f"  Primary image query failed. Retrying with fallback: '{fallback_q}'")
        result = _try_fetch_pexels_image(fallback_q, output_path, headers)
        if result:
            return result

    return None

def create_placeholder_image(output_path, text="Visual Placeholder"):
    """Creates a simple placeholder image."""
    img = Image.new('RGB', (1080, 1920), color=(73, 109, 137))
    d = ImageDraw.Draw(img)
    # Using default font for portability in this snippet
    d.text((400, 960), text, fill=(255, 255, 255))
    img.save(output_path)
    return output_path
