"""One battery model shared by the simulator, the LP, and the DP."""
from __future__ import annotations

import math
from dataclasses import dataclass, field, replace


@dataclass(frozen=True)
class BatterySpec:
    capacity_kwh: float = 39.2      # Base Core energy
    power_kw: float = 20.0          # inverter limit, grid side
    eta_rt: float = 0.85            # round-trip efficiency (assumption)
    reserve_frac: float = 0.0       # share of capacity held for home backup
    dt_h: float = 0.25              # ERCOT settles in 15-minute intervals
    wear_usd_mwh: float = 20.0      # cell wear per MWh sent to the grid (assumption)

    @property
    def eta(self) -> float:
        """One-way efficiency."""
        return math.sqrt(self.eta_rt)

    @property
    def reserve_kwh(self) -> float:
        return self.capacity_kwh * self.reserve_frac

    def with_reserve(self, frac: float) -> "BatterySpec":
        return replace(self, reserve_frac=frac)


@dataclass
class Battery:
    spec: BatterySpec
    soc_kwh: float
    history: list = field(default_factory=list)

    def step(self, power_kw: float) -> float:
        """power_kw > 0 sends power to the grid, < 0 pulls from it.
        Clips to power and energy limits. Returns grid energy in kWh
        for this interval (+ exported, - imported)."""
        s = self.spec
        p = max(-s.power_kw, min(s.power_kw, power_kw))
        if p >= 0:
            room_out = max(0.0, self.soc_kwh - s.reserve_kwh) * s.eta
            grid = min(p * s.dt_h, room_out)
            self.soc_kwh -= grid / s.eta
        else:
            room_in = max(0.0, s.capacity_kwh - self.soc_kwh) / s.eta
            grid = -min(-p * s.dt_h, room_in)
            self.soc_kwh -= grid * s.eta          # grid < 0, so SOC rises
        return grid
