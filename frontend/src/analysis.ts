import {match, revalue, role} from "../../dashboard/model.js";
import type {Episode, FrontierPoint, Industrial, Interval, Plan, Policy, Price, Scenario, StrategySummary} from "./data.ts";

export function scheduleEvents(data: Industrial, plan: Plan, week: number, pair = 0, stage = 0, product: number | null = null) {
  return data.plans[plan].events.filter(event => event[0] === week && (!pair || event[1] === pair) &&
    (!stage || event[2] === stage) && (product === null || event[4] === product || event[3] === "clean"));
}

export function pairedLot(events: Interval[], selected: Interval) {
  return selected[5] === null ? [selected] : events.filter(row => row[5] === selected[5]).sort((a, b) => a[2] - b[2]);
}

export function sourcing(data: StrategySummary, scenario: Scenario) {
  const cost = data.primary.find(row => row.scenario === scenario && row.contrast === "C1-B1" && row.metric === "total_realized_modeled_cost")!;
  const service = data.primary.find(row => row.scenario === scenario && row.contrast === "C1-B1" && row.metric === "fill_rate")!;
  const fixed = data.means.find(row => row.scenario === scenario && row.variant === "B1")!;
  const flexible = data.means.find(row => row.scenario === scenario && row.variant === "C1")!;
  return {cost, service, fixed, flexible};
}

export const frontier = (rows: FrontierPoint[], policy: Policy | "both", stock: string) =>
  rows.filter(row => (policy === "both" || row.policy === policy) && (stock === "all" || row.case === stock));

type RepricedRow = {index: number; benefit: number; fill: number; qualification: number; freight: number; reserve: number; released: number; used: number};
type Threshold = {pooled: number | null; mean: number | null; denominator: number; covered: number};
export type ValuationResult = {rows: RepricedRow[]; benefit: number; fill: number; breakEven: Record<"qualification" | "freight" | "reserve", Threshold>};

export function pricing(rows: Episode[], mode: string, caseId: string, prices: Price): ValuationResult | null {
  const result = revalue(match(rows, role(mode, caseId)), prices);
  return result && result.benefit !== null && result.fill !== null ? result as ValuationResult : null;
}
