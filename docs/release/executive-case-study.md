# Deciding when supply flexibility is worth paying for

## The decision

A manufacturer facing variable demand and a potential plant outage must decide which factories may supply each distribution center, how much stock to protect and how much spare machine capacity to contract. A fixed routing rule is simple to run. Flexible routing can shift work when a plant is unavailable, but the decision can bring qualification fees, standby costs and higher freight.

This case uses a time-ordered simulator and mixed-integer optimization to compare choices made under the same information. It traces the cost difference back to operations, shortage valuations, volumes and committed hours. The dashboard exposes the operating levers and their tested range.

## What the confirmation supports

Across 77 pairs per scenario, protected flexible sourcing reduced modeled cost by BRL 253,609 in normal operation (**10.28%**, 95% simultaneous interval BRL 238,644–268,573) and BRL 394,747 in the outage (**14.88%**, interval BRL 377,565–411,929). In that outage, operating costs fell by about BRL 185,407 and the modeled shortage penalty by BRL 209,341. Mean fill rose **2.16 percentage points** (interval +2.03 to +2.29).

An optimized fixed sourcing policy saved only about 0.04% versus a protected heuristic in normal operation. The corresponding service change was inconclusive. Adding protection to the fixed heuristic increased fill by 3.67 pp in normal operation and 3.73 pp in outage in secondary contrasts. The company decision would depend on the cost of maintaining the policy, the shortage exposure and the value of activating additional routes. [Confirmatory estimates](../benchmarks/round-008-b2/executive/confirmatory-primary.csv)

## What changes the decision

In eight paired development paths, a single alternate from plant 2 to distribution center 1 was worth a gross BRL 42,520 in normal operation, BRL 93,838 during a two-week 50% plant capacity loss and BRL 113,521 during a two-week complete loss. These are qualification fee ceilings under archived actions, before further charges.

In a different four-week exposure, adding standby to the **same callable lanes** created BRL 93,615 in incremental modeled net benefit and raised fill by 1.58 pp. The gross hourly ceiling was BRL 44.32 when averaging block ratios and BRL 44.37 when dividing total gross benefit by total hours committed. The estimate of BRL 148.93/h compares **routes plus reserve against fixed sourcing** and includes the routing gain.

A higher freight quote can erase the benefit. At BRL 35 per alternate unit, the tested flexible policy saved BRL 44,699 under the original shortage valuation. Rescoring the same decisions at half that valuation produced a BRL 68,398 disadvantage. These are separate operations: the planner originally reoptimized at the tested freight points, and the dashboard revalues their frozen actions. The resulting sign change does not locate an exact continuous reoptimization threshold.

The flexible cost–service frontier in the four-week exposure was 92.52%, 96.01% and 96.25% fill at BRL 1.988m, 2.064m and 2.069m in operating cost for no stock protection, q=.90 and q=.98. This highlights the added cost of the last increment of service. [Frontier data](../benchmarks/round-008-b2/executive/frontier.csv) · [Standby exhibit](../benchmarks/round-010-b1/standby-break-even.json)

## Why forecast error and decision quality differ

On the historical test path, the eight-week moving average scored lower one-week WAPE than naive (75.80% vs. 96.89%). Using the same flexible policy in the normal historical replay, naive still produced lower modeled total cost (about BRL 653k vs. BRL 660k) by serving more units and accepting higher operating spend. The relevant error depends on which product, place and time lack inventory, and the cost attached to a missed sale. Recorded retail sales do not identify unsatisfied demand or product availability. [Historical lineage](../benchmarks/round-006-b2/retail-lineage.json)

## Decision boundary

Use the results to evaluate actual lane quotes and service targets before committing reserve hours. The synthetic studies do not infer an outage frequency, actual margins or industrial deployment costs. The one historical path is correlated and uses modeled production parameters. All theoretical oracle solves in the confirmation reached their time limit, which leaves a qualified interval for the value of perfect information. [Reproduction](../../README.md#reproduction) · [Public evidence scope](../RELEASE.md#verification-and-scope)
