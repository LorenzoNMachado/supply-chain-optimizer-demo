import {use, useState} from "react";
import {strategyAsset} from "../evidence";
import {format, money, quantity, share, type Lane, type Policy, type Region} from "../data";
import {usePlotWidth} from "../charts";
import {DataTable, FactList, Fold, Legend, Page, Panel, Select, Stats} from "../ui";
import {CaseControls, facilityLabel, laneClass, laneLabel} from "./common";

function NetworkDiagram({region, lanes, classes, plant, dc, lane, choose}: {region: Region; lanes: Lane[]; classes: Record<string, string>; plant: string; dc: string; lane: string; choose: (kind: string, id: string) => void}) {
  const [ref, width] = usePlotWidth(540);
  const height = 282, left = 79, right = width - 79;
  const y = (index: number, total: number) => 33 + (height - 66) * (index + .5) / total;
  const flow = Math.max(1, ...lanes.map(row => row.shipments));
  return <div ref={ref} className="plot"><svg className="network-drawing" viewBox={`0 0 ${width} ${height}`} height={height} aria-hidden="true">
    <text x="11" y="15" className="axis-title">Plants</text><text x={width - 12} y="15" textAnchor="end" className="axis-title">Distribution centers</text>
    {lanes.toSorted((a,b) => Number(a.id === lane) - Number(b.id === lane) || a.shipments - b.shipments).map(row => {
      const [from, to] = row.id.split("-");
      const a = y(region.plant.findIndex(item => item.id === from), region.plant.length), b = y(region.dc.findIndex(item => item.id === to), region.dc.length);
      const middle = width / 2;
      const path = `M${left} ${a} C${middle} ${a},${middle} ${b},${right} ${b}`;
      return <g key={row.id} className="diagram-action" onClick={() => choose("lane", row.id)}><path d={path} className={`lane ${classes[row.id] ?? "ineligible"} ${row.shipments ? "" : "inactive"} ${lane === row.id ? "active" : ""}`} strokeWidth={row.shipments ? 2 + 10 * row.shipments / flow : 1.5}/><path d={path} fill="none" stroke="transparent" strokeWidth="15"><title>{laneLabel(row.id)} · {laneClass(classes[row.id])} · {quantity(row.shipments)} units</title></path></g>;
    })}
    {(["plant", "dc"] as const).flatMap(kind => region[kind].map((row, index) => {
      const isPlant = kind === "plant";
      const px = isPlant ? 10 : right;
      const py = y(index, region[kind].length);
      return <g key={`${kind}-${row.id}`} className="diagram-action" onClick={() => choose(kind, row.id)}><rect className={`node ${(isPlant ? plant : dc) === row.id ? "active" : ""}`} x={px} y={py - 12} width={69} height={24} rx="4"/><text textAnchor="middle" x={px + 34.5} y={py + 4}>{facilityLabel(kind, row.id)}</text></g>;
    }))}
  </svg></div>;
}

export default function NetworkPage() {
  const strategy = use(strategyAsset("overview"));
  const network = use(strategyAsset("network"));
  const [caseId, setCase] = useState("long_full");
  const [policy, setPolicy] = useState<Policy>("flexible");
  const [plant, setPlant] = useState("all"), [dc, setDc] = useState("all"), [lane, setLane] = useState("");
  const region = network[caseId][policy];
  const classes = strategy.route_classes[caseId][policy];
  const lanes = region.lane.filter(row => (plant === "all" || row.id.startsWith(`${plant}-`)) && (dc === "all" || row.id.endsWith(`-${dc}`)));
  const selected = lanes.find(row => row.id === lane);
  const plants = region.plant.filter(row => plant === "all" || row.id === plant), dcs = region.dc.filter(row => dc === "all" || row.id === dc);
  function choose(kind: string, id: string) {
    if (kind === "lane") setLane(id);
    if (kind === "plant") {setPlant(plant === id ? "all" : id); setLane("");}
    if (kind === "dc") {setDc(dc === id ? "all" : id); setLane("");}
  }
  return <><Page title="Network and Allocation" description="Trace average plant production, sourcing lanes and distribution-center service." domain="strategy"/>
    <div className="controls"><CaseControls caseId={caseId} policy={policy} setCase={value => {setCase(value); setLane("");}} setPolicy={value => {setPolicy(value); setLane("");}}/>
      <Select label="Plant" value={plant} options={[["all", "All plants"], ...region.plant.map(row => [row.id, `Plant ${row.id}`] as const)]} onChange={value => {setPlant(value); setLane("");}}/>
      <Select label="Distribution center" value={dc} options={[["all", "All DCs"], ...region.dc.map(row => [row.id, `DC ${row.id}`] as const)]} onChange={value => {setDc(value); setLane("");}}/>
    </div>
    <Stats items={[{label: "Selected volume", value: quantity(lanes.reduce((sum, row) => sum + row.shipments, 0)), note: "Mean dispatched units · eight episodes"}, {label: "Active lanes", value: format(lanes.filter(row => row.shipments > 0).length), note: "Positive modeled shipments"}, {label: "Selected freight", value: money(lanes.reduce((sum, row) => sum + row.freight_cost, 0)), note: "Mean transport cost"}]}/>
    <div className="layout inspect"><Panel title="Plant-to-DC flow" detail="Abstract network · flow width scales with dispatched volume"><Legend items={[["comparison-fill", "Incumbent"], ["flex", "Alternative"], ["comparison", "Eligible, unused"], ["network-ineligible", "Ineligible"]]}/>
      <NetworkDiagram region={region} lanes={lanes} classes={classes} plant={plant} dc={dc} lane={selected?.id ?? ""} choose={choose}/>
      <p className="caption">Select a plant, distribution center or lane. The ledger and inspector expose the same relationships and exact category labels.</p>
    </Panel><Panel title="Allocation inspector"><Select label="Inspect a lane" value={selected?.id ?? ""} options={[["", "Facility view"], ...lanes.map(row => [row.id, laneLabel(row.id)] as const)]} onChange={setLane}/>
      {selected ? <><h3>{laneLabel(selected.id)}</h3><FactList items={[["Class", laneClass(classes[selected.id])], ["Mean dispatch", quantity(selected.shipments)], ["Mean freight", money(selected.freight_cost)]]}/></> :
        <FactList items={[...plants.map((row): [string,string] => [`Plant ${row.id} utilization`, share(row.capacity_utilization)]), ...dcs.map((row): [string,string] => [`DC ${row.id} fill rate`, share(row.fill_rate)])]}/>}
    </Panel></div>
    <div className="layout ledger-pair"><Panel title="Production and capacity" detail="All connected lanes for selected plants"><DataTable title="Plant outcomes" columns={["Plant", "Shipped units", "Production cost", "Activation cost", "Used h", "Capacity h", "Utilization"]} rows={plants.map(row => [`Plant ${row.id}`, quantity(region.lane.filter(item => item.id.startsWith(`${row.id}-`)).reduce((sum, item) => sum + item.shipments, 0)), money(row.production_cost), money(row.activation_cost), quantity(row.used_hours), quantity(row.available_hours), share(row.capacity_utilization)])}/></Panel>
    <Panel title="Distribution-center service"><DataTable title="Distribution outcomes" columns={["DC", "Demand", "Lost units", "Fill rate", "Closing stock"]} rows={dcs.map(row => [`DC ${row.id}`, quantity(row.demand_units), quantity(row.lost_sales_units), share(row.fill_rate), quantity(row.terminal_inventory)])}/></Panel></div>
    <Panel title="Allocation ledgers"><Fold title="Lane shipments and freight"><DataTable title="Selected lanes" columns={["Lane", "Class", "Shipped units", "Freight"]} rows={lanes.map(row => [<button key={row.id} type="button" className="table-link" onClick={() => setLane(row.id)}>{laneLabel(row.id)}</button>, laneClass(classes[row.id]), quantity(row.shipments), money(row.freight_cost)])}/></Fold>
      <Fold title="SKU performance"><DataTable title="All-network SKU outcomes" columns={["SKU", "Production cost", "Lost units", "Fill rate", "Average stock"]} rows={region.sku.map(row => [row.id, money(row.production_cost), quantity(row.lost_sales_units), share(row.fill_rate), quantity(row.average_inventory)])}/></Fold></Panel>
  </>;
}
