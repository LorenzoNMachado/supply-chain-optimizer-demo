import {use} from "react";
import {caseReceipt, RELEASE_SHA, staticUrl, strategyReceipt} from "./evidence";
import {Badge, DataTable, Drill, FactList, Fold, Page, Panel} from "./ui";

const approved = "https://github.com/LorenzoNMachado/supply-chain-optimizer-demo/tree/84a4862eb2977d8fe545f8ff6e310c2ea4316efd";

function Provenance() {
  const receipt = use(caseReceipt()), strategy = use(strategyReceipt());
  const assets = [{path:"manifest.json",sha256:RELEASE_SHA},...Object.values(receipt.assets),receipt.strategy,...Object.values(strategy.assets).map(item=>({...item,path:`strategy/${item.path}`}))];
  return <><Page title="Evidence and Provenance" description="Verify the receipts and interpretation boundaries behind each study."/>
    <div className="layout"><Panel title="Evidence classifications"><ul className="evidence-list"><li><Badge domain="industrial"/><small>G1–7 uses published industrial data and counterfactual schedules checked against the same physical scope.</small></li><li><Badge domain="predictive"/><small>FreshRetailNet uses normalized observed sales and seven fixed evaluation dates.</small></li><li><Badge domain="strategy"/><small>Sourcing experiments use a simulated network and modeled BRL costs.</small></li><li><Badge domain="historical"/><small>Weekly Online Retail II aggregates act as a sales proxy in the simulated network.</small></li></ul></Panel>
    <Panel title="Strategy study scope"><DataTable title="Paired experiment, replay and bound scope" columns={["Design","Coverage","Interpretation"]} rows={[
      ["Confirmatory","77 paired episodes per scenario","Matched protection and simultaneous 95% intervals"], ["Exploratory","8 paired episodes across 12 cases","Route, reserve, freight and inventory sensitivities"], ["Historical","22 contiguous test weeks","One correlated sales-proxy path"], ["Perfect-information reference","154 time-limited solves","Numerically qualified bounds"],
    ]}/><p className="caption">Strategy compares weekly decisions using released forecasts and events. Fixed sourcing uses incumbent lanes. Flexible sourcing adds eligible alternatives. Both policies enforce material balance, route, capacity and inventory constraints.</p></Panel></div>
    <Panel title="Digest chain" detail="The browser verifies referenced evidence before display"><DataTable title="Static assets and their SHA-256 values" columns={["Asset","Digest"]} rows={assets.map(item=>[<a key={item.path} href={staticUrl(item.path)}>{item.path}</a>,<code key="sha">{item.sha256}</code>])}/>
    <Fold title="Strategy revisions and archive"><FactList items={Object.entries({"Interface base":strategy.interface_base,"Evidence release base":strategy.release_base,"Evidence integrity":strategy.integrity_revision,"Confirmatory protocol":strategy.confirmatory_revision,"Development implementation":strategy.development_revision,"Original archive SHA-256":strategy.archive_manifest_sha256}).map(([label,digest])=>[label,<code>{digest}</code>])}/></Fold></Panel></>;
}

function Reproduction() {
  return <><Page title="Reproduction" description="Rebuild the static workspace and verify the approved release evidence locally."/>
    <div className="layout"><Panel title="Unified workspace build" detail="Python 3.13 and Node.js 22"><pre className="code-block" tabIndex={0} aria-label="Frontend build commands">{`cd frontend\nnpm ci\nnpm run evidence\nnpm run build\nnpm run preview`}</pre><p>The build copies digest-verified assets from the approved ZIP and produces a static site with a SHA-256 file inventory. Open the local preview at the URL printed by Vite.</p></Panel>
    <Panel title="Frozen v0.3.0 reference"><pre className="code-block" tabIndex={0} aria-label="Baseline reproduction commands">{`python -S scripts/build_case_dashboard.py build runs/repro-v030 --verify-zip release/v0.3.0/optimizer-executive-v0.3.0.zip\npython -m http.server 8000 --bind 127.0.0.1 --directory runs/repro-v030`}</pre><p><a href={`${approved}/docs/methodology/study-reproduction.md`}>Study methodology and historical reproduction requirements</a></p></Panel></div>
    <Panel title="Strategy calculation reference"><p>Archived figures preserve the paired policy roles and originally modeled units. Fixed-action sensitivity recalculates option charges and penalty valuation. The two archived reoptimization points come from separate solved dispatch.</p><Drill to="flexibility">Review fixed-action assumptions</Drill></Panel></>;
}

function Attribution() {
  return <><Page title="Data Attribution" description="Source terms, derived material and the software license."/>
    <div className="layout"><Panel title="Brazilian beverage production" domain="industrial"><p>Juan Piñeros, Alyne Toscano, Deisemara Ferreira and Reinaldo Morabito published the lot-sizing and scheduling inputs. This workspace shows reconciled parameters and modeled schedules.</p><p><a href="https://doi.org/10.17632/j2x3gbskfw.1">Mendeley Data, version 1</a> · <a href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a></p></Panel>
    <Panel title="Dingdong FreshRetailNet-50K" domain="predictive"><p>The archived projection contains aggregate scores and cohort denominators from the frozen retail evaluation.</p><p><a href="https://huggingface.co/datasets/Dingdong-Inc/FreshRetailNet-50K/tree/c374e85975c82816c495acfa904cc55ab14a47d3">Pinned dataset revision</a> · <a href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a></p></Panel>
    <Panel title="Online Retail II" domain="historical"><p>Daqing Chen's UCI dataset supplies filtered weekly aggregates used as a sales proxy in Strategy.</p><p><a href="https://doi.org/10.24432/C5CG6D">Dataset and citation</a> · <a href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a></p></Panel>
    <Panel title="Software and typeface"><p>The original application is distributed under MIT. Inter is distributed under SIL OFL 1.1. The client packages local React and Lucide dependencies.</p><p><a href={staticUrl("LICENSE")}>MIT application license</a> · <a href={staticUrl("strategy/inter-OFL.txt")}>Inter license</a> · <a href={staticUrl("THIRD-PARTY-LICENSES.txt")}>Bundled software notices</a></p><p><a href={staticUrl("ATTRIBUTION.md")}>Approved data and software attribution</a></p></Panel></div></>;
}

export default function Documentation({page}: {page: string}) {
  if (page === "reproduction") return <Reproduction/>;
  if (page === "attribution") return <Attribution/>;
  return <Provenance/>;
}
