# Supply Chain & Production Optimizer

This portfolio combines industrial production scheduling and applied machine learning. It compares two feasible beverage production schedules under shared constraints and tests whether historical stockout information improves next-day retail sales forecasts. A third study uses a simulated supply chain to quantify sourcing and capacity trade-offs.

[Live dashboard · published v0.3.0](https://lorenzonmachado.github.io/supply-chain-optimizer-demo/) · [v0.3.0 dashboard package](release/v0.3.0/optimizer-executive-v0.3.0.zip) · [Case study](docs/release/014-b/CASE-STUDY.md)

The v0.3.0 dashboard verifies and reproduces archived evidence from static files. It performs neither live training nor live optimization. The three studies use separate evidence and do not describe an observed end-to-end supply chain.

![Executive workspace with industrial planning, predictive intelligence, and synthetic strategy results](docs/release/014-b/screenshots/1440-workspace.png)

## Results and evidence

| Study | Findings | Scope |
| --- | --- | --- |
| Industrial Production Planning | **14.10% lower weighted objective** (78 to 67) and **43.75% fewer paired changeovers** (16 to 9). Both plans meet all four modeled due dates for 2,700,948 L. | Published Brazilian beverage parameters and independently verified counterfactual schedules. The objective uses nonmonetary weights. Exact rational-time physical replay checks both schedules. The restricted search provides no global bound. |
| Predictive Intelligence | Stock-history LightGBM recorded **32.79% WAPE**, a matched improvement of **0.32 percentage points** over sales-only LightGBM. The comparison covers 350,000 targets from 50,000 series, with six favorable days out of seven. | Normalized observed sales from the frozen FreshRetailNet-50K evaluation. Pooled stock-history intervals met the locked calibration criterion. The cohort with zero recorded stockout hours from 06:00 to 22:00 missed it. Stockouts can censor sales, and the single correlated week limits generalization. |
| Supply Chain Strategy | Flexible sourcing lowered modeled outage cost by **14.88%** and raised fill rate by **2.16 percentage points** versus fixed sourcing over 77 paired outage episodes. In normal operation, modeled cost fell by **10.28%**. | Synthetic BRL scenarios with common forecasts, protection and information. The Online Retail II exhibit uses weekly sales aggregates in a separate simulated-network replay. |

[Evidence projections](docs/benchmarks/round-014-b/README.md) · [Desktop and mobile screenshots](docs/release/014-b/QA.md)

## Technology and validation

- **Planning.** Python 3.13, SciPy/HiGHS for the synthetic planning models, and exact rational-time verification for beverage schedules.
- **Forecasting.** LightGBM, Polars and NumPy for chronological features, stock-history comparisons and locked interval calibration.
- **Dashboard.** Static HTML, CSS, JavaScript and SVG, with SHA-256 manifests and a deterministic ZIP. Playwright and axe-core exercise layouts and interactions.
- **Automated checks.** The release review runs 337 Python tests, 9 JavaScript tests and 25 research checks, totaling **371**. The sanitized source snapshot includes the 365 data-free checks that are independent of the original audit archive. Browser QA adds 44 view/width checks at 1440, 1280, 768 and 360 px and 8 landing layout checks at 100% and 200% text size.

## Reproduce the evidence

With standard-library Python, verify the package and open `http://127.0.0.1:8000/`.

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
```

Experimental reproduction requires separately acquired source data. Exact reconciliation of the original retail evaluation also requires its original sealed artifacts and execution context. The static build and automated suites use archived aggregates or synthetic fixtures. [Acquisition and reproduction](docs/methodology/study-reproduction.md) · [Numerical conventions](docs/methodology/numerical-domain.md)

## Software and data attribution

Original software is MIT-licensed. Piñeros, Toscano, Ferreira and Morabito's beverage benchmark, Dingdong Limited's FreshRetailNet-50K, and Daqing Chen's Online Retail II carry separate CC BY 4.0 terms. Inter is distributed under SIL OFL 1.1. [MIT license](dashboard/cases/LICENSE) · [Dataset citations, transformations and font notice](dashboard/cases/ATTRIBUTION.md)
