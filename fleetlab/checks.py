"""Every number in the report has a check here. A check that cannot run
(for example the benchmark on synthetic prices) says so instead of passing."""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import telemetry as tm
from .dispatch import PerfectForesight, run, solve_dp, solve_lp

# Modo Energy's ERCOT BESS index: average grid-scale battery revenue, all services.
# 2023 and 2024 are full-year figures; 2025 is Modo's Nowcast for the full year.
BENCHMARK_USD_KW_YEAR = {2023: 193.0, 2024: 56.0, 2025: 29.4}


def _c(name, passed, detail, skipped=False):
    return {"name": name, "passed": bool(passed), "skipped": skipped, "detail": detail}


# ---------------------------------------------------------------- telemetry
def telemetry_checks(con, stream, truth, stats, cfg):
    out = []
    out.append(_c("Every good reading stored exactly once",
                   stats["stored"] == truth["good_unique"],
                   f"{stats['stored']:,} stored, {truth['good_unique']:,} expected"))
    out.append(_c("Every bad reading quarantined",
                   stats["quarantined"] == truth["bad_unique"],
                   f"{stats['quarantined']:,} quarantined, {truth['bad_unique']:,} injected"))
    out.append(_c("Every duplicate dropped",
                   stats["dups_dropped"] == truth["dup_copies"],
                   f"{stats['dups_dropped']:,} dropped, {truth['dup_copies']:,} injected"))
    late = tm.late_rows_stored(con, stream)
    out.append(_c("Every late upload stored",
                   late == truth["late"], f"{late:,} stored, {truth['late']:,} buffered on gateways"))
    missing = tm.devices_missing_data(con, cfg)
    out.append(_c("Only rebooted gateways lost data",
                   missing == truth["wiped_devices"],
                   f"{len(missing)} gateways missing data, {len(truth['wiped_devices'])} lost their buffer"))
    e = con.execute("SELECT sum(energy_kwh) FROM telemetry_1m").fetchall()[0][0]
    out.append(_c("Rollup energy matches the raw readings",
                   abs(e - truth["energy_kwh"]) < 1e-6 * max(1.0, truth["energy_kwh"]),
                   f"{e:,.6f} kWh vs {truth['energy_kwh']:,.6f} kWh"))
    drift = tm.drifted_devices(con, cfg)
    out.append(_c("Bad clocks detected",
                   drift == truth["drifted"], f"{len(drift)} found, {len(truth['drifted'])} injected"))
    return out


# ---------------------------------------------------------------- dispatch
def ceiling_check(results, bound):
    worst = max(r.total for r in results if r.name != "Perfect foresight")
    return _c("No strategy beats perfect foresight",
              all(r.total <= bound + 1e-6 for r in results),
              f"best real strategy ${worst:,.2f} vs ceiling ${bound:,.2f}")


def lp_dp_check(prices: pd.Series, spec, n_days=4, seed=3):
    days = pd.Series(prices.to_numpy(), index=prices.index).groupby(prices.index.date)
    spread = days.agg(lambda s: s.max() - s.min())
    full = [d for d, g in days if len(g) == 96]
    picks = list(spread[spread.index.isin(full)].nlargest(2).index)
    rng = np.random.default_rng(seed)
    rest = [d for d in full if d not in picks]
    picks += list(rng.choice(rest, min(n_days - 2, len(rest)), replace=False))
    step = 0.1
    level = int(round((spec.capacity_kwh / 2 - spec.reserve_kwh) / step))
    soc = spec.reserve_kwh + level * step
    gaps, ok = [], True
    for d in picks:
        p = days.get_group(d).to_numpy()
        _, _, lp = solve_lp(p, spec, soc, soc_end=soc)
        dp = solve_dp(p, spec, level, step)
        ok &= dp <= lp + 1e-6
        gaps.append((lp - dp) / max(abs(lp), 1.0))
    ok &= max(gaps) <= 0.02
    return _c("LP and DP agree on sample days", ok,
              f"{len(picks)} days, largest gap {max(gaps):.2%}, DP never above LP")


def energy_balance_check(results):
    bad = []
    for r in results:
        s = r.spec
        cells_in = (-r.grid_kwh.clip(max=0)).sum() * s.eta
        cells_out = r.grid_kwh.clip(min=0).sum() / s.eta
        err = r.soc_start + cells_in - cells_out - r.soc[-1]
        in_bounds = (r.soc.min() >= s.reserve_kwh - 1e-6) and (r.soc.max() <= s.capacity_kwh + 1e-6)
        power_ok = np.abs(r.grid_kwh).max() / s.dt_h <= s.power_kw + 1e-6
        if abs(err) > 1e-6 * len(r.soc) or not in_bounds or not power_ok:
            bad.append(r.name)
    return _c("Energy, SOC, and power limits hold",
              not bad, "all strategies" if not bad else "broken: " + ", ".join(bad))


def lookahead_check(prices: pd.Series, spec, strategies_factory):
    """Scramble every price after a cut. Decisions before the cut must not move.
    The perfect-foresight ceiling should move, which proves the test can see a peek."""
    arr = prices.to_numpy(dtype=float)
    clean, caught = [], False
    for frac in (0.4, 0.75):
        for strat in strategies_factory(prices.index):
            ref = run(strat, prices, spec)
            start = len(arr) - len(ref.grid_kwh)
            cut = start + int(frac * len(ref.grid_kwh))
            fake = arr.copy()
            fake[cut:] = np.where(np.arange(len(arr) - cut) % 2, 5000.0, -500.0)
            test = run(type(strat)(), prices, spec, stop_i=cut, arr=fake)
            same = np.allclose(test.grid_kwh, ref.grid_kwh[:cut - start], atol=1e-9)
            if strat.peeks:
                caught |= not same
            elif same:
                clean.append(strat.name)
    names = {s.name for s in strategies_factory(prices.index) if not s.peeks}
    ok = caught and set(clean) == names
    return _c("No look-ahead in any real strategy", ok,
              "decisions unchanged when future prices are scrambled; the test does flag perfect foresight"
              if ok else f"clean: {sorted(set(clean))}, ceiling flagged: {caught}")


def benchmark_check(result, synthetic: bool):
    if synthetic:
        return _c("Revenue in a plausible range", True,
                  "skipped: synthetic prices. Run with ERCOT data to check against Modo Energy", skipped=True)
    net = result.revenue - result.grid_kwh.clip(min=0) / 1000 * result.spec.wear_usd_mwh
    s = pd.Series(net, index=result.index)
    by_year = s.groupby(s.index.year)
    for year in sorted(BENCHMARK_USD_KW_YEAR, reverse=True):
        if year in by_year.groups:
            part = by_year.get_group(year)
            share = len(part) / (365 * 96)
            ours = part.sum() / result.spec.power_kw / share
            ref = BENCHMARK_USD_KW_YEAR[year]
            ok = 0.2 * ref <= ours <= 5 * ref
            return _c("Revenue in a plausible range", ok,
                      f"{year}: ${ours:,.1f}/kW-yr here vs ${ref}/kW-yr Modo ERCOT index "
                      f"(arbitrage only vs all services, so same order of magnitude is the bar)")
    return _c("Revenue in a plausible range", True, "skipped: no benchmark year in the data", skipped=True)
