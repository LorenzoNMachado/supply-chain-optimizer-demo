import {useId, useMemo, useRef, useState, type PointerEvent} from "react";
import {ChevronLeft, ChevronRight, Minus, Plus} from "lucide-react";
import {pairedLot, scheduleEvents} from "./analysis";
import {format, names, plans, quantity, rational, stages, type Industrial, type Interval, type Plan} from "./data";
import {DataTable, FactList, Fold, Legend, Panel, Segments, Select} from "./ui";

type Mark = {key: string; event: Interval; plan: Plan};
type Track = {plan: Plan; pair: number; stage: number; capacity: number; key: string; marks: Mark[]};
const planKeys = Object.keys(plans) as Plan[];
const weeks = Array.from({length: 4}, (_, i) => [String(i + 1), `Week ${i + 1}`] as const);

function title(data: Industrial, row: Interval) {
  const [, pair, stage, kind, product, lot, start, end] = row;
  return `${stages[stage]} · pair ${pair} · ${names[kind]}${product === null ? "" : ` · ${data.products[product]}`}${lot === null ? "" : ` · Lot ${lot}`} · ${start}–${end} min`;
}

export default function Gantt({data, compact = false}: {data: Industrial; compact?: boolean}) {
  const id = useId();
  const [narrow] = useState(() => matchMedia("(max-width: 520px)").matches);
  const touch = useRef<{id: number; x: number; y: number} | null>(null);
  const [week, setWeek] = useState("3");
  const [pair, setPair] = useState(compact || narrow ? "1" : "0");
  const [stage, setStage] = useState("0");
  const [product, setProduct] = useState("all");
  const [plan, setPlan] = useState<Plan | "compare">("compare");
  const [windowSize, setWindowSize] = useState(compact || narrow ? 1800 : 0);
  const [offset, setOffset] = useState(0);
  const [selected, setSelected] = useState<Mark | null>(null);

  const tracks = useMemo(() => planKeys.filter(key => plan === "compare" || plan === key).flatMap(key => {
    const events = scheduleEvents(data, key, Number(week), Number(pair), Number(stage), product === "all" ? null : Number(product));
    return data.plans[key].summary.resources.filter(row => row.week === Number(week) && (pair === "0" || row.pair === Number(pair)) && (stage === "0" || row.stage === Number(stage)))
      .map(row => {
        const prefix = `${key}-${row.pair}-${row.stage}`;
        const marks = events.filter(event => event[1] === row.pair && event[2] === row.stage).map((event, i) => ({key: `${prefix}-${i}`, event, plan: key}));
        return {plan: key, pair: row.pair, stage: row.stage, capacity: rational(row.calendar_capacity_min), key: prefix, marks};
      });
  }), [data, week, pair, stage, product, plan]);
  const calendar = Math.max(1, ...tracks.map(track => track.capacity));
  const span = Math.min(windowSize || calendar, calendar);
  const start = Math.min(offset, calendar - span);
  const end = start + span;
  const visible = (track: Track) => track.marks.filter(mark => rational(mark.event[6]) < end && rational(mark.event[7]) > start);
  const choices = tracks.flatMap(visible);
  const active = selected && choices.some(mark => mark.event === selected.event && mark.plan === selected.plan) ? selected :
    choices.find(mark => mark.plan === "optimized" && mark.event[3] === "run") ?? choices[0];
  const pairEvents = active ? pairedLot(data.plans[active.plan].events, active.event) : [];
  const activePosition = active ? choices.findIndex(mark => mark.event === active.event && mark.plan === active.plan) : -1;
  const reset = () => {setOffset(0); setSelected(null);};
  const zoom = (direction: number) => {
    const size = Math.max(120, Math.min(calendar, Math.round(span * (direction > 0 ? .5 : 2))));
    setWindowSize(size);
    setOffset(Math.max(0, Math.min(calendar - size, Math.round(start + (span - size) / 2))));
  };
  const keyFor = (marks: Mark[], current: Mark | undefined, shift: number) => {
    const index = marks.findIndex(mark => mark.event === current?.event && mark.plan === current.plan);
    setSelected(marks[index < 0 ? 0 : Math.max(0, Math.min(marks.length - 1, index + shift))] ?? null);
  };
  const pan = (minutes: number) => setOffset(Math.max(0, Math.min(calendar - span, Math.round(start + minutes))));
  function startTouch(event: PointerEvent<HTMLButtonElement>) {
    if (event.pointerType !== "touch" || !event.isPrimary) return;
    touch.current = {id: event.pointerId, x: event.clientX, y: event.clientY};
    event.currentTarget.setPointerCapture(event.pointerId);
  }
  function endTouch(event: PointerEvent<HTMLButtonElement>, marks: Mark[]) {
    const origin = touch.current;
    if (!origin || origin.id !== event.pointerId) return;
    touch.current = null;
    const dx = event.clientX - origin.x, dy = event.clientY - origin.y;
    const bounds = event.currentTarget.getBoundingClientRect();
    if (Math.abs(dx) >= 24 && Math.abs(dx) > Math.abs(dy)) {pan(-dx / bounds.width * span); return;}
    if (Math.abs(dx) > 10 || Math.abs(dy) > 10) return;
    const time = start + (event.clientX - bounds.left) / bounds.width * span;
    const tolerance = span * 12 / bounds.width;
    let best: Mark | undefined;
    let distance = tolerance;
    for (const mark of marks) {
      const next = Math.max(0, rational(mark.event[6]) - time, time - rational(mark.event[7]));
      if (next <= distance) {best = mark; distance = next;}
    }
    if (best) setSelected(best);
  }
  const lot = active?.event[5];
  const info = active ? <><strong>{plans[active.plan]}{lot === null ? "" : ` · Lot ${lot}`} </strong>{active.event[4] === null ? "" : `${data.products[active.event[4]]} · `}{active.event[3] === "run" ? `${quantity(rational(active.event[8]))} L · ` : ""}{names[active.event[3]]} · {quantity(rational(active.event[6]))}–{quantity(rational(active.event[7]))} min</> : "No archived events in this window.";
  const controls = <div className="controls timeline-controls">
    <Segments label="Schedule week" options={weeks} value={week} onChange={value => {setWeek(value); reset();}}/>
    {compact ? <button className="button" type="button" onClick={() => {setPair(pair === "1" ? "2" : "1"); reset();}}>Pair {pair}</button> : <>
      <Select label="Plans" value={plan} options={[["compare", "Compare both"], ...planKeys.map(key => [key, plans[key]] as const)]} onChange={value => {setPlan(value); reset();}}/>
      <Select label="Product" value={product} options={[["all", "All products"], ...data.products.map((item, i) => [String(i), item] as const)]} onChange={value => {setProduct(value); reset();}}/>
      <Select label="Resource pair" value={pair} options={[["0", "All pairs"], ["1", "Pair 1"], ["2", "Pair 2"]]} onChange={value => {setPair(value); reset();}}/>
      <Select label="Stage" value={stage} options={[["0", "Both stages"], ["1", "Preparation"], ["2", "Filling"]]} onChange={value => {setStage(value); reset();}}/>
    </>}
    <div className="timeline-tools" role="group" aria-label="Timeline viewport">
      <button className="icon" type="button" aria-label="Zoom in timeline" disabled={span <= 120} onClick={() => zoom(1)}><Plus size={15}/></button>
      <button className="icon" type="button" aria-label="Zoom out timeline" disabled={span >= calendar} onClick={() => zoom(-1)}><Minus size={15}/></button>
      <button className="icon" type="button" aria-label="Earlier interval" disabled={!start} onClick={() => pan(-Math.round(span / 2))}><ChevronLeft size={16}/></button>
      <button className="icon" type="button" aria-label="Later interval" disabled={end >= calendar} onClick={() => pan(Math.round(span / 2))}><ChevronRight size={16}/></button>
      <output className="caption tabular" aria-label="Visible time range" data-testid="timeline-range">{format(start)}–{format(end)} min</output>
      {!compact ? <button className="button" type="button" onClick={() => {setWindowSize(0); setOffset(0);}}>Full week</button> : null}
    </div>
  </div>;
  const timeline = <div className="timeline">
    {controls}<Legend items={[["run", "Production"], ["changeover", "Setup"], ["clean", "Cleaning"]]}/>
    <p className="sr-only" id={id}>Press Enter to inspect the first interval on a track. Use left and right arrows to move within the track. On touch screens, tap an interval or swipe to move through a zoomed week.</p>
    <div className="timeline-grid">{tracks.map(track => {
      const marks = visible(track);
      const capacity = Math.max(0, Math.min(100, 100 * (track.capacity - start) / span));
      return <div key={track.key} className="timeline-row"><span className="timeline-name"><span className="lane-wide">{plans[track.plan]}</span><span className="lane-narrow">{track.plan === "baseline" ? "Baseline" : "Restricted"}</span><small className="lane-wide">{compact ? "" : `Pair ${track.pair} · `}{stages[track.stage]}</small><small className="lane-narrow">P{track.pair} · {track.stage === 1 ? "Prep" : "Fill"}</small></span>
        <button type="button" className="timeline-lane" disabled={!marks.length && span >= calendar} aria-describedby={id}
          aria-label={`${plans[track.plan]}, pair ${track.pair}, ${stages[track.stage]} track`}
          onPointerDown={startTouch} onPointerUp={event => endTouch(event,marks)} onPointerCancel={() => {touch.current = null;}}
          onClick={event => {if (event.detail === 0 && marks.length) setSelected(marks[0]);}}
          onKeyDown={event => {if (event.key === "ArrowLeft" || event.key === "ArrowRight") {event.preventDefault(); keyFor(marks, active, event.key === "ArrowLeft" ? -1 : 1);}}}>
          {capacity < 100 ? <span className="unavailable" style={{left: `${capacity}%`, right: 0}} aria-hidden="true"/> : null}
          {marks.map(mark => {
            const time = Math.max(start, rational(mark.event[6]));
            const duration = Math.min(end, rational(mark.event[7])) - time;
            const highlight = mark.event === active?.event ? " active" : mark.plan === active?.plan && pairEvents.includes(mark.event) ? " paired" : "";
            return <span key={mark.key} className={`timeline-event ${mark.event[3]}${highlight}`} title={title(data, mark.event)} aria-hidden="true"
              style={{left: `${100 * (time - start) / span}%`, width: `${100 * duration / span}%`}} onClick={() => setSelected(mark)}/>;
          })}
        </button></div>;
    })}<div className="timeline-axis"><span/><div>{Array.from({length: 5}, (_, index) => <span key={index}>{format(start + span * index / 4)}</span>)}</div></div></div>
    <p className="timeline-touch-hint caption">Tap a bar to inspect it. Swipe to move through a zoomed week.</p>
    <div className="lot-controls"><p className="readout" aria-live="polite" data-testid="lot-readout">{info}</p><div>
      <button type="button" className="icon" aria-label="Previous event" disabled={activePosition <= 0} onClick={() => setSelected(choices[activePosition - 1])}><ChevronLeft size={15}/></button>
      <button type="button" className="icon" aria-label="Next event" disabled={activePosition < 0 || activePosition >= choices.length - 1} onClick={() => setSelected(choices[activePosition + 1])}><ChevronRight size={15}/></button>
    </div></div>
  </div>;

  if (compact) return timeline;
  return <><div className="layout inspect">
    <Panel title="Comparative schedule" detail="Both plans use the same weekly time axis. Select a track or an event to inspect it.">{timeline}</Panel>
    <Panel title="Lot inspector" detail="Original rational intervals within the selected week">
      {active ? <><p>{info}</p><FactList items={pairEvents.map(row => [stages[row[2]], <span key={row[2]}>Pair {row[1]} · <code>{row[6]}–{row[7]}</code> min</span>])}/>
        {lot === null ? null : <p className="caption">Prepared product occupies its tank until filling begins. Both stage intervals belong to the selected lot and plan.</p>}</> : <p className="empty">Select a visible event.</p>}
    </Panel>
  </div><Panel title="Source intervals" detail="Exact archived start, end and volume. The table follows the selected week and filters.">
    <Fold title="Open filtered interval ledger"><DataTable title="Archived event intervals" columns={["Plan", "Pair", "Stage", "Type", "Product", "Lot", "Start min", "End min", "Liters"]}
      rows={tracks.flatMap(track => track.marks.map(({event: [, p, s, kind, flavor, number, a, b, liters], plan: key}) => [plans[key], p, stages[s], names[kind], flavor === null ? "—" : data.products[flavor], number ?? "—", a, b, liters]))}/></Fold>
  </Panel></>;
}
