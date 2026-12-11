# Supply Chain & Production Optimizer

This portfolio combines industrial production scheduling and applied machine learning. It compares two feasible beverage production schedules under shared constraints and tests whether historical stockout information improves next-day retail sales forecasts. A third study uses a simulated supply chain to quantify sourcing and capacity trade-offs.

[Live dashboard · v0.4.0](https://lorenzonmachado.github.io/supply-chain-optimizer-demo/) · [Stable ZIP and checksums](https://github.com/LorenzoNMachado/supply-chain-optimizer-demo/releases/tag/v0.4.0) · [Case study](docs/release/014-b/CASE-STUDY.md)

The v0.4.0 dashboard brings the three studies into one static workspace with 17 destinations, two themes and a touch-enabled production Gantt. It verifies the frozen v0.3.0 evidence before displaying it. The three studies represent separate evidence domains.

![Executive workspace with industrial planning, predictive intelligence, and synthetic strategy results](docs/design/015-c/screenshots/dark-1440-overview.png)

## Results and evidence

| Study | Findings | Scope |
| --- | --- | --- |
| Industrial Production Planning | **14.10% lower weighted objective** (78 to 67) and **43.75% fewer paired changeovers** (16 to 9). Both plans meet all four modeled due dates for 2,700,948 L. | Published Brazilian beverage parameters and independently verified counterfactual schedules. The objective uses nonmonetary weights. Exact rational-time physical replay checks both schedules. The restricted search provides no global bound. |
| Predictive Intelligence | Stock-history LightGBM recorded **32.79% WAPE**, a matched improvement of **0.32 percentage points** over sales-only LightGBM. The comparison covers 350,000 targets from 50,000 series, with six favorable days out of seven. | Normalized observed sales from the frozen FreshRetailNet-50K evaluation. Pooled stock-history intervals met the locked calibration criterion. The cohort with zero recorded stockout hours from 06:00 to 22:00 missed it. Stockouts can censor sales, and the single correlated week limits generalization. |
| Supply Chain Strategy | Flexible sourcing lowered modeled outage cost by **14.88%** and raised fill rate by **2.16 percentage points** versus fixed sourcing over 77 paired outage episodes. In normal operation, modeled cost fell by **10.28%**. | Synthetic BRL scenarios with common forecasts, protection and information. The Online Retail II exhibit uses weekly sales aggregates in a separate simulated-network replay. |

[Evidence projections](docs/benchmarks/round-014-b/README.md) · [v0.4.0 desktop and mobile screenshots](docs/design/015-c/README.md)

## Technology and validation

- **Planning.** Python 3.13, SciPy/HiGHS for the synthetic planning models, and exact rational-time verification for beverage schedules.
- **Forecasting.** LightGBM, Polars and NumPy for chronological features, stock-history comparisons and locked interval calibration.
- **Dashboard.** React, TypeScript and Vite with local fonts and dependencies, native SVG charts, SHA-256 manifests and a deterministic ZIP. Playwright and axe-core exercise all routes in both themes across desktop, tablet and mobile.
- **Automated checks.** The public source runs 331 Python tests, 9 legacy JavaScript tests, 25 research checks and 7 frontend parity tests, totaling **372**. Browser QA also compares 44 approved visual references and checks mobile touch controls and scaling to 200% text size.

## Reproduce the evidence

Build and preview the current workspace with Node.js 22 and Python 3.13.

```text
cd frontend
npm ci
npm run build
npm run preview
```

From the repository root, verify the original evidence dashboard with standard-library Python and open `http://127.0.0.1:8000/`.

```text
python -S scripts/build_case_dashboard.py build runs/dashboard --verify-zip release/v0.3.0/optimizer-executive-v0.3.0.zip
python -m http.server 8000 --bind 127.0.0.1 --directory runs/dashboard
```

For tests, use a CPython 3.13.7 virtual environment and Node.js 22 or later.

```text
python -m pip install -r requirements-benchmark.txt -r requirements-industrial.txt
python -m pip install --no-deps --no-build-isolation -e .
python -m pytest -q tests
python -S scripts/build_dashboard.py runs/dashboard-ci --verify-zip release/v0.2.0/optimizer-executive-v0.2.0.zip
node --test tests/dashboard.test.mjs tests/case-dashboard.test.mjs
python -m pip install -r docs/research/industrial-datasets/012-b/requirements.txt
python -m unittest discover -s docs/research/industrial-datasets/012-b -p "test_*.py"
cd frontend
npm test
```

Experimental reproduction requires separately acquired source data. Exact reconciliation of the original retail evaluation also requires its original sealed artifacts and execution context. The static build and automated suites use archived aggregates or synthetic fixtures. [Acquisition and reproduction](docs/methodology/study-reproduction.md) · [Numerical conventions](docs/methodology/numerical-domain.md)

[v0.4.0 build, validation and publication inventory](docs/release/v0.4.0/PUBLICATION.md) · [Archived v0.3.0](https://github.com/LorenzoNMachado/supply-chain-optimizer-demo/releases/tag/v0.3.0) · [Archived v0.2.0](https://github.com/LorenzoNMachado/supply-chain-optimizer-demo/releases/tag/v0.2.0)

## Software and data attribution

Original software is MIT-licensed. Piñeros, Toscano, Ferreira and Morabito's beverage benchmark, Dingdong Limited's FreshRetailNet-50K, and Daqing Chen's Online Retail II carry separate CC BY 4.0 terms. Inter is distributed under SIL OFL 1.1. [MIT license](LICENSE) · [Dataset citations and font notice](site/ATTRIBUTION.md) · [Bundled dependency notices](site/THIRD-PARTY-LICENSES.txt)
