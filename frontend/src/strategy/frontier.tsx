import {use, useState} from "react";
import {frontier} from "../analysis";
import {short, usePlotWidth} from "../charts";
import {money, quantity, share, type FrontierPoint, type Policy} from "../data";
import {strategyAsset} from "../evidence";
import {DataTable, FactList, Legend, Page, Panel, Select} from "../ui";
import {frontierKey, indexed, policyLabels, stockLabels} from "./common";

const label = (row: FrontierPoint) => `${policyLabels[row.policy]} · ${indexed(stockLabels,row.case)}`;

function Scatter({all, rows, selected, choose}: {all: FrontierPoint[]; rows: FrontierPoint[]; selected: string; choose: (key: string)=>void}) {
  const [ref,width] = usePlotWidth();
  const height = 260,left = 47,right = width-23,top = 22,bottom = height-41;
  const lowCost = Math.floor(Math.min(...all.map(row=>row.operating_with_options))/50000)*50000;
  const highCost = Math.ceil(Math.max(...all.map(row=>row.operating_with_options))/50000)*50000;
  const lowFill = Math.floor(Math.min(...all.map(row=>row.fill_rate))*100)/100;
  const highFill = Math.ceil(Math.max(...all.map(row=>row.fill_rate))*100)/100;
  const x = (value:number)=>left+(value-lowCost)/(highCost-lowCost)*(right-left);
  const y = (value:number)=>bottom-(value-lowFill)/(highFill-lowFill)*(bottom-top);
  return <div ref={ref} className="plot"><svg aria-hidden="true" viewBox={`0 0 ${width} ${height}`} width="100%" height={height}>
    <text x="0" y="13" className="axis-title">Fill rate</text><text x={width/2} y={height-5} textAnchor="middle" className="axis-title">Operating cost with options · BRL</text>
    {Array.from({length:5},(_,i)=>lowFill+(highFill-lowFill)*i/4).map(value=><g key={value}><line className="grid-line" x1={left} x2={right} y1={y(value)} y2={y(value)}/><text x={left-7} y={y(value)+4} textAnchor="end">{share(value,0)}</text></g>)}
    {Array.from({length:4},(_,i)=>lowCost+(highCost-lowCost)*i/3).map(value=><g key={value}><line className="grid-line" x1={x(value)} x2={x(value)} y1={top} y2={bottom}/><text x={x(value)} y={bottom+18} textAnchor="middle">{short(value)}</text></g>)}
    {rows.map(row=><g key={frontierKey(row)} className={`diagram-action ${row.policy==="fixed" ? "comparison" : "flex"}`} onClick={()=>choose(frontierKey(row))}>
      <circle cx={x(row.operating_with_options)} cy={y(row.fill_rate)} r="14" fill="transparent"/>
      <circle className={`frontier-dot ${row.nondominated ? "efficient" : ""} ${selected===frontierKey(row) ? "chosen" : ""}`} cx={x(row.operating_with_options)} cy={y(row.fill_rate)} r="7"><title>{label(row)} · {money(row.operating_with_options)} · {share(row.fill_rate)}</title></circle>
    </g>)}
  </svg></div>;
}

export default function FrontierPage() {
  const overview = use(strategyAsset("overview"));
  const [policy,setPolicy] = useState<Policy|"both">("both"), [stock,setStock] = useState("all"), [point,setPoint] = useState("");
  const rows = frontier(overview.frontier,policy,stock);
  const selected = rows.find(row=>frontierKey(row)===point) ?? rows.find(row=>row.nondominated) ?? rows[0];
  return <><Page title="Cost-Service Frontier" description="Compare evaluated sourcing and inventory-protection policies for the four-week synthetic outage." domain="strategy"/>
    <div className="controls"><Select label="Policies" value={policy} options={[["both","Fixed and flexible"],["fixed","Fixed"],["flexible","Flexible"]]} onChange={setPolicy}/><Select label="Stock protection" value={stock} options={[["all","All stock levels"],...Object.entries(stockLabels)]} onChange={setStock}/></div>
    <div className="layout inspect"><Panel title="Operating cost versus fill rate" detail="Mean per episode · eight matched development episodes">
    <Legend items={[["comparison-fill","Fixed sourcing"],["flex","Flexible sourcing"],["unfilled","Dominated"]]}/><Scatter all={overview.frontier} rows={rows} selected={frontierKey(selected)} choose={setPoint}/>
    <p className="caption">Filled points are nondominated in the complete six-point set. The two axes retain the same scale when filters change.</p></Panel>
    <Panel title="Policy inspector"><Select label="Inspect a policy" value={frontierKey(selected)} options={rows.map(row=>[frontierKey(row),label(row)])} onChange={setPoint}/>
    <FactList items={[["Frontier status",selected.nondominated ? "Nondominated" : "Dominated"],["Operating cost",money(selected.operating_with_options)],["Fill rate",share(selected.fill_rate)],["Mean inventory",quantity(selected.average_inventory)],["Lost units",quantity(selected.lost_sales_units)],["Shortage penalty",money(selected.modeled_penalty)]]}/></Panel></div>
    <Panel title="Evaluated policy ledger"><DataTable title="Cost, fill and inventory" columns={["Policy / protection","Operating cost","Fill rate","Average stock","Lost units","Status"]} rows={rows.map(row=>[label(row),money(row.operating_with_options),share(row.fill_rate),quantity(row.average_inventory),quantity(row.lost_sales_units),row.nondominated ? "Nondominated" : "Dominated"])}/></Panel></>;
}
