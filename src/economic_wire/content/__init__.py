"""Content packaging, X weighted length counting, and Pillow card rendering."""

from economic_wire.content.post import PostPackage, QualityGateResultLike, build_post_package
from economic_wire.content.render import VerifiedSeries, VerifiedSeriesPoint, render_card
from economic_wire.content.x_length import (
    MAX_X_WEIGHTED_LENGTH,
    TRANSFORMED_URL_WEIGHT,
    is_within_x_limit,
    split_into_thread,
    truncate_to_x_limit,
    weighted_x_length,
)

__all__ = [
    "MAX_X_WEIGHTED_LENGTH",
    "TRANSFORMED_URL_WEIGHT",
    "PostPackage",
    "QualityGateResultLike",
    "VerifiedSeries",
    "VerifiedSeriesPoint",
    "build_post_package",
    "is_within_x_limit",
    "render_card",
    "split_into_thread",
    "truncate_to_x_limit",
    "weighted_x_length",
]
