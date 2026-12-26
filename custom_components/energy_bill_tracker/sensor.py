"""Sensors for Energy Bill Tracker."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .core import Tracker
from .manager import BillManager

UNIT_KWH = "kWh"


@dataclass(frozen=True, kw_only=True)
class EbtSensorDescription(SensorEntityDescription):
    value_fn: Callable[[Tracker, datetime], Any] | None = None
    # Sensors that need more than the tracker (tariff, controller) use this.
    mgr_fn: Callable[[BillManager, datetime], Any] | None = None
    money: bool = False  # unit is the currency
    money_per: str | None = None  # "kwh" or "day": unit is currency/kWh or /day
    target_unit: str | None = None  # "total" or "per_day": unit follows target mode
    needs_solar: bool = False
    cycle_total: bool = False


def _r(value: float | None, digits: int = 2) -> float | None:
    return None if value is None else round(value, digits)


SENSORS: tuple[EbtSensorDescription, ...] = (
    EbtSensorDescription(
        key="import_kwh",
        translation_key="import_kwh",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UNIT_KWH,
        state_class=SensorStateClass.TOTAL,
        cycle_total=True,
        value_fn=lambda t, n: _r(t.import_kwh, 3),
    ),
    EbtSensorDescription(
        key="export_kwh",
        translation_key="export_kwh",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UNIT_KWH,
        state_class=SensorStateClass.TOTAL,
        cycle_total=True,
        value_fn=lambda t, n: _r(t.export_kwh, 3),
    ),
    EbtSensorDescription(
        key="solar_kwh",
        translation_key="solar_kwh",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UNIT_KWH,
        state_class=SensorStateClass.TOTAL,
        cycle_total=True,
        needs_solar=True,
        value_fn=lambda t, n: _r(t.solar_kwh, 3),
    ),
    EbtSensorDescription(
        key="net_kwh",
        translation_key="net_kwh",
        native_unit_of_measurement=UNIT_KWH,
        value_fn=lambda t, n: _r(t.net_kwh, 3),
    ),
    EbtSensorDescription(
        key="projected_net_kwh",
        translation_key="projected_net_kwh",
        native_unit_of_measurement=UNIT_KWH,
        value_fn=lambda t, n: _r(t.projected_net_kwh(n), 1),
    ),
    EbtSensorDescription(
        key="net_vs_target",
        translation_key="net_vs_target",
        target_unit="total",
        value_fn=lambda t, n: _r(t.gap_to_target(n), 2),
    ),
    EbtSensorDescription(
        key="daily_net_budget",
        translation_key="daily_net_budget",
        target_unit="per_day",
        value_fn=lambda t, n: _r(t.needed_per_day(n), 2),
    ),
    EbtSensorDescription(
        key="import_cost",
        translation_key="import_cost",
        money=True,
        value_fn=lambda t, n: _r(t.import_cost()),
    ),
    EbtSensorDescription(
        key="export_credit",
        translation_key="export_credit",
        money=True,
        value_fn=lambda t, n: _r(t.export_credit()),
    ),
    EbtSensorDescription(
        key="supply_cost",
        translation_key="supply_cost",
        money=True,
        value_fn=lambda t, n: _r(t.supply_cost(n)),
    ),
    EbtSensorDescription(
        key="bill_estimate",
        translation_key="bill_estimate",
        money=True,
        value_fn=lambda t, n: _r(t.bill_estimate(n)),
    ),
    EbtSensorDescription(
        key="projected_bill",
        translation_key="projected_bill",
        money=True,
        value_fn=lambda t, n: _r(t.projected_bill(n)),
    ),
    EbtSensorDescription(
        key="days_remaining",
        translation_key="days_remaining",
        native_unit_of_measurement="d",
        value_fn=lambda t, n: _r(t.days_remaining(n), 1),
    ),
    EbtSensorDescription(
        key="cycle_progress",
        translation_key="cycle_progress",
        native_unit_of_measurement="%",
        value_fn=lambda t, n: _r(t.progress_pct(n), 1),
    ),
    EbtSensorDescription(
        key="current_period",
        translation_key="current_period",
        value_fn=lambda t, n: t.period_at(n)[0],
    ),
    EbtSensorDescription(
        key="current_import_price",
        translation_key="current_import_price",
        money_per="kwh",
        value_fn=lambda t, n: _r(t.period_at(n)[1], 4),
    ),
    EbtSensorDescription(
        key="current_export_price",
        translation_key="current_export_price",
        money_per="kwh",
        value_fn=lambda t, n: _r(t.period_at(n)[2], 4),
    ),
    EbtSensorDescription(
        key="recommended_export_limit",
        translation_key="recommended_export_limit",
        device_class=SensorDeviceClass.POWER,
        native_unit_of_measurement="W",
        mgr_fn=lambda m, n: (
            None if m.decision is None or m.decision.cap_w is None else round(m.decision.cap_w)
        ),
    ),
)


def device_info(entry: ConfigEntry) -> DeviceInfo:
    return DeviceInfo(
        identifiers={(DOMAIN, entry.entry_id)},
        name="Energy Bill Tracker",
        entry_type=None,
    )


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    manager: BillManager = hass.data[DOMAIN][entry.entry_id]
    if not manager.has_solar:
        # Solar was switched off in the options: drop the now-orphaned sensor.
        registry = er.async_get(hass)
        for desc in SENSORS:
            if desc.needs_solar:
                entity_id = registry.async_get_entity_id(
                    "sensor", DOMAIN, f"{entry.entry_id}_{desc.key}"
                )
                if entity_id:
                    registry.async_remove(entity_id)
    async_add_entities(
        EbtSensor(manager, entry, desc)
        for desc in SENSORS
        if manager.has_solar or not desc.needs_solar
    )


class EbtSensor(SensorEntity):
    _attr_has_entity_name = True
    _attr_should_poll = False
    entity_description: EbtSensorDescription

    def __init__(
        self, manager: BillManager, entry: ConfigEntry, description: EbtSensorDescription
    ) -> None:
        self._manager = manager
        self.entity_description = description
        self._attr_unique_id = f"{entry.entry_id}_{description.key}"
        self._attr_device_info = device_info(entry)
        if description.money:
            self._attr_native_unit_of_measurement = manager.currency
            self._attr_suggested_display_precision = 2
        elif description.money_per == "kwh":
            self._attr_native_unit_of_measurement = f"{manager.currency}/kWh"
        elif description.money_per == "day":
            self._attr_native_unit_of_measurement = f"{manager.currency}/d"

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            async_dispatcher_connect(self.hass, self._manager.signal, self._refresh)
        )

    @callback
    def _refresh(self) -> None:
        self.async_write_ha_state()

    @property
    def native_unit_of_measurement(self) -> str | None:
        kind = self.entity_description.target_unit
        tracker = self._manager.tracker
        if kind is None or tracker is None:
            return super().native_unit_of_measurement
        dollars = tracker.settings.target_mode == "dollars"
        unit = self._manager.currency if dollars else UNIT_KWH
        return f"{unit}/d" if kind == "per_day" else unit

    @property
    def native_value(self) -> Any:
        tracker = self._manager.tracker
        if tracker is None:
            return None
        desc = self.entity_description
        now = self._manager.now()
        if desc.mgr_fn is not None:
            return desc.mgr_fn(self._manager, now)
        return desc.value_fn(tracker, now)

    @property
    def last_reset(self) -> datetime | None:
        if self.entity_description.cycle_total and self._manager.tracker:
            return self._manager.tracker.cycle_start
        return None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        tracker = self._manager.tracker
        if tracker is None:
            return None
        key = self.entity_description.key
        if key == "bill_estimate" and tracker.previous_cycle:
            return {"previous_cycle": tracker.previous_cycle}
        if key == "cycle_progress":
            return {
                "cycle_start": tracker.cycle_start.isoformat(),
                "cycle_end": tracker.cycle_end.isoformat(),
            }
        if key == "current_period":
            tariff = self._manager.tariff
            attrs: dict[str, Any] = {"provider": self._manager.provider}
            if self._manager.postcode:
                attrs["postcode"] = self._manager.postcode
            if tariff is not None:
                attrs.update(
                    {
                        "plan": tariff.name,
                        "region": tariff.region,
                        "rates_last_checked": tariff.last_checked,
                        "rates_source": tariff.source_url,
                        "note": "Check these rates against your bill.",
                    }
                )
            return attrs
        if key == "recommended_export_limit":
            manager = self._manager
            decision = manager.decision
            return {
                "mode": "live" if manager.control_live else "dry run (not writing)",
                "reason": None if decision is None else decision.reason,
                "ahead_of_target": None if decision is None else decision.ahead,
                "control_entity": manager.export_limit_entity,
                "last_applied": manager.last_applied,
                "battery_soc": manager.battery_soc,
            }
        return None
