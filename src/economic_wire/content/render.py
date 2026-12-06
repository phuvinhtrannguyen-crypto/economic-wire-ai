"""Magazine-grade Pillow PNG cover renderer (`1200 x 675`) with atmospheric lighting."""

from __future__ import annotations

import io
import math
import re
import unicodedata
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont
from pydantic import BaseModel, Field, field_validator

from economic_wire.content.templates import (
    RGB,
    TEMPLATE_THEMES,
    Palette,
    TemplateTheme,
    get_topic_label,
    get_verification_badge,
)
from economic_wire.desks import (
    TOPIC_LABELS_JA,
    VERIFICATION_LABELS_JA,
    contains_cjk,
    get_country_desk,
)
from economic_wire.models import (
    CardRenderRequest,
    CardRenderResult,
    CardTemplate,
    PostLanguage,
    Topic,
)

DEFAULT_FONTS_DIR = Path(__file__).resolve().parents[3] / "assets" / "fonts"
_FONT_FILES = {
    "regular": "BeVietnamPro-Regular.ttf",
    "medium": "BeVietnamPro-Medium.ttf",
    "semibold": "BeVietnamPro-SemiBold.ttf",
    "bold": "BeVietnamPro-Bold.ttf",
}
_CJK_FONT_FILES = {
    "regular": "MPLUS1p-Regular.ttf",
    "medium": "MPLUS1p-Regular.ttf",
    "semibold": "MPLUS1p-Bold.ttf",
    "bold": "MPLUS1p-Bold.ttf",
}
_CJK_UNIT_RE = re.compile(
    r"[\u3000-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uff00-\uffef]"
    r"[。、\uff0e\uff0c・\uff1a\uff1b\uff1f\uff01\uff09」』】\uff05%]*"
    r"|[^\s\u3000-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uff00-\uffef]+"
)
_GLYPH_FALLBACKS: dict[str, str] = {
    "↑": "+",
    "↓": "-",
    "▲": "+",
    "▼": "-",
    "→": "->",
    "←": "<-",
    "≥": ">=",
    "≤": "<=",
    "≈": "~",
    "±": "+/-",
    "•": "•",
    "·": "·",
    "\u2014": "-",
    "\u2013": "-",
    "…": "...",
    "\u200b": "",
    "\u200c": "",
    "\u200d": "",
    "\ufe0e": "",
    "\ufe0f": "",
}

# Topic-specific editorial glow pairs (primary_glow, secondary_glow)
_TOPIC_AMBIENT: dict[Topic, tuple[RGB, RGB]] = {
    Topic.MONETARY_POLICY: ((14, 165, 233), (99, 102, 241)),  # Sky Cyan + Indigo
    Topic.INFLATION: ((245, 158, 11), (239, 68, 68)),  # Amber Gold + Crimson
    Topic.JOBS: ((16, 185, 129), (14, 165, 233)),  # Emerald + Cyan
    Topic.GDP: ((16, 185, 129), (56, 189, 248)),  # Emerald + Sky
    Topic.FX: ((56, 189, 248), (129, 140, 248)),  # Cyan + Periwinkle
    Topic.GOLD: ((251, 191, 36), (217, 119, 6)),  # Bullion Gold + Deep Amber
    Topic.EQUITIES: ((34, 197, 94), (59, 130, 246)),  # Market Green + Royal Blue
    Topic.CRYPTO: ((139, 92, 246), (6, 182, 212)),  # Electric Violet + Cyan
    Topic.TRADE: ((56, 189, 248), (20, 184, 166)),  # Sky + Teal
    Topic.CORPORATE: ((96, 165, 250), (148, 163, 184)),  # Steel Blue + Slate
    Topic.OTHER: ((56, 189, 248), (99, 102, 241)),
}


class VerifiedSeriesPoint(BaseModel):
    """Single verified data point for optional chart rendering."""

    label: str = Field(min_length=1)
    value: float

    @field_validator("value")
    @classmethod
    def _validate_finite(cls, val: float) -> float:
        if not math.isfinite(val):
            raise ValueError("Series value must be finite")
        return val


class VerifiedSeries(BaseModel):
    """Verified numeric series with mandatory axis unit and source attribution."""

    title: str = Field(min_length=1)
    unit: str = Field(min_length=1)
    source: str = Field(min_length=1)
    points: list[VerifiedSeriesPoint] = Field(min_length=2, max_length=24)


class _FontLoader:
    """Cached Pillow TrueType loader backed by bundled OFL Latin/VI & CJK fonts."""

    def __init__(self, fonts_dir: Path | None = None, *, prefer_cjk: bool = False) -> None:
        self.fonts_dir = fonts_dir or DEFAULT_FONTS_DIR
        self.prefer_cjk = prefer_cjk
        self._cache: dict[tuple[str, int, bool], ImageFont.FreeTypeFont] = {}

    def get(self, weight: str, size: int, *, cjk: bool | None = None) -> ImageFont.FreeTypeFont:
        use_cjk = self.prefer_cjk if cjk is None else cjk
        key = (weight, max(10, size), use_cjk)
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        if use_cjk:
            cjk_name = _CJK_FONT_FILES.get(weight, _CJK_FONT_FILES["regular"])
            cjk_path = self.fonts_dir / cjk_name
            if cjk_path.is_file():
                font = ImageFont.truetype(str(cjk_path), key[1])
                self._cache[key] = font
                return font
        filename = _FONT_FILES.get(weight, _FONT_FILES["regular"])
        font_path = self.fonts_dir / filename
        if not font_path.is_file():
            raise FileNotFoundError(f"Required bundled font not found: {font_path}")
        font = ImageFont.truetype(str(font_path), key[1])
        self._cache[key] = font
        return font


def _sanitize_text_for_font(text: str, font: ImageFont.FreeTypeFont) -> str:
    """Normalize NFC and strip/replace characters unsupported by the font (no tofu boxes)."""
    normalized = unicodedata.normalize("NFC", text)
    out: list[str] = []
    for ch in normalized:
        if ch in _GLYPH_FALLBACKS:
            out.append(_GLYPH_FALLBACKS[ch])
            continue
        if ch in {"\n", "\t"}:
            out.append(" ")
            continue
        if ch.isspace():
            out.append(" ")
            continue
        mask = font.getmask(ch)
        w, h = mask.size
        if w > 0 and h > 0:
            out.append(ch)
    return " ".join("".join(out).split())


def _text_size(
    draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont
) -> tuple[int, int]:
    if not text:
        return 0, 0
    left, top, right, bottom = draw.textbbox((0, 0), text, font=font)
    return int(right - left), int(bottom - top)


def _truncate_single_line(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont,
    max_width: int,
) -> str:
    clean = _sanitize_text_for_font(text, font)
    if not clean:
        return ""
    w, _ = _text_size(draw, clean, font)
    if w <= max_width:
        return clean

    ellipsis = "..."
    words = clean.split(" ")
    if len(words) > 1:
        kept: list[str] = []
        for word in words:
            cand = " ".join([*kept, word]) + ellipsis
            cw, _ = _text_size(draw, cand, font)
            if cw <= max_width:
                kept.append(word)
            else:
                break
        if kept:
            return " ".join(kept).rstrip(",;:-") + ellipsis

    acc: list[str] = []
    for ch in clean:
        cand = "".join([*acc, ch]) + ellipsis
        cw, _ = _text_size(draw, cand, font)
        if cw <= max_width:
            acc.append(ch)
        else:
            break
    return ("".join(acc) + ellipsis) if acc else ""


def _tokenize_wrappable(clean: str) -> list[tuple[str, bool]]:
    """Split text into wrappable `(token, is_cjk)` units so CJK wraps cleanly without spaces."""
    units: list[tuple[str, bool]] = []
    for match in _CJK_UNIT_RE.finditer(clean):
        tok = match.group(0)
        units.append((tok, contains_cjk(tok)))
    return units


def _join_unit(current: str, cur_was_cjk: bool, unit: str, unit_is_cjk: bool) -> str:
    if not current:
        return unit
    if cur_was_cjk or unit_is_cjk:
        return f"{current}{unit}"
    return f"{current} {unit}"


def _wrap_text_to_box(
    draw: ImageDraw.ImageDraw,
    text: str,
    loader: _FontLoader,
    *,
    weight: str,
    start_size: int,
    min_size: int,
    max_width: int,
    max_height: int,
    max_lines: int,
    line_spacing_ratio: float = 1.22,
) -> tuple[list[str], ImageFont.FreeTypeFont, int]:
    """Wrap Latin/VI words and Japanese CJK characters to fit `(max_width, max_height)`."""
    for size in range(start_size, min_size - 1, -2):
        font = loader.get(weight, size)
        clean = _sanitize_text_for_font(text, font)
        if not clean:
            return [], font, int(size * line_spacing_ratio)

        units = _tokenize_wrappable(clean)
        lines: list[str] = []
        current = ""
        cur_cjk = False
        overflowed_word = False

        for unit, is_cjk in units:
            cand = _join_unit(current, cur_cjk, unit, is_cjk)
            cw, _ = _text_size(draw, cand, font)
            if cw <= max_width:
                current = cand
                cur_cjk = is_cjk
            else:
                if current:
                    lines.append(current)
                    current = unit
                    cur_cjk = is_cjk
                    ww, _ = _text_size(draw, unit, font)
                    if ww > max_width:
                        overflowed_word = True
                        break
                else:
                    overflowed_word = True
                    break
        if current and not overflowed_word:
            lines.append(current)

        line_height = round(size * line_spacing_ratio)
        total_height = len(lines) * line_height
        if not overflowed_word and len(lines) <= max_lines and total_height <= max_height:
            return lines, font, line_height

    font = loader.get(weight, min_size)
    clean = _sanitize_text_for_font(text, font)
    line_height = max(14, round(min_size * line_spacing_ratio))
    allowed_lines = max(1, min(max_lines, max_height // line_height))
    units = _tokenize_wrappable(clean)
    lines = []
    current = ""
    cur_cjk = False
    idx = 0
    while idx < len(units):
        unit, is_cjk = units[idx]
        cand = _join_unit(current, cur_cjk, unit, is_cjk)
        cw, _ = _text_size(draw, cand, font)
        if cw <= max_width:
            current = cand
            cur_cjk = is_cjk
            idx += 1
        else:
            if current:
                lines.append(current)
                current = ""
                cur_cjk = False
                if len(lines) >= allowed_lines:
                    break
            else:
                lines.append(_truncate_single_line(draw, unit, font, max_width))
                idx += 1
                if len(lines) >= allowed_lines:
                    break
    if current and len(lines) < allowed_lines:
        lines.append(current)

    if len(lines) == allowed_lines and idx < len(units):
        tail = "".join(
            u if cjk else f" {u}" for u, cjk in units[idx:]
        ).strip()
        remaining = _join_unit(lines[-1], contains_cjk(lines[-1]), tail, contains_cjk(tail))
        lines[-1] = _truncate_single_line(draw, remaining, font, max_width)
    elif len(lines) > allowed_lines:
        lines = lines[:allowed_lines]
        lines[-1] = _truncate_single_line(draw, lines[-1], font, max_width)

    return lines, font, line_height


def _render_magazine_backdrop(
    width: int,
    height: int,
    topic: Topic,
    template: CardTemplate,
) -> Image.Image:
    """Create a rich atmospheric dark-editorial canvas with blurred orbs & geometry."""
    base = Image.new("RGBA", (width, height), (6, 10, 20, 255))
    b_draw = ImageDraw.Draw(base)

    # Smooth vertical dark gradient (#050913 -> #0B1426 -> #070C18)
    for y in range(height):
        t = y / max(1, height - 1)
        mid_boost = math.sin(t * math.pi)
        r = int(5 + 7 * mid_boost)
        g = int(9 + 13 * mid_boost)
        b = int(19 + 22 * mid_boost)
        b_draw.line((0, y, width, y), fill=(r, g, b, 255))

    primary_rgb, secondary_rgb = _TOPIC_AMBIENT.get(topic, _TOPIC_AMBIENT[Topic.OTHER])
    if template == CardTemplate.BREAKING:
        primary_rgb = (244, 63, 94)
        secondary_rgb = (249, 115, 22)

    # Ambient blurred glow layer
    glow = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    g_draw = ImageDraw.Draw(glow)
    # Top-right focal nebula
    g_draw.ellipse(
        (int(width * 0.54), -int(height * 0.28), int(width * 1.12), int(height * 0.68)),
        fill=(*primary_rgb, 78),
    )
    # Bottom-left counter glow
    g_draw.ellipse(
        (-int(width * 0.18), int(height * 0.45), int(width * 0.46), int(height * 1.22)),
        fill=(*secondary_rgb, 52),
    )
    # Subtle center highlight
    g_draw.ellipse(
        (int(width * 0.25), int(height * 0.10), int(width * 0.78), int(height * 0.75)),
        fill=(*primary_rgb, 24),
    )
    glow = glow.filter(ImageFilter.GaussianBlur(radius=84))
    base = Image.alpha_composite(base, glow)

    # Crisp architectural dot-matrix & abstract editorial geometry (purely decorative, no axes)
    geo = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    geo_draw = ImageDraw.Draw(geo)

    step = 40
    for gx in range(28, width - 20, step):
        for gy in range(28, height - 20, step):
            geo_draw.point((gx, gy), fill=(148, 163, 184, 24))

    # Abstract topic motif on right side (concentric orbital arcs & diagonal light beams)
    cx, cy = int(width * 0.84), int(height * 0.46)
    for idx, radius in enumerate((95, 155, 220, 290)):
        alpha = max(10, 34 - idx * 6)
        geo_draw.ellipse(
            (cx - radius, cy - radius, cx + radius, cy + radius),
            outline=(*primary_rgb, alpha),
            width=1 if idx % 2 else 2,
        )

    for offset in (-120, -40, 40, 120):
        geo_draw.line(
            (int(width * 0.60) + offset, 0, int(width * 0.96) + offset, height),
            fill=(*secondary_rgb, 16),
            width=1,
        )

    return Image.alpha_composite(base, geo)


def _draw_pill_rgba(
    draw: ImageDraw.ImageDraw,
    x: int,
    y: int,
    text: str,
    font: ImageFont.FreeTypeFont,
    *,
    bg: tuple[int, int, int, int],
    fg: RGB,
    border: tuple[int, int, int, int] | None = None,
    dot_color: RGB | None = None,
    pad_x: int = 14,
    pad_y: int = 7,
    max_width: int = 260,
) -> int:
    dot_space = 14 if dot_color is not None else 0
    fitted = _truncate_single_line(draw, text, font, max(40, max_width - 2 * pad_x - dot_space))
    tw, th = _text_size(draw, fitted, font)
    box_w = tw + 2 * pad_x + dot_space
    box_h = th + 2 * pad_y
    draw.rounded_rectangle(
        (x, y, x + box_w, y + box_h),
        radius=box_h // 2,
        fill=bg,
        outline=border,
        width=1 if border else 0,
    )
    if dot_color is not None:
        dy = y + box_h // 2
        dx = x + pad_x + 3
        draw.ellipse((dx - 4, dy - 4, dx + 4, dy + 4), fill=(*dot_color, 255))

    left, top, _right, bottom = draw.textbbox((0, 0), fitted, font=font)
    text_x = x + pad_x + dot_space - left
    text_y = y + (box_h - (bottom - top)) // 2 - top
    draw.text((text_x, text_y), fitted, font=font, fill=(*fg, 255))
    return box_w


def _draw_brand_emblem(
    draw: ImageDraw.ImageDraw,
    x: int,
    y: int,
    size: int,
    accent: RGB,
) -> None:
    """Draw a sleek magazine masthead emblem."""
    draw.rounded_rectangle(
        (x, y, x + size, y + size),
        radius=10,
        fill=(accent[0], accent[1], accent[2], 36),
        outline=(*accent, 210),
        width=2,
    )
    mid_y = y + size // 2
    pts = [
        (x + int(size * 0.18), mid_y + 2),
        (x + int(size * 0.35), mid_y + 2),
        (x + int(size * 0.46), y + int(size * 0.24)),
        (x + int(size * 0.58), y + int(size * 0.76)),
        (x + int(size * 0.70), mid_y - 2),
        (x + int(size * 0.84), mid_y - 2),
    ]
    draw.line(pts, fill=(*accent, 255), width=3, joint="curve")


def _draw_delta_badge(
    draw: ImageDraw.ImageDraw,
    x: int,
    y: int,
    delta_text: str,
    is_positive: bool | None,
    font: ImageFont.FreeTypeFont,
    max_width: int,
) -> None:
    stripped = delta_text.strip()
    if is_positive is None:
        if stripped.startswith(("+", "↑", "▲")):
            inferred_pos: bool | None = True
        elif stripped.startswith(("-", "↓", "▼")):
            inferred_pos = False
        else:
            inferred_pos = None
    else:
        inferred_pos = is_positive

    if inferred_pos is True:
        bg, fg = (16, 68, 46, 210), Palette.GREEN
    elif inferred_pos is False:
        bg, fg = (68, 20, 30, 210), Palette.RED
    else:
        bg, fg = (30, 41, 59, 210), Palette.TEXT_SECONDARY

    clean_delta = _sanitize_text_for_font(stripped.lstrip("↑↓▲▼ "), font)
    fitted = _truncate_single_line(draw, clean_delta, font, max(40, max_width - 42))
    tw, th = _text_size(draw, fitted, font)
    arrow_space = 18 if inferred_pos is not None else 0
    box_w = min(max_width, tw + 28 + arrow_space)
    box_h = th + 16
    draw.rounded_rectangle(
        (x, y, x + box_w, y + box_h),
        radius=10,
        fill=bg,
        outline=(*fg, 190),
        width=1,
    )

    text_start_x = x + 14
    if inferred_pos is True:
        cx = x + 18
        cy = y + box_h // 2
        draw.polygon([(cx, cy - 5), (cx - 5, cy + 4), (cx + 5, cy + 4)], fill=(*fg, 255))
        text_start_x = x + 30
    elif inferred_pos is False:
        cx = x + 18
        cy = y + box_h // 2
        draw.polygon([(cx, cy + 5), (cx - 5, cy - 4), (cx + 5, cy - 4)], fill=(*fg, 255))
        text_start_x = x + 30

    left, top, _, bottom = draw.textbbox((0, 0), fitted, font=font)
    draw.text(
        (text_start_x - left, y + (box_h - (bottom - top)) // 2 - top),
        fitted,
        font=font,
        fill=(*fg, 255),
    )


def _draw_verified_series_chart(
    draw: ImageDraw.ImageDraw,
    box: tuple[int, int, int, int],
    series: VerifiedSeries,
    loader: _FontLoader,
    accent: RGB,
) -> None:
    """Render an honest bar chart ONLY when verified series data is explicitly supplied."""
    x0, y0, x1, y1 = box
    draw.rounded_rectangle(
        box,
        radius=14,
        fill=(8, 13, 25, 220),
        outline=(*Palette.BORDER, 200),
        width=1,
    )
    title_font = loader.get("semibold", 14)
    axis_font = loader.get("regular", 12)

    title_str = _truncate_single_line(
        draw, f"{series.title} ({series.unit})", title_font, x1 - x0 - 28
    )
    draw.text((x0 + 14, y0 + 10), title_str, font=title_font, fill=(*Palette.TEXT_SECONDARY, 255))

    values = [p.value for p in series.points]
    min_v = min(0.0, min(values))
    max_v = max(values)
    span = max(max_v - min_v, 1e-6)

    chart_left = x0 + 58
    chart_right = x1 - 16
    chart_top = y0 + 38
    chart_bottom = y1 - 40

    draw.line(
        (chart_left, chart_bottom, chart_right, chart_bottom),
        fill=(*Palette.BORDER, 220),
        width=1,
    )
    draw.line(
        (chart_left, chart_top, chart_right, chart_top),
        fill=(*Palette.BORDER_SUBTLE, 180),
        width=1,
    )

    max_lbl = _truncate_single_line(draw, f"{max_v:g}", axis_font, 44)
    min_lbl = _truncate_single_line(draw, f"{min_v:g}", axis_font, 44)
    draw.text((x0 + 10, chart_top - 6), max_lbl, font=axis_font, fill=(*Palette.TEXT_MUTED, 255))
    draw.text(
        (x0 + 10, chart_bottom - 10), min_lbl, font=axis_font, fill=(*Palette.TEXT_MUTED, 255)
    )

    count = len(series.points)
    avail_w = max(40, chart_right - chart_left)
    slot_w = avail_w / count
    bar_w = max(8, int(slot_w * 0.56))

    for idx, pt in enumerate(series.points):
        ratio = (pt.value - min_v) / span
        bar_h = max(3, int(ratio * (chart_bottom - chart_top)))
        bx0 = int(chart_left + idx * slot_w + (slot_w - bar_w) / 2)
        bx1 = bx0 + bar_w
        by0 = chart_bottom - bar_h
        is_last = idx == count - 1
        fill_color = (*accent, 235) if is_last else (accent[0], accent[1], accent[2], 95)
        outline_color = (*accent, 255) if is_last else (*Palette.BORDER, 180)
        draw.rounded_rectangle(
            (bx0, by0, bx1, chart_bottom),
            radius=4,
            fill=fill_color,
            outline=outline_color,
            width=1,
        )
        if idx in {0, count - 1} or count <= 6:
            lbl = _truncate_single_line(draw, pt.label, axis_font, max(28, int(slot_w + 10)))
            lw, _ = _text_size(draw, lbl, axis_font)
            lx = max(x0 + 8, min(x1 - lw - 8, int(bx0 + bar_w / 2 - lw / 2)))
            draw.text(
                (lx, chart_bottom + 6), lbl, font=axis_font, fill=(*Palette.TEXT_MUTED, 255)
            )

    src_lbl = _truncate_single_line(draw, f"Source: {series.source}", axis_font, x1 - x0 - 28)
    draw.text((x0 + 14, y1 - 20), src_lbl, font=axis_font, fill=(*Palette.TEXT_MUTED, 255))


def _build_alt_text(request: CardRenderRequest, theme: TemplateTheme) -> str:
    """Generate descriptive alt_text suitable for accessibility."""
    topic_label = get_topic_label(request.topic, request.language)
    badge_label, _, _ = get_verification_badge(request.verification_badge, request.language)
    parts: list[str] = [
        f"{request.brand_name} ({theme.badge_label_en} | {badge_label} | "
        f"{topic_label}): {request.headline.strip()}."
    ]
    if request.subtitle.strip():
        parts.append(request.subtitle.strip().rstrip(".") + ".")
    if request.metric_value:
        metric_desc = f"{request.metric_label}: {request.metric_value}".strip(": ")
        if request.metric_delta:
            metric_desc += f" ({request.metric_delta})"
        parts.append(metric_desc + ".")
    if request.bullet_points:
        joined_bullets = "; ".join(b.strip() for b in request.bullet_points[:4] if b.strip())
        if joined_bullets:
            parts.append(joined_bullets + ".")
    footer_bits = [
        bit.strip()
        for bit in (request.source_attribution, request.timestamp_label)
        if bit.strip()
    ]
    if footer_bits:
        parts.append(" | ".join(footer_bits) + ".")
    return " ".join(parts)


def render_card(
    request: CardRenderRequest,
    *,
    output_dir: Path | None = None,
    fonts_dir: Path | None = None,
    verified_series: VerifiedSeries | None = None,
) -> CardRenderResult:
    """Render a `1200 x 675` magazine-grade cover PNG without overflow or fake charts."""
    theme = TEMPLATE_THEMES[request.template]
    use_cjk = request.article_language.lower() in {"ja", "zh", "ko"} or contains_cjk(
        f"{request.headline}{request.subtitle}{''.join(request.bullet_points)}"
    )
    loader = _FontLoader(fonts_dir, prefer_cjk=use_cjk)
    width, height = request.width, request.height

    primary_glow, secondary_glow = _TOPIC_AMBIENT.get(request.topic, _TOPIC_AMBIENT[Topic.OTHER])
    accent = Palette.RED if request.template == CardTemplate.BREAKING else primary_glow

    # 1. Atmospheric backdrop + light orbs + geometric cover texture
    canvas = _render_magazine_backdrop(width, height, request.topic, request.template)

    # 2. Frosted dark-glass editorial frame
    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    pad_outer_x = 34
    pad_outer_y = 26
    frame_box = (pad_outer_x, pad_outer_y, width - pad_outer_x, height - pad_outer_y)
    frame_border = (
        (*Palette.RED, 190)
        if request.template == CardTemplate.BREAKING
        else (148, 163, 184, 58)
    )
    draw.rounded_rectangle(
        frame_box,
        radius=24,
        fill=(11, 18, 33, 198),
        outline=frame_border,
        width=2 if request.template == CardTemplate.BREAKING else 1,
    )

    # Glowing top accent bar clipped neatly inside top edge
    bar_margin = pad_outer_x + 26
    draw.rounded_rectangle(
        (bar_margin, pad_outer_y, bar_margin + 180, pad_outer_y + 4),
        radius=2,
        fill=(*accent, 255),
    )

    content_x = pad_outer_x + 40
    body_right = width - pad_outer_x - 40
    body_w = body_right - content_x

    # 3. Magazine Masthead Header
    header_y = pad_outer_y + 28
    _draw_brand_emblem(draw, content_x, header_y, 40, accent)
    brand_font = loader.get("bold", 20, cjk=False)
    brand_str = _truncate_single_line(draw, request.brand_name.upper(), brand_font, 250)
    draw.text(
        (content_x + 52, header_y + 9),
        brand_str,
        font=brand_font,
        fill=(*Palette.TEXT_PRIMARY, 255),
    )
    brand_w, _ = _text_size(draw, brand_str, brand_font)

    desk = get_country_desk(request.region)
    pill_font = loader.get("semibold", 13)
    if request.region and request.region.upper() != "GLOBAL":
        _draw_pill_rgba(
            draw,
            content_x + 64 + brand_w,
            header_y + 4,
            desk.card_desk_label,
            pill_font,
            bg=(15, 23, 42, 220),
            fg=Palette.TEXT_PRIMARY,
            border=(*secondary_glow, 165),
            pad_x=12,
            pad_y=8,
            max_width=210,
        )

    is_ja = request.article_language.lower() == "ja"
    topic_label = (
        TOPIC_LABELS_JA.get(request.topic, "マクロ経済")
        if is_ja
        else get_topic_label(request.topic, request.language)
    )
    _, ver_bg, ver_fg = get_verification_badge(request.verification_badge, request.language)
    ver_label = (
        VERIFICATION_LABELS_JA.get(request.verification_badge, "検証済み")
        if is_ja
        else get_verification_badge(request.verification_badge, request.language)[0]
    )
    meta_label = request.read_time_label.strip() or (
        theme.badge_label_vi
        if request.language == PostLanguage.VI
        else theme.badge_label_en
    )

    pills: list[
        tuple[str, tuple[int, int, int, int], RGB, tuple[int, int, int, int], RGB | None]
    ] = [
        (
            topic_label,
            (accent[0], accent[1], accent[2], 32),
            accent,
            (*accent, 145),
            accent,
        ),
        (
            meta_label,
            (30, 41, 59, 190),
            Palette.TEXT_SECONDARY,
            (100, 116, 139, 95),
            None,
        ),
        (
            ver_label,
            (*ver_bg, 210),
            ver_fg,
            (*ver_fg, 150),
            ver_fg,
        ),
    ]

    est_widths: list[int] = []
    for lbl, _, _, _, dot in pills:
        tw, _ = _text_size(draw, _truncate_single_line(draw, lbl, pill_font, 230), pill_font)
        est_widths.append(tw + 28 + (14 if dot else 0))

    cursor_x = max(content_x + 330, body_right - sum(est_widths) - 10 * (len(pills) - 1))
    for lbl, p_bg, p_fg, p_border, p_dot in pills:
        used = _draw_pill_rgba(
            draw,
            cursor_x,
            header_y + 4,
            lbl,
            pill_font,
            bg=p_bg,
            fg=p_fg,
            border=p_border,
            dot_color=p_dot,
            pad_x=14,
            pad_y=8,
            max_width=245,
        )
        cursor_x += used + 10

    divider_y = header_y + 56
    draw.line(
        (content_x, divider_y, body_right, divider_y),
        fill=(148, 163, 184, 42),
        width=1,
    )

    body_top = divider_y + 26
    footer_y = height - pad_outer_y - 58
    body_bottom = footer_y - 20
    body_h = body_bottom - body_top

    # 4. Editorial Body Layouts
    if request.template == CardTemplate.DAILY_RECAP:
        hl_lines, hl_font, hl_lh = _wrap_text_to_box(
            draw,
            request.headline,
            loader,
            weight="bold",
            start_size=38,
            min_size=24,
            max_width=body_w,
            max_height=96,
            max_lines=2,
        )
        cur_y = body_top
        for line in hl_lines:
            draw.text((content_x, cur_y), line, font=hl_font, fill=(*Palette.TEXT_PRIMARY, 255))
            cur_y += hl_lh

        cur_y += 14
        items = [b.strip() for b in request.bullet_points if b.strip()][:5]
        if items:
            slot_gap = 10
            avail_h = max(80, body_bottom - cur_y)
            slot_h = min(64, max(44, (avail_h - slot_gap * (len(items) - 1)) // len(items)))
            num_font = loader.get("bold", 17)
            for idx, item in enumerate(items, start=1):
                row_y0 = cur_y + (idx - 1) * (slot_h + slot_gap)
                row_y1 = row_y0 + slot_h
                if row_y1 > body_bottom:
                    break
                draw.rounded_rectangle(
                    (content_x, row_y0, body_right, row_y1),
                    radius=14,
                    fill=(17, 27, 46, 188),
                    outline=(148, 163, 184, 48),
                    width=1,
                )
                badge_x = content_x + 14
                badge_y = row_y0 + (slot_h - 32) // 2
                draw.rounded_rectangle(
                    (badge_x, badge_y, badge_x + 32, badge_y + 32),
                    radius=9,
                    fill=(accent[0], accent[1], accent[2], 42),
                    outline=(*accent, 140),
                    width=1,
                )
                num_str = f"0{idx}" if idx < 10 else str(idx)
                nw, nh = _text_size(draw, num_str, num_font)
                draw.text(
                    (badge_x + (32 - nw) // 2, badge_y + (32 - nh) // 2 - 2),
                    num_str,
                    font=num_font,
                    fill=(*accent, 255),
                )
                item_lines, item_font, item_lh = _wrap_text_to_box(
                    draw,
                    item,
                    loader,
                    weight="medium",
                    start_size=19,
                    min_size=15,
                    max_width=body_w - 78,
                    max_height=slot_h - 10,
                    max_lines=2,
                )
                text_y = row_y0 + max(6, (slot_h - len(item_lines) * item_lh) // 2)
                for il in item_lines:
                    draw.text(
                        (content_x + 60, text_y),
                        il,
                        font=item_font,
                        fill=(*Palette.TEXT_PRIMARY, 255),
                    )
                    text_y += item_lh
    else:
        has_metric = bool(request.metric_value.strip())
        has_chart = verified_series is not None
        show_right_pod = has_metric or has_chart
        right_pod_w = min(400, int(body_w * 0.37)) if show_right_pod else 0
        left_w = body_w - (right_pod_w + 32 if show_right_pod else 0)

        # Hero Editorial Headline
        hl_lines, hl_font, hl_lh = _wrap_text_to_box(
            draw,
            request.headline,
            loader,
            weight="bold",
            start_size=50 if not show_right_pod else 44,
            min_size=28,
            max_width=left_w,
            max_height=int(body_h * 0.54),
            max_lines=4,
            line_spacing_ratio=1.18,
        )
        cur_y = body_top + 4
        for line in hl_lines:
            draw.text((content_x, cur_y), line, font=hl_font, fill=(*Palette.TEXT_PRIMARY, 255))
            cur_y += hl_lh

        # Editorial Deck / Subtitle directly beneath headline
        deck_source = request.subtitle.strip()
        bullets = [b.strip() for b in request.bullet_points if b.strip()]
        if not deck_source and bullets:
            deck_source = bullets[0]
            bullets = bullets[1:]

        if deck_source and cur_y + 44 < body_bottom:
            cur_y += 14
            deck_lines, deck_font, deck_lh = _wrap_text_to_box(
                draw,
                deck_source,
                loader,
                weight="regular",
                start_size=22,
                min_size=17,
                max_width=left_w,
                max_height=min(92, body_bottom - cur_y),
                max_lines=2,
                line_spacing_ratio=1.30,
            )
            for dl in deck_lines:
                draw.text(
                    (content_x, cur_y),
                    dl,
                    font=deck_font,
                    fill=(*Palette.TEXT_SECONDARY, 238),
                )
                cur_y += deck_lh

        # Key Highlights Strip at bottom of left column
        remaining_bullets = bullets[:2]
        if remaining_bullets and cur_y + 58 <= body_bottom:
            cur_y = max(cur_y + 18, body_bottom - (62 * len(remaining_bullets)))
            for b_text in remaining_bullets:
                if cur_y + 36 > body_bottom:
                    break
                b_lines, b_font, b_lh = _wrap_text_to_box(
                    draw,
                    b_text,
                    loader,
                    weight="medium",
                    start_size=18,
                    min_size=15,
                    max_width=left_w - 22,
                    max_height=min(52, body_bottom - cur_y),
                    max_lines=2,
                )
                block_h = len(b_lines) * b_lh
                draw.rounded_rectangle(
                    (content_x, cur_y + 3, content_x + 4, cur_y + max(18, block_h - 2)),
                    radius=2,
                    fill=(*accent, 230),
                )
                for bl in b_lines:
                    draw.text(
                        (content_x + 16, cur_y),
                        bl,
                        font=b_font,
                        fill=(226, 232, 240, 230),
                    )
                    cur_y += b_lh
                cur_y += 10

        # Right-hand Frosted Glass Spotlight Pod (ONLY when real metric or verified chart exists!)
        if show_right_pod:
            pod_x0 = content_x + left_w + 32
            pod_y0 = body_top + 4
            pod_y1 = body_bottom if has_chart else min(body_bottom, pod_y0 + 250)

            draw.rounded_rectangle(
                (pod_x0, pod_y0, body_right, pod_y1),
                radius=20,
                fill=(15, 24, 44, 212),
                outline=(*accent, 130),
                width=1,
            )
            # Subtle top inner highlight bar inside pod
            draw.rounded_rectangle(
                (pod_x0 + 24, pod_y0, pod_x0 + 104, pod_y0 + 3),
                radius=1,
                fill=(*secondary_glow, 220),
            )

            inner_pad = 26
            pod_inner_w = right_pod_w - 2 * inner_pad
            val_cursor_y = pod_y0 + 24

            if has_metric:
                lbl_font = loader.get("semibold", 14)
                m_lbl = _truncate_single_line(
                    draw,
                    (request.metric_label or "HEADLINE FIGURE").upper(),
                    lbl_font,
                    pod_inner_w,
                )
                draw.text(
                    (pod_x0 + inner_pad, val_cursor_y),
                    m_lbl,
                    font=lbl_font,
                    fill=(*Palette.TEXT_MUTED, 255),
                )
                val_cursor_y += 28

                val_lines, val_font, val_lh = _wrap_text_to_box(
                    draw,
                    request.metric_value,
                    loader,
                    weight="bold",
                    start_size=58 if not has_chart else 46,
                    min_size=28,
                    max_width=pod_inner_w,
                    max_height=115,
                    max_lines=2,
                    line_spacing_ratio=1.12,
                )
                for vl in val_lines:
                    draw.text(
                        (pod_x0 + inner_pad, val_cursor_y),
                        vl,
                        font=val_font,
                        fill=(*accent, 255),
                    )
                    val_cursor_y += val_lh

                if request.metric_delta and val_cursor_y + 44 <= pod_y1 - 12:
                    _draw_delta_badge(
                        draw,
                        pod_x0 + inner_pad,
                        val_cursor_y + 10,
                        request.metric_delta,
                        request.metric_is_positive,
                        loader.get("semibold", 17),
                        pod_inner_w,
                    )
                    val_cursor_y += 56

            if verified_series is not None and pod_y1 - val_cursor_y >= 145:
                _draw_verified_series_chart(
                    draw,
                    (pod_x0 + 16, val_cursor_y + 8, body_right - 16, pod_y1 - 16),
                    verified_series,
                    loader,
                    accent,
                )

    # 5. Magazine Footer Bar
    draw.line(
        (content_x, footer_y, body_right, footer_y),
        fill=(148, 163, 184, 42),
        width=1,
    )
    footer_font = loader.get("medium", 15)
    src_text = request.source_attribution.strip() or request.brand_name
    ts_text = request.timestamp_label.strip()

    draw.ellipse(
        (content_x, footer_y + 20, content_x + 8, footer_y + 28),
        fill=(*accent, 235),
    )
    src_clean = _truncate_single_line(
        draw, f"SOURCE · {src_text.upper()}", footer_font, int(body_w * 0.56)
    )
    draw.text(
        (content_x + 16, footer_y + 14),
        src_clean,
        font=footer_font,
        fill=(*Palette.TEXT_MUTED, 255),
    )

    if ts_text:
        ts_clean = _truncate_single_line(draw, ts_text, footer_font, int(body_w * 0.40))
        ts_w, _ = _text_size(draw, ts_clean, footer_font)
        draw.text(
            (body_right - ts_w, footer_y + 14),
            ts_clean,
            font=footer_font,
            fill=(*Palette.TEXT_MUTED, 255),
        )

    final_img = Image.alpha_composite(canvas, overlay).convert("RGB")

    buf = io.BytesIO()
    final_img.save(buf, format="PNG", optimize=True)
    png_bytes = buf.getvalue()

    storage_path = f"{request.draft_id}/{request.revision}.png"
    file_path: str | None = None
    if output_dir is not None:
        target = output_dir / storage_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(png_bytes)
        file_path = str(target)

    return CardRenderResult(
        draft_id=request.draft_id,
        revision=request.revision,
        template=request.template,
        png_bytes=png_bytes,
        file_path=file_path,
        storage_path=storage_path,
        alt_text=_build_alt_text(request, theme),
        width=width,
        height=height,
    )
