// Private release candidate QA. Playwright and axe are development-only tools.
import assert from "node:assert/strict";
import {createRequire} from "node:module";
import {mkdir,writeFile} from "node:fs/promises";
import {join,resolve} from "node:path";

const [url,runner,browserPath,output] = process.argv.slice(2);
const require = createRequire(resolve(runner,"package.json"));
const {chromium} = require("playwright");
const axe = require.resolve("axe-core");
const browser = await chromium.launch({executablePath:browserPath==="-"?undefined:browserPath,headless:true,args:["--no-first-run"]});
const report = {browser:browser.version(),views:[],landingLayout:[],states:[],errors:[],unexpectedRequests:[]};
const criteria = {type:"tag",values:["wcag2a","wcag2aa","wcag21a","wcag21aa","wcag22aa"]};
await mkdir(output,{recursive:true});

async function view(page,name) {
  await page.waitForFunction(value=>document.querySelector("main")?.dataset.view===value,name);
}

async function change(page,id,value) {
  const field=page.locator("#"+id);
  await field.selectOption(value);
  await field.locator(`option[value="${value}"]:checked`).waitFor({state:"attached"});
}

async function checkLanding(page,width) {
  const links = ["industrial","predictive","strategy"];
  for (const text of ["14.10%","43.75%","32.79%","0.32 percentage points","14.88%"]) {
    assert((await page.locator(".case-grid").textContent()).includes(text));
  }
  for (const scale of [100,200]) {
    await page.evaluate(async scale=>{
      document.documentElement.style.fontSize=`${scale}%`;
      await document.fonts.ready;
    },scale);
    const errors=await page.evaluate(links=>{
      const panels=[...document.querySelectorAll(".case-grid > .panel")];
      const notice=document.querySelector(".case-notice").getBoundingClientRect();
      const inside=(inner,outer)=>inner.left>=outer.left && inner.top>=outer.top
        && inner.right<=outer.right && inner.bottom<=outer.bottom;
      const overlaps=(a,b)=>a.left<b.right && b.left<a.right && a.top<b.bottom && b.top<a.bottom;
      const issues=[];
      if (panels.length!==links.length || document.documentElement.scrollWidth>innerWidth) issues.push("page containment");
      for (const [i,panel] of panels.entries()) {
        const bounds=panel.getBoundingClientRect();
        const body=panel.querySelector(".panel-body");
        const caseLinks=[...panel.querySelectorAll("a")];
        if (caseLinks.length!==1 || caseLinks[0].getAttribute("href")!==`#${links[i]}`) issues.push(`case links ${i}`);
        for (const part of [panel.querySelector(".panel-header"),body,...body.children]) {
          if (!inside(part.getBoundingClientRect(),bounds) || part.scrollWidth>part.clientWidth+1) issues.push(`content ${i}`);
        }
        for (const link of caseLinks) {
          for (const line of link.getClientRects()) {
            if (!inside(line,bounds) || overlaps(line,notice) || panels.some(other=>other!==panel && overlaps(line,other.getBoundingClientRect()))) {
              issues.push(`overlapping link ${i}`);
            }
          }
        }
      }
      return issues;
    },links);
    assert.deepEqual(errors,[],`Landing geometry at ${width}px and ${scale}% text size`);
    report.landingLayout.push({width,textSizePercent:scale,links:links.length});
  }
  await page.evaluate(()=>document.documentElement.style.removeProperty("font-size"));
  for (const name of links) {
    await page.locator(`.case-grid a[href="#${name}"]`).click();
    await view(page,name);
    await change(page,"case-selector","workspace");
    await view(page,"workspace");
  }
}

try {
  for (const width of [1440,1280,768,360]) {
    const height=width>1000?1000:width===768?1024:844;
    const page=await browser.newPage({viewport:{width,height},deviceScaleFactor:1});
    page.on("pageerror",error=>report.errors.push(error.message));
    page.on("console",msg=>{if(msg.type()==="error") report.errors.push(msg.text());});
    page.on("request",req=>{if(new URL(req.url()).origin!==new URL(url).origin) report.unexpectedRequests.push(req.url());});
    for (const name of ["workspace","industrial","predictive","strategy"]) {
      await page.goto(url+"#"+name);
      await view(page,name);
      assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),`Page overflow ${name} ${width}`);
      assert.equal(await page.locator("#case-selector").inputValue(),name);
      if (name==="strategy") {
        const frame=page.frameLocator("#strategy-frame");
        await frame.locator('main[data-view="overview"]').waitFor();
        await frame.getByRole("heading",{name:"Executive Overview"}).waitFor();
        assert.equal(await frame.locator(".brand").isVisible(),false);
      } else {
        assert.equal(await page.locator("h1").count(),1);
      }
      await page.addScriptTag({path:axe});
      const violations=await page.evaluate(async rule=>(await window.axe.run({runOnly:rule})).violations
        .map(({id,nodes})=>({id,nodes:nodes.map(n=>({target:n.target,reason:n.failureSummary}))})),criteria);
      if (name==="industrial" || name==="predictive") assert(await page.locator("table").count()>=4);
      report.views.push({name,width,height,violations});
      if (width===1440 || width===360) {
        await page.evaluate(async()=>{await document.fonts.ready;await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));});
        await page.screenshot({path:join(output,`${width}-${name}.png`),fullPage:name==="workspace"});
        if (name==="industrial") {
          await page.getByRole("button",{name:"Production schedule"}).click();
          await page.screenshot({path:join(output,`${width}-schedule.png`)});
        }
        if (name==="predictive") {
          await page.getByRole("button",{name:"Daily performance"}).click();
          await page.screenshot({path:join(output,`${width}-daily.png`)});
        }
      }
      if (name==="workspace") await checkLanding(page,width);
    }
    if (width===1440) {
      await page.goto(url+"#industrial");
      await page.reload();
      await view(page,"industrial");
      await page.locator(".metrics").getByText("14.10%",{exact:true}).waitFor();
      await page.locator(".metrics").getByText("43.75%",{exact:true}).waitFor();
      await page.keyboard.press("Tab");
      await page.keyboard.press("Enter");
      assert.equal(await page.evaluate(()=>document.activeElement.id),"content");
      await change(page,"plan","baseline");
      await change(page,"week","4");
      await change(page,"pair","2");
      await change(page,"stage","2");
      await page.getByText("Resource calendar · Heuristic").waitFor();
      assert.equal(await page.locator(".schedule-svg text").filter({hasText:"P2 · Filling"}).count(),1);
      assert.equal(await page.locator(".schedule-svg text").filter({hasText:"Preparation"}).count(),0);
      await page.getByText("Event interval table").press("Enter");
      await page.locator("#schedule-details[open]").waitFor();
      const lot=await page.locator("#event option").filter({hasText:"lot"}).last().getAttribute("value");
      await change(page,"event",lot);
      await page.waitForFunction(()=>document.querySelector(".event-detail").textContent.includes("Preparation"));
      assert(await page.locator(".event-detail").textContent().then(x=>x.includes("Filling")));
      const first=page.locator(".event-bar").first();
      await first.click();
      await page.waitForFunction(()=>document.querySelector(".event-detail").textContent.includes("Full cleaning"));

      await change(page,"case-selector","predictive");
      await view(page,"predictive");
      await page.locator(".metrics").getByText("32.79%",{exact:true}).waitFor();
      await page.locator(".metrics").getByText("+0.32 pp",{exact:true}).waitFor();
      await change(page,"cohort","available");
      assert.match(await page.locator("#cohort option:checked").textContent(),/06:00–22:00/);
      await page.getByText("commonly scored pair-days").waitFor();
      await page.getByRole("row").filter({hasText:"LightGBM · sales + stock history"}).filter({hasText:"Unmet"}).waitFor();
      await change(page,"dailyMethod","lag7");
      await page.locator(".legend").getByText("Seasonal naïve").waitFor();
      await page.getByText("Daily WAPE and scoring denominators").press("Enter");
      await page.locator("#daily-details[open]").waitFor();
      await page.getByRole("row").filter({hasText:"2024-06-30"}).filter({hasText:"-0.0454"}).waitFor();
      await change(page,"case-selector","industrial");
      await view(page,"industrial");
      assert.equal(await page.locator("#week").inputValue(),"4");
      report.states.push("keyboard skip, lot and paired stages, all timeline filters, event chart selection, calibration cohort, daily methods and filter persistence");
    }
    await page.close();
  }
  for (const [name,file,corrupt] of [
    ["missing predictive projection","predictive.json",undefined],
    ["changed industrial projection","industrial.json","{}"],
    ["changed release manifest","manifest.json","{}"],
    ["changed Strategy evidence","evidence.json","{}"],
  ]) {
    const page=await browser.newPage();
    await page.route(`**/${file}`,route=>route.fulfill(corrupt===undefined?{status:404}:{status:200,body:corrupt}));
    const target=file==="predictive.json"?"predictive":file==="industrial.json"?"industrial":file==="evidence.json"?"strategy":"workspace";
    await page.goto(url+"#"+target);
    await page.getByRole("heading",{name:"Evidence unavailable"}).waitFor();
    assert(await page.getByRole("alert").isVisible());
    report.states.push(name);
    await page.close();
  }
} finally {
  await browser.close();
  await writeFile(join(output,"case-browser.json"),JSON.stringify(report,null,2)+"\n");
}
assert.deepEqual(report.errors,[]);
assert.deepEqual(report.unexpectedRequests,[]);
assert.deepEqual(report.views.flatMap(v=>v.violations),[]);
