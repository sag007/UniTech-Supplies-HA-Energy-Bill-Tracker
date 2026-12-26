"""Select entity: is the target in kWh or in dollars?"""
from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .core import TARGET_DOLLARS, TARGET_KWH
from .manager import BillManager
from .sensor import device_info


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    async_add_entities([TargetMode(hass.data[DOMAIN][entry.entry_id], entry)])


class TargetMode(SelectEntity):
    """Choose whether the end-of-cycle target is net kWh exported or money earned."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "target_mode"
    _attr_options = [TARGET_KWH, TARGET_DOLLARS]

    def __init__(self, manager: BillManager, entry: ConfigEntry) -> None:
        self._manager = manager
        self._attr_unique_id = f"{entry.entry_id}_target_mode"
        self._attr_device_info = device_info(entry)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            async_dispatcher_connect(self.hass, self._manager.signal, self._refresh)
        )

    @callback
    def _refresh(self) -> None:
        self.async_write_ha_state()

    @property
    def current_option(self) -> str | None:
        tracker = self._manager.tracker
        return None if tracker is None else tracker.settings.target_mode

    async def async_select_option(self, option: str) -> None:
        self._manager.set_setting("target_mode", option)
