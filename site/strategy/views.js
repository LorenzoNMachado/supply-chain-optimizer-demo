import {cases, scenarioLabels, policyLabels, stockLabels, n, num, cash, pct, pp, mean, role, match, revalue} from "./model.js";
import {drawNetwork, drawTimeline, drawFrontier, sensitivityPlot} from "./charts.js";
const entries = Object.entries;
const escape = value => String(value).replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"})[c]);
const facilityName = (kind,id) => (kind === "plant" ? "Plant " : "DC ") + id;
const impact = value => value < 0 ? "negative" : value > 0 ? "positive" : "";
const servicePP = value => Math.abs(value) < .00015 ? (value > 0 ? "+" : value < 0 ? "−" : "") + (Math.abs(value)*100).toFixed(3)+" pp" : pp(value);
const title = (name,scope,note) => `<header class="page-head"><div><h1>${name}</h1><p>${note}</p></div><div class="page-meta eyebrow">${scope}</div></header>`;
const panel = (name,body,meta="") => `<section class="panel"><header class="panel-header"><h2>${name}</h2>
  ${meta ? `<small>${meta}</small>` : ""}</header><div class="panel-body">${body}</div></section>`;
const grid = (content,kind="") => `<div class="workspace-grid ${kind}">${content}</div>`;
const metric = (label,value,note="",tone="") => `<div class="metric"><span>${label}</span><strong class="${tone}">${value}</strong>${note ? `<p>${note}</p>` : ""}</div>`;
const metrics = (...items) => `<div class="metrics">${items.join("")}</div>`;
const select = (id,label,options,value) => `<div class="control"><label for="${id}">${label}</label><select id="${id}">
  ${options.map(([key,name])=>`<option value="${escape(key)}"${key===value?" selected":""}>${escape(name)}</option>`).join("")}</select></div>`;
const input = (key,label,value,max,step) => `<div class="control"><label for="price-${key}">${label}</label>
  <input id="price-${key}" type="number" min="0" max="${max}" step="${step}" value="${value}" required></div>`;
const toolbar = (content,note) => `<div class="toolbar">${content}<span class="context">${note}</span></div>`;
const message = (content,kind="") => `<p class="message ${kind}" role="status">${content}</p>`;
const legend = (...items) => `<div class="legend">${items.map(([style,label])=>`<span><i class="${style}" aria-hidden="true"></i>${label}</span>`).join("")}</div>`;
const list = rows => `<dl class="context-list">${rows.map(([label,value])=>`<div><dt>${escape(label)}</dt><dd>${escape(value)}</dd></div>`).join("")}</dl>`;
const inspect = id => `<div class="selection-info" id="${id}" aria-live="polite"></div>`;
const notify = (id,value) => {
  const control = document.getElementById(id);
  control.value = value;
  control.dispatchEvent(new Event("change",{bubbles:true}));
};
function table(label,columns,rows,expanded=false) {
  if (!rows.length) return message("No matching observations at this grain.");
  const digest = value => /^[a-f0-9]{40}$|^[a-f0-9]{64}$/.test(value);
  const numeric = value => (/^[+−-]?(?:BRL )?\d/.test(value) && !digest(value)) || value === "Unavailable";
  const content = `<div class="table-box" tabindex="0" role="region" aria-label="${escape(label)}"><table>
    <caption>${escape(label)}</caption><thead><tr>${columns.map((name,i)=>`<th scope="col"${i && rows.every(row=>numeric(row[i]))?' class="number"':""}>${escape(name)}</th>`).join("")}</tr></thead>
    <tbody>${rows.map(row=>`<tr>${row.map((value,i)=>i ? `<td${numeric(value)?' class="number"':""}>${digest(value)?`<code>${escape(value)}</code>`:escape(value)}</td>` :
      `<th scope="row">${escape(value)}</th>`).join("")}</tr>`).join("")}</tbody></table></div>
    <div class="table-overflow" hidden>Scroll table to see all columns</div>`;
  return expanded ? content : `<details><summary>${escape(label)}</summary>${content}</details>`;
}
function costBridge(rows) {
  const total = Math.max(...rows.map(row=>row.total_realized_modeled_cost));
  const deltas = [["Operating reduction","realized_operating_cost"],["Penalty reduction","lost_sales_penalty"],
    ["Total reduction","total_realized_modeled_cost"]];
  return legend(["","Operating cost"],["flex","Modeled shortage penalty"]) + rows.map((row,i)=>`<div class="cost-row" aria-hidden="true">
    <span>${i ? "Flexible" : "Fixed"}</span><div class="cost-track">
    <i style="width:${100*row.realized_operating_cost/total}%"></i><i style="width:${100*row.lost_sales_penalty/total}%"></i></div>
    <span>${cash(row.total_realized_modeled_cost)}</span></div>`).join("") +
    `<div class="cost-bridge">${deltas.map(([label,key])=>{
      const value=rows[0][key]-rows[1][key];
      return `<div><span>${label}</span><strong class="${impact(value)}">${cash(value)}</strong></div>`;
    }).join("")}</div>`;
}
export function overview(data,state) {
  const {primary,means,summary} = data.overview;
  const confirm = state.scope === "confirmation";
  const headline = title("Executive Overview",confirm ? "Confirmatory evidence" : "Exploratory evidence",
    "Compare the cost and service effects of fixed and flexible sourcing.");
  const controls = toolbar(select("overview-scope","Evidence scope",[["confirmation","Confirmatory"],["development","Exploratory"]],state.scope)
    + (confirm ? select("overview-scenario","Scenario",entries(scenarioLabels),state.scenario) : select("overview-case","Scenario",entries(cases),state.caseId)),
    confirm ? "77 paired synthetic episodes per scenario · 24 weeks" : "8 paired development episodes · 24 weeks");
  const links = `<ul class="link-list">
    <li><a href="#network">Inspect plant and DC allocation</a><span>Production loads, shipment lanes and service</span></li>
    <li><a href="#disruption">Review weekly disruption exposure</a><span>Capacity, reserve release and DC shortages</span></li>
    <li><a href="#flexibility">Price alternate routes and reserve</a><span>Revalue archived dispatch under quoted terms</span></li></ul>`;
  if (!confirm) {
    const names = {net_option_value:"Net modeled benefit",operating_gain:"Operating cost gain",penalty_gain:"Modeled penalty gain",fill_gain:"Service gain"};
    const effects = summary.filter(row=>row.case===state.caseId && Object.hasOwn(names,row.metric));
    return headline+controls+grid(panel("Paired development results",
      table("Exploratory effects",["Metric","Mean","95% descriptive interval","Pairs"],effects.map(row=>{
        const format = row.metric==="fill_gain" ? pp : cash;
        return [names[row.metric],format(row.mean),format(row.lower)+" to "+format(row.upper),n(row.n)];
      }),true))+panel("Inspect the scenario",links));
  }
  const find = (scenario,key) => primary.find(row=>row.scenario===scenario && row.contrast==="C1-B1" && row.metric===key);
  const total = find(state.scenario,"total_realized_modeled_cost"), fill = find(state.scenario,"fill_rate");
  const rows = ["B1","C1"].map((variant,i)=>({...means.find(row=>row.scenario===state.scenario && row.variant===variant),
    label:i ? "Flexible sourcing" : "Fixed sourcing"}));
  const interval = (low,high,format) => format(low)+" to "+format(high);
  const secondary = ["normal","outage"].map(scenario=>{
    const gain = find(scenario,"total_realized_modeled_cost"), service = find(scenario,"fill_rate");
    return [scenarioLabels[scenario],pct(-gain.mean_relative_effect),cash(-gain.mean),interval(-gain.upper,-gain.lower,cash),
      servicePP(service.mean),interval(service.lower,service.upper,servicePP)];
  });
  return headline+controls+metrics(
    metric("Fixed plan cost",cash(rows[0].total_realized_modeled_cost),"Mean modeled total"),
    metric("Flexible plan cost",cash(rows[1].total_realized_modeled_cost),"Mean modeled total"),
    metric("Modeled cost reduction",pct(-total.mean_relative_effect),cash(-total.mean),impact(-total.mean)),
    metric("Fill rate change",servicePP(fill.mean),pct(rows[0].fill_rate)+" to "+pct(rows[1].fill_rate),impact(fill.mean)))
    + grid(panel("Modeled cost and service",costBridge(rows)+table("Policy comparison",
      ["Policy","Operating cost","Shortage penalty","Total modeled cost","Fill rate"],
      rows.map(row=>[row.label,cash(row.realized_operating_cost),cash(row.lost_sales_penalty),cash(row.total_realized_modeled_cost),pct(row.fill_rate)]),true),"BRL per episode")
      + panel("Management implications",`<p>${state.scenario==="outage"?
        "During the outage, flexible sourcing lowered operating spend and modeled shortage penalties. The fill-rate interval excludes zero.":
        "In normal operation, cost reductions dominate the comparison. The simultaneous service interval includes zero."}</p>`
        + list([["95% cost reduction interval",interval(-total.upper,-total.lower,cash)],
          ["95% fill change interval",interval(fill.lower,fill.upper,servicePP)]])+links))
    + panel("Confirmatory scenario results",table("Paired estimates and simultaneous intervals",
      ["Scenario","Cost reduction","Mean reduction","95% cost interval","Fill gain","95% fill interval"],secondary,true),"Fixed vs flexible");
}
function caseControls(state) {
  return select("study-case","Scenario",entries(cases),state.caseId)
    + select("study-policy","Sourcing policy",entries({fixed:policyLabels.fixed,flexible:policyLabels.flexible}),state.policy);
}
export function network(data,state) {
  const region = data.network[state.caseId][state.policy];
  const classes = data.overview.route_classes[state.caseId][state.policy];
  const routes = region.lane.filter(row=>{
    const [plant,dc] = row.id.split("-");
    return (state.plant==="all" || plant===state.plant) && (state.dc==="all" || dc===state.dc);
  });
  const active = routes.filter(row=>row.shipments>0);
  const plants = region.plant.filter(row=>state.plant==="all" || state.plant===row.id);
  const dcs = region.dc.filter(row=>state.dc==="all" || state.dc===row.id);
  const lane = id => id.split("-").map((value,i)=>facilityName(i?"dc":"plant",value)).join(" to ");
  const category = id => ({incumbent:"Incumbent",alternative:"Alternative",undefined:"Outside selected policy"})[classes[id]];
  if (!routes.some(row=>row.id===state.route)) state.route = "";
  const controls = toolbar(caseControls(state)+select("network-plant","Plant",[["all","All plants"],...region.plant.map(row=>[row.id,facilityName("plant",row.id)])],state.plant)
    + select("network-dc","Distribution center",[["all","All DCs"],...region.dc.map(row=>[row.id,facilityName("dc",row.id)])],state.dc),
    "8 development episodes · mean per episode");
  const html = title("Network & Production Allocation","Exploratory evidence","Inspect sourcing lanes, production loads and DC service.") + controls
    + metrics(metric("Selected volume",n(routes.reduce((total,row)=>total+row.shipments,0)),"Units dispatched"),
      metric("Active lanes",n(active.length),"Selected lanes with shipments"),
      metric("Selected freight",cash(routes.reduce((total,row)=>total+row.freight_cost,0)),"Modeled transport cost"))
    + grid(panel("Plant-to-DC flow",legend(["","Incumbent route"],["alternate","Alternative route"])
        + '<div class="chart-shell" id="network-plot"></div>'
        + (active.length ? '<p class="source">Select a node to filter, or select a route to inspect its volume. The diagram shows the abstract network.</p>' :
          message("No shipments on the selected lanes."))
        + table("Lane shipment ledger",["Lane","Route class","Units","Freight"],
          routes.map(row=>[lane(row.id),category(row.id),n(row.shipments),cash(row.freight_cost)])),"Flow width scales with volume")
      + panel("Allocation inspector",select("network-route","Inspect a lane",[["","Facility view"],...routes.map(row=>[row.id,lane(row.id)])],state.route)
        + inspect("network-selection")),"inspect-grid")
    + grid(panel("Plant production and capacity",table("Plant operating results",["Plant","Units","Cost","Used h","Available h","Utilization"],
      plants.map(row=>[facilityName("plant",row.id),n(region.lane.filter(item=>item.id.startsWith(row.id+"-")).reduce((sum,item)=>sum+item.shipments,0)),
        cash(row.production_cost),n(row.used_hours),n(row.available_hours),pct(row.capacity_utilization)]),true),"All connected lanes")
      + panel("Distribution-center service",table("DC operating results",["DC","Demand","Lost units","Fill","Closing stock"],
      dcs.map(row=>[facilityName("dc",row.id),n(row.demand_units),n(row.lost_sales_units),pct(row.fill_rate),n(row.terminal_inventory)]),true)))
    + panel("SKU performance",table("All-network SKU outcomes",["SKU","Production cost","Lost units","Fill","Average stock"],
      region.sku.map(row=>[row.id,cash(row.production_cost),n(row.lost_sales_units),pct(row.fill_rate),n(row.average_inventory)])));
  return {html,draw:()=>{
    drawNetwork("network-plot",region,routes,classes,state,token=>{
      const [kind,value] = token.split(":");
      notify("network-"+kind,kind!=="route" && state[kind]===value ? "all" : value);
    });
    const chosen = routes.find(row=>row.id===state.route);
    const details = chosen ? [["Route class",category(chosen.id)],["Mean dispatch",n(chosen.shipments)+" units"],["Mean freight",cash(chosen.freight_cost)]]
      : [...plants.map(row=>[facilityName("plant",row.id)+" utilization",pct(row.capacity_utilization)]),
        ...dcs.map(row=>[facilityName("dc",row.id)+" fill rate",pct(row.fill_rate)])];
    document.querySelector("#network-selection").innerHTML = (chosen ? `<strong>${lane(chosen.id)}</strong>` : "")+list(details);
  }};
}
export function disruption(data,state) {
  const region = data.network[state.caseId][state.policy];
  const item = data.overview.cases.find(row=>row.name===state.caseId);
  const calendar = data.overview.events;
  const [asset,id] = state.facility.split(":");
  const dc = asset==="dc";
  const facility = region[asset].find(row=>row.id===id);
  const rows = region[dc?"week_dc":"week_plant"].filter(row=>row.id.split("-")[1]===id).sort((a,b)=>parseInt(a.id)-parseInt(b.id));
  const curves = dc ? [["closing_stock","Closing inventory"],["lost_sales_units","Lost units"]] :
    [["available_hours","Hours available"],["used_hours","Hours used"]];
  const window = item.loss ? {start:calendar.start_week,end:calendar.start_week+item.duration-1} : null;
  const exposure = window ? `${n(item.loss*100)}% capacity reduction at Plant ${calendar.closure_plant} · weeks ${window.start}–${window.end}` : "No capacity reduction";
  const episodes = data.development.filter(row=>row.case===state.caseId && row.policy===state.policy);
  const hours = key=>n(mean(episodes.map(row=>row[key])))+" h";
  const weekOptions = rows.map((_,i)=>[String(i+1),"Week "+(i+1)]);
  const html = title("Disruption Analysis","Exploratory evidence","Track capacity and service over the 24-week simulation.")
    + toolbar(caseControls(state)+select("disruption-facility","Facility",
      [...region.plant.map(row=>["plant:"+row.id,facilityName("plant",row.id)]),...region.dc.map(row=>["dc:"+row.id,facilityName("dc",row.id)])],state.facility),
      "8 matched development episodes")
    + metrics(metric(dc?"Facility fill rate":"Capacity utilization",pct(dc?facility.fill_rate:facility.capacity_utilization),facilityName(asset,id)),
      metric("Reserve committed",hours("committed_hours"),"Machine-hours across 24 weeks"),
      metric("Reserve released",hours("released_reserve_hours"),"Machine-hours during the outage"),
      metric("Reserve used",hours("used_reserve_hours"),"Hours above nominal capacity"))
    + grid(panel(dc?"Weekly inventory and shortage":"Weekly capacity and activity",
      legend(["dashed",curves[0][1]],["flex",curves[1][1]],...(window?[["outage","Disruption period"]]:[]))
      + '<div class="chart-shell" id="timeline-plot"></div>'
      + table("Weekly facility data",["Week",...curves.map(x=>x[1]),...(dc?["Pre-demand stock","Storage limit","Demand"]:[])],
        rows.map((row,i)=>[i+1,...curves.map(([key])=>n(row[key])),...(dc?[n(row.pre_demand_stock),n(row.storage_limit),n(row.demand_units)]:[])])),facilityName(asset,id))
      + panel("Event and week inspector",`<p class="${window?"negative":""}">${exposure}.</p><p>Each affected week is announced at decision time.</p>
        <div class="block-control">${select("timeline-week","Inspect week",weekOptions,String(state.week))}</div>`+inspect("timeline-selection")),"inspect-grid");
  return {html,draw:()=>{
    drawTimeline("timeline-plot",rows,curves,dc?"Units":"Machine-hours",window,state.week,week=>notify("timeline-week",week));
    const row = rows[state.week-1];
    const observed = curves.map(([key,label])=>[label,n(row[key])]);
    if (dc) observed.push(["Demand",n(row.demand_units)],["Pre-demand stock",n(row.pre_demand_stock)],["Storage limit",n(row.storage_limit)]);
    document.querySelector("#timeline-selection").innerHTML = `<strong>Week ${state.week}</strong>`+list(observed);
  }};
}
const modes = {choice:"Scenario vs fixed sourcing",reserve:"Reserve vs same callable lanes",
  ablation:"Full network vs one lane removed",combined:"Routes + reserve vs fixed"};
const assumptions = {
  valuation:{label:"Lost-sales valuation multiplier",axis:"Lost-sales multiplier",max:4,step:.05},
  qualification:{label:"Qualification per lane (BRL)",axis:"BRL / qualified lane",max:500000,step:1,activity:"lanes"},
  freight:{label:"Freight premium per unit (BRL)",axis:"BRL / alternate unit",max:100,step:1,activity:"units"},
  reserve:{label:"Standby per committed hour (BRL)",axis:"BRL / committed hour",max:250,step:.01,activity:"hours"},
};
export function flexibility(data,state) {
  const roles = role(state.mode,state.caseId);
  const filters = select("pricing-mode","Comparison",entries(modes),state.mode)
    + (state.mode==="choice" ? select("pricing-case","Scenario",entries(cases),state.caseId) : "");
  const inputs = entries(assumptions).map(([key,field])=>input(key,field.label,state.prices[key],field.max,field.step)).join("");
  const peers = list([["Baseline",cases[roles.baseCase]+" · "+policyLabels[roles.basePolicy]],
    ["Treatment",cases[roles.treatmentCase]+" · "+policyLabels[roles.treatmentPolicy]]]);
  const html = title("Flexibility & Break-even","Exploratory evidence","Evaluate route and reserve commitments under alternative commercial terms.")
    + grid('<div class="panel-stack assumptions">'+panel("Economic assumptions",`<div class="stacked-controls">${filters+inputs}</div>`
      + '<p class="source">Repricing uses frozen actions for both policies. Dispatch and service stay at their archived values.</p>')
      + panel("Comparison basis",peers,"8 matched pairs")+'</div>'
      + '<div id="valuation-results" class="panel-stack" aria-live="polite"></div>',"assumption-grid")
    + standbyEvidence(data.overview.standby.comparisons)+reoptimizedEvidence(data.development);
  return {html,draw:()=>drawSensitivity(data,state)};
}
function matchedCases(data,state) {
  return match(data.development,role(state.mode,state.caseId));
}
export function updateFlexibility(data,state,root) {
  const output = root.querySelector("#valuation-results");
  if (!output) return;
  const controls = Object.keys(assumptions).map(key=>root.querySelector("#price-"+key));
  if (controls.some(input=>!input.value.length || !Number.isFinite(input.valueAsNumber) ||
      input.valueAsNumber < Number(input.min) || input.valueAsNumber > Number(input.max))) {
    output.innerHTML = message("Enter a valid price in every field to show the recalculation.");
    return;
  }
  const matches = matchedCases(data,state);
  const result = revalue(matches,state.prices);
  if (!result) {output.innerHTML=message("This comparison has no complete set of matched outcomes.");return;}
  const operating = mean(matches.map(({left,right})=>left.realized_operating_cost-left.premium_cost-right.realized_operating_cost+right.premium_cost));
  const penalty = mean(matches.map(({left,right})=>state.prices.valuation*(left.lost_sales_penalty-right.lost_sales_penalty)));
  const display = value=>value==null?"Unavailable":"BRL "+num(value);
  const fees = entries(result.breakEven).map(([key,value])=>[
    assumptions[key].label.split(" (")[0],display(value.pooled),display(value.mean),n(value.denominator)+" "+assumptions[key].activity,
    value.covered+" of "+matches.length]);
  const hadFocus = document.activeElement?.id === "sensitivity-axis";
  output.innerHTML = panel("Modeled decision value",`<div class="outcome-body">`+metrics(
    metric("Gross benefit",cash(operating+penalty),"Before option charges",impact(operating+penalty)),
    metric("Net modeled benefit",cash(result.benefit),result.benefit<0?"Treatment increased modeled cost":"Treatment reduced modeled cost",impact(result.benefit)),
    metric("Service difference",pp(result.fill),"Treatment minus baseline",impact(result.fill)))+"</div>"
    + list([["Operating cost difference before option charges",cash(operating)],["Revalued shortage penalty difference",cash(penalty)],
      ["Net added option charges",cash(operating+penalty-result.benefit)]]),"Fixed-action valuation")
    + panel("Price sensitivity",`<div class="block-control">${select("sensitivity-axis","Vary one assumption",
      entries(assumptions).map(([key,field])=>[key,field.label]),state.sensitivity)}</div>`
      + '<div class="chart-shell" id="sensitivity-plot"></div><div id="sensitivity-detail"></div>',"Other assumptions held constant")
    + panel("Break-even by charge",table("Fixed-action break-even prices",["Charge","Pooled price","Mean of block ratios","Added activity","Positive blocks"],fees,true)
      + table("Revalued paired episodes",["Realization","Net benefit","Added lanes","Added units","Committed h","Released h","Used h"],
        result.rows.map(row=>[row.index,cash(row.benefit),n(row.qualification),n(row.freight),n(row.reserve),n(row.released),n(row.used)])));
  drawSensitivity(data,state);
  if (hadFocus) document.querySelector("#sensitivity-axis").focus({preventScroll:true});
}
function drawSensitivity(data,state) {
  if (!document.querySelector("#sensitivity-plot")) return;
  const key = state.sensitivity;
  const options = assumptions[key];
  const matches = matchedCases(data,state);
  const value = price=>revalue(matches,{...state.prices,[key]:price}).benefit;
  const from = value(0), full = value(options.max);
  const crossing = from===full ? null : options.max*from/(from-full);
  const inside = crossing!==null && crossing>=0 && crossing<=options.max;
  const price = state.prices[key];
  const end = Math.min(options.max,Math.max(options.max*.15,price*1.15,inside ? crossing*1.2 : 0));
  const to = value(end), current = value(price);
  sensitivityPlot("sensitivity-plot",{from,to,current,price,end,crossing:inside ? crossing : null,unit:options.axis});
  document.querySelector("#sensitivity-detail").innerHTML =
    `<p class="source">${inside ? "Zero benefit at "+num(crossing)+" "+options.axis+"." :
      from===full ? "Varying this assumption does not change the paired cost difference." : "Zero benefit falls outside the price range."}
      The line uses the fixed-action formula with all other prices held constant.</p>`
    + table("Sensitivity values",["Evaluation","Assumption","Mean net benefit"],
      [["Zero price",num(0),cash(from)],["Current price",num(price),cash(current)],
       ["Displayed limit",num(end),cash(to)],["Zero-benefit price",inside?num(crossing):"Unavailable",inside?cash(0):"Unavailable"]]);
}
function standbyEvidence(values) {
  const reserve = values.incremental_reserve, combined = values.combined_routes_and_reserve;
  const measure = value=>"BRL "+num(value)+"/h";
  const sum = record=>n(record.blocks.reduce((total,row)=>total+row.committed_hours,0))+" h";
  return panel("Published standby break-even",table("Verified estimates at archived valuation",["Comparison","Statistic","Hourly threshold","Denominator"],[
    ["Incremental reserve vs same callable lanes","Mean of block ratios",measure(reserve.mean_of_ratios_brl_per_hour),"Each block’s committed hours"],
    ["Incremental reserve vs same callable lanes","Ratio of totals",measure(reserve.ratio_of_totals_brl_per_hour),sum(reserve)+" pooled"],
    ["Routes and reserve vs fixed sourcing","Mean of block ratios",measure(combined.mean_of_ratios_brl_per_hour),"Each block’s committed hours"],
  ],true)+table("Published price denominators",["Realization","Committed h","Released h","Used h","Reserve-only gross","Combined gross"],
    reserve.blocks.map((row,i)=>[row.index,n(row.committed_hours),n(row.released_hours),n(row.used_hours),cash(row.gross_benefit),
      cash(combined.blocks[i].gross_benefit)])));
}
function reoptimizedEvidence(rows) {
  const results = [["long_full","BRL 0"],["long_premium","BRL 35"]].map(([caseId,label])=>{
    const matched = match(rows,role("choice",caseId));
    return [label,cash(mean(matched.map(({left,right})=>left.total_with_options-right.total_with_options))),
      cash(mean(matched.map(({left,right})=>left.operating_with_options-right.operating_with_options
        +.5*(left.lost_sales_penalty-right.lost_sales_penalty))))];
  });
  return panel("Archived reoptimization",'<p>Two freight premiums were solved offline. The half-valuation column revalues the saved dispatch. Intermediate dispatch was untested.</p>'
    + table("Fixed sourcing minus flexible sourcing",["Tested premium","Original valuation benefit","Half valuation, saved actions"],results,true));
}
export function frontier(data,state) {
  const full = data.overview.frontier;
  const rows = full.filter(row=>(state.frontierPolicy==="both" || row.policy===state.frontierPolicy) && (state.stock==="all" || row.case===state.stock));
  const label = row=>policyLabels[row.policy]+" / "+stockLabels[row.case];
  const key = row=>row.policy+"-"+row.case;
  if (!rows.some(row=>key(row)===state.point)) state.point = key(rows.find(row=>row.nondominated) ?? rows[0]);
  const html = title("Cost–Service Frontier","Exploratory evidence","Compare observed policy and inventory-protection combinations in the four-week outage.")
    + toolbar(select("frontier-policy","Policies",[["both","Fixed and flexible"],["fixed","Fixed"],["flexible","Flexible"]],state.frontierPolicy)
      + select("frontier-stock","Stock protection",[["all","All stock levels"],...entries(stockLabels)],state.stock),
      "8 matched development episodes · six evaluated alternatives")
    + grid(panel("Operating cost versus fill",legend(["","Fixed sourcing"],["flex","Flexible sourcing"],["open","Dominated point"])
      + '<div class="chart-shell" id="frontier-plot"></div><p class="source">Filled points are nondominated in the complete six-point comparison. The plot contains evaluated points only.</p>',
      "Mean per episode")
      + panel("Policy inspector",select("frontier-point","Inspect a policy",rows.map(row=>[key(row),label(row)]),state.point)
      + inspect("frontier-selection")),"inspect-grid")
    + panel("Evaluated policy ledger",table("Operating cost, fill and inventory",["Policy / protection","Operating cost","Fill","Average stock","Lost units","Frontier"],
      rows.map(row=>[label(row),cash(row.operating_with_options),pct(row.fill_rate),n(row.average_inventory),
        n(row.lost_sales_units),row.nondominated?"Nondominated":"Dominated"]),true));
  return {html,draw:()=>{
    const index = rows.findIndex(row=>key(row)===state.point);
    drawFrontier("frontier-plot",rows,full,index,value=>notify("frontier-point",key(rows[value])));
    const row = rows[index];
    document.querySelector("#frontier-selection").innerHTML = list([["Frontier status",row.nondominated?"Nondominated":"Dominated"],
      ["Operating cost",cash(row.operating_with_options)],["Fill rate",pct(row.fill_rate)],["Mean inventory",n(row.average_inventory)],
      ["Lost units",n(row.lost_sales_units)],["Modeled shortage penalty",cash(row.modeled_penalty)]]);
  }};
}
const forecastLabels = {naive:"Naive",moving_average_8:"Moving average · 8 weeks","exponential_smoothing_0.3":"Exponential smoothing · α=.3"};
const method = value=>forecastLabels[value]??value;
export function forecasting(data,state) {
  const historical = data.historical;
  const rows = historical.economics.filter(row=>row.partition===state.partition && row.scenario===state.historicalScenario
    && row.variant===state.historicalPolicy);
  const byCost = [...rows].sort((a,b)=>a.total_realized_modeled_cost-b.total_realized_modeled_cost);
  const byError = [...rows].sort((a,b)=>a.forecast_wape-b.forecast_wape);
  const date = historical.windows[state.partition].join(" to ");
  return title("Forecasting & Historical Evidence","Historical sales proxy","Compare forecast errors with cost and service on the archived sales-proxy replay.")
    + toolbar(select("history-partition","Window",[["test","Test"],["validation","Validation"]],state.partition)
      + select("history-scenario","Scenario",entries(scenarioLabels),state.historicalScenario)
      + select("history-policy","Policy",entries({C1:"Flexible MILP",B1:"Fixed MILP",A1:"Protected heuristic"}),state.historicalPolicy),
      date+" · "+n(historical.coverage[state.partition])+" weeks")
    + metrics(metric("Lowest modeled cost",byCost.length?cash(byCost[0].total_realized_modeled_cost):"Unavailable",byCost.length?escape(method(byCost[0].method)):""),
      metric("Lowest replay WAPE",byError.length?pct(byError[0].forecast_wape):"Unavailable",byError.length?escape(method(byError[0].method)):""),
      metric("Forecasts compared",n(rows.length),"Selected replay conditions"))
    + panel("Economic and service outcomes",table("Historical replay",["Forecast","Cost rank","WAPE rank","WAPE","MAE","Operating cost","Modeled penalty","Total modeled cost","Fill"],
      byCost.map((row,i)=>[method(row.method),i+1,byError.indexOf(row)+1,pct(row.forecast_wape),num(row.forecast_mae),
        cash(row.realized_operating_cost),cash(row.lost_sales_penalty),cash(row.total_realized_modeled_cost),pct(row.fill_rate)]),true)
      + '<p class="source">Non-primary forecasts were replayed with flexible sourcing only. Ranks use the selected window and policy.</p>')
    + grid(panel("One-week forecast accuracy",table("Observed-sales test scores",["Forecast","WAPE","MAE"],
      [...historical.scores].sort((a,b)=>a.wape-b.wape).map(row=>[method(row.method),pct(row.wape),num(row.mae)]),true),"Held-out test window")
      + panel("Coverage and attribution",list([["Training",historical.coverage.train+" weeks"],["Validation",historical.coverage.validation+" weeks"],
        ["Test",historical.coverage.test+" weeks"],["Unobserved weeks",historical.missing.join(" and ")]])
        + '<p>One correlated historical path uses recorded retail sales as a proxy. Unobserved demand is unknown. The network and economic assumptions are simulated.</p>'
        + '<p>Adapted from <a href="https://doi.org/10.24432/C5CG6D">Daqing Chen’s Online Retail II</a> under <a href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a>.</p>'),"equal-grid");
}
export function methodology(data) {
  const receipt = data.receipt;
  const revisions = [["Interface base",receipt.interface_base],["Evidence release base",receipt.release_base],
    ["Evidence integrity",receipt.integrity_revision],["Confirmatory protocol",receipt.confirmatory_revision],
    ["Development implementation",receipt.development_revision],["Original archive SHA-256",receipt.archive_manifest_sha256]];
  return title("Methodology & Reproducibility","Evidence sources","Study design, model boundaries and exact source revisions.")
    + grid(panel("Experimental design",table("Evidence sets",["Study","Coverage","Permitted interpretation"],[
      ["Confirmatory","77 paired episodes per scenario","Fixed vs flexible MILP with matched protection. Simultaneous 95% intervals."],
      ["Exploratory","8 paired episodes across 12 cases","Routing, reserve, freight and inventory sensitivities."],
      ["Historical","One correlated 22-week test path","Recorded sales proxy in a simulated network."],
      ["Perfect-information reference","154 time-limited solves","Numerically qualified bounds only."],
    ],true))
    + panel("Model and policy definitions",list([["Fixed sourcing","Incumbent lanes"],["Flexible sourcing","Approved alternate lanes"],
      ["Protected heuristic","Fixed policy with the matched stock target"],["MILP","Mixed-integer rolling-horizon planning"]])
      + '<p>Weekly decisions use released forecasts and events. Feasibility covers material balances, route restrictions, capacity and inventory. The objective combines operating cost and shortage penalties.</p>'))
    + grid(panel("Verified evidence lineage",table("Revisions and archive digest",["Artifact","Revision or SHA-256"],revisions,true)
      + `<details><summary>View checksums and manifest</summary>${table("Browser asset checksums",["Asset","SHA-256"],
        Object.values(receipt.assets).map(row=>[row.path,row.sha256]),true)}<p><a href="evidence.json">Download the verified manifest</a></p></details>`)
      + panel("Reproduce the interface",`<pre tabindex="0" role="region" aria-label="Dashboard reproduction commands">python -S scripts/executive_bundle.py verify docs/benchmarks/round-008-b2/executive
python -S scripts/build_dashboard.py runs/dashboard
python -m http.server 8000 --directory runs/dashboard</pre>
      <p>The build verifies the archive and packages aggregate evidence. The static client runs on localhost or HTTPS. <a href="HOSTING.md">Hosting instructions</a></p>
      <details><summary>Data and method references</summary><p><a href="https://doi.org/10.24432/C5CG6D">Online Retail II</a> supplies the historical sales proxy.
      <a href="https://doi.org/10.1287/mnsc.41.4.577">Jordan and Graves</a> discuss manufacturing process flexibility.</p></details>`));
}
