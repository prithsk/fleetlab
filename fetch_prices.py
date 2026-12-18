"""Pull ERCOT real-time 15-minute settlement point prices for one load zone.
Run this on your own computer; it needs internet access to ercot.com.

    python fetch_prices.py --years 2025 2026 --location LZ_HOUSTON
"""
import argparse
import os

import pandas as pd
from gridstatus import Ercot


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--years", type=int, nargs="+", default=[2025, 2026])
    ap.add_argument("--location", default="LZ_HOUSTON",
                    help="LZ_HOUSTON, LZ_NORTH, LZ_SOUTH, LZ_WEST, HB_HUBAVG, ...")
    ap.add_argument("--out", default=os.path.join("data", "ercot_rtm.csv"))
    a = ap.parse_args()
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    ercot = Ercot()
    parts = []
    for y in a.years:
        print(f"downloading {y} (ERCOT report NP6-785-ER, one zip per year)...")
        df = ercot.get_rtm_spp(y)
        df = df[df["Location"] == a.location][["Interval Start", "Location", "SPP"]]
        print(f"  {len(df):,} intervals for {a.location}")
        parts.append(df)
    out = pd.concat(parts).drop_duplicates("Interval Start").sort_values("Interval Start")
    out.to_csv(a.out, index=False)
    print(f"wrote {a.out}: {out['Interval Start'].min()} to {out['Interval Start'].max()}")


if __name__ == "__main__":
    main()
