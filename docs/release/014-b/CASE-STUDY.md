# Production scheduling, retail forecasting and sourcing strategy

## Production planning with published factory constraints

The G1–7 beverage case compares a heuristic with a restricted schedule search using the same due volumes, resource capacities, eligibility rules, setups and elapsed hygiene limits. Preparation and filling share a synchronized transfer. Prepared lots occupy their tanks until filling begins.

Both independently verified schedules fill 2,700,948 L across four weekly due boundaries, with zero ending stock and backlog each week. The restricted plan reduced the nonmonetary objective from 78 to 67 (**14.10%**) and paired changeovers from 16 to 9 (**43.75%**). Full cleanings fell from 62 to 58. Productive stage time increased by 173.38 minutes, while the latest weekly completion moved from 8,079.980 to 7,905.692 minutes. The dashboard exposes those trade-offs in the calendar and weekly ledger. Exact rational-time feasibility and a deterministic restricted search support this comparison. A global optimality bound is unavailable. [Archived evidence](../../benchmarks/round-014-b/README.md)

## Stockout history as a feature for next-day sales forecasts

The FreshRetailNet-50K evaluation paired two LightGBM models over the same dates, targets and label scope. Historical stockout features were the matched difference. Each all-label model used 2.75 million fitted observations. Stock-history LightGBM achieved **32.79% WAPE**, with a matched improvement of **0.32 percentage points** over the sales-only model across 350,000 next-day targets from 50,000 store–product series. Six days favored stock history and one was unfavorable.

The locked stock-history interval met the pooled calibration criterion and missed it for the cohort with zero recorded stockout hours between 06:00 and 22:00. The modeled outcome is normalized observed sales, including sales constrained by stockouts. The single correlated week offers limited evidence for other retailers, time windows or latent demand. [Full-precision aggregates](../../benchmarks/round-014-a/predictive.json)

## Sourcing flexibility in a simulated network

Across 77 paired episodes per synthetic scenario, flexible sourcing reduced modeled total cost by **10.28%** in normal operations and **14.88%** during a factory outage relative to fixed sourcing. The outage fill-rate gain was **2.16 percentage points**. Strategy separates operating costs in BRL from modeled shortage penalties and provides a separate exploratory standby and break-even exhibit. [Strategy case study](../executive-case-study.md)

The dashboard presents archived evidence from three separate studies. [Static reproduction and experimental requirements](../../methodology/study-reproduction.md) · [Software and dataset terms](../../../dashboard/cases/ATTRIBUTION.md)
