import assert from "node:assert/strict";
import {createHash} from "node:crypto";
import {createServer} from "node:http";
import {mkdir, readFile, writeFile} from "node:fs/promises";
import {fileURLToPath} from "node:url";
import {extname, join, resolve, sep} from "node:path";
import {gzipSync} from "node:zlib";
import {parseArgs} from "node:util";
import {chromium} from "playwright";
import pixelmatch from "pixelmatch";
import pngjs from "pngjs";
import {routes} from "../src/navigation.ts";

const {PNG} = pngjs;
const repo = fileURLToPath(new URL("../../",import.meta.url));
const captured = join(repo,"docs/design/015-c/screenshots");
const output = join(repo,"runs/frontend/review");
const {values: options} = parseArgs({options:{record:{type:"boolean"},visual:{type:"boolean"},url:{type:"string"}}});
const mode = options.record ? "record" : options.visual ? "compare" : "check";
const deployed = options.url ? new URL(options.url) : null;
if (deployed) {
  assert(deployed.protocol === "https:" && !deployed.username && !deployed.password);
  assert(!deployed.hash && !deployed.search && deployed.pathname.endsWith("/"));
  assert(!options.record, "Record visual references from a local build.");
}
const axeSource = await readFile(new URL("../node_modules/axe-core/axe.min.js",import.meta.url),"utf8");
const mobileRoutes = new Set(["overview","schedule","performance","network","evidence"]);
const mime = {".html":"text/html; charset=utf-8",".js":"text/javascript; charset=utf-8",".css":"text/css; charset=utf-8",".json":"application/json",".woff2":"font/woff2",".md":"text/plain; charset=utf-8",".txt":"text/plain; charset=utf-8"};
const root = join(repo,"frontend/dist");
const report = {browser:null,viewports:[],screenshots:[],regressions:[],interactions:[],integrity:[],desktopTables:[],performance:{}};

const server = createServer(async (req,res) => {
  const path = new URL(req.url,"http://127.0.0.1").pathname;
  if (!path.startsWith("/workspace/")) {res.writeHead(404).end();return;}
  try {
    const name = decodeURIComponent(path.split("/").slice(2).join("/")) || "index.html";
    const target = resolve(root,name);
    if (!target.startsWith(root+sep)) {res.writeHead(404).end();return;}
    const bytes = await readFile(target);
    const type = extname(target);
    const compressed = type !== ".woff2" && /\bgzip\b/.test(req.headers["accept-encoding"]??"");
    const payload = compressed ? gzipSync(bytes,{level:9}) : bytes;
    res.writeHead(200,{"Content-Type":mime[type]??"application/octet-stream","Content-Length":payload.length,
      "Cache-Control":"no-store",...(compressed ? {"Content-Encoding":"gzip","Vary":"Accept-Encoding"} : {})}).end(payload);
  } catch {res.writeHead(404).end();}
});
await new Promise(resolveServer=>server.listen(0,"127.0.0.1",resolveServer));
const address = `http://127.0.0.1:${server.address().port}`;
const target = deployed?.href ?? `${address}/workspace/`;
const browser = await chromium.launch();
report.browser = browser.version();
await mkdir(output,{recursive:true});
if (mode === "record") await mkdir(captured,{recursive:true});

async function audit(page,label) {
  await page.addScriptTag({content:axeSource});
  const violations = await page.evaluate(async()=> (await window.axe.run({runOnly:{type:"tag",values:["wcag2a","wcag2aa","wcag21a","wcag21aa","wcag22aa"]}})).violations
    .map(result=>({id:result.id,nodes:result.nodes.map(node=>[node.target,node.failureSummary])})));
  assert.deepEqual(violations,[],label);
}

async function rendered(page,route) {
  await page.getByRole("heading",{name:route.title,exact:true}).waitFor({timeout:12000});
  await page.evaluate(async()=>{await document.fonts.ready; await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));});
}

async function noOverflow(page,width,label) {
  const actual = await page.evaluate(()=>document.documentElement.scrollWidth);
  assert(actual <= width,`${label}: ${actual}px document width exceeds ${width}px`);
}

async function visibleLedgerClipping(page) {
  return page.locator("main .table-scroll:visible").evaluateAll(regions=>regions.flatMap(region=>
    region.scrollWidth > region.clientWidth + 1 ? [[region.getAttribute("aria-label"), region.clientWidth, region.scrollWidth]] : []));
}

async function desktopLedgers() {
  for (const width of [1024,1280,1440]) {
    const page = await browser.newPage({viewport:{width,height:1050}});
    for (const route of routes) {
      await page.goto(`${target}#/${route.id}`);
      await rendered(page,route);
      assert.deepEqual(await visibleLedgerClipping(page),[],`${width}/${route.id} desktop ledger clipping`);
      report.desktopTables.push({width,route:route.id,clipped:0});
    }
    await page.close();
  }
}

async function take(page,file) {
  const actual = await page.screenshot({fullPage:true,animations:"disabled",caret:"hide"});
  if (mode === "record") await writeFile(join(captured,file),actual);
  if (mode === "compare") {
    const reference = PNG.sync.read(await readFile(join(captured,file)));
    const next = PNG.sync.read(actual);
    assert.equal(next.width,reference.width,`${file} width`);
    assert.equal(next.height,reference.height,`${file} height`);
    const delta = pixelmatch(reference.data,next.data,null,next.width,next.height,{threshold:.13});
    const ratio = delta/(next.width*next.height);
    assert(ratio<=.012,`${file}: ${(100*ratio).toFixed(2)}% changed pixels`);
    report.regressions.push({file,ratio});
  }
  report.screenshots.push(file);
}

async function reviewViews() {
  for (const theme of ["dark","light"]) for (const width of [1440,768,360]) {
    const context = await browser.newContext({viewport:{width,height:width===1440?1050:880},deviceScaleFactor:1,reducedMotion:"reduce"});
    await context.addInitScript(value=>localStorage.setItem("optimizer-theme",value),theme);
    const page = await context.newPage();
    page.setDefaultTimeout(8000);
    const failures = [], external = [];
    page.on("pageerror",error=>failures.push(error.message));
    page.on("console",message=>{if(message.type()==="error") failures.push(message.text());});
    page.on("request",request=>{if(!request.url().startsWith(target)) external.push(request.url());});
    for (const route of routes) {
      await page.goto(`${target}#/${route.id}`);
      await rendered(page,route);
      assert.equal(await page.locator("html").getAttribute("data-theme"),theme);
      await noOverflow(page,width,`${theme}/${route.id}`);
      if ((mode !== "check") && (width === 1440 || (width===360 && mobileRoutes.has(route.id)))) await take(page,`${theme}-${width}-${route.id}.png`);
      await audit(page,`${theme}/${width}/${route.id}`);
      if (width === 360) {
        const scale = await page.addStyleTag({content:"html {font-size:200% !important}"});
        await noOverflow(page,width,`${theme}/${route.id}/200%`);
        await scale.evaluate(element=>element.remove());
      }
      report.viewports.push({route:route.id,width,theme,axe:0,textScale:width===360?200:100});
    }
    assert.deepEqual(failures,[],`${theme}/${width} browser errors`);
    assert.deepEqual(external,[],`${theme}/${width} external requests`);
    await context.close();
  }
}

async function interactions() {
  const page=await browser.newPage({viewport:{width:1440,height:1050}});
  page.setDefaultTimeout(8000);
  const goto=async id=>{await page.goto(`${target}#/${id}`);await rendered(page,routes.find(route=>route.id===id));};
  await goto("overview");
  await page.getByRole("link",{name:"Skip to analysis"}).focus();
  await page.keyboard.press("Enter");
  assert.equal(await page.evaluate(()=>document.activeElement.id),"main-content");
  const group=page.getByRole("button",{name:"Industrial Planning",exact:true});
  assert.equal(await group.getAttribute("aria-expanded"),"false");
  assert.equal(await page.getByRole("button",{name:"Workspace",exact:true}).getAttribute("aria-expanded"),"true");
  await group.click(); assert.equal(await group.getAttribute("aria-expanded"),"true");
  await group.click(); assert.equal(await group.getAttribute("aria-expanded"),"false");
  await page.getByRole("button",{name:"Toggle navigation"}).click();
  assert.equal(await page.getByRole("button",{name:"Toggle navigation"}).getAttribute("aria-expanded"),"false");
  await group.click(); assert.equal(await group.getAttribute("aria-expanded"),"true");
  await page.getByRole("button",{name:"Switch to light theme"}).click();
  await page.getByRole("button",{name:"Normal operations",exact:true}).click();
  assert((await page.getByTestId("sourcing-overview").textContent()).includes("77"));
  await page.getByRole("button",{name:"Inspect 06/26"}).focus();
  assert((await page.getByTestId("day-readout").textContent()).includes("32.19%"));
  await page.getByRole("link",{name:"Inspect production schedule"}).click();
  await rendered(page,routes.find(route=>route.id==="schedule"));
  assert(await page.locator(".lane-narrow").first().isHidden());
  assert.equal(await group.getAttribute("aria-expanded"),"true");
  assert.equal(await page.getByRole("button",{name:"Workspace",exact:true}).getAttribute("aria-expanded"),"false");
  await page.getByRole("button",{name:"Week 2",exact:true}).click();
  await page.getByLabel("Resource pair").selectOption("2");
  await page.getByLabel("Product",{exact:true}).selectOption("1");
  await page.getByRole("button",{name:"Zoom in timeline"}).click();
  await page.getByRole("button",{name:"Earlier interval"}).click();
  await page.getByRole("button",{name:/Baseline, pair 2, Preparation track/}).press("ArrowRight");
  await page.getByRole("button",{name:"Next event",exact:true}).click();
  assert.match(await page.getByTestId("lot-readout").textContent(),/min/);
  await page.getByLabel("Stage",{exact:true}).selectOption("2");
  await page.getByText("Open filtered interval ledger",{exact:true}).click();
  assert(await page.getByRole("table",{name:"Archived event intervals"}).isVisible());
  report.interactions.push("keyboard, collapsed groups, themes, deep links, production filters, pan, zoom and event inspection");

  await goto("performance");
  await page.getByLabel("Scored cohort").selectOption("available");
  await page.getByLabel("Sort by").selectOption("bias_pct");
  const ranks = page.getByRole("table",{name:"Common sample within the selected cohort"});
  assert.equal(await ranks.getByRole("row").count(),7);
  assert.match(await ranks.getByRole("row").nth(1).getByRole("cell").nth(1).textContent(),/^-?\d+\.\d{4}$/);
  await goto("intervals");
  await page.getByLabel("Scored cohort").selectOption("available");
  assert((await page.getByRole("row",{name:/LightGBM.*sales \+ stock history/}).textContent()).includes("Unmet"));
  await goto("daily");
  await page.getByLabel("Additional series").selectOption("lag7");
  assert(await page.getByRole("list",{name:"Chart legend"}).getByText("Seasonal naïve",{exact:true}).isVisible());
  report.interactions.push("matched ranking, availability cohorts and additional daily series");

  await goto("network");
  await page.getByLabel("Plant",{exact:true}).selectOption("1");
  await page.getByLabel("Inspect a lane").selectOption({index:1});
  assert(await page.getByText("Mean dispatch",{exact:true}).isVisible());
  await page.locator(".network-drawing .diagram-action").filter({has:page.locator(".node")}).first().click();
  assert.equal(await page.getByLabel("Plant",{exact:true}).inputValue(),"all");
  await goto("disruption");
  await page.getByLabel("Facility",{exact:true}).selectOption("dc:1");
  await page.getByLabel("Inspect week").selectOption("11");
  assert(await page.getByRole("region",{name:"Event and week inspector"}).getByText("Pre-demand stock",{exact:true}).isVisible());
  await page.getByRole("button",{name:"Exploratory",exact:true}).click();
  assert(await page.getByRole("table",{name:"Eight paired development episodes"}).isVisible());
  await goto("flexibility");
  assert(Math.abs(Number(await page.getByTestId("net-benefit").getAttribute("data-value"))-93614.57706346936)<1e-6);
  await page.getByLabel("Comparison",{exact:true}).selectOption("choice");
  await page.getByLabel("Scenario",{exact:true}).selectOption("long_premium");
  await page.getByLabel("Lost-sales valuation multiplier",{exact:true}).fill("0.5");
  await page.getByLabel("Freight premium per unit (BRL)",{exact:true}).fill("35");
  assert(Number(await page.getByTestId("net-benefit").getAttribute("data-value")) < 0);
  await page.getByLabel("Vary one assumption").selectOption("freight");
  await page.getByLabel("Freight premium per unit (BRL)",{exact:true}).fill("");
  assert(await page.getByText("Enter a value inside the labeled range",{exact:false}).isVisible());
  await page.getByRole("button",{name:"Restore archived prices"}).click();
  assert(await page.getByTestId("net-benefit").isVisible());
  await goto("frontier");
  await page.getByLabel("Policies",{exact:true}).selectOption("fixed");
  assert.equal(await page.getByRole("table",{name:"Cost, fill and inventory"}).getByRole("row").count(),4);
  await goto("forecasting");
  await page.getByLabel("Replay window").selectOption("validation");
  await page.getByLabel("Replay policy").selectOption("B1");
  assert(await page.getByText(/2011-01-31 to 2011-06-27/).isVisible());
  report.interactions.push("facility and route inspection, timeline, strategy scope, price cases, negative economics, frontier and historical filters");
  await page.close();

  const phone=await browser.newPage({viewport:{width:360,height:880},isMobile:true,hasTouch:true});
  await phone.goto(target);
  await phone.getByRole("button",{name:"Toggle navigation"}).click();
  await phone.getByRole("button",{name:"Close navigation"}).waitFor();
  await phone.keyboard.press("Escape");
  await phone.getByRole("button",{name:"Toggle navigation",expanded:false}).waitFor();
  await phone.getByRole("button",{name:"Toggle navigation"}).click();
  await phone.getByRole("button",{name:"Industrial Planning",exact:true}).click();
  await phone.getByRole("link",{name:"Production Schedule",exact:true}).click();
  await rendered(phone,routes.find(route=>route.id==="schedule"));
  const range = phone.getByTestId("timeline-range");
  assert.equal(await range.textContent(),"0–1,800 min");
  assert.equal(await phone.getByLabel("Resource pair").inputValue(),"1");
  const track = phone.getByRole("button",{name:"Baseline, pair 1, Preparation track",exact:true});
  const clean = await track.locator(".timeline-event.clean").first().boundingBox();
  assert(clean);
  await phone.touchscreen.tap(clean.x + clean.width/2, clean.y + clean.height/2);
  assert.match(await phone.getByTestId("lot-readout").textContent(),/Baseline.*Full cleaning/);
  const lane = await track.boundingBox();
  const cdp = await phone.context().newCDPSession(phone);
  const start = {x:lane.x+lane.width*.8,y:lane.y+lane.height/2};
  const end = {x:lane.x+lane.width*.3,y:start.y};
  await cdp.send("Input.dispatchTouchEvent",{type:"touchStart",touchPoints:[start]});
  await cdp.send("Input.dispatchTouchEvent",{type:"touchMove",touchPoints:[end]});
  await cdp.send("Input.dispatchTouchEvent",{type:"touchEnd",touchPoints:[]});
  await phone.waitForFunction(()=>document.querySelector('[data-testid="timeline-range"]').textContent!=="0–1,800 min");
  await phone.getByRole("button",{name:"Full week"}).click();
  assert.equal(await range.textContent(),"0–8,550 min");
  assert((await phone.getByRole("button",{name:"Zoom in timeline"}).boundingBox()).height>=44);
  await phone.goBack();
  await rendered(phone,routes[0]);
  report.interactions.push("mobile drawer, touch hit targets, swipe pan, full week and browser history");
  await phone.close();
}

async function failClosed() {
  for (const [file, status, body, route] of [["manifest.json",200,"{}","overview"],["industrial.json",404,"","schedule"],["strategy/evidence.json",200,"{}","network"],["strategy/development.json",200,"[]","flexibility"]]) {
    const page=await browser.newPage();
    await page.route(`${target}${file}`,entry=>entry.fulfill({status,body,contentType:"application/json"}));
    await page.goto(`${target}#/${route}`);
    await page.getByRole("heading",{name:"Evidence unavailable",exact:true}).waitFor({timeout:12000});
    assert(await page.getByRole("alert").isVisible());
    report.integrity.push({file,status,rejected:true});
    await page.close();
  }
}

async function measure(name,url,heading) {
  const results=[];
  for (let i=0;i<3;i++) {
    const page=await browser.newPage({viewport:{width:1440,height:1050}});
    const start=performance.now();
    await page.goto(url,{waitUntil:"domcontentloaded"});
    await page.getByRole("heading",{name:heading,exact:true}).waitFor();
    await page.evaluate(()=>document.fonts.ready);
    const elapsed=Math.round(performance.now()-start);
    results.push(await page.evaluate(ms=>{
      const entries=[...performance.getEntriesByType("navigation"),...performance.getEntriesByType("resource")];
      const assets=entries.map(x=>({path:new URL(x.name).pathname,encodedBytes:x.encodedBodySize}));
      return {readyMilliseconds:ms,encodedBytes:assets.reduce((sum,item)=>sum+item.encodedBytes,0),assets};
    },elapsed));
    await page.close();
  }
  report.performance[name]=results;
}

async function verifyDeployment() {
  const inventory = await readFile(join(root,"SITE-SHA256SUMS"));
  const sha = bytes => createHash("sha256").update(bytes).digest("hex");
  const expected = new Map(inventory.toString("ascii").trim().split("\n").map(row => {
    const [digest, path] = row.split("  ");
    return [path, digest];
  }));
  expected.set("SITE-SHA256SUMS", sha(inventory));
  expected.set("", expected.get("index.html"));
  for (const [path, digest] of expected) {
    const url = new URL(path, deployed);
    const response = await fetch(url, {cache:"no-store", redirect:"error"});
    assert.equal(response.status, 200, url.href);
    assert.equal(sha(Buffer.from(await response.arrayBuffer())), digest, url.href);
  }
  report.deployment = {url:deployed.href, checksummedFiles:expected.size-1};
  console.log(`Verified ${expected.size-1} deployed files and the HTTPS entry point.`);
}

try {
  if (deployed) await verifyDeployment();
  await interactions();
  await failClosed();
  await reviewViews();
  await desktopLedgers();
  await measure(deployed ? "deployed" : "stable",target,"Executive Overview");
  console.log(`Validated ${report.viewports.length} theme and viewport combinations, ${report.desktopTables.length} desktop ledger layouts, ${report.screenshots.length} captures and four unavailable-evidence paths.`);
} finally {
  await browser.close();
  await new Promise(close=>server.close(close));
  await writeFile(join(output,deployed ? "deployment.json" : "qa.json"),JSON.stringify(report,null,2)+"\n");
}
