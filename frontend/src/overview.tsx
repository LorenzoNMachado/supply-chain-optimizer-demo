import {use, useState} from "react";
import {portfolio} from "./evidence";
import {sourcing} from "./analysis";
import {format, money, percent, pp, rational, share, type Scenario} from "./data";
import Gantt from "./gantt";
import {ForecastChart, stockHistory} from "./forecast-chart";
import {Badge, Drill, FactList, Page, Panel, Segments, Stats, type Domain} from "./ui";

const sources: [Domain, string][] = [["industrial", "Published beverage production parameters"], ["predictive", "Frozen FreshRetailNet-50K evaluation"], ["strategy", "Paired sourcing-policy simulation"]];

export default function Overview() {
  const [industrial, predictive, strategy] = use(portfolio());
  const [scenario, setScenario] = useState<Scenario>("outage");
  const outcome = sourcing(strategy, scenario);
  const outage = sourcing(strategy, "outage");
  const b = industrial.plans.baseline.summary, o = industrial.plans.optimized.summary;
  const score = predictive.result.metrics.all[stockHistory].raw;
  const maxCost = Math.max(outcome.fixed.total_realized_modeled_cost, outcome.flexible.total_realized_modeled_cost);
  return <div className="overview">
    <Page title="Executive Overview" description="Compare archived results across three independent production, forecasting and sourcing studies."/>
    <Stats items={[
      {label: "Scheduling objective", value: `−${share(industrial.objective_reduction)}`, note: `${b.objective} → ${o.objective} weighted units`},
      {label: "Demand fulfilled", value: `${format(rational(o.due_liters) / 1e6, 2)}M L`, note: "Four due weeks · zero backlog"},
      {label: "Forecast error", value: percent(score.wape_pct), note: `WAPE · ${format(score.n)} matched targets`},
      {label: "Modeled outage cost", value: share(outage.cost.mean_relative_effect), note: `Fill rate ${pp(100 * outage.service.mean)}`},
    ]}/>
    <div className="layout asymmetric">
      <Panel title="Production scheduling" detail="G1–7 beverage case · paired-stage schedule excerpt" domain="industrial" action={<Drill to="schedule">Inspect production schedule</Drill>}>
        <Gantt data={industrial} compact/><p className="caption"><strong>{share(industrial.changeover_reduction)} fewer paired changeovers</strong> · {b.paired_changeovers} → {o.paired_changeovers}</p>
      </Panel>
      <Panel title="Forecast performance" detail="FreshRetailNet-50K · matched next-day targets" domain="predictive" action={<Drill to="performance">Review forecast evaluation</Drill>}>
        <ForecastChart data={predictive} compact/><p className="caption"><strong>{format(predictive.result.primary_wape_improvement_pp, 2)} pp lower pooled WAPE</strong> · {format(predictive.series)} store–product series</p>
      </Panel>
    </div>
    <div className="layout asymmetric">
      <Panel title="Disruption and sourcing" detail="Paired fixed and flexible sourcing policies" domain="strategy" action={<Drill to="disruption">Investigate disruption</Drill>}>
        <Segments label="Sourcing scenario" value={scenario} options={[["normal", "Normal operations"], ["outage", "Factory outage"]]} onChange={setScenario}/>
        <div className="outage" aria-live="polite" data-testid="sourcing-overview"><div><h3>Mean modeled total cost</h3>
          {([outcome.fixed, outcome.flexible] as const).map((row, index) => <div key={row.variant} className="bar-row"><span>{index ? "Flexible" : "Fixed"}</span><span className="bar-track" aria-hidden="true"><i className={index ? "flex" : "comparison"} style={{width: `${100 * row.total_realized_modeled_cost / maxCost}%`}}/></span><strong>{money(row.total_realized_modeled_cost)}</strong></div>)}</div>
          <FactList items={[["Fill rate", `${share(outcome.fixed.fill_rate)} → ${share(outcome.flexible.fill_rate)}`], ["Paired episodes", format(outcome.cost.n)]]}/></div>
      </Panel>
      <Panel title="Evidence sources" detail="Three independent domains" action={<Drill to="evidence">Review provenance</Drill>}>
        <ul className="evidence-list">{sources.map(([domain, caption]) => <li key={domain}><Badge domain={domain}/><small>{caption}</small></li>)}</ul>
      </Panel>
    </div>
  </div>;
}
