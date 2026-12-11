import {releaseEvidenceSha256} from "./evidence-pin.js";
import {verifiedJSON, validateManifest, validateData, role, policyLabels} from "./model.js";
import * as views from "./views.js";

const root = document.querySelector("main");
const status = document.querySelector("#verification");
const toggle = document.querySelector(".nav-toggle");
const mobile = matchMedia("(max-width:800px)");
const routes = {
  overview: ["Executive Overview", []],
  network: ["Network & Allocation", ["network"]],
  disruption: ["Disruption Analysis", ["network","development"]],
  flexibility: ["Flexibility & Break-even", ["development"]],
  frontier: ["Cost–Service Frontier", []],
  forecasting: ["Forecasting & History", ["historical"]],
  methodology: ["Methodology", []],
};
const controls = {
  "overview-scope":"scope", "overview-scenario":"scenario", "overview-case":"caseId",
  "study-case":"caseId", "study-policy":"policy", "network-plant":"plant", "network-dc":"dc",
  "disruption-facility":"facility", "pricing-mode":"mode", "pricing-case":"caseId",
  "frontier-policy":"frontierPolicy", "frontier-stock":"stock",
  "history-partition":"partition", "history-scenario":"historicalScenario", "history-policy":"historicalPolicy",
};
const state = {scope:"confirmation",scenario:"outage",caseId:"long_full",policy:"flexible",plant:"all",dc:"all",
  facility:"plant:1",mode:"reserve",frontierPolicy:"both",stock:"all",partition:"test",historicalScenario:"normal",
  historicalPolicy:"C1",route:"",week:9,point:"",sensitivity:"reserve",prices:{valuation:1,qualification:0,freight:0,reserve:0}};
const data = {};
let view = "overview";
let sequence = 0;
let draw = null;
const promises = new Map();
const priceOverrides = new Map();

function load(key) {
  if (!promises.has(key)) {
    const asset = data.receipt.assets[key];
    const promise = verifiedJSON(asset.path,asset.sha256)
      .then(value => {data[key] = validateData(key,value);})
      .catch(error => {promises.delete(key); throw error;});
    promises.set(key,promise);
  }
  return promises.get(key);
}

function pricesForActiveCase() {
  const {baseCase,treatmentCase} = role(state.mode,state.caseId);
  const key = [state.mode,baseCase,treatmentCase].join("/");
  if (!priceOverrides.has(key)) {
    const current = data.overview.cases.find(item=>item.name === treatmentCase);
    priceOverrides.set(key,{valuation:current.penalty,qualification:current.qualification,freight:current.premium,reserve:current.reserve_price});
  }
  state.prices = priceOverrides.get(key);
}

function showError(error) {
  draw = null;
  status.textContent = "Evidence unavailable";
  status.dataset.error = "";
  root.replaceChildren();
  const heading = document.createElement("h1");
  heading.textContent = "Evidence unavailable";
  const detail = document.createElement("p");
  detail.className = "message";
  detail.setAttribute("role","alert");
  detail.textContent = error.message || "The evidence package is incomplete.";
  root.append(heading,detail);
}

function navigation() {
  document.querySelector("#location").textContent = routes[view][0];
  const current = document.querySelector('nav a[href="#'+view+'"]');
  document.querySelector("#location-group").textContent = current.closest(".nav-group").querySelector(".nav-heading").textContent;
  const policy = {overview:"Fixed vs flexible",network:policyLabels[state.policy],disruption:policyLabels[state.policy],
    flexibility:"Paired comparison",frontier:policyLabels[state.frontierPolicy] ?? "Fixed and flexible",
    forecasting:policyLabels[state.historicalPolicy]}[view] ?? "";
  document.querySelector("#policy-indicator").textContent = policy;
  for (const link of document.querySelectorAll("nav a")) {
    if (link.getAttribute("href") === "#"+view) link.setAttribute("aria-current","page");
    else link.removeAttribute("aria-current");
  }
}

function updateNavigationToggle() {
  const expanded = mobile.matches ? document.body.classList.contains("mobile-nav") : !document.body.classList.contains("shell-collapsed");
  toggle.setAttribute("aria-expanded",expanded);
  toggle.setAttribute("aria-label",expanded ? "Collapse navigation" : "Expand navigation");
}

function dismissMobileNavigation() {
  document.body.classList.remove("mobile-nav");
  updateNavigationToggle();
}

function labelScrollableTables() {
  root.querySelectorAll(".table-box").forEach(box=>{
    box.nextElementSibling.hidden = box.scrollWidth <= box.clientWidth;
  });
}

toggle.addEventListener("click",()=>{
  document.body.classList.toggle(mobile.matches ? "mobile-nav" : "shell-collapsed");
  updateNavigationToggle();
  requestAnimationFrame(()=>{draw?.(); labelScrollableTables();});
});
mobile.addEventListener("change",dismissMobileNavigation);
document.addEventListener("keydown",event=>{
  if (event.key === "Escape" && document.body.classList.contains("mobile-nav")) {
    dismissMobileNavigation();
    toggle.focus();
  }
});
document.querySelector(".sidebar").addEventListener("click",event=>{
  if (event.target.closest("a") && mobile.matches) dismissMobileNavigation();
});
updateNavigationToggle();

async function render({focusId, navigating = false} = {}) {
  const request = ++sequence;
  const page = view;
  draw = null;
  navigation();
  delete root.dataset.view;
  try {
    const needs = routes[page][1];
    if (needs.some(key=>!data[key])) root.innerHTML = '<p role="status" class="loading">Checking evidence for this section…</p>';
    await Promise.all(needs.map(load));
    if (request !== sequence) return;
    const section = views[page](data,state);
    root.innerHTML = typeof section === "string" ? section : section.html;
    root.dataset.view = page;
    if (page === "flexibility") views.updateFlexibility(data,state,root);
    draw = section.draw ?? null;
    requestAnimationFrame(() => {draw?.(); labelScrollableTables();});
    status.textContent = "Verified evidence";
    delete status.dataset.error;
    if (focusId) document.getElementById(focusId)?.focus({preventScroll:true});
    else if (navigating) {
      window.scrollTo({top:0,behavior:"instant"});
      root.focus({preventScroll:true});
    }
  } catch (error) {
    if (request === sequence) showError(error);
  }
}

root.addEventListener("change",event=>{
  const id = event.target.id;
  const inspection = {"network-route":"route","timeline-week":"week","frontier-point":"point","sensitivity-axis":"sensitivity"}[id];
  if (inspection) {
    state[inspection] = inspection === "week" ? Number(event.target.value) : event.target.value;
    if (inspection === "sensitivity") {views.updateFlexibility(data,state,root); labelScrollableTables();}
    else draw?.();
    return;
  }
  const field = controls[id];
  if (!field) return;
  state[field] = event.target.value;
  if (field === "mode" || field === "caseId") pricesForActiveCase();
  render({focusId:id});
});
root.addEventListener("input",event=>{
  if (!event.target.id.startsWith("price-")) return;
  state.prices[event.target.id.slice(6)] = event.target.valueAsNumber;
  views.updateFlexibility(data,state,root);
  labelScrollableTables();
});
root.addEventListener("toggle",labelScrollableTables,true);
window.addEventListener("resize",()=>requestAnimationFrame(()=>{draw?.(); labelScrollableTables();}));
window.addEventListener("hashchange",()=>{
  if (!data.overview) return;
  const target = location.hash.slice(1);
  if (target === "content") return;
  view = Object.hasOwn(routes,target) ? target : "overview";
  render({navigating:true});
});

try {
  data.receipt = validateManifest(await verifiedJSON("evidence.json",releaseEvidenceSha256));
  await load("overview");
  pricesForActiveCase();
  view = Object.hasOwn(routes,location.hash.slice(1)) ? location.hash.slice(1) : "overview";
  await render();
} catch (error) {
  showError(error);
}
