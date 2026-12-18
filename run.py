"""Run everything and write one HTML report.

    python run.py                                    # synthetic prices, for testing only
    python run.py --prices data/ercot_rtm.csv --location LZ_HOUSTON
"""
from __future__ import annotations

import argparse
import time

import numpy as np
import pandas as pd

from fleetlab import checks, dashboard, dispatch, report, site, telemetry as tm
from fleetlab.report import money
from fleetlab.battery import BatterySpec
from fleetlab.prices import load_prices, synthetic_prices


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--prices", help="CSV from fetch_prices.py; leave out for synthetic prices")
    ap.add_argument("--location", default="LZ_HOUSTON")
    ap.add_argument("--gateways", type=int, default=2000)
    ap.add_argument("--minutes", type=int, default=30)
    ap.add_argument("--eta", type=float, default=0.85, help="round-trip efficiency")
    ap.add_argument("--wear", type=float, default=20.0, help="$/MWh cell wear")
    ap.add_argument("--out", default="report.html")
    ap.add_argument("--dashboard", default="docs/dashboard.html", help="interactive page; docs/ serves on GitHub Pages")
    ap.add_argument("--site", default="docs/index.html", help="landing page")
    ap.add_argument("--repo", default="https://github.com/prithsk/fleetlab")
    ap.add_argument("--dump", help=argparse.SUPPRESS)
    a = ap.parse_args()
    t0 = time.time()

    synthetic = a.prices is None
    prices = synthetic_prices() if synthetic else load_prices(a.prices, a.location)
    spec = BatterySpec(eta_rt=a.eta, wear_usd_mwh=a.wear)
    print(f"prices: {len(prices):,} intervals, {prices.index[0]:%Y-%m-%d} to {prices.index[-1]:%Y-%m-%d}"
          + (" (SYNTHETIC)" if synthetic else ""))

    # dispatch
    strategies = dispatch.all_strategies(prices.index)
    results = {}
    for s in strategies:
        results[s.name] = dispatch.run(s, prices, spec)
        print(f"  {s.name:18s} net {money(results[s.name].total, 2)}")
    bound = strategies[-1].bound

    sweep = []
    for frac in (0.0, 0.2, 0.4):
        sp = spec.with_reserve(frac)
        lp = dispatch.run(dispatch.ForecastLP(), prices, sp)
        pf = dispatch.PerfectForesight()
        dispatch.run(pf, prices, sp)
        sweep.append((frac, lp.per_kw_year, pf.bound / lp.spec.power_kw /
                      (len(lp.grid_kwh) * sp.dt_h / 24 / 365)))

    rtcb = None
    cut = pd.Timestamp("2025-12-05", tz=prices.index.tz)
    lp_r = results["Forecast LP"]
    if lp_r.index[0] < cut - pd.DateOffset(days=30) and lp_r.index[-1] > cut + pd.DateOffset(days=30):
        rtcb = {}
        for label, sl in (("Before Dec 5, 2025", slice(None, cut)), ("After Dec 5, 2025", slice(cut, None))):
            part = prices[sl]
            r1 = dispatch.run(dispatch.ForecastLP(), part, spec)
            pf = dispatch.PerfectForesight()
            r2 = dispatch.run(pf, part, spec)
            rtcb[label] = {"lp": r1.per_kw_year, "ceiling": r2.per_kw_year}

    spike_day = max(set(lp_r.index.date), key=lambda d: prices[prices.index.date == d].max())

    c_dispatch = [
        checks.ceiling_check(list(results.values()), bound),
        checks.lp_dp_check(prices.iloc[len(prices) - len(lp_r.grid_kwh):], spec),
        checks.energy_balance_check(list(results.values())),
        checks.lookahead_check(prices, spec, dispatch.all_strategies),
        checks.benchmark_check(lp_r, synthetic),
    ]

    # telemetry
    cfg = tm.FleetConfig(gateways=a.gateways, minutes=a.minutes)
    stream, truth = tm.simulate(cfg)
    con, tstats = tm.ingest(stream, cfg)
    tm.rollup(con, cfg)
    c_tel = checks.telemetry_checks(con, stream, truth, tstats, cfg)
    lv = tm.live_vs_final(stream, cfg)

    ctx = dict(results=results, bound=bound, spec=spec, synthetic=synthetic, location=a.location,
               reserve_sweep=sweep, rtcb=rtcb, cfg=cfg, tstats=tstats, truth=truth,
               checks_dispatch=c_dispatch, checks_telemetry=c_tel,
               svg_spike=report.spike_day_chart(prices, results, spike_day),
               svg_monthly=report.monthly_chart(results),
               svg_complete=report.completeness_chart(lv), live_final=lv)
    with open(a.out, "w", encoding="utf-8") as f:
        f.write(report.build(ctx))
    dashboard.write(ctx, prices, a.dashboard, a.repo)
    site.write(ctx, prices, a.site, a.repo)
    if a.dump:
        import pickle
        ctx.pop("svg_spike"); ctx.pop("svg_monthly"); ctx.pop("svg_complete")
        with open(a.dump, "wb") as f:
            pickle.dump({"ctx": ctx, "prices": prices}, f)

    for c in c_dispatch + c_tel:
        mark = "SKIP" if c["skipped"] else ("PASS" if c["passed"] else "FAIL")
        print(f"  [{mark}] {c['name']}: {c['detail']}")
    print(f"wrote {a.out}, {a.dashboard}, {a.site} in {time.time() - t0:.0f} s")
    if any(not c["passed"] for c in c_dispatch + c_tel):
        raise SystemExit("a check failed; do not show this report")


if __name__ == "__main__":
    main()
