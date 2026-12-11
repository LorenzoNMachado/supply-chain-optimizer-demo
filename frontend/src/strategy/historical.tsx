import {use, useState} from "react";
import {strategyAsset} from "../evidence";
import {format,money,score,share,type Scenario} from "../data";
import {DataTable,FactList,Page,Panel,Select,Stats} from "../ui";
import {scenarioLabels} from "./common";

const labels: Record<string,string> = {naive:"Naive",moving_average_8:"Moving average · 8 weeks","exponential_smoothing_0.3":"Exponential smoothing · α=.3"};
const title = (method: string) => labels[method] ?? method;

export default function HistoricalPage() {
  const data = use(strategyAsset("historical"));
  const [window,setWindow] = useState("test"), [scenario,setScenario] = useState<Scenario>("normal"), [policy,setPolicy] = useState("C1");
  const [lead,setLead] = useState("1"), [method,setMethod] = useState("all");
  const rows = data.economics.filter(row=>row.partition===window && row.scenario===scenario && row.variant===policy);
  const byCost = rows.toSorted((a,b)=>a.total_realized_modeled_cost-b.total_realized_modeled_cost);
  const byError = rows.toSorted((a,b)=>a.forecast_wape-b.forecast_wape);
  const scores = data.scores.filter(row=>String(row.lead) === lead && (method === "all" || row.method === method)).toSorted((a,b)=>a.wape-b.wape);
  return <><Page title="Historical Forecasting" description="Compare archived forecast errors with simulated planning cost and service on the weekly sales proxy." domain="historical"/>
    <div className="controls"><Select label="Replay window" value={window} options={[["test","Test"],["validation","Validation"]]} onChange={setWindow}/>
    <Select label="Scenario" value={scenario} options={Object.entries(scenarioLabels) as [Scenario,string][]} onChange={setScenario}/>
    <Select label="Replay policy" value={policy} options={[["C1","Flexible MILP"],["B1","Fixed MILP"],["A1","Protected heuristic"]]} onChange={setPolicy}/></div>
    <Stats items={[
      {label:"Lowest modeled cost",value:byCost[0] ? money(byCost[0].total_realized_modeled_cost) : "Unavailable",note:byCost[0] ? title(byCost[0].method) : undefined},
      {label:"Lowest replay WAPE",value:byError[0] ? share(byError[0].forecast_wape) : "Unavailable",note:byError[0] ? title(byError[0].method) : undefined},
      {label:"Forecasts compared",value:format(rows.length),note:`${data.coverage[window]} weeks · ${data.windows[window].join(" to ")}`},
    ]}/>
    <Panel title="Economic and service outcomes"><DataTable title="Historical replay" columns={["Forecast","Cost rank","WAPE rank","WAPE","MAE","Operating cost","Modeled penalty","Modeled total","Fill rate"]} rows={byCost.map((row,i)=>[title(row.method),i+1,byError.indexOf(row)+1,share(row.forecast_wape),score(row.forecast_mae),money(row.realized_operating_cost),money(row.lost_sales_penalty),money(row.total_realized_modeled_cost),share(row.fill_rate)])}/><p className="caption">Non-primary forecasts were evaluated with flexible sourcing. Ranks apply to the selected replay conditions.</p></Panel>
    <div className="layout"><Panel title="Observed-sales test scores" detail="Held-out weekly accuracy"><div className="controls">
      <Select label="Forecast lead" value={lead} options={[...new Set(data.scores.map(row=>row.lead))].sort((a,b)=>a-b).map(value=>[String(value),`${value} ${value===1 ? "week" : "weeks"}`])} onChange={setLead}/>
      <Select label="Forecast method" value={method} options={[["all","All methods"],...[...new Set(data.scores.map(row=>row.method))].map(value=>[value,title(value)] as const)]} onChange={setMethod}/></div>
      <DataTable title="Archived test accuracy" columns={["Forecast","WAPE","MAE"]} rows={scores.map(row=>[title(row.method),share(row.wape),score(row.mae)])}/></Panel>
    <Panel title="Coverage and interpretation"><FactList items={[["Training",`${data.coverage.train} weeks`],["Validation",`${data.coverage.validation} weeks`],["Test",`${data.coverage.test} weeks`],["Unobserved weeks",data.missing.join(" and ")]]}/>
      <p>A single correlated historical path uses weekly recorded sales as a proxy. Unobserved demand is unknown and the network and economics are simulated.</p><p>Adapted from <a href="https://doi.org/10.24432/C5CG6D">Daqing Chen’s Online Retail II</a> under <a href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a>.</p></Panel></div></>;
}
