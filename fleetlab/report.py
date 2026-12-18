"""One self-contained HTML page: headline, dispatch, telemetry, checks.
Charts are static SVG from matplotlib, so the page works offline."""
from __future__ import annotations

import html
import io

import matplotlib

matplotlib.use("Agg")
import matplotlib.dates as mdates  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
import matplotlib.ticker  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

INK, INK2, GRID = "#191919", "#666666", "#e6e6e6"
COLOR = {  # categorical slots 1-3 in fixed order; the ceiling is a reference, not a series
    "Forecast LP": "#257de0",
    "Fixed schedule": "#f47230",
    "Price threshold": "#00b894",
    "Perfect foresight": "#8a8a8a",
}
GOOD, CRIT, SKIP = "#0aac23", "#dc3c3d", "#8a8a8a"

plt.rcParams.update({
    "font.family": "DejaVu Sans", "font.size": 10, "axes.edgecolor": GRID,
    "axes.labelcolor": INK2, "xtick.color": INK2, "ytick.color": INK2,
    "axes.spines.top": False, "axes.spines.right": False, "axes.grid": True,
    "grid.color": GRID, "grid.linewidth": 0.8, "axes.axisbelow": True,
    "svg.fonttype": "none",
})


def money(v: float, d: int = 0) -> str:
    """-$70.57, not $-70.57."""
    return ("-$" if v < 0 else "$") + f"{abs(v):,.{d}f}"


def versus_fixed(lp_total: float, fixed_total: float):
    """Headline comparison that stays honest when the fixed schedule loses money."""
    if fixed_total > 0:
        return f"{lp_total / fixed_total:.1f}x", "the fixed 10pm to 4am, 7pm to 9pm schedule"
    gap = lp_total - fixed_total
    return ("+" + money(gap) if gap >= 0 else money(gap),
            f"over the fixed 10pm to 4am, 7pm to 9pm schedule, which netted {money(fixed_total)} after wear")


def _svg(fig) -> str:
    buf = io.StringIO()
    fig.savefig(buf, format="svg", bbox_inches="tight")
    plt.close(fig)
    s = buf.getvalue()
    return s[s.index("<svg"):]


def _style(name):
    if name == "Perfect foresight":
        return dict(color=COLOR[name], lw=1.5, ls=(0, (4, 3)))
    return dict(color=COLOR[name], lw=2)


def _end_labels(ax, items):
    """Direct labels at line ends, nudged apart so they never overlap."""
    ys = sorted(items, key=lambda t: t[1])
    lo, hi = ax.get_ylim()
    gap = (hi - lo) * 0.06
    placed = []
    for name, y in ys:
        if placed and y - placed[-1] < gap:
            y = placed[-1] + gap
        placed.append(y)
        ax.annotate(name, xy=(1.01, y), xycoords=("axes fraction", "data"),
                    color=INK, fontsize=9, va="center")


def spike_day_chart(prices: pd.Series, results: dict, day) -> str:
    fig, (a1, a2) = plt.subplots(2, 1, figsize=(8.6, 5.2), sharex=True,
                                 gridspec_kw={"height_ratios": [1, 1.2], "hspace": 0.12})
    p = prices[prices.index.date == day]
    a1.step(p.index, p.to_numpy(), where="post", color=INK, lw=1.5)
    a1.set_ylabel("Price ($/MWh)")
    a1.set_title(f"Price spike day, {day:%b %d, %Y}: who held energy for the evening",
                 loc="left", fontsize=11, color=INK, pad=10)
    ends = []
    for name in ["Fixed schedule", "Forecast LP", "Perfect foresight"]:
        r = results[name]
        mask = r.index.date == day
        socp = r.soc[mask] / r.spec.capacity_kwh * 100
        a2.plot(r.index[mask], socp, **_style(name), drawstyle="steps-post")
        ends.append((name, socp[-1]))
    a2.set_ylabel("State of charge (%)")
    a2.set_ylim(-3, 103)
    _end_labels(a2, ends)
    tz = p.index.tz
    a2.xaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(
        lambda x, pos: mdates.num2date(x, tz).strftime("%I %p").lstrip("0")))   # %-I is not portable to Windows
    return _svg(fig)


def monthly_chart(results: dict, rtcb="2025-12-05") -> str:
    fig, ax = plt.subplots(figsize=(8.6, 3.6))
    ends = []
    for name, r in results.items():
        net = r.revenue - r.grid_kwh.clip(min=0) / 1000 * r.spec.wear_usd_mwh
        m = pd.Series(net, index=r.index.tz_localize(None)).resample("MS").sum() / r.spec.power_kw  # local months
        ax.plot(m.index, m.to_numpy(), marker="o", ms=4, **_style(name))
        ends.append((name, m.iloc[-1]))
    lo, hi = ax.get_xlim()
    x = mdates.date2num(pd.Timestamp(rtcb))
    if lo < x < hi:
        ax.axvline(x, color=INK2, lw=1, ls=":")
        ax.annotate("RTC+B goes live", xy=(x, 1), xycoords=("data", "axes fraction"),
                    xytext=(4, -12), textcoords="offset points", color=INK2, fontsize=9)
    ax.axhline(0, color=INK2, lw=0.8)
    ax.set_ylabel("Net revenue ($/kW per month)")
    ax.set_title("Monthly net revenue per kW of inverter", loc="left", fontsize=11, color=INK, pad=10)
    _end_labels(ax, ends)
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%b %y"))
    return _svg(fig)


def completeness_chart(lv: pd.DataFrame) -> str:
    fig, ax = plt.subplots(figsize=(8.6, 3.2))
    ax.plot(lv["minute"], lv["live"] * 100, color=COLOR["Fixed schedule"], lw=2)
    ax.plot(lv["minute"], lv["final"] * 100, color=COLOR["Forecast LP"], lw=2)
    _end_labels(ax, [("Live, 10 s after each minute", lv["live"].iloc[-1] * 100),
                     ("After late uploads land", lv["final"].iloc[-1] * 100)])
    low = min(98.0, float(lv["live"].min() * 100) - 0.5)
    ax.set_ylim(low, 100.2)
    ax.set_xlabel("Minute of the test window")
    ax.set_ylabel("Readings received (%)")
    ax.set_title("Late uploads from gateway buffers fill the gaps a live dashboard sees",
                 loc="left", fontsize=11, color=INK, pad=10)
    return _svg(fig)


def _table(head, rows, num_cols=()):
    th = "".join(f"<th class='{'num' if i in num_cols else ''}'>{html.escape(h)}</th>" for i, h in enumerate(head))
    body = ""
    for r in rows:
        body += "<tr>" + "".join(
            f"<td class='{'num' if i in num_cols else ''}'>{c}</td>" for i, c in enumerate(r)) + "</tr>"
    return f"<table><thead><tr>{th}</tr></thead><tbody>{body}</tbody></table>"


def _check_rows(checks):
    out = []
    for c in checks:
        if c["skipped"]:
            icon, col, word = "&#9711;", SKIP, "Skipped"
        elif c["passed"]:
            icon, col, word = "&#10003;", GOOD, "Pass"
        else:
            icon, col, word = "&#10007;", CRIT, "Fail"
        out.append(f"<li><span class='badge' style='color:{col}'>{icon} {word}</span>"
                   f"<b>{html.escape(c['name'])}</b><span class='detail'>{html.escape(c['detail'])}</span></li>")
    return "<ul class='checks'>" + "".join(out) + "</ul>"


def build(ctx: dict) -> str:
    R, bound, spec = ctx["results"], ctx["bound"], ctx["spec"]
    lp, fixed = R["Forecast LP"], R["Fixed schedule"]
    pct = lp.total / bound * 100
    vs_big, vs_label = versus_fixed(lp.total, fixed.total)
    st, truth = ctx["tstats"], ctx["truth"]
    all_checks = ctx["checks_dispatch"] + ctx["checks_telemetry"]
    n_pass = sum(c["passed"] and not c["skipped"] for c in all_checks)
    n_run = sum(not c["skipped"] for c in all_checks)

    rows = []
    for name in ["Fixed schedule", "Price threshold", "Forecast LP", "Perfect foresight"]:
        r = R[name]
        rows.append([f"<span class='sw' style='background:{COLOR[name]}'></span>{name}",
                     money(r.total), money(r.per_kw_year, 1), f"{r.total / bound * 100:.0f}%",
                     f"{r.cycles:,.0f}"])
    strat_table = _table(["Strategy", "Net revenue", "$/kW-year", "Share of ceiling", "Full cycles"],
                         rows, num_cols=(1, 2, 3, 4))

    res_rows = [[f"{int(f * 100)}%", money(a, 1), money(b, 1), f"{a / b * 100:.0f}%"]
                for f, a, b in ctx["reserve_sweep"]]
    reserve_table = _table(["Held for backup", "Forecast LP $/kW-yr", "Ceiling $/kW-yr", "Share of ceiling"],
                           res_rows, num_cols=(1, 2, 3))

    rtcb = ""
    if ctx.get("rtcb"):
        rtcb_rows = [[k, money(v['lp'], 1), money(v['ceiling'], 1), f"{v['lp'] / v['ceiling'] * 100:.0f}%"]
                     for k, v in ctx["rtcb"].items()]
        rtcb = ("<h3>Before and after RTC+B</h3>"
                + _table(["Period", "Forecast LP $/kW-yr", "Ceiling $/kW-yr", "Share of ceiling"],
                         rtcb_rows, num_cols=(1, 2, 3)))

    fleet_rows = [
        ["Readings generated", f"{truth['generated']:,}"],
        ["Lost when 10 gateways rebooted with a full buffer", f"{truth['lost']:,}"],
        ["Rows offered to ingest, retries included", f"{st['offered']:,}"],
        ["Duplicates dropped by the (device_id, seq) key", f"{st['dups_dropped']:,}"],
        ["Bad readings sent to quarantine", f"{st['quarantined']:,}"],
        ["Late uploads from gateway buffers, all stored", f"{truth['late']:,}"],
        ["Rows stored", f"{st['stored']:,}"],
        ["Ingest speed, one process with dedup", f"{st['rows_per_s']:,.0f} rows/s"],
        ["Bytes per stored row in DuckDB", f"{st['db_bytes'] / st['stored']:,.0f}"],
    ]
    fleet_rows[1][0] = f"Lost when {len(truth['wiped_devices'])} gateways rebooted with a full buffer"
    fleet_table = _table(["Pipeline step", "Count"], fleet_rows, num_cols=(1,))

    need = [[f"{n:,}", f"{n // 2:,}", f"{st['rows_per_s'] / (n / 2):,.0f}x"]
            for n in (15_000, 100_000, 1_000_000)]
    scale_table = _table(["Batteries at 2 s", "Rows/s needed", "Headroom on one process"], need,
                         num_cols=(0, 1, 2))

    banner = ""
    if ctx["synthetic"]:
        banner = ("<div class='banner'>These prices are synthetic, built only to test the code. "
                  "Run <code>python fetch_prices.py</code> and rerun before showing any number.</div>")

    period = f"{lp.index[0]:%b %d, %Y} to {lp.index[-1]:%b %d, %Y}"
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>fleetlab: one home battery fleet, end to end</title>
<style>
  body {{ font-family: -apple-system, "Segoe UI", Roboto, Helvetica, Arial, sans-serif; color: {INK};
         margin: 0; background: #fff; }}
  main {{ max-width: 960px; margin: 0 auto; padding: 32px 24px 64px; }}
  h1 {{ font-size: 28px; margin: 0 0 4px; letter-spacing: -0.01em; }}
  h2 {{ font-size: 20px; margin: 40px 0 8px; border-top: 1px solid {GRID}; padding-top: 24px; }}
  h3 {{ font-size: 15px; margin: 24px 0 8px; }}
  p, li {{ line-height: 1.5; }}
  .sub {{ color: {INK2}; margin: 0 0 20px; }}
  .tiles {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 12px; margin: 16px 0; }}
  .tile {{ border: 1px solid {GRID}; border-radius: 8px; padding: 14px 16px; }}
  .tile .big {{ font-size: 30px; font-weight: 650; letter-spacing: -0.02em; }}
  .tile .lbl {{ color: {INK2}; font-size: 13px; margin-top: 2px; }}
  table {{ border-collapse: collapse; width: 100%; font-size: 14px; margin: 8px 0 16px; }}
  th, td {{ text-align: left; padding: 7px 10px; border-bottom: 1px solid {GRID}; }}
  th {{ color: {INK2}; font-weight: 600; font-size: 12px; }}
  td.num, th.num {{ text-align: right; font-variant-numeric: tabular-nums; }}
  .sw {{ display: inline-block; width: 10px; height: 10px; border-radius: 2px; margin-right: 8px; }}
  .chart svg {{ width: 100%; height: auto; }}
  .banner {{ background: #fff4e5; border: 1px solid #f2a600; border-radius: 8px; padding: 10px 14px;
             margin: 12px 0; font-size: 14px; }}
  .checks {{ list-style: none; padding: 0; }}
  .checks li {{ display: grid; grid-template-columns: 90px 1fr; column-gap: 12px; padding: 8px 0;
                border-bottom: 1px solid {GRID}; font-size: 14px; }}
  .checks .detail {{ grid-column: 2; color: {INK2}; font-size: 13px; }}
  .badge {{ font-weight: 650; grid-row: span 2; }}
  .note {{ color: {INK2}; font-size: 13px; }}
  code {{ background: #f4f4f4; padding: 1px 5px; border-radius: 4px; }}
</style></head>
<body><main>
<h1>fleetlab: one home battery fleet, end to end</h1>
<p class="sub">One {spec.capacity_kwh} kWh, {spec.power_kw:.0f} kW battery traded on
{"synthetic test prices" if ctx["synthetic"] else html.escape(ctx["location"]) + " real-time prices"}, {period}, plus a {ctx['cfg'].gateways:,}-gateway telemetry pipeline with faults injected on purpose.
{n_pass} of {n_run} checks pass.</p>
{banner}
<div class="tiles">
  <div class="tile"><div class="big">{pct:.0f}%</div><div class="lbl">of the perfect-foresight ceiling earned by the forecast LP</div></div>
  <div class="tile"><div class="big">{vs_big}</div><div class="lbl">{html.escape(vs_label)}</div></div>
  <div class="tile"><div class="big">{st['stored']:,}</div><div class="lbl">readings stored exactly once out of {st['offered']:,} offered</div></div>
</div>

<h2>Dispatch: four strategies, one battery model</h2>
<p>Every strategy runs through the same simulator with the same limits. The forecast LP plans each day at midnight
from the last 7 days of prices and never sees a price before it settles. Perfect foresight sees every price, so it is a
ceiling and not a strategy. Revenue is net of ${spec.wear_usd_mwh:.0f}/MWh cell wear; round-trip efficiency is
{spec.eta_rt:.0%}.</p>
{strat_table}
<div class="chart">{ctx['svg_spike']}</div>
<div class="chart">{ctx['svg_monthly']}</div>
{rtcb}
<h3>What home backup costs</h3>
<p>Holding part of the battery for outages shrinks what the fleet can trade. This sweep prices that choice.</p>
{reserve_table}

<h2>Telemetry: faults in, exact counts out</h2>
<p>Each gateway sends a reading every {ctx['cfg'].interval_s} s. I injected outages that buffer and upload late,
reboots that lose the buffer, retries that resend readings, impossible values, and bad clocks. The pipeline dedups on
<code>(device_id, seq)</code> with <code>ON CONFLICT DO NOTHING</code>, quarantines bad rows, and rolls up by minute
using the sequence number, so a bad clock cannot move a reading.</p>
{fleet_table}
<div class="chart">{ctx['svg_complete']}</div>
<h3>What scale would need</h3>
{scale_table}
<p class="note">One local process on a laptop-class machine, with no network in the way. A cloud pipeline adds queue and
network costs, so treat the headroom as an upper bound.</p>

<h2>Checks</h2>
<p>Each check can fail: the test suite breaks the code on purpose and confirms every check turns red.</p>
{_check_rows(ctx['checks_dispatch'] + ctx['checks_telemetry'])}

<h2>Assumptions to question</h2>
<ul>
<li>Round-trip efficiency {spec.eta_rt:.0%} and wear ${spec.wear_usd_mwh:.0f}/MWh are my estimates, not Base's numbers.</li>
<li>One battery as a price taker. A fleet of thousands moves prices when it discharges together, so fleet revenue is
less than this times the fleet size.</li>
<li>Energy arbitrage only. Ancillary services and the home's own load are left out.</li>
<li>The forecast is a 7-day average by time of day. A better forecast is the clearest next step.</li>
</ul>
</main></body></html>"""
