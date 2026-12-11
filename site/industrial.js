import {amount, dec, esc, integer, metric, panel, pct, rational, select, table, title} from "./evidence.js";

const names = {run:"Production",changeover:"Product setup",clean:"Full cleaning"};
const colors = ["#175cd3","#097567","#8744a1","#a45313","#46748b"];
const stages = {1:"Preparation",2:"Filling"};
const plans = {baseline:"Heuristic",optimized:"Restricted plan"};
const range = (n,label)=>Array.from({length:n},(_,i)=>[i+1,`${label} ${i+1}`]);
const ink = (kind,product)=>kind==="clean"?"#596779":kind==="changeover"?"#8c4318":colors[product];
const items = (data,state)=>data.plans[state.plan].events.filter(([w,p,s])=>w===Number(state.week)
  && (state.pair==="all" || p===Number(state.pair)) && (state.stage==="all" || s===Number(state.stage)));

function schedule(data,state) {
  const window = data.plans[state.plan].summary.resources.filter(r=>r.week===Number(state.week)
    && (state.pair==="all" || r.pair===Number(state.pair)) && (state.stage==="all" || r.stage===Number(state.stage)))
    .sort((a,b)=>a.pair-b.pair || a.stage-b.stage);
  const visible = items(data,state);
  const max = Math.max(...window.map(r=>rational(r.calendar_capacity_min)));
  const marks = [0,.25,.5,.75,1].map(v=>v*max);
  const x = time=>128+680*time/max;
  const eventText = ([,p,s,k,f,l,a,b,v])=>`Pair ${p}, ${stages[s]}, ${names[k]}${f==null?"":`, ${data.products[f]}`}${l===null?"":`, lot ${l}, ${amount(v)} L`}, ${amount(a)}–${amount(b)} min`;
  const defaultEvent = visible.find(row=>row[3]==="run") ?? visible[0];
  const selected = state.event || String(visible.indexOf(defaultEvent));
  const detail = visible[Number(selected)];
  const height = 45 + 35 * window.length;
  const svg = `<svg class="schedule-svg" viewBox="0 0 834 ${height}" role="img" aria-label="Weekly preparation and filling schedule. The event selector and table provide the same intervals.">
    ${marks.map(t=>`<line class="axis" x1="${x(t)}" x2="${x(t)}" y1="23" y2="${height-10}" opacity=".55"/><text x="${x(t)}" y="15" text-anchor="middle">${dec(t/60,1)} h</text>`).join("")}
    ${window.map((r,i)=>{
      const y=35+i*35;
      return `<text x="0" y="${y+12}">P${r.pair} · ${stages[r.stage]}</text><rect x="128" y="${y}" width="${x(rational(r.calendar_capacity_min))-128}" height="16" rx="2" fill="#e6ebf2"/>
        ${visible.map((item,index)=>[item,index]).filter(([[,p,s]])=>p===r.pair && s===r.stage)
          .map(([e,index])=>`<rect aria-hidden="true" data-event="${index}" class="event-bar ${String(index)===selected?"selected":""}"
            x="${x(rational(e[6]))}" y="${y}" width="${x(rational(e[7]))-x(rational(e[6]))}" height="16" fill="${ink(e[3],e[4])}"><title>${esc(eventText(e))}</title></rect>`).join("")}`;
    }).join("")}</svg>`;
  const matched = detail?.[5] == null ? [] : data.plans[state.plan].events.filter(row=>row[5]===detail[5]);
  const details = detail ? matched.length ? `Lot ${detail[5]} · ${esc(data.products[detail[4]])} · ${amount(detail[8])} L. ${matched.map(e=>`${stages[e[2]]} ${amount(e[6])}–${amount(e[7])} min`).join(" · ")}.` : esc(eventText(detail)) : "No modeled events in this resource window.";
  return `<div class="toolbar">
    ${select("plan","Schedule",Object.entries(plans),state.plan)}
    ${select("week","Week",range(4,"Week"),state.week)}
    ${select("pair","Resource pair",[["all","Both pairs"],...range(2,"Pair")],state.pair)}
    ${select("stage","Stage",[["all","Both stages"],...Object.entries(stages)],state.stage)}
  </div>
  <p class="section-explainer">Each lane shows a weekly calendar. A preparation lot stays in its tank until the modeled transfer at filling start.</p>
  <p class="timeline-hint">Scroll the timeline to inspect the full week.</p>
  <div class="plot-scroll" tabindex="0" role="region" aria-label="Scrollable production Gantt">${svg}</div>
  <ul class="legend" aria-label="Event legend">${[...data.products.map((p,i)=>[esc(p),colors[i]]),["Product setup",ink("changeover")],["Full cleaning",ink("clean")]]
    .map(([p,c])=>`<li><i aria-hidden="true" style="background:${c}"></i>${p}</li>`).join("")}</ul>
  ${visible.length?`<div class="toolbar">${select("event","Inspect a modeled event",visible.map((e,i)=>[i,eventText(e)]),selected)}</div>`:""}
  <div class="event-detail" aria-live="polite">${details}</div>
  <details id="schedule-details" ${state.scheduleDetails?"open":""}><summary>Event interval table</summary>${table("Exact modeled intervals · minutes within week",["Pair","Stage","Event","Product","Lot","Start","End","Liters"],
    visible.map(([,p,s,k,f,l,a,b,v])=>[`Pair ${p}`,stages[s],names[k],f===null?"—":esc(data.products[f]),l??"—",a,b,v]))}</details>`;
}

export function industrial(data,state) {
  const {baseline,optimized} = data.plans;
  const b = baseline.summary, o = optimized.summary;
  const row = (label,key,fn)=>[label,fn(b[key]),fn(o[key])];
  const components = {changeovers:"Paired changeovers",full_cleanings_including_opening:"Full cleanings, including openings",
    holding:"Inventory holding",backlog:"Backlog"};
  const summary = table("Verified modeled plan comparison",["Measure","Heuristic","Restricted incumbent"],[
    row("Weighted objective","objective",x=>amount(x,0)),row("Lots","lots",integer),row("Stage events","events",integer),
    row("Paired product changeovers","paired_changeovers",integer),row("Full cleanings","cleanings",integer),
    row("Processing · stage-min","processing_min",String),row("Setup · stage-min","setup_min",String),
    row("Cleaning · stage-min","cleaning_min",String),row("Idle inside makespan · stage-min","waiting_inside_makespan_min",String),
    row("Latest weekly stage completion · min","maximum_completion_min",String),
    row("Productive calendar utilization · share","productive_utilization_all_stage_minutes",String),
  ]);
  const ledger = data.plans[state.plan];
  return title("Verified industrial counterfactual · G1–7","Industrial Production Planning",
    "Compare two feasible schedules for a four-week Brazilian beverage production case.") +
    `<div class="metrics" aria-label="Key industrial results">
      ${metric("Native objective reduction",pct(data.objective_reduction*100),`${amount(b.objective,0)} → ${amount(o.objective,0)} native weight units`)}
      ${metric("Fewer paired product changeovers",pct(data.changeover_reduction*100),`${b.paired_changeovers} → ${o.paired_changeovers} paired product changes`)}
      ${metric("Modeled demand fulfilled",amount(b.due_liters,0)+" L","All four weekly due boundaries")}
    </div>
    <nav class="case-tabs" aria-label="Industrial sections">
      <button type="button" data-jump="production-schedule">Production schedule</button>
      <button type="button" data-jump="production-capacity">Capacity and fulfillment</button>
      <button type="button" data-jump="production-method">Model assumptions</button>
    </nav>
    ${panel("Production schedule",schedule(data,state),{id:"production-schedule",hint:"Modeled schedule · weekly elapsed time"})}
    <div class="case-layout">
      ${panel("Plan comparison",summary)}
      ${panel("Objective breakdown",table("Original nonmonetary weights",["Term","Heuristic","Restricted incumbent"],
        Object.entries(components).map(([key,label])=>[label,amount(b.objective_components[key],0),amount(o.objective_components[key],0)]))
        + "<p>Setup and cleaning account for the lower objective. Total productive processing time rises slightly.</p>")}
    </div>
    ${panel("Capacity and fulfillment",`<p>Productive utilization divides processing time by the full modeled stage calendar. Calendar capacity across both pairs and stages is ${amount(data.resource_calendar_minutes,0)} minutes.</p>
    ${table(`Resource calendar · ${plans[state.plan]}`,["Week","Resource","Calendar min","Processing min","Setup min","Clean min","Idle¹ min","Latest end min","Utilization share"],
      ledger.summary.resources.map(r=>[r.week,`Pair ${r.pair} · ${stages[r.stage]}`,r.calendar_capacity_min,
        r.processing_min,r.setup_min,r.cleaning_min,r.waiting_inside_makespan_min,r.makespan_min,r.productive_utilization]))}
    <p>¹ Idle inside makespan includes time from the start of the weekly calendar up to the last event, excluding processing, setup and cleaning.</p>
    ${table(`Weekly demand boundaries · ${plans[state.plan]}`,["Week","Due liters","Filled liters","Ending stock packs","Ending backlog packs"],
        ledger.summary.weekly.map(r=>[r.week,amount(r.due_liters,0),amount(r.finished_liters,0),
          amount(r.ending_stock_packs,0),amount(r.ending_backlog_packs,0)]))}
    <details><summary>Fulfillment by flavor and week</summary>${table("Weekly product balances",["Week","Flavor","Due liters","Filled liters","Stock packs","Backlog packs"],
      ledger.ledger.map(r=>[r.week,esc(data.products[r.product]),amount(r.due_liters,0),amount(r.finished_liters,0),
        amount(r.ending_stock_packs,0),amount(r.ending_backlog_packs,0)]))}</details>`,{id:"production-capacity"})}
    ${panel("Model assumptions",`<p>Published industrial parameters define the planning case. Both event schedules are independently checked counterfactuals, with paired setups, one-lot buffer occupancy, and elapsed hygiene clocks. The objective weights have no monetary interpretation.</p>
      <p>The search examined a restricted family of feasible schedules. Global bound and global optimality are unavailable.</p>
      <details><summary>Search family and source provenance</summary><ul>${data.restrictions.map(v=>`<li>${esc(v)}</li>`).join("")}</ul>
      <dl><dt>Data version</dt><dd><a href="https://doi.org/10.17632/j2x3gbskfw.1">${esc(data.data_version)}</a></dd>
      <dt>Workbook SHA-256</dt><dd><code>${esc(data.workbook_sha256)}</code></dd>
      <dt>Evidence revision</dt><dd><code>${esc(data.source_revision)}</code></dd></dl></details>`,{id:"production-method"})}`;
}
