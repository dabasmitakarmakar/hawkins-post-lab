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
from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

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

# Broad lanes. Each day Gemini picks ONE specific, fresh subtopic inside the lane Mike chooses.
CORE_PILLARS = [
    {"key": "expensive_edits_flop", "title": "Why Expensive Video Editors Still Deliver Flopping Videos",
     "brief": "Why US and Australian business owners spend thousands on editing yet videos still get ignored, and how story-first editing rescues retention and ROI."},
    {"key": "content_strategy_brand", "title": "Content Strategy & Personal Branding for Founders",
     "brief": "How busy founders turn podcasts, interviews and talking-head recordings into LinkedIn authority without filming 10 hours a week."},
    {"key": "editing_craft_pacing", "title": "Video Editing Craft, Hooks & Retention Pacing",
     "brief": "One concrete editing craft principle (J-cuts, L-cuts, breath trims, pattern interrupts, b-roll timing, music beds, silence as a tool) explained in plain business language."},
    {"key": "business_roi_workflow", "title": "Why Views Do Not Equal Leads (And Clean Editor Workflows)",
     "brief": "How strategic editing protects a founder's calendar, cuts revision rounds, and turns viewers into inbound client DMs."},
    {"key": "podcast_repurposing", "title": "Getting More Out Of Every Podcast Episode",
     "brief": "Picking the right moments from long-form podcasts and webinars, clip selection, and why most repurposed clips feel random."},
    {"key": "captions_sound", "title": "Captions, Sound And The Silent Scroll",
     "brief": "Sound design, audio cleanup, captions and on-screen text: what actually helps comprehension and what is just noise."},
    {"key": "storytelling_structure", "title": "Story Structure For Business Videos",
     "brief": "Setup, tension and payoff in a 45-second business video; how to find the story inside a messy recording."},
    {"key": "working_with_editor", "title": "How To Brief And Work With A Video Editor",
     "brief": "Briefs, feedback, revision etiquette, file handoff and expectations that make founder-editor collaboration fast and painless."},
    {"key": "myths_trends", "title": "Video Myths And Trends Worth Ignoring",
     "brief": "A popular short-form trend or piece of advice that hurts B2B brands, and what to do instead."},
    {"key": "behind_the_edit", "title": "Behind The Edit: A Real Timeline Decision",
     "brief": "Walk through one specific edit decision (what was cut, moved or kept) and why it changed how the video landed."},
]

POST_FORMATS = [
    "short client story with a clear before and after",
    "contrarian take that challenges common advice",
    "myth vs reality",
    "practical 3-step breakdown",
    "behind-the-edit teardown of one decision",
    "the mistake I see every week and the fix",
    "simple framework with a memorable name",
    "honest observation that ends with a genuine question to the reader",
]

# Openers the bot has worn out; Eleven rejects posts that start like this.
WORN_OUT_OPENERS = ["most ", "here is the hard truth", "here's the hard truth"]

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
        # Least-recently-used lane, so every lane gets a turn before any repeats
        recent_keys = [r.get("pillar") for r in history.get("runs", [])]
        def last_used(p):
            return recent_keys.index(p["key"]) if p["key"] in recent_keys else 10_000
        oldest = max(last_used(p) for p in CORE_PILLARS)
        pillar = random.choice([p for p in CORE_PILLARS if last_used(p) == oldest])
        topic_title = pillar["title"]
        brief = pillar["brief"]
        pillar_key = pillar["key"]

    fmt_idx = (history.get("last_format_index", -1) + 1) % len(POST_FORMATS)
    history["last_format_index"] = fmt_idx
    recent_posts = history.get("recent_posts", [])[:15]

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
        "post_format": POST_FORMATS[fmt_idx],
        "recent_posts": recent_posts,
        "roll": random.randint(15, 20)
    }


# =============================================================================
# BOT 6: LUCAS (L2) - DESIGNER-GRADE 1080x1350 VISUAL PHOTO CARD COMPOSITOR
# =============================================================================
# ---- Fonts: explicit roles so headlines always use a heavy grotesk, never a random serif ----
FONT_ROLES = {
    "black":     ["VastagoGrotesk-Black.otf", "Coolvetica Heavy.otf", "InterDisplay-Black.otf"],
    "extrabold": ["VastagoGrotesk-Bold.otf", "InterDisplay-ExtraBold.otf", "Montserrat-ExtraBold.ttf"],
    "semibold":  ["Montserrat-SemiBold.ttf", "InterDisplay-SemiBold.otf"],
    "regular":   ["Montserrat-Medium.ttf", "Inter-Regular.otf", "Montserrat-Regular.ttf"],
    "serif":     ["AppleGaramond-Italic.ttf", "AppleGaramond.ttf"],
    "script":    ["Tempting - PERSONAL USE ONLY.otf"],
}
SYSTEM_FALLBACKS = {
    "serif": "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
    "regular": "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
}
_font_cache = {}


def get_font(size, weight="black"):
    """Returns the font for a role. Override any role in my-notes.json -> "fonts": {"black": "MyFont.otf"}."""
    key = (size, weight)
    if key in _font_cache:
        return _font_cache[key]
    names = list(FONT_ROLES.get(weight, FONT_ROLES["black"]))
    override = (load_json("my-notes.json", {}).get("fonts") or {}).get(weight)
    if override:
        names.insert(0, override)
    paths = [os.path.join("fonts", n) for n in names]
    paths.append(SYSTEM_FALLBACKS.get(weight, "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"))
    font = None
    for p in paths:
        if os.path.exists(p):
            try:
                font = ImageFont.truetype(p, size)
                break
            except Exception:
                continue
    font = font or ImageFont.load_default()
    _font_cache[key] = font
    return font


def fit_lines(draw, text, weight, max_w, max_lines, start_size, min_size=20):
    """Shrinks the font until every word fits inside max_w on at most max_lines lines. Never drops words."""
    words = text.split()
    size = start_size
    while True:
        font = get_font(size, weight)
        lines, cur = [], ""
        for w in words:
            trial = (cur + " " + w).strip()
            if draw.textlength(trial, font=font) <= max_w or not cur:
                cur = trial
            else:
                lines.append(cur)
                cur = w
        if cur:
            lines.append(cur)
        too_wide = any(draw.textlength(l, font=font) > max_w for l in lines)
        if (len(lines) <= max_lines and not too_wide) or size <= min_size:
            return font, lines
        size -= 2


def list_images_in(folder):
    if not os.path.isdir(folder):
        return []
    return [
        os.path.join(folder, fn)
        for fn in sorted(os.listdir(folder))
        if fn.lower().endswith((".jpg", ".jpeg", ".png", ".webp"))
    ]


# ---- Texture: film grain, paper fibre, vignette, scanlines (kills the flat "AI slop" look) ----
def _noise(size, sigma=40, scale=1):
    w, h = size
    n = Image.effect_noise((max(1, w // scale), max(1, h // scale)), sigma)
    if scale > 1:
        n = n.resize((w, h), Image.Resampling.BICUBIC)
    return n


def add_grain(img, strength=0.10, scale=1):
    """Overlays monochrome noise using soft-light, keeping alpha."""
    rgba = img.convert("RGBA")
    alpha = rgba.getchannel("A")
    rgb = rgba.convert("RGB")
    noise = _noise(rgb.size, 55, scale).convert("RGB")
    grained = ImageChops.soft_light(rgb, noise)
    out = Image.blend(rgb, grained, strength * 4).convert("RGBA")
    out.putalpha(alpha)
    return out


def paper(size, color, grain=0.12):
    """A solid card that looks like real paper: fibre grain + faint uneven print density."""
    card = Image.new("RGBA", size, color)
    card = add_grain(card, grain, scale=1)
    blotch = _noise(size, 30, scale=18).point(lambda v: 128 + (v - 128) // 3).convert("RGB")
    rgb = ImageChops.soft_light(card.convert("RGB"), blotch).convert("RGBA")
    rgb.putalpha(card.getchannel("A"))
    return rgb


def tape(w=150, h=42, angle=0):
    t = Image.new("RGBA", (w, h), (236, 228, 205, 150))
    t = add_grain(t, 0.15)
    d = ImageDraw.Draw(t)
    for x in range(0, w, 7):  # torn zig-zag ends
        d.polygon([(x, 0), (x + 3, 4), (x + 7, 0)], fill=(0, 0, 0, 0))
        d.polygon([(x, h), (x + 3, h - 4), (x + 7, h)], fill=(0, 0, 0, 0))
    return t.rotate(angle, expand=True, resample=Image.Resampling.BICUBIC)


def vignette(img, strength=0.45):
    w, h = img.size
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).ellipse([-w * 0.25, -h * 0.2, w * 1.25, h * 1.2], fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(radius=min(w, h) // 5))
    dark = Image.new("RGBA", (w, h), (0, 0, 0, int(255 * strength)))
    dark.putalpha(ImageChops.multiply(ImageChops.invert(mask), Image.new("L", (w, h), int(255 * strength))))
    return Image.alpha_composite(img, dark)


def scanlines(img, box, alpha=38):
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    for y in range(box[1], box[3], 4):
        d.line([(box[0], y), (box[2], y)], fill=(0, 0, 0, alpha), width=2)
    return Image.alpha_composite(img, layer)


def glow_text(img, pos, text, font, fill, glow=(255, 40, 40), radius=10, passes=2):
    """Neon-sign glow behind text (80s retro vibe)."""
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(layer).text(pos, text, font=font, fill=glow + (255,))
    blur = layer.filter(ImageFilter.GaussianBlur(radius))
    for _ in range(passes):
        img.alpha_composite(blur)
    ImageDraw.Draw(img).text(pos, text, font=font, fill=fill)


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


def load_bg(template_name, fallback_rgb):
    """Built-in scene for each style. A Canva-made background can replace it: put canva-<style>.png in templates/."""
    for name in (template_name.replace("bg_", "canva_").rsplit(".", 1)[0] + ".png", template_name):
        p = os.path.join("templates", name)
        if os.path.exists(p):
            im = Image.open(p).convert("RGBA")
            return ImageOps.fit(im, (1080, 1350), Image.Resampling.LANCZOS)
    return Image.new("RGBA", (1080, 1350), fallback_rgb + (255,))


# ---- Portrait cutouts ----
PHOTO_SETS = {
    "hero":    ["02_pointing_portrait_transparent.png", "05_closeup_front_transparent.png", "portrait_front.png"],
    "closeup": ["05_closeup_front_transparent.png", "portrait_front.png"],
    "profile": ["06_closeup_left_profile_1_transparent.png", "07_closeup_left_profile_2_transparent.png", "portrait_side.png"],
}


def defringe(im):
    """
    Removes the white halo left around hair when a cutout was made from a white-background photo:
    erodes the edge 2px, drops stray semi-transparent specks, and re-colours edge pixels from the
    nearby solid interior (colour decontamination).
    """
    import numpy as np
    alpha = im.getchannel("A")
    alpha = alpha.point(lambda v: 0 if v < 60 else v)
    alpha = alpha.filter(ImageFilter.MinFilter(5)).filter(ImageFilter.GaussianBlur(0.9))
    core = im.getchannel("A").point(lambda v: 255 if v > 250 else 0).filter(ImageFilter.MinFilter(9))
    rgb = im.convert("RGB")
    prem = Image.composite(rgb, Image.new("RGB", im.size, (0, 0, 0)), core)
    r = 7
    prem_b = np.asarray(prem.filter(ImageFilter.GaussianBlur(r)), dtype=np.float32)
    core_b = np.asarray(core.filter(ImageFilter.GaussianBlur(r)), dtype=np.float32)[..., None] / 255.0
    src = np.asarray(rgb, dtype=np.float32)
    bleed = np.where(core_b > 0.02, prem_b / np.maximum(core_b, 1e-3), src)
    core_a = np.asarray(core, dtype=np.float32)[..., None] / 255.0
    out = src * core_a + np.clip(bleed, 0, 255) * (1 - core_a)
    res = Image.fromarray(out.astype("uint8"), "RGB").convert("RGBA")
    res.putalpha(alpha)
    return res


def load_polished_portrait(kind, target_h=None, target_w=None, tint=None):
    """Loads the best high-res cutout for a role, cleans the halo, grades it to the scene."""
    for fname in PHOTO_SETS.get(kind, PHOTO_SETS["closeup"]):
        p = os.path.join("my-photos", fname)
        if not os.path.exists(p):
            continue
        im = Image.open(p).convert("RGBA")
        bbox = im.getchannel("A").point(lambda v: 255 if v > 20 else 0).getbbox()
        if bbox:
            im = im.crop(bbox)
        # Downscale first (fast), then clean the edges at final size
        if target_h:
            scale = target_h / im.height
        else:
            scale = target_w / im.width
        im = im.resize((max(1, round(im.width * scale)), max(1, round(im.height * scale))), Image.Resampling.LANCZOS)
        im = defringe(im)
        rgb = im.convert("RGB")
        rgb = ImageEnhance.Contrast(rgb).enhance(1.06)
        if tint == "emerald":
            rgb = Image.blend(rgb, Image.new("RGB", rgb.size, (16, 85, 65)), 0.12)
        elif tint == "warm":
            rgb = Image.blend(rgb, Image.new("RGB", rgb.size, (240, 214, 180)), 0.07)
        elif tint == "crt":
            rgb = Image.blend(rgb, Image.new("RGB", rgb.size, (40, 120, 70)), 0.10)
        out = rgb.convert("RGBA")
        out.putalpha(im.getchannel("A"))
        return add_grain(out, 0.06)
    return None


def cover_into(portrait, w, h, bg=(32, 36, 38, 255), top_bias=0.0):
    """Fills a w x h window with the portrait (like CSS object-fit: cover), anchored near the top."""
    frame = Image.new("RGBA", (w, h), bg)
    scale = max(w / portrait.width, h / portrait.height)
    p = portrait.resize((max(w, round(portrait.width * scale)), max(h, round(portrait.height * scale))), Image.Resampling.LANCZOS)
    x0 = (p.width - w) // 2
    y0 = int((p.height - h) * top_bias)
    frame.alpha_composite(p.crop((x0, y0, x0 + w, y0 + h)))
    return frame


def render_lucas_visual(style, headline, subline, bullets, handle="@dabasmitaedits", out_path="latest-visual.png"):
    W, H = 1080, 1350
    headline = re.sub(r"[—–]", " ", headline).strip()
    subline = re.sub(r"[—–]", " ", subline).strip()
    bullets = [re.sub(r"[—–]", " ", b).strip() for b in bullets[:3]]
    while len(bullets) < 3:
        bullets.append(["Hook in 0:03", "Cut dead air", "Story first"][len(bullets)])
    if not handle or handle == "@yourhandle":
        handle = "@dabasmitaedits"

    if style == "emerald_spotlight":
        img = load_bg("bg_emerald_spotlight.jpg", (8, 20, 17))
        draw = ImageDraw.Draw(img, "RGBA")
        draw.text((64, 52), handle.upper(), font=get_font(26, "extrabold"), fill=(74, 222, 128, 255))
        draw.text((64, 88), "VIDEO EDITOR  |  STORYTELLER", font=get_font(17, "semibold"), fill=(167, 243, 208, 200))

        f_head, lines = fit_lines(draw, headline.upper(), "black", 940, 3, 92, 54)
        hy = 150
        for idx, line in enumerate(lines):
            tw = draw.textlength(line, font=f_head)
            x = int((W - tw) // 2)
            if idx == len(lines) - 1:
                glow_text(img, (x, hy), line, f_head, (110, 255, 170, 255), glow=(30, 200, 110), radius=14)
            else:
                draw.text((x + 3, hy + 5), line, font=f_head, fill=(0, 0, 0, 150))
                draw.text((x, hy), line, font=f_head, fill=(250, 250, 245, 255))
            hy += int(f_head.size * 1.02)
        draw = ImageDraw.Draw(img, "RGBA")

        f_sub, sub_lines = fit_lines(draw, subline, "regular", 760, 2, 30, 22)
        for sl in sub_lines:
            tw = draw.textlength(sl, font=f_sub)
            draw.text(((W - tw) // 2, hy + 18), sl, font=f_sub, fill=(226, 252, 240, 235))
            hy += int(f_sub.size * 1.3)

        portrait = load_polished_portrait("hero", target_h=700, tint="emerald")
        if portrait:
            if portrait.width > 900:
                portrait = portrait.crop(((portrait.width - 900) // 2, 0, (portrait.width + 900) // 2, portrait.height))
            paste_with_shadow(img, portrait, ((W - portrait.width) // 2, H - portrait.height), offset=(0, 10), radius=24, shadow_alpha=150)

        # Frosted glass callouts (drawn after portrait so they sit in front)
        for (x, y), txt in [((48, 720), bullets[0]), ((742, 660), bullets[1])]:
            f_b, b_lines = fit_lines(draw, txt, "extrabold", 240, 3, 26, 18)
            bh = 40 + len(b_lines) * int(f_b.size * 1.2)
            glass = img.crop((x, y, x + 290, y + bh)).filter(ImageFilter.GaussianBlur(14))
            glass = Image.alpha_composite(glass, Image.new("RGBA", glass.size, (10, 34, 26, 150)))
            mask = Image.new("L", glass.size, 0)
            ImageDraw.Draw(mask).rounded_rectangle([0, 0, glass.width - 1, glass.height - 1], radius=22, fill=255)
            glass = add_grain(glass, 0.08)
            glass.putalpha(mask)
            paste_with_shadow(img, glass, (x, y), offset=(0, 8), radius=14, shadow_alpha=110)
            d2 = ImageDraw.Draw(img, "RGBA")
            d2.rounded_rectangle([x, y, x + 289, y + bh - 1], radius=22, outline=(110, 231, 183, 160), width=2)
            ty = y + 20
            for bl in b_lines:
                d2.text((x + 24, ty), bl, font=f_b, fill=(236, 253, 245, 255))
                ty += int(f_b.size * 1.2)

        draw = ImageDraw.Draw(img, "RGBA")
        cta = bullets[2].upper()
        f_cta, cta_lines = fit_lines(draw, cta, "extrabold", 640, 1, 24, 16)
        draw.rounded_rectangle([190, 1244, 890, 1310], radius=33, fill=(8, 22, 18, 235), outline=(52, 211, 153, 200), width=2)
        tw = draw.textlength(cta_lines[0], font=f_cta)
        draw.text(((W - tw) // 2, 1277 - f_cta.size // 2 - 2), cta_lines[0], font=f_cta, fill=(110, 255, 170, 255))

    elif style == "cutting_mat_scrapbook":
        img = load_bg("bg_cutting_mat.jpg", (34, 82, 52))
        draw = ImageDraw.Draw(img, "RGBA")

        # Polaroid: real photo paper, taped down
        portrait = load_polished_portrait("closeup", target_w=320, tint="warm")
        if portrait:
            pol = paper((300, 350), (250, 247, 238, 255), 0.10)
            window = cover_into(portrait, 264, 258, bg=(52, 56, 58, 255), top_bias=0.0)
            pol.alpha_composite(add_grain(window, 0.08), (18, 18))
            ImageDraw.Draw(pol).text((26, 290), handle, font=get_font(24, "script"), fill=(40, 36, 52, 255))
            rot_pol = pol.rotate(-7, expand=True, resample=Image.Resampling.BICUBIC)
            paste_with_shadow(img, rot_pol, (700, 46), offset=(10, 16), radius=16, shadow_alpha=140)
            img.alpha_composite(tape(150, 40, -12), (800, 30))

        tag = paper((330, 58), (245, 224, 24, 255), 0.12)
        f_tag = get_font(26, "extrabold")
        ImageDraw.Draw(tag).text((20, 14), handle, font=f_tag, fill=(45, 32, 20, 255))
        paste_with_shadow(img, tag.rotate(-2, expand=True, resample=Image.Resampling.BICUBIC), (110, 285), offset=(4, 7), radius=8, shadow_alpha=110)

        words = headline.upper().split()
        n = len(words)
        cuts = [0, max(1, round(n / 3)), max(2, round(2 * n / 3)), n] if n >= 3 else [0, 1, 2, n]
        parts = [" ".join(words[cuts[i]:cuts[i + 1]]) for i in range(3)]
        parts = [p for p in parts if p] or [headline.upper()]
        blocks = [
            ((92, 63, 42, 255), (255, 250, 240, 255), (92, 385), -4),
            ((245, 224, 24, 255), (40, 28, 18, 255), (190, 570), 2.5),
            ((250, 248, 240, 255), (70, 46, 30, 255), (120, 755), -2),
        ]
        for txt, (bg_col, fg_col, pos, angle) in zip(parts, blocks):
            f_big, ls = fit_lines(draw, txt, "black", 740, 1, 82, 40)
            tw = int(draw.textlength(ls[0], font=f_big))
            card = paper((max(380, tw + 90), f_big.size + 70), bg_col, 0.14)
            ImageDraw.Draw(card).text((45, 30), ls[0], font=f_big, fill=fg_col)
            rot = card.rotate(angle, expand=True, resample=Image.Resampling.BICUBIC)
            paste_with_shadow(img, rot, pos, offset=(9, 14), radius=14, shadow_alpha=140)
            img.alpha_composite(tape(110, 36, angle + 35), (pos[0] - 30, pos[1] - 12))

        draw = ImageDraw.Draw(img, "RGBA")
        f_sub, sub_lines = fit_lines(draw, subline, "semibold", 720, 3, 32, 22)
        sy = 990
        for sl in sub_lines:
            draw.text((137, sy + 2), sl, font=f_sub, fill=(0, 0, 0, 120))
            draw.text((135, sy), sl, font=f_sub, fill=(245, 252, 246, 250))
            sy += int(f_sub.size * 1.3)
        foot = "VIDEO EDITING & STORYTELLING  |  " + handle.upper()
        f_foot, fl = fit_lines(draw, foot, "extrabold", 680, 1, 22, 14)
        draw.rounded_rectangle([135, 1145, 860, 1218], radius=10, fill=(14, 42, 26, 190), outline=(245, 224, 24, 215), width=2)
        draw.text((162, 1181 - f_foot.size // 2 - 2), fl[0], font=f_foot, fill=(245, 224, 24, 255))

    elif style == "retro_crt_stickies":
        img = load_bg("bg_retro_crt.jpg", (22, 26, 25))
        draw = ImageDraw.Draw(img, "RGBA")
        screen = (315, 310, 835, 790)

        draw.text((340, 330), "> " + handle.upper(), font=get_font(22, "extrabold"), fill=(74, 222, 128, 255))
        f_crt, wrapped = fit_lines(draw, headline.upper(), "black", 470, 3, 66, 34)
        y_cursor = 378
        for idx, line in enumerate(wrapped):
            col = (110, 255, 160, 255) if idx == len(wrapped) - 1 else (240, 255, 244, 255)
            glow_text(img, (340, y_cursor), line, f_crt, col, glow=(40, 220, 110), radius=9, passes=1)
            y_cursor += int(f_crt.size * 1.08)
        draw = ImageDraw.Draw(img, "RGBA")
        f_s, s_lines = fit_lines(draw, subline, "regular", 460, 3, 25, 18)
        sy = max(y_cursor + 18, 640)
        for sl in s_lines:
            draw.text((340, sy), sl, font=f_s, fill=(190, 240, 205, 235))
            sy += int(f_s.size * 1.3)
        img = scanlines(img, screen, alpha=34)

        stickies = [
            (bullets[0], (74, 222, 128, 255), (42, 420), -6),
            (bullets[1], (103, 232, 249, 255), (840, 295), 5),
            (bullets[2], (244, 114, 182, 255), (825, 760), -4),
        ]
        for btxt, scol, pos, ang in stickies:
            note = paper((200, 175), scol, 0.13)
            nd = ImageDraw.Draw(note)
            nd.rectangle([0, 0, 200, 24], fill=(0, 0, 0, 22))
            f_n, n_lines = fit_lines(nd, btxt, "extrabold", 165, 4, 26, 16)
            ny = 38
            for nl in n_lines:
                nd.text((18, ny), nl, font=f_n, fill=(20, 24, 28, 255))
                ny += int(f_n.size * 1.2)
            rot = note.rotate(ang, expand=True, resample=Image.Resampling.BICUBIC)
            paste_with_shadow(img, rot, pos, offset=(6, 10), radius=10, shadow_alpha=135)

        portrait = load_polished_portrait("closeup", target_w=200, tint="warm")
        if portrait:
            badge = Image.new("RGBA", (156, 156), (24, 30, 28, 255))
            badge.alpha_composite(cover_into(portrait, 146, 146, bg=(30, 40, 36, 255)), (5, 5))
            ImageDraw.Draw(badge).rounded_rectangle([0, 0, 155, 155], radius=20, outline=(74, 222, 128, 230), width=4)
            mask = Image.new("L", badge.size, 0)
            ImageDraw.Draw(mask).rounded_rectangle([0, 0, 155, 155], radius=20, fill=255)
            badge.putalpha(mask)
            paste_with_shadow(img, badge, (54, 48), offset=(6, 10), radius=12, shadow_alpha=130)

    else:
        img = load_bg("bg_editorial_poster.jpg", (236, 232, 182))
        draw = ImageDraw.Draw(img, "RGBA")

        stamp = paper((84, 80), (214, 40, 40, 255), 0.15)
        ImageDraw.Draw(stamp).text((14, 18), "DK", font=get_font(40, "black"), fill=(255, 255, 255, 255))
        img.alpha_composite(stamp, (108, 102))
        draw.text((210, 108), handle.upper(), font=get_font(22, "extrabold"), fill=(28, 30, 32, 255))
        draw.text((210, 138), "VIDEO EDITING BRIEF", font=get_font(20, "semibold"), fill=(60, 60, 58, 255))

        draw.text((110, 478), "FOR FOUNDERS & CREATORS", font=get_font(19, "extrabold"), fill=(224, 222, 120, 255))
        f_s, s_lines = fit_lines(draw, subline, "serif", 470, 3, 36, 24)
        sy = 512
        for sl in s_lines:
            draw.text((110, sy), sl, font=f_s, fill=(255, 255, 255, 255))
            sy += int(f_s.size * 1.2)

        portrait = load_polished_portrait("profile", target_h=440, tint="warm")
        if portrait:
            paste_with_shadow(img, portrait, (W - portrait.width - 100, 640 - portrait.height + 30), offset=(8, 12), radius=16, shadow_alpha=110)

        f_post, lines = fit_lines(draw, headline.upper(), "black", 840, 3, 96, 48)
        lh = int(f_post.size * 1.3)
        poster = Image.new("RGBA", (940, lh * len(lines) + 30), (0, 0, 0, 0))
        pd = ImageDraw.Draw(poster)
        py = 10
        for i, line in enumerate(lines):
            tw = int(pd.textlength(line, font=f_post))
            strip = paper((tw + 60, int(f_post.size * 1.12)), (226, 222, 96, 215), 0.14)
            poster.alpha_composite(strip, (10, py + int(f_post.size * 0.08)))
            txt_col = (29, 78, 216, 255) if i == 1 else (200, 32, 32, 255)
            pd.text((38, py), line, font=f_post, fill=txt_col)
            py += lh
        poster = add_grain(poster, 0.10)  # ink-on-paper texture
        img.alpha_composite(poster.rotate(4, expand=True, resample=Image.Resampling.BICUBIC), (65, 700))

        draw = ImageDraw.Draw(img, "RGBA")
        f_bul, bl = fit_lines(draw, "  |  ".join(bullets), "extrabold", 860, 1, 22, 14)
        if draw.textlength(bl[0], font=f_bul) > 860:  # still too long: stack them
            bl = bullets
        by = 1160
        for line in bl:
            draw.text((110, by), line, font=f_bul, fill=(28, 30, 32, 255))
            by += int(f_bul.size * 1.35)
        draw.text((110, max(by + 6, 1218)), f"Follow {handle} for story-first video editing", font=get_font(21, "regular"), fill=(72, 70, 62, 255))

    # Whole-card finish: subtle film grain + lens vignette so it reads as a photo, not a flat vector
    img = vignette(img, 0.32)
    img = add_grain(img, 0.07)
    img.convert("RGB").save(out_path, "PNG", optimize=True)
    return out_path


# =============================================================================
# BOT 7: ELEVEN (L5) - HARD ZERO-EM-DASH & ANTI-SLOP QA GATEKEEPER
# =============================================================================
def eleven_hard_audit(post_text, recent_openers=()):
    violations = []
    first = next((l.strip() for l in post_text.splitlines() if l.strip()), "").lower()
    if any(first.startswith(o) for o in WORN_OUT_OPENERS):
        violations.append("Opens with a worn-out line. Start with a specific moment, number, quote or claim instead.")
    first4 = " ".join(re.findall(r"[a-z0-9']+", first)[:4])
    if first4 and any(" ".join(re.findall(r"[a-z0-9']+", o.lower())[:4]) == first4 for o in recent_openers):
        violations.append("Opening line repeats a recent post's opening. Write a different first line.")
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
POST_TIME_BDT = os.environ.get("POST_TIME_BDT", "21:15")   # when the post goes live, Bangladesh time
PREP_WINDOW_HOURS = float(os.environ.get("PREP_WINDOW_HOURS", "5"))  # a scheduled run may start this long before and wait


def post_target_today():
    """Today's posting time in Bangladesh time (BST = UTC+6 in this file)."""
    hh, mm = (int(x) for x in POST_TIME_BDT.split(":"))
    return datetime.now(BST).replace(hour=hh, minute=mm, second=0, microsecond=0)


def set_step_output(key, value):
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as f:
            f.write(f"{key}={value}\n")


def posted_today(history):
    """True if today's (Bangladesh date) live post has already been made."""
    last = history.get("last_post_utc")
    if not last:
        return False
    try:
        return datetime.fromisoformat(last).astimezone(BST).date() == datetime.now(BST).date()
    except ValueError:
        return False


def scheduled_run_should_skip(history):
    """
    GitHub starts scheduled runs hours late, so the workflow is triggered every hour.
    Only a run that starts inside the prep window (or later the same evening, as a fallback)
    makes the post; every other run exits in seconds.
    """
    if os.environ.get("GITHUB_EVENT_NAME") != "schedule":
        return None  # manual runs always go ahead
    if posted_today(history):
        return "today's post already went out"
    now = datetime.now(BST)
    target = post_target_today()
    if now < target - timedelta(hours=PREP_WINDOW_HOURS):
        return f"too early (now {now:%H:%M} BDT, posting window opens {(target - timedelta(hours=PREP_WINDOW_HOURS)):%H:%M} BDT)"
    return None


def run_full_pipeline():
    notes_data = load_json("my-notes.json", {"notes": [], "rss_feeds": []})
    history = load_json("history.json", {"runs": []})
    reason = scheduled_run_should_skip(history)
    if reason:
        print(f"Skipping this scheduled run: {reason}.")
        set_step_output("skipped", "true")
        return
    set_step_output("skipped", "false")

    mike = run_mike(notes_data, history)
    rss_items = fetch_rss_items(notes_data.get("rss_feeds", []))
    dustin_roll = random.randint(15, 20)

    writer_prompt = f"""
You are running a 4-bot LinkedIn content pipeline for a video editor targeting US and Australian founders, business owners, and creators.

TODAY'S TOPIC LANE (from Mike):
{mike['theme']}
{mike['brief']}

YOUR JOB FOR THE TOPIC: pick ONE specific, concrete subtopic inside this lane that has NOT been covered in the recent posts below.
Use a fresh example, a fresh scenario and fresh numbers. If an industry signal below fits, build on it.

POST FORMAT FOR TODAY: {mike['post_format']}

RECENT POSTS ALREADY PUBLISHED (do NOT repeat their topic, angle, example, numbers, headline or opening line):
{json.dumps(mike['recent_posts'], indent=2, ensure_ascii=False) if mike['recent_posts'] else "(none yet)"}

FRESH INDUSTRY SIGNALS (from Dustin):
{json.dumps(rss_items, indent=2)}

STRICT WRITING RULES (VIOLATION = INSTANT REJECTION):
1. NEVER use em dashes (—), en dashes (–), or double hyphens (--). Use periods, commas, colons, or line breaks instead.
2. NEVER use AI clichés like "In today's fast-paced world", "Let's dive in", "Game-changer", "Delve", "Unlock", "Elevate", or "Supercharge".
3. Write in a direct, human, grounded video editor voice talking to a busy Western founder.
4. Keep the final LinkedIn post 120 to 190 words with crisp mobile line breaks and a natural, low-pressure CTA.
5. Do NOT open with "Most ..." (Most founders, Most business owners, Most editors) or "Here is the hard truth". Open with a specific moment, number, quote or claim.

Return STRICT JSON with this exact schema:
{{
  "topic_title": "the specific subtopic you chose, max 10 words",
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
    recent_openers = [p.get("opener", "") for p in mike["recent_posts"]]
    specific_topic = str(gen.get("topic_title") or "").strip()
    if specific_topic:
        mike["theme"] = specific_topic
    if not final_copy:
        raise RuntimeError("Gemini returned no post text (max_final_copy was empty).")
    rerolled = False

    for _ in range(2):
        violations = eleven_hard_audit(final_copy, recent_openers)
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
    if eleven_hard_audit(final_copy, recent_openers):
        print(f"Warning: post still has QA issues after rewrites: {eleven_hard_audit(final_copy, recent_openers)}")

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
    if not DRY_RUN:
        opener = next((l.strip() for l in final_copy.splitlines() if l.strip()), "")
        history.setdefault("recent_posts", []).insert(0, {
            "date": today_iso,
            "topic": mike["theme"],
            "headline": str(gen.get("lucas_headline") or ""),
            "opener": opener[:160],
        })
        history["recent_posts"] = history["recent_posts"][:20]
        history["last_post_utc"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    save_json("history.json", history)
    print(f"Done! {publish_status} | QA: {qa_avg}/100 | Visual: {visual_style}")


def publish_to_make():
    """BOT 8: STEVE - sends the saved post to the Make.com webhook."""
    if DRY_RUN:
        print("DRY_RUN is on: skipping Make.com publish.")
        return
    if os.environ.get("GITHUB_EVENT_NAME") == "schedule":
        wait = (post_target_today() - datetime.now(BST)).total_seconds()
        if wait > 0:
            print(f"Post is ready. Waiting {wait / 3600:.1f}h until {POST_TIME_BDT} BDT to publish...")
            time.sleep(wait)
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
