import {useEffect, useRef, useState} from "react";
import {format} from "./data";
import {Legend} from "./ui";

export function usePlotWidth(fallback = 520) {
  const ref = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(fallback);
  useEffect(() => {
    const element = ref.current;
    if (!element) return;
    const observer = new ResizeObserver(([entry]) => setWidth(Math.max(230, Math.floor(entry.contentRect.width))));
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  return [ref, width] as const;
}

export type Line = {name: string; className: string; values: (number | null)[]};
export const short = (value: number) => value.toLocaleString("en-US", {notation: "compact", maximumFractionDigits: 1});

export function LinePlot({name, labels, lines, unit, selected, onSelect, height = 185, zero = false, stepFormat = short, band, legend = true}: {
  name: string; labels: string[]; lines: Line[]; unit: string; selected?: number; onSelect?: (index: number) => void;
  height?: number; zero?: boolean; stepFormat?: (value: number) => string;
  band?: [number, number]; legend?: boolean;
}) {
  const [ref, width] = usePlotWidth();
  const values = lines.flatMap(line => line.values.filter((value): value is number => value !== null));
  const min = Math.min(...values, ...(zero ? [0] : []));
  const max = Math.max(...values, ...(zero ? [0] : []));
  const tick = (max - min) > 7 ? Math.ceil((max - min) / 5) : Math.max(.5, Math.ceil((max - min) / 8) * 2);
  const low = Math.floor(min / tick) * tick;
  const high = Math.max(low + tick, Math.ceil(max / tick) * tick);
  const left = 44;
  const right = width - 20;
  const top = 18;
  const bottom = height - 29;
  const x = (index: number) => left + (right - left) * index / Math.max(1, labels.length - 1);
  const y = (value: number) => bottom - (bottom - top) * (value - low) / (high - low);
  const yTicks = Array.from({length: Math.round((high - low) / tick) + 1}, (_, index) => low + tick * index);
  const labelStride = labels.length > 12 ? Math.ceil(labels.length / (width > 600 ? 9 : 5)) : width < 370 ? 2 : 1;
  return <div className="line-chart">{legend ? <Legend items={lines.map(line => [line.className, line.name])}/> : null}
    <div className="plot" ref={ref}><svg role="img" aria-label={name} width="100%" height={height} viewBox={`0 0 ${width} ${height}`}
      onClick={onSelect && labels.length > 12 ? event => {
        const bounds = event.currentTarget.getBoundingClientRect();
        const point = (event.clientX - bounds.left) * width / bounds.width;
        onSelect(Math.max(0, Math.min(labels.length - 1, Math.round((point - left) / (right - left) * (labels.length - 1)))));
      } : undefined}>
      <text x="0" y="11" className="axis-title">{unit}</text>
      {band ? <rect className="plot-band" x={x(band[0])} width={Math.max(4, x(band[1]) - x(band[0]))} y={top} height={bottom - top}/> : null}
      {yTicks.map(value => <g key={value}><line className="grid-line" x1={left} x2={right} y1={y(value)} y2={y(value)}/><text x={left - 8} y={y(value) + 4} textAnchor="end">{stepFormat(value)}</text></g>)}
      {labels.map((label, i) => i % labelStride === 0 ? <text key={i} x={x(i)} y={bottom + 20} textAnchor="middle">{label}</text> : null)}
      {selected !== undefined ? <line className="selected-line" x1={x(selected)} x2={x(selected)} y1={top} y2={bottom}/> : null}
      {lines.map(line => <g className={line.className} key={line.name}>
        <path className="series" d={line.values.map((value, i) => value === null ? "" : `${i && line.values[i - 1] !== null ? "L" : "M"}${x(i)},${y(value)}`).join(" ")}/>
        {line.values.map((value, i) => value !== null && (labels.length < 13 || selected === i) ? <circle key={i} className="point" cx={x(i)} cy={y(value)} r={selected === i ? 4.8 : 3.3}><title>{labels[i]} · {line.name} · {format(value, 4)}</title></circle> : null)}
      </g>)}
    </svg>{onSelect && labels.length <= 12 ? <div className="point-targets" style={{left, right: 20, top, bottom: height - bottom}}>
      {labels.map((label, i) => <button key={i} type="button" aria-label={`Inspect ${label}`} aria-pressed={selected === i} onFocus={() => onSelect(i)} onClick={() => onSelect(i)}/>)}
    </div> : null}</div>
  </div>;
}
