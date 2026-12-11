import {check, verifiedJSON} from "./strategy/model.js";

export {verifiedJSON};
export const entries = {industrial:"BR-BEVERAGE-G1-7", predictive:"DINGDONG-FRESHRETAILNET", strategy:"SYNTHETIC-SUPPLY-CHAIN"};
export const methods = {
  lag7:"Seasonal naïve", mean7:"Moving average", ses:"Exponential smoothing",
  lgb_sales:"LightGBM · sales only", lgb_sales_stock_history:"LightGBM · sales + stock history",
  lgb_available_labels:"LightGBM · available labels",
};
export const cohorts = {all:"All observed sales", available:"No stockout, 06:00–22:00", censored_sales:"Stockout, 06:00–22:00"};
const hex = /^[a-f0-9]{64}$/;
const sha = /^[a-f0-9]{40}$/;
const matches = (v, keys) => v && Object.keys(v).sort().join() === [...keys].sort().join();
const number = value => typeof value === "number" && Number.isFinite(value);
const exact = /^-?\d+(?:\/[1-9]\d*)?$/;

export function rational(value) {
  check(typeof value === "string" && exact.test(value));
  const [a,b = "1"] = value.split("/");
  const val = Number(a) / Number(b);
  check(Number.isFinite(val));
  return val;
}

export function manifest(value) {
  check(value?.schema === 1 && value.version === "0.3.0" && sha.test(value.audit_base));
  check(matches(value.domains,Object.keys(entries)) && Object.entries(entries).every(([k,v])=>value.domains[k]===v));
  check(matches(value.assets,["brief","industrial","predictive"]) && value.strategy?.path==="strategy/evidence.json"
    && hex.test(value.strategy.sha256));
  for (const [key,item] of Object.entries(value.assets)) check(item.path===key+".json" && hex.test(item.sha256));
  return value;
}

export function validate(key,data) {
  check(data?.schema === 1);
  if (key==="brief") {
    check(data.industrial?.case==="G1-7" && rational(data.industrial.demand_liters)>0
      && number(data.industrial.objective_reduction) && data.predictive?.series===50000
      && number(data.predictive.wape) && number(data.predictive.improvement_pp));
    return data;
  }
  check(data.domain === entries[key] && sha.test(data.source_revision));
  if (key==="industrial") {
    check(data.case==="G1-7" && hex.test(data.workbook_sha256) && data.products?.length===5
      && matches(data.plans,["baseline","optimized"]));
    for (const {summary,ledger,events} of Object.values(data.plans)) {
      check(summary?.resources?.length===16 && summary.weekly?.length===4 && ledger?.length===20
        && events?.length===summary.events && summary.lots===250);
      for (const row of events) {
        const [w,p,s,kind,product,lot,start,end,volume] = row;
        check(row.length===9 && [1,2,3,4].includes(w) && [1,2].includes(p) && [1,2].includes(s)
          && ["run","clean","changeover"].includes(kind) && rational(start)>=0 && rational(end)>rational(start));
        check(kind==="run" ? Number.isInteger(lot) && lot>=1 && lot<=250 && Number.isInteger(product)
          && product>=0 && product<5 && rational(volume)>0 : lot===null && rational(volume)===0);
      }
    }
  } else {
    check(data.series===50000 && data.daily?.length===7 && data.methods.join()===Object.keys(methods).join()
      && sha.test(data.executor) && hex.test(data.protocol_sha256) && hex.test(data.score_sha256));
    const dates = data.daily.map(row=>row.target);
    check(new Set(dates).size===7 && dates[0]===data.timeline.evaluation_first && dates[6]===data.timeline.evaluation_last);
    for (const row of data.daily) check(row.planned===data.series && row.issued_all_methods===row.planned
      && row.cohorts?.all?.scored===row.planned && row.observed_sales_targets===row.planned
      && matches(row.wape,Object.keys(methods)) && Object.values(row.wape).every(number));
    check(matches(data.result.metrics,Object.keys(cohorts)) && number(data.result.primary_wape_improvement_pp));
    for (const c of Object.keys(cohorts)) {
      const rows = data.result.metrics[c];
      check(matches(rows,Object.keys(methods)));
      for (const variants of Object.values(rows)) {
        check(matches(variants,["raw","calibrated"]));
        for (const m of Object.values(variants)) check(m.n===data.result.cohorts[c].scored
          && [m.mae,m.wape_pct,m.bias_pct,m.coverage,m.width,...m.pinball].every(number));
      }
    }
  }
  return data;
}

export const esc = value => String(value).replace(/[&<>"']/g, x=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"})[x]);
export const dec = (value,digits=2) => typeof value==="number" && Number.isFinite(value)
  ? new Intl.NumberFormat("en",{maximumFractionDigits:digits,minimumFractionDigits:digits}).format(value)
  : "Unavailable";
export const integer = value=>dec(value,0);
export const amount = (value,digits=1)=>dec(rational(value),digits);
export const pct = (value,digits=2)=>dec(value,digits)+"%";
export const pp = (value,digits=2)=>(value>0?"+":"")+dec(value,digits)+" pp";
export const title = (type,heading,note)=>`<header class="page-head"><div><span class="type">${type}</span><h1>${heading}</h1><p class="note">${note}</p></div></header>`;
export const panel = (heading,body,{id="",hint=""}={})=>`<section class="panel" ${id?`id="${id}"`:""}><header class="panel-header"><h2>${heading}</h2>${hint?`<small>${hint}</small>`:""}</header><div class="panel-body">${body}</div></section>`;
export const metric = (name,value,note)=>`<div class="metric"><span>${name}</span><strong>${value}</strong><p>${note}</p></div>`;
export const select = (id,label,items,current)=>`<div class="control"><label for="${id}">${label}</label><select id="${id}">${items.map(([k,v])=>
  `<option value="${esc(k)}" ${String(current)===String(k)?"selected":""}>${esc(v)}</option>`).join("")}</select></div>`;
export const table = (caption, columns, rows)=>`<div class="table-box case-table" tabindex="0" role="region" aria-label="${esc(caption)}"><table><caption>${esc(caption)}</caption><thead><tr>${columns.map(c=>`<th scope="col">${c}</th>`).join("")}</tr></thead>
  <tbody>${rows.map(row=>`<tr>${row.map((cell,i)=>i===0?`<th scope="row">${cell}</th>`:`<td>${cell}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
