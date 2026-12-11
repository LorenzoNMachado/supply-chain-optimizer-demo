import assert from "node:assert/strict";
import {execFileSync} from "node:child_process";
import {createHash} from "node:crypto";
import {mkdtemp,readFile,rm} from "node:fs/promises";
import {tmpdir} from "node:os";
import {join} from "node:path";
import {fileURLToPath,pathToFileURL} from "node:url";
import {after,before,test} from "node:test";

const root=fileURLToPath(new URL("..",import.meta.url));
const temporary=await mkdtemp(join(tmpdir(),"case-release-"));
const folder=join(temporary,"site");
let evidence, release, load;
before(async()=>{
  execFileSync("python",["-S","scripts/build_case_dashboard.py","build",folder],{cwd:root});
  evidence=await import(pathToFileURL(join(folder,"evidence.js")));
  const pin=(await import(pathToFileURL(join(folder,"case-pin.js")))).default;
  const read=async path=>new Response(await readFile(join(folder,path)));
  release=evidence.manifest(await evidence.verifiedJSON("manifest.json",pin,read));
  load=async key=>{
    const item=release.assets[key];
    return evidence.validate(key,await evidence.verifiedJSON(item.path,item.sha256,read));
  };
});
after(async()=>{await rm(temporary,{recursive:true,force:true});});

test("landing and lazy cases match their verified evidence domains",async()=>{
  const [brief,industrial,retail]=await Promise.all(["brief","industrial","predictive"].map(load));
  assert.equal(evidence.rational(brief.industrial.demand_liters),2_700_948);
  assert.equal(industrial.objective_reduction,brief.industrial.objective_reduction);
  assert.equal(retail.result.metrics.all.lgb_sales_stock_history.raw.wape_pct,brief.predictive.wape);
  assert.equal(retail.result.cohorts.all.scored,350_000);
  assert.equal(retail.favorable_days,6);
  assert.equal(createHash("sha256").update(await readFile(join(folder,release.strategy.path))).digest("hex"),release.strategy.sha256);
});

test("bad digest, missing assets, and incompatible manifest fail closed",async()=>{
  await assert.rejects(evidence.verifiedJSON("industrial.json",release.assets.industrial.sha256,
    async()=>new Response("{}")),/checksum mismatch/);
  await assert.rejects(evidence.verifiedJSON("predictive.json",release.assets.predictive.sha256,
    async()=>new Response("",{status:404})),/could not be loaded/);
  assert.throws(()=>evidence.manifest({...release,version:"0.2.0"}),/incompatible/);
});

test("incomplete projection and malformed event intervals are rejected",async()=>{
  const industrial=await load("industrial");
  const retail=await load("predictive");
  retail.daily.pop();
  assert.throws(()=>evidence.validate("predictive",retail),/incompatible/);
  industrial.plans.optimized.events[0][7]="3/0";
  assert.throws(()=>evidence.validate("industrial",industrial),/incompatible/);
});
