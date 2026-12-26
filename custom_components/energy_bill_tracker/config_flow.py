"""Config and options flow: the user picks which entities feed the tracker."""
from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, OptionsFlow
from homeassistant.core import callback
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers import selector

from .const import (
    CONF_CURRENCY,
    CONF_CUSTOM_TARIFF,
    CONF_CYCLE_DAYS,
    CONF_CYCLE_START,
    CONF_DAILY_SUPPLY,
    CONF_EXPORT_LIMIT_ENTITY,
    CONF_EXPORT_PRICE,
    CONF_GRID_EXPORT_ENERGY,
    CONF_GRID_IMPORT_ENERGY,
    CONF_GRID_INVERT,
    CONF_GRID_MODE,
    CONF_GRID_POWER,
    CONF_IMPORT_PRICE,
    CONF_MAX_EXPORT_W,
    CONF_POSTCODE,
    CONF_PROVIDER,
    CONF_SOC_ENTITY,
    CONF_SOLAR_ENERGY,
    CONF_SOLAR_MODE,
    CONF_SOLAR_POWER,
    CONF_TARGET_MODE,
    CONF_TARGET_VALUE,
    DEFAULT_CURRENCY,
    DOMAIN,
    GRID_MODE_ENERGY,
    GRID_MODE_POWER,
    SOLAR_MODE_ENERGY,
    SOLAR_MODE_NONE,
    SOLAR_MODE_POWER,
)
from .core import TARGET_DOLLARS, TARGET_KWH
from .tariffs import (
    PRESETS,
    PROVIDER_CUSTOM,
    PROVIDER_FLAT,
    TariffError,
    parse_custom_tariff,
)

_POWER = selector.EntitySelector(
    selector.EntitySelectorConfig(domain="sensor")
)
_ENERGY = selector.EntitySelector(
    selector.EntitySelectorConfig(domain="sensor")
)
_LIMIT = selector.EntitySelector(
    selector.EntitySelectorConfig(domain="input_number")
)

# Entities / values the user may clear again in the options.
_OPTIONAL_KEYS = (
    CONF_POSTCODE,
    CONF_CUSTOM_TARIFF,
    CONF_EXPORT_LIMIT_ENTITY,
    CONF_SOC_ENTITY,
    CONF_MAX_EXPORT_W,
)


def _provider_selector() -> selector.SelectSelector:
    options = [
        selector.SelectOptionDict(value=PROVIDER_FLAT, label="Flat rate (enter prices myself)")
    ]
    options += [
        selector.SelectOptionDict(value=key, label=label) for key, (label, _) in PRESETS.items()
    ]
    options.append(
        selector.SelectOptionDict(value=PROVIDER_CUSTOM, label="Custom time-of-use tariff (JSON)")
    )
    return selector.SelectSelector(
        selector.SelectSelectorConfig(
            options=options, mode=selector.SelectSelectorMode.DROPDOWN
        )
    )


def _target_mode_selector() -> selector.SelectSelector:
    return _mode_selector([TARGET_KWH, TARGET_DOLLARS], "target_mode")


def _custom_tariff_error(text: str | None) -> str | None:
    """Return an error key if the custom tariff JSON does not parse."""
    try:
        parse_custom_tariff(text or "")
    except TariffError:
        return "invalid_tariff"
    return None


def _mode_selector(options: list[str], key: str) -> selector.SelectSelector:
    return selector.SelectSelector(
        selector.SelectSelectorConfig(
            options=options,
            mode=selector.SelectSelectorMode.LIST,
            translation_key=key,
        )
    )


def _number(minimum: float, maximum: float, step: float | str, unit: str | None = None):
    config: dict[str, Any] = {
        "min": minimum,
        "max": maximum,
        "step": step,
        "mode": selector.NumberSelectorMode.BOX,
    }
    if unit:
        config["unit_of_measurement"] = unit
    return selector.NumberSelector(selector.NumberSelectorConfig(**config))


class EnergyBillTrackerFlow(ConfigFlow, domain=DOMAIN):
    """Initial set-up."""

    VERSION = 1

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}

    @staticmethod
    @callback
    def async_get_options_flow(entry: ConfigEntry) -> OptionsFlow:
        return EnergyBillTrackerOptions(entry)

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Step 1: which kind of grid and solar sensors do you have?"""
        if user_input is not None:
            self._data.update(user_input)
            if user_input[CONF_GRID_MODE] == GRID_MODE_POWER:
                return await self.async_step_grid_power()
            return await self.async_step_grid_energy()
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_GRID_MODE, default=GRID_MODE_POWER): _mode_selector(
                        [GRID_MODE_POWER, GRID_MODE_ENERGY], "grid_mode"
                    ),
                    vol.Required(CONF_SOLAR_MODE, default=SOLAR_MODE_NONE): _mode_selector(
                        [SOLAR_MODE_NONE, SOLAR_MODE_POWER, SOLAR_MODE_ENERGY], "solar_mode"
                    ),
                }
            ),
        )

    async def async_step_grid_power(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        if user_input is not None:
            self._data.update(user_input)
            return await self._after_grid()
        return self.async_show_form(
            step_id="grid_power",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_GRID_POWER): _POWER,
                    vol.Required(CONF_GRID_INVERT, default=False): selector.BooleanSelector(),
                }
            ),
        )

    async def async_step_grid_energy(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        if user_input is not None:
            self._data.update(user_input)
            return await self._after_grid()
        return self.async_show_form(
            step_id="grid_energy",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_GRID_IMPORT_ENERGY): _ENERGY,
                    vol.Required(CONF_GRID_EXPORT_ENERGY): _ENERGY,
                }
            ),
        )

    async def _after_grid(self) -> FlowResult:
        mode = self._data[CONF_SOLAR_MODE]
        if mode == SOLAR_MODE_POWER:
            return await self.async_step_solar_power()
        if mode == SOLAR_MODE_ENERGY:
            return await self.async_step_solar_energy()
        return await self.async_step_tariff()

    async def async_step_solar_power(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        if user_input is not None:
            self._data.update(user_input)
            return await self.async_step_tariff()
        return self.async_show_form(
            step_id="solar_power",
            data_schema=vol.Schema({vol.Required(CONF_SOLAR_POWER): _POWER}),
        )

    async def async_step_solar_energy(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        if user_input is not None:
            self._data.update(user_input)
            return await self.async_step_tariff()
        return self.async_show_form(
            step_id="solar_energy",
            data_schema=vol.Schema({vol.Required(CONF_SOLAR_ENERGY): _ENERGY}),
        )

    async def async_step_tariff(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Tariff, bill cycle and target. All editable later as entities."""
        if user_input is not None:
            self._data.update(user_input)
            if user_input.get(CONF_PROVIDER) == PROVIDER_CUSTOM:
                return await self.async_step_custom_tariff()
            return await self.async_step_export_control()
        return self.async_show_form(
            step_id="tariff",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_CURRENCY, default=DEFAULT_CURRENCY): selector.TextSelector(),
                    vol.Required(CONF_PROVIDER, default=PROVIDER_FLAT): _provider_selector(),
                    vol.Optional(CONF_POSTCODE): selector.TextSelector(),
                    vol.Required(CONF_IMPORT_PRICE, default=0.30): _number(0, 10, "any"),
                    vol.Required(CONF_EXPORT_PRICE, default=0.05): _number(0, 10, "any"),
                    vol.Required(CONF_DAILY_SUPPLY, default=1.0): _number(0, 100, "any"),
                    vol.Required(CONF_CYCLE_DAYS, default=90): _number(1, 366, 1, "days"),
                    vol.Required(CONF_CYCLE_START): selector.DateSelector(),
                    vol.Required(CONF_TARGET_MODE, default=TARGET_KWH): _target_mode_selector(),
                    vol.Required(CONF_TARGET_VALUE, default=0): _number(-100000, 100000, "any"),
                }
            ),
        )

    async def async_step_custom_tariff(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Paste a time-of-use tariff as JSON (see the README for the format)."""
        errors: dict[str, str] = {}
        if user_input is not None:
            error = _custom_tariff_error(user_input.get(CONF_CUSTOM_TARIFF))
            if error is None:
                self._data.update(user_input)
                return await self.async_step_export_control()
            errors["base"] = error
        return self.async_show_form(
            step_id="custom_tariff",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_CUSTOM_TARIFF): selector.TextSelector(
                        selector.TextSelectorConfig(multiline=True)
                    )
                }
            ),
            errors=errors,
        )

    async def async_step_export_control(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Optional: let the tracker recommend (and later set) your export limit."""
        if user_input is not None:
            self._data.update(user_input)
            return self.async_create_entry(title="Energy Bill Tracker", data=self._data)
        return self.async_show_form(
            step_id="export_control",
            data_schema=vol.Schema(
                {
                    vol.Optional(CONF_EXPORT_LIMIT_ENTITY): _LIMIT,
                    vol.Optional(CONF_SOC_ENTITY): _POWER,
                    vol.Optional(CONF_MAX_EXPORT_W): _number(0, 100000, 100, "W"),
                }
            ),
        )


class EnergyBillTrackerOptions(OptionsFlow):
    """Change which entities are used after set-up."""

    def __init__(self, entry: ConfigEntry) -> None:
        self._entry = entry

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        current = {**self._entry.data, **self._entry.options}
        errors: dict[str, str] = {}
        if user_input is not None and user_input.get(CONF_PROVIDER) == PROVIDER_CUSTOM:
            error = _custom_tariff_error(user_input.get(CONF_CUSTOM_TARIFF))
            if error:
                errors["base"] = error
                current = {**current, **user_input}
                user_input = None
        if user_input is not None:
            # Anything left blank is cleared, not inherited from the first set-up.
            for key in _OPTIONAL_KEYS:
                user_input.setdefault(key, None)
            # Drop sources for modes that are no longer selected.
            if user_input.get(CONF_GRID_MODE) == GRID_MODE_POWER:
                user_input.pop(CONF_GRID_IMPORT_ENERGY, None)
                user_input.pop(CONF_GRID_EXPORT_ENERGY, None)
            else:
                user_input.pop(CONF_GRID_POWER, None)
            solar = user_input.get(CONF_SOLAR_MODE)
            if solar != SOLAR_MODE_POWER:
                user_input.pop(CONF_SOLAR_POWER, None)
            if solar != SOLAR_MODE_ENERGY:
                user_input.pop(CONF_SOLAR_ENERGY, None)
            return self.async_create_entry(title="", data=user_input)

        def opt(key: str, selector_: Any) -> dict:
            value = current.get(key)
            marker = vol.Optional(key, description={"suggested_value": value})
            return {marker: selector_}

        schema: dict = {
            vol.Required(CONF_GRID_MODE, default=current.get(CONF_GRID_MODE, GRID_MODE_POWER)): _mode_selector(
                [GRID_MODE_POWER, GRID_MODE_ENERGY], "grid_mode"
            ),
            vol.Required(CONF_GRID_INVERT, default=current.get(CONF_GRID_INVERT, False)): selector.BooleanSelector(),
            vol.Required(CONF_SOLAR_MODE, default=current.get(CONF_SOLAR_MODE, SOLAR_MODE_NONE)): _mode_selector(
                [SOLAR_MODE_NONE, SOLAR_MODE_POWER, SOLAR_MODE_ENERGY], "solar_mode"
            ),
            vol.Required(CONF_CURRENCY, default=current.get(CONF_CURRENCY, DEFAULT_CURRENCY)): selector.TextSelector(),
            vol.Required(CONF_PROVIDER, default=current.get(CONF_PROVIDER) or PROVIDER_FLAT): _provider_selector(),
        }
        schema.update(opt(CONF_POSTCODE, selector.TextSelector()))
        schema.update(
            opt(
                CONF_CUSTOM_TARIFF,
                selector.TextSelector(selector.TextSelectorConfig(multiline=True)),
            )
        )
        schema.update(opt(CONF_GRID_POWER, _POWER))
        schema.update(opt(CONF_GRID_IMPORT_ENERGY, _ENERGY))
        schema.update(opt(CONF_GRID_EXPORT_ENERGY, _ENERGY))
        schema.update(opt(CONF_SOLAR_POWER, _POWER))
        schema.update(opt(CONF_SOLAR_ENERGY, _ENERGY))
        schema.update(opt(CONF_EXPORT_LIMIT_ENTITY, _LIMIT))
        schema.update(opt(CONF_SOC_ENTITY, _POWER))
        schema.update(opt(CONF_MAX_EXPORT_W, _number(0, 100000, 100, "W")))
        return self.async_show_form(
            step_id="init", data_schema=vol.Schema(schema), errors=errors
        )
