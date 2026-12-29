"""Unit tests for the pure accounting core (no Home Assistant needed)."""
import importlib.util
import pathlib
import sys
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

_path = pathlib.Path(__file__).parent.parent / "custom_components/energy_bill_tracker/core.py"
_spec = importlib.util.spec_from_file_location("ebt_core", _path)
core = importlib.util.module_from_spec(_spec)
sys.modules["ebt_core"] = core
_spec.loader.exec_module(core)

TZ = ZoneInfo("Australia/Sydney")
START = datetime(2026, 12, 1, tzinfo=TZ)


def make(days=30, **kw):
    s = core.Settings(import_price=0.30, export_price=0.05, daily_supply=1.0,
                      cycle_days=days, **kw)
    t = core.Tracker(tz=TZ, cycle_start=START, settings=s)
    t.last_ts = START
    return t


def run(t, start, minutes, grid, solar=0):
    """Hold readings for N minutes, ticking every minute like the integration."""
    t.update(start, grid, solar)
    for m in range(1, minutes + 1):
        t.advance(start + timedelta(minutes=m))
    return start + timedelta(minutes=minutes)


def test_import_and_export_integration():
    t = make()
    now = run(t, START, 120, 1000)        # 1 kW import for 2 h
    now = run(t, now, 120, -500)          # 0.5 kW export for 2 h
    t.update(now, 0, 0)
    assert abs(t.import_kwh - 2.0) < 1e-9
    assert abs(t.export_kwh - 1.0) < 1e-9
    assert abs(t.net_kwh - 1.0) < 1e-9


def test_solar_never_negative():
    t = make()
    now = run(t, START, 60, 0, -50)
    now = run(t, now, 60, 0, 3000)
    t.update(now, 0, 0)
    assert abs(t.solar_kwh - 3.0) < 1e-9


def test_gap_not_integrated():
    t = make()
    t.update(START, 1000, 0)
    t.update(START + timedelta(hours=3), 1000, 0)   # HA was down
    assert t.import_kwh == 0


def test_unavailable_sensor_stops_accumulating():
    t = make()
    t.update(START, 1000, 0)
    t.update(START + timedelta(minutes=2), None, 0)
    t.update(START + timedelta(minutes=4), None, 0)
    assert abs(t.import_kwh - 1000 * 2 / 60 / 1000) < 1e-9


def test_bill_maths():
    t = make()
    t.add_energy(START + timedelta(days=1), import_kwh=100.0, export_kwh=40.0)
    now = START + timedelta(days=10)
    # 100*0.30 - 40*0.05 + 10*1.00
    assert abs(t.bill_estimate(now) - (30 - 2 + 10)) < 1e-9


def test_price_change_only_affects_future_energy():
    t = make()
    t.add_energy(START + timedelta(days=1), import_kwh=10.0)
    t.settings.import_price = 0.50
    t.add_energy(START + timedelta(days=2), import_kwh=10.0)
    assert abs(t.import_cost() - (10 * 0.30 + 10 * 0.50)) < 1e-9


def test_projection_and_kwh_target():
    t = make(days=30)
    t.add_energy(START + timedelta(days=1), import_kwh=50.0, export_kwh=250.0)
    now = START + timedelta(days=10)
    # exported net 200 kWh after 10 days -> 600 projected
    t.settings.target_mode = "kwh"
    t.settings.target_kwh = 500
    assert abs(t.projected_achieved(now) - 600) < 1e-9
    assert abs(t.gap_to_target(now) - (-100)) < 1e-9
    assert t.on_track(now) is True
    t.settings.target_kwh = 800
    assert t.on_track(now) is False
    # still need (800-200)/20 per day
    assert abs(t.needed_per_day(now) - 30.0) < 1e-9


def test_dollar_target_counts_supply_charge():
    t = make(days=30)
    t.add_energy(START + timedelta(days=1), export_kwh=400.0)   # 400*0.05 = 20 credit
    now = START + timedelta(days=10)
    t.settings.target_mode = "dollars"
    t.settings.target_dollars = 0
    # bill so far = -20 + 10 supply = -10 -> earned 10
    assert abs(t.achieved_so_far(now) - 10) < 1e-9
    # projected bill = -20*3 + 30 = -30 -> earned 30
    assert abs(t.projected_achieved(now) - 30) < 1e-9
    assert t.on_track(now) is True
    t.settings.target_dollars = 100
    assert t.on_track(now) is False


def test_projection_does_not_scale_opening_balance():
    t = make(days=30)
    t.settings.opening_balance = 100.0
    t.settings.opening_export_kwh = -20.0   # 20 kWh net imported before tracking
    t.add_energy(START + timedelta(days=1), export_kwh=400.0)   # $20 credit
    now = START + timedelta(days=10)
    # tracked -20 scaled x3 = -60, plus fixed opening 100, plus 30 supply
    assert abs(t.projected_bill(now) - (-60 + 100 + 30)) < 1e-9
    # tracked net -400 scaled x3 = -1200, opening net +20 kWh imported
    assert abs(t.projected_net_kwh(now) - (-1200 + 20)) < 1e-9
    # bill so far still includes the opening balance once
    assert abs(t.bill_estimate(now) - (-20 + 100 + 10)) < 1e-9


def test_legacy_target_migrates_with_sign_flip():
    s = core.Settings.from_dict({"target_net_kwh": -120, "cycle_days": 30})
    assert s.target_kwh == 120


def test_no_projection_too_early():
    t = make()
    now = START + timedelta(hours=2)
    assert t.projected_net_kwh(now) is None
    assert t.on_track(now) is None


def test_cycle_rollover_splits_energy_at_boundary():
    t = make(days=1)
    t.last_ts = START + timedelta(hours=23, minutes=58)
    t.grid_w = 1000
    t.update(START + timedelta(days=1, minutes=2), 1000, 0)
    assert t.previous_cycle is not None
    assert t.cycle_start == START + timedelta(days=1)
    # 2 min before midnight in old cycle, 2 min after in new (1 kW)
    assert abs(t.previous_cycle["import_kwh"] - 2 / 60) < 1e-3
    assert abs(t.import_kwh - 2 / 60) < 1e-6


def test_fast_forward_skips_whole_cycles():
    t = make(days=10)
    t.fast_forward(START + timedelta(days=35))
    assert t.cycle_start == START + timedelta(days=30)


def test_manual_new_cycle():
    t = make()
    t.add_energy(START + timedelta(days=1), import_kwh=12.0)
    now = START + timedelta(days=5, hours=3)
    t.last_ts = now
    t.start_new_cycle(now)
    assert t.import_kwh == 0
    assert t.previous_cycle["import_kwh"] == 12.0
    assert t.cycle_start == datetime(2026, 12, 6, tzinfo=TZ)


def test_add_energy_ignores_negative():
    t = make()
    t.add_energy(START + timedelta(hours=1), import_kwh=2.5, export_kwh=-1)
    assert t.import_kwh == 2.5 and t.export_kwh == 0


def test_persistence_roundtrip():
    t = make()
    t.add_energy(START + timedelta(hours=1), import_kwh=5, export_kwh=2, solar_kwh=9)
    t.applied_provider = "x"
    t.previous_cycle = {"bill": 1.0}
    t2 = core.Tracker.from_dict(t.as_dict(), TZ)
    assert (t2.import_kwh, t2.export_kwh, t2.solar_kwh) == (5, 2, 9)
    assert t2.cycle_start == START
    assert t2.settings.cycle_days == 30
    assert t2.previous_cycle == {"bill": 1.0}
    assert abs(t2.import_cost() - 1.5) < 1e-9
    assert t2.applied_provider == "x"


def test_dst_cycle_is_midnight_aligned():
    # Sydney DST starts 2026-10-04: a 7-day cycle spans 167 h, not 168 h.
    start = datetime(2026, 10, 1, tzinfo=TZ)
    end = core.cycle_end(start, 7, TZ)
    assert end == datetime(2026, 10, 8, tzinfo=TZ)


def test_opening_balance_and_cycle_start_move():
    from datetime import date, datetime, timedelta, timezone
    from custom_components.energy_bill_tracker.core import Settings, Tracker, local_midnight

    tz = timezone(timedelta(hours=11))
    now = datetime(2026, 12, 26, 12, 0, tzinfo=tz)
    t = Tracker(tz=tz, cycle_start=local_midnight(date(2026, 12, 26), tz),
                settings=Settings(daily_supply=2.0, cycle_days=90, target_mode="dollars"))
    t.last_ts = now
    t.set_cycle_start(date(2026, 11, 17), now)
    assert round(t.elapsed_days(now), 2) == 39.5
    t.settings.opening_balance = 10.0
    t.settings.opening_export_kwh = 12.0
    assert round(t.bill_estimate(now), 2) == round(39.5 * 2.0 + 10.0, 2)
    assert t.net_kwh == -12.0
    assert t.cycle_end.date() == date(2027, 2, 15)
    # future dates are clamped to today
    t.set_cycle_start(date(2027, 1, 5), now)
    assert t.cycle_start.date() == date(2026, 12, 26)
