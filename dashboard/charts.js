import {cash, n, pct, num} from "./model.js";

const fixed = "#526789";
const flexible = "#175cd3";
const short = value => new Intl.NumberFormat("en", {notation:"compact",maximumFractionDigits:1}).format(value);
const svg = (width, height, markup) =>
  `<svg class="chart" aria-hidden="true" focusable="false" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}">${markup}</svg>`;
const text = (x,y,label,anchor="start",style="") =>
  `<text x="${x}" y="${y}" text-anchor="${anchor}" class="${style}">${label}</text>`;
const line = (x1,y1,x2,y2,style) =>
  `<line x1="${x1}" x2="${x2}" y1="${y1}" y2="${y2}" class="${style}"/>`;

function chartBox(id, desktopHeight, mobileHeight) {
  const box = document.getElementById(id);
  const width = Math.max(228,box.clientWidth);
  return {box,width,height:width < 510 ? mobileHeight : desktopHeight};
}

function plot(width,height,{xMin,xMax,yMin,yMax,xTicks,yTicks,xLabel,yLabel,xFormat=n,yFormat=short}) {
  const left = width < 380 ? 47 : 62;
  const right = width - 20;
  const top = 28;
  const bottom = height - 49;
  const x = value => left+(value-xMin)/(xMax-xMin)*(right-left);
  const y = value => bottom-(value-yMin)/(yMax-yMin)*(bottom-top);
  const vertical = yTicks.map(value=>line(left,y(value),right,y(value),"grid-line") + text(left-7,y(value)+4,yFormat(value),"end")).join("");
  const horizontal = xTicks.map(value=>line(x(value),top,x(value),bottom,"grid-line") + text(x(value),bottom+18,xFormat(value),"middle")).join("");
  const axes = vertical + horizontal + line(left,top,left,bottom,"axis-line") + line(left,bottom,right,bottom,"axis-line")
    + text(left,15,yLabel,"start","axis-title") + text((left+right)/2,height-7,xLabel,"middle","axis-title");
  return {x,y,left,right,top,bottom,axes};
}

function connect(box,attribute,onSelect) {
  box.onclick = event => {
    const target = event.target.closest(`[data-${attribute}]`);
    if (target) onSelect(target.getAttribute(`data-${attribute}`));
  };
}

export function drawNetwork(id,region,routes,classes,state,choose) {
  const {box,width,height} = chartBox(id,321,285);
  const nodeWidth = width < 460 ? 71 : 108;
  const left = nodeWidth+4;
  const right = width-nodeWidth-4;
  const spread = (i,total) => 57+(i-1)*(height-82)/(total-1);
  const max = Math.max(...region.lane.map(row=>row.shipments),1);
  let markup = `<defs><marker id="lane-arrow" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" markerUnits="userSpaceOnUse" orient="auto"><path d="M0 0L8 4L0 8Z" fill="context-stroke"/></marker></defs>`
    + text(4,18,"Plants","start","axis-title") + text(width-4,18,width < 460 ? "DCs" : "Distribution centers","end","axis-title");
  for (const row of routes) {
    if (row.shipments <= 0) continue;
    const [plant,dc] = row.id.split("-").map(Number);
    const from = spread(plant,3), to = spread(dc,5);
    const route = `M${left} ${from} C${width*.43} ${from} ${width*.57} ${to} ${right} ${to}`;
    const selected = state.route === row.id ? " route-active" : "";
    markup += `<g class="route-group" data-inspect="route:${row.id}">
      <title>Plant ${plant} to DC ${dc} · ${classes[row.id]} · ${n(row.shipments)} units</title>
      <path class="route ${classes[row.id]}${selected}" stroke-width="${7*row.shipments/max}" d="${route}" marker-end="url(#lane-arrow)"/>
      <path class="route-hit" d="${route}"/></g>`;
  }
  for (const [kind,rows,x,total] of [["plant",region.plant,4,3],["dc",region.dc,right,5]]) {
    for (const row of rows) {
      const plant = kind === "plant";
      const label = plant ? "Plant" : "DC";
      const metric = plant ? pct(row.capacity_utilization) : pct(row.fill_rate);
      const selected = state[kind] === row.id;
      const y = spread(Number(row.id),total);
      markup += `<g class="node${selected ? " selected" : ""}" data-inspect="${kind}:${row.id}">
        <title>${label} ${row.id} · ${metric} ${plant ? "utilization" : "fill rate"}</title>
        <rect x="${x}" y="${y-18}" width="${nodeWidth}" height="36" rx="3"/>
        ${text(x+7,y-2,label+" "+row.id,"start","node-title")}${text(x+7,y+12,metric)}
      </g>`;
    }
  }
  box.innerHTML = svg(width,height,markup);
  connect(box,"inspect",choose);
}

export function drawTimeline(id,rows,curves,unit,exposure,week,choose) {
  const {box,width,height} = chartBox(id,308,260);
  const observed = Math.max(1,...rows.flatMap(row=>curves.map(([field])=>row[field])));
  const step = Math.pow(10,Math.floor(Math.log10(observed/4)));
  const max = Math.ceil(observed/(4*step))*4*step;
  const chart = plot(width,height,{xMin:1,xMax:24,yMin:0,yMax:max,xTicks:width<430?[1,6,12,18,24]:[1,4,8,12,16,20,24],
    yTicks:[0,max/4,max/2,max*3/4,max],xLabel:"Episode week",yLabel:unit});
  const {x,y,top,bottom} = chart;
  let shade = "";
  if (exposure) {
    const start = x(exposure.start-.5), end = x(exposure.end+.5);
    shade = `<rect class="outage-zone" x="${start}" y="${top}" width="${end-start}" height="${bottom-top}"/>`;
    if (width > 520) shade += text((start+end)/2,top+16,"Outage","middle","text-warn");
  }
  const series = curves.map(([field],i)=>`<polyline class="series series-${i ? "b" : "a dashed"}"
    points="${rows.map((row,j)=>`${x(j+1)},${y(row[field])}`).join(" ")}"/>`).join("");
  const marks = curves.map(([field],i)=>`<circle cx="${x(week)}" cy="${y(rows[week-1][field])}" r="4" fill="${i ? flexible : fixed}" stroke="white"/>`).join("");
  const hits = rows.map((row,i)=>{
    const start = x(Math.max(1,i+.5));
    const end = x(Math.min(24,i+1.5));
    return `<rect class="point-hit" data-week="${i+1}" x="${start}" y="${top}" width="${end-start}" height="${bottom-top}" fill="transparent">
      <title>Week ${i+1} · ${curves.map(([key,label])=>label+" "+n(row[key])).join(" · ")}</title></rect>`;
  }).join("");
  box.innerHTML = svg(width,height,shade+chart.axes+series+line(x(week),top,x(week),bottom,"cursor-line")+marks+hits);
  connect(box,"week",value=>choose(Number(value)));
}

export function drawFrontier(id,rows,full,selected,choose) {
  const {box,width,height} = chartBox(id,337,270);
  const costs = full.map(row=>row.operating_with_options);
  const xMin = Math.floor(Math.min(...costs)/100000)*100000;
  const xMax = Math.ceil(Math.max(...costs)/100000)*100000;
  const yMin = Math.floor(Math.min(...full.map(row=>row.fill_rate))*20)/20;
  const chart = plot(width,height,{xMin,xMax,yMin,yMax:1,xTicks:[xMin,(xMin+xMax)/2,xMax],
    yTicks:[yMin,yMin+(1-yMin)/3,yMin+(1-yMin)*2/3,1],xLabel:"Operating cost (BRL)",yLabel:"Fill rate",
    xFormat:value=>(value/1e6).toFixed(2)+"m",yFormat:value=>(value*100).toFixed(0)+"%"});
  const points = rows.map(row=>[chart.x(row.operating_with_options),chart.y(row.fill_rate)]);
  const marks = rows.map((row,i)=>{
    const [x,y] = points[i];
    const glyphClass = `point-${row.policy}${row.nondominated ? "" : " point-open"}`;
    const glyph = row.policy === "fixed" ? `<rect x="${x-5}" y="${y-5}" width="10" height="10" class="${glyphClass}" stroke-width="2"/>`
      : `<circle cx="${x}" cy="${y}" r="5.5" class="${glyphClass}" stroke-width="2"/>`;
    return `<g data-point="${i}" class="point-hit"><title>${row.policy} · ${cash(row.operating_with_options)} · ${pct(row.fill_rate)}</title>
      <circle cx="${x}" cy="${y}" r="15" fill="transparent"/>
      ${i === selected ? `<circle cx="${x}" cy="${y}" r="10" class="point-selected"/>` : ""}${glyph}</g>`;
  }).join("");
  box.innerHTML = svg(width,height,chart.axes+marks);
  box.onclick = event => {
    const rectangle = box.querySelector("svg").getBoundingClientRect();
    const distance = points.map(([x,y])=>Math.hypot(x-event.clientX+rectangle.left,y-event.clientY+rectangle.top));
    const nearest = Math.min(...distance);
    if (nearest <= 16) choose(distance.indexOf(nearest));
  };
}

export function sensitivityPlot(id,curve) {
  const {box,width,height} = chartBox(id,250,233);
  const low = Math.min(0,curve.from,curve.to,curve.current);
  const high = Math.max(0,curve.from,curve.to,curve.current);
  const pad = Math.max(1,(high-low)*.1);
  const ticks = [...new Set([low,0,high])];
  const chart = plot(width,height,{xMin:0,xMax:curve.end,yMin:low-pad,yMax:high+pad,
    xTicks:[0,curve.end/2,curve.end],yTicks:ticks,
    xLabel:curve.unit,yLabel:"Net modeled benefit (BRL)",xFormat:value=>value < 10 ? num(value) : short(value)});
  const {x,y,left,right,top,bottom} = chart;
  const path = `<path d="M${x(0)} ${y(curve.from)} L${x(curve.end)} ${y(curve.to)}" class="series series-b"/>`;
  const threshold = curve.crossing == null ? "" : `<circle cx="${x(curve.crossing)}" cy="${y(0)}" r="4" fill="#b42318"><title>Zero benefit at ${num(curve.crossing)}</title></circle>`;
  const current = `<circle cx="${x(curve.price)}" cy="${y(curve.current)}" r="5" fill="#175cd3" stroke="white"><title>Current price · ${cash(curve.current)}</title></circle>`;
  box.innerHTML = svg(width,height,chart.axes+line(left,y(0),right,y(0),"zero-line")
    + line(x(curve.price),top,x(curve.price),bottom,"cursor-line")+path+threshold+current);
}
