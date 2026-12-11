export const cases = {
  normal_single: "Normal · single alternate",
  normal_full: "Normal · full flexibility",
  half_outage_single: "50% outage · single alternate",
  full_outage_single: "Full 2-week outage · single alternate",
  long_full: "Full 4-week outage · full flexibility",
  long_ablation: "Full 4-week outage · one lane removed",
  long_callable: "Full 4-week outage · callable lanes",
  long_reserve: "Full 4-week outage · callable lanes + reserve",
  long_premium: "Full 4-week outage · BRL 35 freight premium",
  long_low_penalty: "Full 4-week outage · lower planning penalty",
  long_no_stock: "Full 4-week outage · no protection",
  long_high_stock: "Full 4-week outage · q=.98 protection",
};

export const scenarioLabels = {normal: "Normal operations", outage: "Factory outage"};
export const policyLabels = {fixed: "Fixed sourcing", flexible: "Flexible sourcing", A1: "Protected heuristic",
  B1: "Fixed MILP", C1: "Flexible MILP"};
export const stockLabels = {long_no_stock: "No protection", long_full: "q = 0.90", long_high_stock: "q = 0.98"};
const hashPattern = /^[a-f0-9]{64}$/;
const revisionPattern = /^[a-f0-9]{40}$/;
const partitions = ["overview", "development", "network", "historical"];
const modern = new Intl.NumberFormat("en", {maximumFractionDigits: 0});
const decimal = new Intl.NumberFormat("en", {minimumFractionDigits: 2, maximumFractionDigits: 2});
export const n = value => value == null ? "Unavailable" : modern.format(value);
export const num = value => value == null ? "Unavailable" : decimal.format(value);
export const cash = value => value == null ? "Unavailable" : `${value < 0 ? "−" : ""}BRL ${n(Math.abs(value))}`;
export const pct = value => value == null ? "Unavailable" : num(value * 100) + "%";
export const pp = value => value == null ? "Unavailable" : (value > 0 ? "+" : "") + num(value * 100) + " pp";
export const mean = items => items.length ? items.reduce((a, b) => a + b, 0) / items.length : null;

export function check(ok, error = "Evidence structure is incompatible with this release.") {
  if (!ok) throw new Error(error);
}

export async function verifiedJSON(url, expected, read = fetch) {
  check(globalThis.crypto?.subtle, "Evidence requires HTTPS or a local HTTP preview.");
  check(hashPattern.test(expected), "A required evidence checksum is unavailable.");
  const response = await read(url);
  check(response.ok, "A required evidence file could not be loaded.");
  const bytes = await response.arrayBuffer();
  const observed = [...new Uint8Array(await crypto.subtle.digest("SHA-256", bytes))]
    .map(byte => byte.toString(16).padStart(2, "0")).join("");
  check(observed === expected, "Evidence checksum mismatch. Reload an intact release package.");
  try {
    return JSON.parse(new TextDecoder().decode(bytes));
  } catch {
    throw new Error("Evidence file has an incompatible format.");
  }
}

function keysAre(value, keys) {
  return value && typeof value === "object" && Object.keys(value).sort().join("|") === [...keys].sort().join("|");
}

export function validateManifest(value) {
  check(value?.schema === 1 && value.version === "0.2.0" && keysAre(value.assets, partitions));
  check(value.interface_release === "0.2.0");
  for (const key of ["interface_base", "release_base", "integrity_revision", "confirmatory_revision", "development_revision"]) {
    check(revisionPattern.test(value[key]));
  }
  check(hashPattern.test(value.archive_manifest_sha256));
  for (const key of partitions) {
    check(value.assets[key].path === key + ".json" && hashPattern.test(value.assets[key].sha256));
  }
  return value;
}

const sideKeys = ["fixed", "flexible"];
const blocks = Array.from({length: 8}, (_, i) => i + 300);
const keys = Object.keys(cases);
const finite = number => typeof number === "number" && Number.isFinite(number);

export function validateData(part, value) {
  if (part === "overview") {
    check(value?.cases?.length === 12 && new Set(value.cases.map(row => row.name)).size === 12 &&
      value.cases.every(row => keys.includes(row.name)));
    check(value.primary?.length === 8 && value.primary.every(row => row.n === 77 &&
      [row.mean, row.lower, row.upper].every(finite)));
    check(value.frontier?.length === 6 && value.means?.length === 14 && value.coverage?.pairs === 96 &&
      value.standby?.comparisons?.incremental_reserve?.blocks?.length === 8);
    check(keysAre(value.route_classes,keys));
    for (const policyRoutes of Object.values(value.route_classes)) {
      check(keysAre(policyRoutes,sideKeys) && Object.keys(policyRoutes.fixed).length === 5);
      for (const [route,category] of Object.entries(policyRoutes.fixed)) {
        check(category === "incumbent" && policyRoutes.flexible[route] === "incumbent");
      }
      check(Object.entries(policyRoutes.flexible).every(([route,category])=>/^[1-3]-[1-5]$/.test(route) &&
        category === (Object.hasOwn(policyRoutes.fixed,route) ? "incumbent" : "alternative")));
    }
  } else if (part === "development") {
    const identities = new Set();
    check(Array.isArray(value) && value.length === 192);
    for (const row of value) {
      check(keys.includes(row.case) && sideKeys.includes(row.policy) && blocks.includes(row.index));
      check(["lost_sales_penalty", "total_with_options", "fill_rate", "committed_hours", "alternate_units",
        "qualified_lanes", "realized_operating_cost"].every(field => finite(row[field])));
      identities.add([row.case, row.policy, row.index].join("|"));
    }
    check(identities.size === 192);
  } else if (part === "network") {
    check(keysAre(value, keys));
    const grains = {plant: 3, dc: 5, sku: 20, lane: 15, week_plant: 72, week_dc: 120};
    for (const item of Object.values(value)) {
      check(keysAre(item, sideKeys));
      for (const group of Object.values(item)) {
        check(keysAre(group, Object.keys(grains)));
        for (const [axis, count] of Object.entries(grains)) {
          check(group[axis]?.length === count && new Set(group[axis].map(row => row.id)).size === count);
        }
      }
    }
  } else if (part === "historical") {
    check(value?.coverage?.test === 22 && value.economics?.length && value.scores?.length === 3);
    check(keysAre(value.windows,["test","validation"]) && Object.values(value.windows).every(dates=>
      Array.isArray(dates) && dates.length === 2 && dates.every(date=>/^\d{4}-\d{2}-\d{2}$/.test(date)) && dates[0] < dates[1]));
    check(value.windows.validation[1] < value.windows.test[0]);
  }
  return value;
}

export function role(mode, caseId) {
  const scenarios = {
    choice: [caseId, "fixed", caseId, "flexible"],
    reserve: ["long_callable", "flexible", "long_reserve", "flexible"],
    ablation: ["long_ablation", "flexible", "long_full", "flexible"],
    combined: ["long_reserve", "fixed", "long_reserve", "flexible"],
  };
  const selected = scenarios[mode];
  check(selected, "Unsupported decision comparison.");
  const [baseCase, basePolicy, treatmentCase, treatmentPolicy] = selected;
  return {baseCase, basePolicy, treatmentCase, treatmentPolicy};
}

export function match(rows, selection) {
  const result = [];
  for (const index of blocks) {
    const left = rows.find(row => row.index === index && row.case === selection.baseCase && row.policy === selection.basePolicy);
    const right = rows.find(row => row.index === index && row.case === selection.treatmentCase && row.policy === selection.treatmentPolicy);
    if (left && right) result.push({index, left, right});
  }
  return result.length === blocks.length ? result : [];
}

export function score(row, prices) {
  return row.realized_operating_cost - row.premium_cost + prices.valuation * row.lost_sales_penalty
    + prices.qualification * row.qualified_lanes + prices.freight * row.alternate_units
    + prices.reserve * row.committed_hours;
}

export function revalue(matched, prices) {
  if (!matched.length) return null;
  const factors = {qualification: "qualified_lanes", freight: "alternate_units", reserve: "committed_hours"};
  const rows = matched.map(({left, right, index}) => ({
    index, benefit: score(left, prices) - score(right, prices), fill: right.fill_rate - left.fill_rate,
    qualification: right.qualified_lanes - left.qualified_lanes, freight: right.alternate_units - left.alternate_units,
    reserve: right.committed_hours - left.committed_hours,
    released: right.released_reserve_hours - left.released_reserve_hours,
    used: right.used_reserve_hours - left.used_reserve_hours,
  }));
  const breakEven = Object.fromEntries(Object.keys(factors).map(key => {
    const denominator = rows.reduce((a, b) => a + b[key], 0);
    const gross = rows.reduce((a, b) => a + b.benefit + prices[key] * b[key], 0);
    return [key, {pooled: denominator > 0 ? gross / denominator : null, denominator,
      mean: mean(rows.filter(row => row[key] > 0).map(row => (row.benefit + prices[key]*row[key]) / row[key])),
      covered: rows.filter(row => row[key] > 0).length}];
  }));
  return {rows, benefit: mean(rows.map(row => row.benefit)), fill: mean(rows.map(row => row.fill)), breakEven};
}
