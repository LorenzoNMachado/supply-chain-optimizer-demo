# Supply Chain & Production Optimizer

[**Open the planning workspace**](https://lorenzonmachado.github.io/supply-chain-optimizer-demo/) · [v0.2.0 release](https://github.com/LorenzoNMachado/supply-chain-optimizer-demo/releases/tag/v0.2.0) · [Executive case study](docs/release/executive-case-study.md)

Which factories should supply each distribution center, and when is an alternate route or reserve capacity worth paying for? This project uses mixed-integer optimization and paired experiments to compare sourcing, production and service decisions under disruption.

## Confirmatory results

Flexible sourcing and fixed-sourcing optimization used matched information, forecasts and stock protection across 77 synthetic episode pairs per scenario.

| Scenario | Mean modeled cost reduction | 95% simultaneous interval | Fill-rate change |
| --- | ---: | ---: | ---: |
| Normal operation | **10.28%** / BRL 253,609 | BRL 238,644–268,573 | +0.004 pp |
| Factory outage | **14.88%** / BRL 394,747 | BRL 377,565–411,929 | **+2.16 pp** |

The outage fill-rate interval is +2.03 to +2.29 pp. The modeled cost reduction combines about BRL 185,407 in operating costs and BRL 209,341 in shortage penalties. The factory, routing and cost parameters are simulated. [Published estimates](docs/benchmarks/round-008-b2/executive/confirmatory-primary.csv)

## Planning workspace

Seven modules cover the executive overview, network allocation, weekly disruption, break-even, the cost–service frontier, historical forecasts and reproducibility. The price tools revalue frozen plans. Previously reoptimized cases appear in a separate view.

![Executive overview with cost, service and policy ledgers](docs/screenshots/1440-overview.png)

[Network](docs/screenshots/1440-network.png) · [Disruption](docs/screenshots/1440-disruption.png) · [Break-even](docs/screenshots/1440-flexibility.png) · [Frontier](docs/screenshots/1440-frontier.png) · [Forecasting](docs/screenshots/1440-forecasting.png) · [Methodology](docs/screenshots/1440-methodology.png) · [Mobile](docs/screenshots/360-overview.png)

## Reproduction

The dashboard uses static HTML, CSS, JavaScript and SVG, with locally bundled Inter. The same files run on localhost or on a static HTTPS host. Python is needed only for the local server or to reproduce the release artifact.

```text
python -S scripts/executive_bundle.py verify docs/benchmarks/round-008-b2/executive
python -S scripts/build_dashboard.py runs/verified --verify-zip release/v0.2.0/optimizer-executive-v0.2.0.zip
python -m http.server 8000 --bind 127.0.0.1 --directory runs/verified
```

Open http://127.0.0.1:8000. Use a fresh output path for each build. The packaged files also serve directly from `site/`.

Use CPython 3.13.7 and Node.js 22 or later for the pinned benchmark and test environment. Create a virtual environment with `python -m venv .venv`. Activate it using `.venv\Scripts\Activate.ps1` in PowerShell or `source .venv/bin/activate` in a POSIX shell.

```text
python -m pip install -r requirements-benchmark.txt -r requirements-industrial.txt
python -m pip install --no-deps --no-build-isolation -e .
python -m pytest -q tests
python -S scripts/build_dashboard.py runs/dashboard-ci --verify-zip release/v0.2.0/optimizer-executive-v0.2.0.zip
node --test tests/dashboard.test.mjs
supply-opt --scenario all --seed 42 --time-limit 20 --output runs/reference
```

The 331 Python tests include all eight deterministic plan validations. Six JavaScript tests check the evidence contract, archive calculations and integrity. Verified evidence is available as archived, paired aggregates. Historic checkpoint logs, raw Online Retail II transactions and original Trigeiro instances are outside this distribution. The full 337-test suite and dashboard rebuild use the included fixtures. [Release notes and scope](docs/RELEASE.md)

## Methodology and license

The deterministic and prospective layers plan production and distribution with capacity, eligibility and material-balance constraints. Prospective decisions use released information. Independent checks verify physical feasibility and economic ledgers. Historical forecasting uses recorded retail sales as a proxy for demand in a simulated network, with no direct observation of unmet demand. The theoretical perfect-information runs reached their time limit. [MILP model](docs/methodology/deterministic-milp.md) · [Numerical domain](docs/methodology/numerical-domain.md)

Original software is released under MIT. Online Retail II and Inter retain their own licenses and notices. [MIT license](LICENSE) · [Third-party notices](THIRD-PARTY-NOTICES.md)
