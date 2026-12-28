import json
import random
import re
from pipeline.script_gen import _llm_prompt, _strip_thinking_preamble


_BANNED_VERBATIM_HOOKS = {
    "her eyes: test or true feelings?",
    "लड़कियां कभी नहीं...",
    "friendzone test: [short consequence]",
}


def _is_stale_hook(hook_line, topic, title):
    clean = re.sub(r"\s+", " ", str(hook_line or "").strip().lower())
    if not clean or len(clean) < 10:
        return True
    stripped_no_emoji = re.sub(r"[^\w\s:?!.\u0900-\u097f]", "", clean).strip()
    if stripped_no_emoji in _BANNED_VERBATIM_HOOKS:
        return True
    if stripped_no_emoji.startswith("लड़कियां कभी नहीं") and len(stripped_no_emoji) <= 24:
        return True
    if "her eyes: test or true feelings" in stripped_no_emoji and not any(
        w in (topic + " " + title).lower() for w in ("eye", "gaze", "aankh", "nazar")
    ):
        return True
    return False


def _generate_ai_caption(topic, script_data):
    """Use LLM to generate a short, engaging, topic-specific caption with share + debate CTAs.

    Uses structured JSON generation first to strictly prevent chain-of-thought or meta-instruction leaks
    and guards against verbatim recycled openers.
    """
    title = script_data.get("title", topic)
    hook_framework = script_data.get("hook_framework", "")
    format_type = script_data.get("format_type", "hud_decode")
    scene_texts = " | ".join(
        s.get("text", "")[:60] for s in script_data.get("scenes", [])
    )

    format_guidance = {
        "classic_clean": "This reel is a clean full-screen psychology decode focused on body language, eye contact, or attraction dynamics. Hook MUST deliver sharp curiosity directly tied to this topic.",
        "chat_simulator": "This reel shows a real WhatsApp/IG chat breakdown. Hook should mention texting/reply psychology directly tied to this topic.",
        "countdown_quiz": "This reel is an interactive 3-second A vs B psychology test. Engagement trigger MUST challenge viewers to comment their guess (A or B)!",
        "myth_vs_reality": "This reel contrasts what guys assume vs the brutal psychological truth. Engagement trigger MUST invite debate on which side is right.",
        "hud_decode": "This reel decodes a subtle subconscious behavioral signal. Hook MUST state this specific signal cleanly.",
        "meter_gauge": "This reel tracks an animated attraction/interest drop or rise score. Hook MUST mention the exact attraction shift/mistake.",
    }.get(format_type, "")

    json_prompt = f"""
You are an Instagram caption specialist for viral relationship & psychology Reels in India.
Write a SHORT, magnetic, high-share, high-comment caption SPECIFICALLY for THIS reel.

Reel title: "{title}"
Reel topic: "{topic}"
Visual format: "{format_type}" — {format_guidance}
Hook framework: "{hook_framework or 'not specified'}"
Script preview: {scene_texts}

CRITICAL RULES:
- `hook_line` MUST be 100% original and directly about "{title}" / "{topic}". NEVER reuse generic lines like "Her Eyes: Test or True Feelings?" or "लड़कियां कभी नहीं...".
- Never truncate mid-word with "...". Write a complete, punchy curiosity hook under 85 characters.
- `core_insight`: 1-2 conversational Hinglish sentences expanding the psychological twist from the script.
- `engagement_trigger`: A 1-second debate/vote trigger ending with 👇 (e.g. "Tumhara verdict kya hai: A ya B? Comment karo 👇" or "Sach ya overthinking? Apna experience batao 👇").
- `save_cta`: A high-share/save prompt targeting DMs & bookmarks (e.g. "Us ek dost ko send karo jo abhi bhi confuse hai 📩 | Save kar lo 📌").

Return a STRICT JSON object with EXACTLY these 5 fields (no markdown fences, pure JSON):
{{
  "hook_line": "Unique topic-specific hook under 85 chars with 1 emoji",
  "core_insight": "1-2 punchy Hinglish sentences tied directly to this reel",
  "engagement_trigger": "Sharp comment/debate question ending with 👇",
  "save_cta": "Share-to-friend + save CTA ending with 📩 or 📌",
  "handle_cta": "Follow @itsun.known6969 for daily psychology decoded 🔑"
}}
"""
    _META_REGEX = re.compile(
        r'^(user safety|here\'?s|we need|let\'?s|draft|output|line \d|note:|rule|\d+\.\s*\*\*|narrative tension|sample story)',
        re.IGNORECASE
    )

    def _clean_field(text):
        clean = re.sub(r'^\d+\.\s*(\*\*[^*]+\*\*:?)?\s*', '', str(text or '')).strip()
        if _META_REGEX.search(clean):
            return ""
        return clean

    # 1. Attempt JSON-structured caption generation (immune to preamble leakage)
    try:
        raw_json = _llm_prompt(json_prompt, json_mode=True).strip()
        data = json.loads(raw_json)
        hook_line = _clean_field(data.get("hook_line", ""))
        core_insight = _clean_field(data.get("core_insight", ""))
        engagement = _clean_field(data.get("engagement_trigger", ""))
        save_cta = _clean_field(data.get("save_cta", ""))
        handle_cta = _clean_field(data.get("handle_cta", "Follow @itsun.known6969 for daily psychology decoded 🔑"))

        if _is_stale_hook(hook_line, topic, title):
            hook_line = random.choice([
                f"{title} — Most Guys Read This Wrong 👀",
                f"{title}: Subtle Sign Ya Sirf Coincidence? 🎯",
                f"Nobody Notices This: {title} 🧠",
                f"{title} — Real Interest Ya Just Polite? 🤔",
            ])

        if hook_line and core_insight and engagement:
            if len(hook_line) > 90:
                hook_line = hook_line[:87].rsplit(" ", 1)[0] + "..."
            parts = [hook_line, core_insight, engagement]
            if save_cta:
                parts.append(save_cta)
            if handle_cta:
                parts.append(handle_cta)
            return "\n\n".join(parts)
    except Exception as exc:
        print(f"[SEO] JSON caption generation fallback: {exc}")

    # 2. Guarded plain text fallback with rigorous multi-line filtering
    plain_prompt = f"""
Write a 5-line viral Instagram Reel caption in fluent Hinglish for:
Title: "{title}"
Topic: "{topic}"
Line 1: Hook under 80 chars
Line 2: Psychological insight
Line 3: Sharp debate question ending with 👇 (e.g. "Overthinking hai ya real signal? Apna experience batao 👇")
Line 4: Save CTA 📌
Line 5: Follow @itsun.known6969 for daily relationship psychology secrets 🔑
Return ONLY the 5 lines. No headings, no numbers, no meta explanations.
"""
    raw = _strip_thinking_preamble(_llm_prompt(plain_prompt).strip())
    raw_lines = [l.strip() for l in raw.splitlines() if l.strip()]
    filtered_lines = []
    for line in raw_lines:
        clean = _clean_field(line)
        if clean:
            filtered_lines.append(clean)

    if filtered_lines:
        if len(filtered_lines[0]) > 90:
            filtered_lines[0] = filtered_lines[0][:87] + "..."
        return "\n\n".join(filtered_lines)

    return f"🔥 {title}\n\nSach hai ya alag soch hai? Apni ray comments mein share karo 👇\nIs insight ko save zaroor kar lena 📌\nFollow @itsun.known6969 for daily relationship psychology secrets 🔑"


def _generate_ai_hashtags(topic, script_data):
    """Use LLM to generate a mix of niche, medium, and broad hashtags specific to the topic."""
    prompt = f"""
Generate Instagram hashtags for a Reel about: "{topic}"
The content is in Hindi/Hinglish targeting young Indian men (18-30) interested in psychology, attraction, and relationships.

Rules:
- Return EXACTLY 14 targeted hashtags — no more, no less (matching top-performing reels in this niche).
- Mix: 5 niche hashtags (10k-100k posts), 5 medium (100k-1M posts), 4 broad psychology/dating tags (1M-5M posts)
- Include 3 Hindi hashtags (e.g., #लड़कियां, #आकर्षण, #मनोविज्ञान, #रिश्ते)
- ALL hashtags must be directly relevant to this specific topic — no generic lifestyle tags
- DO NOT use: #Viral, #ExplorePage, #ForYou, #Trending, #FYP — useless for small accounts
- DO NOT use: #Reels, #Instagram, #Love — too broad
- DO NOT use: #MensJournal, #MensHealth — these are magazine brands, completely irrelevant
- DO NOT use slang or offensive tags like #लड़कीपटाओ — Instagram may suppress reach for these
- DO NOT use celebrity or brand hashtags unrelated to the content
- Each hashtag must start with #
- Format: space-separated on a single line

Good examples of quality hashtags for this niche:
#GirlPsychology #AttractionPsychology #BodyLanguageTips #DatingAdviceIndia #MaleSelfImprovement
#RelationshipDecoding #HumanBehavior #ConfidenceTips #IndianDatingAdvice
#लड़कियां #आकर्षण #मनोविज्ञान

Return ONLY the hashtags, nothing else.
"""
    raw = _strip_thinking_preamble(_llm_prompt(prompt).strip())
    # Parse hashtags from the response
    hashtags = [tag.strip() for tag in raw.replace("\n", " ").split() if tag.strip().startswith("#")]
    
    # Block known irrelevant or spammy hashtags regardless of LLM output
    _BLOCKED_HASHTAGS = {
        "#mensjounal", "#mensjournal", "#mensheath", "#menshealth",
        "#लड़कीपटाओ", "#ladkipatao", "#viral", "#explorepage",
        "#foryou", "#fyp", "#trending", "#reels", "#instagram",
        "#love", "#instagood", "#photooftheday", "#fashion",
    }
    hashtags = [tag for tag in hashtags if tag.lower() not in _BLOCKED_HASHTAGS]

    # Ensure we have a reasonable number
    if len(hashtags) < 6:
        hashtags = [
            "#GirlPsychology", "#AttractionPsychology", "#BodyLanguageTips",
            "#DatingAdviceIndia", "#IndianDatingAdvice", "#RelationshipDecoding",
            "#HumanBehavior", "#ConfidenceTips", "#DatingTipsForMen",
            "#MaleSelfImprovement", "#PsychologyFacts",
            "#लड़कियां", "#आकर्षण", "#मनोविज्ञान",
        ]

    return hashtags[:14]  # Restore 14 targeted hashtags matching top-performing reels


def _generate_first_comment(topic, script_data):
    """Generate a debate-triggering first comment to seed engagement immediately after posting.

    Switched from 1/2 numbered voting to CONTROVERSY-style comments.
    Analytics show 0 organic comments — numbered voting gets single-character responses
    which Instagram weights as low-quality engagement.
    Controversy prompts get PARAGRAPH responses = high-quality engagement signals.
    """
    title = script_data.get("title", topic)
    prompt = f"""
You are writing the FIRST comment that the account owner will post on their own reel immediately after uploading.
This comment must spark a DEBATE — not just a yes/no vote. It must make people DEFEND their opinion in the replies.

Reel title: "{title}"
Reel topic: "{topic}"

Rules:
- Write a SHORT, polarizing statement or question that splits the audience 50/50 (max 15 words)
- It should provoke strong reactions from BOTH sides — some will agree angrily, some will disagree angrily
- PROVEN PATTERNS for this niche:
  * Friendzone topics: "Friendzone exist hi nahi karta — ladke khud apne aap ko friendzone karte hain" → debate starter
  * Mirror topics: "Agar wo copy nahi karti toh bhai tu friend zone mein hai, seedha baat" → controversy
  * General: Bold claim that half the audience agrees with and half strongly disagrees with
- Must be in Hinglish (mix of Hindi + English) — Gen-Z Indian style
- End with "sach ya jhooth? 👇" or "agree? 👇" or "galat hu toh batao 👇" to invite replies
- Do NOT use numbered voting format (1=haan, 2=nahi) — that gets low-quality single-character comments
- We want PARAGRAPHS from people arguing — that's what the algorithm reads as high engagement

Return ONLY the comment text, nothing else.
"""
    try:
        result = _strip_thinking_preamble(_llm_prompt(prompt).strip())
        raw_lines = [l.strip() for l in result.splitlines() if l.strip()]
        _META_REGEX = re.compile(
            r'^(user safety|here\'?s|we need|let\'?s|draft|output|line \d|note:|rule|\d+\.\s*\*\*|narrative tension)',
            re.IGNORECASE
        )
        filtered_lines = []
        for line in raw_lines:
            clean = re.sub(r'^\d+\.\s*(\*\*[^*]+\*\*:?)?\s*', '', line).strip()
            if not _META_REGEX.search(clean):
                filtered_lines.append(clean)
        result = " ".join(filtered_lines).strip()
        # Validate: must be non-empty and contain real words (not just emoji/punctuation)
        real_words = re.sub(r'[^\w\s]', '', result, flags=re.UNICODE).strip()
        if not result or len(real_words) < 10:
            raise ValueError(f"LLM returned too-short comment: '{result}'")
        # Truncate to Instagram-safe length (hard limit ~2200 chars, keep well under)
        if len(result) > 500:
            result = result[:500].rsplit(" ", 1)[0]
        return result
    except Exception:
        fallbacks = [
            "Friendzone exist hi nahi karta — ye sirf ek excuse hai. Sach ya jhooth? 👇",
            "Agar wo tumhe copy karti hai toh 100% interested hai. Disagree karo toh reason batao 👇",
            "Ye baat koi nahi bolta but ye sach hai — agree karte ho? 👇",
            "Mixed signals matlab wo confused hai ya tum? Apna jawab do 👇",
        ]
        return random.choice(fallbacks)



def _generate_series_title(topic, script_data):
    """Generate a series-continuation title (e.g. Part 2, Part 3) for viral planning.
    
    Extracts the current Part number if present (defaults to Part 1) and generates
    the next sequential part title (e.g., Part 3 after Part 2) to continue high-performing topics.
    """
    import re
    title = script_data.get("title", topic)
    
    # Detect if we are already in a series and get the current part number
    current_part = 1
    match = re.search(r'part\s*(\d+)', (topic + " " + title).lower())
    if match:
        try:
            current_part = int(match.group(1))
        except ValueError:
            pass

    # Cap auto-series strictly at Part 2 (cold viewers scroll past Part 3+ titles)
    if current_part >= 2:
        return ""
            
    next_part = current_part + 1
    prefix = f"Part {next_part}"
    
    prompt = f"""
Given this viral reel title: "{title}" (topic: {topic}), which is Part {current_part} of a series,
generate a single short '{prefix}' title that:
- Continues the story/revelation naturally
- Uses the same emotional hook style
- Starts with '{prefix}:' prefix
- Is max 8 words
- Stays in the same niche (relationship psychology, attraction, body language)

Example: If Part 1 was 'Friendzone Test: Spot It Or Stay Stuck?'
Part 2 could be: 'Part 2: Escape The Friendzone Using This'
If Part 2 was 'Part 2: Escape The Friendzone Using This'
Part 3 could be: 'Part 3: The Secret Phrase That Reverses It'

Return ONLY the {prefix} title, nothing else.
"""
    try:
        result = _strip_thinking_preamble(_llm_prompt(prompt).strip())
        # Ensure it starts with the correct prefix
        if not result.lower().startswith(prefix.lower()):
            result = f"{prefix}: {result}"
        return result[:60]  # cap length
    except Exception:
        return f"{prefix}: {title[:40]}"


def _generate_story_poll(topic, script_data):
    """Generate a story poll question to drive traffic from Stories back to the reel.
    
    After posting a reel, posting a Story with a poll that links back to the reel
    is one of the most effective ways to amplify reach. The poll forces engagement
    and Instagram shows it to more people.
    """
    title = script_data.get("title", topic)
    try:
        prompt = f"""
Create a simple 2-option Instagram Story poll question for this reel: "{title}" (topic: {topic})

Rules:
- Question: max 20 words, in Hinglish, provocative
- Option 1: short (max 3 words), the 'yes/agree' answer
- Option 2: short (max 3 words), the 'no/disagree' answer  
- Make the poll force a strong opinion — no neutral answers

Return in this exact format:
QUESTION: [question text]
OPTION_1: [yes option]
OPTION_2: [no option]
"""
        raw = _strip_thinking_preamble(_llm_prompt(prompt).strip())
        lines = {}
        for line in raw.split("\n"):
            if ":" in line:
                key, val = line.split(":", 1)
                lines[key.strip().upper()] = val.strip()
        return {
            "question": lines.get("QUESTION", f"Ye {topic} relatable hai?"),
            "option_1": lines.get("OPTION_1", "Haan 🔥"),
            "option_2": lines.get("OPTION_2", "Nahi 🤔"),
        }
    except Exception:
        return {
            "question": f"Ye {topic[:30]} relatable hai tumhare liye?",
            "option_1": "Haan 🔥",
            "option_2": "Nahi 🤔",
        }


def generate_seo_metadata(topic, script_data):
    """Generates engagement-optimized SEO metadata with AI-written captions and smart hashtags."""
    title = script_data.get('title', f"{topic}")

    # AI-generated contextual caption
    try:
        caption_body = _generate_ai_caption(topic, script_data)
    except Exception as e:
        print(f"AI caption generation failed, using fallback: {e}")
        caption_body = f"🔥 {topic}\n\nSach hai ya alag soch hai? Apni ray comments mein share karo 👇\nIs insight ko save zaroor kar lena 📌\nFollow @itsun.known6969 for daily psychology secrets 🔑"

    # AI-generated topic-specific hashtags
    try:
        hashtags = _generate_ai_hashtags(topic, script_data)
    except Exception as e:
        print(f"AI hashtag generation failed, using fallback: {e}")
        hashtags = [
            "#GirlPsychology", "#AttractionPsychology", "#BodyLanguageTips",
            "#DatingAdviceIndia", "#IndianDatingAdvice", "#RelationshipDecoding",
            "#HumanBehavior", "#ConfidenceTips", "#DatingTipsForMen",
            "#MaleSelfImprovement", "#PsychologyFacts",
            "#लड़कियां", "#आकर्षण", "#मनोविज्ञान",
        ]

    # Generate first-comment seed for immediate social proof after posting
    try:
        first_comment = _generate_first_comment(topic, script_data)
        print(f"[SEO] First comment seeded: {first_comment[:60]}...")
    except Exception as e:
        print(f"[SEO] First comment generation failed: {e}")
        first_comment = random.choice([
            "Body language kabhi jhooth nahi bolti — agree ya disagree? 👇",
            "Overthinking hai ya real psychology signal? Apna experience batao 👇",
            "Chase band karne se interest badhta hai ya khatam hota hai? Sach batao 👇",
        ])

    # Generate Part 2 title for strong-performing series continuation tracking (Part 3+ disabled)
    try:
        series_next_title = _generate_series_title(topic, script_data)
        if series_next_title:
            print(f"[SEO] Series Part 2 candidate queued: {series_next_title}")
    except Exception as e:
        print(f"[SEO] Series title generation failed: {e}")
        series_next_title = ""

    # Generate Story poll for cross-promotion
    try:
        story_poll = _generate_story_poll(topic, script_data)
        print(f"[SEO] Story poll: {story_poll.get('question', '')}")
    except Exception as e:
        print(f"[SEO] Story poll generation failed: {e}")
        story_poll = {"question": f"Ye {topic[:30]} relatable hai?", "option_1": "Haan 🔥", "option_2": "Nahi 🤔"}

    # Build the full description: caption + enough line breaks to push hashtags below the fold
    # Using 5 dots ensures hashtags stay hidden behind the "more" button
    description = f"{caption_body}\n.\n.\n.\n.\n.\n{' '.join(hashtags)}"

    tags = [topic, "Psychology", "Attraction", "Body Language", "Reels", "India"]
    
    return {
        "title": title,
        "format_type": script_data.get("format_type", "classic_clean"),
        "description": description,
        "tags": tags,
        "hashtags": hashtags,
        "first_comment": first_comment,         # Post as account's first comment after upload
        "series_next_title": series_next_title,  # Suggested Part 2 title for series continuation
        "story_poll": story_poll,                # Post as Story poll to drive reel traffic
    }

def save_metadata(metadata, output_path):
    with open(output_path, 'w', encoding='utf-8') as f:
        json.dump(metadata, f, indent=4, ensure_ascii=False)
