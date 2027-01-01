import "@fontsource-variable/schibsted-grotesk";
import "@fontsource-variable/spline-sans-mono";
import { createContext, StrictMode, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { day, get, outdated, type Kind, post } from "./api";
import { Account, Audit, Benchmark, Customers, Plan, ServiceSettings, Users } from "./Company";
import { ConfirmEmail, Enter, PasswordForm } from "./Enter";
import { Alerts } from "./Alerts";
import { CheckPage, Findings } from "./Findings";
import { Docs } from "./Docs";
import { Overview } from "./Overview";
import { StandardPage, Standards } from "./Standards";
import { Applications } from "./Applications";
import { Inventory } from "./Inventory";
import { MapPage } from "./Map";
import { Protection } from "./Protection";
import { Connect, PlatformPage, Platforms, Scans } from "./Platforms";
import { Fixes, Savings } from "./Savings";
import "./styles.css";
import { Button, Empty, go, Icon, Link, Loading, Notice, type Role, RoleCtx, Toasts, usePath } from "./ui";

export type Session = {
  version: string; build: string; product: string; company: string; setup: boolean; signup: "open" | "approval" | "closed"; fabric: string; terms: string; privacy: string; preview: Kind[];
  user: { email: string; name: string; role: Role; operator: boolean; must_change: boolean } | null;
  org: { name: string; own: boolean; plan: string; state: string; until: number | null; cis: boolean; fixes: boolean; waiting: number } | null;
};
export const SessionCtx = createContext<Session | null>(null);

function screen(path: string, s: Session, reload: () => void) {
  const [, area, id, sub] = path.split("/");
  const admin = s.user!.role === "admin", operator = s.user!.operator;
  if (!area) return <Overview />;
  if (area === "findings") return id ? <CheckPage key={id} id={id} /> : <Findings />;
  if (area === "platforms") return id === "new" ? <Connect key={sub} kind={sub as Kind} /> : id ? <PlatformPage key={id} id={+id} /> : <Platforms />;
  if (area === "benchmark" && s.org!.cis) return <Benchmark />;
  if (area === "applications") return <Applications />;
  if (area === "docs") return <Docs key={id} id={id} />;
  if (area === "alerts") return <Alerts />;
  if (area === "standards") return id ? <StandardPage key={id} id={id} /> : <Standards />;
  if (area === "protection") return <Protection />;
  if (area === "map") return <MapPage />;
  if (area === "inventory") return <Inventory />;
  if (area === "savings") return <Savings />;
  if (area === "fixes" && s.org!.fixes) return <Fixes />;
  if (area === "scans") return <Scans />;
  if (area === "users" && admin) return <Users />;
  if (area === "audit" && admin) return <Audit />;
  if (area === "plan" && admin && !s.org!.own) return <Plan />;
  if (area === "customers" && operator) return <Customers onChanged={reload} />;
  if (area === "service" && operator) return <ServiceSettings onChanged={reload} />;
  if (area === "account") return <Account />;
  return <Empty title="This page does not exist" action={<Link to="/" className="btn">Go to the overview</Link>}>The address may be old, or your role does not include it.</Empty>;
}

function Updated() {
  const [is, set] = useState(outdated);
  useEffect(() => { const on = () => set(true); window.addEventListener("outdated", on); return () => window.removeEventListener("outdated", on); }, []);
  return is ? <div className="notice info updated"><span>This service was updated. Reload the page to see what is new.</span><Button onClick={() => location.reload()}>Reload</Button></div> : null;
}
function Standing({ s }: { s: Session }) {
  const o = s.org!, act = s.user!.role === "admin" ? <Link to="/plan">Choose a plan</Link> : "Ask an admin of your organisation.";
  if (o.state === "waiting") return <Notice tone="info">Your organisation waits for approval. You can look around, and scans work after that.</Notice>;
  if (o.state === "stopped") return <Notice>Your plan ended on {day(o.until!)}, so scans are paused. Nothing was deleted. {act}</Notice>;
  if (o.state === "late") return <Notice tone="warn">Your plan ended on {day(o.until!)}. Scans go on for 7 days after that. {act}</Notice>;
  return null;
}

function App() {
  const path = usePath();
  const [s, setS] = useState<Session | null>(null);
  const [error, setError] = useState("");
  const [open, setOpen] = useState(false);
  const load = () => get<Session>("/session").then((x) => { setS(x); setError(""); }, (e: Error) => setError(e.message));
  useEffect(() => {
    load();
    const out = () => setS((x) => (x ? { ...x, user: null } : x));
    window.addEventListener("signed-out", out);
    return () => window.removeEventListener("signed-out", out);
  }, []);
  useEffect(() => setOpen(false), [path]);
  if (error) return <main className="bare"><Notice>{error}</Notice></main>;
  if (!s) return <main className="bare"><Loading /></main>;
  if (path === "/confirm" && !s.user) return <ConfirmEmail onDone={load} />;
  if (!s.user) return <Enter session={s} path={path} onDone={load} />;
  if (s.user.must_change) return <main className="bare stack"><h1>Choose your own password</h1><p className="none">You signed in with a temporary password. Pick a new one to continue.</p><PasswordForm label="Set password" onDone={load} /></main>;
  const nav: [string, string, string][] = [["/", "Overview", "home"], ["/findings", "Findings", "list"], ["/platforms", "Platforms", "cloud"]];
  if (s.org!.cis) nav.push(["/benchmark", "CIS Benchmark", "shield"]);
  nav.push(["/alerts", "Cloud alerts", "bell"], ["/standards", "Standards", "flag"], ["/protection", "Security setup", "check"], ["/applications", "Applications", "api"], ["/inventory", "Inventory", "database"], ["/savings", "Cost optimisation", "coins"], ["/scans", "Scans", "pulse"]);
  if (s.org!.fixes) nav.push(["/fixes", "Fixes", "wrench"]);
  if (s.user.role === "admin") { nav.push(["/users", "Users", "users"], ["/audit", "Audit log", "log"]); if (!s.org!.own) nav.push(["/plan", "Plan", "card"]); }
  if (s.user.operator) nav.push(["/customers", "Customers", "inbox"], ["/service", "Service settings", "gear"]);
  nav.push(["/docs", "Documentation", "book"]);
  return (
    <SessionCtx.Provider value={s}><RoleCtx.Provider value={s.user.role}>
      <div className="shell">
        <nav className={"side" + (open ? " open" : "")} aria-label="Main">
          <div className="brand"><img src="/favicon.svg" alt="" width="30" height="30" /><span className="product">{s.product}<small>{s.org!.name}</small></span>
            <button className="plain burger" aria-label="Menu" aria-expanded={open} onClick={() => setOpen(!open)}><Icon name="menu" /></button></div>
          <ul>{nav.map(([to, label, icon]) => { const on = to === "/" ? path === "/" : path.startsWith(to); return <li key={to}><Link to={to} className={on ? "on" : ""} aria-current={on ? "page" : undefined}><Icon name={icon} />{label}{to === "/customers" && s.org!.waiting > 0 && <span className="count">{s.org!.waiting}</span>}</Link></li>; })}</ul>
          <div className="me"><Link to="/account" className={path === "/account" ? "on" : ""}><Icon name="user" /><span className="cut">{s.user.name}</span></Link><button className="plain" onClick={async () => { await post("/logout"); go("/"); load(); }}>Sign out</button></div>
          {s.build && <p className="build">Version {s.build}</p>}
        </nav>
        <main id="main"><Updated /><Standing s={s} />{screen(path, s, load)}</main>
      </div>
    </RoleCtx.Provider></SessionCtx.Provider>
  );
}

createRoot(document.getElementById("root")!).render(<StrictMode><Toasts><App /></Toasts></StrictMode>);
