import {Component, lazy, Suspense, useEffect, useLayoutEffect, useRef, useState, type ErrorInfo, type ReactNode} from "react";
import {createRoot} from "react-dom/client";
import {Activity, Boxes, ChevronDown, ChevronRight, Factory, FileText, LayoutDashboard, Menu, Moon, PanelLeft, ShieldCheck, Sun, X} from "lucide-react";
import {destination, groups, type Group} from "./navigation";
import "./theme.css";

const Overview = lazy(() => import("./overview"));
const Industrial = lazy(() => import("./industrial"));
const Predictive = lazy(() => import("./predictive"));
const Network = lazy(() => import("./strategy/network"));
const Disruption = lazy(() => import("./strategy/disruption"));
const Flexibility = lazy(() => import("./strategy/flexibility"));
const Frontier = lazy(() => import("./strategy/frontier"));
const Historical = lazy(() => import("./strategy/historical"));
const Documentation = lazy(() => import("./documentation"));
const groupIcons = {workspace: LayoutDashboard, industrial: Factory, predictive: Activity, strategy: Boxes, docs: FileText};

class RouteError extends Component<{children: ReactNode}, {failed: boolean; message: string}> {
  state = {failed: false, message: ""};
  static getDerivedStateFromError(error: Error) {return {failed: true, message: error.message};}
  componentDidCatch(_error: Error, _info: ErrorInfo) { /* A visible recovery state is available locally. */ }
  render() {
    if (!this.state.failed) return this.props.children;
    return <div className="error"><h1>Evidence unavailable</h1><p role="alert">{this.state.message || "The verified workspace could not be loaded."}</p><button type="button" className="button" onClick={() => location.reload()}>Reload workspace</button></div>;
  }
}

function savedTheme() {
  try {return localStorage.getItem("optimizer-theme") === "light" ? "light" : "dark";} catch {return "dark";}
}

const inactiveGroups = (active: Group) => new Set(groups.filter(group => group.key !== active).map(group => group.key));

function Workspace() {
  const [route, setRoute] = useState(() => destination(location.hash));
  const [theme, setTheme] = useState<"dark" | "light">(savedTheme);
  const [mobile, setMobile] = useState(() => matchMedia("(max-width: 820px)").matches);
  const [drawer, setDrawer] = useState(false);
  const [rail, setRail] = useState(false);
  const [closed, setClosed] = useState(() => inactiveGroups(route.group));
  const main = useRef<HTMLElement>(null);
  const toggle = useRef<HTMLButtonElement>(null);
  const close = useRef<HTMLButtonElement>(null);
  const restoredFocus = useRef(false);
  useEffect(() => {
    const navigate = () => {
      restoredFocus.current = true;
      const next = destination(location.hash);
      setRoute(next);
      setClosed(inactiveGroups(next.group));
      setDrawer(false);
    };
    const query = matchMedia("(max-width: 820px)");
    const viewport = () => {setMobile(query.matches); setDrawer(false);};
    addEventListener("hashchange", navigate);
    query.addEventListener("change", viewport);
    return () => {removeEventListener("hashchange", navigate); query.removeEventListener("change", viewport);};
  }, []);
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    try {localStorage.setItem("optimizer-theme", theme);} catch { /* Storage may be unavailable. */ }
  }, [theme]);
  useEffect(() => {
    if (restoredFocus.current) {window.scrollTo(0, 0); main.current?.focus({preventScroll: true});}
  }, [route.id]);
  useEffect(() => {
    document.title = `${route.title} · Supply Chain & Production Optimizer`;
  }, [route.title]);
  useLayoutEffect(() => {
    if (!drawer) return;
    close.current?.focus();
    const escape = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      setDrawer(false);
      requestAnimationFrame(() => toggle.current?.focus());
    };
    addEventListener("keydown", escape);
    return () => removeEventListener("keydown", escape);
  }, [drawer]);

  const closeDrawer = () => {setDrawer(false); requestAnimationFrame(() => toggle.current?.focus());};
  const openGroup = (key: Group) => {
    if (rail && !mobile) {setRail(false); setClosed(previous => new Set([...previous].filter(value => value !== key))); return;}
    setClosed(previous => {const next = new Set(previous); if (next.has(key)) next.delete(key); else next.add(key); return next;});
  };
  let content: ReactNode;
  if (route.group === "industrial") content = <Industrial page={route.id}/>;
  else if (route.group === "predictive") content = <Predictive page={route.id}/>;
  else if (route.group === "docs") content = <Documentation page={route.id}/>;
  else switch (route.id) {
    case "network": content = <Network/>; break;
    case "disruption": content = <Disruption/>; break;
    case "flexibility": content = <Flexibility/>; break;
    case "frontier": content = <Frontier/>; break;
    case "forecasting": content = <Historical/>; break;
    default: content = <Overview/>;
  }

  return <div className={`workspace${rail && !mobile ? " rail" : ""}${drawer ? " drawer-open" : ""}`}>
    <a className="skip" href="#main-content" inert={drawer} onClick={event => {event.preventDefault(); main.current?.focus();}}>Skip to analysis</a>
    <aside id="sidebar" className="sidebar" aria-label="Workspace navigation" inert={mobile && !drawer}>
      <header className="brand"><span className="brand-mark"><Boxes size={20} aria-hidden="true"/></span><span className="brand-name"><strong>Supply Chain</strong><small>Production Optimizer</small></span>{mobile ? <button ref={close} type="button" className="icon mobile-close" aria-label="Close navigation" onClick={closeDrawer}><X size={18}/></button> : null}</header>
      <nav aria-label="Destinations">{groups.map(({key, name, items}) => {
        const Glyph = groupIcons[key];
        const expanded = !closed.has(key) && (!rail || mobile);
        return <section key={key} className="nav-group"><h2><button className={route.group === key ? "current-group" : ""} type="button" aria-expanded={expanded} aria-controls={`group-${key}`} aria-label={name} title={name} onClick={() => openGroup(key)}><Glyph size={15} aria-hidden="true"/><span>{name}</span><ChevronDown className="group-chevron" size={13} aria-hidden="true"/></button></h2>
          <ul id={`group-${key}`} hidden={!expanded}>{items.map(([id, title]) => <li key={id}><a href={`#/${id}`} aria-current={route.id === id ? "page" : undefined} onClick={() => {if (drawer && route.id === id) closeDrawer();}}>{title}</a></li>)}</ul></section>;
      })}</nav>
      <footer className="sidebar-foot"><i aria-hidden="true"/><span>Frozen study evidence<small>v0.3.0 baseline</small></span></footer>
    </aside>
    {drawer ? <button type="button" className="scrim" tabIndex={-1} aria-label="Dismiss navigation" onClick={closeDrawer}/> : null}
    <div className="shell" inert={drawer}>
      <header className="topbar"><div className="crumb"><button ref={toggle} type="button" className="icon" aria-label="Toggle navigation" aria-controls="sidebar" aria-expanded={mobile ? drawer : !rail} onClick={() => mobile ? setDrawer(true) : setRail(!rail)}>{mobile ? <Menu size={18}/> : <PanelLeft size={17}/>}</button><span>{route.groupName}</span><ChevronRight className="crumb-separator" size={14} aria-hidden="true"/><strong>{route.title}</strong></div>
        <div className="top-actions"><a className="evidence-link" href="#/evidence" aria-label="Evidence and provenance" title="Evidence and provenance"><ShieldCheck size={17} aria-hidden="true"/><span>Evidence</span></a><button type="button" className="icon" aria-label={`Switch to ${theme === "dark" ? "light" : "dark"} theme`} onClick={() => setTheme(theme === "dark" ? "light" : "dark")}>{theme === "dark" ? <Sun size={17}/> : <Moon size={17}/>}</button></div>
      </header>
      <main id="main-content" tabIndex={-1} ref={main}><RouteError key={route.id}><Suspense fallback={<p role="status" className="loading">Verifying archived evidence…</p>}>{content}</Suspense></RouteError>
        <footer className="workspace-footer"><span>Supply Chain &amp; Production Optimizer</span><a href="#/attribution">Data attribution</a></footer>
      </main>
    </div>
  </div>;
}

createRoot(document.getElementById("root")!).render(<Workspace/>);
