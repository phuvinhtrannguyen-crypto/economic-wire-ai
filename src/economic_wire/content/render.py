"""Pillow PNG card renderer (`1200 x 675`) with zero-overflow Vietnamese typography."""

from __future__ import annotations

import io
import math
import unicodedata
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from pydantic import BaseModel, Field, field_validator

from economic_wire.content.templates import (
    RGB,
    TEMPLATE_THEMES,
    Palette,
    TemplateTheme,
    get_topic_label,
    get_verification_badge,
)
from economic_wire.models import (
    CardRenderRequest,
    CardRenderResult,
    CardTemplate,
    PostLanguage,
)

DEFAULT_FONTS_DIR = Path(__file__).resolve().parents[3] / "assets" / "fonts"
_FONT_FILES = {
    "regular": "BeVietnamPro-Regular.ttf",
    "medium": "BeVietnamPro-Medium.ttf",
    "semibold": "BeVietnamPro-SemiBold.ttf",
    "bold": "BeVietnamPro-Bold.ttf",
}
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
    "…": "...",
    "\u200b": "",
    "\u200c": "",
    "\u200d": "",
    "\ufe0e": "",
    "\ufe0f": "",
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
    """Cached Pillow TrueType loader backed by bundled OFL Vietnamese fonts."""

    def __init__(self, fonts_dir: Path | None = None) -> None:
        self.fonts_dir = fonts_dir or DEFAULT_FONTS_DIR
        self._cache: dict[tuple[str, int], ImageFont.FreeTypeFont] = {}

    def get(self, weight: str, size: int) -> ImageFont.FreeTypeFont:
        key = (weight, max(10, size))
        cached = self._cache.get(key)
        if cached is not None:
            return cached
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
    line_spacing_ratio: float = 1.24,
) -> tuple[list[str], ImageFont.FreeTypeFont, int]:
    """Wrap text and shrink font size until it fits inside `(max_width, max_height)`."""
    for size in range(start_size, min_size - 1, -2):
        font = loader.get(weight, size)
        clean = _sanitize_text_for_font(text, font)
        if not clean:
            return [], font, int(size * line_spacing_ratio)

        words = clean.split(" ")
        lines: list[str] = []
        current = ""
        overflowed_word = False

        for word in words:
            cand = f"{current} {word}".strip() if current else word
            cw, _ = _text_size(draw, cand, font)
            if cw <= max_width:
                current = cand
            else:
                if current:
                    lines.append(current)
                    current = word
                    ww, _ = _text_size(draw, word, font)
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

    # Minimum font size fallback: clamp lines and apply clean ellipsis on last allowed line.
    font = loader.get(weight, min_size)
    clean = _sanitize_text_for_font(text, font)
    line_height = max(14, round(min_size * line_spacing_ratio))
    allowed_lines = max(1, min(max_lines, max_height // line_height))
    words = clean.split(" ")
    lines = []
    current = ""
    idx = 0
    while idx < len(words):
        word = words[idx]
        cand = f"{current} {word}".strip() if current else word
        cw, _ = _text_size(draw, cand, font)
        if cw <= max_width:
            current = cand
            idx += 1
        else:
            if current:
                lines.append(current)
                current = ""
                if len(lines) >= allowed_lines:
                    break
            else:
                lines.append(_truncate_single_line(draw, word, font, max_width))
                idx += 1
                if len(lines) >= allowed_lines:
                    break
    if current and len(lines) < allowed_lines:
        lines.append(current)

    if len(lines) == allowed_lines and idx < len(words):
        remaining = f"{lines[-1]} {' '.join(words[idx:])}".strip()
        lines[-1] = _truncate_single_line(draw, remaining, font, max_width)
    elif len(lines) > allowed_lines:
        lines = lines[:allowed_lines]
        lines[-1] = _truncate_single_line(draw, lines[-1], font, max_width)

    return lines, font, line_height


def _draw_pill(
    draw: ImageDraw.ImageDraw,
    x: int,
    y: int,
    text: str,
    font: ImageFont.FreeTypeFont,
    *,
    bg: RGB,
    fg: RGB,
    border: RGB | None = None,
    pad_x: int = 16,
    pad_y: int = 8,
    max_width: int = 400,
) -> int:
    fitted = _truncate_single_line(draw, text, font, max(40, max_width - 2 * pad_x))
    tw, th = _text_size(draw, fitted, font)
    box_w = tw + 2 * pad_x
    box_h = th + 2 * pad_y
    draw.rounded_rectangle(
        (x, y, x + box_w, y + box_h),
        radius=box_h // 2,
        fill=bg,
        outline=border,
        width=1 if border else 0,
    )
    # Use anchor-free centering with bbox offset correction
    left, top, right, bottom = draw.textbbox((0, 0), fitted, font=font)
    text_x = x + (box_w - (right - left)) // 2 - left
    text_y = y + (box_h - (bottom - top)) // 2 - top
    draw.text((text_x, text_y), fitted, font=font, fill=fg)
    return box_w


def _draw_brand_mark(
    draw: ImageDraw.ImageDraw,
    x: int,
    y: int,
    size: int,
    accent: RGB,
) -> None:
    """Draw a clean geometric wire-pulse emblem (no external or media logos)."""
    draw.rounded_rectangle(
        (x, y, x + size, y + size),
        radius=8,
        fill=Palette.SURFACE_ELEVATED,
        outline=accent,
        width=2,
    )
    mid_y = y + size // 2
    pts = [
        (x + int(size * 0.16), mid_y + 2),
        (x + int(size * 0.34), mid_y + 2),
        (x + int(size * 0.45), y + int(size * 0.24)),
        (x + int(size * 0.57), y + int(size * 0.74)),
        (x + int(size * 0.69), mid_y - 2),
        (x + int(size * 0.84), mid_y - 2),
    ]
    draw.line(pts, fill=accent, width=3, joint="curve")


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
        bg, fg = Palette.GREEN_BG, Palette.GREEN
    elif inferred_pos is False:
        bg, fg = Palette.URGENT_BG, Palette.RED
    else:
        bg, fg = Palette.SURFACE_ELEVATED, Palette.TEXT_SECONDARY

    clean_delta = _sanitize_text_for_font(stripped.lstrip("↑↓▲▼ "), font)
    fitted = _truncate_single_line(draw, clean_delta, font, max(40, max_width - 42))
    tw, th = _text_size(draw, fitted, font)
    arrow_space = 18 if inferred_pos is not None else 0
    box_w = min(max_width, tw + 28 + arrow_space)
    box_h = th + 16
    draw.rounded_rectangle((x, y, x + box_w, y + box_h), radius=10, fill=bg, outline=fg, width=1)

    text_start_x = x + 14
    if inferred_pos is True:
        cx = x + 18
        cy = y + box_h // 2
        draw.polygon([(cx, cy - 5), (cx - 5, cy + 4), (cx + 5, cy + 4)], fill=fg)
        text_start_x = x + 30
    elif inferred_pos is False:
        cx = x + 18
        cy = y + box_h // 2
        draw.polygon([(cx, cy + 5), (cx - 5, cy - 4), (cx + 5, cy - 4)], fill=fg)
        text_start_x = x + 30

    left, top, _, bottom = draw.textbbox((0, 0), fitted, font=font)
    draw.text(
        (text_start_x - left, y + (box_h - (bottom - top)) // 2 - top),
        fitted,
        font=font,
        fill=fg,
    )


def _draw_verified_series_chart(
    draw: ImageDraw.ImageDraw,
    box: tuple[int, int, int, int],
    series: VerifiedSeries,
    loader: _FontLoader,
    accent: RGB,
) -> None:
    """Render a minimal, honest bar chart ONLY from verified series data."""
    x0, y0, x1, y1 = box
    draw.rounded_rectangle(
        box,
        radius=12,
        fill=Palette.BG,
        outline=Palette.BORDER,
        width=1,
    )
    title_font = loader.get("semibold", 15)
    axis_font = loader.get("regular", 13)

    title_str = _truncate_single_line(
        draw, f"{series.title} ({series.unit})", title_font, x1 - x0 - 28
    )
    draw.text((x0 + 14, y0 + 10), title_str, font=title_font, fill=Palette.TEXT_SECONDARY)

    values = [p.value for p in series.points]
    min_v = min(0.0, min(values))
    max_v = max(values)
    span = max(max_v - min_v, 1e-6)

    chart_left = x0 + 62
    chart_right = x1 - 18
    chart_top = y0 + 40
    chart_bottom = y1 - 44

    # Gridlines & Y-axis min/max labels
    draw.line((chart_left, chart_bottom, chart_right, chart_bottom), fill=Palette.BORDER, width=1)
    draw.line((chart_left, chart_top, chart_right, chart_top), fill=Palette.BORDER_SUBTLE, width=1)

    max_lbl = _truncate_single_line(draw, f"{max_v:g}", axis_font, 48)
    min_lbl = _truncate_single_line(draw, f"{min_v:g}", axis_font, 48)
    draw.text((x0 + 10, chart_top - 6), max_lbl, font=axis_font, fill=Palette.TEXT_MUTED)
    draw.text((x0 + 10, chart_bottom - 10), min_lbl, font=axis_font, fill=Palette.TEXT_MUTED)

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
        fill_color = accent if idx == count - 1 else Palette.CYAN_DIM
        outline_color = accent if idx == count - 1 else Palette.BORDER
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
            draw.text((lx, chart_bottom + 6), lbl, font=axis_font, fill=Palette.TEXT_MUTED)

    src_lbl = _truncate_single_line(
        draw, f"Source: {series.source}", axis_font, x1 - x0 - 28
    )
    draw.text((x0 + 14, y1 - 22), src_lbl, font=axis_font, fill=Palette.TEXT_MUTED)


def _build_alt_text(request: CardRenderRequest, theme: TemplateTheme) -> str:
    """Generate rich bilingual/descriptive alt_text suitable for X accessibility."""
    topic_label = get_topic_label(request.topic, request.language)
    badge_label, _, _ = get_verification_badge(request.verification_badge, request.language)
    parts: list[str] = [
        f"{request.brand_name} ({theme.badge_label_en} | {badge_label} | "
        f"{topic_label}): {request.headline.strip()}."
    ]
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
    """Render a `1200 x 675` PNG editorial card without overflow or fabricated charts."""
    theme = TEMPLATE_THEMES[request.template]
    loader = _FontLoader(fonts_dir)

    width, height = request.width, request.height
    img = Image.new("RGB", (width, height), Palette.BG)
    draw = ImageDraw.Draw(img)

    margin = 44

    # Outer main card surface
    card_box = (margin - 12, 24, width - margin + 12, height - 24)
    draw.rounded_rectangle(
        card_box,
        radius=20,
        fill=Palette.SURFACE,
        outline=theme.accent if request.template == CardTemplate.BREAKING else Palette.BORDER,
        width=2 if request.template == CardTemplate.BREAKING else 1,
    )

    # Top header strip
    header_y = 44
    header_h = 56
    if request.template == CardTemplate.BREAKING:
        draw.rounded_rectangle(
            (card_box[0] + 2, card_box[1] + 2, card_box[2] - 2, header_y + header_h + 12),
            radius=18,
            fill=theme.header_tint,
        )
    # Left accent stripe for wire framing
    draw.rounded_rectangle(
        (card_box[0] + 10, card_box[1] + 20, card_box[0] + 16, card_box[3] - 20),
        radius=3,
        fill=theme.accent,
    )

    # Brand mark + configurable brand text
    content_x = margin + 14
    _draw_brand_mark(draw, content_x, header_y + 6, 36, theme.accent)
    brand_font = loader.get("bold", 22)
    brand_clean = _truncate_single_line(draw, request.brand_name, brand_font, 360)
    draw.text(
        (content_x + 48, header_y + 11),
        brand_clean,
        font=brand_font,
        fill=Palette.TEXT_PRIMARY,
    )

    # Right-side header pills: Template badge + Topic + Verification status
    pill_font = loader.get("semibold", 14)
    tpl_label = (
        theme.badge_label_vi
        if request.language == PostLanguage.VI
        else theme.badge_label_en
    )
    topic_label = get_topic_label(request.topic, request.language)
    ver_label, ver_bg, ver_fg = get_verification_badge(request.verification_badge, request.language)

    pills: list[tuple[str, RGB, RGB, RGB | None]] = [
        (tpl_label, theme.badge_bg, theme.badge_text, theme.accent),
        (topic_label, Palette.SURFACE_ELEVATED, Palette.TEXT_SECONDARY, Palette.BORDER),
        (ver_label, ver_bg, ver_fg, ver_fg),
    ]
    pill_widths: list[int] = []
    for label, _, _, _ in pills:
        tw, _ = _text_size(draw, _truncate_single_line(draw, label, pill_font, 220), pill_font)
        pill_widths.append(tw + 28)

    cursor_x = width - margin - 6 - sum(pill_widths) - 10 * (len(pills) - 1)
    cursor_x = max(content_x + 300, cursor_x)
    for label, bg, fg, border in pills:
        used_w = _draw_pill(
            draw,
            cursor_x,
            header_y + 8,
            label,
            pill_font,
            bg=bg,
            fg=fg,
            border=border,
            pad_x=14,
            pad_y=8,
            max_width=230,
        )
        cursor_x += used_w + 10

    # Divider below header
    divider_y = header_y + header_h + 14
    draw.line((content_x, divider_y, width - margin - 6, divider_y), fill=Palette.BORDER, width=1)

    body_top = divider_y + 22
    footer_y = height - 86
    body_bottom = footer_y - 18
    body_h = body_bottom - body_top
    body_right = width - margin - 6
    body_w = body_right - content_x

    # Render template-specific body layouts
    if request.template == CardTemplate.MACRO_DATA:
        # 2-column layout: Left headline + context bullets | Right large metric + delta + chart
        right_panel_w = min(430, int(body_w * 0.40))
        left_w = body_w - right_panel_w - 28
        right_x = content_x + left_w + 28

        # Headline in left column
        hl_lines, hl_font, hl_lh = _wrap_text_to_box(
            draw,
            request.headline,
            loader,
            weight="bold",
            start_size=40,
            min_size=24,
            max_width=left_w,
            max_height=int(body_h * 0.56),
            max_lines=4,
        )
        cur_y = body_top
        for line in hl_lines:
            draw.text((content_x, cur_y), line, font=hl_font, fill=Palette.TEXT_PRIMARY)
            cur_y += hl_lh

        # Bullet points in remaining left column space
        cur_y += 14
        for bullet in request.bullet_points[:3]:
            if cur_y + 28 > body_bottom:
                break
            b_lines, b_font, b_lh = _wrap_text_to_box(
                draw,
                f"• {bullet}",
                loader,
                weight="regular",
                start_size=20,
                min_size=16,
                max_width=left_w,
                max_height=body_bottom - cur_y,
                max_lines=2,
            )
            for bl in b_lines:
                if cur_y + b_lh > body_bottom:
                    break
                draw.text((content_x, cur_y), bl, font=b_font, fill=Palette.TEXT_SECONDARY)
                cur_y += b_lh
            cur_y += 6

        # Right panel: Big metric box
        draw.rounded_rectangle(
            (right_x, body_top, body_right, body_bottom),
            radius=16,
            fill=Palette.SURFACE_ELEVATED,
            outline=Palette.BORDER,
            width=1,
        )
        m_pad = 24
        m_inner_w = right_panel_w - 2 * m_pad
        lbl_font = loader.get("semibold", 18)
        m_label = _truncate_single_line(
            draw, request.metric_label or "KEY INDICATOR", lbl_font, m_inner_w
        )
        draw.text((right_x + m_pad, body_top + 22), m_label, font=lbl_font, fill=Palette.TEXT_MUTED)

        val_text = request.metric_value or "N/A"
        val_lines, val_font, val_lh = _wrap_text_to_box(
            draw,
            val_text,
            loader,
            weight="bold",
            start_size=68,
            min_size=34,
            max_width=m_inner_w,
            max_height=110,
            max_lines=2,
        )
        val_y = body_top + 58
        for vl in val_lines:
            draw.text((right_x + m_pad, val_y), vl, font=val_font, fill=Palette.CYAN)
            val_y += val_lh

        if request.metric_delta:
            delta_font = loader.get("semibold", 20)
            _draw_delta_badge(
                draw,
                right_x + m_pad,
                min(body_bottom - 54, val_y + 10),
                request.metric_delta,
                request.metric_is_positive,
                delta_font,
                m_inner_w,
            )

        chart_top = val_y + (64 if request.metric_delta else 16)
        if verified_series is not None and body_bottom - chart_top >= 150:
            _draw_verified_series_chart(
                draw,
                (right_x + 16, chart_top, body_right - 16, body_bottom - 16),
                verified_series,
                loader,
                theme.accent,
            )

    elif request.template == CardTemplate.DAILY_RECAP:
        hl_lines, hl_font, hl_lh = _wrap_text_to_box(
            draw,
            request.headline,
            loader,
            weight="bold",
            start_size=36,
            min_size=24,
            max_width=body_w,
            max_height=96,
            max_lines=2,
        )
        cur_y = body_top
        for line in hl_lines:
            draw.text((content_x, cur_y), line, font=hl_font, fill=Palette.TEXT_PRIMARY)
            cur_y += hl_lh

        cur_y += 14
        items = [b for b in request.bullet_points if b.strip()][:5]
        if items:
            slot_gap = 10
            avail_h = max(80, body_bottom - cur_y)
            slot_h = min(66, max(44, (avail_h - slot_gap * (len(items) - 1)) // len(items)))
            num_font = loader.get("bold", 18)
            for idx, item in enumerate(items, start=1):
                row_y0 = cur_y + (idx - 1) * (slot_h + slot_gap)
                row_y1 = row_y0 + slot_h
                if row_y1 > body_bottom:
                    break
                draw.rounded_rectangle(
                    (content_x, row_y0, body_right, row_y1),
                    radius=12,
                    fill=Palette.SURFACE_ELEVATED,
                    outline=Palette.BORDER,
                    width=1,
                )
                badge_x = content_x + 14
                badge_y = row_y0 + (slot_h - 32) // 2
                draw.rounded_rectangle(
                    (badge_x, badge_y, badge_x + 32, badge_y + 32),
                    radius=8,
                    fill=Palette.CYAN_DIM,
                )
                num_str = str(idx)
                nw, nh = _text_size(draw, num_str, num_font)
                draw.text(
                    (badge_x + (32 - nw) // 2, badge_y + (32 - nh) // 2 - 2),
                    num_str,
                    font=num_font,
                    fill=Palette.CYAN,
                )
                item_lines, item_font, item_lh = _wrap_text_to_box(
                    draw,
                    item,
                    loader,
                    weight="medium",
                    start_size=20,
                    min_size=15,
                    max_width=body_w - 76,
                    max_height=slot_h - 10,
                    max_lines=2,
                )
                text_y = row_y0 + max(6, (slot_h - len(item_lines) * item_lh) // 2)
                for il in item_lines:
                    draw.text(
                        (content_x + 60, text_y),
                        il,
                        font=item_font,
                        fill=Palette.TEXT_PRIMARY,
                    )
                    text_y += item_lh

    else:
        # BREAKING, MARKET_UPDATE, STANDARD_HEADLINE
        has_metric = bool(request.metric_value.strip())
        metric_box_w = 340 if has_metric else 0
        headline_w = body_w - (metric_box_w + 24 if has_metric else 0)

        hl_lines, hl_font, hl_lh = _wrap_text_to_box(
            draw,
            request.headline,
            loader,
            weight="bold",
            start_size=46 if not has_metric else 42,
            min_size=26,
            max_width=headline_w,
            max_height=int(body_h * 0.56),
            max_lines=4,
        )
        cur_y = body_top
        for line in hl_lines:
            draw.text((content_x, cur_y), line, font=hl_font, fill=Palette.TEXT_PRIMARY)
            cur_y += hl_lh

        if has_metric:
            mx0 = content_x + headline_w + 24
            my1 = min(body_top + 220, body_bottom)
            card_outline = (
                theme.accent if request.template == CardTemplate.BREAKING else Palette.BORDER
            )
            draw.rounded_rectangle(
                (mx0, body_top, body_right, my1),
                radius=16,
                fill=Palette.SURFACE_ELEVATED,
                outline=card_outline,
                width=1,
            )
            lbl_font = loader.get("semibold", 16)
            m_lbl = _truncate_single_line(
                draw, request.metric_label or "KEY FIGURE", lbl_font, metric_box_w - 36
            )
            draw.text((mx0 + 18, body_top + 18), m_lbl, font=lbl_font, fill=Palette.TEXT_MUTED)

            val_lines, val_font, val_lh = _wrap_text_to_box(
                draw,
                request.metric_value,
                loader,
                weight="bold",
                start_size=48,
                min_size=26,
                max_width=metric_box_w - 36,
                max_height=90,
                max_lines=2,
            )
            vy = body_top + 48
            for vl in val_lines:
                draw.text((mx0 + 18, vy), vl, font=val_font, fill=theme.accent)
                vy += val_lh

            if request.metric_delta and vy + 46 <= my1:
                _draw_delta_badge(
                    draw,
                    mx0 + 18,
                    vy + 8,
                    request.metric_delta,
                    request.metric_is_positive,
                    loader.get("semibold", 17),
                    metric_box_w - 36,
                )

        # Bullet highlights panel below headline
        bullets = [b.strip() for b in request.bullet_points if b.strip()][:3]
        if bullets and cur_y + 52 < body_bottom:
            panel_top = max(cur_y + 18, body_top + 150)
            if has_metric:
                panel_top = max(panel_top, min(body_top + 236, body_bottom - 80))
            if panel_top + 48 < body_bottom:
                draw.rounded_rectangle(
                    (content_x, panel_top, body_right, body_bottom),
                    radius=14,
                    fill=Palette.SURFACE_ELEVATED,
                    outline=Palette.BORDER_SUBTLE,
                    width=1,
                )
                by = panel_top + 16
                for bullet in bullets:
                    if by + 26 > body_bottom - 10:
                        break
                    b_lines, b_font, b_lh = _wrap_text_to_box(
                        draw,
                        f"• {bullet}",
                        loader,
                        weight="regular",
                        start_size=21,
                        min_size=16,
                        max_width=body_w - 36,
                        max_height=body_bottom - by - 8,
                        max_lines=2,
                    )
                    for bl in b_lines:
                        if by + b_lh > body_bottom - 6:
                            break
                        draw.text(
                            (content_x + 18, by),
                            bl,
                            font=b_font,
                            fill=Palette.TEXT_SECONDARY,
                        )
                        by += b_lh
                    by += 6

    # Footer bar (source attribution + UTC/VN timestamp)
    draw.line((content_x, footer_y, body_right, footer_y), fill=Palette.BORDER, width=1)
    footer_font = loader.get("medium", 16)
    src_text = request.source_attribution.strip() or request.brand_name
    ts_text = request.timestamp_label.strip()
    src_clean = _truncate_single_line(draw, f"Source: {src_text}", footer_font, int(body_w * 0.56))
    draw.text((content_x, footer_y + 16), src_clean, font=footer_font, fill=Palette.TEXT_MUTED)

    if ts_text:
        ts_clean = _truncate_single_line(draw, ts_text, footer_font, int(body_w * 0.40))
        ts_w, _ = _text_size(draw, ts_clean, footer_font)
        draw.text(
            (body_right - ts_w, footer_y + 16),
            ts_clean,
            font=footer_font,
            fill=Palette.TEXT_MUTED,
        )

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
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
