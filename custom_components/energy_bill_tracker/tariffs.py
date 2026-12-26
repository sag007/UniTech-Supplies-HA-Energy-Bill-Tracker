"""Time-of-use tariffs and provider presets (pure Python, no Home Assistant).

A :class:`Tariff` is an ordered list of :class:`Period` rules.  For any local
date/time the *first* period that matches wins; if none match the tariff's
default (usually "off-peak") import price applies.  Export (feed-in) prices
work the same way: a period may carry its own export price, otherwise the
tariff default is used.  All prices are currency units per kWh and are
whatever you were quoted (the bundled presets are GST inclusive).
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

DAYS_ALL = "all"
DAYS_WEEKDAYS = "weekdays"
DAYS_WEEKENDS = "weekends"
_VALID_DAYS = (DAYS_ALL, DAYS_WEEKDAYS, DAYS_WEEKENDS)


class TariffError(ValueError):
    """Raised when a custom tariff definition is invalid."""


def _minutes(text: str) -> int:
    """'HH:MM' -> minutes since midnight ('24:00' = 1440)."""
    try:
        hh, mm = text.split(":")
        value = int(hh) * 60 + int(mm)
    except (ValueError, AttributeError) as err:
        raise TariffError(f"bad time {text!r}, expected HH:MM") from err
    if not 0 <= value <= 1440:
        raise TariffError(f"time out of range: {text!r}")
    return value


@dataclass
class Period:
    """One pricing rule, e.g. 'weekday peak 16:00-20:00 in Nov-Mar'."""

    name: str
    import_price: float
    export_price: float | None = None  # None = tariff default feed-in
    days: str = DAYS_ALL
    start: str = "00:00"
    end: str = "24:00"  # exclusive. end <= start wraps past midnight
    months: list[int] | None = None  # None = every month

    def __post_init__(self) -> None:
        if self.days not in _VALID_DAYS:
            raise TariffError(f"days must be one of {_VALID_DAYS}, got {self.days!r}")
        _minutes(self.start)
        _minutes(self.end)
        if self.months is not None:
            if not self.months or any(not 1 <= m <= 12 for m in self.months):
                raise TariffError("months must be a list of 1-12")

    def matches(self, local: datetime) -> bool:
        if self.months is not None and local.month not in self.months:
            return False
        weekday = local.weekday() < 5
        if self.days == DAYS_WEEKDAYS and not weekday:
            return False
        if self.days == DAYS_WEEKENDS and weekday:
            return False
        minute = local.hour * 60 + local.minute
        start, end = _minutes(self.start), _minutes(self.end)
        if start < end:
            return start <= minute < end
        return minute >= start or minute < end  # wraps midnight (or all day)

    def as_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "name": self.name,
            "import_price": self.import_price,
            "days": self.days,
            "start": self.start,
            "end": self.end,
        }
        if self.export_price is not None:
            data["export_price"] = self.export_price
        if self.months is not None:
            data["months"] = list(self.months)
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Period":
        try:
            return cls(
                name=str(data["name"]),
                import_price=float(data["import_price"]),
                export_price=(
                    None if data.get("export_price") is None else float(data["export_price"])
                ),
                days=str(data.get("days", DAYS_ALL)),
                start=str(data.get("start", "00:00")),
                end=str(data.get("end", "24:00")),
                months=(None if data.get("months") is None else [int(m) for m in data["months"]]),
            )
        except TariffError:
            raise
        except (KeyError, TypeError, ValueError) as err:
            raise TariffError(f"bad period {data!r}: {err}") from err


@dataclass
class Tariff:
    """A whole plan: periods, defaults and the daily supply charge."""

    name: str
    default_period: str
    default_import: float
    default_export: float
    daily_supply: float
    periods: list[Period] = field(default_factory=list)
    provider: str = ""
    region: str = ""
    source_url: str = ""
    last_checked: str = ""  # ISO date the rates were last verified

    # -- lookups ---------------------------------------------------------
    def period_at(self, local: datetime) -> tuple[str, float, float]:
        """Return (period name, import price, export price) at a local time."""
        for period in self.periods:
            if period.matches(local):
                export = (
                    self.default_export if period.export_price is None else period.export_price
                )
                return period.name, period.import_price, export
        return self.default_period, self.default_import, self.default_export

    def best_export_later_today(self, local: datetime) -> tuple[float, datetime | None]:
        """Highest feed-in price from now to local midnight, and when it starts.

        Returns (current price, None) if nothing later today pays more.
        """
        midnight = datetime.combine(
            local.date() + timedelta(days=1), datetime.min.time(), tzinfo=local.tzinfo
        )
        best_price = self.period_at(local)[2]
        best_at: datetime | None = None
        probe = local.replace(second=0, microsecond=0) + timedelta(minutes=15)
        while probe < midnight:
            price = self.period_at(probe)[2]
            if price > best_price + 1e-9:
                best_price, best_at = price, probe
            probe += timedelta(minutes=15)
        return best_price, best_at

    def export_varies(self) -> bool:
        prices = {self.default_export} | {
            p.export_price for p in self.periods if p.export_price is not None
        }
        return len(prices) > 1

    # -- (de)serialisation -------------------------------------------------
    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "provider": self.provider,
            "region": self.region,
            "source_url": self.source_url,
            "last_checked": self.last_checked,
            "daily_supply": self.daily_supply,
            "default_period": self.default_period,
            "default_import": self.default_import,
            "default_export": self.default_export,
            "periods": [p.as_dict() for p in self.periods],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Tariff":
        try:
            return cls(
                name=str(data.get("name", "Custom tariff")),
                provider=str(data.get("provider", "")),
                region=str(data.get("region", "")),
                source_url=str(data.get("source_url", "")),
                last_checked=str(data.get("last_checked", "")),
                daily_supply=float(data["daily_supply"]),
                default_period=str(data.get("default_period", "Off-peak")),
                default_import=float(data["default_import"]),
                default_export=float(data.get("default_export", 0.0)),
                periods=[Period.from_dict(p) for p in data.get("periods", [])],
            )
        except TariffError:
            raise
        except (KeyError, TypeError, ValueError) as err:
            raise TariffError(f"bad tariff: {err}") from err


def parse_custom_tariff(text: str) -> Tariff:
    """Parse a user-typed JSON tariff definition."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as err:
        raise TariffError(f"not valid JSON: {err}") from err
    if not isinstance(data, dict):
        raise TariffError("tariff must be a JSON object")
    return Tariff.from_dict(data)


# ----------------------------------------------------------------------------
# Presets
# ----------------------------------------------------------------------------
PROVIDER_FLAT = "flat"
PROVIDER_CUSTOM = "custom"
PROVIDER_EA_BALANCE_ENDEAVOUR = "energyaustralia_balance_tou_endeavour"

_EA_SOURCE = "https://www.energymadeeasy.gov.au/plan?id=ENE1000036MRE&postcode=2147"


def _energyaustralia_balance_endeavour() -> Tariff:
    """EnergyAustralia Balance Plan - Time of Use (My Connect), Endeavour Energy, NSW.

    Read from the plan's published fact sheet on 2026-12-26 (GST inclusive).
    The "Connect Now" and "Residential Connections" variants were not compared,
    so check these against your own bill.  Public holidays are not modelled.
    """
    weekday_peak = {"days": DAYS_WEEKDAYS, "start": "16:00", "end": "20:00"}
    return Tariff(
        name="EnergyAustralia Balance Plan - Time of Use (Endeavour, NSW)",
        provider="EnergyAustralia",
        region="NSW - Endeavour Energy",
        source_url=_EA_SOURCE,
        last_checked="2026-12-26",
        daily_supply=1.8513,
        default_period="Off-peak",
        default_import=0.3569,
        default_export=0.03,
        periods=[
            Period("Shoulder (solar soak)", 0.1235, start="10:00", end="14:00"),
            Period("Peak", 0.4657, months=[11, 12, 1, 2, 3], **weekday_peak),
            Period("Peak", 0.4714, months=[4, 5, 6, 7, 8, 9, 10], **weekday_peak),
        ],
    )


# key -> (label shown in the dropdown, factory)
PRESETS: dict[str, tuple[str, Any]] = {
    PROVIDER_EA_BALANCE_ENDEAVOUR: (
        "EnergyAustralia - Balance Plan Time of Use (NSW, Endeavour)",
        _energyaustralia_balance_endeavour,
    ),
}


def preset_keys() -> list[str]:
    return list(PRESETS)


def get_preset(key: str) -> Tariff | None:
    entry = PRESETS.get(key)
    return None if entry is None else entry[1]()
