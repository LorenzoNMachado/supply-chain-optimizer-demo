import {useEffect, useId, useRef, useState, type ReactNode} from "react";
import {ArrowRight, ChevronDown} from "lucide-react";
import type {Route} from "./navigation";

export type Domain = "industrial" | "predictive" | "strategy" | "historical";
export const domainText: Record<Domain, string> = {industrial: "Modeled benchmark", predictive: "Observed sales", strategy: "Synthetic simulation", historical: "Historical sales proxy"};

export function Badge({domain}: {domain: Domain}) {
  return <span className={`badge ${domain}`}><i aria-hidden="true"/>{domainText[domain]}</span>;
}

export function Page({title, description, domain}: {title: string; description: string; domain?: Domain}) {
  return <header className="page-head"><div><h1>{title}</h1><p>{description}</p></div>{domain ? <Badge domain={domain}/> : null}</header>;
}

export function Panel({title, detail, children, action, domain, className = ""}: {
  title: string; detail?: string; children: ReactNode; action?: ReactNode; domain?: Domain; className?: string;
}) {
  const id = useId();
  return <section className={`panel ${className}`} aria-labelledby={id}><header className="panel-head">
    <div><h2 id={id}>{title}</h2>{detail ? <p>{detail}</p> : null}</div>{domain ? <Badge domain={domain}/> : null}
  </header><div className="panel-body">{children}</div>{action ? <footer className="panel-foot">{action}</footer> : null}</section>;
}

export function Drill({to, children}: {to: Route; children: ReactNode}) {
  return <a className="drill" href={`#/${to}`}>{children}<ArrowRight size={14} aria-hidden="true"/></a>;
}

export function Stats({items}: {items: {label: string; value: ReactNode; note?: string; tone?: string}[]}) {
  return <dl className="stats">{items.map(({label, value, note, tone}) => <div key={label}><dt>{label}</dt><dd className={tone}>{value}</dd>{note ? <dd className="stat-note">{note}</dd> : null}</div>)}</dl>;
}

export function FactList({items}: {items: [string, ReactNode][]}) {
  return <dl className="facts">{items.map(([name, value]) => <div key={name}><dt>{name}</dt><dd>{value}</dd></div>)}</dl>;
}

export function Select<T extends string>({label, value, options, onChange, id}: {
  label: string; value: T; options: readonly (readonly [T, string])[]; onChange: (value: T) => void; id?: string;
}) {
  return <label className="field"><span>{label}</span><span className="select"><select id={id} aria-label={label} value={value} onChange={event => onChange(event.target.value as T)}>
    {options.map(([key, title]) => <option key={key} value={key}>{title}</option>)}
  </select><ChevronDown size={15} aria-hidden="true"/></span></label>;
}

export function Segments<T extends string>({label, value, options, onChange}: {
  label: string; value: T; options: readonly (readonly [T, string])[]; onChange: (value: T) => void;
}) {
  return <div className="segments" role="group" aria-label={label}>{options.map(([key, name]) => <button key={key} type="button" aria-pressed={value === key} onClick={() => onChange(key)}>{name}</button>)}</div>;
}

export function DataTable({title, columns, rows, actions}: {title: string; columns: readonly string[]; rows: readonly ReactNode[][]; actions?: string}) {
  const scroll = useRef<HTMLDivElement>(null);
  const hintId = useId();
  const [overflow, setOverflow] = useState(false);
  const hasRows = rows.length > 0;
  useEffect(() => {
    const element = scroll.current;
    if (!hasRows || !element) return;
    const check = () => setOverflow(element.scrollWidth > element.clientWidth + 1);
    const observer = new ResizeObserver(check);
    observer.observe(element);
    const table = element.querySelector("table");
    if (table) observer.observe(table);
    check();
    return () => observer.disconnect();
  }, [hasRows]);
  if (!rows.length) return <p className="empty" role="status">No matching observations in the archived evidence.</p>;
  return <div className="ledger"><div ref={scroll} className="table-scroll" tabIndex={0} role="region" aria-label={title} aria-describedby={overflow ? hintId : undefined}><table>
    <caption>{title}</caption><thead><tr>{columns.map(column => <th key={column} scope="col" className={column === actions ? "table-action" : undefined}>{column}</th>)}</tr></thead>
    <tbody>{rows.map(([first, ...rest], row) => <tr key={row}><th scope="row">{first}</th>{rest.map((cell, index) => <td key={index} className={typeof cell === "number" || (typeof cell === "string" && /^(?:[+−-]?BRL |[+−-]?\d[\d.,%]*(?:\s(?:pp|h|L|packs|weeks))?$)/.test(cell)) ? "numeric" : undefined}>{cell}</td>)}</tr>)}</tbody>
  </table></div>{overflow ? <p id={hintId} className="table-hint">Scroll the table to see all columns.</p> : null}</div>;
}

export function Fold({title, children}: {title: string; children: ReactNode}) {
  return <details className="fold"><summary>{title}</summary><div>{children}</div></details>;
}

export function Legend({items}: {items: [string, string][]}) {
  return <ul className="legend" aria-label="Chart legend">{items.map(([className, label]) => <li key={label}><i className={className} aria-hidden="true"/>{label}</li>)}</ul>;
}
