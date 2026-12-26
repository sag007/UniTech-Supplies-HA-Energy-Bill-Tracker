"""Button to close the current bill cycle and start a new one today."""
from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .manager import BillManager
from .sensor import device_info


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    manager = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([NewCycleButton(manager, entry), TargetFromLastBill(manager, entry)])


class NewCycleButton(ButtonEntity):
    _attr_has_entity_name = True
    _attr_translation_key = "new_cycle"

    def __init__(self, manager: BillManager, entry: ConfigEntry) -> None:
        self._manager = manager
        self._attr_unique_id = f"{entry.entry_id}_new_cycle"
        self._attr_device_info = device_info(entry)

    async def async_press(self) -> None:
        self._manager.start_new_cycle()


class TargetFromLastBill(ButtonEntity):
    """Set the money target to 'pay no more than the last bill'."""

    _attr_has_entity_name = True
    _attr_translation_key = "target_from_last_bill"

    def __init__(self, manager: BillManager, entry: ConfigEntry) -> None:
        self._manager = manager
        self._attr_unique_id = f"{entry.entry_id}_target_from_last_bill"
        self._attr_device_info = device_info(entry)

    async def async_press(self) -> None:
        self._manager.target_from_last_bill()
