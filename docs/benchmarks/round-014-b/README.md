# Archived evidence in v0.3.0

The final package carries the original byte-for-byte industrial and predictive projections and the original Strategy data and calculations.

| Domain | Released evidence | SHA-256 |
| --- | --- | --- |
| Published industrial parameters, modeled counterfactuals | [Industrial projection](../round-014-a/industrial.json) with exact rational lot intervals and volumes, resource calendars, weekly demand and service, and objective components in native weights. | `8f5055577cfbd16179f12f42e5bb1d52440801f54bb0a025ca4add1ccd27fe26` |
| Normalized observed retail sales | [Predictive projection](../round-014-a/predictive.json) with paired counts and denominators, daily and pooled error, signed bias, pinball, coverage and width by method and cohort. | `a50a5d9f30f4ecac5ff5a1bde1151060451914649bd420119eeeaa772cb36699` |
| Synthetic supply chain | The inherited Strategy package exposes synthetic BRL costs, service and exploratory scenario comparisons. Its Online Retail II exhibit uses weekly aggregated source sales in a simulated network. | The original Strategy data and their digests are recorded in the [release manifest](../../../release/v0.3.0/manifest.json). |

The beverage comparison uses the same physical scope and independently verified service for both plans. The FreshRetailNet evaluation includes 50,000 commonly scored targets on each of seven dates. The availability cohorts use realized stockout hours from 06:00 to 22:00; these cohort flags are for retrospective scoring. The source files, per-series outcomes and fitted predictors remain outside the distribution.

[Reproduction boundaries](../../methodology/study-reproduction.md) · [Study interpretation](../../release/014-b/CASE-STUDY.md) · [Software and dataset attribution](../../../dashboard/cases/ATTRIBUTION.md)
