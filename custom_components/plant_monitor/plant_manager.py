"""Plant manager for Plant Monitor integration.

Contains interval calculation, status logic, and season detection.
"""

from __future__ import annotations

from datetime import datetime

from homeassistant.util import dt as dt_util

from .const import (
    SEASON_AUTUMN,
    SEASON_SPRING,
    SEASON_SUMMER,
    SEASON_WINTER,
    STATE_DORMANT,
    STATE_DUE_SOON,
    STATE_OK,
    STATE_OVERDUE,
    STATE_UNKNOWN,
)


def get_current_season(hemisphere: str) -> str:
    """Derive spring/summer/autumn/winter from current month and hemisphere.

    Args:
        hemisphere: 'northern' or 'southern'.

    Returns:
        The current season as a string.
    """
    month = dt_util.now().month

    if hemisphere == "southern":
        # Southern hemisphere seasons are flipped
        if month in (9, 10, 11):
            return SEASON_SPRING
        if month in (12, 1, 2):
            return SEASON_SUMMER
        if month in (3, 4, 5):
            return SEASON_AUTUMN
        return SEASON_WINTER
    else:
        # Northern hemisphere (default)
        if month in (3, 4, 5):
            return SEASON_SPRING
        if month in (6, 7, 8):
            return SEASON_SUMMER
        if month in (9, 10, 11):
            return SEASON_AUTUMN
        return SEASON_WINTER


def calculate_status(
    last_event: datetime | None,
    base_interval: int | None,
    tolerance_days: int,
    rain_reduction_factor: float,
) -> tuple[str, float, str]:
    """Calculate care status based on last event and interval.

    Args:
        last_event: Datetime of the last care event, or None.
        base_interval: Base interval in days, or None if dormant season.
        tolerance_days: Extra tolerance days (used for context but not urgency calc).
        rain_reduction_factor: Float 0.0-0.5 representing how much to reduce interval.

    Returns:
        Tuple of (status, adjusted_interval, modifier_summary).
        status: one of ok, due_soon, overdue, dormant, unknown.
        adjusted_interval: the interval after modifiers.
        modifier_summary: human-readable explanation of adjustments.
    """
    if base_interval is None:
        return (STATE_DORMANT, 0.0, "Dormant season")

    adjusted = base_interval * (1.0 - rain_reduction_factor)
    # Never reduce below 1 day
    adjusted = max(1.0, adjusted)

    modifier_parts = []
    if rain_reduction_factor > 0:
        modifier_parts.append(
            f"Base {base_interval}d → reduced to {adjusted:.1f}d: rain adjustment"
        )
    else:
        modifier_parts.append(f"Base interval: {base_interval}d")

    modifier_summary = "; ".join(modifier_parts) if modifier_parts else ""

    if last_event is None:
        return (STATE_UNKNOWN, adjusted, "No event logged")

    now = dt_util.utcnow()
    days_since = (now - last_event).total_seconds() / 86400.0
    urgency = days_since / adjusted

    if urgency < 0.75:
        status = STATE_OK
    elif urgency < 1.0:
        status = STATE_DUE_SOON
    else:
        status = STATE_OVERDUE

    return (status, adjusted, modifier_summary)


def calculate_urgency(
    last_event: datetime | None,
    base_interval: int | None,
    rain_reduction_factor: float,
) -> float:
    """Calculate urgency ratio for a care type.

    Args:
        last_event: Datetime of the last care event, or None.
        base_interval: Base interval in days, or None if dormant.
        rain_reduction_factor: Float 0.0-0.5.

    Returns:
        Urgency ratio (0.0 = just done, >1.0 = overdue). Returns 0.0 for dormant.
    """
    if base_interval is None:
        return 0.0

    adjusted = max(1.0, base_interval * (1.0 - rain_reduction_factor))

    if last_event is None:
        return 1.5  # Treat unknown as overdue-ish for scoring

    now = dt_util.utcnow()
    days_since = (now - last_event).total_seconds() / 86400.0
    return days_since / adjusted


def compute_health_score(
    water_urgency: float,
    prune_urgency: float,
    fertilize_urgency: float,
) -> int:
    """Compute a weighted composite health score.

    Weights: water 60%, prune 25%, fertilize 15%.
    Score is 100 when all urgencies are 0, and decreases as urgency rises.
    Clamped to 0-100.

    Args:
        water_urgency: Urgency ratio for watering.
        prune_urgency: Urgency ratio for pruning.
        fertilize_urgency: Urgency ratio for fertilizing.

    Returns:
        Integer health score 0-100.
    """
    # Convert urgency to a 0-1 "badness" score (capped at 1.0 for scoring)
    water_bad = min(1.0, water_urgency)
    prune_bad = min(1.0, prune_urgency)
    fert_bad = min(1.0, fertilize_urgency)

    weighted = water_bad * 0.6 + prune_bad * 0.25 + fert_bad * 0.15
    score = int(round((1.0 - weighted) * 100))
    return max(0, min(100, score))
