"""Pure-Python accounting logic for Energy Bill Tracker.

This module deliberately has no Home Assistant imports so that it can be unit
tested on its own.  Power readings (or energy deltas) go in; per-bill-cycle
energy totals, costs and projections come out.

Sign convention: grid power is *net* power, positive = importing from the grid,
negative = exporting to the grid.

Targets are expressed as something you want to *achieve* by the end of the
cycle, so a positive number is a good thing: either net kWh exported
(``target_mode == "kwh"``) or net money earned after the supply charge
(``target_mode == "dollars"``).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, tzinfo
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # avoid a hard import cycle; tariffs has no HA imports anyway
    from .tariffs import Tariff

# If two power updates are further apart than this, assume Home Assistant (or
# the sensor) was down and do not integrate across the gap.
MAX_GAP = timedelta(minutes=5)
# Do not project the end of the cycle until this much of it has elapsed.
MIN_PROJECTION_DAYS = 0.25

TARGET_KWH = "kwh"
TARGET_DOLLARS = "dollars"
FLAT_PERIOD = "Flat rate"


@dataclass
class Settings:
    """User-adjustable settings."""

    import_price: float = 0.30  # flat currency per kWh (used when no tariff)
    export_price: float = 0.05  # flat currency per kWh (used when no tariff)
    daily_supply: float = 1.00  # currency per day
    cycle_days: int = 90
    target_mode: str = TARGET_KWH
    target_kwh: float = 0.0  # net kWh exported you want by cycle end
    target_dollars: float = 0.0  # net money earned you want by cycle end
    ahead_cap_w: float = 1000.0  # export limit when ahead of target
    min_export_price: float = 0.0  # never export below this feed-in price
    # Charges already accrued this cycle before tracking began (energy only:
    # imports minus export credits; the daily supply charge is counted from
    # the cycle start date), and net kWh exported over the same period.
    opening_balance: float = 0.0
    opening_export_kwh: float = 0.0
    last_bill_amount: float = 0.0  # amount of the previous bill (reference / target)

    def as_dict(self) -> dict[str, Any]:
        return {
            "import_price": self.import_price,
            "export_price": self.export_price,
            "daily_supply": self.daily_supply,
            "cycle_days": self.cycle_days,
            "target_mode": self.target_mode,
            "target_kwh": self.target_kwh,
            "target_dollars": self.target_dollars,
            "ahead_cap_w": self.ahead_cap_w,
            "min_export_price": self.min_export_price,
            "opening_balance": self.opening_balance,
            "opening_export_kwh": self.opening_export_kwh,
            "last_bill_amount": self.last_bill_amount,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Settings":
        base = cls()
        if "target_kwh" in data:
            target_kwh = float(data["target_kwh"])
        elif "target_net_kwh" in data:
            # v1.0 stored net import; the new target is net *export*.
            target_kwh = -float(data["target_net_kwh"])
        else:
            target_kwh = base.target_kwh
        mode = str(data.get("target_mode", base.target_mode))
        if mode not in (TARGET_KWH, TARGET_DOLLARS):
            mode = TARGET_KWH
        return cls(
            import_price=float(data.get("import_price", base.import_price)),
            export_price=float(data.get("export_price", base.export_price)),
            daily_supply=float(data.get("daily_supply", base.daily_supply)),
            cycle_days=max(1, int(data.get("cycle_days", base.cycle_days))),
            target_mode=mode,
            target_kwh=target_kwh,
            target_dollars=float(data.get("target_dollars", base.target_dollars)),
            ahead_cap_w=max(0.0, float(data.get("ahead_cap_w", base.ahead_cap_w))),
            min_export_price=float(data.get("min_export_price", base.min_export_price)),
            opening_balance=float(data.get("opening_balance", base.opening_balance)),
            opening_export_kwh=float(data.get("opening_export_kwh", base.opening_export_kwh)),
            last_bill_amount=float(data.get("last_bill_amount", base.last_bill_amount)),
        )


def local_midnight(day: date, tz: tzinfo) -> datetime:
    """Return midnight at the start of ``day`` in ``tz`` (timezone aware)."""
    return datetime.combine(day, time.min, tzinfo=tz)


def cycle_end(start: datetime, days: int, tz: tzinfo) -> datetime:
    """Return the (exclusive) end of a cycle that starts at ``start``."""
    start_day = start.astimezone(tz).date()
    return local_midnight(start_day + timedelta(days=days), tz)


@dataclass
class Tracker:
    """Accumulates energy and cost for the current bill cycle."""

    tz: tzinfo
    cycle_start: datetime
    settings: Settings = field(default_factory=Settings)
    import_kwh: float = 0.0
    export_kwh: float = 0.0
    solar_kwh: float = 0.0
    import_cost_acc: float = 0.0
    export_credit_acc: float = 0.0
    grid_w: float | None = None
    solar_w: float | None = None
    last_ts: datetime | None = None
    previous_cycle: dict[str, Any] | None = None
    tariff: "Tariff | None" = None  # None = flat prices from settings
    min_projection_days: float = MIN_PROJECTION_DAYS
    applied_provider: str | None = None  # which tariff's supply charge was applied
    last_bill_end: str | None = None  # ISO date the previous bill period ended

    # ------------------------------------------------------------------
    # Prices
    # ------------------------------------------------------------------
    def period_at(self, ts: datetime) -> tuple[str, float, float]:
        """(period name, import price, export price) in force at ``ts``."""
        if self.tariff is not None:
            return self.tariff.period_at(ts.astimezone(self.tz))
        return FLAT_PERIOD, self.settings.import_price, self.settings.export_price

    # ------------------------------------------------------------------
    # Cycle bookkeeping
    # ------------------------------------------------------------------
    @property
    def cycle_end(self) -> datetime:
        return cycle_end(self.cycle_start, self.settings.cycle_days, self.tz)

    def _summary(self) -> dict[str, Any]:
        return {
            "start": self.cycle_start.isoformat(),
            "end": self.cycle_end.isoformat(),
            "import_kwh": round(self.import_kwh, 3),
            "export_kwh": round(self.export_kwh, 3),
            "solar_kwh": round(self.solar_kwh, 3),
            "net_kwh": round(self.net_kwh, 3),
            "bill": round(self.bill_estimate(self.cycle_end), 2),
        }

    def _reset_totals(self) -> None:
        self.import_kwh = self.export_kwh = self.solar_kwh = 0.0
        self.import_cost_acc = self.export_credit_acc = 0.0
        # Opening figures belong to the cycle they were entered for.
        self.settings.opening_balance = 0.0
        self.settings.opening_export_kwh = 0.0

    def set_cycle_start(self, day: date, now: datetime) -> None:
        """Move the cycle start (e.g. to the date of the last bill), keeping totals."""
        self.advance(now)
        today = now.astimezone(self.tz).date()
        self.cycle_start = local_midnight(min(day, today), self.tz)

    def _roll(self, archive: bool = True) -> None:
        """Close the current cycle and start the next one back to back."""
        if archive:
            self.previous_cycle = self._summary()
        self.cycle_start = self.cycle_end
        self._reset_totals()

    def start_new_cycle(self, now: datetime) -> None:
        """Manually start a new cycle at local midnight today."""
        self.advance(now)
        self.previous_cycle = self._summary()
        self.cycle_start = local_midnight(now.astimezone(self.tz).date(), self.tz)
        self._reset_totals()

    def fast_forward(self, now: datetime) -> None:
        """Skip whole cycles that finished while nothing was running."""
        while now >= self.cycle_end:
            self._roll(archive=False)

    # ------------------------------------------------------------------
    # Accumulation
    # ------------------------------------------------------------------
    def _accrue(
        self, at: datetime, import_kwh: float = 0.0, export_kwh: float = 0.0
    ) -> None:
        """Add energy and price it at the rates in force at ``at``."""
        _, imp_price, exp_price = self.period_at(at)
        self.import_kwh += import_kwh
        self.export_kwh += export_kwh
        self.import_cost_acc += import_kwh * imp_price
        self.export_credit_acc += export_kwh * exp_price

    def _integrate(self, until: datetime) -> None:
        """Integrate the held power values from ``last_ts`` up to ``until``."""
        if self.last_ts is None or until <= self.last_ts:
            return
        dt = until - self.last_ts
        if dt <= MAX_GAP:
            hours = dt.total_seconds() / 3600
            midpoint = self.last_ts + dt / 2
            if self.grid_w is not None:
                if self.grid_w >= 0:
                    self._accrue(midpoint, import_kwh=self.grid_w * hours / 1000)
                else:
                    self._accrue(midpoint, export_kwh=-self.grid_w * hours / 1000)
            if self.solar_w is not None:
                self.solar_kwh += max(self.solar_w, 0.0) * hours / 1000
        self.last_ts = until

    def advance(self, now: datetime) -> None:
        """Integrate up to ``now``, rolling cycles over at their boundary."""
        if self.last_ts is None:
            # Nothing to integrate yet; just make sure the cycle is current.
            self.fast_forward(now)
            self.last_ts = now
            return
        while now >= self.cycle_end:
            boundary = self.cycle_end
            if boundary > self.last_ts:
                self._integrate(boundary)
            else:
                self.last_ts = max(self.last_ts, boundary)
            self._roll()
        self._integrate(now)

    def update(
        self,
        now: datetime,
        grid_w: float | None,
        solar_w: float | None,
    ) -> None:
        """Feed in the latest power readings (``None`` = unavailable)."""
        self.advance(now)
        self.grid_w = grid_w
        self.solar_w = solar_w

    def add_energy(
        self,
        now: datetime,
        import_kwh: float = 0.0,
        export_kwh: float = 0.0,
        solar_kwh: float = 0.0,
    ) -> None:
        """Add already-measured energy deltas (never negative)."""
        self.advance(now)
        self._accrue(now, import_kwh=max(import_kwh, 0.0), export_kwh=max(export_kwh, 0.0))
        self.solar_kwh += max(solar_kwh, 0.0)

    # ------------------------------------------------------------------
    # Derived values
    # ------------------------------------------------------------------
    @property
    def net_kwh(self) -> float:
        """Import minus export. Negative means you have exported more than imported."""
        return self.import_kwh - self.export_kwh - self.settings.opening_export_kwh

    def total_days(self) -> float:
        return (self.cycle_end - self.cycle_start).total_seconds() / 86400

    def elapsed_days(self, now: datetime) -> float:
        elapsed = (now - self.cycle_start).total_seconds() / 86400
        return min(max(elapsed, 0.0), self.total_days())

    def days_remaining(self, now: datetime) -> float:
        return max(self.total_days() - self.elapsed_days(now), 0.0)

    def progress_pct(self, now: datetime) -> float:
        total = self.total_days()
        return 100.0 * self.elapsed_days(now) / total if total else 0.0

    def import_cost(self) -> float:
        return self.import_cost_acc

    def export_credit(self) -> float:
        return self.export_credit_acc

    def supply_cost(self, now: datetime) -> float:
        return self.settings.daily_supply * self.elapsed_days(now)

    def bill_estimate(self, now: datetime) -> float:
        """Bill so far: import cost - export credit + supply charge."""
        return (
            self.energy_cost() + self.supply_cost(now)
        )

    def energy_cost(self) -> float:
        """Imports minus export credits, including the opening balance."""
        return self.import_cost() - self.export_credit() + self.settings.opening_balance

    def _can_project(self, now: datetime) -> bool:
        return self.elapsed_days(now) >= self.min_projection_days

    def _scale(self, now: datetime) -> float:
        return self.total_days() / self.elapsed_days(now)

    def projected_import_kwh(self, now: datetime) -> float | None:
        if not self._can_project(now):
            return None
        return self.import_kwh * self._scale(now)

    def projected_export_kwh(self, now: datetime) -> float | None:
        if not self._can_project(now):
            return None
        return self.export_kwh * self._scale(now)

    def projected_net_kwh(self, now: datetime) -> float | None:
        if not self._can_project(now):
            return None
        # The opening figure is a fixed carry-over: only tracked usage is projected.
        tracked_net = self.import_kwh - self.export_kwh
        return tracked_net * self._scale(now) - self.settings.opening_export_kwh

    def projected_bill(self, now: datetime) -> float | None:
        """Cycle-end bill if the rest of the cycle looks like the part so far.

        Tracked import/export is scaled up to the whole cycle. The opening
        balance (an unpaid bill or charges from before tracking) is a fixed
        amount and is added once, unscaled.
        """
        if not self._can_project(now):
            return None
        tracked = self.import_cost() - self.export_credit()
        energy = tracked * self._scale(now) + self.settings.opening_balance
        return energy + self.settings.daily_supply * self.total_days()

    # ------------------------------------------------------------------
    # Targets (positive = something good to achieve by the end of the cycle)
    # ------------------------------------------------------------------
    @property
    def target_value(self) -> float:
        s = self.settings
        return s.target_dollars if s.target_mode == TARGET_DOLLARS else s.target_kwh

    def achieved_so_far(self, now: datetime) -> float:
        """Net kWh exported (kwh mode) or net money earned (dollars mode) so far."""
        if self.settings.target_mode == TARGET_DOLLARS:
            return -self.bill_estimate(now)
        return -self.net_kwh

    def projected_achieved(self, now: datetime) -> float | None:
        if self.settings.target_mode == TARGET_DOLLARS:
            bill = self.projected_bill(now)
            return None if bill is None else -bill
        net = self.projected_net_kwh(now)
        return None if net is None else -net

    def gap_to_target(self, now: datetime) -> float | None:
        """Target minus projected result. Positive = projected to fall short."""
        projected = self.projected_achieved(now)
        if projected is None:
            return None
        return self.target_value - projected

    def on_track(self, now: datetime) -> bool | None:
        gap = self.gap_to_target(now)
        if gap is None:
            return None
        return gap <= 0

    def needed_per_day(self, now: datetime) -> float | None:
        """Still to achieve per remaining day (kWh/d or money/d) to hit the target."""
        remaining = self.days_remaining(now)
        if remaining < 1 / 24:
            return None
        return (self.target_value - self.achieved_so_far(now)) / remaining

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------
    def as_dict(self) -> dict[str, Any]:
        return {
            "cycle_start": self.cycle_start.isoformat(),
            "import_kwh": self.import_kwh,
            "export_kwh": self.export_kwh,
            "solar_kwh": self.solar_kwh,
            "import_cost": self.import_cost_acc,
            "export_credit": self.export_credit_acc,
            "previous_cycle": self.previous_cycle,
            "applied_provider": self.applied_provider,
            "last_bill_end": self.last_bill_end,
            "settings": self.settings.as_dict(),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any], tz: tzinfo) -> "Tracker":
        settings = Settings.from_dict(data.get("settings", {}))
        import_kwh = float(data.get("import_kwh", 0.0))
        export_kwh = float(data.get("export_kwh", 0.0))
        return cls(
            tz=tz,
            cycle_start=datetime.fromisoformat(data["cycle_start"]),
            settings=settings,
            import_kwh=import_kwh,
            export_kwh=export_kwh,
            solar_kwh=float(data.get("solar_kwh", 0.0)),
            # v1.0 saved no costs: price what was recorded at the flat rates.
            import_cost_acc=float(data.get("import_cost", import_kwh * settings.import_price)),
            export_credit_acc=float(data.get("export_credit", export_kwh * settings.export_price)),
            previous_cycle=data.get("previous_cycle"),
            applied_provider=data.get("applied_provider"),
            last_bill_end=data.get("last_bill_end"),
        )
