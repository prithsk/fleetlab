"""Dispatch half: four strategies, one simulator, one LP, one DP.

Strategies only ever see prices for intervals that have already settled.
The runner enforces that by handing them a slice that stops before now;
the perfect-foresight ceiling is the one strategy allowed to peek."""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import pandas as pd
import scipy.sparse as sp
from scipy.optimize import linprog

from .battery import Battery, BatterySpec

WARMUP_DAYS = 7


# ---------------------------------------------------------------- LP
def solve_lp(prices: np.ndarray, spec: BatterySpec, soc_start: float, soc_end: float | None = None):
    """Max sum p_t/1000 * (eta*d_t - c_t/eta) - wear/1000 * eta*d_t
    s.t. s_t = s_{t-1} + c_t - d_t, reserve <= s_t <= cap,
         c_t/eta + eta*d_t <= P*dt  (grid-side inverter limit).
    c, d, s in kWh at the cells. Returns (grid_kwh per interval, soc, profit $)."""
    T = len(prices)
    eta, cap, res, Edt = spec.eta, spec.capacity_kwh, spec.reserve_kwh, spec.power_kw * spec.dt_h
    p = np.asarray(prices, dtype=float) / 1000.0
    w = spec.wear_usd_mwh / 1000.0
    cost = np.concatenate([p / eta, -(p - w) * eta, np.zeros(T)])

    # SOC balance: s_t - s_{t-1} - c_t + d_t = 0
    rows = np.arange(T)
    I = sp.identity(T, format="csr")
    shift = sp.csr_matrix((np.ones(T - 1), (rows[1:], rows[:-1])), shape=(T, T))
    A_eq = sp.hstack([-I, I, I - shift], format="csr")
    b_eq = np.zeros(T)
    b_eq[0] = soc_start
    if soc_end is not None:
        last = sp.csr_matrix(([1.0], ([0], [3 * T - 1])), shape=(1, 3 * T))
        A_eq = sp.vstack([A_eq, last], format="csr")
        b_eq = np.append(b_eq, soc_end)
    A_ub = sp.hstack([I / eta, I * eta, sp.csr_matrix((T, T))], format="csr")
    b_ub = np.full(T, Edt)
    bounds = [(0, Edt * eta)] * T + [(0, Edt / eta)] * T + [(res, cap)] * T
    r = linprog(cost, A_ub=A_ub, b_ub=b_ub, A_eq=A_eq, b_eq=b_eq, bounds=bounds, method="highs")
    if not r.success:
        raise RuntimeError(r.message)
    c, d, s = r.x[:T], r.x[T:2 * T], r.x[2 * T:]
    grid = eta * d - c / eta
    return grid, s, -r.fun


# ---------------------------------------------------------------- DP (used only to check the LP)
def solve_dp(prices: np.ndarray, spec: BatterySpec, start_level: int, step_kwh: float = 0.1):
    """SOC on a grid of step_kwh from the reserve up. Start and end on the same level.
    Every DP schedule is also an LP schedule, so DP <= LP must always hold."""
    eta, Edt = spec.eta, spec.power_kw * spec.dt_h
    L = int(math.floor((spec.capacity_kwh - spec.reserve_kwh) / step_kwh + 1e-9)) + 1
    up = int(math.floor(Edt * eta / step_kwh + 1e-9))       # cells gain per interval
    down = int(math.floor(Edt / eta / step_kwh + 1e-9))     # cells lose per interval
    V = np.full(L, -np.inf)
    V[start_level] = 0.0
    w = spec.wear_usd_mwh / 1000.0
    for t in range(len(prices) - 1, -1, -1):
        p = prices[t] / 1000.0
        best = np.full(L, -np.inf)
        for m in range(-down, up + 1):
            cash = -p * m * step_kwh / eta if m > 0 else -(p - w) * m * step_kwh * eta
            lo, hi = max(0, -m), min(L, L - m)               # s and s+m both on the grid
            cand = cash + V[lo + m:hi + m]
            np.maximum(best[lo:hi], cand, out=best[lo:hi])
        V = best
    return V[start_level]


# ---------------------------------------------------------------- strategies
class Strategy:
    name = "base"
    peeks = False

    def reset(self, keys, days):
        self.keys, self.days = keys, days

    def act(self, i: int, known: np.ndarray, soc: float, spec: BatterySpec) -> float:
        raise NotImplementedError


class FixedSchedule(Strategy):
    """Charge 10pm to 4am, discharge 7pm to 9pm, every day."""
    name = "Fixed schedule"

    def __init__(self, hours=None):
        self.hours = hours

    def act(self, i, known, soc, spec):
        h = self.hours[i]
        if h >= 22 or h < 4:
            return -spec.power_kw
        if 19 <= h < 21:
            return spec.power_kw
        return 0.0


class Threshold(Strategy):
    """Charge when the last settled price sat below last week's 25th percentile,
    discharge when it sat above the 75th."""
    name = "Price threshold"

    def act(self, i, known, soc, spec):
        if i == 0 or self.days[i] != self.days[i - 1] or not hasattr(self, "lo"):
            week = known[-WARMUP_DAYS * 96:]
            self.lo, self.hi = np.percentile(week, 25), np.percentile(week, 75)
        last = known[-1]
        if last < self.lo:
            return -spec.power_kw
        if last > self.hi:
            return spec.power_kw
        return 0.0


class ForecastLP(Strategy):
    """At midnight, forecast each interval as its average over the last 7 days,
    solve the LP for the day, then follow the plan."""
    name = "Forecast LP"

    def act(self, i, known, soc, spec):
        if i == 0 or self.days[i] != self.days[i - 1]:
            day = self.days[i]
            n = int(np.sum(self.days[i:i + 100] == day))            # 92, 96, or 100 intervals
            hist_keys = self.keys[:i][-WARMUP_DAYS * 100:]
            hist = known[-len(hist_keys):]
            fc = np.array([hist[hist_keys == k].mean() for k in self.keys[i:i + n]])
            fc = np.nan_to_num(fc, nan=float(np.mean(hist)))
            grid, _, _ = solve_lp(fc, spec, soc, soc_end=soc)
            self.plan, self.plan_start = grid / spec.dt_h, i
        return float(self.plan[i - self.plan_start])


class PerfectForesight(Strategy):
    """Knows every future price. Not a strategy anyone can run; it is the ceiling."""
    name = "Perfect foresight"
    peeks = True

    def act(self, i, full, soc, spec):
        if not hasattr(self, "plan") or i == self.start:
            grid, _, self.bound = solve_lp(full[self.start:], spec, soc)
            self.plan = grid / spec.dt_h
        return float(self.plan[i - self.start])


# ---------------------------------------------------------------- runner
@dataclass
class Result:
    name: str
    grid_kwh: np.ndarray
    soc: np.ndarray
    revenue: np.ndarray
    index: pd.DatetimeIndex
    spec: BatterySpec
    soc_start: float

    @property
    def gross(self) -> float:
        return float(self.revenue.sum())

    @property
    def wear(self) -> float:
        return float(self.grid_kwh.clip(min=0).sum() / 1000.0 * self.spec.wear_usd_mwh)

    @property
    def total(self) -> float:
        """Net of cell wear, the same number the LP maximizes."""
        return self.gross - self.wear

    @property
    def per_kw_year(self) -> float:
        years = len(self.grid_kwh) * self.spec.dt_h / 24 / 365
        return self.total / self.spec.power_kw / years

    @property
    def cycles(self) -> float:
        out_cells = self.grid_kwh.clip(min=0).sum() / self.spec.eta
        return out_cells / (self.spec.capacity_kwh - self.spec.reserve_kwh)


def run(strategy: Strategy, prices: pd.Series, spec: BatterySpec, soc0: float | None = None,
        start_i: int | None = None, stop_i: int | None = None, arr: np.ndarray | None = None) -> Result:
    """Simulate from start_i (after the warmup) to stop_i. `arr` lets the
    look-ahead check swap in scrambled prices without touching the index."""
    idx = prices.index
    arr = prices.to_numpy(dtype=float) if arr is None else arr
    days = np.asarray(idx.date)
    keys = np.asarray(idx.hour * 4 + idx.minute // 15)
    if start_i is None:
        first = (idx[0].normalize() + pd.DateOffset(days=WARMUP_DAYS)).value
        start_i = int(np.searchsorted(idx.asi8, first))
    stop_i = len(arr) if stop_i is None else stop_i
    if soc0 is None:
        soc0 = (spec.reserve_kwh + spec.capacity_kwh) / 2
    strategy.reset(keys, days)
    if isinstance(strategy, FixedSchedule):
        strategy.hours = np.asarray(idx.hour)
    if strategy.peeks:
        strategy.start = start_i
    bat = Battery(spec, soc0)
    n = stop_i - start_i
    grid, soc = np.zeros(n), np.zeros(n)
    for k, i in enumerate(range(start_i, stop_i)):
        visible = arr if strategy.peeks else arr[:i]      # the only place prices reach a strategy
        grid[k] = bat.step(strategy.act(i, visible, bat.soc_kwh, spec))
        soc[k] = bat.soc_kwh
    rev = grid / 1000.0 * arr[start_i:stop_i]
    return Result(strategy.name, grid, soc, rev, idx[start_i:stop_i], spec, soc0)


def all_strategies(idx):
    return [FixedSchedule(np.asarray(idx.hour)), Threshold(), ForecastLP(), PerfectForesight()]
