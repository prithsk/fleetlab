"""Price loading. Real data comes from fetch_prices.py on a machine that can
reach ercot.com; synthetic data exists only so the code runs anywhere."""
from __future__ import annotations

import numpy as np
import pandas as pd

TZ = "America/Chicago"


def load_prices(path: str, location: str | None = None) -> pd.Series:
    """Reads either the gridstatus CSV (Interval Start, Location, SPP) or a
    plain two-column CSV (interval_start, price). Returns $/MWh indexed by
    tz-aware local interval start."""
    df = pd.read_csv(path)
    if "SPP" in df.columns:
        if location is not None and "Location" in df.columns:
            df = df[df["Location"] == location]
        ts, px = df["Interval Start"], df["SPP"]
    else:
        ts, px = df.iloc[:, 0], df.iloc[:, 1]
    idx = pd.to_datetime(ts, utc=True).dt.tz_convert(TZ)
    s = pd.Series(px.to_numpy(dtype=float), index=pd.DatetimeIndex(idx), name="price")
    s = s[~s.index.duplicated()].sort_index()
    return s


def synthetic_prices(start="2025-06-01", end="2026-12-01", seed=11) -> pd.Series:
    """ERCOT-shaped fake prices: cheap nights, a midday solar dip, an evening
    peak, and rare summer-evening spikes. For testing only."""
    rng = np.random.default_rng(seed)
    idx = pd.date_range(start, end, freq="15min", tz=TZ, inclusive="left")
    hour = idx.hour + idx.minute / 60
    month = idx.month
    base = (24
            - 12 * np.exp(-((hour - 13) ** 2) / 8)           # solar dip
            + 45 * np.exp(-((hour - 19.5) ** 2) / 2.5)       # evening peak
            + 8 * np.exp(-((hour - 7.5) ** 2) / 2))          # morning ramp
    summer = np.isin(month, [6, 7, 8, 9])
    base = base * np.where(summer, 1.5, 1.0)
    px = base * rng.lognormal(0, 0.25, len(idx))
    spring = np.isin(month, [3, 4, 5]) & (hour > 10) & (hour < 15)
    px = np.where(spring & (rng.random(len(idx)) < 0.15), -rng.uniform(1, 15, len(idx)), px)
    evening = summer & (hour >= 17) & (hour < 21)
    spike_start = evening & (rng.random(len(idx)) < 0.004)
    spikes = np.zeros(len(idx))
    for i in np.flatnonzero(spike_start):
        spikes[i:i + rng.integers(1, 5)] = rng.uniform(400, 3000)
    px = np.where(spikes > 0, np.maximum(px, spikes), px)
    return pd.Series(px, index=idx, name="price")
