"""Switch: turn live export-limit control on. Off = dry run (nothing is written)."""
from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_ON
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from .const import DOMAIN
from .manager import BillManager
from .sensor import device_info


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    manager: BillManager = hass.data[DOMAIN][entry.entry_id]
    # Without a control entity there is nothing to switch on.
    if manager.export_limit_entity:
        async_add_entities([LiveControl(manager, entry)])


class LiveControl(SwitchEntity, RestoreEntity):
    """On = the recommended limit is written to your export-limit control.

    Always starts OFF after an install; it only resumes ON after a restart if
    you had left it on.
    """

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "control_live"

    def __init__(self, manager: BillManager, entry: ConfigEntry) -> None:
        self._manager = manager
        self._attr_unique_id = f"{entry.entry_id}_control_live"
        self._attr_device_info = device_info(entry)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            async_dispatcher_connect(self.hass, self._manager.signal, self._refresh)
        )
        last = await self.async_get_last_state()
        if last is not None and last.state == STATE_ON:
            self._manager.set_control_live(True)

    @callback
    def _refresh(self) -> None:
        self.async_write_ha_state()

    @property
    def is_on(self) -> bool:
        return self._manager.control_live

    async def async_turn_on(self, **kwargs: Any) -> None:
        self._manager.set_control_live(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        self._manager.set_control_live(False)
