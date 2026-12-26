"""End-to-end tests against a real Home Assistant core."""
from datetime import timedelta

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

DOMAIN = "energy_bill_tracker"


async def _setup_power_flow(hass: HomeAssistant):
    hass.states.async_set(
        "sensor.grid", "1500", {"unit_of_measurement": "W", "device_class": "power"}
    )
    hass.states.async_set(
        "sensor.solar", "3", {"unit_of_measurement": "kW", "device_class": "power"}
    )
    r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    r = await hass.config_entries.flow.async_configure(
        r["flow_id"], {"grid_mode": "power", "solar_mode": "power"}
    )
    assert r["step_id"] == "grid_power"
    r = await hass.config_entries.flow.async_configure(
        r["flow_id"], {"grid_power_entity": "sensor.grid", "grid_invert": False}
    )
    assert r["step_id"] == "solar_power"
    r = await hass.config_entries.flow.async_configure(
        r["flow_id"], {"solar_power_entity": "sensor.solar"}
    )
    assert r["step_id"] == "tariff"
    today = dt_util.now().date().isoformat()
    r = await hass.config_entries.flow.async_configure(
        r["flow_id"],
        {
            "currency": "$",
            "import_price": 0.30,
            "export_price": 0.05,
            "daily_supply": 1.0,
            "cycle_days": 30,
            "cycle_start": today,
            "provider": "flat",
            "target_mode": "kwh",
            "target_value": 100,
        },
    )
    assert r["step_id"] == "export_control"
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {})
    assert r["type"] == "create_entry"
    await hass.async_block_till_done()
    return r["result"]


def _entity(hass, key):
    from homeassistant.helpers import entity_registry as er

    reg = er.async_get(hass)
    for ent in reg.entities.values():
        if ent.platform == DOMAIN and ent.unique_id == f"{ent.config_entry_id}_{key}":
            return ent.entity_id
    raise AssertionError(f"no entity for {key}")


async def test_power_mode_accumulates_and_numbers_work(hass: HomeAssistant, freezer):
    await _setup_power_flow(hass)

    # 1.5 kW import and 3 kW solar held for 30 minutes, ticking every minute.
    for _ in range(30):
        freezer.tick(timedelta(minutes=1))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()

    imp = float(hass.states.get(_entity(hass, "import_kwh")).state)
    sol = float(hass.states.get(_entity(hass, "solar_kwh")).state)
    assert 0.70 < imp < 0.80          # 1.5 kW * 0.5 h
    assert 1.45 < sol < 1.55          # 3 kW * 0.5 h
    assert hass.states.get(_entity(hass, "export_kwh")).state == "0.0"

    # Flip to export; export accumulates.
    hass.states.async_set(
        "sensor.grid", "-2000", {"unit_of_measurement": "W", "device_class": "power"}
    )
    await hass.async_block_till_done()
    for _ in range(30):
        freezer.tick(timedelta(minutes=1))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    exp = float(hass.states.get(_entity(hass, "export_kwh")).state)
    assert 0.95 < exp < 1.05          # 2 kW * 0.5 h

    # Changing a price via the number entity changes the cost sensor.
    await hass.services.async_call(
        "number", "set_value",
        {"entity_id": _entity(hass, "export_price"), "value": 0.10}, blocking=True,
    )
    # Energy already exported keeps the price in force when it was exported.
    credit = float(hass.states.get(_entity(hass, "export_credit")).state)
    assert abs(credit - round(exp * 0.05, 2)) < 0.011
    # New export is priced at the new rate.
    for _ in range(30):
        freezer.tick(timedelta(minutes=1))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    exp2 = float(hass.states.get(_entity(hass, "export_kwh")).state)
    credit2 = float(hass.states.get(_entity(hass, "export_credit")).state)
    assert abs(credit2 - (exp * 0.05 + (exp2 - exp) * 0.10)) < 0.015

    # Target numbers are settable; the select switches the target type.
    await hass.services.async_call(
        "number", "set_value",
        {"entity_id": _entity(hass, "target_kwh"), "value": 250}, blocking=True,
    )
    assert float(hass.states.get(_entity(hass, "target_kwh")).state) == 250
    await hass.services.async_call(
        "select", "select_option",
        {"entity_id": _entity(hass, "target_mode"), "option": "dollars"}, blocking=True,
    )
    assert hass.states.get(_entity(hass, "target_mode")).state == "dollars"
    assert hass.states.get(_entity(hass, "net_vs_target")).attributes[
        "unit_of_measurement"] == "$"
    # No export-limit entity configured, so no live switch is offered.
    from homeassistant.helpers import entity_registry as er
    assert not any(e.unique_id.endswith("_control_live")
                   for e in er.async_get(hass).entities.values() if e.platform == DOMAIN)

    # Button archives the cycle.
    await hass.services.async_call(
        "button", "press", {"entity_id": _entity(hass, "new_cycle")}, blocking=True
    )
    assert float(hass.states.get(_entity(hass, "import_kwh")).state) == 0
    bill = hass.states.get(_entity(hass, "bill_estimate"))
    assert "previous_cycle" in bill.attributes


async def test_energy_counter_mode(hass: HomeAssistant, freezer):
    attrs = {"unit_of_measurement": "kWh", "device_class": "energy"}
    hass.states.async_set("sensor.imp", "1000", attrs)
    hass.states.async_set("sensor.exp", "500", attrs)
    r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    r = await hass.config_entries.flow.async_configure(
        r["flow_id"], {"grid_mode": "energy", "solar_mode": "none"}
    )
    assert r["step_id"] == "grid_energy"
    r = await hass.config_entries.flow.async_configure(
        r["flow_id"],
        {"grid_import_energy_entity": "sensor.imp", "grid_export_energy_entity": "sensor.exp"},
    )
    assert r["step_id"] == "tariff"
    r = await hass.config_entries.flow.async_configure(
        r["flow_id"],
        {
            "currency": "$", "import_price": 0.3, "export_price": 0.05,
            "daily_supply": 1.0, "cycle_days": 30,
            "cycle_start": dt_util.now().date().isoformat(),
            "provider": "flat", "target_mode": "kwh", "target_value": 0,
        },
    )
    assert r["step_id"] == "export_control"
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {})
    assert r["type"] == "create_entry"
    await hass.async_block_till_done()

    hass.states.async_set("sensor.imp", "1002.5", attrs)
    hass.states.async_set("sensor.exp", "501.0", attrs)
    await hass.async_block_till_done()
    assert float(hass.states.get(_entity(hass, "import_kwh")).state) == 2.5
    assert float(hass.states.get(_entity(hass, "export_kwh")).state) == 1.0
    assert float(hass.states.get(_entity(hass, "net_kwh")).state) == 1.5

    # Meter reset (value drops) is ignored, not counted as negative/huge.
    hass.states.async_set("sensor.imp", "0", attrs)
    await hass.async_block_till_done()
    assert float(hass.states.get(_entity(hass, "import_kwh")).state) == 2.5

    # No solar entities when solar is not configured.
    from homeassistant.helpers import entity_registry as er
    reg = er.async_get(hass)
    assert not any(
        e.unique_id.endswith("_solar_kwh") for e in reg.entities.values() if e.platform == DOMAIN
    )


async def test_options_flow_and_reload_keeps_totals(hass: HomeAssistant, freezer):
    entry = await _setup_power_flow(hass)
    for _ in range(10):
        freezer.tick(timedelta(minutes=1))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    before = float(hass.states.get(_entity(hass, "import_kwh")).state)
    assert before > 0

    # Change source: swap to a different grid sensor, keep power mode.
    hass.states.async_set(
        "sensor.grid2", "500", {"unit_of_measurement": "W", "device_class": "power"}
    )
    r = await hass.config_entries.options.async_init(entry.entry_id)
    assert r["type"] == "form"
    r = await hass.config_entries.options.async_configure(
        r["flow_id"],
        {
            "grid_mode": "power",
            "grid_invert": True,
            "solar_mode": "none",
            "currency": "A$",
            "grid_power_entity": "sensor.grid2",
        },
    )
    assert r["type"] == "create_entry"
    await hass.async_block_till_done()

    # Entry reloaded: totals restored from storage, solar entities gone, unit updated.
    after = float(hass.states.get(_entity(hass, "import_kwh")).state)
    assert abs(after - before) < 0.05
    assert hass.states.get(_entity(hass, "bill_estimate")).attributes["unit_of_measurement"] == "A$"
    from homeassistant.helpers import entity_registry as er
    ids = [e.unique_id for e in er.async_get(hass).entities.values() if e.platform == DOMAIN]
    assert not any(i.endswith("_solar_kwh") and hass.states.get(_entity_safe(hass, i)) for i in ids)
    # Inverted sign: +500 W on the sensor now counts as export.
    for _ in range(10):
        freezer.tick(timedelta(minutes=1))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    assert float(hass.states.get(_entity(hass, "export_kwh")).state) > 0


def _entity_safe(hass, unique_id):
    from homeassistant.helpers import entity_registry as er
    reg = er.async_get(hass)
    for ent in reg.entities.values():
        if ent.unique_id == unique_id:
            return ent.entity_id
    return "sensor.none"


async def test_provider_preset_and_dry_run_export_control(hass: HomeAssistant, freezer):
    hass.states.async_set(
        "sensor.grid", "-3000", {"unit_of_measurement": "W", "device_class": "power"}
    )
    hass.states.async_set("sensor.soc", "60", {"unit_of_measurement": "%"})
    hass.states.async_set(
        "input_number.limit", "12000",
        {"min": 0, "max": 12000, "step": 500, "mode": "box"},
    )
    calls = []

    async def _set_value(call):
        calls.append(call.data)
        hass.states.async_set("input_number.limit", str(call.data["value"]),
                              dict(hass.states.get("input_number.limit").attributes))

    hass.services.async_register("input_number", "set_value", _set_value)

    r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    r = await hass.config_entries.flow.async_configure(
        r["flow_id"], {"grid_mode": "power", "solar_mode": "none"}
    )
    r = await hass.config_entries.flow.async_configure(
        r["flow_id"], {"grid_power_entity": "sensor.grid", "grid_invert": False}
    )
    r = await hass.config_entries.flow.async_configure(
        r["flow_id"],
        {
            "currency": "$",
            "provider": "energyaustralia_balance_tou_endeavour",
            "postcode": "2147",
            "import_price": 0.3, "export_price": 0.05, "daily_supply": 1.0,
            "cycle_days": 30,
            "cycle_start": (dt_util.now() - timedelta(days=10)).date().isoformat(),
            "target_mode": "kwh", "target_value": 5,
        },
    )
    assert r["step_id"] == "export_control"
    r = await hass.config_entries.flow.async_configure(
        r["flow_id"],
        {"export_limit_entity": "input_number.limit", "battery_soc_entity": "sensor.soc",
         "max_export_w": 5000},
    )
    assert r["type"] == "create_entry"
    await hass.async_block_till_done()

    # The plan's supply charge was applied once.
    supply = hass.states.get(_entity(hass, "daily_supply"))
    assert abs(float(supply.state) - 1.8513) < 1e-4
    assert hass.states.get(_entity(hass, "current_period")).state

    # Export 3 kW for 6 h: way ahead of a 5 kWh target.
    for _ in range(60):
        freezer.tick(timedelta(minutes=6))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    rec = hass.states.get(_entity(hass, "recommended_export_limit"))
    assert rec.attributes["mode"].startswith("dry run")
    assert rec.state not in ("unknown", "unavailable")
    # Dry run: nothing was written.
    assert calls == []

    # Turn live on: the limit is written, quantised to the step.
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": _entity(hass, "control_live")}, blocking=True
    )
    await hass.async_block_till_done()
    assert len(calls) == 1
    assert calls[0]["entity_id"] == "input_number.limit"
    assert calls[0]["value"] % 500 == 0

    # Rate limited: a further tick inside the minimum interval writes nothing more.
    freezer.tick(timedelta(minutes=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert len(calls) == 1


async def test_last_bill_fields_and_target_bill_sign(hass: HomeAssistant, freezer):
    await _setup_power_flow(hass)
    today = dt_util.now().date()
    end = today - timedelta(days=39)

    await hass.services.async_call(
        "date", "set_value",
        {"entity_id": _entity(hass, "last_bill_end"), "date": end.isoformat()}, blocking=True,
    )
    assert hass.states.get(_entity(hass, "last_bill_end")).state == end.isoformat()
    start = end + timedelta(days=1)
    assert hass.states.get(_entity(hass, "cycle_start_date")).state == start.isoformat()

    await hass.services.async_call(
        "number", "set_value",
        {"entity_id": _entity(hass, "last_bill_amount"), "value": 181.57}, blocking=True,
    )
    await hass.services.async_call(
        "button", "press", {"entity_id": _entity(hass, "target_from_last_bill")}, blocking=True
    )
    await hass.async_block_till_done()
    assert float(hass.states.get(_entity(hass, "target_bill")).state) == 181.57
    assert hass.states.get(_entity(hass, "target_mode")).state == "dollars"

    # A negative target bill means "I am paid"; stored as money earned.
    await hass.services.async_call(
        "number", "set_value",
        {"entity_id": _entity(hass, "target_bill"), "value": -100}, blocking=True,
    )
    assert float(hass.states.get(_entity(hass, "target_bill")).state) == -100
    manager = next(iter(hass.data[DOMAIN].values()))
    assert manager.tracker.settings.target_dollars == 100
