import "@fontsource-variable/schibsted-grotesk";
import "@fontsource-variable/spline-sans-mono";
import { StrictMode, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { get, post } from "./api";
import { PasswordForm, ProfilePage } from "./pages/Account";
import { Activity } from "./pages/Activity";
import { Audit } from "./pages/Audit";
import { Databases, DatabasePage } from "./pages/Databases";
import { Docs } from "./pages/Docs";
import { EndpointEditor, Endpoints } from "./pages/Endpoints";
import { Guide } from "./pages/Guide";
import { Keys } from "./pages/Keys";
import { MigrationEditor } from "./pages/MigrationEditor";
import { MigrationPage, Migrations } from "./pages/Migrations";
import { Notifications } from "./pages/Notifications";
import { Overview } from "./pages/Overview";
import { Settings } from "./pages/Settings";
import { Plan, PlanNotice } from "./pages/Plan";
import { ChoosePassword, SignIn } from "./pages/SignIn";
import { Users } from "./pages/Users";
import "./styles.css";
import { Empty, go, HelpCtx, Icon, Link, Loading, Notice, type Org, OrgCtx, type Role, RoleCtx, Toasts, usePath } from "./ui";

export type Session = { user: string | null; name: string | null; role: Role | null; source: "local" | "entra" | "ldap" | null; must_change: boolean; sso: boolean; setup: boolean; version: string; company: string; org: Org | null };

const NAV: [string, string, string][] = [
  ["/", "Overview", "home"], ["/databases", "Databases", "database"], ["/migrations", "Migrations", "move"],
  ["/endpoints", "API endpoints", "api"], ["/keys", "API keys", "key"], ["/activity", "Activity", "pulse"], ["/docs", "API documentation", "book"],
];

/** Which topic of the documentation explains a page. */
const HELP: Record<string, string> = { "": "overview", databases: "databases", migrations: "migrations", endpoints: "api-endpoints", keys: "api-keys", activity: "activity", docs: "api-documentation",
  users: "users-and-roles", notifications: "notifications", audit: "audit-log", settings: "settings", plan: "plan-and-usage", account: "your-profile" };
const helpFor = (path: string) => { const topic = HELP[path.split("/")[1]]; return topic ? `/guide/${topic}` : ""; };

function screen(path: string, session: Session, reload: () => void) {
  const [, area, id, sub] = path.split("/");
  if (!area) return <Overview />;
  if (area === "databases") return id ? <DatabasePage key={id} id={+id} /> : <Databases />;
  if (area === "migrations") {
    if (id === "new") return <MigrationEditor key="new" id={null} />;
    if (id && sub === "edit") return <MigrationEditor key={id} id={+id} />;
    return id ? <MigrationPage key={id} id={+id} /> : <Migrations />;
  }
  if (area === "endpoints") return id ? <EndpointEditor key={id} id={id === "new" ? null : +id} /> : <Endpoints />;
  if (area === "users" && id && session.role === "admin") return <ProfilePage key={id} id={+id} onChanged={reload} />;
  if (area === "users" && session.role === "admin") return <Users me={session.user!} />;
  if (area === "notifications" && session.role === "admin") return <Notifications />;
  if (area === "audit" && session.role === "admin") return <Audit />;
  if (area === "settings" && session.role === "admin") return <Settings onRestored={() => { go("/"); reload(); }} />;
  if (area === "plan" && session.org && session.role === "admin") return <Plan onChanged={reload} />;
  if (area === "activity") return <Activity />;
  if (area === "docs") return <Docs signedIn />;
  if (area === "guide") return <Guide at="/guide" id={id ?? ""} sub="How to set up, use and look after each section." />;
  if (area === "keys") return <Keys />;
  if (area === "account") return <ProfilePage id={null} onChanged={reload} />;
  return <Empty title="This page does not exist" action={<Link to="/" className="btn">Go to the overview</Link>}>The address may be old, or the item was deleted.</Empty>;
}

function App() {
  const path = usePath();
  const [session, setSession] = useState<Session | null>(null);
  const [error, setError] = useState("");
  const [open, setOpen] = useState(false);
  useEffect(() => { if (session) document.title = `${session.org?.name ?? "DB Fabric Engine"} | ${session.org ? "DB Fabric" : session.company}`; }, [session?.company]);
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
  if (path === "/docs" && (!session.user || session.must_change)) return <main id="main" className="opendocs"><img className="logo" src="/logo.svg" alt={session.company} /><Docs signedIn={false} /></main>;
  if (path === "/welcome" && session.org) return <ChoosePassword session={session} onDone={() => { go("/", true); load(); }} />;
  if (!session.user) return <SignIn session={session} onDone={load} />;
  if (session.must_change) return (
    <main className="bare stack"><h1>Choose your own password</h1><p className="none">You signed in with a temporary password. Pick a new one to continue.</p><PasswordForm label="Set password" onDone={load} /></main>
  );
  const nav = session.role === "admin" ? [...NAV, ["/users", "Users and sign-in", "users"], ["/notifications", "Notifications", "mail"], ["/audit", "Audit log", "log"], ["/settings", "Settings", "gear"], ...(session.org ? [["/plan", "Plan and usage", "card"] as [string, string, string]] : [])] : [...NAV];
  nav.push(["/guide", "Documentation", "help"]);
  return (
    <RoleCtx.Provider value={session.role ?? "reader"}>
    <OrgCtx.Provider value={session.org}>
    <div className="shell">
      <nav className={"side" + (open ? " open" : "")} aria-label="Main">
        <div className="brand">
          <img src="/favicon.svg?2" alt="" width="30" height="30" /><span>DB Fabric<small>{session.org?.name ?? session.company}</small></span>
          <button className="plain burger" aria-label="Menu" aria-expanded={open} onClick={() => setOpen(!open)}><Icon name="menu" /></button>
        </div>
        <ul>
          {nav.map(([to, label, icon]) => {
            const on = to === "/" ? path === "/" : path.startsWith(to);
            return <li key={to}><Link to={to} className={on ? "on" : ""} aria-current={on ? "page" : undefined}><Icon name={icon} />{label}</Link></li>;
          })}
        </ul>
        <div className="me">
          <Link to="/account" className={path === "/account" ? "on" : ""}><Icon name="user" /><span className="cut" title="Your profile">{session.name || session.user}</span></Link>
          <button className="plain" onClick={async () => { await post("/logout"); go("/"); load(); }}>Sign out</button>
        </div>
      </nav>
      <main id="main"><PlanNotice /><HelpCtx.Provider value={helpFor(path)}>{screen(path, session, load)}</HelpCtx.Provider></main>
    </div>
    </OrgCtx.Provider>
    </RoleCtx.Provider>
  );
}

createRoot(document.getElementById("root")!).render(<StrictMode><Toasts><App /></Toasts></StrictMode>);
