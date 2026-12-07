"""
Multi-Format Visual Overlay Engine for ReelForge.

Turns passive stock clips into 4 distinct, high-retention social formats:
  1. chat_simulator  - Animated WhatsApp / IG DM dark-mode chat bubbles + Bad vs Good reply verdict
  2. countdown_quiz  - 3-second interactive A vs B psychology test with countdown & reveal
  3. myth_vs_reality - Split-card comparison ("What Guys Think" vs "Brutal Reality")
  4. hud_decode      - Tactical body-language scanner reticle + signal verdict badge

All overlays sit strictly inside the 1080x1920 upper-middle safe zone (y=240..980)
so they never collide with the top banner (y~76) or karaoke subtitles (y~1305).
"""

from PIL import Image, ImageDraw

from pipeline.video_editor import _load_caption_font, _draw_rounded_rect, _strip_unsupported_chars, _rgba_to_cropped_clip


def _wrap_text(draw, text, font, max_width):
    """Wrap text into lines fitting within max_width pixels."""
    clean = " ".join(_strip_unsupported_chars(text).split())
    if not clean:
        return []
    words = clean.split()
    lines = []
    current = []
    for word in words:
        current.append(word)
        if draw.textlength(" ".join(current), font=font) > max_width:
            current.pop()
            if current:
                lines.append(" ".join(current))
            current = [word]
    if current:
        lines.append(" ".join(current))
    return lines


def _draw_text_with_shadow(draw, xy, text, font, fill=(255, 255, 255), shadow=(0, 0, 0)):
    x, y = xy
    draw.text((x + 2, y + 2), text, font=font, fill=shadow)
    draw.text((x, y), text, font=font, fill=fill)


# ── Format 1: WhatsApp / IG DM Dark-Mode Chat Simulator ──────────────────────

def _render_chat_card(messages, visible_count, verdict_tag="", size=(1080, 1920)):
    """Render a dark-mode WhatsApp/DM card showing up to `visible_count` bubbles."""
    img = Image.new("RGBA", size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    card_x1, card_y1 = 90, 270
    card_x2, card_y2 = 990, 960
    # Semi-transparent dark slate card
    _draw_rounded_rect(draw, (card_x1, card_y1, card_x2, card_y2), 34, (15, 22, 30, 232))
    # Subtle outer accent rim
    draw.rounded_rectangle([card_x1, card_y1, card_x2, card_y2], radius=34, outline=(0, 220, 255, 110), width=3)

    # Chat header bar
    header_h = 98
    _draw_rounded_rect(draw, (card_x1, card_y1, card_x2, card_y1 + header_h), 34, (24, 34, 46, 245))
    # Flatten bottom edge of header bar
    draw.rectangle([card_x1, card_y1 + header_h - 24, card_x2, card_y1 + header_h], fill=(24, 34, 46, 245))
    draw.line([(card_x1, card_y1 + header_h), (card_x2, card_y1 + header_h)], fill=(45, 60, 78, 255), width=2)

    # Avatar circle + contact title
    av_x, av_y = card_x1 + 32, card_y1 + 20
    draw.ellipse([av_x, av_y, av_x + 58, av_y + 58], fill=(0, 190, 220, 255))
    av_font = _load_caption_font(30)
    _draw_text_with_shadow(draw, (av_x + 17, av_y + 11), "S", av_font, (10, 18, 26))

    name_font = _load_caption_font(34)
    sub_font = _load_caption_font(24)
    _draw_text_with_shadow(draw, (av_x + 76, card_y1 + 18), "Her Chat", name_font, (255, 255, 255))
    status_txt = "typing..." if visible_count == 1 else "Seen 11:42 PM"
    status_color = (0, 230, 140) if visible_count == 1 else (160, 180, 200)
    draw.text((av_x + 76, card_y1 + 57), status_txt, font=sub_font, fill=status_color)

    # Top-right tag pill
    badge_font = _load_caption_font(24)
    badge_text = "DM DECODED"
    bw = draw.textlength(badge_text, font=badge_font)
    _draw_rounded_rect(draw, (card_x2 - bw - 56, card_y1 + 27, card_x2 - 28, card_y1 + 71), 16, (0, 220, 255, 45))
    draw.text((card_x2 - bw - 42, card_y1 + 35), badge_text, font=badge_font, fill=(0, 220, 255))

    # Render visible messages
    msg_font = _load_caption_font(34)
    tag_font = _load_caption_font(22)
    cur_y = card_y1 + header_h + 28
    max_bubble_w = 640

    for msg in messages[:visible_count]:
        sender = str(msg.get("sender", "her")).lower()
        text = str(msg.get("text", "")).strip()
        label = str(msg.get("label", "")).strip()
        if not text:
            continue

        lines = _wrap_text(draw, text, msg_font, max_bubble_w - 48)[:3]
        if not lines:
            continue
        line_h = 42
        text_w = max(draw.textlength(ln, font=msg_font) for ln in lines)
        bubble_w = max(180, min(max_bubble_w, int(text_w) + 52))
        bubble_h = len(lines) * line_h + 32

        if sender == "her":
            bx1 = card_x1 + 30
            bx2 = bx1 + bubble_w
            bg = (38, 49, 62, 255)
            border = (70, 88, 108, 255)
            tag_col = (180, 200, 220)
        elif sender == "bad_you":
            bx2 = card_x2 - 30
            bx1 = bx2 - bubble_w
            bg = (74, 24, 30, 255)
            border = (255, 82, 82, 255)
            tag_col = (255, 110, 110)
        else:  # good_you / high_value
            bx2 = card_x2 - 30
            bx1 = bx2 - bubble_w
            bg = (12, 68, 56, 255)
            border = (0, 235, 140, 255)
            tag_col = (0, 245, 155)

        if label:
            lbl_txt = _strip_unsupported_chars(label).upper()
            if sender == "her":
                lx = bx1 + 8
            else:
                lbl_w = draw.textlength(lbl_txt, font=tag_font)
                lx = max(card_x1 + 30, bx2 - lbl_w - 6)
            draw.text((lx, cur_y), lbl_txt, font=tag_font, fill=tag_col)
            cur_y += 28

        _draw_rounded_rect(draw, (bx1, cur_y, bx2, cur_y + bubble_h), 24, bg)
        draw.rounded_rectangle([bx1, cur_y, bx2, cur_y + bubble_h], radius=24, outline=border, width=2)

        ty = cur_y + 14
        for ln in lines:
            _draw_text_with_shadow(draw, (bx1 + 24, ty), ln, msg_font, (255, 255, 255))
            ty += line_h

        cur_y += bubble_h + 20
        if cur_y > card_y2 - 80:
            break

    # Footer verdict banner when final bubble is shown
    if verdict_tag and visible_count >= len(messages):
        v_font = _load_caption_font(30)
        v_txt = _strip_unsupported_chars(verdict_tag)
        vw = draw.textlength(v_txt, font=v_font)
        vx1 = (size[0] - vw) / 2 - 28
        vx2 = (size[0] + vw) / 2 + 28
        _draw_rounded_rect(draw, (vx1, card_y2 - 74, vx2, card_y2 - 18), 18, (0, 220, 255, 230))
        draw.text(((size[0] - vw) / 2, card_y2 - 64), v_txt, font=v_font, fill=(10, 16, 24))

    return img


def _build_chat_overlays(script_data, scene_starts, scene_durations, total_duration):
    chat_msgs = script_data.get("chat_messages") or []
    if not isinstance(chat_msgs, list) or len(chat_msgs) < 2:
        # Sensible contextual default so chat_simulator never renders empty
        title = str(script_data.get("title", "Texting Game"))
        chat_msgs = [
            {"sender": "her", "label": "HER TEXT", "text": "Sorry busy thi, abhi free hui"},
            {"sender": "bad_you", "label": "NEEDY REPLY (AVOID)", "text": "Koi baat nahi, main wait kar raha tha!"},
            {"sender": "good_you", "label": "HIGH VALUE MOVE", "text": "All good, talk tomorrow."},
        ]
    chat_msgs = chat_msgs[:3]
    verdict = str(script_data.get("verdict_badge") or "Comment: Old You or New You?").strip()

    clips = []
    sfx_cues = []

    # Step progression aligned to scenes 1, 2, 3+
    n_msgs = len(chat_msgs)
    for step in range(n_msgs):
        start_t = scene_starts[min(step, len(scene_starts) - 1)]
        if step < n_msgs - 1 and step + 1 < len(scene_starts):
            end_t = scene_starts[step + 1]
        else:
            end_t = total_duration

        dur = max(0.25, end_t - start_t)
        img = _render_chat_card(chat_msgs, visible_count=step + 1, verdict_tag=verdict)
        clip = _rgba_to_cropped_clip(img, dur).set_start(start_t)
        clips.append(clip)
        if step > 0:
            sfx_cues.append(start_t)

    return clips, sfx_cues


# ── Format 2: 3-Second Interactive Psychology Quiz ────────────────────────────

def _render_quiz_card(question, opt_a, opt_b, countdown_val=None, revealed_answer=None, size=(1080, 1920)):
    """Render an interactive A vs B test card with optional countdown or answer reveal."""
    img = Image.new("RGBA", size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    card_x1, card_y1 = 80, 275
    card_x2, card_y2 = 1000, 940
    _draw_rounded_rect(draw, (card_x1, card_y1, card_x2, card_y2), 32, (14, 18, 28, 226))
    draw.rounded_rectangle([card_x1, card_y1, card_x2, card_y2], radius=32, outline=(0, 220, 255, 130), width=3)

    # Top label pill
    tag_font = _load_caption_font(28)
    tag_txt = "3-SECOND PSYCHOLOGY TEST" if revealed_answer is None else "VERDICT REVEALED"
    tag_bg = (255, 184, 0) if revealed_answer is None else (0, 235, 140)
    tw = draw.textlength(tag_txt, font=tag_font)
    _draw_rounded_rect(draw, ((size[0] - tw) / 2 - 26, card_y1 + 24, (size[0] + tw) / 2 + 26, card_y1 + 74), 16, tag_bg)
    draw.text(((size[0] - tw) / 2, card_y1 + 33), tag_txt, font=tag_font, fill=(10, 14, 22))

    # Question headline
    q_font = _load_caption_font(42)
    q_lines = _wrap_text(draw, question, q_font, 820)[:2]
    qy = card_y1 + 98
    for ln in q_lines:
        lw = draw.textlength(ln, font=q_font)
        _draw_text_with_shadow(draw, ((size[0] - lw) / 2, qy), ln, q_font, (255, 255, 255))
        qy += 52

    # Option A and Option B boxes
    opt_font = _load_caption_font(36)
    badge_font = _load_caption_font(34)

    def _draw_option(letter, opt_text, box_y1):
        box_y2 = box_y1 + 140
        is_winner = (revealed_answer == letter)
        is_loser = (revealed_answer is not None and revealed_answer != letter)

        if is_winner:
            fill = (12, 82, 54, 245)
            outline = (0, 240, 140, 255)
            badge_fill = (0, 240, 140, 255)
            badge_txt_col = (10, 18, 22)
        elif is_loser:
            fill = (55, 22, 26, 210)
            outline = (220, 70, 70, 200)
            badge_fill = (220, 70, 70, 255)
            badge_txt_col = (255, 255, 255)
        else:
            fill = (28, 36, 52, 235)
            outline = (90, 120, 160, 220)
            badge_fill = (0, 220, 255, 255)
            badge_txt_col = (10, 18, 22)

        _draw_rounded_rect(draw, (card_x1 + 42, box_y1, card_x2 - 42, box_y2), 24, fill)
        draw.rounded_rectangle([card_x1 + 42, box_y1, card_x2 - 42, box_y2], radius=24, outline=outline, width=3)

        # Letter circle
        cx1, cy1 = card_x1 + 68, box_y1 + 36
        _draw_rounded_rect(draw, (cx1, cy1, cx1 + 68, cy1 + 68), 18, badge_fill)
        lw = draw.textlength(letter, font=badge_font)
        draw.text((cx1 + (68 - lw) / 2, cy1 + 14), letter, font=badge_font, fill=badge_txt_col)

        # Option text
        o_lines = _wrap_text(draw, opt_text, opt_font, 670)[:2]
        oy = box_y1 + (46 if len(o_lines) == 1 else 26)
        for oln in o_lines:
            _draw_text_with_shadow(draw, (cx1 + 92, oy), oln, opt_font, (255, 255, 255))
            oy += 44

    _draw_option("A", opt_a, card_y1 + 225)
    _draw_option("B", opt_b, card_y1 + 385)

    # Countdown bar or Reveal CTA footer
    footer_y = card_y1 + 555
    if countdown_val is not None and revealed_answer is None:
        bar_x1, bar_x2 = card_x1 + 48, card_x2 - 48
        bar_w = bar_x2 - bar_x1
        frac = max(0.15, countdown_val / 3.0)
        _draw_rounded_rect(draw, (bar_x1, footer_y + 18, bar_x2, footer_y + 42), 12, (40, 48, 64, 255))
        _draw_rounded_rect(draw, (bar_x1, footer_y + 18, bar_x1 + int(bar_w * frac), footer_y + 42), 12, (255, 190, 0, 255))
        cd_font = _load_caption_font(34)
        cd_txt = f"GUESS NOW: {countdown_val}..."
        cw = draw.textlength(cd_txt, font=cd_font)
        _draw_text_with_shadow(draw, ((size[0] - cw) / 2, footer_y + 54), cd_txt, cd_font, (255, 210, 60))
    elif revealed_answer is not None:
        cta_font = _load_caption_font(32)
        cta_txt = f"Answer is {revealed_answer}! Did you guess right? Comment A or B"
        cw = draw.textlength(cta_txt, font=cta_font)
        _draw_text_with_shadow(draw, ((size[0] - cw) / 2, footer_y + 34), cta_txt, cta_font, (0, 240, 140))

    return img


def _build_quiz_overlays(script_data, scene_starts, scene_durations, total_duration):
    quiz = script_data.get("quiz_options") or {}
    title = str(script_data.get("title", "Test or True Interest?")).strip()
    opt_a = str(quiz.get("a") or "She's just playing / testing").strip()
    opt_b = str(quiz.get("b") or "She's genuinely losing interest").strip()
    ans = str(quiz.get("answer") or "A").strip().upper()
    if ans not in {"A", "B"}:
        ans = "A"

    clips = []
    # Scene 1: Question intro (no countdown yet)
    s0_dur = scene_durations[0] if scene_durations else min(4.0, total_duration * 0.25)
    img0 = _render_quiz_card(title, opt_a, opt_b, countdown_val=None, revealed_answer=None)
    clips.append(_rgba_to_cropped_clip(img0, s0_dur).set_start(0.0))

    # Scene 2: 3-2-1 Countdown
    if len(scene_starts) >= 2:
        s1_start = scene_starts[1]
        s1_dur = scene_durations[1]
        step_dur = max(0.25, s1_dur / 3.0)
        for idx, count_num in enumerate((3, 2, 1)):
            c_start = s1_start + idx * step_dur
            c_dur = min(step_dur, (s1_start + s1_dur) - c_start)
            if c_dur > 0.05:
                img_cd = _render_quiz_card(title, opt_a, opt_b, countdown_val=count_num, revealed_answer=None)
                clips.append(_rgba_to_cropped_clip(img_cd, c_dur).set_start(c_start))

    # Scene 3 & 4: Answer revealed
    reveal_start = scene_starts[2] if len(scene_starts) >= 3 else (s0_dur)
    reveal_dur = max(0.3, total_duration - reveal_start)
    img_rev = _render_quiz_card(title, opt_a, opt_b, countdown_val=None, revealed_answer=ans)
    clips.append(_rgba_to_cropped_clip(img_rev, reveal_dur).set_start(reveal_start))

    return clips, []


# ── Format 3: Myth vs Brutal Reality Split Card ──────────────────────────────

def _render_split_card(myth_text, reality_text, reveal_reality=False, size=(1080, 1920)):
    img = Image.new("RGBA", size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    x1, x2 = 90, 990
    # Top Card: Myth (Red)
    m_y1, m_y2 = 280, 575
    _draw_rounded_rect(draw, (x1, m_y1, x2, m_y2), 28, (54, 18, 22, 232))
    draw.rounded_rectangle([x1, m_y1, x2, m_y2], radius=28, outline=(255, 85, 85, 255), width=3)

    lbl_font = _load_caption_font(28)
    body_font = _load_caption_font(40)
    draw.text((x1 + 36, m_y1 + 24), "WHAT MOST GUYS THINK", font=lbl_font, fill=(255, 115, 115))
    m_lines = _wrap_text(draw, myth_text, body_font, 820)[:3]
    my = m_y1 + 80
    for ln in m_lines:
        _draw_text_with_shadow(draw, (x1 + 36, my), ln, body_font, (255, 255, 255))
        my += 52

    # Bottom Card: Reality (Cyan / Emerald)
    r_y1, r_y2 = 605, 920
    if reveal_reality:
        _draw_rounded_rect(draw, (x1, r_y1, x2, r_y2), 28, (12, 46, 56, 240))
        draw.rounded_rectangle([x1, r_y1, x2, r_y2], radius=28, outline=(0, 230, 255, 255), width=3)
        draw.text((x1 + 36, r_y1 + 24), "PSYCHOLOGICAL REALITY", font=lbl_font, fill=(0, 235, 255))
        r_lines = _wrap_text(draw, reality_text, body_font, 820)[:3]
        ry = r_y1 + 80
        for ln in r_lines:
            _draw_text_with_shadow(draw, (x1 + 36, ry), ln, body_font, (255, 255, 255))
            ry += 52
    else:
        _draw_rounded_rect(draw, (x1, r_y1, x2, r_y2), 28, (20, 24, 34, 210))
        draw.rounded_rectangle([x1, r_y1, x2, r_y2], radius=28, outline=(120, 140, 170, 160), width=2)
        lock_font = _load_caption_font(38)
        lock_txt = "DECODING REALITY..."
        lw = draw.textlength(lock_txt, font=lock_font)
        draw.text(((size[0] - lw) / 2, (r_y1 + r_y2) / 2 - 22), lock_txt, font=lock_font, fill=(0, 220, 255))

    return img


def _build_split_overlays(script_data, scene_starts, scene_durations, total_duration):
    split = script_data.get("split_compare") or {}
    title = str(script_data.get("title", "Attraction Myth")).strip()
    myth_text = str(split.get("myth") or f"Assuming '{title}' is just normal kindness").strip()
    reality_text = str(split.get("reality") or "She is actually testing your composure & value.").strip()

    s0_dur = scene_durations[0] if scene_durations else min(4.0, total_duration * 0.25)
    reveal_start = scene_starts[1] if len(scene_starts) >= 2 else s0_dur
    reveal_dur = max(0.3, total_duration - reveal_start)

    clips = [
        _rgba_to_cropped_clip(_render_split_card(myth_text, reality_text, reveal_reality=False), reveal_start)
        .set_start(0.0),
        _rgba_to_cropped_clip(_render_split_card(myth_text, reality_text, reveal_reality=True), reveal_dur)
        .set_start(reveal_start),
    ]
    return clips, []


# ── Format 4: Tactical Body-Language Scanner HUD ──────────────────────────────

def _render_hud_frame(badge_top, badge_bottom=None, show_reticle=True, size=(1080, 1920)):
    img = Image.new("RGBA", size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Top signal tag pill below series banner
    if badge_top:
        f_top = _load_caption_font(30)
        txt = _strip_unsupported_chars(badge_top).upper()
        tw = draw.textlength(txt, font=f_top)
        px1 = (size[0] - tw) / 2 - 28
        px2 = (size[0] + tw) / 2 + 28
        _draw_rounded_rect(draw, (px1, 235, px2, 290), 14, (10, 18, 28, 200))
        draw.rounded_rectangle([px1, 235, px2, 290], radius=14, outline=(0, 220, 255, 200), width=2)
        draw.text(((size[0] - tw) / 2, 245), txt, font=f_top, fill=(0, 225, 255))

    # Subtle target scanner brackets around focal middle frame (non-intrusive)
    if show_reticle:
        rx1, ry1, rx2, ry2 = 210, 360, 870, 960
        arm = 48
        col = (0, 235, 160, 185)
        w = 4
        # Top-left
        draw.line([(rx1, ry1), (rx1 + arm, ry1)], fill=col, width=w)
        draw.line([(rx1, ry1), (rx1, ry1 + arm)], fill=col, width=w)
        # Top-right
        draw.line([(rx2 - arm, ry1), (rx2, ry1)], fill=col, width=w)
        draw.line([(rx2, ry1), (rx2, ry1 + arm)], fill=col, width=w)
        # Bottom-left
        draw.line([(rx1, ry2 - arm), (rx1, ry2)], fill=col, width=w)
        draw.line([(rx1, ry2), (rx1 + arm, ry2)], fill=col, width=w)
        # Bottom-right
        draw.line([(rx2 - arm, ry2), (rx2, ry2)], fill=col, width=w)
        draw.line([(rx2, ry2 - arm), (rx2, ry2)], fill=col, width=w)

    if badge_bottom:
        f_bot = _load_caption_font(32)
        btxt = _strip_unsupported_chars(badge_bottom)
        bw = draw.textlength(btxt, font=f_bot)
        bx1 = (size[0] - bw) / 2 - 30
        bx2 = (size[0] + bw) / 2 + 30
        _draw_rounded_rect(draw, (bx1, 900, bx2, 964), 18, (10, 18, 28, 215))
        draw.rounded_rectangle([bx1, 900, bx2, 964], radius=18, outline=(0, 240, 140, 230), width=2)
        _draw_text_with_shadow(draw, ((size[0] - bw) / 2, 913), btxt, f_bot, (255, 255, 255))

    return img


def _build_hud_overlays(script_data, scene_starts, scene_durations, total_duration):
    title = str(script_data.get("title", "SIGNAL DECODED")).strip()
    hud_badge = str(script_data.get("hud_badge") or f"SIGNAL // {title[:30]}").strip()

    s0_dur = scene_durations[0] if scene_durations else min(4.0, total_duration * 0.25)
    mid_start = scene_starts[1] if len(scene_starts) >= 2 else s0_dur
    late_start = scene_starts[2] if len(scene_starts) >= 3 else mid_start

    clips = []
    # Phase 1: Reticle scanner on opening hook + reveal
    img1 = _render_hud_frame(hud_badge, badge_bottom=None, show_reticle=True)
    clips.append(_rgba_to_cropped_clip(img1, max(0.3, late_start)).set_start(0.0))

    # Phase 2: Actionable verdict + share/comment callout on Scene 3-4
    verdict = str(script_data.get("verdict_badge") or "Send to a bro who needs this!").strip()
    img2 = _render_hud_frame(hud_badge, badge_bottom=verdict, show_reticle=False)
    clips.append(_rgba_to_cropped_clip(img2, max(0.3, total_duration - late_start)).set_start(late_start))

    return clips, []


# ── Public Dispatcher ─────────────────────────────────────────────────────────

SUPPORTED_FORMATS = ("chat_simulator", "countdown_quiz", "myth_vs_reality", "hud_decode")


def build_format_overlays(script_data, scene_starts, scene_durations, total_duration):
    """Build timed visual overlay clips and SFX cue timestamps for the selected format.

    Returns (overlay_clips, sfx_cues). Never raises — degrades gracefully to [].
    """
    if not isinstance(script_data, dict):
        return [], []

    fmt = str(script_data.get("format_type") or "hud_decode").strip().lower()
    try:
        if fmt == "chat_simulator":
            return _build_chat_overlays(script_data, scene_starts, scene_durations, total_duration)
        if fmt == "countdown_quiz":
            return _build_quiz_overlays(script_data, scene_starts, scene_durations, total_duration)
        if fmt == "myth_vs_reality":
            return _build_split_overlays(script_data, scene_starts, scene_durations, total_duration)
        return _build_hud_overlays(script_data, scene_starts, scene_durations, total_duration)
    except Exception as exc:
        print(f"[FormatEngine] Warning rendering format '{fmt}': {exc}")
        return [], []
