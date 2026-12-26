"""Number entities: prices, supply charge, target and cycle length."""
from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.number import (
    NumberEntity,
    NumberEntityDescription,
    NumberMode,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .manager import BillManager
from .sensor import device_info


@dataclass(frozen=True, kw_only=True)
class EbtNumberDescription(NumberEntityDescription):
    setting: str
    money_unit: str | None = None  # "kwh" -> currency/kWh, "day" -> currency/day
    invert: bool = False  # show the negated value (money target is entered as a bill)


NUMBERS: tuple[EbtNumberDescription, ...] = (
    EbtNumberDescription(
        key="import_price", translation_key="import_price", setting="import_price",
        native_min_value=0, native_max_value=10, native_step=0.0001, money_unit="kwh",
    ),
    EbtNumberDescription(
        key="export_price", translation_key="export_price", setting="export_price",
        native_min_value=0, native_max_value=10, native_step=0.0001, money_unit="kwh",
    ),
    EbtNumberDescription(
        key="daily_supply", translation_key="daily_supply", setting="daily_supply",
        native_min_value=0, native_max_value=100, native_step=0.0001, money_unit="day",
    ),
    EbtNumberDescription(
        key="target_kwh", translation_key="target_kwh", setting="target_kwh",
        native_min_value=-100000, native_max_value=100000, native_step=1,
        native_unit_of_measurement="kWh", invert=True,
    ),
    EbtNumberDescription(
        key="target_bill", translation_key="target_bill", setting="target_dollars",
        native_min_value=-100000, native_max_value=100000, native_step=1, money_unit="total",
        invert=True,
    ),
    EbtNumberDescription(
        key="last_bill_amount", translation_key="last_bill_amount", setting="last_bill_amount",
        native_min_value=-100000, native_max_value=100000, native_step=0.01, money_unit="total",
    ),
    EbtNumberDescription(
        key="ahead_cap_w", translation_key="ahead_cap_w", setting="ahead_cap_w",
        native_min_value=0, native_max_value=30000, native_step=100,
        native_unit_of_measurement="W", entity_category=EntityCategory.CONFIG,
    ),
    EbtNumberDescription(
        key="min_export_price", translation_key="min_export_price", setting="min_export_price",
        native_min_value=0, native_max_value=10, native_step=0.0001, money_unit="kwh",
        entity_category=EntityCategory.CONFIG,
    ),
    EbtNumberDescription(
        key="opening_balance", translation_key="opening_balance", setting="opening_balance",
        native_min_value=-100000, native_max_value=100000, native_step=0.01, money_unit="total",
        entity_category=EntityCategory.CONFIG,
    ),
    EbtNumberDescription(
        key="opening_export_kwh", translation_key="opening_export_kwh", setting="opening_export_kwh",
        native_min_value=-100000, native_max_value=100000, native_step=0.1,
        native_unit_of_measurement="kWh", entity_category=EntityCategory.CONFIG,
    ),
    EbtNumberDescription(
        key="cycle_days", translation_key="cycle_days", setting="cycle_days",
        native_min_value=1, native_max_value=366, native_step=1,
        native_unit_of_measurement="d", entity_category=EntityCategory.CONFIG,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    manager: BillManager = hass.data[DOMAIN][entry.entry_id]
    # v1.0 had a single "target net energy" number; it is replaced by the
    # kWh / dollars targets, so drop the orphaned entity.
    registry = er.async_get(hass)
    old = registry.async_get_entity_id("number", DOMAIN, f"{entry.entry_id}_target_net_kwh")
    if old:
        registry.async_remove(old)
    # The money target is now entered as a bill ("target_bill"); drop the old entity.
    old = registry.async_get_entity_id("number", DOMAIN, f"{entry.entry_id}_target_dollars")
    if old:
        registry.async_remove(old)
    async_add_entities(EbtNumber(manager, entry, d) for d in NUMBERS)


class EbtNumber(NumberEntity):
    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_mode = NumberMode.BOX
    entity_description: EbtNumberDescription

    def __init__(
        self, manager: BillManager, entry: ConfigEntry, description: EbtNumberDescription
    ) -> None:
        self._manager = manager
        self.entity_description = description
        self._attr_unique_id = f"{entry.entry_id}_{description.key}"
        self._attr_device_info = device_info(entry)
        if description.money_unit == "kwh":
            self._attr_native_unit_of_measurement = f"{manager.currency}/kWh"
        elif description.money_unit == "day":
            self._attr_native_unit_of_measurement = f"{manager.currency}/d"
        elif description.money_unit == "total":
            self._attr_native_unit_of_measurement = manager.currency

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            async_dispatcher_connect(self.hass, self._manager.signal, self._refresh)
        )

    @callback
    def _refresh(self) -> None:
        self.async_write_ha_state()

    @property
    def native_value(self) -> float | None:
        tracker = self._manager.tracker
        if tracker is None:
            return None
        value = getattr(tracker.settings, self.entity_description.setting)
        if self.entity_description.invert:
            value = -value + 0.0  # + 0.0 turns -0.0 into 0.0
        return value

    async def async_set_native_value(self, value: float) -> None:
        if self.entity_description.invert:
            value = -value
        self._manager.set_setting(self.entity_description.setting, value)
