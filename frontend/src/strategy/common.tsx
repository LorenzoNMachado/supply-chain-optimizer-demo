import {cases, policyLabels, scenarioLabels, stockLabels} from "../../../dashboard/model.js";
import type {Policy} from "../data";
import {Legend, Select} from "../ui";

export {cases, policyLabels, scenarioLabels, stockLabels};
export const caseOptions = Object.entries(cases);
export const policyOptions = [["fixed", "Fixed sourcing"], ["flexible", "Flexible sourcing"]] as const;
export const facilityLabel = (kind: string, id: string) => `${kind === "plant" ? "Plant" : "DC"} ${id}`;
export const laneLabel = (id: string) => {const [plant, dc] = id.split("-"); return `Plant ${plant} → DC ${dc}`;};
export const laneClass = (value: string | undefined) => value === "incumbent" ? "Incumbent" : value === "alternative" ? "Alternative" : "Outside selected policy";
export const frontierKey = (row: {case: string; policy: Policy}) => `${row.policy}-${row.case}`;
export const indexed = <T,>(record: Record<string, T>, key: string) => record[key];
export const interval = (low: number, high: number, display: (value: number) => string) => `${display(low)} to ${display(high)}`;

export function CaseControls({caseId, policy, setCase, setPolicy}: {caseId: string; policy: Policy; setCase: (value: string) => void; setPolicy: (value: Policy) => void}) {
  return <><Select label="Scenario" value={caseId} options={caseOptions} onChange={setCase}/><Select label="Sourcing policy" value={policy} options={policyOptions} onChange={setPolicy}/></>;
}

export function CostBridge({fixed, flexible, money}: {fixed: {realized_operating_cost: number; lost_sales_penalty: number; total_realized_modeled_cost: number}; flexible: typeof fixed; money: (value: number) => string}) {
  const max = Math.max(fixed.total_realized_modeled_cost, flexible.total_realized_modeled_cost);
  return <div><Legend items={[["comparison-fill", "Operating cost"], ["flex", "Modeled shortage penalty"]]}/>{[fixed, flexible].map((row, index) =>
    <div className="bar-row" key={index}><span>{index ? "Flexible" : "Fixed"}</span><span className="bar-track" aria-hidden="true"><i className="comparison" style={{width:`${100 * row.realized_operating_cost / max}%`}}/><i className="flex" style={{width:`${100 * row.lost_sales_penalty / max}%`}}/></span><strong>{money(row.total_realized_modeled_cost)}</strong></div>)}</div>;
}
