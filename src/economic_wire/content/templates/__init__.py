"""Theme specifications, color palettes, and badge mappings for PNG cards."""

from __future__ import annotations

from dataclasses import dataclass

from economic_wire.models import CardTemplate, PostLanguage, Topic, VerificationStatus

RGB = tuple[int, int, int]
RGBA = tuple[int, int, int, int]


class Palette:
    """Core dark-navy editorial color palette."""

    BG: RGB = (11, 18, 32)  # #0B1220
    SURFACE: RGB = (17, 27, 46)  # #111B2E
    SURFACE_ELEVATED: RGB = (22, 35, 58)  # #16233A
    BORDER: RGB = (39, 55, 84)  # #273754
    BORDER_SUBTLE: RGB = (28, 41, 66)

    TEXT_PRIMARY: RGB = (248, 250, 252)  # #F8FAFC
    TEXT_SECONDARY: RGB = (203, 213, 225)  # #CBD5E1
    TEXT_MUTED: RGB = (148, 163, 184)  # #94A3B8

    CYAN: RGB = (56, 189, 248)  # #38BDF8
    CYAN_DIM: RGB = (18, 52, 78)

    RED: RGB = (239, 68, 68)  # #EF4444
    ORANGE: RGB = (249, 115, 22)  # #F97316
    URGENT_BG: RGB = (58, 20, 28)

    GREEN: RGB = (34, 197, 94)  # #22C55E
    GREEN_BG: RGB = (16, 56, 38)

    AMBER: RGB = (245, 158, 11)  # #F59E0B
    AMBER_BG: RGB = (58, 42, 16)

    SLATE: RGB = (100, 116, 139)  # #64748B
    SLATE_BG: RGB = (30, 41, 59)


@dataclass(frozen=True, slots=True)
class TemplateTheme:
    """Visual styling tokens for each card template."""

    template: CardTemplate
    accent: RGB
    accent_secondary: RGB
    badge_bg: RGB
    badge_text: RGB
    badge_label_en: str
    badge_label_vi: str
    header_tint: RGB


TEMPLATE_THEMES: dict[CardTemplate, TemplateTheme] = {
    CardTemplate.BREAKING: TemplateTheme(
        template=CardTemplate.BREAKING,
        accent=Palette.RED,
        accent_secondary=Palette.ORANGE,
        badge_bg=Palette.RED,
        badge_text=Palette.TEXT_PRIMARY,
        badge_label_en="BREAKING",
        badge_label_vi="TIN KHẨN",
        header_tint=(42, 17, 26),
    ),
    CardTemplate.MACRO_DATA: TemplateTheme(
        template=CardTemplate.MACRO_DATA,
        accent=Palette.CYAN,
        accent_secondary=Palette.GREEN,
        badge_bg=Palette.CYAN_DIM,
        badge_text=Palette.CYAN,
        badge_label_en="MACRO DATA",
        badge_label_vi="DỮ LIỆU VĨ MÔ",
        header_tint=Palette.SURFACE_ELEVATED,
    ),
    CardTemplate.MARKET_UPDATE: TemplateTheme(
        template=CardTemplate.MARKET_UPDATE,
        accent=Palette.CYAN,
        accent_secondary=Palette.ORANGE,
        badge_bg=Palette.CYAN_DIM,
        badge_text=Palette.CYAN,
        badge_label_en="MARKET UPDATE",
        badge_label_vi="CẬP NHẬT THỊ TRƯỜNG",
        header_tint=Palette.SURFACE_ELEVATED,
    ),
    CardTemplate.STANDARD_HEADLINE: TemplateTheme(
        template=CardTemplate.STANDARD_HEADLINE,
        accent=Palette.CYAN,
        accent_secondary=Palette.CYAN,
        badge_bg=Palette.CYAN_DIM,
        badge_text=Palette.CYAN,
        badge_label_en="WIRE BRIEF",
        badge_label_vi="BẢN TIN NHANH",
        header_tint=Palette.SURFACE,
    ),
    CardTemplate.DAILY_RECAP: TemplateTheme(
        template=CardTemplate.DAILY_RECAP,
        accent=Palette.CYAN,
        accent_secondary=Palette.GREEN,
        badge_bg=Palette.CYAN_DIM,
        badge_text=Palette.CYAN,
        badge_label_en="DAILY RECAP",
        badge_label_vi="TỔNG HỢP NGÀY",
        header_tint=Palette.SURFACE_ELEVATED,
    ),
}

TOPIC_LABELS: dict[Topic, tuple[str, str]] = {
    Topic.MONETARY_POLICY: ("MONETARY POLICY", "CHÍNH SÁCH TIỀN TỆ"),
    Topic.INFLATION: ("INFLATION", "LẠM PHÁT"),
    Topic.JOBS: ("LABOR & JOBS", "VIỆC LÀM"),
    Topic.GDP: ("GDP & GROWTH", "TĂNG TRƯỞNG GDP"),
    Topic.FX: ("FX & RATES", "TỶ GIÁ"),
    Topic.GOLD: ("GOLD", "VÀNG"),
    Topic.EQUITIES: ("EQUITIES", "CHỨNG KHOÁN"),
    Topic.CRYPTO: ("CRYPTO MACRO", "CRYPTO"),
    Topic.TRADE: ("GLOBAL TRADE", "THƯƠNG MẠI"),
    Topic.CORPORATE: ("CORPORATE", "DOANH NGHIỆP"),
    Topic.OTHER: ("ECONOMY", "KINH TẾ"),
}

VERIFICATION_STYLES: dict[VerificationStatus, tuple[str, str, RGB, RGB]] = {
    VerificationStatus.VERIFIED: ("VERIFIED", "ĐÃ XÁC MINH", Palette.GREEN_BG, Palette.GREEN),
    VerificationStatus.NEEDS_REVIEW: (
        "NEEDS REVIEW",
        "CẦN RÀ SOÁT",
        Palette.AMBER_BG,
        Palette.AMBER,
    ),
    VerificationStatus.CONFLICTING: ("CONFLICTING", "MÂU THUẪN", Palette.URGENT_BG, Palette.RED),
    VerificationStatus.UNVERIFIED: (
        "UNVERIFIED",
        "CHƯA XÁC MINH",
        Palette.SLATE_BG,
        Palette.TEXT_MUTED,
    ),
}


def get_topic_label(topic: Topic, language: PostLanguage) -> str:
    """Return display label for a topic pill."""
    en_label, vi_label = TOPIC_LABELS.get(topic, ("ECONOMY", "KINH TẾ"))
    return vi_label if language == PostLanguage.VI else en_label


def get_verification_badge(
    status: VerificationStatus, language: PostLanguage
) -> tuple[str, RGB, RGB]:
    """Return `(label, bg_color, text_color)` for verification badge."""
    en_label, vi_label, bg, fg = VERIFICATION_STYLES[status]
    label = vi_label if language == PostLanguage.VI else en_label
    return label, bg, fg
