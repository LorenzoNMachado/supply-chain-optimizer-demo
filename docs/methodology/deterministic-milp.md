# Deterministic production and distribution MILP

## Decision and material flow

Each plant p can make SKU k and dispatch x[p,w,k,t] units to distribution center w in week t. The same quantity is received within that week. Only the distribution centers hold stock. The model has continuous shipment, end-of-week stock and lost-sales quantities and a horizon-wide binary plant–SKU activation y[p,k].

For each distribution center, SKU and week, opening stock plus receipts equals demand served plus closing stock. Demand served is demand minus lost sales. Week 1 takes opening stock from the case data. Bounds on lost sales keep demand served in [0, demand]. Plant capacity limits hours, and warehouse capacity limits the sum of closing stock across SKUs. This timing permits receipts to meet same-week demand without counting against closing storage. It cannot certify peak in-week staging capacity.

The objective, in modeled BRL, adds production and lane freight per shipped unit, holding per unit of ending inventory per week, activation once per plant and SKU, and an opportunity penalty per lost unit. Operating cost excludes the penalty. Terminal stock has no target, salvage value or continuation cost beyond final-week holding. Activation has no setup time, batch minimum, week-specific charge or sourcing ramp. The assumptions support tactical allocation and limit what can be used for shop-floor scheduling or disruption response.

## Activation bound

For nonnegative demands and stock, summing the material balance for one SKU over all distribution centers and all weeks starting at t bounds total receipts over that interval by remaining demand plus total terminal storage. Opening inventory and lost sales lower the net receipts needed. Each plant's shipments in week t also consume positive hours per unit. The smaller of these two upper bounds is therefore valid for that plant, SKU and week. It can be loose because the demand and storage term covers all locations and all remaining weeks.

The model has PWKT + 2WKT + PK variables, PK of them binary, and WKT + PT + PKT + WT rows before presolve. At the reference size this is 6,060 variables (60 binary) and 2,016 rows. Both policies assemble the same dense set of potential lanes as sparse constraints. The fixed policy subsequently restricts flow through upper bounds. The solver limit applies to the solver call. Python matrix construction and CLI output add end-to-end overhead.

## Input domains and degenerate KPIs

- All axes must be nonempty. Required arrays must match the plant, distribution-center, SKU and period positions. Coefficients are finite and nonnegative, and processing hours per unit must be positive. Optional axis identifiers must be nonempty and unique on their axis.
- Incumbent plant positions are zero-based and must refer to existing plants. Optional boolean masks close lanes and disallow plant-SKU activation. A designated lane can be temporarily unavailable. A warehouse with insufficient reachable supply can satisfy its balance through lost sales. Excess initial stock may make a case infeasible because the model has no disposal or inventory transfer.
- For positive total demand, unit fill is `1 − total lost / total demand`. With zero total demand it is `1` by convention. For positive total capacity, utilization is `used hours / available hours`. When total capacity is zero, the feasible utilization is defined as `0`. KPIs for an unverified candidate are left blank.

## Verification and solver bounds

The validator reads schedules and coefficient arrays independently of the sparse MILP matrix and the production KPI function. It checks physical balances, capacity, nonnegative flows, demand bounds, lane and plant-SKU eligibility, binary activation and each objective component. The analytic Big-M for an active plant-SKU is implied by nonnegative material balances and capacity. Structural zeros and individual flow domains are verified before aggregation. An exact feasible witness supports the published primal bound. [Numerical domain and certificate rules](numerical-domain.md)

Material and storage residuals allow `1e-5 + 1e-9 × |b|` in physical units against reference term `b`. Plant capacity uses a relative check without an absolute hour allowance. Binary activation and structural zeros are exact after documented solver-noise sanitization and revalidation. Independent exported cost comparison uses `1e-5 BRL + 1e-9 × |objective|`. Solver certificates use a separate rounding budget and qualified bounds. The benchmark regression allows up to a cent of reported cost noise and `1e-6` in the unit-fill fraction and accommodates alternative plans.

For each minimization solve, record the verified feasible upper bound `U`, qualified dual bound `L`, absolute gap `U − L` and relative gap `(U − L)/|U|` when `U` is nonzero. With `U = L = 0`, the relative gap is zero. With only one bound, gaps are undefined. A solver time limit can leave a verified feasible candidate, a bound alone, or neither. Inconsistent bounds are withheld with a reason. The raw solver diagnostics are retained separately.

For optimal fixed minus optimal flexible objective, the reported interval is `[L_fixed − U_flexible, U_fixed − L_flexible]`. An endpoint is blank if either quantity for that endpoint is unavailable. The observed cost reduction uses the two incumbent objectives and has separate operating and lost-sales penalty components. The service difference is flexible fill minus fixed fill in percentage points.

## Comparator, information and scope

The fixed policy allows each warehouse only its designated plant. The flexible policy admits every plant–warehouse pair. Both use the same costs, operational assumptions and complete realization of each scenario. Their proven mathematical optima are ordered by feasible-set inclusion. A candidate with a nonzero solver gap is a feasible upper bound, so comparisons across tolerances should include dual bounds and report solver termination. [SciPy MILP documentation](https://docs.scipy.org/doc/scipy/reference/generated/scipy.optimize.milp.html)

The fair comparison question here is how much the fixed-lane restriction costs under perfect information in the synthetic instance. Both plans can order inventory before the outage because its dates are visible to both. The generator also derives initial stock from week 1 realized baseline demand and calibrates capacity and storage using the complete baseline demand path. That construction is part of the synthetic deterministic benchmark. Future operational evaluation must set physical parameters and initial stock before the holdout, reveal events according to a declared timeline, and let both policies access only information released by the planning date.

For rolling evaluation, separate forecast from realization, freeze executed decisions and carry forward realized stock and any committed inbound flow. Use aligned seeds and decision times, a previously specified naive or seasonal forecast, and an independent rule-based reference. Keep perfect-information runs as per-policy references. Use rolling-origin validation for forecast selection. [Hyndman and Athanasopoulos, Forecasting: Principles and Practice](https://otexts.com/fpp3/tscv.html)

## Candidate extensions

- Use week-specific setups or lead times only after identifying the operation that changes. A positive transit time requires dispatch and receipt indices and an initial pipeline, and a production lead time requires a separate release and availability convention. [Wagner and Whitin, Dynamic Version of the Economic Lot Size Model](https://doi.org/10.1287/mnsc.5.1.89)
- Use a service and safety-stock trade-off only after specifying service grain and planning risk. This network stores stock at a single echelon. A strategic multi-echelon placement model needs additional stock stages and assumptions about demand and service times. [Graves and Willems, Optimizing Strategic Safety Stock Placement in Supply Chains](https://doi.org/10.1287/msom.2.1.68.23267)
- Consider budgeted robustness or scenario-based recourse after paired Monte Carlo exposes a material weakness. A stochastic model must couple decisions across scenarios whenever they share the same information history. Compare robustness against its nominal cost and realized service. [Bertsimas and Sim, The Price of Robustness](https://doi.org/10.1287/opre.1030.0065)
- Use OR-Library capacitated location cases for an appropriate fixed-charge benchmark variant, MIPLIB for solver measurement protocol, and M5 for forecast validation if use and redistribution terms permit. M5 provides retail sales series and lacks the factory-routing and capacity information necessary to validate this end-to-end decision. [OR-Library capacitated warehouse location](https://people.brunel.ac.uk/~mastjjb/jeb/orlib/capinfo.html), [MIPLIB 2017](https://miplib.zib.de/), [Makridakis et al., M5 Accuracy](https://doi.org/10.1016/j.ijforecast.2021.11.013)
