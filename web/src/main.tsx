import "@fontsource-variable/schibsted-grotesk";
import "@fontsource-variable/spline-sans-mono";
import { StrictMode, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { get, post } from "./api";
import { Account } from "./pages/Account";
import { Databases, DatabasePage } from "./pages/Databases";
import { EndpointEditor, Endpoints } from "./pages/Endpoints";
import { Keys } from "./pages/Keys";
import { MigrationEditor } from "./pages/MigrationEditor";
import { MigrationPage, Migrations } from "./pages/Migrations";
import { Overview } from "./pages/Overview";
import { SignIn } from "./pages/SignIn";
import "./styles.css";
import { Empty, go, Icon, Link, Loading, Notice, Toasts, usePath } from "./ui";

export type Session = { user: string | null; setup: boolean; version: string };

const NAV: [string, string, string][] = [
  ["/", "Overview", "home"], ["/databases", "Databases", "database"], ["/migrations", "Migrations", "move"],
  ["/endpoints", "API endpoints", "api"], ["/keys", "API keys", "key"],
];

function screen(path: string) {
  const [, area, id, sub] = path.split("/");
  if (!area) return <Overview />;
  if (area === "databases") return id ? <DatabasePage key={id} id={+id} /> : <Databases />;
  if (area === "migrations") {
    if (id === "new") return <MigrationEditor key="new" id={null} />;
    if (id && sub === "edit") return <MigrationEditor key={id} id={+id} />;
    return id ? <MigrationPage key={id} id={+id} /> : <Migrations />;
  }
  if (area === "endpoints") return id ? <EndpointEditor key={id} id={id === "new" ? null : +id} /> : <Endpoints />;
  if (area === "keys") return <Keys />;
  if (area === "account") return <Account />;
  return <Empty title="This page does not exist" action={<Link to="/" className="btn">Go to the overview</Link>}>The address may be old, or the item was deleted.</Empty>;
}

function App() {
  const path = usePath();
  const [session, setSession] = useState<Session | null>(null);
  const [error, setError] = useState("");
  const [open, setOpen] = useState(false);
  const load = () => get<Session>("/session").then((s) => { setSession(s); setError(""); }, (e: Error) => setError(e.message));
  useEffect(() => {
    load();
    const out = () => setSession((s) => (s ? { ...s, user: null } : s));
    window.addEventListener("signed-out", out);
    return () => window.removeEventListener("signed-out", out);
  }, []);
  useEffect(() => setOpen(false), [path]);
  if (error) return <main className="bare"><Notice>{error}</Notice></main>;
  if (!session) return <main className="bare"><Loading /></main>;
  if (!session.user) return <SignIn session={session} onDone={load} />;
  return (
    <div className="shell">
      <nav className={"side" + (open ? " open" : "")} aria-label="Main">
        <div className="brand">
          <img src="/favicon.svg" alt="" width="30" height="30" /><span>DB Fabric</span>
          <button className="plain burger" aria-label="Menu" aria-expanded={open} onClick={() => setOpen(!open)}><Icon name="menu" /></button>
        </div>
        <ul>
          {NAV.map(([to, label, icon]) => {
            const on = to === "/" ? path === "/" : path.startsWith(to);
            return <li key={to}><Link to={to} className={on ? "on" : ""} aria-current={on ? "page" : undefined}><Icon name={icon} />{label}</Link></li>;
          })}
        </ul>
        <div className="me">
          <Link to="/account" className={path === "/account" ? "on" : ""}><Icon name="user" />{session.user}</Link>
          <button className="plain" onClick={async () => { await post("/logout"); go("/"); load(); }}>Sign out</button>
        </div>
      </nav>
      <main id="main">{screen(path)}</main>
    </div>
  );
}

createRoot(document.getElementById("root")!).render(<StrictMode><Toasts><App /></Toasts></StrictMode>);
