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

import re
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
    """Render a compact, dynamic-height dark-mode DM card leaving lower faces visible."""
    img = Image.new("RGBA", size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    card_x1, card_y1 = 90, 165
    card_x2 = 990
    header_h = 74

    # Pre-layout bubbles so the card height fits actual content instead of blocking mid-screen
    msg_font = _load_caption_font(32)
    tag_font = _load_caption_font(20)
    max_bubble_w = 640
    line_h = 38
    layout_rows = []
    cur_y = card_y1 + header_h + 18

    for msg in messages[:visible_count]:
        sender = str(msg.get("sender", "her")).lower()
        text = str(msg.get("text", "")).strip()
        label = str(msg.get("label", "")).strip()
        if not text:
            continue
        lines = _wrap_text(draw, text, msg_font, max_bubble_w - 44)[:2]
        if not lines:
            continue
        text_w = max(draw.textlength(ln, font=msg_font) for ln in lines)
        bubble_w = max(180, min(max_bubble_w, int(text_w) + 46))
        bubble_h = len(lines) * line_h + 24
        label_y = None
        if label:
            label_y = cur_y
            cur_y += 24
        box_y = cur_y
        cur_y += bubble_h + 14
        layout_rows.append((sender, label, label_y, lines, bubble_w, bubble_h, box_y))

    show_verdict = bool(verdict_tag and visible_count >= len(messages))
    card_y2 = min(760, cur_y + (76 if show_verdict else 14))

    _draw_rounded_rect(draw, (card_x1, card_y1, card_x2, card_y2), 28, (15, 22, 30, 205))
    draw.rounded_rectangle([card_x1, card_y1, card_x2, card_y2], radius=28, outline=(0, 220, 255, 115), width=3)

    # Chat header bar
    _draw_rounded_rect(draw, (card_x1, card_y1, card_x2, card_y1 + header_h), 28, (24, 34, 46, 225))
    draw.rectangle([card_x1, card_y1 + header_h - 20, card_x2, card_y1 + header_h], fill=(24, 34, 46, 225))
    draw.line([(card_x1, card_y1 + header_h), (card_x2, card_y1 + header_h)], fill=(45, 60, 78, 255), width=2)

    av_x, av_y = card_x1 + 26, card_y1 + 14
    draw.ellipse([av_x, av_y, av_x + 46, av_y + 46], fill=(0, 190, 220, 255))
    av_font = _load_caption_font(26)
    _draw_text_with_shadow(draw, (av_x + 14, av_y + 8), "S", av_font, (10, 18, 26))

    name_font = _load_caption_font(30)
    sub_font = _load_caption_font(21)
    _draw_text_with_shadow(draw, (av_x + 62, card_y1 + 11), "Her Chat", name_font, (255, 255, 255))
    status_txt = "typing..." if visible_count == 1 else "Seen 11:42 PM"
    status_color = (0, 230, 140) if visible_count == 1 else (160, 180, 200)
    draw.text((av_x + 62, card_y1 + 43), status_txt, font=sub_font, fill=status_color)

    badge_font = _load_caption_font(22)
    badge_text = "DM DECODED"
    bw = draw.textlength(badge_text, font=badge_font)
    _draw_rounded_rect(draw, (card_x2 - bw - 52, card_y1 + 18, card_x2 - 24, card_y1 + 56), 14, (0, 220, 255, 45))
    draw.text((card_x2 - bw - 38, card_y1 + 25), badge_text, font=badge_font, fill=(0, 220, 255))

    for sender, label, label_y, lines, bubble_w, bubble_h, box_y in layout_rows:
        if sender == "her":
            bx1 = card_x1 + 26
            bx2 = bx1 + bubble_w
            bg = (38, 49, 62, 235)
            border = (70, 88, 108, 255)
            tag_col = (180, 200, 220)
        elif sender == "bad_you":
            bx2 = card_x2 - 26
            bx1 = bx2 - bubble_w
            bg = (74, 24, 30, 235)
            border = (255, 82, 82, 255)
            tag_col = (255, 110, 110)
        else:
            bx2 = card_x2 - 26
            bx1 = bx2 - bubble_w
            bg = (12, 68, 56, 235)
            border = (0, 235, 140, 255)
            tag_col = (0, 245, 155)

        if label and label_y is not None:
            lbl_txt = _strip_unsupported_chars(label).upper()
            lx = bx1 + 8 if sender == "her" else max(card_x1 + 26, bx2 - draw.textlength(lbl_txt, font=tag_font) - 6)
            draw.text((lx, label_y), lbl_txt, font=tag_font, fill=tag_col)

        _draw_rounded_rect(draw, (bx1, box_y, bx2, box_y + bubble_h), 20, bg)
        draw.rounded_rectangle([bx1, box_y, bx2, box_y + bubble_h], radius=20, outline=border, width=2)

        ty = box_y + 11
        for ln in lines:
            _draw_text_with_shadow(draw, (bx1 + 22, ty), ln, msg_font, (255, 255, 255))
            ty += line_h

    if show_verdict:
        v_font = _load_caption_font(28)
        v_txt = _strip_unsupported_chars(verdict_tag)
        vw = draw.textlength(v_txt, font=v_font)
        vx1 = (size[0] - vw) / 2 - 26
        vx2 = (size[0] + vw) / 2 + 26
        _draw_rounded_rect(draw, (vx1, card_y2 - 64, vx2, card_y2 - 14), 16, (0, 220, 255, 230))
        draw.text(((size[0] - vw) / 2, card_y2 - 55), v_txt, font=v_font, fill=(10, 16, 24))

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
    """Render split top-question pill + bottom A/B/timer card so faces in y=275..845 stay 100% open."""
    img = Image.new("RGBA", size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Top header pill: badge + question (y=160..280)
    hx1, hy1, hx2 = 75, 160, 1005
    q_font = _load_caption_font(34)
    q_lines = _wrap_text(draw, question, q_font, 860)[:2]
    hy2 = hy1 + 64 + len(q_lines) * 40
    _draw_rounded_rect(draw, (hx1, hy1, hx2, hy2), 24, (14, 18, 28, 205))
    draw.rounded_rectangle([hx1, hy1, hx2, hy2], radius=24, outline=(0, 220, 255, 140), width=2)

    tag_font = _load_caption_font(22)
    tag_txt = "3-SECOND PSYCHOLOGY TEST" if revealed_answer is None else "VERDICT REVEALED"
    tag_bg = (255, 184, 0) if revealed_answer is None else (0, 235, 140)
    tw = draw.textlength(tag_txt, font=tag_font)
    _draw_rounded_rect(draw, ((size[0] - tw) / 2 - 20, hy1 + 12, (size[0] + tw) / 2 + 20, hy1 + 44), 12, tag_bg)
    draw.text(((size[0] - tw) / 2, hy1 + 17), tag_txt, font=tag_font, fill=(10, 14, 22))

    qy = hy1 + 52
    for ln in q_lines:
        lw = draw.textlength(ln, font=q_font)
        _draw_text_with_shadow(draw, ((size[0] - lw) / 2, qy), ln, q_font, (255, 255, 255))
        qy += 40

    # Bottom options & countdown card (y=880..1165 — clears CTA up to 864 and subtitles at 1200+)
    card_x1, card_y1 = 80, 880
    card_x2, card_y2 = 1000, 1165
    _draw_rounded_rect(draw, (card_x1, card_y1, card_x2, card_y2), 26, (14, 18, 28, 205))
    draw.rounded_rectangle([card_x1, card_y1, card_x2, card_y2], radius=26, outline=(0, 220, 255, 140), width=3)

    opt_font = _load_caption_font(30)
    badge_font = _load_caption_font(28)

    def _draw_option(letter, opt_text, box_y1):
        box_y2 = box_y1 + 88
        is_winner = (revealed_answer == letter)
        is_loser = (revealed_answer is not None and revealed_answer != letter)

        if is_winner:
            fill = (12, 82, 54, 235)
            outline = (0, 240, 140, 255)
            badge_fill = (0, 240, 140, 255)
            badge_txt_col = (10, 18, 22)
        elif is_loser:
            fill = (55, 22, 26, 200)
            outline = (220, 70, 70, 200)
            badge_fill = (220, 70, 70, 255)
            badge_txt_col = (255, 255, 255)
        else:
            fill = (28, 36, 52, 225)
            outline = (90, 120, 160, 220)
            badge_fill = (0, 220, 255, 255)
            badge_txt_col = (10, 18, 22)

        _draw_rounded_rect(draw, (card_x1 + 30, box_y1, card_x2 - 30, box_y2), 18, fill)
        draw.rounded_rectangle([card_x1 + 30, box_y1, card_x2 - 30, box_y2], radius=18, outline=outline, width=2)

        cx1, cy1 = card_x1 + 48, box_y1 + 19
        _draw_rounded_rect(draw, (cx1, cy1, cx1 + 50, cy1 + 50), 12, badge_fill)
        lw = draw.textlength(letter, font=badge_font)
        draw.text((cx1 + (50 - lw) / 2, cy1 + 9), letter, font=badge_font, fill=badge_txt_col)

        o_lines = _wrap_text(draw, opt_text, opt_font, 710)[:2]
        oy = box_y1 + (26 if len(o_lines) == 1 else 10)
        for oln in o_lines:
            _draw_text_with_shadow(draw, (cx1 + 70, oy), oln, opt_font, (255, 255, 255))
            oy += 34

    _draw_option("A", opt_a, card_y1 + 18)
    _draw_option("B", opt_b, card_y1 + 116)

    footer_y = card_y1 + 214
    if countdown_val is not None and revealed_answer is None:
        bar_x1, bar_x2 = card_x1 + 36, card_x2 - 36
        bar_w = bar_x2 - bar_x1
        frac = max(0.15, countdown_val / 3.0)
        _draw_rounded_rect(draw, (bar_x1, footer_y + 4, bar_x2, footer_y + 22), 9, (40, 48, 64, 255))
        _draw_rounded_rect(draw, (bar_x1, footer_y + 4, bar_x1 + int(bar_w * frac), footer_y + 22), 9, (255, 190, 0, 255))
        cd_font = _load_caption_font(26)
        cd_txt = f"GUESS NOW: {countdown_val}..."
        cw = draw.textlength(cd_txt, font=cd_font)
        _draw_text_with_shadow(draw, ((size[0] - cw) / 2, footer_y + 30), cd_txt, cd_font, (255, 210, 60))
    elif revealed_answer is not None:
        cta_font = _load_caption_font(26)
        cta_txt = f"Answer is {revealed_answer}! Did you guess right? Comment A or B"
        cw = draw.textlength(cta_txt, font=cta_font)
        _draw_text_with_shadow(draw, ((size[0] - cw) / 2, footer_y + 18), cta_txt, cta_font, (0, 240, 140))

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
    """Render compact framing strips at top (y=165..325) & bottom (y=920..1125) so faces stay unobstructed."""
    img = Image.new("RGBA", size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    x1, x2 = 85, 995
    lbl_font = _load_caption_font(25)
    body_font = _load_caption_font(36)

    # Top Strip: Myth (Red)
    m_y1, m_y2 = 165, 325
    _draw_rounded_rect(draw, (x1, m_y1, x2, m_y2), 24, (54, 18, 22, 205))
    draw.rounded_rectangle([x1, m_y1, x2, m_y2], radius=24, outline=(255, 85, 85, 245), width=3)
    draw.text((x1 + 30, m_y1 + 18), "WHAT MOST GUYS THINK", font=lbl_font, fill=(255, 115, 115))
    m_lines = _wrap_text(draw, myth_text, body_font, 840)[:2]
    my = m_y1 + 58
    for ln in m_lines:
        _draw_text_with_shadow(draw, (x1 + 30, my), ln, body_font, (255, 255, 255))
        my += 44

    # Bottom Strip: Reality (Cyan, positioned cleanly below face center and above subtitles)
    r_y1, r_y2 = 930, 1120
    if reveal_reality:
        _draw_rounded_rect(draw, (x1, r_y1, x2, r_y2), 24, (12, 46, 56, 220))
        draw.rounded_rectangle([x1, r_y1, x2, r_y2], radius=24, outline=(0, 230, 255, 255), width=3)
        draw.text((x1 + 30, r_y1 + 18), "PSYCHOLOGICAL REALITY", font=lbl_font, fill=(0, 235, 255))
        r_lines = _wrap_text(draw, reality_text, body_font, 840)[:2]
        ry = r_y1 + 58
        for ln in r_lines:
            _draw_text_with_shadow(draw, (x1 + 30, ry), ln, body_font, (255, 255, 255))
            ry += 44
    else:
        _draw_rounded_rect(draw, (x1, r_y1, x2, r_y2), 24, (20, 24, 34, 185))
        draw.rounded_rectangle([x1, r_y1, x2, r_y2], radius=24, outline=(120, 140, 170, 160), width=2)
        lock_font = _load_caption_font(34)
        lock_txt = "DECODING REALITY..."
        lw = draw.textlength(lock_txt, font=lock_font)
        draw.text(((size[0] - lw) / 2, (r_y1 + r_y2) / 2 - 19), lock_txt, font=lock_font, fill=(0, 220, 255))

    return img


def _build_split_overlays(script_data, scene_starts, scene_durations, total_duration):
    split = script_data.get("split_compare") or {}
    title = str(script_data.get("title", "Attraction Myth")).strip()
    myth_text = str(split.get("myth") or f"Assuming '{title}' is just normal kindness").strip()
    reality_text = str(split.get("reality") or "She is actually testing your composure & value.").strip()

    s0_dur = scene_durations[0] if scene_durations else min(4.0, total_duration * 0.25)
    reveal_start = min(max(0.3, total_duration - 0.35), scene_starts[1] if len(scene_starts) >= 2 else s0_dur)
    reveal_dur = max(0.3, total_duration - reveal_start)

    clips = [
        _rgba_to_cropped_clip(_render_split_card(myth_text, reality_text, reveal_reality=False), reveal_start)
        .set_start(0.0),
        _rgba_to_cropped_clip(_render_split_card(myth_text, reality_text, reveal_reality=True), reveal_dur)
        .set_start(reveal_start),
    ]
    return clips, []


# ── Format 4: Tactical Body-Language Scanner HUD ──────────────────────────────

def _render_hud_frame(badge_top, badge_bottom=None, show_reticle=False, size=(1080, 1920)):
    img = Image.new("RGBA", size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Top signal tag pill — positioned cleanly below banner (only emitted after Scene 1 hook ends)
    if badge_top:
        f_top = _load_caption_font(28)
        txt = _strip_unsupported_chars(badge_top).upper()
        tw = draw.textlength(txt, font=f_top)
        px1 = (size[0] - tw) / 2 - 26
        px2 = (size[0] + tw) / 2 + 26
        _draw_rounded_rect(draw, (px1, 168, px2, 218), 14, (10, 18, 28, 195))
        draw.rounded_rectangle([px1, 168, px2, 218], radius=14, outline=(0, 220, 255, 200), width=2)
        draw.text(((size[0] - tw) / 2, 177), txt, font=f_top, fill=(0, 225, 255))

    if badge_bottom:
        f_bot = _load_caption_font(30)
        btxt = _strip_unsupported_chars(badge_bottom)
        bw = draw.textlength(btxt, font=f_bot)
        bx1 = (size[0] - bw) / 2 - 28
        bx2 = (size[0] + bw) / 2 + 28
        _draw_rounded_rect(draw, (bx1, 1020, bx2, 1078), 18, (10, 18, 28, 210))
        draw.rounded_rectangle([bx1, 1020, bx2, 1078], radius=18, outline=(0, 240, 140, 230), width=2)
        _draw_text_with_shadow(draw, ((size[0] - bw) / 2, 1031), btxt, f_bot, (255, 255, 255))

    return img


def _build_hud_overlays(script_data, scene_starts, scene_durations, total_duration):
    title = str(script_data.get("title", "SIGNAL DECODED")).strip()
    hud_badge = str(script_data.get("hud_badge") or f"SIGNAL // {title[:30]}").strip()

    s0_dur = scene_durations[0] if scene_durations else min(4.0, total_duration * 0.25)
    hook_end = min(2.0, s0_dur * 0.45)
    mid_start = scene_starts[1] if len(scene_starts) >= 2 else s0_dur
    late_start = min(max(hook_end + 0.3, total_duration - 0.35), scene_starts[2] if len(scene_starts) >= 3 else mid_start)

    clips = []
    # Never draw SIGNAL pill during Scene 1 hook_overlay (prevents colliding text)
    if late_start > hook_end + 0.25:
        img1 = _render_hud_frame(hud_badge, badge_bottom=None, show_reticle=False)
        clips.append(_rgba_to_cropped_clip(img1, late_start - hook_end).set_start(hook_end))

    verdict = str(script_data.get("verdict_badge") or "Send to a bro who needs this!").strip()
    if total_duration > late_start + 0.25:
        img2 = _render_hud_frame(hud_badge, badge_bottom=verdict, show_reticle=False)
        clips.append(_rgba_to_cropped_clip(img2, total_duration - late_start).set_start(late_start))

    return clips, []


# ── Format 5: Attraction / Red-Flag Score Meter Gauge ──────────────────────

def _meter_color(pct, mode="drop"):
    """Return dynamic RGB accent based on percentage and drop/rise direction."""
    if mode == "rise":
        if pct >= 70:
            return (0, 235, 140)
        if pct >= 40:
            return (255, 195, 0)
        return (255, 82, 82)
    # Default drop mode (high green -> warning amber -> danger red)
    if pct >= 65:
        return (0, 235, 140)
    if pct >= 38:
        return (255, 195, 0)
    return (255, 78, 78)


def _render_meter_card(title, pct, stage_label, mode="drop", footer_cta="", size=(1080, 1920)):
    """Render a compact lower HUD Attraction / Red-Flag Meter bar so upper faces stay 100% visible."""
    img = Image.new("RGBA", size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    card_x1, card_y1 = 85, 920
    card_x2, card_y2 = 995, 1130
    accent = _meter_color(pct, mode=mode)

    _draw_rounded_rect(draw, (card_x1, card_y1, card_x2, card_y2), 26, (14, 18, 28, 210))
    draw.rounded_rectangle([card_x1, card_y1, card_x2, card_y2], radius=26, outline=accent + (210,), width=3)

    # Top row: tag left + big percentage right
    tag_font = _load_caption_font(24)
    tag_txt = _strip_unsupported_chars(title).upper()[:28]
    tw = draw.textlength(tag_txt, font=tag_font)
    _draw_rounded_rect(draw, (card_x1 + 28, card_y1 + 20, card_x1 + 60 + tw, card_y1 + 58), 12, accent + (45,))
    draw.text((card_x1 + 44, card_y1 + 27), tag_txt, font=tag_font, fill=accent)

    pct_font = _load_caption_font(56)
    pct_txt = f"{int(pct)}%"
    pw = draw.textlength(pct_txt, font=pct_font)
    _draw_text_with_shadow(draw, (card_x2 - pw - 34, card_y1 + 12), pct_txt, pct_font, accent)

    # Gauge bar
    bx1, bx2 = card_x1 + 30, card_x2 - 30
    by1, by2 = card_y1 + 84, card_y1 + 114
    _draw_rounded_rect(draw, (bx1, by1, bx2, by2), 15, (34, 42, 58, 255))
    fill_w = max(24, int((bx2 - bx1) * max(0.05, min(1.0, pct / 100.0))))
    _draw_rounded_rect(draw, (bx1, by1, bx1 + fill_w, by2), 15, accent + (255,))

    # Stage label
    lbl_font = _load_caption_font(32)
    lbl_lines = _wrap_text(draw, stage_label, lbl_font, 850)[:1]
    if lbl_lines:
        lw = draw.textlength(lbl_lines[0], font=lbl_font)
        _draw_text_with_shadow(draw, ((size[0] - lw) / 2, card_y1 + 128), lbl_lines[0], lbl_font, (255, 255, 255))

    if footer_cta:
        f_font = _load_caption_font(24)
        ftxt = _strip_unsupported_chars(footer_cta)
        fw = draw.textlength(ftxt, font=f_font)
        draw.text(((size[0] - fw) / 2, card_y2 - 36), ftxt, font=f_font, fill=(180, 210, 235))

    return img


def _build_meter_overlays(script_data, scene_starts, scene_durations, total_duration, end_cap=None):
    meter = script_data.get("meter_data") or {}
    title = str(meter.get("title") or "ATTRACTION METER").strip()
    mode = str(meter.get("mode") or "drop").strip().lower()
    if mode not in {"drop", "rise"}:
        mode = "drop"
    try:
        start_pct = int(meter.get("start_pct", 85 if mode == "drop" else 20))
        end_pct = int(meter.get("end_pct", 18 if mode == "drop" else 92))
    except (ValueError, TypeError):
        start_pct, end_pct = (85, 18) if mode == "drop" else (20, 92)

    mid_pct = int((start_pct + end_pct) / 2)
    start_lbl = str(meter.get("start_label") or "First Impression").strip()
    mid_lbl = str(meter.get("mid_label") or "When You Make This Mistake...").strip()
    end_lbl = str(meter.get("end_label") or "Final Attraction Score").strip()
    footer = str(script_data.get("verdict_badge") or "Save this before texting next time!").strip()

    limit_t = end_cap if end_cap is not None else total_duration
    s0_end = min(limit_t, scene_starts[1] if len(scene_starts) >= 2 else total_duration * 0.3)
    s1_end = min(limit_t, scene_starts[2] if len(scene_starts) >= 3 else total_duration * 0.6)

    clips = []
    sfx_cues = []
    if s0_end > 0.15:
        img1 = _render_meter_card(title, start_pct, start_lbl, mode=mode)
        clips.append(_rgba_to_cropped_clip(img1, s0_end).set_start(0.0))
    if s1_end > s0_end + 0.15:
        img2 = _render_meter_card(title, mid_pct, mid_lbl, mode=mode)
        clips.append(_rgba_to_cropped_clip(img2, s1_end - s0_end).set_start(s0_end))
        sfx_cues.append(s0_end)
    if limit_t > s1_end + 0.15:
        img3 = _render_meter_card(title, end_pct, end_lbl, mode=mode, footer_cta=footer)
        clips.append(_rgba_to_cropped_clip(img3, limit_t - s1_end).set_start(s1_end))
        sfx_cues.append(s1_end)

    return clips, sfx_cues


# ── High-Save 3-Rule Cheat Sheet Rapid Finale Card ────────────────────────────

def _render_cheat_sheet_card(items, size=(1080, 1920)):
    """Render a crisp 3-rule save-bait checklist card for the final ~1.8 seconds."""
    img = Image.new("RGBA", size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    card_x1, card_y1 = 90, 240
    card_x2, card_y2 = 990, 705
    _draw_rounded_rect(draw, (card_x1, card_y1, card_x2, card_y2), 30, (12, 20, 30, 240))
    draw.rounded_rectangle([card_x1, card_y1, card_x2, card_y2], radius=30, outline=(0, 240, 140, 245), width=3)

    hdr_font = _load_caption_font(28)
    hdr_txt = "SAVE THIS 3-RULE CHEAT SHEET"
    hw = draw.textlength(hdr_txt, font=hdr_font)
    _draw_rounded_rect(draw, ((size[0] - hw) / 2 - 26, card_y1 + 24, (size[0] + hw) / 2 + 26, card_y1 + 70), 14, (0, 240, 140, 255))
    draw.text(((size[0] - hw) / 2, card_y1 + 32), hdr_txt, font=hdr_font, fill=(10, 18, 24))

    row_font = _load_caption_font(36)
    num_font = _load_caption_font(30)
    cur_y = card_y1 + 104
    for idx, item in enumerate(items[:3], start=1):
        clean_item = re.sub(r"^\d+[\).\s]+", "", _strip_unsupported_chars(item)).strip()
        if not clean_item:
            continue
        _draw_rounded_rect(draw, (card_x1 + 36, cur_y, card_x2 - 36, cur_y + 94), 20, (24, 34, 48, 240))
        # Number badge
        _draw_rounded_rect(draw, (card_x1 + 54, cur_y + 20, card_x1 + 108, cur_y + 74), 14, (0, 220, 255, 255))
        nw = draw.textlength(str(idx), font=num_font)
        draw.text((card_x1 + 54 + (54 - nw) / 2, cur_y + 28), str(idx), font=num_font, fill=(10, 18, 24))

        lines = _wrap_text(draw, clean_item, row_font, 690)[:2]
        ry = cur_y + (26 if len(lines) == 1 else 10)
        for ln in lines:
            _draw_text_with_shadow(draw, (card_x1 + 128, ry), ln, row_font, (255, 255, 255))
            ry += 40
        cur_y += 110

    return img


# ── Public Dispatcher ─────────────────────────────────────────────────────────

SUPPORTED_FORMATS = (
    "chat_simulator",
    "countdown_quiz",
    "myth_vs_reality",
    "hud_decode",
    "meter_gauge",
)


def build_format_overlays(script_data, scene_starts, scene_durations, total_duration):
    """Build timed visual overlay clips and SFX cue timestamps for the selected format.

    Returns (overlay_clips, sfx_cues). Never raises — degrades gracefully to [].
    """
    if not isinstance(script_data, dict):
        return [], []

    fmt = str(script_data.get("format_type") or "hud_decode").strip().lower()
    if fmt == "classic_clean":
        return [], []
    cheat_items = [str(x).strip() for x in (script_data.get("cheat_sheet") or []) if str(x).strip()]
    use_cheat = (
        len(cheat_items) >= 2
        and fmt in {"hud_decode", "meter_gauge", "myth_vs_reality"}
        and total_duration >= 3.5
    )
    cheat_dur = min(1.85, (scene_durations[-1] * 0.65) if scene_durations else 1.8) if use_cheat else 0.0
    end_cap = max(1.0, total_duration - cheat_dur) if use_cheat else total_duration

    try:
        if fmt == "chat_simulator":
            return _build_chat_overlays(script_data, scene_starts, scene_durations, total_duration)
        if fmt == "countdown_quiz":
            return _build_quiz_overlays(script_data, scene_starts, scene_durations, total_duration)
        if fmt == "myth_vs_reality":
            clips, cues = _build_split_overlays(script_data, scene_starts, scene_durations, end_cap)
        elif fmt == "meter_gauge":
            clips, cues = _build_meter_overlays(script_data, scene_starts, scene_durations, total_duration, end_cap=end_cap)
        else:
            clips, cues = _build_hud_overlays(script_data, scene_starts, scene_durations, end_cap)

        if use_cheat and cheat_dur > 0.35:
            cheat_img = _render_cheat_sheet_card(cheat_items)
            clips.append(_rgba_to_cropped_clip(cheat_img, cheat_dur).set_start(end_cap))
            cues.append(end_cap)

        return clips, cues
    except Exception as exc:
        print(f"[FormatEngine] Warning rendering format '{fmt}': {exc}")
        return [], []
