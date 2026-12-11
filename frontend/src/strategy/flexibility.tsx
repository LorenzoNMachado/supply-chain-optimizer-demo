import {use, useState} from "react";
import {match, role} from "../../../dashboard/model.js";
import {pricing} from "../analysis";
import {usePlotWidth, short} from "../charts";
import {format, money, pp, quantity, type Episode, type Price, type Standby, type StrategySummary} from "../data";
import {strategyAsset} from "../evidence";
import {DataTable, FactList, Fold, Page, Panel, Select, Stats} from "../ui";
import {caseOptions, cases, indexed, policyLabels} from "./common";

const modes = [["reserve", "Reserve vs same callable lanes"], ["choice", "Scenario vs fixed sourcing"], ["ablation", "Full network vs one lane removed"], ["combined", "Routes and reserve vs fixed"]] as const;
const assumptions = {
  valuation: {label: "Lost-sales valuation multiplier", axis: "Lost-sales multiplier", max: 4, step: .05, activity: ""},
  qualification: {label: "Qualification per lane (BRL)", axis: "BRL / qualified lane", max: 500000, step: 1, activity: "lanes"},
  freight: {label: "Freight premium per unit (BRL)", axis: "BRL / alternate unit", max: 100, step: 1, activity: "units"},
  reserve: {label: "Standby per committed hour (BRL)", axis: "BRL / committed hour", max: 250, step: .01, activity: "hours"},
};
const priceKeys = Object.keys(assumptions) as (keyof Price)[];
const axisOptions = priceKeys.map(key => [key, assumptions[key].label] as const);
type Draft = Record<keyof Price, string>;

function Curve({from, to, current, price, end, crossing, unit}: {from: number; to: number; current: number; price: number; end: number; crossing: number | null; unit: string}) {
  const [ref, width] = usePlotWidth();
  const height = 205, left = 51, right = width - 29, top = 22, bottom = height - 39;
  const low = Math.min(0, from, to), high = Math.max(low + 1, 0, from, to);
  const x = (value: number) => left + value / end * (right - left);
  const y = (value: number) => bottom - (value - low) / (high - low) * (bottom - top);
  return <div className="plot" ref={ref}><svg role="img" aria-label="Net modeled benefit by selected price" viewBox={`0 0 ${width} ${height}`} height={height} width="100%">
    <text x="0" y="13" className="axis-title">Net benefit · BRL</text>
    {Array.from({length: 4}, (_, index) => low + (high - low) * index / 3).map(value => <g key={value}><line className="grid-line" x1={left} x2={right} y1={y(value)} y2={y(value)}/><text x={left - 7} y={y(value) + 4} textAnchor="end">{short(value)}</text></g>)}
    {Array.from({length: 4}, (_, index) => index * end / 3).map(value => <text key={value} x={x(value)} y={bottom + 15} textAnchor="middle">{format(value, end < 5 ? 1 : 0)}</text>)}
    <text x={width/2} y={height-5} textAnchor="middle" className="axis-title">{unit}</text>
    <line className="selected-line" x1={left} x2={right} y1={y(0)} y2={y(0)}/>
    <g className="treatment"><line className="series" x1={left} x2={right} y1={y(from)} y2={y(to)}/>{price <= end ? <circle className="point" cx={x(price)} cy={y(current)} r="5"><title>Current price · {money(current)}</title></circle> : null}</g>
    {crossing !== null && crossing <= end ? <circle className="zero-point" cx={x(crossing)} cy={y(0)} r="4"><title>Zero benefit · {quantity(crossing)}</title></circle> : null}
  </svg></div>;
}

function Valuation({rows, mode, caseId, prices, axis, setAxis}: {rows: Episode[]; mode: string; caseId: string; prices: Price | null; axis: keyof Price; setAxis: (value: keyof Price) => void}) {
  if (!prices) return <p role="status" className="empty">Enter a value inside the labeled range for every assumption.</p>;
  const result = pricing(rows, mode, caseId, prices);
  if (!result || result.benefit === null || result.fill === null) return <p className="empty" role="status">This comparison has no complete set of matched outcomes.</p>;
  const paired = match(rows, role(mode, caseId)) as {left: Episode; right: Episode}[];
  const mean = (get: (left: Episode, right: Episode) => number) => paired.reduce((sum,{left,right}) => sum + get(left,right),0) / paired.length;
  const operating = mean((l,r) => l.realized_operating_cost - l.premium_cost - r.realized_operating_cost + r.premium_cost);
  const penalty = mean((l,r) => prices.valuation * (l.lost_sales_penalty - r.lost_sales_penalty));
  const {max, axis: unit} = assumptions[axis];
  const benefit = (value: number) => pricing(rows,mode,caseId,{...prices,[axis]:value})!.benefit!;
  const from = benefit(0), full = benefit(max);
  const crossing = from === full ? null : max * from / (from - full);
  const inside = crossing !== null && crossing >= 0 && crossing <= max;
  const price = prices[axis];
  const end = Math.min(max, Math.max(max * .15, price * 1.15, inside ? crossing * 1.2 : 0));
  const to = benefit(end), current = benefit(price);
  const breakEven = Object.entries(result.breakEven).map(([key, value]) => {
    const field = assumptions[key as keyof Price];
    return [field.label, value.pooled === null ? "Unavailable" : money(value.pooled), value.mean === null ? "Unavailable" : money(value.mean), `${quantity(value.denominator)} ${field.activity}`, `${value.covered} of ${result.rows.length}`];
  });
  return <div className="stack"><Panel title="Modeled decision value" detail="Treatment minus baseline for fill rate · fixed-action revaluation">
    <Stats items={[{label:"Pre-charge benefit",value:money(operating+penalty)}, {label:"Net modeled benefit",value:<span data-testid="net-benefit" data-value={result.benefit}>{money(result.benefit)}</span>,tone:result.benefit < 0 ? "negative":"positive"}, {label:"Fill-rate change",value:pp(result.fill*100)}]}/>
    <FactList items={[["Operating reduction before option charges",money(operating)], ["Revalued shortage penalty reduction",money(penalty)], ["Net added option charges",money(operating+penalty-result.benefit)]]}/></Panel>
    <Panel title="Price sensitivity" detail="One variable changes while the other prices and archived dispatch stay fixed">
      <Select label="Vary one assumption" value={axis} options={axisOptions} onChange={setAxis}/>
      <Curve {...{from,to,current,price,end,unit}} crossing={inside ? crossing : null}/><p className="caption">{inside ? `Zero benefit at ${quantity(crossing)} ${unit}.` : from===full ? "Varying this assumption leaves the paired cost difference unchanged." : "Zero benefit falls outside the price range."}</p>
      <Fold title="Sensitivity values"><DataTable title="Evaluations on the displayed scale" columns={["Evaluation", "Assumption", "Net benefit"]} rows={[["Zero price",quantity(0),money(from)],["Current price",quantity(price),money(current)],["Displayed limit",quantity(end),money(to)],["Zero-benefit price",inside ? quantity(crossing) : "Unavailable",inside ? money(0) : "Unavailable"]]}/></Fold>
    </Panel>
    <Panel title="Break-even by charge"><DataTable title="Fixed-action thresholds" columns={["Charge", "Pooled price", "Mean of block ratios", "Added activity", "Positive blocks"]} rows={breakEven}/>
      <Fold title="Revalued paired episodes"><DataTable title="Charge and reserve denominators" columns={["Realization", "Net benefit", "Added lanes", "Added units", "Committed h", "Released h", "Used h"]} rows={result.rows.map(row => [row.index,money(row.benefit),quantity(row.qualification),quantity(row.freight),quantity(row.reserve),quantity(row.released),quantity(row.used)])}/></Fold></Panel></div>;
}

function Archived({data, rows}: {data: StrategySummary; rows: Episode[]}) {
  const {incremental_reserve: reserve, combined_routes_and_reserve: combined} = data.standby.comparisons;
  const hours = (scenario: Standby) => quantity(scenario.blocks.reduce((sum,row) => sum + row.committed_hours,0));
  const results = ["long_full", "long_premium"].map((caseId,index) => {
    const pairs = match(rows,role("choice",caseId)) as {left: Episode; right: Episode}[];
    const mean = (get: (l: Episode,r: Episode) => number) => pairs.reduce((sum,{left,right})=>sum+get(left,right),0)/pairs.length;
    return [money(index ? 35 : 0),money(mean((l,r)=>l.total_with_options-r.total_with_options)),money(mean((l,r)=>l.operating_with_options-r.operating_with_options+.5*(l.lost_sales_penalty-r.lost_sales_penalty)))];
  });
  return <div className="layout detail-ledgers"><Panel title="Published standby break-even" detail="Verified values at the archived valuation"><DataTable title="BRL per committed hour" columns={["Comparison", "Mean of block ratios", "Pooled threshold", "Pooled hours"]} rows={[["Incremental reserve",money(reserve.mean_of_ratios_brl_per_hour),money(reserve.ratio_of_totals_brl_per_hour),hours(reserve)],["Routes and reserve",money(combined.mean_of_ratios_brl_per_hour),money(combined.ratio_of_totals_brl_per_hour),hours(combined)]]}/>
    <Fold title="Original price denominators"><DataTable title="Frozen reserve and combined actions" columns={["Realization", "Committed h", "Released h", "Used h", "Reserve gross", "Combined gross"]} rows={reserve.blocks.map((row,i)=>[row.index,quantity(row.committed_hours),quantity(row.released_hours),quantity(row.used_hours),money(row.gross_benefit),money(combined.blocks[i].gross_benefit)])}/></Fold></Panel>
    <Panel title="Archived reoptimization" detail="Two freight premiums were solved offline"><DataTable title="Fixed minus flexible" columns={["Tested premium", "Original benefit", "Half valuation of saved actions"]} rows={results}/><p className="caption">The half-valuation column revalues saved dispatch. Intermediate dispatch is untested.</p></Panel></div>;
}

export default function FlexibilityPage() {
  const data = use(strategyAsset("overview")), rows = use(strategyAsset("development"));
  const [mode,setMode] = useState<string>("reserve"), [caseId,setCase] = useState("long_full"), [axis,setAxis] = useState<keyof Price>("reserve");
  const [overrides,setOverrides] = useState<Record<string,Draft>>({});
  const roles = role(mode,caseId);
  const key = `${mode}/${roles.baseCase}/${roles.treatmentCase}`;
  const base = data.cases.find(row=>row.name===roles.treatmentCase)!;
  const draft = overrides[key] ?? {valuation:String(base.penalty),qualification:String(base.qualification),freight:String(base.premium),reserve:String(base.reserve_price)};
  const valid = priceKeys.every(field => draft[field].trim() !== "" && Number.isFinite(Number(draft[field])) && Number(draft[field]) >= 0 && Number(draft[field]) <= assumptions[field].max);
  const prices = valid ? Object.fromEntries(priceKeys.map(field=>[field,Number(draft[field])])) as Price : null;
  return <><Page title="Flexibility and Break-even" description="Reprice archived alternate routes and reserve commitments under commercial assumptions." domain="strategy"/>
    <div className="layout reverse"><div className="stack"><Panel title="Economic assumptions" detail="Five controls apply to the same eight matched outcomes"><div className="price-fields">
      <Select label="Comparison" value={mode} options={modes} onChange={setMode}/>{mode === "choice" ? <Select label="Scenario" value={caseId} options={caseOptions} onChange={setCase}/> : null}
      {priceKeys.map(field => <label className="field" key={field}><span>{assumptions[field].label}</span><input type="number" min="0" max={assumptions[field].max} step={assumptions[field].step} required value={draft[field]} onChange={event=>setOverrides({...overrides,[key]:{...draft,[field]:event.target.value}})}/></label>)}
      <button type="button" className="button" onClick={()=>setOverrides(previous=>Object.fromEntries(Object.entries(previous).filter(([item])=>item!==key)))}>Restore archived prices</button></div>
      <p className="caption">Quantities, dispatch and service use the original frozen actions.</p></Panel>
      <Panel title="Comparison basis"><FactList items={[["Baseline",`${indexed(cases,roles.baseCase)} · ${indexed(policyLabels,roles.basePolicy)}`],["Treatment",`${indexed(cases,roles.treatmentCase)} · ${indexed(policyLabels,roles.treatmentPolicy)}`]]}/></Panel></div>
    <Valuation rows={rows} mode={mode} caseId={caseId} prices={prices} axis={axis} setAxis={setAxis}/></div><Archived data={data} rows={rows}/></>;
}
