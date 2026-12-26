"""Glue between Home Assistant state and the pure accounting core."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import (
    EventStateChangedData,
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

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
    DEFAULT_MAX_EXPORT_W,
    DOMAIN,
    GRID_MODE_POWER,
    MIN_WRITE_INTERVAL_SECONDS,
    SAVE_DELAY,
    SIGNAL_UPDATE,
    SOLAR_MODE_ENERGY,
    SOLAR_MODE_POWER,
    STORAGE_VERSION,
    TICK_SECONDS,
    TOU_MIN_PROJECTION_DAYS,
)
from .control import ControlConfig, Decision, decide, quantise
from .core import TARGET_DOLLARS, Settings, Tracker, local_midnight
from .tariffs import (
    PROVIDER_CUSTOM,
    PROVIDER_FLAT,
    Tariff,
    TariffError,
    get_preset,
    parse_custom_tariff,
)

_LOGGER = logging.getLogger(__name__)


def _to_float(state: Any) -> float | None:
    if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN, ""):
        return None
    try:
        return float(state.state)
    except ValueError:
        return None


def _watts(state: Any) -> float | None:
    value = _to_float(state)
    if value is None:
        return None
    unit = (state.attributes.get("unit_of_measurement") or "").lower()
    if unit == "kw":
        return value * 1000
    if unit == "mw":
        return value * 1_000_000
    return value


def _kwh(state: Any) -> float | None:
    value = _to_float(state)
    if value is None:
        return None
    unit = (state.attributes.get("unit_of_measurement") or "").lower()
    if unit == "wh":
        return value / 1000
    if unit == "mwh":
        return value * 1000
    return value


def build_tariff(conf: dict[str, Any]) -> Tariff | None:
    """The tariff chosen in the set-up, or None for flat prices."""
    provider = conf.get(CONF_PROVIDER) or PROVIDER_FLAT
    if provider == PROVIDER_FLAT:
        return None
    if provider == PROVIDER_CUSTOM:
        text = conf.get(CONF_CUSTOM_TARIFF) or ""
        try:
            return parse_custom_tariff(text)
        except TariffError as err:
            _LOGGER.error("Custom tariff is invalid, using flat prices: %s", err)
            return None
    tariff = get_preset(provider)
    if tariff is None:
        _LOGGER.error("Unknown provider preset %s, using flat prices", provider)
    return tariff


class BillManager:
    """Owns the tracker, listens to the chosen entities and persists state."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.tz = dt_util.get_default_time_zone()
        self.store: Store = Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}")
        self.tracker: Tracker | None = None
        self.tariff: Tariff | None = None
        self._unsubs: list = []
        # Last seen cumulative readings (energy mode)
        self._last_energy: dict[str, float] = {}
        # Export control
        self.control_live = False
        self.decision: Decision | None = None
        self.last_applied: float | None = None
        self._last_write: datetime | None = None

    # --- config helpers ---------------------------------------------------
    @property
    def conf(self) -> dict[str, Any]:
        return {**self.entry.data, **self.entry.options}

    @property
    def currency(self) -> str:
        return self.conf.get(CONF_CURRENCY, DEFAULT_CURRENCY)

    @property
    def has_solar(self) -> bool:
        return self.conf.get(CONF_SOLAR_MODE, "none") in (
            SOLAR_MODE_POWER,
            SOLAR_MODE_ENERGY,
        )

    @property
    def provider(self) -> str:
        return self.conf.get(CONF_PROVIDER) or PROVIDER_FLAT

    @property
    def postcode(self) -> str | None:
        return self.conf.get(CONF_POSTCODE) or None

    @property
    def export_limit_entity(self) -> str | None:
        return self.conf.get(CONF_EXPORT_LIMIT_ENTITY) or None

    @property
    def signal(self) -> str:
        return SIGNAL_UPDATE.format(self.entry.entry_id)

    def now(self) -> datetime:
        return dt_util.now()

    # --- lifecycle ----------------------------------------------------------
    async def async_start(self) -> None:
        conf = self.conf
        self.tariff = build_tariff(conf)
        saved = await self.store.async_load()
        if saved:
            self.tracker = Tracker.from_dict(saved, self.tz)
        else:
            start_raw = conf.get(CONF_CYCLE_START)
            if start_raw:
                start = local_midnight(dt_util.parse_date(start_raw), self.tz)
            else:
                start = local_midnight(self.now().date(), self.tz)
            settings = {
                "import_price": conf.get(CONF_IMPORT_PRICE, 0.30),
                "export_price": conf.get(CONF_EXPORT_PRICE, 0.05),
                "daily_supply": conf.get(CONF_DAILY_SUPPLY, 1.0),
                "cycle_days": conf.get(CONF_CYCLE_DAYS, 90),
                "target_mode": conf.get(CONF_TARGET_MODE, "kwh"),
            }
            target = float(conf.get(CONF_TARGET_VALUE, 0.0))
            if settings["target_mode"] == TARGET_DOLLARS:
                # Entered as the bill you want (positive = you pay, negative = you are paid).
                settings["target_dollars"] = -target
            else:
                settings["target_kwh"] = -target  # entered as net kWh imported
            self.tracker = Tracker(
                tz=self.tz, cycle_start=start, settings=Settings.from_dict(settings)
            )
        tracker = self.tracker
        tracker.tariff = self.tariff
        if self.tariff is not None:
            tracker.min_projection_days = TOU_MIN_PROJECTION_DAYS
        # Take the plan's daily supply charge once when a provider is chosen;
        # after that the number entity owns it, so manual edits stick.
        if tracker.applied_provider != self.provider:
            if self.tariff is not None:
                tracker.settings.daily_supply = self.tariff.daily_supply
            tracker.applied_provider = self.provider

        now = self.now()
        tracker.fast_forward(now)
        tracker.last_ts = now

        self._prime()

        entities = [
            e
            for e in (
                conf.get(CONF_GRID_POWER),
                conf.get(CONF_GRID_IMPORT_ENERGY),
                conf.get(CONF_GRID_EXPORT_ENERGY),
                conf.get(CONF_SOLAR_POWER),
                conf.get(CONF_SOLAR_ENERGY),
            )
            if e
        ]
        if entities:
            self._unsubs.append(
                async_track_state_change_event(
                    self.hass, entities, self._handle_state_change
                )
            )
        self._unsubs.append(
            async_track_time_interval(
                self.hass, self._handle_tick, timedelta(seconds=TICK_SECONDS)
            )
        )
        self._update_control()

    async def async_stop(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        if self.tracker:
            self.tracker.advance(self.now())
            await self.store.async_save(self.tracker.as_dict())

    # --- state intake -------------------------------------------------------
    def _prime(self) -> None:
        """Read current values so the first interval is integrated correctly."""
        conf = self.conf
        assert self.tracker is not None
        if conf.get(CONF_GRID_MODE) == GRID_MODE_POWER:
            self.tracker.grid_w = self._read_grid_power()
        if conf.get(CONF_SOLAR_MODE) == SOLAR_MODE_POWER:
            self.tracker.solar_w = _watts(self.hass.states.get(conf[CONF_SOLAR_POWER]))
        for key in (CONF_GRID_IMPORT_ENERGY, CONF_GRID_EXPORT_ENERGY, CONF_SOLAR_ENERGY):
            entity_id = conf.get(key)
            if entity_id:
                value = _kwh(self.hass.states.get(entity_id))
                if value is not None:
                    self._last_energy[entity_id] = value

    def _read_grid_power(self) -> float | None:
        conf = self.conf
        value = _watts(self.hass.states.get(conf.get(CONF_GRID_POWER, "")))
        if value is not None and conf.get(CONF_GRID_INVERT):
            value = -value
        return value

    @callback
    def _handle_state_change(self, event: Event[EventStateChangedData]) -> None:
        assert self.tracker is not None
        conf = self.conf
        entity_id = event.data["entity_id"]
        new_state = event.data["new_state"]
        now = self.now()

        if entity_id == conf.get(CONF_GRID_POWER) or entity_id == conf.get(
            CONF_SOLAR_POWER
        ):
            grid = self._read_grid_power() if conf.get(CONF_GRID_MODE) == GRID_MODE_POWER else None
            solar = (
                _watts(self.hass.states.get(conf[CONF_SOLAR_POWER]))
                if conf.get(CONF_SOLAR_MODE) == SOLAR_MODE_POWER
                else None
            )
            self.tracker.update(now, grid, solar)
        else:
            value = _kwh(new_state)
            if value is not None:
                previous = self._last_energy.get(entity_id)
                self._last_energy[entity_id] = value
                # A drop means the meter was reset or replaced: skip that delta.
                if previous is not None and value >= previous:
                    delta = value - previous
                    self.tracker.add_energy(
                        now,
                        import_kwh=delta if entity_id == conf.get(CONF_GRID_IMPORT_ENERGY) else 0.0,
                        export_kwh=delta if entity_id == conf.get(CONF_GRID_EXPORT_ENERGY) else 0.0,
                        solar_kwh=delta if entity_id == conf.get(CONF_SOLAR_ENERGY) else 0.0,
                    )
        self._changed()

    @callback
    def _handle_tick(self, _now: datetime) -> None:
        assert self.tracker is not None
        self.tracker.advance(self.now())
        self._update_control()
        self._changed()

    # --- export control ---------------------------------------------------------
    @property
    def battery_soc(self) -> float | None:
        entity_id = self.conf.get(CONF_SOC_ENTITY)
        return _to_float(self.hass.states.get(entity_id)) if entity_id else None

    def _limit_state(self) -> Any:
        entity_id = self.export_limit_entity
        return self.hass.states.get(entity_id) if entity_id else None

    def _control_config(self) -> ControlConfig:
        configured = self.conf.get(CONF_MAX_EXPORT_W)
        if configured:
            return ControlConfig(max_export_w=float(configured))
        state = self._limit_state()
        top = None if state is None else state.attributes.get("max")
        return ControlConfig(max_export_w=float(top) if top else DEFAULT_MAX_EXPORT_W)

    @callback
    def _update_control(self) -> None:
        """Work out the recommended export limit and, if live, apply it."""
        if self.tracker is None:
            return
        now = self.now()
        self.decision = decide(self.tracker, now, self.battery_soc, self._control_config())
        if not self.control_live or self.decision.cap_w is None:
            return
        state = self._limit_state()
        if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            return
        attrs = state.attributes
        step = float(attrs.get("step") or 1)
        low = float(attrs.get("min") if attrs.get("min") is not None else 0)
        high = float(attrs.get("max") if attrs.get("max") is not None else self.decision.cap_w)
        target = quantise(self.decision.cap_w, step, low, high)
        current = _to_float(state)
        if current is not None and abs(target - current) < step:
            self.last_applied = current
            return
        if self._last_write is not None and (
            now - self._last_write
        ).total_seconds() < MIN_WRITE_INTERVAL_SECONDS:
            return
        self._last_write = now
        self.last_applied = target
        _LOGGER.info("Setting export limit to %s W: %s", target, self.decision.reason)
        self.hass.async_create_task(
            self.hass.services.async_call(
                "input_number",
                "set_value",
                {"entity_id": self.export_limit_entity, "value": target},
                blocking=False,
            )
        )

    @callback
    def set_control_live(self, live: bool) -> None:
        self.control_live = live
        if not live:
            self._last_write = None
        self._update_control()
        self._changed()

    # --- commands -------------------------------------------------------------
    @callback
    def set_setting(self, key: str, value: Any) -> None:
        assert self.tracker is not None
        self.tracker.advance(self.now())
        current = getattr(self.tracker.settings, key)
        if isinstance(current, str):
            new: Any = str(value)
        elif key == "cycle_days":
            new = int(value)
        else:
            new = float(value)
        setattr(self.tracker.settings, key, new)
        self._update_control()
        self._changed()

    @callback
    def set_cycle_start(self, day) -> None:
        assert self.tracker is not None
        self.tracker.set_cycle_start(day, self.now())
        self._update_control()
        self._changed()

    @callback
    def set_last_bill_end(self, day) -> None:
        """Record when the previous bill period ended; the next cycle starts the day after."""
        assert self.tracker is not None
        self.tracker.last_bill_end = day.isoformat()
        self.tracker.set_cycle_start(day + timedelta(days=1), self.now())
        self._update_control()
        self._changed()

    @callback
    def target_from_last_bill(self) -> None:
        """Aim for a bill no larger than the previous one."""
        assert self.tracker is not None
        s = self.tracker.settings
        s.target_mode = TARGET_DOLLARS
        s.target_dollars = -s.last_bill_amount
        self._update_control()
        self._changed()

    @callback
    def start_new_cycle(self) -> None:
        assert self.tracker is not None
        self.tracker.start_new_cycle(self.now())
        self._update_control()
        self._changed()

    @callback
    def _changed(self) -> None:
        assert self.tracker is not None
        self.store.async_delay_save(self.tracker.as_dict, SAVE_DELAY)
        async_dispatcher_send(self.hass, self.signal)
