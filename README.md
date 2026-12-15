# Supply Chain & Production Optimizer

An interactive decision-support demonstration for industrial planning. It brings together supply chain analytics, operations research, production scheduling, market and commodity intelligence, and predictive and prescriptive analysis in one browser workspace.

[Open the interactive demo](https://lorenzonmachado.github.io/supply-chain-optimizer-demo/) · [v0.6.0 release](https://github.com/LorenzoNMachado/supply-chain-optimizer-demo/releases/tag/v0.6.0) · [Download the sanitized source](https://github.com/LorenzoNMachado/supply-chain-optimizer-demo/releases/download/v0.6.0/optimizer-workspace-source-v0.6.0.zip)

## Business problem

Planners balance capacity, service and cost under uncertain demand and supply. A lower-cost network can carry more inventory or expose a plant to a different disruption. An apparently better forecast can leave important uncertainty unresolved. The workspace makes these trade-offs inspectable through planning ledgers, matched policy comparisons and source-level evidence.

## Decision support

| Workspace | Decisions and evidence |
| --- | --- |
| Industrial planning | Compare paired-stage production schedules, lot intervals, utilization, inventory and fulfillment on archived beverage benchmarks. |
| Predictive intelligence | Examine historical observed sales, stock-aware forecast comparisons, evaluation windows and uncertainty calibration. |
| Supply chain strategy | Inspect modeled plant-to-distribution-center flows, disruptions, flexibility break-even points and cost–service frontiers. |
| Decision intelligence | Compare deterministic and stochastic planning policies on paired paths. Review scenario quality and independently measured tail risk. |
| Market intelligence | Inspect licensed and attributed commodity, energy and FX series. Revalue two synthetic industrial cases using explicit quantities, benchmark prices and matched monthly reference exchange rates. |

## Selected findings

- On the archived two-route synthetic network, the registered comparison across 32 paired episodes reduced mean modeled cost by **15.08%** under the risk-neutral stochastic policy. Unit fill moved from **54.05% to 74.40%**. Mean inventory and expired units also rose.
- The historical sales evaluation reported **32.7898% pooled WAPE** with stock history and a **0.3168 percentage point** improvement versus the sales-only comparison. The frozen sample covers seven scored dates with matched information.
- Material tail-cost improvement remained inconclusive in the separate realized-risk study. The original scenario validation result and the risk-confirmation conclusion are visible in the workspace.

These results describe the archived scenarios, metrics and information sets. Applicability to a specific business remains untested.

## Interface examples

### Production schedule

![Production schedule with paired resource tracks, the weekly calendar and an exact-lot inspector](docs/release/v0.6.0/screenshots/production-schedule.webp)

### Market intelligence

![Market Monitor with native prices, period changes and the instrument source inspector](docs/release/v0.6.0/screenshots/market-monitor.webp)

### Industrial cost exposure

![Cost Exposure with synthetic process heat assumptions, modeled totals and contribution detail](docs/release/v0.6.0/screenshots/cost-exposure.webp)

## Optimization and system architecture

The Python optimization and research code runs outside the browser. Mixed-integer models and archived controls provide the scheduled or optimized decisions. The browser displays approved evidence, reconstructs comparisons from the published projections and performs deterministic fixed-quantity cost calculations. Economic shocks update the exposure calculation while the modeled decisions and quantities stay fixed.

The static TypeScript frontend loads hashed evidence and market snapshots. Real market observations come from Banco Central do Brasil, EIA and USDA. Industrial cases use synthetic inputs and historical benchmark formulations. Controlled experiments use specified information sets. Forecast evaluation uses observed historical sales, and the interface identifies derived projections and retrospective revaluations. The cost module separates commodity, FX, interaction and fixed local components.

## Installation and reproducibility

The static bundle can be served over localhost or HTTPS. The source bundle includes the locked frontend, approved evidence projections and normalized market snapshots. Use the documented Python and Node versions to verify the inventory, rebuild the workspace and reproduce the ZIPs. [Installation and reproduction](docs/release/v0.6.0/REPRODUCTION.md)

## Data, licensing and limitations

The project code is MIT-licensed. Market and research data retain their own terms. USD/BRL PTAX is separately attributed under ODbL 1.0. Federal EIA and USDA observations carry agency attribution. Selected benchmark histories remain metadata-only where downstream rights have not been verified. Licensed reference prices describe their documented market basis and may differ from acquisition costs. Period data can be revised and do not constitute complete point-in-time histories.

PTAX conversions require a complete calendar-eligible month. This release applies the standing 2027 rules and withholds February and December conversions while special bulletin terms remain unverified. The outstanding manual screen-reader check concerns narration of the selected Price History ledger row. Market snapshots are refreshed manually. [Data sources and attribution](docs/release/v0.6.0/DATA-SOURCES.md) · [Market valuation methods](docs/release/v0.6.0/METHODOLOGY.md) · [PTAX calendar](docs/release/v0.6.0/PTAX-CALENDAR.md)
