"""Interactive dashboard: one self-contained HTML file with the data inlined.
No CDN, no server, so it works on GitHub Pages or straight from disk."""
from __future__ import annotations

import json
import os

import numpy as np
import pandas as pd

from .report import COLOR, versus_fixed

ORDER = ["Forecast LP", "Fixed schedule", "Price threshold", "Perfect foresight"]


def _r(a, n):
    return [round(float(x), n) for x in a]


def build_data(ctx: dict, prices: pd.Series) -> dict:
    R, bound, spec = ctx["results"], ctx["bound"], ctx["spec"]
    lp = R["Forecast LP"]
    idx = lp.index
    px = prices.loc[idx].to_numpy()
    days = np.asarray(idx.date)
    starts = np.flatnonzero(np.r_[True, days[1:] != days[:-1]])
    day_list = [str(days[s]) for s in starts]
    minutes = (idx.hour * 60 + idx.minute).to_numpy()

    series, day_net = {}, {}
    for name in ORDER:
        r = R[name]
        series[name] = _r(r.soc / spec.capacity_kwh * 100, 1)
        net = r.revenue - r.grid_kwh.clip(min=0) / 1000 * spec.wear_usd_mwh
        day_net[name] = _r(np.add.reduceat(net, starts), 2)

    day_max = np.maximum.reduceat(px, starts)
    top = [int(i) for i in np.argsort(-day_max)[:8]]

    monthly = {}
    for name in ORDER:
        r = R[name]
        net = r.revenue - r.grid_kwh.clip(min=0) / 1000 * spec.wear_usd_mwh
        m = pd.Series(net, index=idx.tz_localize(None)).resample("MS").sum() / spec.power_kw
        monthly[name] = _r(m.to_numpy(), 3)
        months = [d.strftime("%b %Y") for d in m.index]

    st, truth = ctx["tstats"], ctx["truth"]
    lv = ctx["live_final"]
    all_checks = ctx["checks_dispatch"] + ctx["checks_telemetry"]
    return {
        "meta": {
            "synthetic": ctx["synthetic"], "location": ctx["location"],
            "period": f"{idx[0]:%b %d, %Y} to {idx[-1]:%b %d, %Y}",
            "capacity": spec.capacity_kwh, "power": spec.power_kw, "eta": spec.eta_rt,
            "wear": spec.wear_usd_mwh, "gateways": ctx["cfg"].gateways,
            "interval_s": ctx["cfg"].interval_s,
            "n_pass": sum(c["passed"] and not c["skipped"] for c in all_checks),
            "n_run": sum(not c["skipped"] for c in all_checks),
        },
        "headline": {
            "pct": lp.total / bound * 100,
            "vs_big": versus_fixed(lp.total, R["Fixed schedule"].total)[0],
            "vs_label": versus_fixed(lp.total, R["Fixed schedule"].total)[1],
            "stored": st["stored"], "offered": st["offered"],
        },
        "colors": COLOR,
        "order": ORDER,
        "strategies": [{"name": n, "net": R[n].total, "perkw": R[n].per_kw_year,
                        "share": R[n].total / bound * 100, "cycles": R[n].cycles} for n in ORDER],
        "price": _r(px, 2),
        "minutes": [int(m) for m in minutes],
        "soc": series,
        "days": day_list,
        "day_start": [int(s) for s in starts],
        "day_net": day_net,
        "day_max": _r(day_max, 2),
        "top_days": top,
        "months": months,
        "monthly": monthly,
        "rtcb_month": "Dec 2025",
        "reserve": [[f, a, b] for f, a, b in ctx["reserve_sweep"]],
        "rtcb": ctx.get("rtcb"),
        "pipeline": [
            ["Readings generated", truth["generated"]],
            [f"Lost when {len(truth['wiped_devices'])} gateways rebooted with a full buffer", truth["lost"]],
            ["Rows offered to ingest, retries included", st["offered"]],
            ["Duplicates dropped by the (device_id, seq) key", st["dups_dropped"]],
            ["Bad readings sent to quarantine", st["quarantined"]],
            ["Late uploads from gateway buffers, all stored", truth["late"]],
            ["Rows stored", st["stored"]],
        ],
        "ingest": {"rows_per_s": st["rows_per_s"], "bytes_per_row": st["db_bytes"] / st["stored"]},
        "completeness": {"minute": [int(m) for m in lv["minute"]],
                         "live": _r(lv["live"] * 100, 3), "final": _r(lv["final"] * 100, 3)},
        "checks": all_checks,
    }


def write(ctx: dict, prices: pd.Series, path: str, repo_url: str = "https://github.com/prithsk/fleetlab"):
    data = build_data(ctx, prices)
    here = os.path.dirname(__file__)
    with open(os.path.join(here, "dashboard_template.html"), encoding="utf-8") as f:
        tpl = f.read()
    blob = json.dumps(data, separators=(",", ":")).replace("</", "<\\/")
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(tpl.replace("__FLEETLAB_DATA__", blob).replace("__FLEETLAB_REPO__", repo_url))
