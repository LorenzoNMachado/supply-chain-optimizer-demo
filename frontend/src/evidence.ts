import {validate, manifest} from "../../dashboard/cases/evidence.js";
import {validateData, validateManifest, verifiedJSON} from "../../dashboard/model.js";
import type {Asset, CaseReceipt, StrategyReceipt, Industrial, Predictive, StrategySummary, Network, Episode, Historical} from "./data";

export const RELEASE_SHA = "14d18afb2f053a312c7831e7779c8529c2354acfdf4519aa1560f48b49828360";
const cache = new Map<string, Promise<unknown>>();
const fromRoot = (path: string) => new URL(path, new URL(import.meta.env.BASE_URL, location.href)).href;
export const staticUrl = fromRoot;

function stored<T>(key: string, load: () => Promise<T>): Promise<T> {
  const cached = cache.get(key);
  if (cached) return cached as Promise<T>;
  const result = load();
  cache.set(key, result);
  return result;
}

function checked(asset: Asset, prefix = "") {
  return verifiedJSON(fromRoot(prefix + asset.path), asset.sha256);
}

export const caseReceipt = () => stored("manifest", async () => manifest(await checked({path: "manifest.json", sha256: RELEASE_SHA})) as CaseReceipt);
export const strategyReceipt = () => stored("strategy", async () => validateManifest(await checked((await caseReceipt()).strategy)) as StrategyReceipt);
type Cases = {industrial: Industrial; predictive: Predictive};
type Strategy = {overview: StrategySummary; development: Episode[]; network: Network; historical: Historical};
export const caseAsset = <K extends keyof Cases>(key: K) => stored(key, async () => validate(key, await checked((await caseReceipt()).assets[key])) as Cases[K]);
export const strategyAsset = <K extends keyof Strategy>(key: K) => stored(key, async () => validateData(key, await checked((await strategyReceipt()).assets[key], "strategy/")) as Strategy[K]);
export const portfolio = () => stored("portfolio", () => Promise.all([caseAsset("industrial"), caseAsset("predictive"), strategyAsset("overview")]));
