import pandas as pd

from fleetlab import checks, dispatch
from fleetlab.battery import BatterySpec
from fleetlab.prices import load_prices, synthetic_prices


def _gridstatus_csv(tmp_path, px):
    df = pd.DataFrame({"Interval Start": px.index.astype(str), "Location": "LZ_HOUSTON", "SPP": px.to_numpy()})
    other = df.assign(Location="LZ_WEST", SPP=999.0)
    path = tmp_path / "rtm.csv"
    pd.concat([df, other]).to_csv(path, index=False)
    return path


def test_loader_reads_gridstatus_format_and_dst_days(tmp_path):
    px = synthetic_prices("2025-11-01", "2025-11-05")        # Nov 2 has 25 hours
    got = load_prices(str(_gridstatus_csv(tmp_path, px)), "LZ_HOUSTON")
    assert len(got) == len(px) and abs(got.to_numpy() - px.to_numpy()).max() < 1e-9
    per_day = got.groupby(got.index.date).size()
    assert sorted(per_day.unique()) == [96, 100]


def test_benchmark_check_runs_on_real_format(tmp_path):
    px = synthetic_prices("2025-01-01", "2025-03-01")
    got = load_prices(str(_gridstatus_csv(tmp_path, px)), "LZ_HOUSTON")
    r = dispatch.run(dispatch.ForecastLP(), got, BatterySpec())
    c = checks.benchmark_check(r, synthetic=False)
    assert not c["skipped"] and "2025" in c["detail"]
