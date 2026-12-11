export const groups = [
  {name: "Workspace", key: "workspace", items: [["overview", "Executive Overview"]]},
  {name: "Industrial Planning", key: "industrial", items: [["schedule", "Production Schedule"], ["capacity", "Capacity and Utilization"], ["fulfillment", "Demand Fulfillment"], ["objective", "Objective Analysis"]]},
  {name: "Predictive Intelligence", key: "predictive", items: [["performance", "Forecast Performance"], ["daily", "Daily Evaluation"], ["intervals", "Uncertainty and Calibration"], ["model", "Model Methodology"]]},
  {name: "Supply Chain Strategy", key: "strategy", items: [["network", "Network and Allocation"], ["disruption", "Disruption Analysis"], ["flexibility", "Flexibility and Break-even"], ["frontier", "Cost-Service Frontier"], ["forecasting", "Historical Forecasting"]]},
  {name: "Documentation", key: "docs", items: [["evidence", "Evidence and Provenance"], ["reproduction", "Reproduction"], ["attribution", "Data Attribution"]]},
] as const;

export type Group = typeof groups[number]["key"];
export type Route = typeof groups[number]["items"][number][0];
export const routes = groups.flatMap(group => [...group.items].map(([id, title]) => ({id, title, group: group.key, groupName: group.name})));
export type Destination = typeof routes[number];
export const destination = (hash: string) => routes.find(item => item.id === hash.replace(/^#\/?/, "")) ?? routes[0];
