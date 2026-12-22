"""Phrase chunking + Pillow RGBA subtitle rendering (rounded pill, color pop, pop-in)."""
from __future__ import annotations

import functools
import hashlib
import logging
import math
import os
from pathlib import Path
import re
import sys

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .paths import DATA_ROOT

FONT_DIR = DATA_ROOT / "fonts"
LOGGER = logging.getLogger(__name__)
W, H = 1080, 1920
PREFERRED = ["Montserrat-ExtraBold", "Poppins-ExtraBold", "Anton-Regular"]
BREAK_CHARS = ".,?!;:…"
LEGACY_FONT_NAMES = {
    "arial": "Arial",
    "arialbd": "Arial Bold",
    "arialbi": "Arial Bold Italic",
    "ariali": "Arial Italic",
    "antqua": "Book Antiqua",
    "antquab": "Book Antiqua Bold",
    "antquai": "Book Antiqua Italic",
    "bkant": "Book Antiqua",
}

DEFAULT_STYLE = {
    "style": "pill",            # pill | pop | popin | karaoke
    "font": "Montserrat ExtraBold",
    "font_size": 84,
    "line_spacing": 1.0,
    "uppercase": True,
    "text_color": "#FFFFFF",
    "stroke_width": 6,
    "stroke_color": "#000000",
    "shadow_dx": 4, "shadow_dy": 6, "shadow_blur": 5, "shadow_opacity": 0.85,
    "y_pos": 0.72,              # 0.10 - 0.90, vertical center of the text block
    # pill style
    "highlight_color": "#E50914", "box_fill": True, "box_stroke": False,
    "box_stroke_color": "#FFFFFF", "box_stroke_width": 4,
    "border_radius": 14, "pad_x": 22, "pad_y": 10,
    # color pop & animation
    "pop_color": "#FFE600", "pop_scale": 1.15,
    "pop_duration": 0.14,       # seconds for the zoom-in/settle pop animation
}

# Karaoke pop-up, ported from KaraokeCaptions: (seconds, vertical offset in font sizes).
# Mirrored by karaokeMotion() in static/app.js for the live preview.
KARAOKE_ENTER = [(0.00, -0.13), (0.04, -0.07), (0.07, 0.05), (0.09, 0.28), (0.12, 0.22), (0.15, 0.12), (0.18, 0.0)]
KARAOKE_ENTER_DUR, KARAOKE_EXIT_DUR = 0.18, 0.12


# --------------------------------------------------------------------------- fonts
def _system_font_dirs() -> list[Path]:
    if sys.platform == "win32":
        dirs = [Path(r"C:\Windows\Fonts")]
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            dirs.append(Path(local_app_data) / "Microsoft" / "Windows" / "Fonts")
        return dirs
    if sys.platform.startswith("linux"):
        return [Path("/usr/share/fonts"), Path("/usr/local/share/fonts"),
                Path.home() / ".local" / "share" / "fonts"]
    if sys.platform == "darwin":
        return [
            Path(os.path.expanduser("~/Library/Fonts")),
            Path("/Library/Fonts"),
            Path("/System/Library/Fonts"),
        ]
    return []


def _font_files(directory: Path) -> list[Path]:
    if not directory.is_dir():
        return []
    files = []
    for path in directory.rglob("*"):
        if not path.is_file():
            continue
        suffix = path.suffix.lower()
        if suffix in (".ttf", ".otf"):
            files.append(path)
        elif suffix in (".ttc", ".dfont"):
            LOGGER.debug("Skipping unsupported font format: %s", path)
    return sorted(
        files,
        key=lambda p: (p.stem.casefold(), p.suffix.lower() != ".ttf", str(p).casefold()),
    )


def _clean_font_name(path: Path) -> str:
    stem = path.stem
    legacy = LEGACY_FONT_NAMES.get(stem.casefold())
    if legacy:
        return legacy
    for suffix, style in (("bi", "Bold Italic"), ("bd", "Bold"), ("it", "Italic")):
        if stem.casefold().endswith(suffix) and len(stem) > len(suffix):
            base = _clean_font_words(stem[:-len(suffix)])
            return f"{base} {style}"
    return _clean_font_words(stem)


def _clean_font_words(stem: str) -> str:
    words = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", stem.replace("_", " ").replace("-", " "))
    return " ".join(part.capitalize() if part.isupper() or part.islower() else part for part in words.split())


def _font_display_name(path: Path) -> str:
    try:
        family, style = ImageFont.truetype(str(path), 16).getname()
        family = family.decode("utf-8", errors="replace") if isinstance(family, bytes) else family
        style = style.decode("utf-8", errors="replace") if isinstance(style, bytes) else style
        name = " ".join(part.strip() for part in (family, style) if part and part.strip())
        if name:
            return name
    except Exception:
        LOGGER.debug("Could not read font metadata from %s", path, exc_info=True)
    return _clean_font_name(path)


@functools.lru_cache(maxsize=1)
def _font_index() -> tuple[dict[str, Path], dict[str, str], dict[str, str]]:
    catalog: dict[str, Path] = {}
    aliases: dict[str, str] = {}
    for path in [*_font_files(FONT_DIR), *(
        font_path
        for directory in _system_font_dirs()
        for font_path in _font_files(directory)
    )]:
        name = _font_display_name(path)
        if name in catalog:
            base_name = name
            suffix = 2
            while name in catalog:
                name = f"{base_name} ({suffix})"
                suffix += 1
        catalog[name] = path
        aliases.setdefault(path.stem, name)
        aliases.setdefault(path.stem.casefold(), name)

    file_ids = {
        hashlib.sha256(str(path.resolve()).encode("utf-8")).hexdigest()[:20]: str(path)
        for path in catalog.values()
    }
    return catalog, aliases, file_ids


def _font_catalog() -> dict[str, Path]:
    return _font_index()[0]


def font_aliases() -> dict[str, str]:
    return _font_index()[1]


def font_file_ids() -> dict[str, str]:
    return {
        name: hashlib.sha256(str(path.resolve()).encode("utf-8")).hexdigest()[:20]
        for name, path in _font_catalog().items()
    }


def font_file_path(font_id: str) -> Path | None:
    path = _font_index()[2].get(font_id)
    return Path(path) if path else None


def list_fonts() -> list[str]:
    paths, aliases, _ = _font_index()
    preferred = [aliases[name] for name in PREFERRED if name in aliases and aliases[name] in paths]
    preferred = list(dict.fromkeys(preferred))
    remaining = sorted((name for name in paths if name not in preferred), key=str.casefold)
    return preferred + remaining


@functools.lru_cache(maxsize=64)
def get_font(name: str, size: int) -> ImageFont.FreeTypeFont:
    catalog = _font_catalog()
    path = catalog.get(name)
    if path is None:
        alias = font_aliases().get(name) or font_aliases().get(name.casefold())
        path = catalog.get(alias) if alias else None
    if path:
        f = ImageFont.truetype(str(path), size)
        try:  # variable fonts: pick the ExtraBold instance
            names = [n.decode() if isinstance(n, bytes) else n for n in f.get_variation_names()]
            if "ExtraBold" in names:
                f.set_variation_by_name("ExtraBold")
        except Exception:
            pass
        return f
    fonts = list_fonts()
    if fonts:
        return get_font(fonts[0], size)
    return ImageFont.load_default(size)


def _rgb(hex_color: str, alpha: int = 255) -> tuple[int, int, int, int]:
    h = hex_color.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), alpha


# --------------------------------------------------------------------------- chunking
def clean_words(words: list[dict]) -> list[dict]:
    out = []
    for w in words:
        t = str(w.get("w", "")).strip()
        if t:
            out.append({"w": t, "start": float(w["start"]), "end": float(w["end"])})
    out.sort(key=lambda x: x["start"])
    return out


def chunk_words(words: list[dict], max_words: int = 3, max_chars: int = 24, pause: float = 0.55) -> list[dict]:
    """Group words into phrases: max words, max chars, break on punctuation or long pauses."""
    words = clean_words(words)
    for i, w in enumerate(words):
        w["i"] = i  # index into the (sorted, cleaned) word list, used by the transcript editor
    max_words = max(1, min(5, int(max_words)))
    phrases, cur = [], []

    def flush():
        if cur:
            phrases.append({"id": len(phrases), "start": cur[0]["start"], "end": cur[-1]["end"], "words": list(cur)})
            cur.clear()

    for w in words:
        if cur:
            chars = sum(len(x["w"]) + 1 for x in cur) + len(w["w"])
            gap = w["start"] - cur[-1]["end"]
            if (len(cur) >= max_words or chars > max_chars or gap > pause
                    or cur[-1]["w"][-1] in BREAK_CHARS):
                flush()
        cur.append(w)
    flush()
    return phrases


def _pop_factor(anim_t: float | None, duration: float, peak: float, rest: float = 1.0,
                start: float = 0.0) -> float:
    """Return animated scale multiplier: quick zoom from `start` -> `peak`, then settle to `rest`."""
    if anim_t is None or duration <= 0 or anim_t >= duration:
        return rest
    u = max(0.0, min(1.0, anim_t / duration))
    split = 0.45
    if u < split:
        t = u / split
        eased = 1.0 - (1.0 - t) ** 3
        return start + (peak - start) * eased
    t = (u - split) / (1.0 - split)
    eased = t * t * (3.0 - 2.0 * t)
    return peak + (rest - peak) * eased


def _karaoke_motion(anim_t: float | None) -> tuple[float, float, float, float]:
    """Return (dy, scale, blur, alpha); dy and blur are in font sizes.
    anim_t >= 0 is time since the phrase appeared, anim_t < 0 is time until it ends.
    """
    if anim_t is None or anim_t >= KARAOKE_ENTER_DUR:
        return 0.0, 1.0, 0.0, 1.0
    if anim_t < 0:
        p = max(0.0, 1.0 + anim_t / KARAOKE_EXIT_DUR)
        return 0.0, 1.0 - 0.30 * p * p, 0.11 * p, 1.0 - 0.88 * p
    for (ta, da), (tb, db) in zip(KARAOKE_ENTER, KARAOKE_ENTER[1:]):
        if anim_t <= tb:
            u = (1.0 - math.cos(math.pi * (anim_t - ta) / (tb - ta))) / 2.0
            return da + (db - da) * u, 1.0, 0.0, 1.0


def _karaoke_events(pi, wi, w0, w1, start, end, dt):
    """Split one word into animated steps at the phrase's entrance/exit and a static hold between."""
    enter_end = start + KARAOKE_ENTER_DUR
    # phrases too short for both keep the entrance and cut out
    exit_start = end - KARAOKE_EXIT_DUR if end - start >= KARAOKE_ENTER_DUR + KARAOKE_EXIT_DUR else end
    events, t = [], w0
    while t < w1 - 1e-5:
        if t < enter_end - 1e-5:
            t1 = min(w1, enter_end, t + dt)
            anim_t = (t + t1) / 2 - start
        elif t < exit_start - 1e-5:
            t1, anim_t = min(w1, exit_start), None
        else:
            t1 = min(w1, t + dt)
            anim_t = (t + t1) / 2 - end
        events.append(((pi, wi, anim_t), t, t1))
        t = t1
    return events


def build_timeline(phrases: list[dict], total: float, fps: float = 30.0,
                   hold: float = 0.2, style: dict | None = None):
    """Return [(key, t0, t1)] covering [0, total].
    key=None is blank, else (phrase_idx, active_word_idx, anim_t_or_None).
    """
    st = {**DEFAULT_STYLE, **(style or {})}
    anim_mode = st["style"] in ("pill", "pop")
    pop_dur = float(st.get("pop_duration", 0.14)) if anim_mode else 0.0
    dt = 1.0 / max(fps, 1.0)

    events = []
    for pi, p in enumerate(phrases):
        ws = p["words"]
        nxt = phrases[pi + 1]["words"][0]["start"] if pi + 1 < len(phrases) else total
        for wi, w in enumerate(ws):
            w0 = w["start"]
            w1 = ws[wi + 1]["start"] if wi + 1 < len(ws) else min(w["end"] + hold, nxt)
            if w1 <= w0:
                continue
            if st["style"] == "karaoke":
                events += _karaoke_events(pi, wi, w0, w1, ws[0]["start"], min(ws[-1]["end"] + hold, nxt), dt)
            elif pop_dur > 0:
                anim_end = min(w1, w0 + pop_dur)
                t = w0
                while t < anim_end - 1e-5:
                    step_end = min(anim_end, t + dt)
                    mid_elapsed = round(((t + step_end) * 0.5) - w0, 4)
                    events.append(((pi, wi, mid_elapsed), t, step_end))
                    t = step_end
                if w1 - anim_end > 1e-5:
                    events.append(((pi, wi, None), anim_end, w1))
            else:
                events.append(((pi, wi, None), w0, w1))

    out, cur = [], 0.0
    for key, t0, t1 in events:
        t0 = max(t0, cur)
        t1 = min(t1, total)
        if t1 - t0 < 0.25 / fps and key is None:
            continue
        if t0 - cur > 1e-4:
            out.append((None, cur, t0))
        out.append((key, t0, t1))
        cur = t1
    if total - cur > 1e-4:
        out.append((None, cur, total))
    return out or [(None, 0.0, max(total, 0.1))]


# --------------------------------------------------------------------------- rendering
def _layout(texts, font, st, canvas_w: int = W):
    """Greedy line wrap. Returns list of lines; each line = list of (word_idx, x, width)."""
    space = font.getlength(" ")
    gap = space
    max_w = canvas_w * 0.9
    lines, line, x = [], [], 0.0
    for i, t in enumerate(texts):
        wd = font.getlength(t)
        if line and x + gap + wd > max_w:
            lines.append((line, x))
            line, x = [], 0.0
        if line:
            x += gap
        line.append((i, x, wd))
        x += wd
    if line:
        lines.append((line, x))
    return lines


def render_state(words: list[dict], active: int | None, style: dict | None = None,
                 scale: float = 1.0, anim_t: float | None = None) -> Image.Image:
    """Render one transparent RGBA frame with all words of a phrase and `active` highlighted."""
    st = {**DEFAULT_STYLE, **(style or {})}
    canvas_w, canvas_h = int(round(W * scale)), int(round(H * scale))
    img = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
    if not words:
        return img

    for metric in ("font_size", "stroke_width", "shadow_dx", "shadow_dy", "shadow_blur",
                   "box_stroke_width", "border_radius", "pad_x", "pad_y"):
        st[metric] *= scale

    size = max(1, int(round(st["font_size"])))
    font = get_font(st["font"], size)
    texts = [w["w"].upper() if st["uppercase"] else w["w"] for w in words]
    visible = len(words) if st["style"] != "popin" else (active + 1 if active is not None else 0)
    if visible == 0:
        return img

    lines = _layout(texts, font, st, canvas_w)
    ascent, descent = font.getmetrics()
    line_spacing = max(0.8, min(2.0, float(st["line_spacing"])))
    line_h = max(1, int(round((ascent + descent) * 1.08 * line_spacing)))
    block_h = line_h * len(lines)
    sw = int(st["stroke_width"])
    margin = int(sw + st["shadow_blur"] * 3 + max(abs(st["shadow_dx"]), abs(st["shadow_dy"])) + st["pad_y"] + size * 0.4 + 28 * scale)

    top = int(canvas_h * st["y_pos"] - block_h / 2)
    oy = max(0, min(canvas_h - (block_h + 2 * margin), top - margin))
    lh = min(canvas_h, block_h + 2 * margin)
    box_layer = Image.new("RGBA", (canvas_w, lh), (0, 0, 0, 0))
    text_layer = Image.new("RGBA", (canvas_w, lh), (0, 0, 0, 0))
    shadow_mask = Image.new("L", (canvas_w, lh), 0)
    td, sd = ImageDraw.Draw(text_layer), ImageDraw.Draw(shadow_mask)

    cap_h = -font.getbbox("H", anchor="ls")[1]
    is_pill = st["style"] == "pill"
    is_pop = st["style"] == "pop"
    pop_dur = float(st.get("pop_duration", 0.14))

    for li, (line, line_w) in enumerate(lines):
        x0 = (canvas_w - line_w) / 2
        baseline = top + li * line_h + ascent - oy
        for idx, rel_x, wd in line:
            if idx >= visible:
                continue
            x = x0 + rel_x
            is_active = idx == active
            f, fill, bx, by = font, _rgb(st["text_color"]), x, baseline
            if is_active and is_pop:
                rest_scale = float(st["pop_scale"])
                peak_scale = max(rest_scale * 1.12, 1.14)
                cur_scale = _pop_factor(anim_t, pop_dur, peak=peak_scale, rest=rest_scale, start=1.0)
                f = get_font(st["font"], int(round(size * cur_scale)))
                fill = _rgb(st["pop_color"])
                wd2 = f.getlength(texts[idx])
                bx = x - (wd2 - wd) / 2
                by = baseline
            if is_active and st["style"] == "karaoke":
                fill = _rgb(st["pop_color"])
            if is_active and is_pill:
                px, py = st["pad_x"], st["pad_y"]
                bottom = baseline + py + (0 if st["uppercase"] else size * 0.2)
                box = (x - px, baseline - cap_h - py, x + wd + px, bottom)
                pill_scale = _pop_factor(anim_t, pop_dur, peak=float(st["pop_scale"]),
                                         rest=1.0, start=0.65)
                pill_alpha = 1.0 if anim_t is None or pop_dur <= 0 else min(
                    1.0, max(0.0, anim_t / (pop_dur * 0.45)))
                cx = (box[0] + box[2]) / 2
                cy = (box[1] + box[3]) / 2
                scaled_box = (
                    cx + (box[0] - cx) * pill_scale,
                    cy + (box[1] - cy) * pill_scale,
                    cx + (box[2] - cx) * pill_scale,
                    cy + (box[3] - cy) * pill_scale,
                )
                _pill(box_layer, scaled_box, st,
                      ss=2 if scale < 1 else 4,
                      box_scale=pill_scale, alpha_mult=pill_alpha)
            swd = max(1, round(sw * (f.size / size)))
            td.text((bx, by), texts[idx], font=f, fill=fill, anchor="ls",
                    stroke_width=swd, stroke_fill=_rgb(st["stroke_color"]))
            sd.text((bx + st["shadow_dx"], by + st["shadow_dy"]), texts[idx], font=f, fill=255,
                    anchor="ls", stroke_width=swd)

    if st["shadow_blur"] > 0:
        shadow_mask = shadow_mask.filter(ImageFilter.GaussianBlur(st["shadow_blur"]))
    shadow = Image.new("RGBA", (canvas_w, lh), (0, 0, 0, 0))
    shadow.putalpha(shadow_mask.point(lambda v: int(v * st["shadow_opacity"])))

    out = Image.new("RGBA", (canvas_w, lh), (0, 0, 0, 0))
    for layer in (shadow, box_layer, text_layer):
        out = Image.alpha_composite(out, layer)
    if st["style"] == "karaoke" and anim_t is not None:
        dy, zoom, blur, alpha = _karaoke_motion(anim_t)
        cy = top + block_h / 2  # zoom around the text block's center
        if zoom != 1.0:
            out = out.resize((round(canvas_w * zoom), round(lh * zoom)), Image.BICUBIC)
        if blur > 0:
            out = out.convert("RGBa").filter(ImageFilter.GaussianBlur(blur * size)).convert("RGBA")
        if alpha < 1.0:
            out.putalpha(out.getchannel("A").point(lambda v: int(v * alpha)))
        img.paste(out, (round((canvas_w - out.width) / 2), round(cy + (oy - cy) * zoom + dy * size)))
        return img
    img.alpha_composite(out, (0, oy))
    return img


def _pill(layer: Image.Image, box, st, ss: int = 4,
          box_scale: float = 1.0, alpha_mult: float = 1.0):
    """Anti-aliased rounded rectangle via supersampling, composited onto `layer`."""
    x0, y0, x1, y1 = [int(round(v)) for v in box]
    pad = 2
    w, h = x1 - x0 + pad * 2, y1 - y0 + pad * 2
    big = Image.new("RGBA", (w * ss, h * ss), (0, 0, 0, 0))
    d = ImageDraw.Draw(big)
    rect = (pad * ss, pad * ss, (w - pad) * ss - 1, (h - pad) * ss - 1)
    r = int(st["border_radius"] * box_scale * ss)
    alpha = int(round(255 * max(0.0, min(1.0, alpha_mult))))
    if st["box_fill"]:
        d.rounded_rectangle(rect, radius=r, fill=_rgb(st["highlight_color"], alpha))
    if st["box_stroke"]:
        d.rounded_rectangle(rect, radius=r,
                            outline=_rgb(st["box_stroke_color"], alpha),
                            width=int(st["box_stroke_width"] * box_scale * ss))
    small = big.resize((w, h), Image.LANCZOS)
    dx, dy = x0 - pad, y0 - pad
    if dx < 0 or dy < 0:
        small = small.crop((max(0, -dx), max(0, -dy), w, h))
        dx, dy = max(0, dx), max(0, dy)
    layer.alpha_composite(small, (dx, dy))


def write_state_pngs(phrases, timeline, style, out_dir: Path):
    """Render each unique state once; return list of (png_path, duration)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    cache: dict = {}
    segs = []
    for key, t0, t1 in timeline:
        if key not in cache:
            p = out_dir / (f"s_{len(cache):05d}.png")
            if key is None:
                img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            else:
                pi, wi, anim_t = key
                img = render_state(phrases[pi]["words"], wi, style, anim_t=anim_t)
            img.save(p, compress_level=1)
            cache[key] = p
        segs.append((cache[key], t1 - t0))
    return segs
