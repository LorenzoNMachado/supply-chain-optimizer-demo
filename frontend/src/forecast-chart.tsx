import {useState} from "react";
import {LinePlot} from "./charts";
import {methods, percent, type Method, type Predictive} from "./data";

export const stockHistory: Method = "lgb_sales_stock_history";
export const salesOnly: Method = "lgb_sales";

export function ForecastChart({data, additional, compact = false}: {data: Predictive; additional?: Method; compact?: boolean}) {
  const [day, setDay] = useState<number>();
  const shown: Method[] = additional && additional !== stockHistory && additional !== salesOnly ? [salesOnly, stockHistory, additional] : [salesOnly, stockHistory];
  const names = ["Sales only", "With stock history", additional ? methods[additional] : ""];
  return <>
    <LinePlot name="Paired observed-sales WAPE by evaluation date" unit="WAPE" labels={data.daily.map(row => row.target.slice(5).replace("-", "/"))}
      height={compact ? 160 : 240} selected={day} onSelect={setDay} stepFormat={value => percent(value, Number.isInteger(value) ? 0 : 1)}
      lines={shown.map((key, index) => ({name: names[index], className: ["comparison", "treatment", "additional"][index], values: data.daily.map(row => row.wape[key])}))}/>
    <p className="readout" aria-live="polite" data-testid="day-readout">{day === undefined ? `${data.daily.length} evaluation days · ${data.favorable_days} favored stock history` :
      <><strong>{data.daily[day].target}</strong> · {shown.map((key, index) => `${names[index]} ${percent(data.daily[day].wape[key])}`).join(" · ")}</>}</p>
  </>;
}
