import math

import numpy as np

from fleetlab import checks, dispatch, telemetry as tm
from fleetlab.battery import Battery, BatterySpec
from fleetlab.prices import synthetic_prices


def test_battery_efficiency_sits_on_the_right_side():
    spec = BatterySpec(wear_usd_mwh=0)
    b = Battery(spec, soc_kwh=20.0)
    out = b.step(20.0)                       # 5 kWh to the grid in 15 minutes
    assert math.isclose(out, 5.0)
    assert math.isclose(b.soc_kwh, 20.0 - 5.0 / spec.eta)
    b2 = Battery(spec, soc_kwh=spec.capacity_kwh - 1.0)
    got = b2.step(-20.0)                     # only 1 kWh of room left
    assert math.isclose(-got, 1.0 / spec.eta)
    assert math.isclose(b2.soc_kwh, spec.capacity_kwh)


def test_reserve_is_never_sold():
    spec = BatterySpec(reserve_frac=0.4)
    b = Battery(spec, soc_kwh=spec.reserve_kwh + 1.0)
    for _ in range(10):
        b.step(20.0)
    assert b.soc_kwh >= spec.reserve_kwh - 1e-12


def test_dp_never_beats_lp_and_lands_close():
    spec = BatterySpec()
    p = np.array([20, 18, 15, -5, 30, 120, 300, 90, 40, 25, 22, 20] * 8, dtype=float)
    level = 196
    soc = spec.reserve_kwh + level * 0.1
    _, _, lp = dispatch.solve_lp(p, spec, soc, soc_end=soc)
    dp = dispatch.solve_dp(p, spec, level, 0.1)
    assert dp <= lp + 1e-9 and (lp - dp) / lp < 0.02


def test_pipeline_checks_all_pass():
    cfg = tm.FleetConfig(gateways=300, minutes=6)
    stream, truth = tm.simulate(cfg)
    con, stats = tm.ingest(stream, cfg)
    tm.rollup(con, cfg)
    for c in checks.telemetry_checks(con, stream, truth, stats, cfg):
        assert c["passed"], c


def test_dispatch_checks_all_pass():
    px = synthetic_prices("2025-07-01", "2025-08-31")
    spec = BatterySpec()
    strats = dispatch.all_strategies(px.index)
    res = [dispatch.run(s, px, spec) for s in strats]
    bound = strats[-1].bound
    assert checks.ceiling_check(res, bound)["passed"]
    assert checks.energy_balance_check(res)["passed"]
    assert checks.lp_dp_check(px, spec)["passed"]
    assert checks.lookahead_check(px, spec, dispatch.all_strategies)["passed"]
