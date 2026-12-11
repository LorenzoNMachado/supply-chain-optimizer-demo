import {use, useState} from "react";
import {strategyAsset} from "../evidence";
import {LinePlot} from "../charts";
import {sourcing} from "../analysis";
import {format, money, pp, quantity, share, type Policy, type Scenario, type Week} from "../data";
import {DataTable, FactList, Fold, Page, Panel, Segments, Select, Stats} from "../ui";
import {CaseControls, CostBridge, caseOptions, facilityLabel, interval, scenarioLabels} from "./common";

const scenarios = Object.entries(scenarioLabels) as [Scenario, string][];
const effectLabels = {net_option_value: "Net modeled benefit", operating_gain: "Operating cost gain", penalty_gain: "Modeled penalty gain", fill_gain: "Service gain"};
const servicePP = (value: number) => pp(value * 100);

function PairedResults({data}: {data: Awaited<ReturnType<typeof strategyAsset<"overview">>>}) {
  const [scenario, setScenario] = useState<Scenario>("outage");
  const [scope, setScope] = useState<"confirmatory" | "exploratory">("confirmatory");
  const [chosen, setChosen] = useState("long_full");
  const {cost, service, fixed, flexible} = sourcing(data, scenario);
  return <Panel title="Paired strategy comparisons" detail="Fixed and flexible policies share the same released information and protection assumptions">
    <Segments label="Evidence scope" value={scope} options={[["confirmatory", "Confirmatory"], ["exploratory", "Exploratory"]]} onChange={setScope}/>
    {scope === "exploratory" ? <><Select label="Exploratory scenario" value={chosen} options={caseOptions} onChange={setChosen}/>
      <DataTable title="Eight paired development episodes" columns={["Effect", "Mean", "95% descriptive interval", "Pairs"]} rows={data.summary.filter(row => row.case === chosen && Object.hasOwn(effectLabels, row.metric)).map(row => {
        const display = row.metric === "fill_gain" ? servicePP : money;
        return [effectLabels[row.metric as keyof typeof effectLabels], display(row.mean), interval(row.lower, row.upper, display), format(row.n)];
      })}/></> : <>
      <Segments label="Confirmatory scenario" value={scenario} options={scenarios} onChange={setScenario}/><div className="layout ledger-pair"><div><CostBridge fixed={fixed} flexible={flexible} money={money}/>
      <DataTable title="Cost and service by policy" columns={["Policy", "Operating cost", "Shortage penalty", "Total modeled cost", "Fill rate"]} rows={[fixed,flexible].map((row, index) => [index ? "Flexible" : "Fixed", money(row.realized_operating_cost), money(row.lost_sales_penalty), money(row.total_realized_modeled_cost), share(row.fill_rate)])}/></div>
      <FactList items={[["Paired episodes", format(cost.n)], ["Modeled cost reduction", share(-cost.mean_relative_effect)], ["Operating cost reduction", money(fixed.realized_operating_cost - flexible.realized_operating_cost)], ["Penalty reduction", money(fixed.lost_sales_penalty - flexible.lost_sales_penalty)], ["95% cost reduction interval", interval(-cost.upper,-cost.lower,money)], ["Fill rate change", servicePP(service.mean)], ["95% fill-rate interval", interval(service.lower,service.upper,servicePP)]]}/></div>
      <Fold title="Both confirmatory scenarios"><DataTable title="Simultaneous intervals" columns={["Scenario", "Cost reduction", "Mean reduction", "95% cost interval", "Fill gain", "95% fill interval"]} rows={scenarios.map(([key, name]) => {
        const paired = sourcing(data,key); return [name, share(-paired.cost.mean_relative_effect), money(-paired.cost.mean), interval(-paired.cost.upper,-paired.cost.lower,money), servicePP(paired.service.mean), interval(paired.service.lower,paired.service.upper,servicePP)];
      })}/></Fold></>}
  </Panel>;
}

export default function DisruptionPage() {
  const data = use(strategyAsset("overview")), network = use(strategyAsset("network")), development = use(strategyAsset("development"));
  const [caseId, setCase] = useState("long_full"), [policy, setPolicy] = useState<Policy>("flexible");
  const [facility, setFacility] = useState("plant:1"), [week, setWeek] = useState("9");
  const [kind, id] = facility.split(":") as ["plant" | "dc", string];
  const dc = kind === "dc";
  const region = network[caseId][policy], item = data.cases.find(row => row.name === caseId)!;
  const location = region[kind].find(row => row.id === id)!;
  const rows = region[dc ? "week_dc" : "week_plant"].filter(row => row.id.split("-")[1] === id).sort((a,b) => parseInt(a.id) - parseInt(b.id));
  const curves: [keyof Omit<Week,"id">, string][] = dc ? [["closing_stock", "Closing inventory"], ["lost_sales_units", "Lost units"]] : [["available_hours", "Hours available"], ["used_hours", "Hours used"]];
  const band: [number,number] | undefined = item.loss ? [data.events.start_week - 1, data.events.start_week + item.duration - 2] : undefined;
  const episodes = development.filter(row => row.case === caseId && row.policy === policy);
  const hours = (key: "committed_hours" | "released_reserve_hours" | "used_reserve_hours") => `${quantity(episodes.reduce((sum,row) => sum + row[key],0) / episodes.length)} h`;
  const selected = rows[Number(week) - 1];
  const extra: [string,string][] = dc ? [["Demand", quantity(selected.demand_units)], ["Pre-demand stock", quantity(selected.pre_demand_stock)], ["Storage limit", quantity(selected.storage_limit)]] : [];
  return <><Page title="Disruption Analysis" description="Track archived capacity, reserve and service changes across the 24-week simulation." domain="strategy"/>
    <div className="controls"><CaseControls caseId={caseId} policy={policy} setCase={setCase} setPolicy={setPolicy}/><Select label="Facility" value={facility} options={(["plant","dc"] as const).flatMap(key => region[key].map(row => [`${key}:${row.id}`, facilityLabel(key,row.id)] as const))} onChange={setFacility}/></div>
    <Stats items={[{label: dc ? "Facility fill rate" : "Capacity utilization", value: share("fill_rate" in location ? location.fill_rate : location.capacity_utilization), note: facilityLabel(kind,id)}, {label:"Reserve committed",value:hours("committed_hours"), note:"Across 24 weeks"}, {label:"Reserve released",value:hours("released_reserve_hours"), note:"During the disruption"}, {label:"Reserve used",value:hours("used_reserve_hours"), note:"Above nominal capacity"}]}/>
    <div className="layout inspect"><Panel title={dc ? "Inventory and shortage" : "Capacity and activity"} detail={`${facilityLabel(kind,id)} · eight matched development episodes`}>
      <LinePlot name="Weekly disruption timeline" labels={rows.map((_,i)=>`W${i+1}`)} unit={dc ? "Units" : "Machine-hours"} zero selected={Number(week)-1} onSelect={index=>setWeek(String(index+1))} band={band} height={230}
        lines={curves.map(([key, name],i)=>({name, className:i ? "treatment" : "comparison",values:rows.map(row=>row[key]??null)}))}/>
      <Fold title="Weekly facility data"><DataTable title="Archived weekly values" columns={["Week", ...curves.map(x=>x[1]), ...(dc ? ["Pre-demand stock", "Storage limit", "Demand"] : [])]} rows={rows.map((row,i)=>[`Week ${i+1}`, ...curves.map(([key])=>quantity(row[key])), ...(dc ? [quantity(row.pre_demand_stock),quantity(row.storage_limit),quantity(row.demand_units)] : [])])}/></Fold>
    </Panel><Panel title="Event and week inspector"><p>{band ? `${share(item.loss)} capacity reduction at Plant ${data.events.closure_plant} · weeks ${band[0]+1}–${band[1]+1}.` : "No capacity reduction in this scenario."}</p>
      <p className="caption">Each affected week is announced at decision time. Reserve is associated with Plant {data.events.reserve_plant}.</p>
      <Select label="Inspect week" value={week} options={rows.map((_,i)=>[String(i+1),`Week ${i+1}`])} onChange={setWeek}/><FactList items={[...curves.map(([key,label]):[string,string]=>[label,quantity(selected[key])]),...extra]}/></Panel></div>
    <PairedResults data={data}/>
  </>;
}
