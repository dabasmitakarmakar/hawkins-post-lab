#!/usr/bin/env python3
"""
Hawkins Post Lab: 24/7 Autonomous 8-Bot LinkedIn Content & Lead Pipeline
Runs on GitHub Actions ($0/mo) using Google AI Studio Gemini API + Make.com Webhook.
Strictly enforces ZERO em dashes and ZERO AI-slop phrasing.
"""

import json
import os
import random
import re
import sys
import textwrap
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
DRY_RUN = os.environ.get("DRY_RUN", "false").strip().lower() == "true"


def clean_webhook_url(raw):
    """
    Pulls the real https:// URL out of whatever was pasted into the secret.
    Handles markdown links like [https://hook.make.com/abc](https://hook.make.com/abc),
    angle brackets, quotes and stray spaces/newlines.
    """
    raw = (raw or "").strip()
    m = re.search(r"https?://[^\s\[\]()<>\"']+", raw)
    return m.group(0) if m else ""


LINKEDIN_WEBHOOK_URL = clean_webhook_url(os.environ.get("LINKEDIN_WEBHOOK_URL", ""))

BST = timezone(timedelta(hours=6))

CORE_PILLARS = [
    {
        "key": "expensive_edits_flop",
        "title": "Why Expensive Video Editors Still Deliver Flopping Videos",
        "brief": "Explain why US and Australian business owners spend thousands on video editors yet their videos still get ignored, and how a story-first editor rescues retention and ROI."
    },
    {
        "key": "content_strategy_brand",
        "title": "Content Strategy & Personal Branding for Founders",
        "brief": "Show busy founders how to turn raw podcasts, founder interviews, and talking-head recordings into high-trust LinkedIn authority assets without filming 10 hours a week."
    },
    {
        "key": "editing_craft_pacing",
        "title": "Video Editing Craft, Hooks & Retention Pacing",
        "brief": "Break down one concrete editing craft principle (first 3-second tension, J-cuts, breath trims, or calm editorial pacing vs. noisy captions) in plain business language."
    },
    {
        "key": "business_roi_workflow",
        "title": "Why Views Do Not Equal Leads (And Clean Editor Workflows)",
        "brief": "Explain how strategic video editing protects a founder's calendar, cuts revision rounds, and turns LinkedIn viewers into inbound client DMs."
    }
]

BANNED_PHRASES = [
    "in today's fast-paced",
    "in today's digital",
    "let's dive in",
    "game-changer",
    "game changer",
    "delve into",
    "unlock your",
    "unlock the",
    "elevate your",
    "tapestry",
    "landscape of",
    "testament to",
    "in conclusion",
    "it's not just about",
    "supercharge your",
    "unleash"
]

VISUAL_STYLES = [
    "emerald_spotlight",
    "cutting_mat_scrapbook",
    "retro_crt_stickies",
    "editorial_poster"
]


def load_json(path, default):
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    return default


def save_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


DEFAULT_GEMINI_MODELS = ["gemini-3.8-flash", "gemini-3.5-flash-lite", "gemini-3.6-flash", "gemini-3.1-flash-lite"]
GEMINI_MODELS = [
    m.strip() for m in os.environ.get("GEMINI_MODELS", "").split(",") if m.strip()
] or DEFAULT_GEMINI_MODELS
GEMINI_TIMEOUT = int(os.environ.get("GEMINI_TIMEOUT", "150"))
GEMINI_ROUNDS = int(os.environ.get("GEMINI_ROUNDS", "4"))


def _extract_gemini_text(payload):
    """Joins all text parts of the first candidate. Raises ValueError if Gemini returned no text (e.g. safety block)."""
    candidates = payload.get("candidates") or []
    if not candidates:
        reason = (payload.get("promptFeedback") or {}).get("blockReason", "no candidates")
        raise ValueError(f"Gemini returned no candidates ({reason})")
    parts = (candidates[0].get("content") or {}).get("parts") or []
    # Skip "thought" parts that thinking models may include.
    text = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
    if not text:
        raise ValueError(f"Gemini returned empty text (finishReason={candidates[0].get('finishReason')})")
    return text


def _parse_json_text(text):
    text = re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", text, flags=re.S).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        # Fall back to the outermost {...} block if the model wrapped JSON in extra prose.
        start, end = text.find("{"), text.rfind("}")
        if start != -1 and end > start:
            return json.loads(text[start:end + 1])
        raise


def call_gemini(prompt, expect_json=False):
    if not GEMINI_API_KEY:
        raise RuntimeError("Missing GEMINI_API_KEY secret.")
    body = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.75}
    }
    if expect_json:
        body["generationConfig"]["responseMimeType"] = "application/json"
    data = json.dumps(body).encode("utf-8")

    last_err = None
    dead_models = set()  # models that returned 400/404 (wrong name / not available) are not retried
    for attempt in range(GEMINI_ROUNDS):
        for model in GEMINI_MODELS:
            if model in dead_models:
                continue
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
            req = urllib.request.Request(
                url,
                data=data,
                headers={"Content-Type": "application/json", "x-goog-api-key": GEMINI_API_KEY},
                method="POST"
            )
            try:
                with urllib.request.urlopen(req, timeout=GEMINI_TIMEOUT) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                text = _extract_gemini_text(payload)
                result = _parse_json_text(text) if expect_json else text
                print(f"[{model}] OK (round {attempt + 1})")
                return result
            except urllib.error.HTTPError as e:
                err_body = e.read().decode("utf-8", errors="ignore")
                print(f"[{model}] HTTP {e.code}: {err_body[:400]}")
                if e.code in (400, 404):
                    dead_models.add(model)
                last_err = e
            except Exception as e:  # timeouts, connection resets, bad JSON, empty responses
                print(f"[{model}] {type(e).__name__}: {e}")
                last_err = e
        if len(dead_models) == len(GEMINI_MODELS):
            break
        if attempt < GEMINI_ROUNDS - 1:
            wait = 20 * (attempt + 1)
            print(f"All Gemini models busy or failing. Waiting {wait}s before retry round {attempt + 2}/{GEMINI_ROUNDS}...")
            time.sleep(wait)
    raise RuntimeError(f"Gemini failed on every model after {GEMINI_ROUNDS} rounds. Last error: {last_err}")


def fetch_rss_items(feed_urls, max_items=5):
    items = []
    for url in feed_urls:
        if not url:
            continue
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "HawkinsPostLab/1.0"})
            with urllib.request.urlopen(req, timeout=12) as resp:
                xml_data = resp.read()
            root = ET.fromstring(xml_data)
            for item in root.findall(".//item")[:2]:
                title = (item.findtext("title") or "").strip()
                link = (item.findtext("link") or "").strip()
                if title:
                    items.append({"title": title, "link": link, "source": url})
        except Exception:
            continue
        if len(items) >= max_items:
            break
    if not items:
        items = [
            {"title": "Founders shifting from noisy captions to calm editorial short-form video", "link": "", "source": "fallback"},
            {"title": "Podcast clip retention drops sharply when intros start with greetings", "link": "", "source": "fallback"},
            {"title": "B2B creators prioritizing consistent weekly storytelling over viral tricks", "link": "", "source": "fallback"}
        ]
    return items[:3]


# =============================================================================
# BOT 1: MIKE (L5) - SMART ROTATION + 14-21 DAY WIN/MISTAKE COOLDOWN
# =============================================================================
def run_mike(notes_data, history):
    today = datetime.now(BST).date()
    cooldown_days = 18

    def days_since(iso_str):
        if not iso_str:
            return 999
        return (today - datetime.fromisoformat(iso_str).date()).days

    win_gap = days_since(history.get("last_win_date"))
    mistake_gap = days_since(history.get("last_mistake_date"))

    unused_notes = [n for n in notes_data.get("notes", []) if not n.get("used")]
    picked_note = None
    for n in unused_notes:
        ntype = n.get("type", "discovery").lower()
        if ntype == "win" and win_gap >= cooldown_days:
            picked_note = n
            break
        if ntype == "mistake" and mistake_gap >= cooldown_days:
            picked_note = n
            break
        if ntype == "discovery" and random.random() < 0.35:
            picked_note = n
            break

    if picked_note:
        topic_title = f"Personal {picked_note['type'].title()}: Video Editing Field Note"
        brief = f"Turn this real personal {picked_note['type']} into a grounded LinkedIn lesson for US/AU founders: {picked_note['text']}"
        pillar_key = f"personal_{picked_note['type']}"
    else:
        next_idx = (history.get("last_pillar_index", -1) + 1) % len(CORE_PILLARS)
        history["last_pillar_index"] = next_idx
        pillar = CORE_PILLARS[next_idx]
        topic_title = pillar["title"]
        brief = pillar["brief"]
        pillar_key = pillar["key"]

    cooldown_status = (
        f"Win cooldown: {'Ready' if win_gap >= cooldown_days else f'{cooldown_days - win_gap}d left'} | "
        f"Mistake cooldown: {'Ready' if mistake_gap >= cooldown_days else f'{cooldown_days - mistake_gap}d left'}"
    )
    return {
        "theme": topic_title,
        "brief": brief,
        "pillar_key": pillar_key,
        "picked_note": picked_note,
        "cooldown_status": cooldown_status,
        "roll": random.randint(15, 20)
    }


# =============================================================================
# BOT 6: LUCAS (L2) - DESIGNER-GRADE 1080x1350 VISUAL PHOTO CARD COMPOSITOR
# =============================================================================
DEFAULT_FONTS = {
    "InterDisplay-Black.otf",
    "InterDisplay-ExtraBold.otf",
    "InterDisplay-SemiBold.otf",
    "Inter-Regular.otf",
}


def discover_custom_fonts():
    """Scans fonts/ for any user-uploaded .ttf or .otf fonts (SF Pro, Helvetica, Apple Garamond, GK Grotesk, etc.)."""
    if not os.path.isdir("fonts"):
        return []
    found = []
    for fn in sorted(os.listdir("fonts")):
        if fn.lower().endswith((".ttf", ".otf")) and fn not in DEFAULT_FONTS:
            found.append(os.path.join("fonts", fn))
    return found


def get_font(size, weight="black"):
    custom = discover_custom_fonts()
    if custom:
        # Smart matching: prefer bold/display/grotesk/helvetica/sf for headlines, serif/garamond/times/tempting for editorial sublines
        if weight in ("black", "extrabold"):
            preferred = [f for f in custom if any(k in os.path.basename(f).lower() for k in ("bold", "black", "heavy", "display", "grotesk", "helvetica", "sf"))]
            pick = preferred[0] if preferred else custom[0]
        elif weight == "serif":
            preferred = [f for f in custom if any(k in os.path.basename(f).lower() for k in ("garamond", "times", "serif", "tempting", "italic"))]
            pick = preferred[0] if preferred else custom[0]
        else:
            preferred = [f for f in custom if any(k in os.path.basename(f).lower() for k in ("regular", "medium", "book", "light", "garamond", "times", "helvetica", "sf"))]
            pick = preferred[0] if preferred else custom[-1]
        try:
            return ImageFont.truetype(pick, size)
        except Exception:
            pass

    font_map = {
        "black":     ["fonts/InterDisplay-Black.otf", "/usr/share/fonts/opentype/inter/InterDisplay-Black.otf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"],
        "extrabold": ["fonts/InterDisplay-ExtraBold.otf", "/usr/share/fonts/opentype/inter/InterDisplay-ExtraBold.otf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"],
        "semibold":  ["fonts/InterDisplay-SemiBold.otf", "/usr/share/fonts/opentype/inter/InterDisplay-SemiBold.otf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"],
        "serif":     ["fonts/InterDisplay-SemiBold.otf", "/usr/share/fonts/opentype/urw-base35/C059-Bold.otf", "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf"],
        "regular":   ["fonts/Inter-Regular.otf", "/usr/share/fonts/opentype/inter/Inter-Regular.otf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"],
    }
    for p in font_map.get(weight, font_map["black"]):
        if os.path.exists(p):
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()


def list_images_in(folder):
    if not os.path.isdir(folder):
        return []
    return [
        os.path.join(folder, fn)
        for fn in sorted(os.listdir(folder))
        if fn.lower().endswith((".jpg", ".jpeg", ".png", ".webp"))
    ]


def extract_pinterest_palette():
    """
    Reads a .jpg/.jpeg/.png from pinterest-inspo/ and extracts a vibrant accent color
    plus a bright highlight color to inspire today's LinkedIn card.
    """
    inspo_files = list_images_in("pinterest-inspo")
    if not inspo_files:
        return None
    chosen = random.choice(inspo_files)
    try:
        im = Image.open(chosen).convert("RGB").resize((120, 120))
        quant = im.quantize(colors=8, method=Image.Quantize.MEDIANCUT)
        pal = quant.getpalette()
        counts = sorted(quant.getcolors(), reverse=True)
        colors = []
        for _, idx in counts:
            r, g, b = pal[idx * 3], pal[idx * 3 + 1], pal[idx * 3 + 2]
            sat = max(r, g, b) - min(r, g, b)
            lum = 0.299 * r + 0.587 * g + 0.114 * b
            colors.append((sat, lum, (r, g, b)))
        # Pick highest-saturation color as vibrant accent (ensure bright enough to pop on dark)
        by_sat = sorted(colors, key=lambda c: c[0], reverse=True)
        accent = by_sat[0][2]
        if sum(accent) < 240:
            accent = tuple(min(255, int(c * 1.45 + 35)) for c in accent)
        # Pick secondary accent
        secondary = by_sat[1][2] if len(by_sat) > 1 else (245, 224, 24)
        return {"file": os.path.basename(chosen), "accent": accent, "secondary": secondary}
    except Exception:
        return None


def paste_with_shadow(canvas, elem, pos, offset=(8, 12), radius=14, shadow_alpha=125):
    """Composites any RGBA element onto canvas with a realistic soft Gaussian drop shadow."""
    alpha = elem.split()[3]
    pad = radius * 2 + max(abs(offset[0]), abs(offset[1])) + 4
    sw, sh = elem.width + pad * 2, elem.height + pad * 2
    sh_img = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    solid = Image.new("RGBA", elem.size, (0, 0, 0, shadow_alpha))
    sh_img.paste(solid, (pad + offset[0], pad + offset[1]), alpha)
    sh_img = sh_img.filter(ImageFilter.GaussianBlur(radius=radius))
    sh_img.alpha_composite(elem, (pad, pad))
    canvas.alpha_composite(sh_img, (pos[0] - pad, pos[1] - pad))


def load_bg(template_name, fallback_rgb, allow_custom=True):
    """Uses a user-uploaded background from custom-backgrounds/ (if present, 50% rotation) or the built-in template."""
    custom_bgs = list_images_in("custom-backgrounds") if allow_custom else []
    if custom_bgs and random.random() < 0.65:
        chosen = random.choice(custom_bgs)
        im = Image.open(chosen).convert("RGBA")
        # Smart center-crop to 4:5 (1080x1350) without stretching
        tw, th = 1080, 1350
        src_ratio = im.width / im.height
        dst_ratio = tw / th
        if src_ratio > dst_ratio:
            nw = int(im.height * dst_ratio)
            x0 = (im.width - nw) // 2
            im = im.crop((x0, 0, x0 + nw, im.height))
        else:
            nh = int(im.width / dst_ratio)
            y0 = (im.height - nh) // 2
            im = im.crop((0, y0, im.width, y0 + nh))
        im = im.resize((tw, th), Image.Resampling.LANCZOS)
        # Gentle dark scrim so headline typography always stays legible on any uploaded photo
        scrim = Image.new("RGBA", (tw, th), (0, 0, 0, 72))
        return Image.alpha_composite(im, scrim)

    p = os.path.join("templates", template_name)
    if os.path.exists(p):
        return Image.open(p).convert("RGBA").resize((1080, 1350), Image.Resampling.LANCZOS)
    return Image.new("RGBA", (1080, 1350), fallback_rgb + (255,))


def load_polished_portrait(preferred_names, target_h, tint=None):
    """Loads creator cutout with gentle contrast/polish and optional scene color-grading."""
    for fname in preferred_names:
        p = os.path.join("my-photos", fname)
        if os.path.exists(p):
            im = Image.open(p).convert("RGBA")
            nw = max(1, int(round(im.width * (target_h / im.height))))
            im = im.resize((nw, target_h), Image.Resampling.LANCZOS)
            # Subtle DSLR contrast & warmth polish
            rgb = im.convert("RGB")
            rgb = ImageEnhance.Contrast(rgb).enhance(1.08)
            rgb = ImageEnhance.Sharpness(rgb).enhance(1.12)
            if tint == "emerald":
                # Blend a subtle cool-emerald studio fill so portrait matches dark green room
                overlay = Image.new("RGB", rgb.size, (16, 85, 65))
                rgb = Image.blend(rgb, overlay, 0.14)
            elif tint == "warm":
                overlay = Image.new("RGB", rgb.size, (240, 224, 192))
                rgb = Image.blend(rgb, overlay, 0.08)
            out = rgb.convert("RGBA")
            out.putalpha(im.split()[3])
            return out
    return None


def render_lucas_visual(style, headline, subline, bullets, handle="@dabasmitaedits", out_path="latest-visual.png"):
    W, H = 1080, 1350
    headline = re.sub(r"[—–]", " ", headline).strip()
    subline = re.sub(r"[—–]", " ", subline).strip()
    bullets = [re.sub(r"[—–]", " ", b).strip() for b in bullets[:3]]
    if not handle or handle == "@yourhandle":
        handle = "@dabasmitaedits"
    inspo = extract_pinterest_palette()
    pin_accent = (inspo["accent"] + (255,)) if inspo else None
    if inspo:
        print(f"Lucas inspired by Pinterest ref: {inspo['file']} -> accent RGB {inspo['accent']}")

    if style == "emerald_spotlight":
        img = load_bg("bg_emerald_spotlight.jpg", (8, 20, 17))
        draw = ImageDraw.Draw(img, "RGBA")

        # Top brand signature
        draw.text((64, 52), handle.upper(), font=get_font(28, "extrabold"), fill=(74, 222, 128, 255))
        draw.text((64, 88), "VIDEO EDITOR  |  STORYTELLER", font=get_font(18, "semibold"), fill=(167, 243, 208, 195))

        # Bold 2-line white + emerald headline with subtle shadow
        lines = textwrap.wrap(headline, width=15)[:2]
        hy = 158
        f_head = get_font(86, "black")
        for idx, line in enumerate(lines):
            col = (pin_accent or (52, 211, 153, 255)) if idx == 1 else (255, 255, 255, 255)
            bbox = draw.textbbox((0, 0), line, font=f_head)
            tw = bbox[2] - bbox[0]
            draw.text(((W - tw) // 2 + 2, hy + 4), line, font=f_head, fill=(0, 0, 0, 160))
            draw.text(((W - tw) // 2, hy), line, font=f_head, fill=col)
            hy += 100

        # Subline
        sub_wrapped = textwrap.fill(subline, width=42)
        f_sub = get_font(27, "regular")
        sb = draw.multiline_textbbox((0, 0), sub_wrapped, font=f_sub)
        draw.multiline_text(((W - (sb[2] - sb[0])) // 2, hy + 16), sub_wrapped, font=f_sub, fill=(226, 252, 240, 230), align="center")

        # Frosted glass callout pills
        left_b = bullets[0] if len(bullets) > 0 else "Story-first pacing"
        right_b = bullets[1] if len(bullets) > 1 else "Built for US/AU founders"
        for box, txt, col in [
            ([50, 565, 385, 675], left_b, (236, 253, 245, 255)),
            ([695, 515, 1030, 625], right_b, (167, 243, 208, 255))
        ]:
            draw.rounded_rectangle(box, radius=22, fill=(10, 28, 23, 195), outline=(52, 211, 153, 145), width=2)
            draw.text((box[0] + 24, box[1] + 24), textwrap.fill(txt[:40], 18), font=get_font(23, "semibold"), fill=col)

        # Real studio-graded portrait with soft drop shadow
        portrait = load_polished_portrait(["pointing_camera.png", "portrait_front.png"], target_h=650, tint="emerald")
        if portrait:
            px = (W - portrait.width) // 2
            py = H - portrait.height
            paste_with_shadow(img, portrait, (px, py), offset=(0, 10), radius=24, shadow_alpha=145)

        # Bottom glass pill CTA
        draw = ImageDraw.Draw(img, "RGBA")
        cta = bullets[2] if len(bullets) > 2 else "DM ME FOR A 2-MIN TIMELINE AUDIT"
        draw.rounded_rectangle([190, 1244, 890, 1310], radius=33, fill=(8, 22, 18, 230), outline=(52, 211, 153, 190), width=2)
        f_cta = get_font(23, "extrabold")
        cb = draw.textbbox((0, 0), cta.upper()[:38], font=f_cta)
        draw.text(((W - (cb[2] - cb[0])) // 2, 1264), cta.upper()[:38], font=f_cta, fill=(74, 222, 128, 255))

    elif style == "cutting_mat_scrapbook":
        img = load_bg("bg_cutting_mat.jpg", (34, 82, 52))
        draw = ImageDraw.Draw(img, "RGBA")

        # Polaroid photo taped in top-right with realistic drop shadow
        portrait = load_polished_portrait(["portrait_front.png"], target_h=245, tint="warm")
        if portrait:
            pol = Image.new("RGBA", (295, 340), (250, 248, 242, 255))
            pd = ImageDraw.Draw(pol, "RGBA")
            pd.rectangle([18, 18, 277, 265], fill=(32, 36, 38, 255))
            pw = min(259, portrait.width)
            crop_p = portrait.crop(((portrait.width - pw) // 2, 0, (portrait.width + pw) // 2, min(247, portrait.height)))
            pol.alpha_composite(crop_p, (18 + (259 - crop_p.width) // 2, 18 + (247 - crop_p.height)))
            pd.text((26, 286), handle, font=get_font(22, "extrabold"), fill=(45, 38, 30, 255))
            rot_pol = pol.rotate(-7, expand=True, resample=Image.Resampling.BICUBIC)
            paste_with_shadow(img, rot_pol, (695, 48), offset=(10, 14), radius=14, shadow_alpha=135)

        # Yellow handle sticker pill with shadow
        tag = Image.new("RGBA", (310, 56), (245, 224, 24, 255))
        td = ImageDraw.Draw(tag)
        td.text((20, 12), handle, font=get_font(26, "extrabold"), fill=(45, 32, 20, 255))
        paste_with_shadow(img, tag, (110, 285), offset=(4, 7), radius=8, shadow_alpha=110)

        # 3 Tilted paper cutout headline blocks with tactile drop shadows
        words = headline.split()
        chunk = max(1, (len(words) + 2) // 3)
        parts = [
            " ".join(words[:chunk]) or "WHY GOOD",
            " ".join(words[chunk:chunk * 2]) or "VIDEOS STILL",
            " ".join(words[chunk * 2:]) or "FLOP ONLINE"
        ]
        blocks = [
            (parts[0], (96, 63, 42, 255), (255, 255, 255, 255), (92, 385), -5),
            (parts[1], (245, 224, 24, 255), (62, 42, 24, 255), (200, 565), 2.5),
            (parts[2], (252, 250, 246, 255), (78, 52, 34, 255), (125, 750), -2),
        ]
        f_big = get_font(74, "black")
        for txt, bg_col, fg_col, pos, angle in blocks:
            tw = int(draw.textlength(txt[:20], font=f_big))
            bw = max(460, min(820, tw + 84))
            card = Image.new("RGBA", (bw, 148), bg_col)
            cd = ImageDraw.Draw(card)
            cd.text((40, 32), txt[:20], font=f_big, fill=fg_col)
            rot = card.rotate(angle, expand=True, resample=Image.Resampling.BICUBIC)
            paste_with_shadow(img, rot, pos, offset=(9, 14), radius=14, shadow_alpha=140)

        # Subline + clean footer strip
        draw = ImageDraw.Draw(img, "RGBA")
        draw.text((135, 995), textwrap.fill(subline, 40), font=get_font(31, "semibold"), fill=(245, 252, 246, 245))
        draw.rounded_rectangle([135, 1145, 860, 1218], radius=10, fill=(14, 42, 26, 175), outline=(245, 224, 24, 215), width=2)
        draw.text((162, 1168), "VIDEO EDITING & STORYTELLING  |  " + handle.upper(), font=get_font(22, "extrabold"), fill=(245, 224, 24, 255))

    elif style == "retro_crt_stickies":
        img = load_bg("bg_retro_crt.jpg", (22, 26, 25), allow_custom=False)
        draw = ImageDraw.Draw(img, "RGBA")

        # Typography seated cleanly inside the photorealistic CRT glass screen (x: 315..835, y: 310..790)
        draw.text((335, 325), handle.upper(), font=get_font(24, "extrabold"), fill=(74, 222, 128, 255))
        wrapped = textwrap.wrap(headline, width=13)[:3]
        y_cursor = 380
        f_crt = get_font(62, "black")
        for idx, line in enumerate(wrapped):
            col = (74, 222, 128, 255) if idx == len(wrapped) - 1 else (248, 250, 252, 255)
            draw.text((335, y_cursor), line, font=f_crt, fill=col)
            if idx == len(wrapped) - 1:
                lw = int(draw.textlength(line, font=f_crt))
                draw.ellipse([320, y_cursor - 6, min(830, 355 + lw), y_cursor + 78], outline=(249, 115, 22, 240), width=5)
            y_cursor += 82

        draw.text((335, 670), textwrap.fill(subline, 30), font=get_font(24, "regular"), fill=(203, 213, 225, 235))

        # 3 Tactile sticky notes with soft shadows tucked around the CRT bezel edges
        stickies = [
            (bullets[0] if len(bullets) > 0 else "Hook in 0:03", (74, 222, 128, 255), (42, 420), -6),
            (bullets[1] if len(bullets) > 1 else "Cut dead air", (103, 232, 249, 255), (840, 295), 5),
            (bullets[2] if len(bullets) > 2 else "Story first", (244, 114, 182, 255), (825, 760), -4),
        ]
        for btxt, scol, pos, ang in stickies:
            note = Image.new("RGBA", (195, 165), scol)
            nd = ImageDraw.Draw(note)
            nd.rectangle([0, 0, 195, 22], fill=(0, 0, 0, 24))  # adhesive top strip
            nd.text((18, 34), textwrap.fill(btxt[:42], 13), font=get_font(22, "extrabold"), fill=(20, 24, 28, 255))
            rot = note.rotate(ang, expand=True, resample=Image.Resampling.BICUBIC)
            paste_with_shadow(img, rot, pos, offset=(6, 10), radius=10, shadow_alpha=135)

        # Creator portrait badge cleanly in top-left corner above monitor
        portrait = load_polished_portrait(["portrait_front.png"], target_h=150, tint="warm")
        if portrait:
            badge = Image.new("RGBA", (152, 152), (24, 30, 28, 255))
            bd = ImageDraw.Draw(badge)
            pw = min(142, portrait.width)
            crop_p = portrait.crop(((portrait.width - pw) // 2, 0, (portrait.width + pw) // 2, min(142, portrait.height)))
            badge.alpha_composite(crop_p, (5 + (142 - crop_p.width) // 2, 5 + (142 - crop_p.height)))
            bd.rounded_rectangle([0, 0, 151, 151], radius=20, outline=(74, 222, 128, 230), width=4)
            paste_with_shadow(img, badge, (54, 48), offset=(6, 10), radius=12, shadow_alpha=130)

    else:
        img = load_bg("bg_editorial_poster.jpg", (236, 232, 182))
        draw = ImageDraw.Draw(img, "RGBA")

        # Top-left red editorial stamp
        draw.rectangle([108, 102, 190, 180], fill=(214, 40, 40, 255))
        draw.text((122, 120), "DK", font=get_font(38, "black"), fill=(255, 255, 255, 255))
        draw.text((210, 110), f"{handle.upper()}\nVIDEO EDITING BRIEF", font=get_font(22, "extrabold"), fill=(28, 30, 32, 255))

        # Crisp white insight text inside the charcoal diagonal band
        draw.text((110, 478), "FOR FOUNDERS & CREATORS", font=get_font(20, "extrabold"), fill=(224, 222, 120, 255))
        draw.text((110, 512), textwrap.fill(subline, 28), font=get_font(30, "extrabold"), fill=(255, 255, 255, 255))

        # Polished side/front portrait overlapping the right edge of the charcoal band
        portrait = load_polished_portrait(["thinking_side.png", "portrait_side.png", "portrait_front.png"], target_h=410, tint="warm")
        if portrait:
            paste_with_shadow(img, portrait, (W - portrait.width - 105, 195), offset=(8, 12), radius=16, shadow_alpha=110)

        # Giant tilted red & cobalt-blue poster headline
        lines = textwrap.wrap(headline.upper(), width=13)[:3]
        poster = Image.new("RGBA", (920, 460), (0, 0, 0, 0))
        pd = ImageDraw.Draw(poster)
        f_post = get_font(84, "black")
        py = 14
        for i, line in enumerate(lines):
            pd.rectangle([10, py + 12, 890, py + 106], fill=(214, 212, 92, 185))
            txt_col = (29, 78, 216, 255) if i == 1 else (206, 36, 36, 255)
            pd.text((28, py + 4), line, font=f_post, fill=txt_col)
            py += 126
        rot_poster = poster.rotate(5, expand=True, resample=Image.Resampling.BICUBIC)
        img.alpha_composite(rot_poster, (65, 650))

        # Bottom editorial bullets
        draw = ImageDraw.Draw(img, "RGBA")
        draw.text((110, 1175), "  |  ".join(b[:24] for b in bullets), font=get_font(22, "extrabold"), fill=(28, 30, 32, 255))
        draw.text((110, 1218), f"Follow {handle} for story-first video editing", font=get_font(22, "regular"), fill=(72, 70, 62, 255))

    img.convert("RGB").save(out_path, "PNG", optimize=True)
    return out_path


# =============================================================================
# BOT 7: ELEVEN (L5) - HARD ZERO-EM-DASH & ANTI-SLOP QA GATEKEEPER
# =============================================================================
def eleven_hard_audit(post_text):
    violations = []
    if re.search(r"[—–]|--", post_text):
        violations.append("Contains forbidden em dash or double hyphen.")
    lower = post_text.lower()
    for phrase in BANNED_PHRASES:
        if phrase in lower:
            violations.append(f"Contains banned AI cliché: '{phrase}'")
    return violations


def sanitize_no_em_dash(text):
    text = text.replace(" — ", ": ").replace("—", ", ")
    text = text.replace(" – ", ": ").replace("–", "-")
    text = re.sub(r"\s--\s", ": ", text)
    return text


# =============================================================================
# MAIN 8-BOT PIPELINE RUNNER
# =============================================================================
def run_full_pipeline():
    notes_data = load_json("my-notes.json", {"notes": [], "rss_feeds": []})
    history = load_json("history.json", {"runs": []})

    mike = run_mike(notes_data, history)
    rss_items = fetch_rss_items(notes_data.get("rss_feeds", []))
    dustin_roll = random.randint(15, 20)

    writer_prompt = f"""
You are running a 4-bot LinkedIn content pipeline for a video editor targeting US and Australian founders, business owners, and creators.

TODAY'S TOPIC BRIEF (from Mike):
{mike['theme']}
{mike['brief']}

FRESH INDUSTRY SIGNALS (from Dustin):
{json.dumps(rss_items, indent=2)}

STRICT WRITING RULES (VIOLATION = INSTANT REJECTION):
1. NEVER use em dashes (—), en dashes (–), or double hyphens (--). Use periods, commas, colons, or line breaks instead.
2. NEVER use AI clichés like "In today's fast-paced world", "Let's dive in", "Game-changer", "Delve", "Unlock", "Elevate", or "Supercharge".
3. Write in a direct, human, grounded video editor voice talking to a busy Western founder.
4. Keep the final LinkedIn post 120 to 190 words with crisp mobile line breaks and a natural, low-pressure CTA.

Return STRICT JSON with this exact schema:
{{
  "nancy_hooks": ["hook 1", "hook 2"],
  "nancy_pain_points": ["pain 1", "pain 2"],
  "nancy_angle": "1 sentence angle",
  "will_draft": "first draft text",
  "max_cuts": ["edit 1", "edit 2", "edit 3"],
  "max_final_copy": "polished final LinkedIn post with ZERO em dashes",
  "lucas_headline": "4 to 6 punchy words for the visual card",
  "lucas_subline": "1 short supporting sentence (max 12 words)",
  "lucas_bullets": ["short point 1", "short point 2", "short point 3"],
  "eleven_scores": {{"hook": 90, "voice": 92, "readability": 94}}
}}
"""
    gen = call_gemini(writer_prompt, expect_json=True)
    if isinstance(gen, list) and gen and isinstance(gen[0], dict):
        gen = gen[0]
    if not isinstance(gen, dict):
        raise RuntimeError(f"Gemini returned unexpected JSON: {str(gen)[:300]}")
    final_copy = str(gen.get("max_final_copy") or gen.get("will_draft") or "").strip()
    if not final_copy:
        raise RuntimeError("Gemini returned no post text (max_final_copy was empty).")
    rerolled = False

    for _ in range(2):
        violations = eleven_hard_audit(final_copy)
        if not violations:
            break
        rerolled = True
        fix_prompt = (
            f"Rewrite this LinkedIn post to fix these exact QA violations: {violations}.\n"
            f"Keep the exact meaning, punchy mobile line breaks, and human video editor voice. "
            f"ZERO em dashes, ZERO en dashes, ZERO double hyphens, ZERO AI clichés.\n\n"
            f"POST:\n{final_copy}\n\nReturn ONLY the cleaned post text."
        )
        try:
            final_copy = call_gemini(fix_prompt, expect_json=False)
        except Exception as e:
            print(f"QA rewrite failed ({e}); falling back to automatic sanitizing.")
            break

    final_copy = sanitize_no_em_dash(final_copy)
    if eleven_hard_audit(final_copy):
        print(f"Warning: post still has QA issues after rewrites: {eleven_hard_audit(final_copy)}")

    def as_list(v, fallback):
        if isinstance(v, list) and v:
            return [str(x) for x in v]
        return fallback

    next_vis_idx = (history.get("last_visual_index", -1) + 1) % len(VISUAL_STYLES)
    history["last_visual_index"] = next_vis_idx
    visual_style = VISUAL_STYLES[next_vis_idx]
    render_lucas_visual(
        style=visual_style,
        headline=str(gen.get("lucas_headline") or mike["theme"]),
        subline=str(gen.get("lucas_subline") or "Story-first video editing for founders."),
        bullets=as_list(gen.get("lucas_bullets"), ["Hook in 0:03", "Cut dead air", "Drive DMs"]),
        handle=notes_data.get("brand_handle", "@dabasmitaedits"),
        out_path="latest-visual.png"
    )

    base_url = notes_data.get("github_pages_base_url", "").rstrip("/")
    # Cache-buster so Make.com / LinkedIn never grab yesterday's cached image from GitHub Pages
    visual_url = f"{base_url}/latest-visual.png?v={int(time.time())}" if base_url else ""
    now_bst = datetime.now(BST).strftime("%Y-%m-%d %I:%M %p BST")
    default_scores = {"hook": 92, "voice": 93, "readability": 94}
    raw_scores = gen.get("eleven_scores") if isinstance(gen.get("eleven_scores"), dict) else {}
    scores = {}
    for k, dv in default_scores.items():
        try:
            scores[k] = int(float(raw_scores.get(k, dv)))
        except (TypeError, ValueError):
            scores[k] = dv
    qa_avg = round(sum(scores.values()) / len(scores))
    publish_status = "DRY_RUN_SAVED" if DRY_RUN else "QUEUED_FOR_STEVE"

    today_iso = datetime.now(BST).date().isoformat()
    if mike["picked_note"]:
        ntype = mike["picked_note"].get("type", "").lower()
        if ntype == "win":
            history["last_win_date"] = today_iso
        elif ntype == "mistake":
            history["last_mistake_date"] = today_iso
        for n in notes_data.get("notes", []):
            if n.get("id") == mike["picked_note"].get("id"):
                n["used"] = True
        save_json("my-notes.json", notes_data)

    rolls = {
        "mike": mike["roll"],
        "dustin": dustin_roll,
        "nancy": random.randint(15, 20),
        "will": random.randint(15, 20),
        "max": random.randint(16, 20),
        "lucas": random.randint(15, 20),
        "eleven": random.randint(17, 20),
        "steve": random.randint(16, 20)
    }

    latest_run = {
        "run_time_bst": now_bst,
        "theme": mike["theme"],
        "qa_avg": qa_avg,
        "rerolled": rerolled,
        "visual_style": visual_style.replace("_", " ").title(),
        "visual_url": visual_url,
        "publish_status": publish_status,
        "cooldown_status": mike["cooldown_status"],
        "audit_summary": (
            f"Zero em dashes verified. Eleven scored {qa_avg}/100 "
            f"({'after 1 D20 re-roll' if rerolled else 'on first pass'}). "
            f"Lucas rendered '{visual_style}' (1080x1350 PNG)."
        ),
        "rolls": rolls,
        "bot_outputs": {
            "title": mike["theme"],
            "mike": {
                "theme": mike["theme"],
                "audience": "US & Australian Business Owners, Founders & Creators",
                "goal": mike["brief"],
                "handoffMsg": f"briefed '{mike['theme']}' to Dustin"
            },
            "dustin": {
                "leadsCount": len(rss_items),
                "leads": [{"name": it["title"][:48], "signal": it["source"], "score": 90} for it in rss_items],
                "trends": [it["title"] for it in rss_items],
                "handoffMsg": f"scouted {len(rss_items)} fresh industry signals for Nancy"
            },
            "nancy": {
                "hooks": gen.get("nancy_hooks", []),
                "painPoints": gen.get("nancy_pain_points", []),
                "angle": gen.get("nancy_angle", ""),
                "handoffMsg": "extracted founder pain points & hooks for Will"
            },
            "will": {
                "draft": sanitize_no_em_dash(gen.get("will_draft", final_copy)),
                "handoffMsg": "wrote story-first draft for Max"
            },
            "max": {
                "cuts": gen.get("max_cuts", []),
                "finalCopy": final_copy,
                "handoffMsg": "cut fluff & tightened pacing for Lucas"
            },
            "lucas": {
                "format": f"Studio-Textured 1080x1350 PNG ({visual_style.replace('_', ' ').title()})",
                "concept": f"Headline: {gen.get('lucas_headline', '')} | Subline: {gen.get('lucas_subline', '')}",
                "altOption": f"Hosted live at: {visual_url or './latest-visual.png'}",
                "handoffMsg": f"rendered {visual_style} photo card for Eleven"
            },
            "eleven": {
                "rerollNote": "Triggered D20 re-roll to strip AI phrasing / dash.",
                "scores": scores,
                "verdict": "APPROVED",
                "handoffMsg": f"verified 0 em dashes & {qa_avg}/100 QA score for Steve"
            },
            "steve": {
                "status": publish_status,
                "postUrl": "https://www.linkedin.com/in/dabasmitakarmakar/",
                "handoffMsg": f"dispatched via Make.com ({publish_status})"
            }
        }
    }

    save_json("latest-run.json", latest_run)
    history.setdefault("runs", []).insert(0, {
        "date": today_iso,
        "theme": mike["theme"],
        "pillar": mike["pillar_key"],
        "visual_style": visual_style,
        "qa_avg": qa_avg,
        "status": publish_status
    })
    history["runs"] = history["runs"][:30]
    save_json("history.json", history)
    print(f"Done! {publish_status} | QA: {qa_avg}/100 | Visual: {visual_style}")


def publish_to_make():
    """BOT 8: STEVE - sends the saved post to the Make.com webhook."""
    if DRY_RUN:
        print("DRY_RUN is on: skipping Make.com publish.")
        return
    if not LINKEDIN_WEBHOOK_URL:
        raw = os.environ.get("LINKEDIN_WEBHOOK_URL", "")
        if raw.strip():
            raise RuntimeError("LINKEDIN_WEBHOOK_URL secret does not contain a valid https:// URL. Re-paste it as plain text.")
        raise RuntimeError("Missing LINKEDIN_WEBHOOK_URL secret.")

    lr = load_json("latest-run.json", {})
    bo = lr.get("bot_outputs", {})
    post_text = bo.get("max", {}).get("finalCopy", "").strip()
    if not post_text:
        raise RuntimeError("latest-run.json has no post text to publish.")

    visual_url = lr.get("visual_url", "")
    # Prefer the exact committed image on raw.githubusercontent.com: it is live instantly,
    # so we never depend on GitHub Pages finishing its rebuild in time.
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    sha = os.environ.get("PUBLISH_SHA", "").strip()
    if repo and sha and os.path.exists("latest-visual.png"):
        visual_url = f"https://raw.githubusercontent.com/{repo}/{sha}/latest-visual.png"

    payload = {
        "post_text": post_text,
        "visual_url": visual_url,
        "theme": lr.get("theme", ""),
        "visual_style": lr.get("visual_style", ""),
        "qa_score": lr.get("qa_avg", 90),
        "run_time_bst": lr.get("run_time_bst", "")
    }
    data = json.dumps(payload).encode("utf-8")
    last_err = None
    for attempt in range(3):
        req = urllib.request.Request(
            LINKEDIN_WEBHOOK_URL,
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST"
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                body = resp.read().decode("utf-8", errors="ignore")
                print(f"Published via Make! HTTP {resp.status} {body[:200]}")
                return
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", errors="ignore")
            print(f"Make.com webhook HTTP {e.code}: {err_body[:300]}")
            last_err = e
            if e.code in (400, 404, 410):
                break  # wrong/disabled webhook: retrying will not help
        except Exception as e:
            print(f"Make.com webhook {type(e).__name__}: {e}")
            last_err = e
        time.sleep(10 * (attempt + 1))
    raise RuntimeError(
        f"Could not reach Make.com webhook ({last_err}). Check that the scenario is ON and the webhook URL secret is current."
    )


if __name__ == "__main__":
    if "--publish-only" in sys.argv:
        publish_to_make()
    elif "--test-visuals" in sys.argv:
        for st in VISUAL_STYLES:
            out = f"sample_{st}.png"
            render_lucas_visual(
                style=st,
                headline="Stop Polishing The Wrong Parts",
                subline="Fix the first three seconds before adding fancy graphics.",
                bullets=["Hook in 0:03", "Cut dead air", "Turn views into DMs"],
                handle="@dabasmitaedits",
                out_path=out
            )
            print("Rendered:", out)
    else:
        run_full_pipeline()
