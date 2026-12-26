"""Tests for the tariff engine and the export controller (no Home Assistant)."""
import sys
import types
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import importlib.util
import pathlib

_base = pathlib.Path(__file__).parent.parent / "custom_components/energy_bill_tracker"
pkg = types.ModuleType("ebtpkg")
pkg.__path__ = [str(_base)]
sys.modules["ebtpkg"] = pkg


def _load(name):
    spec = importlib.util.spec_from_file_location(f"ebtpkg.{name}", _base / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[f"ebtpkg.{name}"] = mod
    spec.loader.exec_module(mod)
    return mod


tariffs = _load("tariffs")
core = _load("core")
control = _load("control")

TZ = ZoneInfo("Australia/Sydney")
EA = tariffs.PROVIDER_EA_BALANCE_ENDEAVOUR


def ea():
    return tariffs.get_preset(EA)


def test_ea_periods():
    t = ea()
    # Saturday 2026-12-26 is a weekend: no peak, shoulder 10-14
    assert t.period_at(datetime(2026, 12, 26, 12, 0, tzinfo=TZ))[1] == 0.1235
    assert t.period_at(datetime(2026, 12, 26, 17, 0, tzinfo=TZ))[1] == 0.3569
    # Monday 2026-12-28 17:00 is peak (summer rate)
    name, imp, exp = t.period_at(datetime(2026, 12, 28, 17, 0, tzinfo=TZ))
    assert name == "Peak" and imp == 0.4657 and exp == 0.03
    # Monday in winter: the higher peak rate
    assert t.period_at(datetime(2026, 6, 15, 17, 0, tzinfo=TZ))[1] == 0.4714
    # Peak window is end-exclusive
    assert t.period_at(datetime(2026, 12, 28, 20, 0, tzinfo=TZ))[1] == 0.3569
    assert abs(t.daily_supply - 1.8513) < 1e-9


def test_flat_export_does_not_vary():
    assert ea().export_varies() is False


def test_custom_tariff_round_trip_and_errors():
    t = ea()
    import json
    t2 = tariffs.parse_custom_tariff(json.dumps(t.as_dict()))
    now = datetime(2026, 12, 28, 17, 0, tzinfo=TZ)
    assert t2.period_at(now) == t.period_at(now)
    for bad in ("", "not json", "[]", '{"periods": 5}'):
        try:
            tariffs.parse_custom_tariff(bad)
        except tariffs.TariffError:
            pass
        else:
            raise AssertionError(f"accepted {bad!r}")


def _tracker(tariff=None, days=30):
    start = datetime(2026, 12, 1, tzinfo=TZ)
    s = core.Settings(cycle_days=days, daily_supply=1.0)
    t = core.Tracker(tz=TZ, cycle_start=start, settings=s, tariff=tariff)
    t.last_ts = start
    return t


def test_energy_priced_by_period():
    t = _tracker(ea())
    # Monday 2026-12-07 17:00 peak; 1 kWh import
    t.add_energy(datetime(2026, 12, 7, 17, 0, tzinfo=TZ), import_kwh=1.0)
    # Same day 11:00 shoulder; 1 kWh import
    t.add_energy(datetime(2026, 12, 7, 17, 30, tzinfo=TZ), import_kwh=0.0)
    assert abs(t.import_cost() - 0.4657) < 1e-9


def test_decide_rules():
    cfg = control.ControlConfig(max_export_w=5000)
    now = datetime(2026, 12, 11, 12, 0, tzinfo=TZ)
    t = _tracker()
    t.settings.target_kwh = 100
    # too early: no projection
    d = control.decide(t, datetime(2026, 12, 1, 1, 0, tzinfo=TZ), 50, cfg)
    assert d.cap_w == 5000 and d.ahead is None
    # behind target -> full export
    t.add_energy(now, export_kwh=10)           # 10 kWh in 10 d -> 30 projected
    d = control.decide(t, now, 50, cfg)
    assert d.cap_w == 5000 and d.ahead is False
    # ahead, battery not full -> capped
    t.add_energy(now, export_kwh=200)
    d = control.decide(t, now, 50, cfg)
    assert d.cap_w == t.settings.ahead_cap_w and d.ahead is True
    # ahead, battery full or unknown -> full
    assert control.decide(t, now, 97, cfg).cap_w == 5000
    assert control.decide(t, now, None, cfg).cap_w == 5000
    # price floor beats everything
    t.settings.min_export_price = 0.10
    assert control.decide(t, now, 50, cfg).cap_w == 0.0


def test_quantise():
    assert control.quantise(1234, 500, 0, 12000) == 1000
    assert control.quantise(99999, 500, 0, 12000) == 12000
    assert control.quantise(-5, 500, 0, 12000) == 0
