// Browser QA requires Playwright and axe-core as test-only dependencies.
import assert from "node:assert/strict";
import {createHash} from "node:crypto";
import {createRequire} from "node:module";
import {mkdir,writeFile} from "node:fs/promises";
import {join,resolve} from "node:path";

const [url,runner,browserPath,output] = process.argv.slice(2);
const require = createRequire(resolve(runner,"package.json"));
const {chromium} = require("playwright");
const axe = require.resolve("axe-core");
const browser = await chromium.launch({executablePath:browserPath==="-"?undefined:browserPath,headless:true,args:["--no-first-run"]});
const evidence = {browser:browser.version(),screens:[],states:[],unexpectedRequests:[],consoleErrors:[]};
const views = ["overview","network","disruption","flexibility","frontier","forecasting","methodology"];
await mkdir(output,{recursive:true});

async function open(page, view) {
  await page.goto(url+"#"+view);
  await page.waitForFunction(view=>document.querySelector("main").dataset.view === view,view);
}
async function choose(page,id,value) {
  await page.locator("#"+id).selectOption(value);
  await page.waitForFunction(([id,value])=>document.querySelector("#"+id)?.value === value,[id,value]);
}
async function contains(locator,text) {
  await locator.filter({hasText:text}).first().waitFor();
}

try {
  for (const width of [360,768,1280,1440]) {
    const height = width >= 1280 ? 960 : width === 768 ? 1024 : 820;
    const page = await browser.newPage({viewport:{width,height},deviceScaleFactor:1});
    const requests = new Set();
    page.on("pageerror",error=>evidence.consoleErrors.push(error.message));
    page.on("console",message=>{if(message.type()==="error") evidence.consoleErrors.push(message.text());});
    page.on("request",request=>{
      requests.add(request.url());
      if (new URL(request.url()).origin !== new URL(url).origin) evidence.unexpectedRequests.push(request.url());
    });
    for (const view of views) {
      requests.clear();
      await open(page,view);
      assert(await page.evaluate(()=>document.documentElement.scrollWidth <= innerWidth),view+" overflows at "+width);
      assert.equal(await page.locator("h1").count(),1);
      assert.equal(await page.locator('nav [aria-current="page"]').count(),1);
      assert(await page.locator("table").count()>0);
      if (width === 360 || width === 1440) {
        await page.evaluate(async()=>{await document.fonts.ready; await new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done)));});
        await page.screenshot({path:join(output,`${width}-${view}.png`),fullPage:true});
      }
      if (view === "overview") {
        assert(![...requests].some(value=>value.endsWith("/network.json")));
        await page.keyboard.press("Tab");
        assert.equal(await page.evaluate(()=>document.activeElement.className),"skip");
        await page.keyboard.press("Enter");
        assert.equal(await page.evaluate(()=>document.activeElement.id),"content");
      }
      await page.addScriptTag({path:axe});
      const accessibility = await page.evaluate(async()=>await window.axe.run({runOnly:{type:"tag",
        values:["wcag2a","wcag2aa","wcag21a","wcag21aa","wcag22aa"]}}));
      evidence.screens.push({width,height,view,violations:accessibility.violations.map(item=>({id:item.id,
        impact:item.impact,nodes:item.nodes.map(node=>({target:node.target,summary:node.failureSummary}))}))});
    }
    if(width === 360) {
      await open(page,"overview");
      const toggle = page.getByRole("button",{name:"Expand navigation"});
      await toggle.press("Enter");
      assert(await page.locator('nav a[href="#network"]').isVisible());
      await page.keyboard.press("Escape");
      assert.equal(await toggle.getAttribute("aria-expanded"),"false");
      assert(await page.locator(".table-overflow:visible").count()>0);
      await toggle.press("Enter");
      await page.locator('nav a[href="#network"]').press("Enter");
      await page.waitForFunction(()=>document.querySelector("main").dataset.view === "network");
      assert.equal(await toggle.getAttribute("aria-expanded"),"false");
      assert.equal(await page.evaluate(()=>document.activeElement.id),"content");
      evidence.states.push("keyboard mobile menu and responsive table guidance");
    }
    if(width === 1440) {
      await open(page,"overview");await choose(page,"overview-scenario","normal");
      await contains(page.locator("main"),"BRL 253,609");
      await contains(page.locator("main"),"−0.003 pp to +0.011 pp");
      await page.getByRole("button",{name:"Collapse navigation"}).press("Enter");
      assert.equal(await page.locator(".nav-toggle").getAttribute("aria-expanded"),"false");
      await page.getByRole("button",{name:"Expand navigation"}).press("Enter");
      await choose(page,"overview-scope","development");await choose(page,"overview-case","normal_single");
      await contains(page.locator("main"),"BRL 42,520");
      await open(page,"network");await choose(page,"study-case","long_full");await choose(page,"study-policy","fixed");
      await choose(page,"network-plant","1");await choose(page,"network-dc","3");
      await contains(page.locator("main"),"No shipments on the selected lanes");
      await choose(page,"study-policy","flexible");await page.locator("#network-plot").waitFor();
      await choose(page,"network-route","1-3");await contains(page.locator("#network-selection"),"Alternative");
      await page.locator('#network-plot [data-inspect="dc:4"]').click();
      await page.waitForFunction(()=>document.querySelector("#network-dc").value==="4");
      await contains(page.locator("#network-selection"),"DC 4 fill rate");
      await open(page,"disruption");await choose(page,"study-case","long_reserve");
      await choose(page,"disruption-facility","dc:3");await contains(page.locator("main"),"Weekly inventory and shortage");
      await page.locator('#timeline-plot [data-week="12"]').click();
      await contains(page.locator("#timeline-selection"),"Week 12");
      await choose(page,"timeline-week","24");await contains(page.locator("#timeline-selection"),"Week 24");
      await open(page,"flexibility");await contains(page.locator("main"),"BRL 93,615");
      await contains(page.locator("main"),"BRL 44.32/h");await contains(page.locator("main"),"BRL 44.37/h");
      await contains(page.locator("main"),"BRL 148.93/h");
      await contains(page.locator("#sensitivity-detail"),"Zero benefit at 44.37 BRL / committed hour");
      await choose(page,"sensitivity-axis","qualification");
      await contains(page.locator("#sensitivity-detail"),"does not change");
      await page.locator("#price-reserve").fill("50");await contains(page.locator("#valuation-results"),"Treatment increased modeled cost");
      await page.locator("#price-valuation").fill("");await contains(page.locator("#valuation-results"),"Enter a valid price");
      await page.locator("#price-valuation").fill("0.5");
      await page.locator("#price-qualification").fill("12000");
      await page.locator("#price-freight").fill("5");
      await contains(page.locator("#valuation-results"),"Treatment increased modeled cost");
      await choose(page,"pricing-mode","choice");await choose(page,"pricing-case","long_full");
      await contains(page.locator("#valuation-results"),"BRL 564,573");
      await choose(page,"pricing-mode","ablation");await contains(page.locator("#valuation-results"),"BRL 69,306");
      await choose(page,"pricing-mode","combined");await contains(page.locator("#valuation-results"),"BRL 323,750");
      await choose(page,"pricing-mode","reserve");
      assert.equal(await page.locator("#price-reserve").inputValue(),"50");
      await open(page,"frontier");await choose(page,"frontier-policy","flexible");await choose(page,"frontier-stock","long_high_stock");
      await contains(page.locator("main"),"96.25%");
      await contains(page.locator("#frontier-selection"),"Nondominated");
      await choose(page,"frontier-stock","all");await choose(page,"frontier-point","flexible-long_no_stock");
      await contains(page.locator("#frontier-selection"),"92.52%");
      await open(page,"forecasting");await choose(page,"history-partition","validation");await choose(page,"history-scenario","outage");
      await choose(page,"history-policy","B1");await contains(page.locator("main"),"Historical replay");
      assert.equal(await page.locator('table').first().locator('tbody tr').count(),1);
      await open(page,"methodology");await page.getByText("View checksums and manifest").press("Enter");
      await contains(page.getByRole("table",{name:"Browser asset checksums"}),"overview.json");
      await open(page,"network");await page.locator("summary").first().focus();await page.keyboard.press("Enter");
      assert(await page.locator("details").first().getAttribute("open") !== null);
      await open(page,"overview");await page.locator('nav a[href="#network"]').focus();await page.keyboard.press("Enter");
      await page.locator("h1").filter({hasText:"Network"}).waitFor();
      assert.equal(await page.evaluate(()=>document.activeElement.id),"content");
      evidence.states.push("all filters and price controls", "zero-volume lane", "empty numeric input",
        "published ratios and conditional sensitivity", "keyboard skip, navigation and table fallback", "deferred network data",
        "route, week and policy inspectors", "comparison-specific prices retained", "dated forecast scope and verified checksums");
    }
    await page.close();
  }
  const incompatible = await browser.newPage();
  const receipt = await (await fetch(url+"evidence.json")).json();
  const manifest = JSON.stringify({...receipt,interface_release:"0.2.0-rc.1"});
  const digest = createHash("sha256").update(manifest).digest("hex");
  await incompatible.route("**/evidence.json",route=>route.fulfill({contentType:"application/json",body:manifest}));
  await incompatible.route("**/evidence-pin.js",route=>route.fulfill({contentType:"text/javascript",body:`export const releaseEvidenceSha256="${digest}";`}));
  await incompatible.goto(url);
  await contains(incompatible.locator("main [role=alert]"),"incompatible");
  assert.equal(await incompatible.locator("main table").count(),0);
  await incompatible.close();
  evidence.states.push("digest-valid incompatible interface rejected");
  for (const [asset, response] of [["overview.json",{body:"{}"}],["evidence.json",{body:"{}"}],["overview.json",{status:404,body:"{}"}]]) {
    const page = await browser.newPage();
    await page.route("**/"+asset,route=>route.fulfill({status:200,contentType:"application/json",...response}));
    await page.goto(url);
    await page.locator("main [role=alert]").waitFor();
    assert.match(await page.locator("main [role=alert]").textContent(),/checksum mismatch|could not be loaded/);
    assert.equal(await page.locator("main table").count(),0);
    evidence.states.push(`${asset}: rejected ${response.status === 404 ? "missing asset" : "modified bytes"}`);
    await page.close();
  }
  assert.deepEqual(evidence.consoleErrors,[]);
  assert.deepEqual(evidence.unexpectedRequests,[]);
  assert.equal(evidence.screens.flatMap(row=>row.violations).length,0);
} finally {
  await browser.close();
  await writeFile(join(output,"browser-qa.json"),JSON.stringify(evidence,null,2)+"\n");
}
console.log("Dashboard checks passed across 28 view/width combinations.");
