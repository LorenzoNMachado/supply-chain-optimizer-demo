import {cohorts, dec, esc, integer, methods, metric, panel, pct, pp, select, table, title} from "./evidence.js";

const all = Object.entries(methods);
const palettes = ["#526789","#976b10","#8757a2","#365cb5","#087467","#a24a32"];
const exactPct = value => `${value}%`;

function dailyChart(data, selected) {
  const shown = ["lgb_sales","lgb_sales_stock_history",selected].filter((v,i,a)=>a.indexOf(v)===i);
  const sample = data.daily;
  const scores = sample.flatMap(row=>shown.map(name=>row.wape[name]));
  const lower = Math.floor(Math.min(...scores)/5)*5;
  const upper = Math.max(lower+5,Math.ceil(Math.max(...scores)/5)*5);
  const x = i=>55+i*107;
  const y = w=>156-126*(w-lower)/(upper-lower);
  const intervals = 4;
  const lines = shown.map(name=>{
    const color = palettes[Object.keys(methods).indexOf(name)];
    const points = sample.map((d,i)=>[x(i),y(d.wape[name]),d]);
    return {color, name, svg:`<polyline points="${points.map(p=>p.slice(0,2).join(",")).join(" ")}" fill="none" stroke="${color}" stroke-width="2.2"
        ${name==="lgb_sales"?'stroke-dasharray="6 4"':""}/>${points.map(([px,py,d])=>`<circle cx="${px}" cy="${py}" r="3.5" fill="${color}"><title>${esc(methods[name])} · ${d.target} · ${pct(d.wape[name],4)}</title></circle>`).join("")}`};
  });
  return `<div class="toolbar">${select("dailyMethod","Additional method",all,selected)}</div>
    <div class="plot-scroll" tabindex="0" role="region" aria-label="Scrollable daily WAPE chart">
      <svg class="wape-svg" role="img" aria-label="Daily observed-sales WAPE. Values for all six methods are in the table." viewBox="0 0 734 191">
      <text x="0" y="13">WAPE (%)</text>
      ${Array.from({length:intervals+1},(_,i)=>lower+i*(upper-lower)/intervals).map(v=>`<line class="axis" opacity=".45" x1="55" x2="697" y1="${y(v)}" y2="${y(v)}"/><text x="46" y="${y(v)+4}" text-anchor="end">${dec(v,1)}</text>`).join("")}
      ${sample.map((row,i)=>`<text x="${x(i)}" y="177" text-anchor="middle">${row.target.slice(5)}</text>`).join("")}
      ${lines.map(l=>l.svg).join("")}</svg>
      </div>
      <ul class="legend" aria-label="Forecast method legend">${lines.map(l=>`<li><i aria-hidden="true" class="line-key${l.name==="lgb_sales"?" dashed":""}" style="color:${l.color}"></i>${esc(methods[l.name])}</li>`).join("")}</ul>
      <details id="daily-details"><summary>Daily WAPE and scoring denominators</summary>
      ${table("Daily WAPE · common scored targets",["Target","Planned","Issued","Observed","Common","Observed sales",...all.map(([,v])=>v)],
      sample.map(row=>[row.target,integer(row.planned),integer(row.issued_all_methods),integer(row.observed_sales_targets),
        integer(row.cohorts.all.scored),row.cohorts.all.observed_sales_sum,
        ...all.map(([k])=>exactPct(row.wape[k]))]))}
      ${table("Daily matched stock-history contrast",["Origin","Target","WAPE improvement (pp)"],sample.map((d,i)=>[d.origin,d.target,resultContrast(data.result.daily_primary_improvements_pp[i])]))}
      </details>`;
}

const resultContrast = value => `${value>0?"+":""}${value}`;

export function predictive(data,state) {
  const result = data.result;
  const block = result.metrics[state.cohort];
  const count = result.cohorts[state.cohort];
  const order = [...all].sort(([a],[b])=>block[a].raw.wape_pct-block[b].raw.wape_pct);
  const main = result.metrics.all.lgb_sales_stock_history.raw;
  const sales = result.metrics.all.lgb_sales.raw;
  const chrono = data.timeline;
  const registered = {positive:"positive evidence",negative:"negative evidence",inconclusive:"inconclusive"};
  const intervals = order.map(([key,label])=>{
    const m = block[key];
    return [label,m.raw.coverage,m.calibrated.coverage,m.raw.width,m.calibrated.width,
      m.raw.pinball.join(" / "),m.calibrated.pinball.join(" / "),
      result.interval_criteria[state.cohort][key]?"Met":"Unmet"];
  });
  return title("Observed retail sales · Dingdong FreshRetailNet-50K","Predictive Intelligence",
    "Compare next-day forecasts of normalized observed sales across the frozen seven-day evaluation.")+
    `<div class="metrics" aria-label="Key forecast results">
      ${metric("Stock-history LightGBM WAPE",pct(main.wape_pct),`Sales-only LightGBM ${pct(sales.wape_pct)}`)}
      ${metric("Matched WAPE improvement",pp(result.primary_wape_improvement_pp),`${data.favorable_days} of ${data.daily.length} favorable days · ${registered[result.decision]}`)}
      ${metric("Common scored targets",integer(result.cohorts.all.scored),`${integer(data.series)} store–product series`)}
    </div>
    <nav class="case-tabs" aria-label="Predictive sections">
      <button type="button" data-jump="forecast-leaderboard">Forecast methods</button>
      <button type="button" data-jump="forecast-daily">Daily performance</button>
      <button type="button" data-jump="forecast-calibration">Interval calibration</button>
      <button type="button" data-jump="forecast-provenance">Execution and provenance</button>
    </nav>
    ${panel("Forecast methods",`<div class="toolbar">${select("cohort","Scored cohort",Object.entries(cohorts),state.cohort)}</div>
      <p class="section-explainer">${integer(count.scored)} commonly scored pair-days · ${dec(count.observed_sales_sum,3)} normalized sales as the WAPE denominator.</p>
      ${table("Six methods · sorted by observed-sales WAPE",["Method","WAPE","MAE","Signed bias","Signed bias %"],
      order.map(([m, label])=>{const a=block[m].raw;return [label,exactPct(a.wape_pct),a.mae,a.bias,exactPct(a.bias_pct)];}))}
      <p>Positive signed bias means overforecasting. Cohorts use the dataset's realized 06:00–22:00 stockout flags only for scoring.</p>`,{id:"forecast-leaderboard",hint:"Identical paired sample within each cohort"})}
    ${panel("Daily WAPE",dailyChart(data,state.dailyMethod)+
      "<p>June 30 was unfavorable for stock history. The matched threshold also required at least five favorable days.</p>",{id:"forecast-daily",hint:"Observed points · seven daily origins"})}
    ${panel("P10–P90 interval calibration",`<p>Showing ${esc(cohorts[state.cohort].toLowerCase())}. Calibration changes the interval bounds while preserving P50.
      The stock-history interval met the pooled criterion and missed it on days with zero recorded stockout hours from 06:00 to 22:00.</p>
      ${table("Raw and locked calibrated intervals",["Method","Raw coverage (share)","Calibrated coverage (share)","Raw width","Calibrated width",
        "Raw pinball P10 / P50 / P90","Calibrated pinball P10 / P50 / P90","Registered criterion"],intervals)}
      <p>Widths use normalized sales. The registered criterion jointly checks distance to 80% coverage, relative interval width and relative edge pinball loss.</p>`,
      {id:"forecast-calibration",hint:"Locked offsets from the official training partition"})}
    ${panel("Execution and provenance",`
      ${table("Frozen timeline",["Phase","From","Through"],[["Data for model fitting",chrono.first,chrono.fit_last],
        ["Interval calibration",chrono.calibration_first,chrono.calibration_last],["Calibration diagnostic",chrono.calibration_diagnostic_first,chrono.calibration_diagnostic_last],
        ["Official evaluation",chrono.evaluation_first,chrono.evaluation_last]])}
      <p>Each all-label LightGBM used ${integer(data.fit_rows.lgb_sales)} fitted observations. The available-label method used ${integer(data.fit_rows.lgb_available_labels)}. Each forecast used the previous day's close. The models stayed fixed across seven origins.</p>
      <p>The outcomes are normalized observed sales, including censored sales during stockouts. This short evaluation does not establish latent demand, replenishment savings or performance across retailers.</p>
      <details><summary>Source and frozen execution hashes</summary><dl>
        <dt>Dataset revision</dt><dd><a href="https://huggingface.co/datasets/Dingdong-Inc/FreshRetailNet-50K/tree/${esc(data.source_revision)}"><code>${esc(data.source_revision)}</code></a></dd>
        <dt>Executor</dt><dd><code>${esc(data.executor)}</code></dd>
        <dt>Protocol SHA-256</dt><dd><code>${esc(data.protocol_sha256)}</code></dd>
        <dt>Cohort SHA-256</dt><dd><code>${esc(data.cohort_sha256)}</code></dd>
        <dt>Calibration SHA-256</dt><dd><code>${esc(data.calibration_sha256)}</code></dd>
        <dt>Score SHA-256</dt><dd><code>${esc(data.score_sha256)}</code></dd></dl></details>`,
      {id:"forecast-provenance",hint:"Previous-day-close forecasts"})}`;
}
