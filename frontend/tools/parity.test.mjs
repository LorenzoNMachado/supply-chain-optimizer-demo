import {createHash} from "node:crypto";
import assert from "node:assert/strict";
import {execFileSync} from "node:child_process";
import {readFile} from "node:fs/promises";
import {test} from "node:test";
import {frontier, pairedLot, pricing, scheduleEvents, sourcing} from "../src/analysis.ts";
import {destination, routes} from "../src/navigation.ts";
import {format, money, percent, pp, quantity, score, share} from "../src/data.ts";

const root = new URL("../../",import.meta.url);
const staticRoot = new URL("runs/frontend/evidence/",root);
const asset = async path => JSON.parse(await readFile(new URL(path,staticRoot),"utf8"));
const zip = new URL("release/v0.3.0/optimizer-executive-v0.3.0.zip",root);
const sha = bytes => createHash("sha256").update(bytes).digest("hex");
assert.equal(sha(await readFile(zip)),"8571e4413da48c2a059c470fd6d8738173cbd537e98c58b588b00dffe3525fa8");
const source = execFileSync("python",["-S","-c","import sys; from zipfile import ZipFile; sys.stdout.buffer.write(ZipFile(sys.argv[1]).read('strategy/model.js'))",decodeURIComponent(zip.pathname.replace(/^\/([A-Z]:)/i,"$1"))]);
const legacy = await import(`data:text/javascript;base64,${source.toString("base64")}`);
const [industrial, predictive, overview, episodes, network, historical] = await Promise.all(["industrial.json","predictive.json","strategy/overview.json","strategy/development.json","strategy/network.json","strategy/historical.json"].map(asset));

test("The staged bytes match every approved domain receipt",async()=>{
  const manifest = await asset("manifest.json"), strategy = await asset("strategy/evidence.json");
  for (const [prefix, record] of [["",{...manifest.assets,strategy:manifest.strategy}],["strategy/",strategy.assets]]) {
    for (const {path,sha256} of Object.values(record)) assert.equal(sha(await readFile(new URL(prefix+path,staticRoot))),sha256);
  }
});

test("Gantt projections preserve exact intervals, lot pairs and weekly calendars",()=>{
  for (const [name, plan] of Object.entries(industrial.plans)) {
    for (const week of [1,2,3,4]) for (const pair of [1,2]) for (const stage of [1,2]) {
      assert.deepEqual(scheduleEvents(industrial,name,week,pair,stage),plan.events.filter(row=>row[0]===week&&row[1]===pair&&row[2]===stage));
    }
    for (const event of plan.events.filter(row=>row[3]==="run")) {
      const pair = pairedLot(plan.events,event);
      assert.deepEqual(pair.map(row=>row[2]),[1,2]);
      assert.equal(pair[0][8],pair[1][8]);
    }
    assert(plan.summary.weekly.every(row=>row.ending_backlog_packs==="0"&&row.due_liters===row.finished_liters));
  }
});

test("Confirmatory sourcing and daily forecast use the frozen denominators",()=>{
  const {cost,service,fixed,flexible} = sourcing(overview,"outage");
  assert.equal(cost.n,77);
  assert(Math.abs(-cost.mean_relative_effect * 100-14.8777648904579)<1e-9);
  assert(Math.abs(service.mean * 100-2.1581664975279757)<1e-9);
  assert(flexible.total_realized_modeled_cost < fixed.total_realized_modeled_cost);
  const pair = predictive.result.metrics.all;
  assert.equal(pair.lgb_sales_stock_history.raw.n,350000);
  assert(Math.abs(pair.lgb_sales.raw.wape_pct-pair.lgb_sales_stock_history.raw.wape_pct-predictive.result.primary_wape_improvement_pp)<1e-9);
  assert.equal(predictive.result.daily_primary_improvements_pp.filter(value=>value>0).length,6);
});

test("The React repricing adapter matches the approved ZIP for every role and varied prices",()=>{
  const sets = [{valuation:1,qualification:0,freight:0,reserve:0},{valuation:.5,qualification:250,freight:100,reserve:212},{valuation:0,qualification:500000,freight:35,reserve:20}];
  for (const mode of ["choice","reserve","ablation","combined"]) for (const item of overview.cases) for (const prices of sets) {
    assert.deepEqual(pricing(episodes,mode,item.name,prices),legacy.revalue(legacy.match(episodes,legacy.role(mode,item.name)),prices));
  }
  const loss = pricing(episodes,"choice","long_premium",{valuation:.5,qualification:0,freight:35,reserve:0});
  assert(loss.benefit < 0);
  assert.equal(pricing([],"reserve","long_full",sets[0]),null);
});

test("Scenario filters leave approved frontier status, eligibility and historical partitions intact",()=>{
  for (const policy of ["both","fixed","flexible"]) for (const stock of ["all","long_full","long_high_stock","long_no_stock"]) {
    assert.deepEqual(frontier(overview.frontier,policy,stock),overview.frontier.filter(x=>(policy==="both"||policy===x.policy)&&(stock==="all"||stock===x.case)));
  }
  for (const run of Object.keys(network)) for (const policy of ["fixed","flexible"]) {
    const eligible=overview.route_classes[run][policy];
    for (const lane of network[run][policy].lane) if (lane.shipments>0) assert(eligible[lane.id]);
  }
  assert(historical.windows.validation[1]<historical.windows.test[0]);
  assert.equal(historical.coverage.test,22);
});

test("All seventeen route IDs are distinct, deep-linkable and assigned to one group",()=>{
  assert.equal(routes.length,17);
  assert.equal(new Set(routes.map(route=>route.id)).size,17);
  for (const route of routes) assert.equal(destination(`#/${route.id}`),route);
});

test("Analytical display keeps counts, physical measures, percentages, BRL and model losses consistent",()=>{
  assert.equal(format(350000),"350,000");
  assert.equal(quantity(2700948),"2,700,948.00");
  assert.equal(percent(32.789823542950145),"32.79%");
  assert.equal(share(.9607),"96.07%");
  assert.equal(pp(.316753),"+0.32 pp");
  assert.equal(pp(-.003),"Less than 0.01 pp decrease");
  assert.equal(money(-1240.5),"−BRL 1,240.50");
  assert.equal(score(.019),"0.0190");
  assert.equal(score(-.00001),"0.0000");
  assert.equal(quantity(null),"Unavailable");
});
