from moviepy.editor import VideoFileClip, AudioFileClip, ImageClip, CompositeVideoClip, concatenate_videoclips, CompositeAudioClip
import moviepy.video.fx.all as vfx
from PIL import Image, ImageDraw, ImageFont, features as _pil_features
import numpy as np
import os
import random
import urllib.request

# Pillow 10+ removed Image.ANTIALIAS; MoviePy 1.0.3 resize() still references it.
if not hasattr(Image, "ANTIALIAS"):
    Image.ANTIALIAS = Image.LANCZOS


def _contains_devanagari(text):
    for ch in str(text or ""):
        if "\u0900" <= ch <= "\u097F":
            return True
    return False


def _render_signature(font, text):
    canvas = Image.new("L", (700, 140), 0)
    draw = ImageDraw.Draw(canvas)
    draw.text((6, 6), text, font=font, fill=255)
    return canvas.tobytes()


def _font_supports_devanagari(font):
    """Heuristic: rendered Hindi should not look identical to tofu box fallback."""
    try:
        sample = "कहानी रात डरावना"
        tofu = "□□□□□□□□□□□□"
        return _render_signature(font, sample) != _render_signature(font, tofu)
    except Exception:
        return False


def _maybe_download_poppins_bold(target_path):
    if os.path.exists(target_path):
        return target_path

    if os.getenv("AUTO_DOWNLOAD_HINDI_FONT", "true").strip().lower() not in {"1", "true", "yes", "on"}:
        return None

    os.makedirs(os.path.dirname(target_path), exist_ok=True)
    url = "https://github.com/google/fonts/raw/main/ofl/poppins/Poppins-Bold.ttf"
    try:
        print(f"Downloading Poppins font to {target_path}...")
        urllib.request.urlretrieve(url, target_path)
        print("Poppins font downloaded.")
        return target_path
    except Exception as e:
        print(f"Failed to download Poppins font: {e}")
        return None


def _load_caption_font(font_size):
    """Load a bold Hindi-capable caption font across runners."""
    env_font = (os.getenv("SUBTITLE_FONT_PATH") or "").strip()
    bundled_poppins = os.path.join("assets", "fonts", "Poppins-Bold.ttf")
    _maybe_download_poppins_bold(bundled_poppins)
    
    # Kept for fallback / backward compatibility
    bundled_noto = os.path.join("assets", "fonts", "NotoSansDevanagari-Bold.ttf")

    font_candidates = [
        env_font,
        bundled_poppins,
        bundled_noto,
        "C:/Windows/Fonts/KohinoorDevanagari-Bold.ttf",
        "C:/Windows/Fonts/KohinoorDevanagari-Regular.ttf",
        "C:/Windows/Fonts/NirmalaB.ttf",
        "C:/Windows/Fonts/Nirmala.ttf",
        "C:/Windows/Fonts/mangal.ttf",
        "/usr/share/fonts/truetype/noto/NotoSansDevanagari-Bold.ttf",
        "/usr/share/fonts/truetype/noto/NotoSansDevanagari-Regular.ttf",
        "/Library/Fonts/NotoSansDevanagari-Bold.ttf",
        "/Library/Fonts/Mangal.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
        "C:/Windows/Fonts/segoeuib.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/Library/Fonts/Arial Bold.ttf",
        "Poppins-Bold.ttf",
        "NotoSansDevanagari-Bold.ttf",
        "Nirmala.ttf",
        "mangal.ttf",
        "arialbd.ttf",
        "DejaVuSans-Bold.ttf",
    ]

    for font_path in font_candidates:
        if not font_path:
            continue
        try:
            loaded = ImageFont.truetype(font_path, font_size)
            if _font_supports_devanagari(loaded):
                return loaded
        except Exception:
            continue

    return ImageFont.load_default()


# ── Karaoke-Style Subtitle Rendering ────────────────────────────────

def _rgba_to_cropped_clip(img_or_arr, duration):
    """Crop an RGBA PIL Image or ndarray to its non-transparent bounding box.

    Cropping away transparent padding keeps pixel output 100% identical while
    reducing MoviePy CompositeVideoClip alpha-blending work by 5-30x.
    """
    pil_img = Image.fromarray(img_or_arr) if not isinstance(img_or_arr, Image.Image) else img_or_arr
    if pil_img.mode != "RGBA":
        pil_img = pil_img.convert("RGBA")
    bbox = pil_img.getbbox()
    if not bbox:
        # Empty transparent overlay — return tiny 2x2 transparent clip at (0,0)
        return ImageClip(np.zeros((2, 2, 4), dtype=np.uint8)).set_duration(duration).set_position((0, 0))
    cropped = pil_img.crop(bbox)
    return ImageClip(np.array(cropped)).set_duration(duration).set_position((bbox[0], bbox[1]))


def _draw_rounded_rect(draw, xy, radius, fill):
    """Draw a rounded rectangle as a subtitle background pill."""
    x1, y1, x2, y2 = xy
    r = min(radius, (x2 - x1) // 2, (y2 - y1) // 2)
    draw.rectangle([x1 + r, y1, x2 - r, y2], fill=fill)
    draw.rectangle([x1, y1 + r, x2, y2 - r], fill=fill)
    draw.pieslice([x1, y1, x1 + 2 * r, y1 + 2 * r], 180, 270, fill=fill)
    draw.pieslice([x2 - 2 * r, y1, x2, y1 + 2 * r], 270, 360, fill=fill)
    draw.pieslice([x1, y2 - 2 * r, x1 + 2 * r, y2], 90, 180, fill=fill)
    draw.pieslice([x2 - 2 * r, y2 - 2 * r, x2, y2], 0, 90, fill=fill)


import re

def _strip_unsupported_chars(text):
    """Strip anything that isn't Devanagari, Basic Latin, or standard punctuation to prevent tofu boxes."""
    # This aggressive whitelist removes ALL emojis, complex symbols, and unsupported foreign alphabets.
    return re.sub(r'[^\n\r\u0020-\u007E\u0900-\u097F\u2000-\u20CF]', '', str(text))

def _shape_devanagari_if_needed(text):
    """When Pillow lacks libraqm/HarfBuzz shaping, visually reorder Devanagari short-i (U+093F)
    before its consonant cluster so it attaches on the left instead of jumping after the word."""
    try:
        if _pil_features.check("raqm"):
            return text
    except Exception:
        pass
    # Match optional nukta/halant consonant cluster followed by \u093f
    return re.sub(
        r"((?:[\u0915-\u0939\u0958-\u095F][\u093C]?\u094D)*[\u0915-\u0939\u0958-\u095F][\u093C]?)\u093F",
        "\u093F\\1",
        text,
    )


def create_text_image(text, size=(1080, 1920), font_size=100, highlight_word_index=-1):
    """Create premium karaoke-style subtitles with highlighted active word.
    
    - White text by default, active word highlighted in bright accent color
    - Semi-transparent dark pill background for readability
    - Bold stroke for contrast against any footage
    """
    text = _shape_devanagari_if_needed(_strip_unsupported_chars(text))
    img = Image.new('RGBA', size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    font = _load_caption_font(font_size)
    highlight_font = _load_caption_font(int(font_size * 1.10))  # Crisp pop for active word

    if _contains_devanagari(text) and not _font_supports_devanagari(font):
        print(
            "Warning: Hindi subtitle font missing. Set SUBTITLE_FONT_PATH or keep AUTO_DOWNLOAD_HINDI_FONT=true."
        )
    
    clean_text = " ".join(str(text or "").replace("\n", " ").split())
    words = clean_text.split()
    if not words:
        return np.array(img)

    # Colors — premium white + proven viral cyan accent scheme
    # Cyan (0,220,255) matches the green/teal aesthetic of the 1.4K-view matrix reel.
    # Warm cyan is more eye-catching on dark/warm backgrounds than pure neon green.
    normal_color = (255, 255, 255)          # Clean white for non-active words
    highlight_color = (0, 220, 255)         # Cyan-teal for active word (proven viral palette)
    stroke_color = (0, 0, 0)
    stroke_width = 8  # Thicker stroke to make text stand out without a background box

    # Word wrapping
    lines = []
    current_line_words = []
    current_line_word_indices = []
    word_idx = 0

    for word in words:
        current_line_words.append(word)
        current_line_word_indices.append(word_idx)
        w = draw.textlength(" ".join(current_line_words), font=font)
        if w > size[0] - 160:
            current_line_words.pop()
            current_line_word_indices.pop()
            if current_line_words:
                lines.append((list(current_line_words), list(current_line_word_indices)))
            current_line_words = [word]
            current_line_word_indices = [word_idx]
        word_idx += 1

    if current_line_words:
        lines.append((list(current_line_words), list(current_line_word_indices)))

    if not lines:
        return np.array(img)

    line_spacing = int(font_size * 0.3)
    total_h = len(lines) * int(font_size * 1.2) + (max(0, len(lines) - 1) * line_spacing)
    # Position subtitles at 68% height — clears Instagram UI elements (username, audio tag, caption box)
    base_y = int(size[1] * 0.68) - (total_h // 2)

    # Removed the semi-transparent black pill completely to make text pop organically
    # (The thicker stroke handles readability without looking like an automated template)
    
    current_y = base_y
    for line_words, line_word_indices in lines:
        # Compute exact total rendered line width accounting for highlighted word font scale
        word_advances = []
        for idx_pos, (w_txt, w_idx) in enumerate(zip(line_words, line_word_indices)):
            f_used = highlight_font if (w_idx == highlight_word_index) else font
            suffix = " " if idx_pos < len(line_words) - 1 else ""
            word_advances.append(draw.textlength(w_txt + suffix, font=f_used))
        full_w = sum(word_advances)
        x_start = (size[0] - full_w) / 2

        # Draw word by word for karaoke effect
        x_cursor = x_start
        for idx_pos, (word, w_idx) in enumerate(zip(line_words, line_word_indices)):
            is_active = (w_idx == highlight_word_index)
            use_font = highlight_font if is_active else font
            color = highlight_color if is_active else normal_color
            y_offset = -4 if is_active else 0  # Slight lift for active word

            # Draw stroke
            for adj_x in range(-stroke_width, stroke_width + 1, 2):
                for adj_y in range(-stroke_width, stroke_width + 1, 2):
                    draw.text((x_cursor + adj_x, current_y + adj_y + y_offset), word, font=use_font, fill=stroke_color)

            # Draw main text
            draw.text((x_cursor + 0, current_y + y_offset), word, font=use_font, fill=color)
            x_cursor += word_advances[idx_pos]

        current_y += int(font_size * 1.2) + line_spacing

    return np.array(img)


def create_text_image_simple(text, size=(1080, 1920), font_size=100):
    """Simplified subtitle image for fallback — white text with stroke and pill background."""
    return create_text_image(text, size=size, font_size=font_size, highlight_word_index=-1)


def _load_and_fit_clip(visual_path, duration, target_w=1080, target_h=1920):
    """Load a video or image clip, duration-lock it, and center-crop to target dimensions."""
    if visual_path.endswith(('.mp4', '.mov')):
        clip = VideoFileClip(visual_path).set_duration(duration)
        if clip.duration < duration:
            clip = clip.fx(vfx.loop, duration=duration)
    else:
        clip = ImageClip(visual_path).set_duration(duration)

    w, h = clip.size
    target_ratio = target_w / target_h
    current_ratio = w / h

    if current_ratio > target_ratio:
        clip = clip.resize(height=target_h)
        w_new = clip.size[0]
        clip = clip.crop(x1=(w_new - target_w) / 2, y1=0, x2=(w_new + target_w) / 2, y2=target_h)
    else:
        clip = clip.resize(width=target_w)
        h_new = clip.size[1]
        clip = clip.crop(x1=0, y1=(h_new - target_h) / 2, x2=target_w, y2=(h_new + target_h) / 2)

    return clip


def _prepare_visual_clip(visual_path, duration, scene_index=0, freeze_bw=False):
    """Load, fit, duration-lock, and apply snappy hook punch / B&W freeze / Ken Burns zoom."""
    clip = _load_and_fit_clip(visual_path, duration, 1080, 1920)
    freeze_dur = min(0.28, duration * 0.14) if freeze_bw else 0.0
    _frozen_cache = {}

    def _dynamic_motion_frame(gf, t):
        """Apply snappy hook zoom-out punch on Scene 0, optional B&W freeze, and Ken Burns zoom."""
        is_frozen = freeze_bw and (t < freeze_dur)
        if is_frozen:
            if "frame" not in _frozen_cache:
                raw = gf(0.0)
                lum = (
                    raw[..., 0].astype(np.float32) * 0.299
                    + raw[..., 1].astype(np.float32) * 0.587
                    + raw[..., 2].astype(np.float32) * 0.114
                )
                lum = np.clip((lum - 128.0) * 1.25 + 128.0, 0, 255).astype(np.uint8)
                _frozen_cache["frame"] = np.stack([lum, lum, lum], axis=-1)
            base_arr = _frozen_cache["frame"]
            scale = 1.06
        else:
            t_eff = max(0.0, t - freeze_dur)
            base_arr = gf(t_eff)
            if scene_index == 0:
                # Snappy hook zoom-out punch (1.18 -> 1.03 in 0.45s), then smooth push-in
                if t < 0.45:
                    p = t / 0.45
                    ease = 1.0 - (1.0 - p) ** 2
                    scale = 1.18 - 0.15 * ease
                else:
                    rem = max(0.1, duration - 0.45)
                    scale = 1.03 + 0.09 * min(1.0, (t - 0.45) / rem)
            else:
                scale = 1.0 + 0.12 * (t_eff / max(0.1, duration - freeze_dur))

        new_w = int(1080 * scale)
        new_h = int(1920 * scale)
        pil_img = Image.fromarray(base_arr).convert("RGB").resize((new_w, new_h), resample=Image.BILINEAR)
        left = (new_w - 1080) // 2
        top = (new_h - 1920) // 2
        pil_img = pil_img.crop((left, top, left + 1080, top + 1920))
        return np.array(pil_img)

    clip = clip.fl(_dynamic_motion_frame, apply_to="mask")
    clip = _apply_cinematic_grade(clip)
    return clip


def _prepare_split_visual_clip(top_path, bottom_path, duration, top_label="HER POV", bottom_label="YOUR POV"):
    """Stack two contrasting B-roll clips vertically (Top: Her POV / Bottom: Your POV)."""
    top_clip = _load_and_fit_clip(top_path, duration, 1080, 956).set_position((0, 0))
    bot_clip = _load_and_fit_clip(bottom_path, duration, 1080, 956).set_position((0, 964))

    # Crisp 8px glowing divider line + subtle corner POV badges
    divider = Image.new("RGBA", (1080, 1920), (0, 0, 0, 0))
    draw = ImageDraw.Draw(divider)
    draw.rectangle([0, 956, 1080, 964], fill=(0, 220, 255, 225))
    lbl_font = _load_caption_font(26)
    for lbl_txt, ly, bg in (
        (top_label, 190, (220, 50, 75, 215)),
        (bottom_label, 986, (10, 140, 165, 215)),
    ):
        tw = draw.textlength(lbl_txt, font=lbl_font)
        _draw_rounded_rect(draw, (34, ly, 34 + tw + 34, ly + 44), 12, bg)
        draw.text((51, ly + 8), lbl_txt, font=lbl_font, fill=(255, 255, 255))

    badge_clip = _rgba_to_cropped_clip(divider, duration)
    combined = CompositeVideoClip([top_clip, bot_clip, badge_clip], size=(1080, 1920)).set_duration(duration)
    return _apply_cinematic_grade(combined)


def _apply_cinematic_grade(clip):
    """Apply a warm cinematic colour grade to make stock footage look professionally graded.

    Caches vignette geometry per frame shape so grading runs cleanly at high FPS.
    """
    _vignette_cache = {}

    def grade_frame(frame):
        h, w = frame.shape[:2]
        vignette = _vignette_cache.get((h, w))
        if vignette is None:
            cx, cy = w / 2.0, h / 2.0
            Y, X = np.ogrid[:h, :w]
            dist = np.sqrt(((X - cx) / cx) ** 2 + ((Y - cy) / cy) ** 2)
            # Lighter vignette so human faces stay bright and clear
            vignette = np.clip(1.0 - dist * 0.18, 0.72, 1.0).astype(np.float32)
            _vignette_cache[(h, w)] = vignette

        f = frame.astype(np.float32)
        f = (f - 128.0) * 1.10 + 128.0

        luminance = f[..., 0] * 0.299 + f[..., 1] * 0.587 + f[..., 2] * 0.114
        shadow_mask = np.clip(1.0 - luminance / 128.0, 0.0, 1.0)
        f[..., 0] += 8.0 * shadow_mask
        f[..., 2] -= 6.0 * shadow_mask

        highlight_mask = np.clip((luminance - 180.0) / 75.0, 0.0, 1.0)
        f[..., 2] += 8.0 * highlight_mask
        f[..., 1] -= 4.0 * highlight_mask

        f *= vignette[..., np.newaxis]
        return np.clip(f, 0, 255).astype(np.uint8)

    return clip.fl_image(grade_frame)


def _create_progress_bar_clip(total_duration, size=(1080, 1920), bar_height=8, color=(0, 240, 120)):
    """Create an animated neon progress bar strip at the bottom edge of the frame.

    Renders only a tiny (bar_height+2 x W) strip instead of a full 1080x1920 buffer
    to keep compositing fast.
    """
    from moviepy.editor import VideoClip
    strip_h = bar_height + 2
    width = size[0]

    def make_rgb(t):
        progress = min(1.0, max(0.0, t / max(0.1, total_duration)))
        bar_w = int(width * progress)
        rgb = np.zeros((strip_h, width, 3), dtype=np.uint8)
        if bar_w > 0:
            rgb[1 : 1 + bar_height, :bar_w] = color
            glow_x = max(0, bar_w - 6)
            rgb[:, glow_x:bar_w] = (255, 255, 255)
        return rgb

    def make_mask(t):
        progress = min(1.0, max(0.0, t / max(0.1, total_duration)))
        bar_w = int(width * progress)
        mask = np.zeros((strip_h, width), dtype=np.float32)
        if bar_w > 0:
            mask[1 : 1 + bar_height, :bar_w] = 0.86
            glow_x = max(0, bar_w - 6)
            mask[:, glow_x:bar_w] = 0.65
        return mask

    rgb_clip = VideoClip(make_rgb, duration=total_duration).set_duration(total_duration)
    mask_clip = VideoClip(make_mask, ismask=True, duration=total_duration).set_duration(total_duration)
    return rgb_clip.set_mask(mask_clip).set_position((0, size[1] - strip_h))


def _create_flash_frame(duration=0.07, size=(1080, 1920)):
    """Create a brief subtle white flash overlay used as a pattern-interrupt on scene entry.

    Overlaid at t=0.0 of Scene i>0 so total scene duration stays locked to narration.duration.
    """
    img = Image.new('RGBA', size, (255, 255, 255, 165))
    flash = ImageClip(np.array(img)).set_duration(duration)
    flash = flash.crossfadeout(duration * 0.85)
    return flash


def _create_like_bait_overlay(duration=2.0, size=(1080, 1920)):
    """Create a mid-video like-bait overlay shown at ~70% of the video duration.
    
    Shows at the emotional peak moment, not the end. This is where viewers feel
    the most connected and are most likely to tap like.
    Current like rate: ~1.1% (16 likes / 1,400 views). Target: 3-5%.
    The line does NOT say 'like karo' directly — it triggers an emotional response
    that makes viewers tap like involuntarily.
    """
    img = Image.new('RGBA', size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    font = _load_caption_font(52)

    like_options = [
        _strip_unsupported_chars("pasand aaya? Like karo"),
        _strip_unsupported_chars("sach lagaa? Like maaro"),
        _strip_unsupported_chars("relatable hai? Like karo"),
        _strip_unsupported_chars("ye dekho aur Like karo"),
    ]
    text = random.choice(like_options)

    w = draw.textlength(text, font=font)
    x = (size[0] - w) / 2
    # Place in the LEFT side of screen — less intrusive than center
    y = int(size[1] * 0.68)

    pill_pad_x, pill_pad_y = 24, 10
    _draw_rounded_rect(
        draw,
        (x - pill_pad_x, y - pill_pad_y, x + w + pill_pad_x, y + 60 + pill_pad_y),
        16,
        (0, 0, 0, 160),
    )
    # Cyan accent
    draw.rectangle(
        [x - pill_pad_x + 16, y - pill_pad_y, x + w + pill_pad_x - 16, y - pill_pad_y + 4],
        fill=(0, 220, 255)
    )

    stroke_w = 4
    for ax in range(-stroke_w, stroke_w + 1, 2):
        for ay in range(-stroke_w, stroke_w + 1, 2):
            draw.text((x + ax, y + ay), text, font=font, fill=(0, 0, 0))
    draw.text((x, y), text, font=font, fill=(255, 255, 255))

    like_clip = ImageClip(np.array(img)).set_duration(duration)
    like_clip = like_clip.crossfadein(0.3).crossfadeout(0.4)
    return like_clip



# ── Hook Overlay (Fixed Devanagari rendering) ───────────────────────

def _create_hook_overlay(topic="", duration=2.2, size=(1080, 1920)):
    """Create a bold title-card hook overlay for the first few seconds.
    
    Shows the reel's actual topic/title so viewers instantly know what it's about.
    Matches the classic viral layout (bold white text in top pill + neon-green accent stripe).
    """
    img = Image.new('RGBA', size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Use the full topic/scene text as the hook card
    if topic and topic.strip():
        # Keep up to 10 words so it isn't an accidental massive paragraph, no truncation '...'
        words = _strip_unsupported_chars(_shape_devanagari_if_needed(topic.strip())).split()
        hook_text = " ".join(words[:10])
    else:
        hook_text = _shape_devanagari_if_needed("\u092f\u0947 \u091c\u093e\u0928\u094b!")  # "ये जानो!" fallback

    font_size = 78
    font = _load_caption_font(font_size)

    # Word-wrap hook text to fit within frame
    words_list = hook_text.split()
    lines = []
    current = []
    for word in words_list:
        current.append(word)
        if draw.textlength(" ".join(current), font=font) > size[0] - 160:
            current.pop()
            if current:
                lines.append(" ".join(current))
            current = [word]
    if current:
        lines.append(" ".join(current))
    if not lines:
        lines = [hook_text]

    line_h = int(font_size * 1.25)
    total_h = len(lines) * line_h
    # Position cleanly below top banner (y=76..135) while keeping eyes/face open
    base_y = int(size[1] * 0.085)

    # Calculate pill bounds
    max_w = max(draw.textlength(l, font=font) for l in lines)
    pill_pad_x, pill_pad_y = 40, 16
    pill_x1 = (size[0] - max_w) / 2 - pill_pad_x
    pill_y1 = base_y - pill_pad_y
    pill_x2 = (size[0] + max_w) / 2 + pill_pad_x
    pill_y2 = base_y + total_h + pill_pad_y
    # Dark semi-transparent pill for readability over any background
    _draw_rounded_rect(draw, (pill_x1, pill_y1, pill_x2, pill_y2), 22, (0, 0, 0, 185))

    # Neon green accent bar on top of pill
    draw.rectangle([pill_x1 + 22, pill_y1, pill_x2 - 22, pill_y1 + 5], fill=(0, 240, 120))

    # Draw each line centered
    stroke_w = 5
    current_y = base_y
    for line in lines:
        w = draw.textlength(line, font=font)
        x = (size[0] - w) / 2
        # Black stroke for legibility
        for ax in range(-stroke_w, stroke_w + 1, 2):
            for ay in range(-stroke_w, stroke_w + 1, 2):
                draw.text((x + ax, current_y + ay), line, font=font, fill=(0, 0, 0))
        # Bright white main text
        draw.text((x, current_y), line, font=font, fill=(255, 255, 255))
        current_y += line_h

    hook_clip = _rgba_to_cropped_clip(img, duration)
    # Smooth fade-in over first 0.3s
    hook_clip = hook_clip.crossfadein(min(0.3, duration * 0.2))
    return hook_clip


def _create_follow_cta(duration=2.5, size=(1080, 1920), y_ratio=0.48):
    """Create a niche-specific 'Follow for more' CTA text overlay for the last seconds."""
    img = Image.new('RGBA', size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    font = _load_caption_font(50)
    font_handle = _load_caption_font(44)

    cta_options = [
        "Follow karo — daily psychology secrets!",
        "Part 2 chahiye? Follow kar lo!",
        "रोज नयी psychology — follow karo!",
        "Save + Follow for daily mindset shifts!",
    ]
    cta_text = _shape_devanagari_if_needed(_strip_unsupported_chars(random.choice(cta_options)))
    handle_text = "@itsun.known6969"

    w = draw.textlength(cta_text, font=font)
    x = (size[0] - w) / 2
    y = int(size[1] * y_ratio)

    # Removed the rigid black pill background for the CTA. 
    # Let the text sit cleanly on the screen using stroke outlining instead.

    # CTA text
    stroke_w = 5
    for ax in range(-stroke_w, stroke_w + 1, 2):
        for ay in range(-stroke_w, stroke_w + 1, 2):
            draw.text((x + ax, y + ay), cta_text, font=font, fill=(0, 0, 0))
    draw.text((x, y), cta_text, font=font, fill=(0, 220, 255))

    # Account handle below CTA
    handle_w = draw.textlength(handle_text, font=font_handle)
    hx = (size[0] - handle_w) / 2
    hy = y + 65 + 8
    for ax in range(-5, 6, 2):
        for ay in range(-5, 6, 2):
            draw.text((hx + ax, hy + ay), handle_text, font=font_handle, fill=(0, 0, 0))
    draw.text((hx, hy), handle_text, font=font_handle, fill=(255, 255, 255))

    return _rgba_to_cropped_clip(img, duration)


# ── Background Music — Theme-Aware Multi-Track Pool ────────────────────────
# Each theme has a pool of 5 royalty-free tracks. A random one is picked each run.
# Each track has its own cached filename so all get cached after first download.
_BG_MUSIC_POOL = {
    "horror": [
        # Track 1: from env var (user-configured)
        {"url_env": "HORROR_BG_MUSIC_URL", "filename": "bg_horror_1.mp3", "volume": 0.18,
         "fallback_url": "https://incompetech.com/music/royalty-free/mp3-royaltyfree/Gathering%20Darkness.mp3"},
        # Track 2-5: royalty-free horror/dark tracks
        {"url": "https://incompetech.com/music/royalty-free/mp3-royaltyfree/Dark%20Fog.mp3",
         "filename": "bg_horror_2.mp3", "volume": 0.18},
        {"url": "https://incompetech.com/music/royalty-free/mp3-royaltyfree/Exhilarate.mp3",
         "filename": "bg_horror_3.mp3", "volume": 0.18},
        {"url": "https://incompetech.com/music/royalty-free/mp3-royaltyfree/Floating%20Cities.mp3",
         "filename": "bg_horror_4.mp3", "volume": 0.18},
        {"url": "https://incompetech.com/music/royalty-free/mp3-royaltyfree/Night%20Cave.mp3",
         "filename": "bg_horror_5.mp3", "volume": 0.18},
    ],
    "girl": [
        # Track 1: from env var (user-configured, currently Mesmerize)
        {"url_env": "GIRL_BG_MUSIC_URL", "filename": "bg_girl_1.mp3", "volume": 0.15,
         "fallback_url": "https://incompetech.com/music/royalty-free/mp3-royaltyfree/Mesmerize.mp3"},
        # Track 2-5: royalty-free romantic/chill/atmospheric tracks
        {"url": "https://incompetech.com/music/royalty-free/mp3-royaltyfree/Chill%20Wave.mp3",
         "filename": "bg_girl_2.mp3", "volume": 0.15},
        {"url": "https://incompetech.com/music/royalty-free/mp3-royaltyfree/Heartbreaking.mp3",
         "filename": "bg_girl_3.mp3", "volume": 0.15},
        {"url": "https://incompetech.com/music/royalty-free/mp3-royaltyfree/Midnight%20Ride.mp3",
         "filename": "bg_girl_4.mp3", "volume": 0.15},
        {"url": "https://incompetech.com/music/royalty-free/mp3-royaltyfree/Relaxing%20Piano%20Music.mp3",
         "filename": "bg_girl_5.mp3", "volume": 0.15},
    ],
    "default": [
        {"url": "https://incompetech.com/music/royalty-free/mp3-royaltyfree/Chill%20Wave.mp3",
         "filename": "bg_default_1.mp3", "volume": 0.15},
        {"url": "https://incompetech.com/music/royalty-free/mp3-royaltyfree/Mesmerize.mp3",
         "filename": "bg_default_2.mp3", "volume": 0.15},
        {"url": "https://incompetech.com/music/royalty-free/mp3-royaltyfree/Floating%20Cities.mp3",
         "filename": "bg_default_3.mp3", "volume": 0.15},
    ],
}


def _resolve_music_track(theme):
    """Pick a random music track from the theme pool. Returns (url, filename, volume)."""
    pool = _BG_MUSIC_POOL.get(theme) or _BG_MUSIC_POOL["default"]
    track = random.choice(pool)

    # Resolve URL: check env var first, then direct url, then fallback
    url_env_key = track.get("url_env")
    if url_env_key:
        env_url = os.getenv(url_env_key, "").strip()
        url = env_url if env_url else track.get("fallback_url", _BG_MUSIC_POOL["default"][0]["url"])
    else:
        url = track.get("url", _BG_MUSIC_POOL["default"][0]["url"])

    return url, track["filename"], track["volume"]


def _detect_content_theme(scenes=None, domain=""):
    """Detect whether content is horror-themed, girl-themed, or general."""
    combined = (domain + " " + " ".join(
        s.get("text", "") + " " + s.get("visual_keyword", "")
        for s in (scenes or [])
    )).lower()

    horror_signals = ["horror", "ghost", "bhoot", "darr", "scary", "haunted", "paranormal", "raat", "mystery", "dark"]
    girl_signals = ["girl", "ladki", "woman", "attract", "dating", "seduc", "love", "relationship", "body language"]

    horror_score = sum(1 for s in horror_signals if s in combined)
    girl_score = sum(1 for s in girl_signals if s in combined)

    if horror_score > girl_score:
        return "horror"
    elif girl_score > 0:
        return "girl"
    return "default"


def _maybe_download_bg_music(target_path, url):
    """Download a royalty-free background beat if not already cached."""
    if os.path.exists(target_path):
        return target_path

    if os.getenv("ENABLE_BG_MUSIC", "true").strip().lower() not in {"1", "true", "yes", "on"}:
        return None

    os.makedirs(os.path.dirname(target_path), exist_ok=True)
    try:
        print(f"Downloading background music to {target_path}...")
        req = urllib.request.Request(
            url, 
            headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)'}
        )
        with urllib.request.urlopen(req) as response, open(target_path, 'wb') as out_file:
            out_file.write(response.read())
        print("Background music downloaded.")
        return target_path
    except Exception as e:
        print(f"Could not download background music: {e}")
        return None


def _mix_background_music(narration_audio, total_duration, content_theme="default"):
    """Mix a randomly selected theme-appropriate background beat under the narration."""
    if os.getenv("ENABLE_BG_MUSIC", "true").strip().lower() not in {"1", "true", "yes", "on"}:
        return narration_audio

    bg_url, bg_filename, bg_volume = _resolve_music_track(content_theme)
    bg_path = os.path.join("assets", "audio", bg_filename)
    bg_path = _maybe_download_bg_music(bg_path, bg_url)
    print(f"[BGMusic] Theme: {content_theme} | Track: {bg_filename} | Volume: {bg_volume}")

    if not bg_path or not os.path.exists(bg_path):
        # Fallback: pick any available cached local MP3 in assets/audio
        local_mp3s = [os.path.join("assets", "audio", f) for f in os.listdir(os.path.join("assets", "audio")) if f.endswith(".mp3")] if os.path.exists(os.path.join("assets", "audio")) else []
        if local_mp3s:
            bg_path = local_mp3s[0]
            print(f"[BGMusic] Using local cached track fallback: {bg_path}")
        else:
            print("[BGMusic] No music available — using narration only.")
            return narration_audio

    try:
        bg_music = AudioFileClip(bg_path)
        # Loop if shorter than the video.
        if bg_music.duration < total_duration:
            loops_needed = int(total_duration / bg_music.duration) + 1
            from moviepy.editor import concatenate_audioclips
            bg_music = concatenate_audioclips([bg_music] * loops_needed)
        bg_music = bg_music.subclip(0, total_duration)
        bg_music = bg_music.volumex(bg_volume)
        mixed = CompositeAudioClip([narration_audio, bg_music])
        return mixed
    except Exception as e:
        print(f"[BGMusic] Could not mix background music: {e}")
        return narration_audio


# ── Scene Duration Helpers ───────────────────────────────────────────

def _scene_durations_from_word_weights(scenes, total_duration, min_duration=2.0):
    """Distribute total narration time across scenes by word count with a floor."""
    if not scenes:
        return []

    count = len(scenes)
    safe_min = min(min_duration, max(0.4, total_duration / count))
    word_weights = [max(1, len(str(scene.get('text', '')).split())) for scene in scenes]
    weight_sum = sum(word_weights)

    extra_budget = max(0.0, total_duration - (count * safe_min))
    durations = [safe_min + (extra_budget * (w / weight_sum)) for w in word_weights]

    # Keep exact sync with audio by correcting float drift on last segment.
    drift = total_duration - sum(durations)
    durations[-1] += drift
    return durations


def _split_words(text):
    return [w for w in str(text or "").replace("\n", " ").split() if w]


def _assign_timeline_to_scenes(scenes, word_timeline):
    """Assign word events to scenes proportionally to avoid cumulative TTS token drift."""
    if not scenes:
        return []

    timeline = list(word_timeline or [])
    total_script_words = sum(max(1, len(_split_words(s.get('text', '')))) for s in scenes)
    scale = (len(timeline) / total_script_words) if (total_script_words and timeline) else 1.0

    cursor = 0
    assignments = []

    for i, scene in enumerate(scenes):
        desired = max(1, round(len(_split_words(scene.get('text', ''))) * scale))
        remaining_scenes = len(scenes) - i
        remaining_words = max(0, len(timeline) - cursor)

        if remaining_scenes <= 1:
            take = remaining_words
        else:
            min_left_for_rest = remaining_scenes - 1
            take = min(desired, max(1, remaining_words - min_left_for_rest))
            if remaining_words <= min_left_for_rest:
                take = 0

        assignments.append(timeline[cursor: cursor + take])
        cursor += take

    if assignments and cursor < len(timeline):
        assignments[-1].extend(timeline[cursor:])

    return assignments


def _scene_durations_from_timeline(scene_word_events, total_duration):
    """Build scene durations based on real word timing boundaries."""
    count = len(scene_word_events)
    if count == 0:
        return []

    starts = [None] * count
    for i, events in enumerate(scene_word_events):
        if events:
            starts[i] = max(0.0, float(events[0].get('start', 0.0)))

    scene_starts = [0.0] * count
    for i in range(1, count):
        if starts[i] is not None:
            scene_starts[i] = starts[i]
        else:
            scene_starts[i] = scene_starts[i - 1]

    durations = []
    for i in range(count):
        start = scene_starts[i]
        end = scene_starts[i + 1] if i + 1 < count else total_duration
        durations.append(max(0.4, end - start))

    drift = total_duration - sum(durations)
    durations[-1] += drift
    return durations


# ── Karaoke Dynamic Subtitle Clips ──────────────────────────────────

# Edge TTS WordBoundary events fire slightly before the word is actually
# heard in the rendered audio. This offset (in seconds) delays subtitle
# appearance so the caption and voice land at the exact same moment.
# Tune via env var SUBTITLE_SYNC_OFFSET_MS (default = 80ms).
_SUBTITLE_SYNC_OFFSET = 0.040

def _build_karaoke_subtitle_clips(events, scene_start, scene_duration, words_per_chunk=1, font_size=100):
    """Create karaoke-style rolling subtitle clips with per-word highlighting.

    Classic 1-word mode shows giant cyan dopamine words matching the top 1k-11k reels;
    multi-word mode shows rolling chunks with the active word highlighted.
    """
    clips = []
    if not events:
        return clips

    index = 0
    while index < len(events):
        chunk = events[index: index + words_per_chunk]
        chunk_text = " ".join(str(item.get('word', '')).strip() for item in chunk).strip()
        if not chunk_text:
            index += words_per_chunk
            continue

        chunk_words = [str(item.get('word', '')).strip() for item in chunk]

        # Create a separate clip for each word being highlighted within the chunk
        for word_pos, word_event in enumerate(chunk):
            word_start = float(word_event.get('start', 0.0))
            word_end = float(word_event.get('end', word_start + 0.3))

            # Apply sync offset: Edge TTS WordBoundary events arrive slightly
            # early relative to audible playback. Shift forward so the caption
            # appears exactly when the word is heard, not before.
            synced_start = word_start + _SUBTITLE_SYNC_OFFSET
            synced_end   = word_end   + _SUBTITLE_SYNC_OFFSET

            local_start = max(0.0, synced_start - scene_start)
            local_end = min(scene_duration, max(local_start + 0.15, synced_end - scene_start))

            # If this is the last word in chunk, extend until next chunk starts
            if word_pos == len(chunk) - 1:
                next_chunk_start = None
                if index + words_per_chunk < len(events):
                    next_chunk_start = float(events[index + words_per_chunk].get('start', 0.0)) + _SUBTITLE_SYNC_OFFSET
                    local_end = min(scene_duration, max(local_end, next_chunk_start - scene_start))

            local_duration = max(0.12, local_end - local_start)

            # Render the full chunk text with this word highlighted
            full_chunk = " ".join(chunk_words)
            text_img = create_text_image(
                full_chunk,
                font_size=font_size,
                highlight_word_index=word_pos,
            )
            txt_clip = (
                _rgba_to_cropped_clip(text_img, local_duration)
                .set_start(local_start)
            )
            clips.append(txt_clip)

        index += words_per_chunk

    return clips


def _build_dynamic_subtitle_clips(events, scene_start, scene_duration, words_per_chunk=1):
    """Backward-compatible wrapper — uses karaoke style."""
    return _build_karaoke_subtitle_clips(events, scene_start, scene_duration, words_per_chunk)


# ── Main Video Assembly ──────────────────────────────────────────────

def generate_thumbnail(title, output_path="output_thumbnail.jpg", size=(1080, 1920)):
    """
    Generate a bold text-on-gradient thumbnail image for the reel cover.
    Uses the PROVEN viral hook style: incomplete sentence ending with '...'
    so even the static thumbnail creates curiosity before anyone taps play.
    """
    title = _strip_unsupported_chars(str(title or "").strip())

    # Convert full title into an incomplete hook sentence for the thumbnail
    # Strip trailing punctuation and add ellipsis to create an open loop
    words = title.split()
    if len(words) > 4:
        # Show first 4-5 words only, cut off mid-thought
        hook_words = words[:5]
        # Remove trailing punctuation from last word
        hook_words[-1] = hook_words[-1].rstrip('.!?,')
        thumb_title = " ".join(hook_words) + "..."
    else:
        thumb_title = title

    img = Image.new("RGB", size, (10, 10, 20))  # Dark base
    draw = ImageDraw.Draw(img)

    # Gradient background — dark purple to black
    for y in range(size[1]):
        ratio = y / size[1]
        r = int(25 * (1 - ratio))
        g = int(10 * (1 - ratio))
        b = int(60 * (1 - ratio) + 10)
        draw.line([(0, y), (size[0], y)], fill=(r, g, b))

    # Neon accent stripe at top
    draw.rectangle([0, 0, size[0], 12], fill=(0, 220, 120))

    font_large = _load_caption_font(88)
    font_small = _load_caption_font(52)

    # Word-wrap title
    words = thumb_title.split()
    lines = []
    current = []
    for word in words:
        current.append(word)
        if draw.textlength(" ".join(current), font=font_large) > size[0] - 120:
            current.pop()
            if current:
                lines.append(" ".join(current))
            current = [word]
    if current:
        lines.append(" ".join(current))

    total_h = len(lines) * 110
    start_y = (size[1] // 2) - (total_h // 2) - 60

    for line in lines:
        w = draw.textlength(line, font=font_large)
        x = (size[0] - w) / 2
        # Shadow
        draw.text((x + 4, start_y + 4), line, font=font_large, fill=(0, 0, 0))
        # White text
        draw.text((x, start_y), line, font=font_large, fill=(255, 255, 255))
        start_y += 110

    # Neon green subtext
    sub = "Psychology Secrets"
    sub_w = draw.textlength(sub, font=font_small)
    draw.text(((size[0] - sub_w) / 2, start_y + 30), sub, font=font_small, fill=(0, 220, 120))

    # Bottom branding
    brand = "@itsun.known6969"
    brand_font = _load_caption_font(44)
    bw = draw.textlength(brand, font=brand_font)
    draw.text(((size[0] - bw) / 2, size[1] - 100), brand, font=brand_font, fill=(180, 180, 180))

    img.save(output_path, "JPEG", quality=95)
    print(f"[Thumbnail] Saved cover thumbnail: {output_path}")
    return output_path


def _create_series_banner(title, duration, size=(1080, 1920)):
    """Create an elegant persistent header banner at the top of the screen for series Reels.
    Tells the viewer exactly what the next Part is to drive follows.
    """
    import re
    import textwrap

    # Check if this is a part reel or has title
    match = re.search(r'part\s*(\d+)', title.lower())
    if match:
        try:
            current_part = int(match.group(1))
            next_part = current_part + 1
            banner_text = f"Follow for Part {next_part}"
        except ValueError:
            banner_text = title[:40]
    else:
        banner_text = title[:45].strip()

    banner_text = _strip_unsupported_chars(banner_text).strip()
    if not banner_text:
        return None

    # Auto-wrap text if long
    wrapped_lines = textwrap.wrap(banner_text, width=32)
    if not wrapped_lines:
        wrapped_lines = [banner_text]

    img = Image.new('RGBA', size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    font = _load_caption_font(38)
    
    line_h = 45
    total_h = len(wrapped_lines) * line_h
    max_w = max(draw.textlength(line, font=font) for line in wrapped_lines)
    
    x_center = size[0] / 2
    y_start = int(size[1] * 0.04)

    # Semi-transparent dark pill background for readability
    pad_x, pad_y = 24, 12
    _draw_rounded_rect(
        draw,
        (x_center - (max_w / 2) - pad_x, y_start - pad_y, x_center + (max_w / 2) + pad_x, y_start + total_h + pad_y),
        14,
        (0, 0, 0, 180)
    )

    stroke_w = 2
    for idx, line in enumerate(wrapped_lines):
        line_w = draw.textlength(line, font=font)
        x = (size[0] - line_w) / 2
        y = y_start + (idx * line_h)

        for ax in range(-stroke_w, stroke_w + 1, 1):
            for ay in range(-stroke_w, stroke_w + 1, 1):
                draw.text((x + ax, y + ay), line, font=font, fill=(0, 0, 0))
        draw.text((x, y), line, font=font, fill=(255, 255, 255))

    return _rgba_to_cropped_clip(img, duration)


def create_video(scenes, voiceovers, visuals, output_file, word_timeline=None, content_theme="default", title="", script_data=None, alt_visuals=None):
    """Combines voiceovers and visuals into a final video with format cards, SFX, split B-roll, and karaoke subtitles."""
    clips = []
    script_data = script_data if isinstance(script_data, dict) else {"title": title, "scenes": scenes}
    format_type = str(script_data.get("format_type") or "classic_clean").strip().lower()
    is_classic = (format_type == "classic_clean")
    # Top-occupying cards replace Scene 1 hook_overlay; bottom-bar/classic formats keep it!
    top_card_occupies_hook = format_type in {"chat_simulator", "countdown_quiz", "myth_vs_reality"}
    alt_visuals = [] if is_classic else (list(alt_visuals) if alt_visuals else [])

    # Detect content theme for music selection if not provided
    if content_theme == "default":
        domain = os.getenv("CONTENT_DOMAIN", "")
        content_theme = _detect_content_theme(scenes, domain)
    print(f"Content theme detected: {content_theme} | Visual format: {format_type}")

    # Continuous narration mode: one TTS file over multiple visual scenes.
    if isinstance(voiceovers, str):
        narration = AudioFileClip(voiceovers)
        scene_word_events = _assign_timeline_to_scenes(scenes, word_timeline or [])
        if word_timeline:
            durations = _scene_durations_from_timeline(scene_word_events, narration.duration)
        else:
            durations = _scene_durations_from_word_weights(scenes, narration.duration)

        scene_starts = []
        acc = 0.0
        for d in durations:
            scene_starts.append(acc)
            acc += d

        for i, scene in enumerate(scenes):
            print(f"Processing clip {i+1}...")
            duration = durations[i]
            alt_path = alt_visuals[i] if i < len(alt_visuals) else None
            if alt_path and os.path.exists(alt_path) and alt_path != visuals[i]:
                clip = _prepare_split_visual_clip(visuals[i], alt_path, duration)
            else:
                use_freeze_bw = (not is_classic) and bool(
                    scene.get("freeze_bw") or (i == 1 and format_type in {"myth_vs_reality", "meter_gauge"})
                )
                clip = _prepare_visual_clip(visuals[i], duration, scene_index=i, freeze_bw=use_freeze_bw)

            sub_chunk = 1 if is_classic else 3
            sub_font_size = 100 if is_classic else 90
            subtitle_layers = []
            if i < len(scene_word_events) and scene_word_events[i]:
                subtitle_layers = _build_karaoke_subtitle_clips(
                    scene_word_events[i],
                    scene_starts[i],
                    duration,
                    words_per_chunk=sub_chunk,
                    font_size=sub_font_size,
                )
            if not subtitle_layers:
                words = str(scene.get('text', '')).replace("\n", " ").split()
                if words:
                    fake_events = []
                    dur_per_word = duration / len(words)
                    for idx, w in enumerate(words):
                        fake_events.append({
                            "word": w,
                            "start": scene_starts[i] + idx * dur_per_word,
                            "end": scene_starts[i] + (idx + 1) * dur_per_word
                        })
                    subtitle_layers = _build_karaoke_subtitle_clips(
                        fake_events,
                        scene_starts[i],
                        duration,
                        words_per_chunk=sub_chunk,
                        font_size=sub_font_size,
                    )
                else:
                    subtitle_layers = []

            extra_overlays = []
            hook_duration = min(2.2 if is_classic else 2.0, duration * (0.45 if is_classic else 0.4))
            # Classic format & open-face formats always show Scene 1 visual hook pill
            if i == 0 and not top_card_occupies_hook:
                hook_overlay = _create_hook_overlay(
                    topic=scene.get("on_screen_text", scene.get("text", "")),
                    duration=hook_duration,
                )
                extra_overlays.append(hook_overlay)

            # CTA overlay on last scene (last 2.5 seconds)
            if i == len(scenes) - 1:
                cta_dur = min(2.5, duration * 0.5)
                cta_y_ratio = 0.48 if is_classic else 0.380
                cta_overlay = _create_follow_cta(duration=cta_dur, y_ratio=cta_y_ratio).set_start(max(0, duration - cta_dur))
                extra_overlays.append(cta_overlay)

            # Dynamic header banner for series/title — avoids colliding with Scene 1 hook_overlay
            if title:
                if i == 0 and not top_card_occupies_hook:
                    rem_dur = duration - hook_duration
                    if rem_dur > 0.8:
                        series_banner = _create_series_banner(title, rem_dur)
                        if series_banner:
                            extra_overlays.append(series_banner.set_start(hook_duration))
                else:
                    series_banner = _create_series_banner(title, duration)
                    if series_banner:
                        extra_overlays.append(series_banner)

            # Pattern-interrupt flash OVERLAID on scene entry (keeps exact audio/video sync!)
            if i > 0 and duration > 0.25:
                flash = _create_flash_frame(duration=0.07).set_start(0.0)
                extra_overlays.append(flash)

            video_scene = CompositeVideoClip([clip] + subtitle_layers + extra_overlays)
            clips.append(video_scene)

        print("Concatenating clips...")
        final_video = concatenate_videoclips(clips, method="chain")
        total_dur = narration.duration

        # Render format overlay layers only for non-classic formats (classic_clean keeps full-screen portraits!)
        format_layers = []
        sfx_cues = []
        if not is_classic:
            try:
                from pipeline.format_engine import build_format_overlays
                format_layers, sfx_cues = build_format_overlays(
                    script_data, scene_starts, durations, total_dur
                )
                if format_layers:
                    print(f"[FormatEngine] Added {len(format_layers)} overlay layer(s) for '{format_type}'.")
            except Exception as fmt_err:
                print(f"[FormatEngine] Warning skipping format overlays: {fmt_err}")

        # Add neon progress bar across full video duration (proven watch-time booster)
        overlay_stack = [final_video] + format_layers
        try:
            progress_bar = _create_progress_bar_clip(total_dur)
            overlay_stack.append(progress_bar)
            print("[ProgressBar] Neon progress bar added.")
        except Exception as e:
            print(f"[ProgressBar] Warning: could not add progress bar: {e}")

        if len(overlay_stack) > 1:
            final_video = CompositeVideoClip(overlay_stack)

        # Mix background music under narration (skip synthetic SFX on classic_clean to preserve pure voice + ambient mix)
        mixed_audio = _mix_background_music(narration, total_dur, content_theme)
        if not is_classic:
            try:
                from pipeline.sound_fx import build_sfx_clips
                sfx_clips = build_sfx_clips(
                    scene_starts, durations, total_dur, format_type=format_type, sfx_cues=sfx_cues
                )
                if sfx_clips:
                    mixed_audio = CompositeAudioClip([mixed_audio] + sfx_clips)
                    print(f"[SFX] Mixed {len(sfx_clips)} sound design cue(s).")
            except Exception as sfx_err:
                print(f"[SFX] Warning skipping sound effects: {sfx_err}")

        final_video = final_video.set_audio(mixed_audio)
        final_video = final_video.set_duration(total_dur)

        print(f"Writing file: {output_file}")
        final_video.write_videofile(
            output_file,
            fps=30,
            codec="libx264",
            audio_codec="aac",
            bitrate="10000k",
            threads=4,
            preset="veryfast",
        )

        # Generate cover thumbnail image capturing Scene 1's active hook/card
        thumb_path = output_file.replace(".mp4", "_thumbnail.jpg")
        try:
            print(f"[Thumbnail] Saving cover thumbnail image frame to: {thumb_path}")
            thumb_t = min(0.6, max(0.2, final_video.duration * 0.05))
            frame_arr = final_video.get_frame(thumb_t)
            Image.fromarray(frame_arr).convert("RGB").save(thumb_path, "JPEG", quality=95)
            print("[Thumbnail] Cover thumbnail image created successfully!")
        except Exception as e:
            print(f"[Thumbnail] Frame save failed ({e}) — generating fallback graphic thumbnail.")
            try:
                generate_thumbnail(title or "Psychology Decoded", output_path=thumb_path)
            except Exception as thumb_err:
                print(f"[Thumbnail] Warning: fallback thumbnail failed: {thumb_err}")

        return output_file
    
    # Legacy per-scene voiceover mode
    for i, scene in enumerate(scenes):
        print(f"Processing clip {i+1}...")
        audio = AudioFileClip(voiceovers[i])
        duration = audio.duration

        clip = _prepare_visual_clip(visuals[i], duration)
        clip = clip.set_audio(audio)
        
        words = str(scene.get('text', '')).replace("\n", " ").split()
        if words:
            fake_events = []
            dur_per_word = duration / len(words)
            for idx, w in enumerate(words):
                fake_events.append({
                    "word": w,
                    "start": idx * dur_per_word,
                    "end": (idx + 1) * dur_per_word
                })
            subtitle_layers = _build_karaoke_subtitle_clips(fake_events, 0.0, duration, words_per_chunk=3)
        else:
            subtitle_layers = []
            
        extra_overlays = []
        if i == 0:
            hook_duration = min(2.0, duration * 0.4)
            hook_overlay = _create_hook_overlay(
                topic=scene.get("on_screen_text", scene.get("text", "")),
                duration=hook_duration,
            )
            extra_overlays.append(hook_overlay)
        if i == len(scenes) - 1:
            cta_dur = min(2.5, duration * 0.5)
            cta_overlay = _create_follow_cta(duration=cta_dur).set_start(max(0, duration - cta_dur))
            extra_overlays.append(cta_overlay)

        # Dynamic header banner for series reels (legacy mode)
        # Starts only after hook_overlay finishes in Scene 1 to prevent visual collision
        if title:
            if i == 0:
                rem_dur = duration - hook_duration
                if rem_dur > 0.8:
                    series_banner = _create_series_banner(title, rem_dur)
                    if series_banner:
                        extra_overlays.append(series_banner.set_start(hook_duration))
            else:
                series_banner = _create_series_banner(title, duration)
                if series_banner:
                    extra_overlays.append(series_banner)

        video_scene = CompositeVideoClip([clip] + subtitle_layers + extra_overlays)
        clips.append(video_scene)
    
    print("Concatenating clips...")
    # Slight overlap helps hide tiny seam pauses between scene TTS chunks.
    final_video = concatenate_videoclips(clips, method="compose", padding=-0.06)
    
    print(f"Writing file: {output_file}")
    final_video.write_videofile(
        output_file,
        fps=30,  # 30 fps is stable and platform-friendly for reels.
        codec="libx264",
        audio_codec="aac",
        bitrate="10000k",  # Higher bitrate for cleaner 1080x1920 output.
        threads=4,
        preset="medium",  # Better quality compression than ultrafast.
    )

    thumb_path = output_file.replace(".mp4", "_thumbnail.jpg")
    try:
        thumb_t = min(1.0, max(0.1, final_video.duration * 0.1))
        Image.fromarray(final_video.get_frame(thumb_t)).convert("RGB").save(thumb_path, "JPEG", quality=95)
        print("[Thumbnail] Cover thumbnail image created successfully!")
    except Exception as e:
        print(f"[Thumbnail] Warning: could not generate thumbnail frame: {e}")

    return output_file
