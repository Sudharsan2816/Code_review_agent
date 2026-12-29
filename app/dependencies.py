"""Lazily constructed application services."""

from functools import lru_cache

from app.config import get_settings
from app.services.review_service import ReviewService


@lru_cache(maxsize=1)
def get_review_service() -> ReviewService:
    """Build integrations only when a protected route needs them."""
    if get_settings().demo_mode:
        from app.demo import build_demo_service

        return build_demo_service()
    return ReviewService()
