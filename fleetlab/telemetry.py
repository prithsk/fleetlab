"""Telemetry half: simulated gateways, injected faults, dedup ingest, rollups.

Every fault is injected on purpose and counted, so the checks can demand
exact numbers back from the database: the ground truth is known."""
from __future__ import annotations

import os
import tempfile
import time
from dataclasses import dataclass

import duckdb
import numpy as np
import pandas as pd

COLS = ["device_id", "seq", "ts", "received_at", "soc_pct", "power_kw", "cell_temp_c"]


@dataclass
class FleetConfig:
    gateways: int = 2000
    minutes: int = 30
    interval_s: int = 2
    outage_frac: float = 0.03      # gateways that go offline, buffer, then upload late
    wipe_frac: float = 0.005       # gateways that reboot and lose their buffer
    dup_frac: float = 0.01         # readings resent after a missed ack
    bad_frac: float = 0.0005       # readings with impossible values
    drift_frac: float = 0.02       # gateways with a bad clock
    batch_rows: int = 20_000       # rows per queue pull
    seed: int = 7


def simulate(cfg: FleetConfig):
    """Returns (delivered, truth). delivered = rows in arrival order, duplicates
    included. truth = dict of what we injected, for the checks."""
    rng = np.random.default_rng(cfg.seed)
    n, per = cfg.gateways, cfg.minutes * 60 // cfg.interval_s
    dur = per * cfg.interval_s

    dev = np.repeat(np.arange(n), per)
    seq = np.tile(np.arange(per), n)
    nominal = seq * cfg.interval_s                       # where the reading belongs

    drift = np.zeros(n)
    drifted = rng.choice(n, int(n * cfg.drift_frac), replace=False)
    drift[drifted] = rng.choice([-1, 1], len(drifted)) * rng.uniform(5, 30, len(drifted))
    ts = nominal + drift[dev]

    # fleet-wide command: discharge 12 kW from minute 10 to minute 20
    cmd = np.where((nominal >= dur / 3) & (nominal < 2 * dur / 3), 12.0, 0.0)
    power = cmd + rng.normal(0, 0.3, len(dev))
    soc0 = rng.uniform(40, 90, n)
    used = np.cumsum((power * cfg.interval_s / 3600).reshape(n, per), axis=1).ravel()
    soc = soc0[dev] - used / 39.2 * 100
    temp = 25 + rng.normal(0, 1.5, len(dev))

    received = ts + rng.uniform(0.05, 1.5, len(dev))

    # outages: readings sit in the gateway's SQLite buffer, then upload in a burst
    out_devs = rng.choice(n, int(n * cfg.outage_frac), replace=False)
    wipe_devs = rng.choice(out_devs, max(1, int(n * cfg.wipe_frac)), replace=False)
    w_start = rng.uniform(0, dur - 60, n)
    w_len = rng.uniform(30, 600, n)
    in_out = np.isin(dev, out_devs) & (nominal >= w_start[dev]) & (nominal < w_start[dev] + w_len[dev])
    burst = w_start[dev] + w_len[dev] + rng.uniform(0.5, 5, len(dev))
    received = np.where(in_out, np.maximum(received, burst), received)
    lost = in_out & np.isin(dev, wipe_devs)              # buffer wiped by a reboot
    late = in_out & ~lost

    # bad readings: impossible values at the source
    bad = rng.random(len(dev)) < cfg.bad_frac
    kind = rng.integers(0, 3, len(dev))
    soc = np.where(bad & (kind == 0), 140.0, soc)
    temp = np.where(bad & (kind == 1), -273.0, temp)
    power = np.where(bad & (kind == 2), 999.0, power)

    df = pd.DataFrame({"device_id": dev, "seq": seq, "ts": ts, "received_at": received,
                       "soc_pct": soc, "power_kw": power, "cell_temp_c": temp})
    df["late"] = late
    df["bad"] = bad
    delivered = df[~lost].copy()

    dup_idx = rng.random(len(delivered)) < cfg.dup_frac
    dups = delivered[dup_idx].copy()
    dups["received_at"] += rng.uniform(1, 30, len(dups))
    stream = pd.concat([delivered, dups]).sort_values("received_at", kind="stable").reset_index(drop=True)

    truth = {
        "generated": len(df),
        "delivered_unique": len(delivered),
        "lost": int(lost.sum()),
        "late": int((late & ~bad).sum()),
        "bad_unique": int(delivered["bad"].sum()),
        "good_unique": int((~delivered["bad"]).sum()),
        "dup_copies": int(dup_idx.sum()),
        "drifted": set(int(d) for d in drifted),
        "wiped_devices": set(int(d) for d in wipe_devs),
        "outage_devices": set(int(d) for d in out_devs),
        "window_end": float(dur),
        "per_device": per,
        "energy_kwh": float((delivered.loc[~delivered["bad"], "power_kw"] * cfg.interval_s / 3600).sum()),
    }
    return stream, truth


SCHEMA = """
CREATE TABLE telemetry (
  device_id   INTEGER NOT NULL,
  seq         INTEGER NOT NULL,     -- per-device counter, the dedup key
  ts          DOUBLE  NOT NULL,     -- device clock
  received_at DOUBLE  NOT NULL,     -- server clock
  soc_pct     REAL,
  power_kw    REAL,                 -- + discharge, - charge
  cell_temp_c REAL,
  PRIMARY KEY (device_id, seq)
);
CREATE TABLE quarantine AS SELECT *, ''::VARCHAR AS reason FROM telemetry WHERE false;
"""


def _validate(b: pd.DataFrame, max_kw: float = 25.0):
    ok = b["soc_pct"].between(0, 100) & b["cell_temp_c"].between(-40, 90) & (b["power_kw"].abs() <= max_kw)
    reason = np.select(
        [~b["soc_pct"].between(0, 100), ~b["cell_temp_c"].between(-40, 90)],
        ["soc out of range", "temp out of range"], "power over rating")
    return ok, reason


def ingest(stream: pd.DataFrame, cfg: FleetConfig, db_path: str | None = None):
    """Consumes the stream in queue-sized batches. Returns (con, stats)."""
    if db_path is None:
        db_path = os.path.join(tempfile.mkdtemp(), "fleet.duckdb")
    con = duckdb.connect(db_path)
    con.execute(SCHEMA)
    offered = within_batch_dups = 0
    snapshot = None
    t0 = time.perf_counter()
    for start in range(0, len(stream), cfg.batch_rows):
        b = stream.iloc[start:start + cfg.batch_rows][COLS]
        offered += len(b)
        before = len(b)
        b = b.drop_duplicates(["device_id", "seq"])
        within_batch_dups += before - len(b)
        ok, reason = _validate(b)
        good = b[ok]
        badrows = b[~ok].assign(reason=reason[~ok.to_numpy()])
        con.register("good_batch", good)
        con.execute("INSERT INTO telemetry SELECT * FROM good_batch ON CONFLICT DO NOTHING")
        con.unregister("good_batch")
        if len(badrows):
            con.register("bad_batch", badrows)
            con.execute("INSERT INTO quarantine SELECT b.* FROM bad_batch b "
                        "ANTI JOIN quarantine q USING (device_id, seq)")
            con.unregister("bad_batch")
        # completeness as dashboards saw it right when the window closed
        if snapshot is None and b["received_at"].max() >= stream_window_end(cfg):
            snapshot = completeness(con, cfg)
    elapsed = time.perf_counter() - t0
    stored = con.execute("SELECT count(*) FROM telemetry").fetchall()[0][0]
    quarantined = con.execute("SELECT count(*) FROM quarantine").fetchall()[0][0]
    con.execute("CHECKPOINT")
    stats = {
        "offered": offered,
        "stored": stored,
        "quarantined": quarantined,
        "dups_dropped": offered - stored - quarantined,
        "within_batch_dups": within_batch_dups,
        "ingest_s": elapsed,
        "rows_per_s": offered / elapsed,
        "db_bytes": os.path.getsize(db_path),
        "completeness_at_close": snapshot if snapshot is not None else completeness(con, cfg),
        "completeness_final": completeness(con, cfg),
        "db_path": db_path,
    }
    return con, stats


def stream_window_end(cfg: FleetConfig) -> float:
    return cfg.minutes * 60


def completeness(con, cfg: FleetConfig) -> float:
    """Share of expected readings stored, fleet-wide."""
    per = cfg.minutes * 60 // cfg.interval_s
    got = con.execute("SELECT count(*) FROM telemetry").fetchall()[0][0]
    return got / (cfg.gateways * per)


ROLLUP = """
CREATE OR REPLACE TABLE telemetry_1m AS
SELECT device_id,
       (seq * {iv}) // 60 AS minute,          -- slot from seq, so clock drift cannot move it
       count(*)                       AS samples,
       avg(power_kw)                  AS avg_kw,
       sum(power_kw * {iv} / 3600.0)  AS energy_kwh,
       min(soc_pct)                   AS min_soc,
       max(cell_temp_c)               AS max_temp
FROM telemetry
GROUP BY ALL;
"""


def rollup(con, cfg: FleetConfig):
    con.execute(ROLLUP.format(iv=cfg.interval_s))


def per_minute_completeness(con, cfg: FleetConfig) -> pd.DataFrame:
    exp = 60 // cfg.interval_s * cfg.gateways
    return con.execute(f"""
        SELECT minute, sum(samples) / {exp}::DOUBLE AS complete
        FROM telemetry_1m GROUP BY minute ORDER BY minute""").df()


def drifted_devices(con, cfg: FleetConfig, tol_s: float = 2.0) -> set:
    rows = con.execute(f"""
        SELECT device_id FROM telemetry
        GROUP BY device_id
        HAVING abs(median(ts - seq * {cfg.interval_s})) > {tol_s}""").fetchall()
    return {int(r[0]) for r in rows}


def devices_missing_data(con, cfg: FleetConfig) -> set:
    """Devices with slots that are neither stored nor quarantined: data lost at the source."""
    per = cfg.minutes * 60 // cfg.interval_s
    rows = con.execute(f"""
        WITH seen AS (
          SELECT device_id, seq FROM telemetry
          UNION SELECT device_id, seq FROM quarantine)
        SELECT d.device_id FROM range({cfg.gateways}) d(device_id)
        LEFT JOIN (SELECT device_id, count(*) n FROM seen GROUP BY device_id) s USING (device_id)
        WHERE coalesce(s.n, 0) < {per}""").fetchall()
    return {int(r[0]) for r in rows}


def late_rows_stored(con, stream: pd.DataFrame) -> int:
    keys = stream.loc[stream["late"] & ~stream["bad"], ["device_id", "seq"]].drop_duplicates()
    con.register("late_keys", keys)
    n = con.execute("SELECT count(*) FROM late_keys JOIN telemetry USING (device_id, seq)").fetchall()[0][0]
    con.unregister("late_keys")
    return n


def live_vs_final(stream: pd.DataFrame, cfg: FleetConfig, grace_s: float = 10.0) -> pd.DataFrame:
    """Per-minute completeness as a live dashboard saw it (grace_s after the
    minute closed) versus after every late upload landed."""
    first = stream[~stream["bad"]].drop_duplicates(["device_id", "seq"])
    minute = (first["seq"] * cfg.interval_s) // 60
    live = first["received_at"] <= (minute + 1) * 60 + grace_s
    exp = 60 // cfg.interval_s * cfg.gateways
    out = pd.DataFrame({"minute": minute, "live": live})
    g = out.groupby("minute")
    return pd.DataFrame({"live": g["live"].sum() / exp, "final": g.size() / exp}).reset_index()
