<p align="center">
  <a href="https://unitech-supplies.com"><img src="custom_components/energy_bill_tracker/brand/logo.png" alt="Unitech Supplies" width="320"></a>
</p>

# Energy Bill Tracker for Home Assistant

[![HACS Custom](https://img.shields.io/badge/HACS-Custom-orange.svg)](https://hacs.xyz)
[![Validate](https://github.com/sag007/UniTech-Supplies-HA-Energy-Bill-Tracker/actions/workflows/validate.yml/badge.svg)](https://github.com/sag007/UniTech-Supplies-HA-Energy-Bill-Tracker/actions/workflows/validate.yml)

Tracks **solar production**, **grid import** and **grid export** over your own **bill cycle**, prices them, shows your **bill so far and projected bill**, and tells you whether you are on track for a **target bill or target net energy (kWh)**. Optionally it recommends (or sets) a **grid export limit** so you export only as much as you need to hit the target.

> Made by **[Unitech Supplies](https://unitech-supplies.com)**. Free and open source (MIT). If it saves you money, a star on this repo or a visit to [unitech-supplies.com](https://unitech-supplies.com) is much appreciated.

## Quick start

1. **Install** (see below) and restart Home Assistant.
2. **Add the integration:** Settings → Devices & services → Add integration → *Energy Bill Tracker*.
3. **Pick your sensors:** grid import/export (one power sensor, or two energy counters) and, if you have solar, a solar sensor.
4. **Pick your tariff:** choose a preset, *Flat rate* with your own prices, or a custom JSON tariff.
5. **Set your cycle:** open the new device and set **Bill cycle start** to the first day of your current bill and **Bill cycle length** (e.g. 90 days).
6. **Set your target** (see *Targets and sign convention* below).
7. Optional: add the entities to a dashboard (`dashboard_example.yaml`).

Nothing is ever written to your inverter or any other device unless you complete the *Export control* setup below **and** turn on the live switch.



You choose the source sensors in the UI, so it works with any meter or inverter that Home Assistant can read (Carlo Gavazzi, Shelly EM, Victron, Fronius, SolarEdge, Tesla, DSMR, ...).

## Install

**HACS (custom repository):** HACS → Integrations → ⋮ → Custom repositories → add this repo as *Integration* → install → restart Home Assistant.

**Manual:** copy `custom_components/energy_bill_tracker` into your `/config/custom_components/` folder and restart.

Then: Settings → Devices & services → **Add integration** → *Energy Bill Tracker*.

## Choosing your sensors

| Grid measurement | Pick | Notes |
|---|---|---|
| **One power sensor** | any `sensor` with device class *power* | Positive = importing, negative = exporting. Tick **Invert** if yours is reversed. W and kW both work. |
| **Two energy counters** | an import and an export `sensor` with device class *energy* | Cumulative kWh (or Wh/MWh). Meter resets are ignored rather than counted. |

| Solar measurement | Pick |
|---|---|
| No solar | nothing (solar entities are not created) |
| Power sensor | one *power* sensor (sum several inverters with a template sensor first) |
| Energy counter | one cumulative *energy* sensor |

You can change all of this later from the integration's **Configure** button.

> Energy counters are the more accurate choice if your meter exposes them. Power mode integrates readings over time (like the Riemann-sum helper), so it is very close but not billing-grade.

## What you get

**Settings (number, select and switch entities, editable from dashboards or automations)**
Import price, Export price, Daily supply charge, **Target type** (kWh or money), **Target (kWh)**, **Target bill** (money mode: the bill you want, negative = you are paid), **Last bill amount**, **Last bill period end** (sets the cycle start to the next day), **Bill cycle start**, Bill cycle length, Export cap when ahead of target, Minimum export price to export. Plus buttons: **Start new bill cycle now** and **Set target bill to last bill**.

## Targets and sign convention

Both targets are written the way a bill reads: **positive = you owe, negative = you are owed.**

| Target | Positive | Negative |
|---|---|---|
| **Target bill** ($) | You pay that much at the end of the cycle | They owe you (e.g. `-100` = a $100 credit) |
| **Target net kWh** | You import that much more than you export | You export that much more than you import |

`0` means "break even": no bill / no net import. A `-100` credit may be out of reach if your daily supply charge alone is more than your export income, and the tracker will simply show you as not on track.

### Unpaid bills and the opening balance

If you have a bill you have not paid yet (or charges from before you started tracking), enter it as **Opening balance**. The tracker adds it to *Bill so far*, so the controller keeps working towards your target until the balance is cleared. The opening balance is treated as a fixed amount: it counts once in *Bill so far* and in the projected bill, and is never scaled up over the rest of the cycle (only energy tracked this cycle is projected). When you pay it, set the opening balance back to `0`. When a new bill arrives, update **Last bill amount** and **Last bill period end** (this also moves the cycle start to the next day), or just edit the opening balance. **Set target bill to last bill** copies the last bill amount into the target ("pay no more than last time").

**Sensors**
- Grid import / export / solar production this cycle (kWh)
- Net energy this cycle (import − export)
- Projected net energy at cycle end, **Projected gap to target** (positive = projected to fall short) and **Needed per day to hit target**
- Import cost, Export credit, Supply charge so far, **Bill so far**, **Projected bill at cycle end**
- Current tariff period, current import and export price
- **Recommended export limit** (W), with the reason and dry-run/live mode as attributes
- Days remaining, Cycle progress, and the binary sensor **On track for target**

`Bill so far` = import cost − export credit + daily supply × days elapsed. Energy is priced at the rate in force when it was measured, so changing a price only affects future energy. The previous cycle's totals are kept as the `previous_cycle` attribute.

## Providers and tariffs

Pick a provider/plan from the dropdown to load its time-of-use rates and daily supply charge, choose *Flat rate* and enter prices yourself, or paste a *Custom* tariff as JSON. Preset rates are a snapshot (the date they were checked and the source are attributes of the *Current tariff period* sensor): check them against your bill.

Included preset: EnergyAustralia Balance Plan, Time of Use (My Connect), Endeavour Energy zone. Rates were taken from Energy Made Easy on 2026-12-26 and include GST.

Custom tariff JSON:

```json
{
  "name": "My plan", "daily_supply": 1.10,
  "default_import": 0.30, "default_export": 0.05,
  "periods": [
    {"name": "Peak", "import_price": 0.50, "export_price": 0.12,
     "days": "weekdays", "start": "16:00", "end": "20:00", "months": [11, 12, 1, 2, 3]}
  ]
}
```

The first matching period wins; periods that run past midnight are allowed. `export_price` is optional (falls back to the default).

## Export control (optional)

### How control works (it never touches your inverter directly)

The tracker does **not** talk to inverters. The only thing it can write is **one `input_number` helper that you choose**, which holds the maximum grid feed-in in watts. Making that number actually change your inverter is up to you, with whatever integration you already use for it. For example:

- **Victron (Modbus):** an automation that triggers when the helper changes and writes it to the Max Feed-In Limit register (`number.set_value` / `modbus.write_register`). A worked example is in `examples/victron_modbus_feed_in.yaml`.
- **Other brands** (SolarEdge, Fronius, Sungrow, Growatt, ...): the same pattern, writing the helper's value to whichever entity or service sets export limit.
- **No inverter control:** leave the export-limit entity blank. You still get all the bill tracking plus the **Recommended export limit** sensor to act on yourself.

Setting it up: create a helper (Settings → Devices & services → Helpers → Number, min 0, max = your export limit in W, step 100), create your automation that pushes it to the inverter, then choose that helper in the integration's **Configure** screen. Control is **off by default** (dry-run).


Choose your export-limit `input_number` (for example the one your automation writes to the inverter), optionally a battery state-of-charge sensor, and the maximum export power. The tracker then recommends a limit:

1. Feed-in price below your minimum: 0 W.
2. Too early to project, or behind target: full export.
3. Ahead of target and the battery below 95%: the *Export cap when ahead of target*, banking energy in the battery.
4. Ahead but battery full or unknown: full export.

It starts in **dry-run**: the *Recommended export limit* sensor shows what it would do and nothing is written. Turn on **Apply export limit (live)** to have it set your `input_number`, at most once every 10 minutes, rounded down to the entity's step and kept inside its min/max. It never changes your minimum battery charge. Note that with a flat feed-in rate, exporting at peak pays no premium; the saving comes from avoiding peak imports.

## How cycles work

A cycle starts at local midnight on the date you choose and lasts *cycle length* days. When it ends, the next one starts immediately and the finished totals are kept in `previous_cycle`. If Home Assistant was off across a boundary, whole missed cycles are skipped. Projections are linear (so far × total/elapsed) and only start after 6 hours of the cycle (1 day on a time-of-use tariff).

Totals are saved to disk and survive restarts. Time when a sensor is unavailable, or when Home Assistant was stopped for more than 5 minutes, is not counted.

## Example automation

```yaml
automation:
  - alias: "Warn when over energy target"
    trigger:
      - platform: state
        entity_id: binary_sensor.energy_bill_tracker_on_track_for_target
        to: "off"
        for: "06:00:00"
    action:
      - service: notify.notify
        data:
          message: >
            Projected to fall short of target by {{ states('sensor.energy_bill_tracker_projected_gap_to_target') }}.
            Needed per day: {{ states('sensor.energy_bill_tracker_needed_per_day_to_hit_target') }}.
```

## Limitations

- Preset rates are a snapshot and may be out of date; public holidays are not treated as weekends.
- Prices exclude GST/VAT unless you enter them inclusive.
- Entity IDs follow the device name; check yours under Settings → Entities.

## Development

```
pip install pytest pytest-homeassistant-custom-component
pytest
```

`core.py` has no Home Assistant imports and holds all the accounting maths.

## Credits and licence

Built by [Unitech Supplies](https://unitech-supplies.com). Code is MIT licensed (see `LICENSE`); the Unitech name and logo are not covered by the licence (see `BRAND.md`). Issues and pull requests are welcome.
