import {lazy, Suspense, use, useState} from "react";
import {caseAsset} from "./evidence";
import {format, plans, quantity, rational, share, stages, type Industrial, type Plan, type Summary} from "./data";
import {DataTable, FactList, Fold, Page, Panel, Select, Stats} from "./ui";

const Gantt = lazy(() => import("./gantt"));
const planOptions = Object.entries(plans) as [Plan, string][];
const components = {changeovers: "Paired changeovers", full_cleanings_including_opening: "Full cleanings including openings", holding: "Inventory holding", backlog: "Backlog"};
const scheduleMeasures: [string, keyof Summary][] = [["Weighted objective", "objective"], ["Lots", "lots"], ["Stage events", "events"], ["Paired product changes", "paired_changeovers"], ["Full cleanings", "cleanings"], ["Processing · stage-min", "processing_min"], ["Setup · stage-min", "setup_min"], ["Cleaning · stage-min", "cleaning_min"], ["Waiting inside makespan · stage-min", "waiting_inside_makespan_min"], ["Latest stage completion · min", "maximum_completion_min"], ["Productive calendar usage · share", "productive_utilization_all_stage_minutes"]];

function Assumptions({data}: {data: Industrial}) {
  return <Panel title="Assumptions and limitations"><p>Both schedules are independently verified modeled counterfactuals using the same published beverage parameters, eligibility and calendars.</p>
    <p>The objective weights have no currency. The sampled restricted search supplies no global lower bound or optimality gap.</p>
    <Fold title="Search restrictions and source"><ul>{data.restrictions.map(text => <li key={text}>{text}</li>)}</ul><FactList items={[
      ["Data version", <a href="https://doi.org/10.17632/j2x3gbskfw.1">{data.data_version}</a>], ["Workbook SHA-256", <code>{data.workbook_sha256}</code>], ["Evidence revision", <code>{data.source_revision}</code>],
    ]}/></Fold></Panel>;
}

function Capacity({data}: {data: Industrial}) {
  const [plan, setPlan] = useState<Plan>("optimized");
  const rows = data.plans[plan].summary.resources;
  return <><Page title="Capacity and Utilization" description="Review the full modeled calendar behind the two feasible plans." domain="industrial"/>
    <Stats items={[{label: "Calendar capacity", value: `${quantity(rational(data.resource_calendar_minutes))} min`, note: "Both pairs and both stages"}, ...planOptions.map(([key, label]) => ({label: `${label} utilization`, value: share(data.plans[key].summary.productive_utilization_all_stage_minutes), note: "Productive minutes divided by full calendar"}))]}/>
    <Panel title="Resource calendar" detail="Capacity remains the denominator even when a resource is idle."><div className="controls"><Select label="Schedule" value={plan} options={planOptions} onChange={setPlan}/></div>
      <DataTable title={`${plans[plan]} · week by resource`} columns={["Week / resource", "Calendar min", "Processing min", "Setup min", "Clean min", "Idle in makespan min", "Latest end min", "Utilization"]}
        rows={rows.map(row => [`W${row.week} · P${row.pair} · ${stages[row.stage]}`, ...[row.calendar_capacity_min, row.processing_min, row.setup_min, row.cleaning_min, row.waiting_inside_makespan_min, row.makespan_min].map(value => quantity(rational(value))), share(row.productive_utilization)])}/>
      <p className="caption">Idle inside makespan covers time before the last event, excluding processing, setup and cleaning.</p>
      <Fold title="Exact resource minutes and utilization"><DataTable title="Archived resource values" columns={["Week / resource", "Calendar min", "Processing min", "Setup min", "Clean min", "Idle in makespan min", "Latest end min", "Utilization share"]}
        rows={rows.map(row => [`W${row.week} · P${row.pair} · ${stages[row.stage]}`, row.calendar_capacity_min, row.processing_min, row.setup_min, row.cleaning_min, row.waiting_inside_makespan_min, row.makespan_min, row.productive_utilization ?? "Unavailable"])}/></Fold>
    </Panel><Assumptions data={data}/></>;
}

function Fulfillment({data}: {data: Industrial}) {
  const [plan, setPlan] = useState<Plan>("optimized");
  const record = data.plans[plan];
  const fields = (row: typeof record.summary.weekly[number]) => [quantity(rational(row.due_liters)), quantity(rational(row.finished_liters)), format(rational(row.ending_stock_packs)), format(rational(row.ending_backlog_packs))];
  return <><Page title="Demand Fulfillment" description="Inspect volume and balances at all four modeled weekly due boundaries." domain="industrial"/>
    <Stats items={[{label: "Demand fulfilled", value: `${quantity(rational(record.summary.due_liters))} L`, note: "Identical due volume in both plans"}, {label: "Weekly ending backlog", value: "0 packs", note: "All four boundaries met in both plans"}]}/>
    <Panel title="Weekly balances"><div className="controls"><Select label="Schedule" value={plan} options={planOptions} onChange={setPlan}/></div><DataTable title="Due and completed volumes" columns={["Week", "Due liters", "Filled liters", "Stock packs", "Backlog packs"]} rows={record.summary.weekly.map(row => [`Week ${row.week}`, ...fields(row)])}/>
    <Fold title="Demand by flavor and week"><DataTable title="Product balances" columns={["Week / flavor", "Due liters", "Filled liters", "Stock packs", "Backlog packs"]} rows={record.ledger.map(row => [`W${row.week} · ${data.products[row.product]}`, ...fields(row)])}/></Fold></Panel></>;
}

function Objective({data}: {data: Industrial}) {
  const b = data.plans.baseline.summary;
  const o = data.plans.optimized.summary;
  const display = (summary: Summary, key: keyof Summary) => {
    if (key === "productive_utilization_all_stage_minutes") return share(summary[key]);
    if (key === "maximum_completion_min") return quantity(summary[key]);
    const value = summary[key];
    return key.endsWith("_min") && typeof value === "string" ? quantity(rational(value)) : format(Number(value));
  };
  return <><Page title="Objective Analysis" description="Compare the original nonmonetary production objective and physical plan measures." domain="industrial"/>
    <Stats items={[{label: "Weighted objective", value: `${b.objective} → ${o.objective}`, note: `${share(data.objective_reduction)} reduction`}, {label: "Paired changeovers", value: `${b.paired_changeovers} → ${o.paired_changeovers}`, note: `${share(data.changeover_reduction)} reduction`}, {label: "Full cleanings", value: `${b.cleanings} → ${o.cleanings}`, note: "Opening cleanings included"}]}/>
    <div className="layout detail-ledgers"><Panel title="Objective contributions"><DataTable title="Original objective units" columns={["Term", "Baseline", "Restricted"]} rows={Object.entries(components).map(([key, label]) => [label, format(rational(b.objective_components[key])), format(rational(o.objective_components[key]))])}/><p className="caption">Setup and cleaning account for the lower objective. Total productive processing time rises slightly.</p></Panel>
    <Panel title="Plan comparison"><DataTable title="Independent verification summary" columns={["Measure", "Baseline", "Restricted"]} rows={scheduleMeasures.map(([label, key]) => [label, display(b,key), display(o,key)])}/>
    <Fold title="Exact verification values"><DataTable title="Archived verification summary" columns={["Measure", "Baseline", "Restricted"]} rows={scheduleMeasures.map(([label, key]) => [label, String(b[key]), String(o[key])])}/></Fold></Panel></div><Assumptions data={data}/></>;
}

export default function IndustrialPage({page}: {page: string}) {
  const data = use(caseAsset("industrial"));
  if (page === "capacity") return <Capacity data={data}/>;
  if (page === "fulfillment") return <Fulfillment data={data}/>;
  if (page === "objective") return <Objective data={data}/>;
  return <><Page title="Production Schedule" description="Compare exact paired-stage event intervals for the four-week G1–7 beverage benchmark." domain="industrial"/>
    <Suspense fallback={<p role="status" className="loading">Loading the schedule…</p>}><Gantt data={data}/></Suspense><Assumptions data={data}/></>;
}
