import os
import json
import random
import re
import time
import requests
from dotenv import load_dotenv

load_dotenv()

# ── Model configuration ──────────────────────────────────
# 1. Google Gemini via Google AI Studio (100% Free: 1500 req/day)
_GEMINI_MODELS = ["gemini-2.5-flash", "gemini-flash-latest"]

# 2. OpenRouter fallback models (100% Free models only)
_OPENROUTER_PRIMARY_MODEL = (os.getenv("OPENROUTER_MODEL") or "").strip() or "z-ai/glm-5.3:free"
_fallback_env = (os.getenv("OPENROUTER_FALLBACK_MODELS") or "").strip() or "nvidia/nemotron-3.5-lightning:free"
_OPENROUTER_FALLBACK_MODELS = [m.strip() for m in _fallback_env.split(",") if m.strip()]
_OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1/chat/completions"


def _get_content_language():
    return (os.getenv("CONTENT_LANGUAGE") or "hindi").strip().lower()

# Phrases that signal Gemini or other models are leaking chain-of-thought reasoning.
_THINKING_PREAMBLE_PATTERNS = [
    "here's a thinking process",
    "here is a thinking process",
    "here's my thinking",
    "here is my thinking",
    "let me think through",
    "let me analyze",
    "let me break this down",
    "thinking process:",
    "my thought process",
    "step-by-step thinking",
    "**analyze the request",
    "1.  **analyze",
    "1. **analyze",
    "the hook framework is",
    "special rule says",
    "user safety: safe",
    "user safety:",
    "sample title",
    "sample story",
    # Additional patterns observed leaking into live Instagram captions:
    "we need to",
    "let's draft",
    "let's map out",
    "let's refine",
    "let's parse",
    "i need to incorporate",
    "but maybe simpler",
    "let me draft",
    "here's a draft",
    "here is a draft",
    "draft:",
    "output:",
    "line 1:",
    "line 2:",
    "line 3:",
    "line 4:",
    "line 5:",
    "we need a caption",
    "we need to write",
    "we need to produce",
    "i need to write",
    "let's write",
    "here is the caption",
    "here's the caption",
    "final caption:",
]


def _strip_thinking_preamble(text: str) -> str:
    """Remove chain-of-thought preamble and meta-instructions from plain text responses."""
    lower = text.lower()
    is_thinking = any(p in lower for p in _THINKING_PREAMBLE_PATTERNS)
    if not is_thinking:
        return text

    print("[LLM] Detected thinking preamble/meta-text in response — stripping...")

    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]

    clean_paras = []
    for para in paragraphs:
        lower_p = para.lower()
        if any(p in lower_p for p in _THINKING_PREAMBLE_PATTERNS):
            continue
        first_line = para.splitlines()[0].strip() if para.splitlines() else ""
        if first_line.startswith(("#", "**", "*", "1.", "2.", "3.")):
            continue
        clean_paras.append(para)

    if clean_paras:
        return "\n\n".join(clean_paras)

    # Fallback if all were matched
    for para in reversed(paragraphs):
        lower_para = para.lower()
        if any(skip in lower_para for skip in (
            "here's the", "here is the", "final answer", "the comment is",
            "output:", "result:", "answer:"
        )):
            after = para.split(":", 1)[-1].strip()
            if after:
                return after
        if len(para) > 5 and not any(p in lower_para for p in _THINKING_PREAMBLE_PATTERNS):
            return para

    lines = [l.strip() for l in text.splitlines() if l.strip() and not any(p in l.lower() for p in _THINKING_PREAMBLE_PATTERNS)]
    return lines[-1] if lines else text


def _extract_json_block(text):
    content = str(text or "").strip()
    start = content.find("{")
    end = content.rfind("}")
    if start != -1 and end != -1 and end > start:
        return content[start : end + 1]
    return content


def _normalize_content(content, json_mode=False):
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                parts.append(item.get("text", ""))
            elif isinstance(item, str):
                parts.append(item)
        content = "\n".join(parts)

    text = str(content or "").strip()
    if text.startswith("```json"):
        text = text[7:]
    if text.startswith("```"):
        text = text[3:]
    if text.endswith("```"):
        text = text[:-3]
    text = text.strip()

    # For JSON mode, extract the JSON object directly — NEVER strip paragraphs with preamble stripper
    if json_mode:
        return _extract_json_block(text)

    # Strip thinking preamble only on plain-text prompts (captions, topics, etc.)
    return _strip_thinking_preamble(text)


def _call_gemini_direct(prompt, model="gemini-2.5-flash", json_mode=False):
    """Call Google Gemini API directly (100% Free via Google AI Studio).
    
    Provides best-in-class Hindi Devanagari generation and guaranteed JSON output.
    """
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise ValueError("GEMINI_API_KEY not set")

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    headers = {"Content-Type": "application/json"}
    generation_config = {
        "temperature": 0.7,
        "maxOutputTokens": 3000,
    }
    if json_mode:
        generation_config["responseMimeType"] = "application/json"

    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": generation_config,
    }

    resp = requests.post(url, headers=headers, json=payload, timeout=60)
    resp.raise_for_status()
    data = resp.json()

    candidates = data.get("candidates", [])
    if not candidates:
        raise ValueError(f"Gemini returned empty candidates: {data}")

    parts = candidates[0].get("content", {}).get("parts", [])
    if not parts:
        raise ValueError(f"Gemini response missing text parts: {data}")

    return parts[0].get("text", "")


def _call_openrouter(prompt, model, json_mode=False):
    """Call OpenRouter API with a given model. Returns response text."""
    api_key = os.getenv("OPENROUTER_API_KEY", "").strip()
    if not api_key:
        raise ValueError("OPENROUTER_API_KEY not found in environment variables.")

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://reelforge.ai",
        "X-Title": "ReelForge AI",
    }
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": 2500,
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}

    resp = requests.post(_OPENROUTER_BASE_URL, headers=headers, json=payload, timeout=60)
    resp.raise_for_status()
    data = resp.json()
    return data["choices"][0]["message"]["content"]


def _llm_prompt(prompt, json_mode=False):
    """Call LLM with Google Gemini (Free via AI Studio) as primary, falling back to OpenRouter."""
    gemini_key = os.getenv("GEMINI_API_KEY", "").strip()

    # ── 1. Priority 1: Google Gemini (100% Free, Native Hindi & JSON) ──
    if gemini_key:
        for model in _GEMINI_MODELS:
            for attempt in range(3):
                try:
                    print(f"[LLM] Using Google Gemini ({model})...")
                    raw = _call_gemini_direct(prompt, model=model, json_mode=json_mode)
                    return _normalize_content(raw, json_mode=json_mode)
                except Exception as exc:
                    safe_err = re.sub(r"key=[^&\s\"']+", "key=***", str(exc))
                    print(f"[LLM] Gemini {model} error (attempt {attempt + 1}/3): {safe_err}")
                    # Skip retries on clear 404 model errors
                    if "404 Client Error" in safe_err:
                        break
                    time.sleep(1.5 * (attempt + 1))

    # ── 2. Priority 2: OpenRouter ──
    openrouter_key = os.getenv("OPENROUTER_API_KEY", "").strip()
    if openrouter_key:
        models_to_try = [_OPENROUTER_PRIMARY_MODEL] + _OPENROUTER_FALLBACK_MODELS
        last_error = None
        for model in models_to_try:
            max_retries = 2
            for attempt in range(max_retries):
                try:
                    print(f"[OpenRouter] Using model: {model} (attempt {attempt + 1})")
                    raw = _call_openrouter(prompt, model, json_mode=json_mode)
                    return _normalize_content(raw, json_mode=json_mode)
                except Exception as exc:
                    last_error = exc
                    error_str = str(exc)
                    if "429" in error_str or "rate" in error_str.lower():
                        time.sleep(5 * (attempt + 1))
                        continue
                    print(f"[OpenRouter] {model} failed: {exc}. Trying next model...")
                    break
        raise RuntimeError(f"All LLM models failed. Last error: {last_error}")

    raise RuntimeError("Neither GEMINI_API_KEY nor OPENROUTER_API_KEY is configured.")


# Dummy placeholder phrases that signify a model gave a broken template
_DUMMY_SAMPLE_PATTERNS = [
    "sample title", "sample text", "sample video", "sample narration",
    "placeholder", "insert title here", "insert text here"
]


def _validate_script_payload(payload):
    """Strict anti-dummy guardrails to prevent 5-second reels and placeholder text."""
    if not isinstance(payload, dict):
        raise ValueError("Script payload is not a JSON object")

    title = str(payload.get("title", "")).strip()
    if not title:
        raise ValueError("Script payload missing required field: title")

    for bad in _DUMMY_SAMPLE_PATTERNS:
        if bad in title.lower():
            raise ValueError(f"Script payload rejected: title contains dummy placeholder '{title}'")

    scenes = payload.get("scenes", [])
    if not isinstance(scenes, list) or len(scenes) == 0:
        raise ValueError("Script payload missing list field: scenes")

    # Guardrail: Must have at least 3 scenes (prevent 1-scene 5-second videos)
    if len(scenes) < 3:
        raise ValueError(f"Script payload rejected: only {len(scenes)} scenes generated. Reels need at least 3-4 scenes for 20-30s duration.")

    total_words = 0
    has_hindi = False

    for idx, s in enumerate(scenes):
        if not isinstance(s, dict):
            raise ValueError(f"Scene {idx+1} is not a valid object")
        stext = str(s.get("text", "")).strip()
        if not stext:
            raise ValueError(f"Scene {idx+1} has empty text")

        for bad in _DUMMY_SAMPLE_PATTERNS:
            if bad in stext.lower():
                raise ValueError(f"Scene {idx+1} rejected: contains dummy placeholder '{stext}'")

        vkey = str(s.get("visual_keyword", "")).strip().lower()
        for bad in _DUMMY_SAMPLE_PATTERNS:
            if bad in vkey:
                raise ValueError(f"Scene {idx+1} rejected: visual_keyword contains placeholder '{vkey}'")

        words = stext.split()
        total_words += len(words)
        if any("\u0900" <= ch <= "\u097F" for ch in stext):
            has_hindi = True

    # Guardrail: Prevent tiny 5s stubs and runaway 150w essays while keeping proven 45-80w classic sweet spot
    if total_words < 30:
        raise ValueError(f"Script payload rejected: script has only {total_words} words. Minimum required is 30 words.")
    if total_words > 95:
        raise ValueError(f"Script payload rejected: script is too long ({total_words} words > 95 max). Condense to 45-68 total words.")

    # Guardrail: If Hindi language, verify Devanagari script is actually present
    if _get_content_language() in {"hindi", "hi", "hi-in"} and not has_hindi:
        raise ValueError("Script payload rejected: CONTENT_LANGUAGE is hindi but scenes contain no Devanagari characters.")

    return True


def _parse_script_payload(raw_text):
    clean_json = _extract_json_block(raw_text)
    payload = json.loads(clean_json)
    _validate_script_payload(payload)
    return payload


def _repair_script_json(raw_text, error_message):
    prompt = f"""
You must fix malformed JSON and return valid JSON only.

Rules:
- Preserve ALL schema fields including format_type, hook_framework, hud_badge, verdict_badge, cheat_sheet, quiz_options, split_compare, meter_data, chat_messages, and scenes[].id, scenes[].speaker, scenes[].text, scenes[].on_screen_text, scenes[].visual_keyword, scenes[].visual_mood.
- CRITICAL: Provide realistic, full Hindi (Devanagari) script narration for each scene. NEVER output placeholder or dummy words like "Sample", "Sample text", or "Sample Title".
- Each scene must have crisp, punchy spoken Hindi (9-13 words per scene, 4 scenes total, TOTAL 38-48 words across all 4 scenes).
- Do not add markdown fences.
- Escape quotes correctly.
- Ensure valid commas and brackets.

Previous parser error:
{error_message}

Malformed content:
{raw_text}
"""
    return _llm_prompt(prompt, json_mode=True)


def _normalize_scene_text(text):
    """Collapse line breaks/extra spaces so TTS reads each scene as one continuous thought."""
    return " ".join(str(text or "").replace("\n", " ").split())


def _postprocess_script_payload(payload):
    scenes = payload.get("scenes", [])
    for scene in scenes:
        if isinstance(scene, dict):
            scene["text"] = _normalize_scene_text(scene.get("text", ""))
            scene["visual_keyword"] = str(scene.get("visual_keyword", "")).strip()
            scene["visual_mood"] = str(scene.get("visual_mood", "neutral")).strip()
    return payload


# ── Hook framework rotation weighted by real account performance (Nov–Dec analytics) ──
_HOOK_FRAMEWORKS = [
    {
        "name": "eye_contact_tension",
        "instruction": "Focus on gaze and tension. Example pattern: 'Jab wo kisi aur se baat karte hue bhi bar-bar tumhari taraf dekhe, toh dimaag mein kya chal raha hota hai? Decoded.'",
        "weight": 3.5,  # Top repeatable winner (11k peak, 2.3k Nov 28, 524 Dec 11)
    },
    {
        "name": "micro_body_language",
        "instruction": "Decode a subtle, subconscious physical gesture. Example pattern: 'Jab koi ladki baat karte waqt bar bar eye contact break karke subtle smile kare, uska subconscious ye bol raha hota hai.'",
        "weight": 3.5,  # 10/10 top Nov winners were physical micro-cues or pull-back
    },
    {
        "name": "withdrawal_effect",
        "instruction": "Focus on emotional boundaries and pull-back. Example pattern: 'Jaise hi tum chase karna band karte ho, achanak uska interest kyu badh jata hai? Understand the psychology behind pull-back.'",
        "weight": 3.5,  # #1 Nov winner (4,283 views) + #4 (1,939) + #7 (1,706)
    },
    {
        "name": "the_curiosity_test",
        "instruction": "Frame an instant interactive test. Example pattern: 'Ye 5-second psychology test bata dega ki wo tumhe dost samajhti hai ya something more.' First frame must establish high stakes.",
        "weight": 2.5,
    },
    {
        "name": "kabhii_nahi",
        "instruction": "Open immediately naming the exact behavior from the topic + 'कभी नहीं' tension in Devanagari Hindi. NEVER start with a generic meta line without stating what happens.",
        "weight": 1.5,
    },
    {
        "name": "unspoken_female_rule",
        "instruction": "Name the exact behavior from the topic in the FIRST 4 words, then reveal the unspoken female rule behind it (NEVER open with vague filler like 'लड़कियों का एक unspoken rule होता है...').",
        "weight": 1.5,
    },
    {
        "name": "contrarian_truth",
        "instruction": "Shatter a common belief with psychological reality. Example pattern: 'Har ladka sochta hai ki 24 ghante available rehna care dikhata hai, lekin female psychology kehti hai ye attraction ko destroy karta hai.'",
        "weight": 1.5,
    },
    {
        "name": "situational_dilemma",
        "instruction": "Open with an ultra-relatable real-life situation. Example pattern: 'Jab wo ek din 2 minute mein reply kare aur agle din 10 ghante gayab... toh iska matlab samjho.' or 'Ever noticed her mood shift the second you stop texting first?'",
        "weight": 1.0,  # Dialed down — texting/DM topics averaged 341 vs 582 for eye/body language
    },
]


def _pick_hook_framework(analytics_data=None, feedback_summary=""):
    """Choose a diverse hook framework weighted by real account performance (views + like-rate)."""
    weights = [f.get("weight", 1.0) for f in _HOOK_FRAMEWORKS]
    chosen = random.choices(_HOOK_FRAMEWORKS, weights=weights, k=1)[0]
    print(f"[HookEngine] Selected weighted hook framework: '{chosen['name']}' (weight: {chosen.get('weight', 1.0)})")
    return chosen


def _pick_format_type(topic):
    """Use the proven classic full-bleed format that produced the account's 1k–11k hits."""
    chosen = "classic_clean"
    print(f"[FormatEngine] Selected max-view reel format: '{chosen}'")
    return chosen


def generate_script(topic, analytics_data=None, feedback_summary="", format_type=None):
    """Generates a punchy Hindi viral script tailored to the proven classic full-screen Reel format."""
    language = _get_content_language()
    language_rules = """
    Language rules:
    - Narration text MUST be in natural, conversational Hindi using STRICTLY Devanagari script (e.g. "लड़कियां" NOT "ladkiyan").
    - Keep pronunciation natural for Hindi TTS. Use conversational phrasing that flows smoothly when spoken.
    - `on_screen_text` on Scene 1 MUST be a bold 5-8 word Devanagari Hindi OR punchy Hinglish hook matching the spoken first line (just like your top 11k viral reels).
    - `title`: Catchy 3-6 word English or Hindi hook title cleanly stating the dilemma or micro-signal.
    """ if language in {"hindi", "hi", "hi-in"} else ""

    # Check if this is a continuation part and retrieve the previous script to ensure continuity
    previous_script_context = ""
    try:
        from pipeline.feedback_loop import get_previous_part_script
        prev_script = get_previous_part_script(topic)
        if prev_script:
            scenes_text = "\n".join(
                f"  Scene {s.get('id', idx)}: {s.get('text', '')}"
                for idx, s in enumerate(prev_script.get("scenes", []), 1)
            )
            previous_script_context = f"""
    ══ PREVIOUS PART SCRIPT (CONTAINS CONTEXT FROM PART 1 / PART 2) ══
    This reel is a direct continuation of the previous part.
    Here is the exact script narration from the PREVIOUS part:
    {scenes_text}
    ═════════════════════════════════════════════════════════════════
    CRITICAL INSTRUCTIONS FOR THIS SEQUEL SCRIPT:
    1. Your new script MUST continue the story, signs, logic, or advice directly from the previous part.
    2. DO NOT repeat the same tips, signs, or facts. The audience wants to learn the next steps.
    3. Ensure the transition between the parts feels continuous and logical.
    """
            print(f"[Series] Sequenced continuation detected! Injected previous script context.")
    except Exception as e:
        print(f"[Series] Warning check: could not fetch previous script context: {e}")

    # Build performance feedback block for the LLM
    instructions = ""
    if feedback_summary and feedback_summary.strip():
        instructions = f"""
    ══ REAL PERFORMANCE INSIGHTS ══
    {feedback_summary}
    ═══════════════════════════════
    Use this to craft a fresh, high-retention angle that outperforms previous reels.
    """

    hook_framework = _pick_hook_framework(analytics_data=analytics_data, feedback_summary=feedback_summary)
    chosen_format = format_type or _pick_format_type(topic)

    prompt = f"""
    You are an expert viral content creator specializing in human behavior, relationship dynamics, and attraction psychology for Instagram Reels.
    Target Audience: Young men (18-30) in India looking for genuine, street-smart psychological clarity.
    Tone: Confident, insightful, relatable, like an older brother sharing game-changing truths. Not academic, not robotic, not depressing.

    Topic: "{topic}"
    Hook Framework: {hook_framework['name']} - {hook_framework['instruction']}
    {instructions}
    {language_rules}
    {previous_script_context}

    ── CLASSIC HIGH-RETENTION BLUEPRINT (18–26 SECONDS TOTAL — NO OVERLAY CARDS) ──
    Visual style: Clean full-screen eye-contact / expressive portrait footage with bold single-word cyan subtitles and a top Hindi/Hinglish hook banner.
    Target Script Length: 45 to 68 spoken Hindi words TOTAL across EXACTLY 4 crisp scenes (MAX 80 words).

    Scene Breakdown:
    - Scene 1 (THE HOOK — 4-5s, 10-15 words):
      Start IMMEDIATELY naming the exact behavior from "{topic}" in the first 4 words.
      No vague meta-openers ("unspoken rule hota hai", "ye baat dhyan rakho").
      Set `on_screen_text` to a scroll-stopping 5-8 word Devanagari Hindi hook matching Scene 1 (e.g., "अगर वो बात करते वक्त नज़रें चुराए...").

    - Scene 2 (PSYCHOLOGICAL SHIFT — 5-6s, 12-17 words):
      Contrast what most guys assume vs what her behavior actually tests or signals.

    - Scene 3 (THE REAL REVEAL & MOVE — 5-7s, 13-18 words):
      Deliver the unexpected subconscious truth AND the exact high-value reaction.

    - Scene 4 (DEBATE COMMENT TRIGGER — 4-5s, 10-14 words):
      End cleanly with a direct 50/50 comment question or "Is dost ko bhejo" prompt (no forced trailing words).

    RULES:
    1. Narration text (`text`) MUST be in fluent, natural Devanagari Hindi. Use conversational, punchy sentence rhythm.
    2. NEVER use generic AI cliches ("dekho dosto", "aaj hum baat karenge", "psychology kehti hai").
    3. `title`: Catchy 3-6 word hook title inspired by winners like "Her Eyes: Test or True Feelings?", "Pull Back: Chase or Forget?", "Her Cold Signal Test".
    4. `visual_keyword`: Provide bright, clear CLOSE-UP / PORTRAIT situational B-roll search terms showing human eyes, faces, or body language (e.g. "woman eye contact close up cafe", "couple talking eye contact street", "thoughtful young man cafe portrait").
    5. Output STRICT JSON ONLY. Do NOT include markdown code fences or conversational text.

    JSON SCHEMA:
    {{
        "title": "Catchy Viral Title",
        "hook_framework": "{hook_framework['name']}",
        "format_type": "{chosen_format}",
        "scenes": [
            {{
                "id": 1,
                "text": "Scene 1 Hindi narration in Devanagari",
                "on_screen_text": "5-8 word Devanagari Hindi hook matching Scene 1",
                "visual_keyword": "close up eye contact portrait situational b-roll",
                "visual_mood": "confident",
                "emotional_beat": "curious"
            }},
            {{
                "id": 2,
                "text": "Scene 2 Hindi narration in Devanagari",
                "visual_keyword": "cinematic human portrait b-roll",
                "visual_mood": "dramatic",
                "emotional_beat": "tense"
            }},
            {{
                "id": 3,
                "text": "Scene 3 Hindi narration in Devanagari",
                "visual_keyword": "cinematic b-roll term",
                "visual_mood": "confident",
                "emotional_beat": "enlightened"
            }},
            {{
                "id": 4,
                "text": "Scene 4 Hindi narration in Devanagari with comment trigger",
                "visual_keyword": "cinematic b-roll term",
                "visual_mood": "warm",
                "emotional_beat": "empowered"
            }}
        ]
    }}
    """

    return _llm_prompt(prompt, json_mode=True)


def generate_script_payload(topic, analytics_data=None, feedback_summary="", max_repairs=2):
    """Generate script and return a validated JSON payload with auto-repair and retry loops."""
    if feedback_summary:
        print("[Feedback] Injecting performance history into script prompt.")

    chosen_format = _pick_format_type(topic)
    last_error = None
    for gen_attempt in range(2):
        try:
            raw = generate_script(
                topic,
                analytics_data=analytics_data,
                feedback_summary=feedback_summary,
                format_type=chosen_format,
            )
        except Exception as gen_err:
            print(f"[Script] Generation attempt {gen_attempt + 1} failed: {gen_err}")
            last_error = gen_err
            continue

        for attempt in range(max_repairs + 1):
            try:
                payload = _parse_script_payload(raw)
                payload = _postprocess_script_payload(payload)
                if "hook_framework" not in payload:
                    payload["hook_framework"] = _pick_hook_framework(
                        analytics_data=analytics_data,
                        feedback_summary=feedback_summary,
                    )["name"]
                if "format_type" not in payload or payload.get("format_type") not in {
                    "classic_clean", "chat_simulator", "countdown_quiz", "myth_vs_reality", "hud_decode", "meter_gauge"
                }:
                    payload["format_type"] = chosen_format

                return payload
            except Exception as exc:
                last_error = exc
                if attempt >= max_repairs:
                    print(f"[Script] Validation/repair attempt {attempt + 1} failed: {exc}")
                    break
                print(f"[Script] Script validation issue: {exc}. Attempting repair ({attempt + 1}/{max_repairs})...")
                raw = _repair_script_json(raw, str(exc))

    raise RuntimeError(f"Failed to generate a valid high-retention script: {last_error}")


# ── Strategic Topic Pillars for Rich, Diverse Content ─────────────────
# 6 High-Performance Pillars designed to avoid audience fatigue:

_PILLAR_BODY_LANGUAGE = [
    "micro-expressions when someone is hiding attraction",
    "eye contact dynamics — what looking away downward vs to the side means",
    "the subtle physical proximity test people do without realizing",
    "nervous fidgeting vs comfortable silence in conversation",
    "voice pitch changes when talking to someone she finds attractive",
    "the head tilt and exposed wrist gesture decoded",
    "genuine smile vs polite social smile — how to spot the difference instantly",
    "why people touch their hair or neck when feeling emotional tension",
    "subconscious pupil dilation and what eye focus reveals",
    "directional feet placement — where someone's subconscious interest lies",
    "mirroring body language naturally vs faking it",
    "what prolonged eye contact in a crowd actually indicates",
    "the difference between friendly laughter and attraction laughter",
    "crossing arms — defensive barrier or just feeling cold?",
    "micro-glances across the room when they think you aren't looking",
    "the sudden adjustment of clothes or hair when you enter the room",
    "how body language changes when someone feels intimidated vs interested",
    "touch barriers — accidental touches that aren't actually accidental",
    "why confident silence is more attractive than constant talking",
    "facial tension signs when someone wants to text you but resists",
]

_PILLAR_TEXTING_DIGITAL = [
    "why she views your stories in seconds but replies to texts after hours",
    "the psychology behind sudden dry one-word replies",
    "late-night texting vs daytime texting dynamics explained",
    "the double-text dilemma — when it works and when it destroys leverage",
    "what it means when someone sends voice notes instead of typing",
    "the sudden shift from paragraphs to short replies decoded",
    "social media soft-launching and what profile interactions reveal",
    "the 24-hour reply delay — strategic calculation or disinterest?",
    "why people keep someone on delivered while staying active online",
    "meme-sharing psychology — the modern talking stage currency",
    "how to reset the vibe when a text conversation starts dying",
    "the unsend button psychology — what impulsive unsending reveals",
    "why asking open-ended questions beats the boring interview format",
    "what sudden disappearance followed by a random meme means",
    "the psychology of left on read — how to handle it with high value",
    "typing indicator anxiety and modern digital attachment",
    "why over-texting kills attraction before the first meetup",
    "the difference between texting for attention vs texting for connection",
    "how to transition from digital chat to real-world plans effortlessly",
    "why people check your profile repeatedly when there is silent friction",
]

_PILLAR_MIXED_SIGNALS_TESTS = [
    "compliance tests vs genuine boundaries — how to tell the difference",
    "the hot-and-cold cycle — why people pull back right when it gets close",
    "priority vs emotional backup — 3 brutal indicators of where you stand",
    "why some people test your emotional stability when they like you",
    "mixed signals mean one thing: mixed interest decoded",
    "the talking stage trap — how to avoid staying stuck for months",
    "why bringing up other suitors is often a subtle qualification test",
    "situationships vs intentional dating — recognizing the signs early",
    "the difference between playing hard to get and genuinely not caring",
    "what happens when you refuse to react to emotional bait",
    "how to handle unexpected cancellations with supreme calm",
    "the sudden cold shoulder after a great conversation explained",
    "why validation seekers keep you hooked without ever progressing",
    "the difference between healthy independence and emotional unavailability",
    "when someone says they are 'not ready for a relationship right now'",
    "testing your boundaries — why setting clear limits increases respect",
    "how to respond when someone gives you mixed signals repeatedly",
    "the fear of vulnerability masked as emotional coolness",
    "why over-explaining yourself instantly fails subtle tests",
    "the moment you stop chasing — how mixed signal givers react",
]

_PILLAR_ATTRACTION_SCARCITY = [
    "the scarcity principle — why 24/7 availability destroys attraction",
    "why people value what they have to invest effort to earn",
    "the quiet confidence shift that changes how others treat you",
    "why desperate approval-seeking repels emotional connection",
    "the art of holding your ground without getting aggressive",
    "why chasing validation from outside makes you easy to manipulate",
    "the power of walking away when your value isn't respected",
    "why emotional self-control is the rarest modern superpower",
    "the danger of putting anyone on an imaginary pedestal",
    "how having a mission outside dating naturally builds attraction",
    "why agreeing with everything makes conversations utterly boring",
    "the difference between arrogance and unshakeable self-respect",
    "why mystery and personal boundaries create natural intrigue",
    "the psychological cost of constantly apologizing for existing",
    "how needy energy leaks through even the smoothest words",
    "why people respect those who are comfortable saying 'no'",
    "the attraction law: you attract what you accept, not what you want",
    "why losing yourself to please someone always leads to heartbreak",
    "the difference between being kind and being a people-pleaser",
    "why high-value people never compete for someone's basic attention",
]

_PILLAR_CONTRARIAN_TRUTHS = [
    "the 'nice guy' paradox — why harmlessness is not the same as goodness",
    "what people say they want vs what actually sparks chemistry",
    "why being too understanding often leads to being taken for granted",
    "the brutal truth about being 'too nice' in early talking stages",
    "why people fall for emotional predictability vs dynamic presence",
    "the myth that effort equals attraction — the law of emotional return",
    "why closure is a myth and self-respect is the real answer",
    "the paradox of choice in modern dating — why more options make people lonelier",
    "why trying to 'fix' someone is a disguised ego trap",
    "the difference between genuine chemistry and trauma bonding",
    "why people stay in toxic dynamics longer than healthy ones",
    "the illusion of the 'one that got away' explained psychologically",
    "why silence after disrespect speaks louder than angry arguments",
    "the psychology of why jealousy is a confession of insecurity",
    "why unconditional support before commitment gets you friendzoned",
    "the brutal reality of emotional rebound connections",
    "why self-respect is the ultimate filter for genuine people",
    "the psychology of regret: why people only miss you after you move on",
    "why being comfortable alone makes you magnetic to others",
    "the truth about why people ghost instead of having an honest conversation",
]

_PILLAR_CONVERSATION_TENSION = [
    "how to break out of the boring interview mode in conversations",
    "the power of playful teasing vs boring validation in banter",
    "how to handle awkward silences without rushing to fill them",
    "the secret to storytelling that holds anyone's full attention",
    "why reacting less makes your words carry ten times more weight",
    "how to create emotional peaks and valleys in everyday talks",
    "the difference between being funny and being a clown for approval",
    "how to disagree playfully without creating bitter conflict",
    "the art of the pause — why slowing down your speech commands respect",
    "how to ask questions that make people open up about their passions",
    "why listening to what is NOT said is the ultimate social skill",
    "how to give compliments that feel genuine rather than desperate",
    "the psychology of conversational rhythm — matching energy effectively",
    "how to steer conversations away from mundane small talk",
    "why holding back personal details creates intense curiosity",
    "how to exit a conversation at the peak to leave them wanting more",
    "the power of self-deprecating humor without destroying your status",
    "how to respond to backhanded compliments with effortless composure",
    "the difference between deep conversation and trauma dumping",
    "why charismatic people make others feel like the only person in the room",
]

_ALL_PILLARS = [
    ("Body Language & Micro-Signals", _PILLAR_BODY_LANGUAGE),
    ("Texting & Digital Psychology", _PILLAR_TEXTING_DIGITAL),
    ("Mixed Signals & Attraction Tests", _PILLAR_MIXED_SIGNALS_TESTS),
    ("Attraction Physics & Scarcity", _PILLAR_ATTRACTION_SCARCITY),
    ("Contrarian Truths & Human Nature", _PILLAR_CONTRARIAN_TRUTHS),
    ("Conversation & Emotional Tension", _PILLAR_CONVERSATION_TENSION),
]


def generate_topic_from_domain(domain, analytics_data=None, feedback_summary="", used_topics=None):
    """Generate the next reel topic dynamically across 6 pillars with semantic dedup
    against both used_topics and live recent Instagram titles."""
    from pipeline.feedback_loop import load_recent_titles, is_topic_or_title_similar

    used_topics_set = set(used_topics or set())
    recent_titles = load_recent_titles(limit=35)
    combined_avoid = list(dict.fromkeys(list(used_topics_set)[-35:] + recent_titles))

    avoid_block = ""
    if combined_avoid:
        recent_list = ", ".join(f'"{t}"' for t in combined_avoid[:45])
        avoid_block = f"""
CRITICAL DEDUPLICATION RULE:
Do NOT repeat, rephrase, or produce anything similar to these recently posted topics/titles:
{recent_list}
Specifically avoid overused repeats like "ex story", "eye gaze", or identical "Test or X?" clones from the list above.
"""

    _PILLAR_WEIGHTS = {
        "Body Language & Micro-Signals": 4.0,     # #1 repeatable winner (582 avg, 1.25% like rate; eye/feet/gaze/angle)
        "Attraction Physics & Scarcity": 3.5,     # Drove #1 (4,283), #4 (1,939), #7 (1,706) pull-back hits
        "Mixed Signals & Attraction Tests": 2.5,  # Cold-signal reversal hits (2,259 & 1,661)
        "Contrarian Truths & Human Nature": 1.5,  # Drives Myth vs Reality 50/50 debates
        "Conversation & Emotional Tension": 1.0,  # Keeps content fresh for returning viewers
        "Texting & Digital Psychology": 1.0,      # Dialed back from 3.5 (341 avg, 0.72% like rate; 0/5 >=200 Dec 8-14)
    }
    weights = [_PILLAR_WEIGHTS.get(p[0], 1.0) for p in _ALL_PILLARS]

    feedback_guidance = ""
    if feedback_summary and feedback_summary.strip():
        feedback_guidance = """
PROVEN ENGAGEMENT ANGLES TO EMULATE (10/10 top account hits used these — with fresh scenarios):
- Real-life physical micro-cues (eye contact breaks, feet direction, body angle, fidgeting, cold gaze, touch hesitation)
- Behavioral pull-back / scarcity reversal (stop chasing, calm silence, sudden distance triggering curiosity)
- Cold-signal reversal & high-stakes binary dilemma ("Polite vs Interested", "Pull Back: Chase or Forget?", "Respect vs Friendzone")
- Keep texting/DM/reply topics rare — focus on in-person human behavior and attraction physics.
- Strictly AVOID generic motivational speeches or abstract marriage lectures.
"""

    for attempt in range(4):
        pillar_name, seed_pool = random.choices(_ALL_PILLARS, weights=weights, k=1)[0]
        seed_angle = random.choice(seed_pool)
        print(f"[TopicEngine] Active Pillar: '{pillar_name}' | Seed: '{seed_angle}' (attempt {attempt + 1})")

        prompt = f"""
You are a viral Instagram Reels strategist who understands human psychology, attraction dynamics, and young male relationship dilemmas in India (age 18-30).

Domain: "{domain}"
Current Strategic Pillar: "{pillar_name}"
Seed Concept for inspiration: "{seed_angle}"
{feedback_guidance}
{avoid_block}

Task:
Formulate exactly ONE fresh, high-curiosity emotional dilemma, texting scenario, or behavioral reality for the next Instagram Reel that:
1. Addresses a universal, instantly relatable attraction, eye-contact, pull-back, or mixed-signal situation everyone in India recognizes immediately (avoid hyper-specific gimmicks like coffee bills or hallway brushes).
2. Creates immediate scroll-stopping curiosity ("Wait, why does that actually happen?").
3. Is street-smart, psychologically grounded, and 100% Instagram-safe.
4. Is genuinely DIFFERENT from every recent topic/title listed above.

Return ONLY a single plain-text statement or question, max 12 words, no quotes, no numbering.
"""
        content = _llm_prompt(prompt)
        lines = [l.strip() for l in content.splitlines() if l.strip()]
        if not lines:
            continue
        candidate = lines[0].strip(' "\'')
        if not is_topic_or_title_similar(candidate, combined_avoid):
            return candidate
        print(f"[TopicEngine] Topic '{candidate}' too similar to recent history — regenerating...")

    # Fresh fallback from top-performing pillars if LLM repeated itself
    fallback_pool = _PILLAR_BODY_LANGUAGE + _PILLAR_ATTRACTION_SCARCITY
    random.shuffle(fallback_pool)
    for cand in fallback_pool:
        if not is_topic_or_title_similar(cand, combined_avoid):
            return cand
    return seed_angle


