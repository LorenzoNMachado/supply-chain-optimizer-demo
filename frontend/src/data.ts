export type Plan = "baseline" | "optimized";
export type EventKind = "run" | "changeover" | "clean";
export type Interval = [week: number, pair: number, stage: number, kind: EventKind, product: number | null, lot: number | null, start: string, end: string, liters: string];
export type Weekly = {week: number; due_liters: string; finished_liters: string; ending_stock_packs: string; ending_backlog_packs: string};
export type Resource = {week: number; pair: number; stage: number; calendar_capacity_min: string; processing_min: string; setup_min: string; cleaning_min: string; waiting_inside_makespan_min: string; makespan_min: string; productive_utilization: number | null};
export type Summary = {
  objective: string; objective_components: Record<string, string>; due_liters: string;
  lots: number; events: number; paired_changeovers: number; cleanings: number;
  processing_min: string; setup_min: string; cleaning_min: string; waiting_inside_makespan_min: string;
  maximum_completion_min: number; productive_utilization_all_stage_minutes: number;
  weekly: Weekly[]; resources: Resource[];
};
export type Industrial = {
  products: string[]; case: string; restrictions: string[]; objective_reduction: number; changeover_reduction: number;
  workbook_sha256: string; source_revision: string; data_version: string; resource_calendar_minutes: string;
  plans: Record<Plan, {events: Interval[]; summary: Summary; ledger: (Weekly & {product: number})[]}>;
};

export const methods = {
  lag7: "Seasonal naïve", mean7: "Moving average", ses: "Exponential smoothing",
  lgb_sales: "LightGBM · sales only", lgb_sales_stock_history: "LightGBM · sales + stock history",
  lgb_available_labels: "LightGBM · available labels",
};
export const cohorts = {all: "All observed sales", available: "No stockout · 06:00–22:00", censored_sales: "Stockout · 06:00–22:00"};
export type Method = keyof typeof methods;
export type Cohort = keyof typeof cohorts;
export type Sample = {scored: number; observed_sales_sum: number};
export type Score = {n: number; wape_pct: number; mae: number; bias: number; bias_pct: number; coverage: number; width: number; pinball: number[]};
export type Daily = {target: string; origin: string; planned: number; issued_all_methods: number; observed_sales_targets: number; cohorts: Record<Cohort, Sample>; wape: Record<Method, number>};
export type Predictive = {
  series: number; methods: Method[]; favorable_days: number; fit_rows: Record<string, number>; timeline: Record<string, string>;
  source_revision: string; executor: string; protocol_sha256: string; cohort_sha256: string; calibration_sha256: string; score_sha256: string;
  source_partition_sha256: Record<string, string>; daily: Daily[];
  result: {
    metrics: Record<Cohort, Record<Method, {raw: Score; calibrated: Score}>>; cohorts: Record<Cohort, Sample>;
    interval_criteria: Record<Cohort, Record<Method, boolean>>; decision: string; paired_coverage: number;
    primary_wape_improvement_pp: number; daily_primary_improvements_pp: number[];
  };
};

export type Policy = "fixed" | "flexible";
export type Scenario = "normal" | "outage";
export type Effect = {scenario: Scenario; contrast: string; metric: string; mean: number; mean_relative_effect: number; lower: number; upper: number; n: number};
export type PolicyMean = {scenario: Scenario; variant: string; total_realized_modeled_cost: number; realized_operating_cost: number; lost_sales_penalty: number; fill_rate: number};
export type StudyCase = {name: string; loss: number; duration: number; penalty: number; qualification: number; premium: number; reserve_price: number};
export type FrontierPoint = {case: string; policy: Policy; fill_rate: number; operating_with_options: number; modeled_penalty: number; average_inventory: number; lost_sales_units: number; nondominated: boolean; n: number};
export type StandingBlock = {index: number; committed_hours: number; released_hours: number; used_hours: number; gross_benefit: number};
export type Standby = {mean_of_ratios_brl_per_hour: number; ratio_of_totals_brl_per_hour: number; blocks: StandingBlock[]};
export type StrategySummary = {
  cases: StudyCase[]; primary: Effect[]; means: PolicyMean[];
  events: {start_week: number; closure_plant: number; reserve_plant: number; announcement: string};
  route_classes: Record<string, Record<Policy, Record<string, "incumbent" | "alternative">>>;
  summary: {case: string; metric: string; mean: number; lower: number; upper: number; n: number}[];
  frontier: FrontierPoint[]; standby: {comparisons: {incremental_reserve: Standby; combined_routes_and_reserve: Standby}};
};
export type Lane = {id: string; shipments: number; freight_cost: number};
export type Plant = {id: string; production_cost: number; activation_cost: number; available_hours: number; used_hours: number; capacity_utilization: number};
export type DistributionCenter = {id: string; demand_units: number; lost_sales_units: number; fill_rate: number; terminal_inventory: number};
export type Week = {id: string; available_hours?: number; used_hours?: number; demand_units?: number; lost_sales_units?: number; pre_demand_stock?: number; storage_limit?: number; closing_stock?: number};
export type Region = {lane: Lane[]; plant: Plant[]; dc: DistributionCenter[]; sku: (DistributionCenter & {production_cost: number; average_inventory: number})[]; week_plant: Week[]; week_dc: Week[]};
export type Network = Record<string, Record<Policy, Region>>;
export type Episode = {
  index: number; case: string; policy: Policy; total_with_options: number; operating_with_options: number;
  realized_operating_cost: number; premium_cost: number; lost_sales_penalty: number;
  qualified_lanes: number; alternate_units: number; committed_hours: number; released_reserve_hours: number; used_reserve_hours: number; fill_rate: number;
};
export type Price = {valuation: number; qualification: number; freight: number; reserve: number};
export type Historical = {
  economics: (PolicyMean & {partition: string; method: string; forecast_wape: number; forecast_mae: number})[];
  scores: {lead: number; mae: number; method: string; wape: number}[];
  coverage: Record<string, number>; missing: string[]; windows: Record<string, string[]>;
};
export type Asset = {path: string; sha256: string};
export type CaseReceipt = {version: string; audit_base: string; assets: Record<"brief" | "industrial" | "predictive", Asset>; strategy: Asset};
export type StrategyReceipt = {assets: Record<"overview" | "network" | "historical" | "development", Asset>; interface_base: string; release_base: string; integrity_revision: string; confirmatory_revision: string; development_revision: string; archive_manifest_sha256: string};

export const names = {run: "Production", clean: "Full cleaning", changeover: "Product setup"};
export const stages: Record<number, string> = {1: "Preparation", 2: "Filling"};
export const plans = {baseline: "Baseline", optimized: "Restricted plan"};
export const rational = (value: string) => {
  const [number, denominator = "1"] = value.split("/");
  return Number(number) / Number(denominator);
};
const numberFormats = new Map<number, Intl.NumberFormat>();
export function format(value: number | null | undefined, digits = 0) {
  if (value == null || !Number.isFinite(value)) return "Unavailable";
  let formatter = numberFormats.get(digits);
  if (!formatter) {
    formatter = new Intl.NumberFormat("en-US", {minimumFractionDigits: digits, maximumFractionDigits: digits, signDisplay: "negative"});
    numberFormats.set(digits, formatter);
  }
  return formatter.format(value);
}
export const quantity = (value: number | null | undefined) => format(value, 2);
export const score = (value: number) => format(value, 4);
export const percent = (value: number | null, digits = 2) => value === null ? "Unavailable" : `${format(value, digits)}%`;
export const share = (value: number | null, digits = 2) => value === null ? "Unavailable" : percent(value * 100, digits);
export const pp = (value: number) => value !== 0 && Math.abs(value) < .005
  ? `Less than 0.01 pp ${value < 0 ? "decrease" : "increase"}`
  : `${value > 0 ? "+" : ""}${quantity(value)} pp`;
export const money = (value: number) => `${value < 0 ? "−" : ""}BRL ${quantity(Math.abs(value))}`;
export const humanCase = (value: string) => value.replaceAll("_", " ");
