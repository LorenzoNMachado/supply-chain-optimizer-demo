import assert from "node:assert/strict";
import {readFile} from "node:fs/promises";
import {test} from "node:test";
import {match, role, revalue, validateData, validateManifest, verifiedJSON} from "../dashboard/model.js";

const root = new URL("../runs/dashboard-ci/",import.meta.url);
async function asset(key) {
  return JSON.parse(await readFile(new URL(key+".json",root),"utf8"));
}
function close(a,b,epsilon=1e-5) {
  assert(Math.abs(a-b) < epsilon,`${a} vs ${b}`);
}

test("all projections use the sealed delivery manifest",async()=>{
  const receipt = validateManifest(await asset("evidence"));
  const {releaseEvidenceSha256} = await import(new URL("evidence-pin.js",root));
  const files = file=>new URL(file,root);
  async function read(file) {return new Response(await readFile(files(file)));}
  assert.deepEqual(await verifiedJSON("evidence.json",releaseEvidenceSha256,read),receipt);
  for (const [key,{path,sha256}] of Object.entries(receipt.assets)) {
    validateData(key,await verifiedJSON(path,sha256,read));
  }
  await assert.rejects(verifiedJSON("overview.json",receipt.assets.overview.sha256,() => new Response("{}")), /checksum mismatch/);
  await assert.rejects(verifiedJSON("overview.json",receipt.assets.overview.sha256,() => new Response("",{status:404})), /could not be loaded/);
  assert.throws(()=>validateManifest({...receipt,schema:2}),/incompatible/);
  assert.throws(()=>validateData("development",[]),/incompatible/);
});

test("confirmatory dashboard percentages and service use their published denominators",async()=>{
  const data = await asset("overview");
  const effect = (scenario,metric)=>data.primary.find(row=>row.contrast==="C1-B1" && row.scenario===scenario && row.metric===metric);
  close(-effect("normal","total_realized_modeled_cost").mean_relative_effect*100,10.2806921090988);
  close(-effect("outage","total_realized_modeled_cost").mean_relative_effect*100,14.8777648904579);
  close(effect("outage","fill_rate").mean*100,2.1581664975279757);
  for (const s of ["normal","outage"]) {
    const cost = effect(s,"total_realized_modeled_cost");
    assert(cost.lower < cost.mean && cost.mean < cost.upper);
  }
});

test("fixed-action reserve and combined gains match their respective roles",async()=>{
  const data = await asset("development");
  const cases = await asset("overview");
  const reserveCase = cases.cases.find(row=>row.name === "long_reserve");
  const prices = {qualification:0,freight:0,reserve:reserveCase.reserve_price,valuation:1};
  const reserve = revalue(match(data,role("reserve","long_full")),prices);
  const combined = revalue(match(data,role("combined","long_full")),prices);
  close(reserve.benefit,93614.57706346936);
  close(reserve.breakEven.reserve.mean,44.320758398749554);
  close(reserve.breakEven.reserve.pooled,44.37421806721686);
  close(combined.breakEven.reserve.mean,148.92877177223576);
  assert.equal(reserve.breakEven.qualification.pooled,null);
  assert(reserve.rows.every(row=>row.used<=row.released && row.released<=row.reserve));
  assert(revalue(match(data,role("reserve","long_full")),{...prices,reserve:50}).benefit<0);
  assert.equal(revalue(match([],role("reserve","long_full")),prices),null);
});

test("expensive freight rescoring preserves a documented negative outcome",async()=>{
  const data = await asset("development");
  const many = match(data,role("choice","long_premium"));
  assert.equal(many.length,8);
  const prices = {qualification:0,freight:35,reserve:0,valuation:1};
  close(revalue(many,prices).benefit,44699.316844136105);
  close(revalue(many,{...prices,valuation:.5}).benefit,-68397.642977,1e-3);
});

test("route classes agree with archived lane eligibility and positive flows",async()=>{
  const overview = await asset("overview");
  const flows = await asset("network");
  for (const [scenario,policies] of Object.entries(overview.route_classes)) {
    for (const [policy,lanes] of Object.entries(policies)) {
      for (const route of flows[scenario][policy].lane.filter(row=>row.shipments>0)) {
        assert(lanes[route.id],`${scenario}/${policy} ships on unclassified lane ${route.id}`);
      }
    }
  }
  assert.equal(overview.route_classes.long_full.flexible["1-3"],"alternative");
  assert.equal(overview.route_classes.long_full.fixed["1-3"],undefined);
  assert.equal(overview.route_classes.long_ablation.flexible["2-1"],undefined);
  const invalid = structuredClone(overview);
  invalid.route_classes.long_full.fixed["1-1"] = "alternative";
  assert.throws(()=>validateData("overview",invalid),/incompatible/);
});

test("historical ranges follow the frozen chronological partition",async()=>{
  const history = await asset("historical");
  assert.deepEqual(history.windows.test,["2011-07-04","2011-11-28"]);
  const invalid = {...history,windows:{...history.windows,validation:history.windows.test}};
  assert.throws(()=>validateData("historical",invalid),/incompatible/);
});
