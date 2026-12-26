"""Date entity: the start date of the current bill cycle (date of the last bill)."""
from __future__ import annotations

from datetime import date

from homeassistant.components.date import DateEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .manager import BillManager
from .sensor import device_info


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    manager = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([CycleStartDate(manager, entry), LastBillEndDate(manager, entry)])


class CycleStartDate(DateEntity):
    """Date the current bill cycle started (the date of your last bill)."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "cycle_start_date"

    def __init__(self, manager: BillManager, entry: ConfigEntry) -> None:
        self._manager = manager
        self._attr_unique_id = f"{entry.entry_id}_cycle_start_date"
        self._attr_device_info = device_info(entry)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            async_dispatcher_connect(self.hass, self._manager.signal, self._refresh)
        )

    @callback
    def _refresh(self) -> None:
        self.async_write_ha_state()

    @property
    def native_value(self) -> date | None:
        tracker = self._manager.tracker
        if tracker is None:
            return None
        return tracker.cycle_start.astimezone(tracker.tz).date()

    async def async_set_value(self, value: date) -> None:
        self._manager.set_cycle_start(value)


class LastBillEndDate(CycleStartDate):
    """Last day covered by your previous bill; the current cycle starts the day after."""

    _attr_translation_key = "last_bill_end"

    def __init__(self, manager: BillManager, entry: ConfigEntry) -> None:
        super().__init__(manager, entry)
        self._attr_unique_id = f"{entry.entry_id}_last_bill_end"

    @property
    def native_value(self) -> date | None:
        tracker = self._manager.tracker
        if tracker is None or not tracker.last_bill_end:
            return None
        return date.fromisoformat(tracker.last_bill_end)

    async def async_set_value(self, value: date) -> None:
        self._manager.set_last_bill_end(value)
