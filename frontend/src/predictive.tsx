import {use, useState} from "react";
import {caseAsset} from "./evidence";
import {cohorts, format, methods, percent, pp, score, share, type Cohort, type Method, type Predictive} from "./data";
import {ForecastChart, salesOnly, stockHistory} from "./forecast-chart";
import {DataTable, FactList, Fold, Page, Panel, Select, Stats} from "./ui";

const cohortOptions = Object.entries(cohorts) as [Cohort, string][];
const methodOptions = Object.entries(methods) as [Method, string][];

function Performance({data}: {data: Predictive}) {
  const [cohort, setCohort] = useState<Cohort>("all");
  const [sort, setSort] = useState<"wape_pct" | "mae" | "bias_pct">("wape_pct");
  const {metrics, primary_wape_improvement_pp, decision} = data.result;
  const selected = metrics[cohort];
  const order = data.methods.toSorted((a,b) => sort === "bias_pct" ? Math.abs(selected[a].raw[sort]) - Math.abs(selected[b].raw[sort]) : selected[a].raw[sort] - selected[b].raw[sort]);
  const max = Math.max(...order.map(key => selected[key].raw.wape_pct));
  const count = data.result.cohorts[cohort];
  return <><Page title="Forecast Performance" description="Compare six next-day methods on the same archived observed-sales targets." domain="predictive"/>
    <Stats items={[{label: "Stock-history WAPE", value: percent(metrics.all[stockHistory].raw.wape_pct), note: `Sales-only WAPE ${percent(metrics.all[salesOnly].raw.wape_pct)}`}, {label: "Matched stock-history gain", value: pp(primary_wape_improvement_pp), note: `${data.favorable_days} / 7 favorable days · ${decision}`}, {label: "Common targets", value: format(data.result.cohorts.all.scored), note: `${format(data.series)} store–product series`}]}/>
    <div className="layout inspect"><Panel title="Model ranking" detail="Raw scores · lower error is better"><div className="controls">
      <Select label="Scored cohort" value={cohort} options={cohortOptions} onChange={setCohort}/>
      <Select label="Sort by" value={sort} options={[["wape_pct", "WAPE"], ["mae", "MAE"], ["bias_pct", "Absolute bias %"]]} onChange={setSort}/></div>
      <DataTable title="Common sample within the selected cohort" columns={["Method", "WAPE", "MAE", "Signed bias", "Signed bias %"]} rows={order.map(key => {
        const row = selected[key].raw;
        return [methods[key], <span key="wape" className="table-measure"><span>{percent(row.wape_pct)}</span><i className="bar-track" aria-hidden="true"><i className={key === stockHistory ? "treatment" : "comparison"} style={{width: `${100 * row.wape_pct / max}%`}}/></i></span>, score(row.mae), score(row.bias), percent(row.bias_pct)];
      })}/>
      <p className="caption">Positive signed bias means overforecasting. Stockout flags are realized 06:00–22:00 observations used for scoring.</p>
      <Fold title="Full-precision rankings"><DataTable title="Archived method scores" columns={["Method", "WAPE", "MAE", "Signed bias", "Signed bias %"]} rows={order.map(key => [methods[key], `${selected[key].raw.wape_pct}%`, selected[key].raw.mae, selected[key].raw.bias, `${selected[key].raw.bias_pct}%`])}/></Fold>
    </Panel><Panel title="Matched feature contrast" detail="Stockout history is the difference between the two all-label LightGBM methods"><FactList items={[
      ["Selected cohort", cohorts[cohort]], ["Common targets", format(count.scored)], ["Observed-sales denominator", score(count.observed_sales_sum)],
      ["Sales only", percent(selected[salesOnly].raw.wape_pct)], ["With stock history", percent(selected[stockHistory].raw.wape_pct)], ["Registered pooled contrast", pp(primary_wape_improvement_pp)],
    ]}/><p className="caption">The registered contrast uses all matched observed sales.</p></Panel></div></>;
}

function DailyEvaluation({data}: {data: Predictive}) {
  const [extra, setExtra] = useState<Method>(stockHistory);
  const [cohort, setCohort] = useState<Cohort>("all");
  const scores = data.result.daily_primary_improvements_pp;
  return <><Page title="Daily Evaluation" description="Review the seven frozen forecast origins and the day-by-day stock-history contrast." domain="predictive"/>
    <div className="layout inspect"><Panel title="Daily WAPE" detail="Matched observed sales · fixed LightGBM models"><div className="controls"><Select label="Additional series" options={methodOptions} value={extra} onChange={setExtra}/></div><ForecastChart data={data} additional={extra}/></Panel>
    <Panel title="Stock-history contribution" detail="Positive differences favor the stock-history model"><DataTable title="Sales-only minus stock-history WAPE" columns={["Target", "Difference"]} rows={data.daily.map((row, i) => [row.target, pp(scores[i])])}/>
      <p className="caption">The registered threshold also required at least five favorable days.</p></Panel></div>
    <Panel title="Daily scoring ledger"><div className="controls"><Select label="Denominator cohort" value={cohort} options={cohortOptions} onChange={setCohort}/></div>
    <DataTable title="Coverage and denominators by origin" columns={["Origin → target", "Planned", "Issued", "Observed", "Cohort scored", "Observed sales"]}
      rows={data.daily.map(row => [`${row.origin} → ${row.target}`, format(row.planned), format(row.issued_all_methods), format(row.observed_sales_targets), format(row.cohorts[cohort].scored), score(row.cohorts[cohort].observed_sales_sum)])}/>
    <Fold title="Full-precision daily scores"><DataTable title="WAPE · pooled across availability cohorts" columns={["Target", ...data.methods.map(key => methods[key])]} rows={data.daily.map(row => [row.target, ...data.methods.map(key => `${row.wape[key]}%`)])}/></Fold></Panel></>;
}

function Calibration({data}: {data: Predictive}) {
  const [cohort, setCohort] = useState<Cohort>("all");
  const [method, setMethod] = useState<Method>(stockHistory);
  const block = data.result.metrics[cohort];
  const {raw, calibrated} = block[method];
  const width = Math.max(raw.width, calibrated.width);
  const bar = (label: string, value: number, limit: number, index: number, printed: string) => <div key={label} className="bar-row"><span>{label}</span><span className="bar-track" aria-hidden="true"><i className={index ? "treatment" : "comparison"} style={{width: `${100 * value / limit}%`}}/></span><strong>{printed}</strong></div>;
  return <><Page title="Uncertainty and Calibration" description="Compare archived P10–P90 interval coverage, width and pinball scores for each availability cohort." domain="predictive"/>
    <div className="controls"><Select label="Scored cohort" value={cohort} options={cohortOptions} onChange={setCohort}/><Select label="Forecast method" value={method} options={methodOptions} onChange={setMethod}/></div>
    <div className="layout"><Panel title="Central interval coverage" detail="80% nominal coverage"><div>{[raw, calibrated].map((item, index) => bar(index ? "Calibrated" : "Raw", item.coverage, 1, index, share(item.coverage)))}</div></Panel>
    <Panel title="Mean interval width" detail="Normalized observed-sales units"><div>{[raw, calibrated].map((item, index) => bar(index ? "Calibrated" : "Raw", item.width, width, index, score(item.width)))}</div></Panel></div>
    <Panel title="Registered interval criteria" detail="Locked calibration adjusts the bounds and preserves P50."><DataTable title="Raw and calibrated model scores" columns={["Method", "Raw coverage", "Calibrated coverage", "Raw width", "Calibrated width", "Criterion"]}
      rows={data.methods.map(key => [methods[key], share(block[key].raw.coverage), share(block[key].calibrated.coverage), score(block[key].raw.width), score(block[key].calibrated.width), data.result.interval_criteria[cohort][key] ? "Met" : "Unmet"])}/>
      <DataTable title={`Pinball scores · ${methods[method]}`} columns={["Estimate", "P10", "P50", "P90"]} rows={[["Raw", ...raw.pinball.map(score)], ["Calibrated", ...calibrated.pinball.map(score)]]}/>
      <Fold title="Exact coverage and interval width"><DataTable title="Archived interval measurements" columns={["Method", "Raw coverage share", "Calibrated coverage share", "Raw width", "Calibrated width"]} rows={data.methods.map(key => [methods[key], block[key].raw.coverage, block[key].calibrated.coverage, block[key].raw.width, block[key].calibrated.width])}/></Fold>
      <Fold title="All model pinball scores"><DataTable title="P10 / P50 / P90 by model" columns={["Method", "Raw", "Calibrated"]} rows={data.methods.map(key => [methods[key], block[key].raw.pinball.join(" / "), block[key].calibrated.pinball.join(" / ")])}/></Fold>
      <p className="caption">The criterion jointly checks distance to 80% coverage, relative interval width and edge pinball loss. Availability cohorts are retrospective.</p>
    </Panel></>;
}

function Model({data}: {data: Predictive}) {
  const t = data.timeline;
  return <><Page title="Model Methodology" description="Review frozen forecast origins, label scope and reproducibility." domain="predictive"/>
    <div className="layout"><Panel title="Training and evaluation chronology"><DataTable title="Frozen dates" columns={["Phase", "First date", "Last date"]} rows={[
      ["Fitting", t.first, t.fit_last], ["Calibration", t.calibration_first, t.calibration_last], ["Calibration diagnostic", t.calibration_diagnostic_first, t.calibration_diagnostic_last], ["Evaluation", t.evaluation_first, t.evaluation_last],
    ]}/><p>Each forecast uses the previous day's close. Fitted models stayed fixed across seven origins.</p></Panel>
    <Panel title="Label and interpretation"><FactList items={Object.entries(data.fit_rows).map(([key, value]) => [methods[key as Method], format(value)])}/>
      <p>Targets are normalized observed sales, including sales constrained by stockouts. This short correlated evaluation cannot establish latent demand or performance across retailers.</p></Panel></div>
    <Panel title="Frozen execution and data"><FactList items={[
      ["Source revision", <a href={`https://huggingface.co/datasets/Dingdong-Inc/FreshRetailNet-50K/tree/${data.source_revision}`}><code>{data.source_revision}</code></a>],
      ...Object.entries({Executor: data.executor, "Protocol SHA-256": data.protocol_sha256, "Cohort SHA-256": data.cohort_sha256, "Calibration SHA-256": data.calibration_sha256, "Score SHA-256": data.score_sha256, ...data.source_partition_sha256}).map(([label, digest]): [string, React.ReactNode] => [label, <code>{digest}</code>]),
    ]}/></Panel></>;
}

export default function PredictivePage({page}: {page: string}) {
  const data = use(caseAsset("predictive"));
  if (page === "daily") return <DailyEvaluation data={data}/>;
  if (page === "intervals") return <Calibration data={data}/>;
  if (page === "model") return <Model data={data}/>;
  return <Performance data={data}/>;
}
