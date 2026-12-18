"""The checks are only worth showing if they can fail. Each test here breaks
the code on purpose and demands that the matching check goes red."""
import numpy as np
import pytest

from fleetlab import checks, dispatch, telemetry as tm
from fleetlab.battery import BatterySpec
from fleetlab.prices import synthetic_prices

PX = synthetic_prices("2025-07-01", "2025-08-15")
SPEC = BatterySpec()


def test_lookahead_check_catches_a_peeking_strategy(monkeypatch):
    class LeakyLP(dispatch.ForecastLP):
        """Bug on purpose: plans each day with that day's settled prices."""
        def act(self, i, visible, soc, spec):
            if i == 0 or self.days[i] != self.days[i - 1]:
                n = int(np.sum(self.days[i:i + 100] == self.days[i]))
                grid, _, _ = dispatch.solve_lp(self.leak[i:i + n], spec, soc, soc_end=soc)
                self.plan, self.plan_start = grid / spec.dt_h, i
            return float(self.plan[i - self.plan_start])

    real_run = dispatch.run

    def run_with_leak(strategy, prices, spec, soc0=None, start_i=None, stop_i=None, arr=None):
        if isinstance(strategy, LeakyLP):
            strategy.leak = prices.to_numpy() if arr is None else arr
        return real_run(strategy, prices, spec, soc0, start_i, stop_i, arr)

    def factory(idx):
        return [dispatch.FixedSchedule(), dispatch.Threshold(), LeakyLP(), dispatch.PerfectForesight()]

    monkeypatch.setattr(checks, "run", run_with_leak)
    res = checks.lookahead_check(PX, SPEC, factory)
    assert not res["passed"], res
    assert "Forecast LP" not in res["detail"].split("ceiling")[0]   # failed for the right reason


def test_ceiling_check_catches_an_impossible_result():
    results = [dispatch.run(s, PX, SPEC) for s in dispatch.all_strategies(PX.index)]
    bound = results[-1].total
    results[0].revenue = results[0].revenue * 0 + 1.0     # fake a huge profit
    assert not checks.ceiling_check(results, bound)["passed"]


def test_energy_check_catches_free_energy():
    r = dispatch.run(dispatch.FixedSchedule(), PX, SPEC)
    r.soc = r.soc + 0.5                                   # SOC trace drifts from the energy flows
    assert not checks.energy_balance_check([r])["passed"]


def test_lp_dp_check_catches_a_bad_lp(monkeypatch):
    real = checks.solve_lp
    monkeypatch.setattr(checks, "solve_lp", lambda p, s, a, soc_end=None: (*real(p, s, a, soc_end)[:2], 0.0))
    assert not checks.lp_dp_check(PX, SPEC)["passed"]


def test_dedup_check_catches_double_inserts():
    cfg = tm.FleetConfig(gateways=200, minutes=5)
    stream, truth = tm.simulate(cfg)
    con, stats = tm.ingest(stream, cfg)
    tm.rollup(con, cfg)
    stats["stored"] += 1                                  # pretend one duplicate slipped in
    res = checks.telemetry_checks(con, stream, truth, stats, cfg)
    assert not res[0]["passed"]
    assert all(r["passed"] for r in res[1:])
