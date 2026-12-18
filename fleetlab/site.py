"""Landing page: docs/index.html, filled with numbers from the same run as the dashboard."""
from __future__ import annotations

import html
import json
import os

import numpy as np

from .report import money, versus_fixed


def _spike_tag(ctx, prices):
    """The signature detail: what the forecast LP was doing at the day's top price."""
    lp = ctx["results"]["Forecast LP"]
    px = prices.loc[lp.index].to_numpy()
    days = np.asarray(lp.index.date)
    day = max(set(days), key=lambda d: px[days == d].max())
    i = int(np.flatnonzero(days == day)[np.argmax(px[days == day])])
    kw = lp.grid_kwh[i] / lp.spec.dt_h
    soc = lp.soc[i] / lp.spec.capacity_kwh * 100
    t = lp.index[i]
    state = (f"Discharging {kw:.0f} kW" if kw > 0.5 else
             f"Charging {-kw:.0f} kW" if kw < -0.5 else "Holding")
    clock = t.strftime("%I:%M %p").lstrip("0")
    return {
        "text": f"{state} · ${px[i]:,.0f}/MWh · {clock} · {soc:.0f}% left",
        "date": t.strftime("%b %d, %Y").replace(" 0", " "),
    }


def write(ctx: dict, prices, path: str, repo_url: str):
    R, bound = ctx["results"], ctx["bound"]
    st, truth = ctx["tstats"], ctx["truth"]
    all_checks = ctx["checks_dispatch"] + ctx["checks_telemetry"]
    n_pass = sum(c["passed"] and not c["skipped"] for c in all_checks)
    n_run = sum(not c["skipped"] for c in all_checks)
    lp, fixed = R["Forecast LP"], R["Fixed schedule"]
    tag = _spike_tag(ctx, prices)
    fill = {
        "PCT": f"{lp.total / bound * 100:.0f}",
        "VS_BIG": html.escape(versus_fixed(lp.total, fixed.total)[0]),
        "VS_LABEL": html.escape(versus_fixed(lp.total, fixed.total)[1].replace("the fixed 10pm to 4am, 7pm to 9pm schedule", "the fixed nightly schedule")),
        "NET_LP": money(lp.total),
        "NET_FIXED": money(fixed.total),
        "NET_THR": money(R["Price threshold"].total),
        "STORED": f"{st['stored']:,}",
        "OFFERED": f"{st['offered']:,}",
        "DUPS": f"{st['dups_dropped']:,}",
        "LATE": f"{truth['late']:,}",
        "QUAR": f"{st['quarantined']:,}",
        "RPS": f"{st['rows_per_s']:,.0f}",
        "NPASS": str(n_pass),
        "NRUN": str(n_run),
        "TAG": html.escape(tag["text"]),
        "TAGDATE": html.escape(tag["date"]),
        "CAP": f"{ctx['spec'].capacity_kwh:g}",
        "KW": f"{ctx['spec'].power_kw:g}",
        "GATEWAYS": f"{ctx['cfg'].gateways:,}",
        "READINGS": f"{truth['generated'] / 1e6:.1f}",
        "PERIOD": f"{lp.index[0]:%b %Y} to {lp.index[-1]:%b %Y}",
        "LOCATION": "synthetic test prices" if ctx["synthetic"] else html.escape(ctx["location"]) + " real-time prices",
        "REPO": html.escape(repo_url),
        "SYNTH": "true" if ctx["synthetic"] else "false",
        "CHECKS_JSON": json.dumps([{"name": c["name"], "passed": c["passed"], "skipped": c["skipped"],
                                    "detail": c["detail"]} for c in all_checks]).replace("</", "<\\/"),
    }
    here = os.path.dirname(__file__)
    with open(os.path.join(here, "site_template.html"), encoding="utf-8") as f:
        page = f.read()
    for k, v in fill.items():
        page = page.replace("{{" + k + "}}", v)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(page)
