import pin from "./case-pin.js";
import {amount, dec, integer, manifest, panel, pct, title, validate, verifiedJSON} from "./evidence.js";

const root = document.querySelector("#content");
const selector = document.querySelector("#case-selector");
const status = document.querySelector("#verification");
const state = {plan:"optimized",week:"1",pair:"all",stage:"all",event:"",scheduleDetails:false,
  cohort:"all",dailyMethod:"lgb_sales_stock_history",dailyDetails:false};
const pages = ["workspace","industrial","predictive","strategy"];
const cache = new Map();
let receipt, active, sequence=0;

function route() {
  const hash = location.hash.slice(1);
  if (pages.includes(hash)) return hash;
  try {
    const stored = localStorage.getItem("optimizer-case");
    if (pages.includes(stored)) return stored;
  } catch { /* Explicit URL routing works with storage disabled. */ }
  return "workspace";
}

function asset(key) {
  if (!cache.has(key)) {
    const file = receipt.assets[key];
    cache.set(key,verifiedJSON(file.path,file.sha256).then(x=>validate(key,x)).catch(error=>{
      cache.delete(key);
      throw error;
    }));
  }
  return cache.get(key);
}

function workspace(data) {
  return title("Planning and forecasting studies","Executive Workspace","Review production schedules, evaluate retail forecasts, and compare sourcing policies using archived study results.")+
    `<div class="case-grid">
      ${panel("Industrial Production Planning",`<span class="type">Published industrial parameters</span>
        <div class="case-reading">${pct(data.industrial.objective_reduction*100)} lower scheduling objective</div>
        <p>Compare preparation and filling schedules. The restricted plan used 43.75% fewer paired changeovers and met all four modeled due dates for ${amount(data.industrial.demand_liters,0)} L.</p>
        <a href="#industrial">Inspect production schedules</a>`)}
      ${panel("Predictive Intelligence",`<span class="type">Normalized observed retail sales</span>
        <div class="case-reading">${pct(data.predictive.wape)} WAPE</div>
        <p>Assess whether stockout history improves sales forecasts. LightGBM lowered WAPE by ${dec(data.predictive.improvement_pp)} percentage points across ${integer(data.predictive.series)} series over seven days.</p>
        <a href="#predictive">Review forecast performance</a>`)}
      ${panel("Supply Chain Strategy",`<span class="type">Synthetic monetary scenarios</span>
        <div class="case-reading">14.88% lower modeled outage cost</div>
        <p>Compare fixed sourcing with flexible sourcing and reserve capacity. During the simulated factory outage, flexible sourcing also raised fill rate by 2.16 pp.</p>
        <a href="#strategy">Compare sourcing policies</a>`)}
    </div>
    <p class="case-notice">Scheduling uses nonmonetary weights, forecasting scores normalized sales, and Strategy uses simulated BRL costs. Each result applies within its own study.</p>`;
}

async function render(page,{focus,changed=false}={}) {
  const request=++sequence;
  active=page;
  selector.value=page;
  if (changed) {
    status.textContent="Checking evidence";
    delete status.dataset.error;
    root.innerHTML='<p class="loading" role="status">Loading verified evidence…</p>';
    delete root.dataset.view;
  }
  try {
    let html;
    if (page==="workspace") html=workspace(await asset("brief"));
    if (page==="industrial") {
      const [data,view]=await Promise.all([asset(page),import("./industrial.js")]);
      html=view.industrial(data,state);
    }
    if (page==="predictive") {
      const [data,view]=await Promise.all([asset(page),import("./retail.js")]);
      html=view.predictive(data,state);
    }
    if (page==="strategy") {
      await verifiedJSON(receipt.strategy.path,receipt.strategy.sha256);
      html=title("Synthetic monetary scenarios","Supply Chain Strategy",
        "Compare sourcing and reserve capacity in a simulated network.")+
        '<iframe id="strategy-frame" src="strategy/index.html" title="Supply Chain Strategy planning modules"></iframe>';
    }
    if (request!==sequence) return;
    root.innerHTML=html;
    const daily=root.querySelector("#daily-details");
    if (daily) daily.open=state.dailyDetails;
    root.dataset.view=page;
    status.textContent="Verified evidence";
    delete status.dataset.error;
    if (focus) document.getElementById(focus)?.focus({preventScroll:true});
    else if (changed) {
      window.scrollTo(0,0);
      root.focus({preventScroll:true});
    }
  } catch (error) {
    if (request===sequence) fail(error);
  }
}

function fail(error) {
  delete root.dataset.view;
  status.textContent="Evidence unavailable";
  status.dataset.error="";
  root.replaceChildren();
  const heading=document.createElement("h1");
  heading.textContent="Evidence unavailable";
  const alert=document.createElement("p");
  alert.className="message";
  alert.setAttribute("role","alert");
  alert.textContent=error.message;
  root.append(heading,alert);
}

selector.addEventListener("change",()=>{location.hash=selector.value;});
root.addEventListener("change",event=>{
  const id=event.target.id;
  if (!["plan","week","pair","stage","event","cohort","dailyMethod"].includes(id)) return;
  state[id]=event.target.value;
  if (["plan","week","pair","stage"].includes(id)) state.event="";
  render(active,{focus:id});
});
root.addEventListener("toggle",event=>{
  if (event.target.id==="schedule-details") state.scheduleDetails=event.target.open;
  if (event.target.id==="daily-details") state.dailyDetails=event.target.open;
},true);
root.addEventListener("click",event=>{
  const jump=event.target.closest("[data-jump]");
  if (jump) {
    const section=document.getElementById(jump.dataset.jump);
    section.setAttribute("tabindex","-1");
    section.focus({preventScroll:true});
    section.scrollIntoView();
  }
  if (event.target.dataset.event!==undefined) {
    state.event=event.target.dataset.event;
    render(active,{focus:"event"});
  }
});
window.addEventListener("hashchange",()=>{
  if (location.hash==="#content" || !receipt) return;
  const page=route();
  if (active===page) return;
  try { localStorage.setItem("optimizer-case",page); } catch { /* Navigation remains available. */ }
  render(page,{changed:true});
});

try {
  receipt=manifest(await verifiedJSON("manifest.json",pin));
  await render(route());
} catch (error) {fail(error);}
