"""Binary sensor: is the projected net energy within the target?"""
from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorEntity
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
    async_add_entities([OnTrack(hass.data[DOMAIN][entry.entry_id], entry)])


class OnTrack(BinarySensorEntity):
    """On = projected net is at or under target, i.e. on track."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "on_track"

    def __init__(self, manager: BillManager, entry: ConfigEntry) -> None:
        self._manager = manager
        self._attr_unique_id = f"{entry.entry_id}_on_track"
        self._attr_device_info = device_info(entry)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            async_dispatcher_connect(self.hass, self._manager.signal, self._refresh)
        )

    @callback
    def _refresh(self) -> None:
        self.async_write_ha_state()

    @property
    def is_on(self) -> bool | None:
        tracker = self._manager.tracker
        return None if tracker is None else tracker.on_track(self._manager.now())
