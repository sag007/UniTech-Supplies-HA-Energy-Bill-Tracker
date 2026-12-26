"""Export-limit decision logic (pure Python, no Home Assistant).

The controller never talks to hardware.  Given the tracker, the active tariff
and the battery state it returns a :class:`Decision`: the feed-in limit (in
watts) it recommends and why.  The Home Assistant glue in ``manager.py`` shows
that decision on a sensor and, only when the user has switched live control
on, writes it to the configured ``input_number``.

Rules, first match wins:

1. Feed-in price right now is below the user's minimum -> limit 0 W.
2. Behind the target, or too early to tell -> allow the full export limit.
3. Ahead of the target and the battery has room -> limit export to the
   "ahead" cap so the solar surplus is banked in the battery instead.  If the
   tariff pays more for export later today, the reason says when.
4. Ahead but the battery is full (or its charge is unknown) -> allow the full
   export limit; throttling would only waste solar.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from .core import Tracker

# Treat the battery as full from this state of charge.
DEFAULT_FULL_SOC = 95.0
# "Ahead" must clear the target by this fraction (with a floor) to avoid flapping.
MARGIN_FRACTION = 0.02
MARGIN_FLOOR = 0.1


@dataclass
class ControlConfig:
    max_export_w: float
    full_soc: float = DEFAULT_FULL_SOC


@dataclass
class Decision:
    cap_w: float | None  # None = no recommendation
    reason: str
    ahead: bool | None = None


def is_ahead(tracker: Tracker, now: datetime) -> bool | None:
    """True if the projection beats the target by a safe margin; None if unknown."""
    gap = tracker.gap_to_target(now)
    if gap is None:
        return None
    margin = max(abs(tracker.target_value) * MARGIN_FRACTION, MARGIN_FLOOR)
    return gap <= -margin


def decide(
    tracker: Tracker,
    now: datetime,
    soc: float | None,
    cfg: ControlConfig,
) -> Decision:
    settings = tracker.settings
    full = min(cfg.max_export_w, 1e9)
    _, _, export_now = tracker.period_at(now)

    if export_now < settings.min_export_price - 1e-9:
        return Decision(
            0.0,
            f"Feed-in price {export_now:.4f} is below your minimum "
            f"{settings.min_export_price:.4f}: no export",
        )

    ahead = is_ahead(tracker, now)
    if ahead is None:
        return Decision(full, "Too early in the cycle to project: full export allowed", None)
    if not ahead:
        return Decision(full, "Behind target: full export allowed", False)

    if soc is None:
        return Decision(full, "Ahead of target but battery charge unknown: full export allowed", True)
    if soc >= cfg.full_soc:
        return Decision(full, "Ahead of target but battery is full: full export allowed", True)

    cap = min(settings.ahead_cap_w, full)
    tariff = tracker.tariff
    if tariff is not None and tariff.export_varies():
        local = now.astimezone(tracker.tz)
        best, best_at = tariff.best_export_later_today(local)
        if best_at is not None:
            return Decision(
                cap,
                f"Ahead of target: banking energy for the {best:.4f} feed-in "
                f"price from {best_at.strftime('%H:%M')}",
                True,
            )
    return Decision(cap, "Ahead of target: banking solar in the battery for later use", True)


def quantise(value: float, step: float, low: float, high: float) -> float:
    """Round down to the control's step and keep it inside its range."""
    if step > 0:
        value = (value // step) * step
    return max(low, min(high, value))
