# fleetlab

[![Demo of fleetlab trading one home battery through a price spike in Houston](docs/demo.webp)](https://cdn.jsdelivr.net/gh/prithsk/fleetlab@16c2ec8669/docs/demo.mp4)

[Watch the demo with sound](https://cdn.jsdelivr.net/gh/prithsk/fleetlab@16c2ec8669/docs/demo.mp4). Sascha Ende made the music and it comes from [ende.app](https://ende.app/en) under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). I trimmed it for length.

One home battery fleet, end to end. The telemetry half pushes 2,000 simulated gateways through a dedup pipeline with faults injected on purpose. The dispatch half trades one 39.2 kWh, 20 kW battery on ERCOT real-time prices with four strategies. Every number in the report has a check, and the test suite breaks the code on purpose to prove each check can fail.

## Run it on Windows

Run each line in PowerShell from the `fleetlab` folder:

```powershell
python -m pip install -r requirements.txt
python -m pytest -q
python fetch_prices.py --years 2025 2026 --location LZ_HOUSTON
python run.py --prices data\ercot_rtm.csv --location LZ_HOUSTON
start docs\dashboard.html
```

Each run writes three files. `docs/index.html` is the landing page, `docs/dashboard.html` is the interactive dashboard, and `report.html` is a static one-page version for printing or a PDF. Every number on the landing page, including the live tag on the battery, comes from that same run.

`run.py` with no `--prices` uses synthetic prices and stamps a warning on the report. Never show that version. `run.py` exits with an error if any check fails.

The fetch script pulls ERCOT report NP6-785-ER, one zip per year, through the `gridstatus` package. It was written without access to ercot.com, so if the download errors, send the message back and it can be fixed.

## Put the dashboard online

GitHub Pages serves the `docs` folder for free: the landing page at the main address and the dashboard at `/dashboard.html`. Create an empty repo named `fleetlab` on github.com first, then run each line:

```powershell
git init
git add .
git commit -m "fleetlab: battery fleet telemetry and dispatch with checks"
git branch -M main
git remote add origin https://github.com/prithsk/fleetlab.git
git push -u origin main
```

Then open the repo's Settings, go to Pages, pick "Deploy from a branch," and choose `main` with the `/docs` folder. The link goes live in a minute or two at `https://prithsk.github.io/fleetlab/`. Push only after a run on ERCOT data, because a synthetic run stamps a warning banner across the page.

## The landing page

The page follows a nine-pass design process: three colors sampled from the hero photo, one typeface in two weights (Archivo 800 and 400), one photo with three depth planes and one light direction, a two-line headline sized so it never covers the battery, a live tag with the run's top-price interval, and a pinned scroll story that runs off one progress value. Add `?pass=2` through `?pass=9` to the address to see the page as it stood after each pass. The hero photo lives in `docs/img`, and Archivo ships in `docs/fonts` under the SIL Open Font License.

## What the dashboard shows

| Section | What it proves |
| --- | --- |
| Replay any day | Pick any day or jump to the biggest price days; hover to read price and every strategy's state of charge at that interval |
| Strategy toggles | Hide or show each strategy across the day and monthly charts |
| Headline tiles | Forecast LP share of the perfect-foresight ceiling, its multiple over the fixed schedule, and rows stored exactly once |
| Strategy table | Net revenue, $/kW-year, share of ceiling, and full cycles for each strategy |
| Spike day chart | Price on the worst day, and which strategy held energy for it |
| Monthly chart | Net revenue per kW by month, with the RTC+B go-live on Dec 5, 2025 marked |
| Backup sweep | What holding 0%, 20%, or 40% of the battery for outages costs |
| Pipeline table | Every fault injected and where each reading ended up |
| Completeness chart | A live dashboard's view versus the view after late uploads land |
| Scale table | Rows per second needed at 15k, 100k, and 1M batteries versus one measured process |

## The strategies

| Strategy | Rule | Sees future prices? |
| --- | --- | --- |
| Fixed schedule | Charge 10pm to 4am, discharge 7pm to 9pm | No |
| Price threshold | Act on the last settled price against last week's 25th and 75th percentiles | No |
| Forecast LP | At midnight, forecast each interval as its 7-day average, solve an LP for the day, follow the plan | No |
| Perfect foresight | One LP over the whole period with every price known | Yes, on purpose: it is the ceiling |

All four run through the same `Battery.step` simulator, with the same power limit, energy limit, efficiency, backup reserve, and wear cost.

## The checks

| Check | How it works | How the tests break it |
| --- | --- | --- |
| No strategy beats perfect foresight | Every schedule the simulator can produce is feasible for the ceiling LP, so the LP value is an upper bound | Fakes a profit above the ceiling |
| LP and DP agree | A DP on a 0.1 kWh grid can only do worse than the LP, and should land within 2% | Swaps in an LP that returns zero |
| Energy, SOC, and power limits | Start SOC plus energy in, minus energy out, must equal end SOC; SOC and power stay inside limits | Shifts the SOC trace |
| No look-ahead | Scrambles every price after a cut; decisions before the cut must not move, and the ceiling must move | Adds a strategy that plans with the day's settled prices |
| Plausible revenue | Same order of magnitude as Modo Energy's ERCOT battery index for that year | Skipped on synthetic prices |
| Exact pipeline counts | Stored, quarantined, dropped, late, and lost rows must equal what was injected | Adds one phantom row |

## Files

```
fleetlab/battery.py     one battery model for the simulator, LP, and DP
fleetlab/telemetry.py   gateway simulation, faults, DuckDB ingest, rollups
fleetlab/dispatch.py    LP, DP, four strategies, the runner
fleetlab/checks.py      every check in the report
fleetlab/prices.py      ERCOT CSV loader and synthetic prices for tests
fleetlab/report.py      the static one-page report
fleetlab/dashboard.py   writes the interactive dashboard with the data inlined
fleetlab/dashboard_template.html  the dashboard page; plain JavaScript, no CDN
fleetlab/site.py        writes the landing page with numbers from the run
fleetlab/site_template.html       the landing page and its scroll story
docs/img, docs/fonts    the hero photo and Archivo, served by GitHub Pages
run.py                  runs everything and writes report.html
fetch_prices.py         downloads ERCOT prices on your machine
tests/                  12 tests, 5 of them break the code on purpose
```

## Assumptions

- Battery size is Base Core's 39.2 kWh with a 20 kW inverter. Round-trip efficiency of 85% and wear of $20/MWh are estimates, and both are flags on `run.py`.
- One battery is a price taker. A fleet that discharges together moves the price, so fleet revenue is less than one battery's result times the fleet size.
- Energy arbitrage only. Ancillary services and the home's own load sit outside the model.
- The forecast is a 7-day average by time of day, which is the weakest part on purpose. A better forecast is the clearest next step.

## Sources

- ERCOT Historical RTM Load Zone and Hub Prices, report NP6-785-ER: https://www.ercot.com/mp/data-products/data-product-details?id=NP6-785-ER
- ERCOT RTC+B go-live, Dec 5, 2025: https://www.ercot.com/news/release/12052025-ercot-goes-live
- Modo Energy, 2025 ERCOT battery revenues ($29.4/kW Nowcast, $56/kW in 2024, $193/kW in 2023): https://modoenergy.com/research/en/why-were-ercot-battery-revenues-so-low-in-2025-weather-energy-arbitrage-builodout
- Base Core 20 kW inverter, from Justin Lopas: https://finance.biggo.com/news/52228954a52d047c
- Fixed schedule from a16z's write-up on Base: https://x.com/a16z/article/2084679526311968792
