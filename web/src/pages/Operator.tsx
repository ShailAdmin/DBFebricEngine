import { type FormEvent, useEffect, useState } from "react";
import { ago, type AuditLine, del, get, post, put, when } from "../api";
import { Button, Confirm, Copy, Dialog, Empty, Field, go, HelpCtx, Icon, Input, Link, Loading, Notice, Page, Select, useData, useToast } from "../ui";
import { Guide } from "./Guide";
import { day, Included, type Limits, money, num, type Payment, type PlanRow, price } from "./Plan";

type Session = { user: string | null; must_change: boolean; setup: boolean; company: string; version: string; waiting: number };
type State = "trial" | "active" | "late" | "stopped" | "paused" | "pending";
type OrgRow = { id: number; slug: string; name: string; state: State; plan: string; plan_name: string; until: number | null; trial: number; contact: string; email: string; phone: string; created: number; api_calls: number; rows: number; data: number };
type OrgFull = OrgRow & { status: string; notes: string; address: string; extra: Limits; plan_limits: Limits; usage: { month: string; api_calls: number; rows: number; data: number }[]; payments: Payment[]; counts: Record<string, number> | null };
type Plans = { plans: PlanRow[]; limits: { id: string; label: string }[] };
type Ask = { id: number; at: number; kind: "plan" | "approve" | "contact"; org_id: number | null; name: string; email: string; phone: string; company: string; plan: string; message: string; done: number | null; done_by: string | null };
const STATE: Record<State, [string, string]> = { trial: ["live", "On trial"], active: ["good", "Active"], late: ["warn", "Past its end date"], stopped: ["bad", "Stopped"], paused: ["off", "Paused by you"], pending: ["warn", "Waits for approval"] };
const Badge = ({ state }: { state: State }) => <span className={"status " + STATE[state][0]}>{STATE[state][1]}</span>;
const iso = (at: number | null) => (at ? new Date(at * 1000).toISOString().slice(0, 10) : "");
/** The end of the chosen day. */
const until = (d: string) => (d ? Date.parse(d + "T23:59:59Z") / 1000 : null);
const NAV: [string, string, string][] = [["", "Customers", "users"], ["/requests", "Requests", "inbox"], ["/plans", "Plans", "card"], ["/settings", "Service settings", "gear"], ["/operators", "Operators", "key"], ["/audit", "Audit log", "log"], ["/guide", "Documentation", "help"]];
const HELP: Record<string, string> = { settings: "hosted-service", operators: "hosted-service", guide: "" };

export function Operator({ path }: { path: string }) {
  const [s, setS] = useState<Session | null>(null);
  const [error, setError] = useState("");
  const [open, setOpen] = useState(false);
  const load = () => get<Session>("/session").then(setS, (e: Error) => setError(e.message));
  useEffect(() => {
    load();
    const out = () => setS((x) => (x ? { ...x, user: null } : x));
    window.addEventListener("signed-out", out);
    return () => window.removeEventListener("signed-out", out);
  }, []);
  useEffect(() => { setOpen(false); if (s?.user) load(); }, [path]);
  if (error) return <main className="bare"><Notice>{error}</Notice></main>;
  if (!s) return <main className="bare"><Loading /></main>;
  if (!s.user) return <Enter session={s} onDone={load} />;
  if (s.must_change) return <main className="bare stack"><h1>Choose your own password</h1><NewPassword onDone={load} /></main>;
  const [, area, id] = path.split("/");
  return (
    <div className="shell">
      <nav className={"side" + (open ? " open" : "")} aria-label="Main">
        <div className="brand"><img src="/favicon.svg?2" alt="" width="30" height="30" /><span>DB Fabric<small>Operator</small></span>
          <button className="plain burger" aria-label="Menu" aria-expanded={open} onClick={() => setOpen(!open)}><Icon name="menu" /></button></div>
        <ul>{NAV.map(([to, label, icon]) => { const on = to === "" ? !area || area === "customers" : path.startsWith(to); return <li key={to}><Link to={"/operator" + to} className={on ? "on" : ""} aria-current={on ? "page" : undefined}><Icon name={icon} />{label}{to === "/requests" && s.waiting > 0 && <span className="count">{s.waiting}</span>}</Link></li>; })}</ul>
        <div className="me"><span className="who"><Icon name="user" /><span className="cut">{s.user}</span></span><button className="plain" onClick={async () => { await post("/logout"); load(); }}>Sign out</button></div>
      </nav>
      <main id="main"><HelpCtx.Provider value={HELP[area] === "" ? "" : `/operator/guide/${HELP[area] ?? "customers"}`}>{area === "customers" && id ? <Customer key={id} id={+id} /> : area === "requests" ? <Requests onChanged={load} /> : area === "plans" ? <PlansPage /> : area === "settings" ? <Service /> : area === "operators" ? <Operators me={s.user} /> : area === "audit" ? <Log /> : area === "guide" ? <Guide at="/operator/guide" id={id ?? ""} sub="How to run the service, and what your customers read." /> : <Customers />}</HelpCtx.Provider></main>
    </div>
  );
}

function Enter({ session, onDone }: { session: Session; onDone: () => void }) {
  const [v, setV] = useState({ code: "", username: "", password: "" });
  const [error, setError] = useState("");
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    try { await post(session.setup ? "/setup" : "/login", v); onDone(); } catch (x) { setError((x as Error).message); }
  };
  return (
    <main className="bare"><form className="stack" onSubmit={submit}>
      <img className="logo" src="/logo.svg" alt={session.company} />
      <h1>{session.setup ? "Create the first operator account" : "Operator sign-in"}</h1>
      <p className="none">{session.setup ? "The setup code proves that you control the server. The installer printed it." : "For the people who run this service. Customers sign in at the address of their organisation."}</p>
      {session.setup && <Field label="Setup code">{(id) => <Input id={id} required value={v.code} onChange={(e) => setV({ ...v, code: e.target.value })} />}</Field>}
      <Field label="User name">{(id) => <Input id={id} required autoComplete="username" value={v.username} onChange={(e) => setV({ ...v, username: e.target.value })} />}</Field>
      <Field label="Password" help={session.setup ? "At least 10 characters." : undefined}>{(id) => <Input id={id} required type="password" minLength={session.setup ? 10 : undefined} autoComplete={session.setup ? "new-password" : "current-password"} value={v.password} onChange={(e) => setV({ ...v, password: e.target.value })} />}</Field>
      {error && <Notice>{error}</Notice>}
      <div><Button type="submit" kind="main">{session.setup ? "Create account" : "Sign in"}</Button></div>
    </form></main>
  );
}

function NewPassword({ onDone }: { onDone: () => void }) {
  const [v, setV] = useState({ current: "", new: "" });
  const [error, setError] = useState("");
  const toast = useToast();
  return (
    <form className="stack" onSubmit={async (e) => { e.preventDefault(); try { await post("/password", v); toast("Password changed"); onDone(); } catch (x) { setError((x as Error).message); } }}>
      <Field label="Current password">{(id) => <Input id={id} required type="password" autoComplete="current-password" value={v.current} onChange={(e) => setV({ ...v, current: e.target.value })} />}</Field>
      <Field label="New password" help="At least 10 characters.">{(id) => <Input id={id} required type="password" minLength={10} autoComplete="new-password" value={v.new} onChange={(e) => setV({ ...v, new: e.target.value })} />}</Field>
      {error && <Notice>{error}</Notice>}<div><Button type="submit" kind="main">Change password</Button></div>
    </form>
  );
}

// ---- customers ---------------------------------------------------------------
function Customers() {
  const { data, error } = useData(() => Promise.all([get<OrgRow[]>("/orgs"), get<Plans>("/all-plans"), get<{ public_url: string; mail: { enabled: boolean } }>("/settings")]), []);
  const [adding, setAdding] = useState(false);
  const [q, setQ] = useState("");
  if (!data) return <Page title="Customers">{error ? <Notice>{error}</Notice> : <Loading />}</Page>;
  const [orgs, { plans }, settings] = data;
  const shown = orgs.filter((o) => (o.name + o.slug + o.email + o.contact).toLowerCase().includes(q.toLowerCase()));
  return (
    <Page title="Customers" sub="Each organisation has its own users, databases, migrations and APIs. You see how much they use, not what is in there." actions={<Button kind="main" icon="plus" onClick={() => setAdding(true)}>Add a customer</Button>}>
      {(!settings.public_url || !settings.mail.enabled) && <Notice tone="warn">Before customers can sign up, enter the address of this service and a mail account under <Link to="/operator/settings">Service settings</Link>.</Notice>}
      {orgs.length === 0 ? <Empty title="No customers yet">Add one yourself, or open sign-up under Service settings so that customers can create their own account.</Empty> : <>
        {orgs.length > 8 && <Input className="find" type="search" aria-label="Find a customer" placeholder="Find a customer" value={q} onChange={(e) => setQ(e.target.value)} />}
        <div className="scroll"><table className="list"><thead><tr><th>Organisation</th><th>Status</th><th>Plan</th><th>Until</th><th>API calls this month</th><th>Rows copied</th><th>Data sent</th><th>Contact</th></tr></thead>
          <tbody>{shown.map((o) => <tr key={o.id}><td><Link to={`/operator/customers/${o.id}`} className="strong">{o.name}</Link><div className="small">/o/{o.slug}</div></td><td><Badge state={o.state} /></td><td>{o.plan_name}</td>
            <td>{o.until ? day(o.until) : <span className="none">No end date</span>}</td><td>{num(o.api_calls)}</td><td>{num(o.rows)}</td><td className="nowrap">{num(o.data)} GB</td><td>{o.contact}<div className="small">{o.email}</div></td></tr>)}</tbody></table></div></>}
      {adding && <AddCustomer plans={plans} onClose={() => setAdding(false)} />}
    </Page>
  );
}

function AddCustomer({ plans, onClose }: { plans: PlanRow[]; onClose: () => void }) {
  const [v, setV] = useState({ name: "", slug: "", plan: plans[0]?.id ?? "", contact: "", email: "", phone: "", until: "", trial: false });
  const [made, setMade] = useState<{ id: number; sent: boolean; link: string | null } | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const box = (name: "name" | "slug" | "contact" | "email" | "phone", label: string, more: object = {}, help?: string) => <Field label={label} help={help}>{(id) => <Input id={id} value={v[name]} onChange={(e) => setV({ ...v, [name]: e.target.value })} {...more} />}</Field>;
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    try { setMade(await post("/orgs", { ...v, until: until(v.until) })); } catch (x) { setError((x as Error).message); }
    setBusy(false);
  };
  if (made) return <Dialog title={`${v.name} is added`} onClose={() => go(`/operator/customers/${made.id}`)} foot={<Button kind="main" onClick={() => go(`/operator/customers/${made.id}`)}>Done</Button>}>
    {made.sent ? <p>{v.contact} got an email with a link to choose a password.</p> : <><p>Email is not set up, so pass this link on to {v.contact}. It is shown only now, and works once, for 7 days.</p><div className="secret"><code>{made.link}</code><Copy text={made.link!} /></div></>}</Dialog>;
  return (
    <Dialog title="Add a customer" onClose={onClose} foot={<><Button onClick={onClose}>Cancel</Button><Button kind="main" type="submit" form="org" busy={busy}>Add customer</Button></>}>
      <form id="org" className="stack" onSubmit={submit}>
        <div className="grid">{box("name", "Organisation", { required: true, autoFocus: true, minLength: 2, maxLength: 80 })}{box("slug", "Address name (optional)", { placeholder: "made from the name", maxLength: 40 }, "The part after /o/. It cannot be changed later.")}
          {box("contact", "First admin", { required: true, maxLength: 120 })}{box("email", "Their email address", { required: true, type: "email" }, "This becomes their user name.")}{box("phone", "Phone (optional)", { type: "tel" })}
          <Field label="Plan">{(id) => <Select id={id} value={v.plan} options={plans.map((p) => [p.id, p.name])} onChange={(e) => setV({ ...v, plan: e.target.value })} />}</Field>
          <Field label="Until (optional)" help="Without a date the plan has no end.">{(id) => <Input id={id} type="date" value={v.until} onChange={(e) => setV({ ...v, until: e.target.value })} />}</Field></div>
        <label className="check"><input type="checkbox" checked={v.trial} onChange={(e) => setV({ ...v, trial: e.target.checked })} />This is a trial</label>
        {error && <Notice>{error}</Notice>}
      </form>
    </Dialog>
  );
}

function Customer({ id }: { id: number }) {
  const [tick, bump] = useState(0);
  const { data, error } = useData(() => Promise.all([get<OrgFull>(`/orgs/${id}`), get<Plans>("/all-plans")]), [id, tick]);
  const [ask, setAsk] = useState<"" | "edit" | "pay" | "pause" | "delete" | "limits">("");
  const [typed, setTyped] = useState("");
  const [link, setLink] = useState("");
  const toast = useToast();
  if (!data) return <Page title="Customer">{error ? <Notice>{error}</Notice> : <Loading />}</Page>;
  const [o, { plans, limits }] = data;
  const save = async (patch: object, done: string) => { await put(`/orgs/${id}`, patch); toast(done); setAsk(""); bump((n) => n + 1); };
  const all = { ...o.plan_limits, ...o.extra };
  return (
    <Page title={o.name} sub={<span className="row"><Badge state={o.state} /><a href={o.address}>{o.address}</a></span>} actions={<>
      {o.state === "pending" && <Button kind="main" onClick={() => save({ status: "active" }, `${o.name} is approved`).catch((e) => toast(e.message, true))}>Approve</Button>}
      <Button kind={o.state === "pending" ? undefined : "main"} onClick={() => setAsk("pay")}>Record a payment</Button><Button onClick={() => setAsk("edit")}>Edit</Button>
      {o.status === "paused" ? <Button onClick={() => save({ status: "active" }, "Turned on again").catch((e) => toast(e.message, true))}>Turn on</Button> : <Button onClick={() => setAsk("pause")}>Pause</Button>}
      <Button kind="quiet" onClick={() => { setTyped(""); setAsk("delete"); }}>Delete</Button></>}>
      <div className="split">
        <div className="form">
          <section className="panel"><h2>Use by month</h2>
            {o.usage.length === 0 ? <p className="none">Nothing used yet.</p> : <table className="list tight"><thead><tr><th>Month</th><th>API calls</th><th>Rows copied</th><th>Data sent</th></tr></thead><tbody>{o.usage.map((u) => <tr key={u.month}><td>{new Date(u.month + "-15").toLocaleDateString(undefined, { month: "long", year: "numeric" })}</td><td>{num(u.api_calls)}</td><td>{num(u.rows)}</td><td>{num(u.data)} GB</td></tr>)}</tbody></table>}</section>
          <section className="panel"><h2>Payments</h2>
            {o.payments.length === 0 ? <p className="none">No payments recorded.</p> : <table className="list tight"><thead><tr><th>Recorded</th><th>Amount</th><th>Reference</th><th>Until</th><th>By</th></tr></thead><tbody>{o.payments.map((p) => <tr key={p.id}><td>{day(p.at)}</td><td>{money(p.amount, p.currency)}</td><td className="wrap">{p.reference}</td><td>{p.until ? day(p.until) : ""}</td><td>{p.actor}</td></tr>)}</tbody></table>}</section>
        </div>
        <aside className="panel">
          <dl className="facts">
            <div><dt>Plan</dt><dd>{plans.find((p) => p.id === o.plan)?.name}<span>{o.until ? `${o.trial ? "Trial" : "Paid"} until ${day(o.until)}` : "No end date"}</span></dd></div>
            <div><dt>Contact</dt><dd>{o.contact}<span><a href={`mailto:${o.email}`}>{o.email}</a></span>{o.phone && <span>{o.phone}</span>}</dd></div>
            <div><dt>Customer since</dt><dd>{day(o.created)}</dd></div>
            {o.notes && <div><dt>Notes</dt><dd className="about">{o.notes}</dd></div>}
          </dl>
          <h3>Limits</h3>
          <ul className="included">{limits.map((l) => { const n = all[l.id] as number | null; const have = o.counts?.[l.id]; return <li key={l.id}><b>{have !== undefined && `${num(have)} of `}{n === null ? "unlimited" : num(n)}</b> {l.label}{l.id in o.extra && <span className="tag">Agreed</span>}</li>; })}<li>{all.sso ? "Single sign-on" : "No single sign-on"}{"sso" in o.extra && <span className="tag">Agreed</span>}</li></ul>
          <div className="actions"><Button onClick={() => setAsk("limits")}>Agree on other limits</Button>
            {o.status === "active" && <Button kind="quiet" onClick={async () => { try { setLink((await post<{ link: string }>(`/orgs/${id}/link`)).link); } catch (e) { toast((e as Error).message, true); } }}>New invitation link</Button>}</div>
        </aside>
      </div>
      {ask === "edit" && <EditCustomer org={o} plans={plans} onClose={() => setAsk("")} onSave={save} />}
      {ask === "pay" && <Pay org={o} plans={plans} onClose={() => setAsk("")} onDone={() => { setAsk(""); toast("Payment recorded"); bump((n) => n + 1); }} />}
      {ask === "limits" && <OtherLimits org={o} limits={limits} onClose={() => setAsk("")} onSave={(extra) => save({ extra }, "Limits saved")} />}
      {ask === "pause" && <Confirm title={`Pause ${o.name}?`} action="Pause" onClose={() => setAsk("")} onYes={() => save({ status: "paused" }, "Paused")}><p>Nobody there can sign in, and their migrations, live syncs and APIs stop at once. Nothing is deleted.</p></Confirm>}
      {ask === "delete" && <Confirm title={`Delete ${o.name}?`} action="Delete for good" onClose={() => setAsk("")} onYes={async () => { await del(`/orgs/${id}?name=${encodeURIComponent(typed)}`); toast("Deleted"); go("/operator"); }}>
        <p>Their accounts, connections, migrations, APIs, keys, history and backups are removed from this server and cannot be brought back. Their own databases are not touched.</p>
        <Field label={`Type ${o.name} to confirm`}>{(f) => <Input id={f} value={typed} onChange={(e) => setTyped(e.target.value)} />}</Field></Confirm>}
      {link && <Dialog title="Invitation link" onClose={() => setLink("")} foot={<Button kind="main" onClick={() => setLink("")}>Done</Button>}><p>Pass it on to {o.contact}. It works once, for 7 days, and earlier links no longer work.</p><div className="secret"><code>{link}</code><Copy text={link} /></div></Dialog>}
    </Page>
  );
}

function EditCustomer({ org, plans, onClose, onSave }: { org: OrgFull; plans: PlanRow[]; onClose: () => void; onSave: (patch: object, done: string) => Promise<void> }) {
  const [v, setV] = useState({ name: org.name, contact: org.contact, email: org.email, phone: org.phone, notes: org.notes, plan: org.plan, until: iso(org.until), trial: !!org.trial });
  const [error, setError] = useState("");
  const box = (name: "name" | "contact" | "email" | "phone", label: string, more: object = {}) => <Field label={label}>{(id) => <Input id={id} value={v[name]} onChange={(e) => setV({ ...v, [name]: e.target.value })} {...more} />}</Field>;
  return (
    <Dialog title={`Edit ${org.name}`} onClose={onClose} foot={<><Button onClick={onClose}>Cancel</Button><Button kind="main" type="submit" form="edit">Save</Button></>}>
      <form id="edit" className="stack" onSubmit={async (e) => { e.preventDefault(); const { until: d, ...rest } = v; try { await onSave({ ...rest, ...(d !== iso(org.until) ? { until: until(d) } : {}) }, "Saved"); } catch (x) { setError((x as Error).message); } }}>
        <div className="grid">{box("name", "Organisation", { required: true })}{box("contact", "Contact", { required: true })}{box("email", "Email address for reminders", { required: true, type: "email" })}{box("phone", "Phone", { type: "tel" })}
          <Field label="Plan">{(id) => <Select id={id} value={v.plan} options={plans.map((p) => [p.id, p.name])} onChange={(e) => setV({ ...v, plan: e.target.value })} />}</Field>
          <Field label="Until" help="Empty means no end.">{(id) => <Input id={id} type="date" value={v.until} onChange={(e) => setV({ ...v, until: e.target.value })} />}</Field></div>
        <label className="check"><input type="checkbox" checked={v.trial} onChange={(e) => setV({ ...v, trial: e.target.checked })} />This is a trial</label>
        <Field label="Notes" help="Only operators see these.">{(id) => <textarea id={id} className="input" rows={3} value={v.notes} onChange={(e) => setV({ ...v, notes: e.target.value })} />}</Field>
        {error && <Notice>{error}</Notice>}
      </form>
    </Dialog>
  );
}

function Pay({ org, plans, onClose, onDone }: { org: OrgFull; plans: PlanRow[]; onClose: () => void; onDone: () => void }) {
  const from = Math.max(org.trial ? 0 : org.until ?? 0, Date.now() / 1000);
  const ahead = (months: number) => { const d = new Date(from * 1000); const n = d.getUTCDate(); d.setUTCDate(1); d.setUTCMonth(d.getUTCMonth() + months); d.setUTCDate(Math.min(n, new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + 1, 0)).getUTCDate())); return d.toISOString().slice(0, 10); };
  const first = plans.find((p) => p.id === org.plan);
  const [v, setV] = useState({ plan: org.plan, months: "1", amount: String(first?.price_month || ""), currency: first?.currency ?? "INR", reference: "", until: ahead(1) });
  const [error, setError] = useState("");
  const pick = (plan: string, months: string) => { const p = plans.find((x) => x.id === plan); setV({ ...v, plan, months, amount: String((months === "12" ? p?.price_year : p?.price_month) || ""), currency: p?.currency ?? v.currency, until: ahead(+months) }); };
  return (
    <Dialog title={`Payment from ${org.name}`} onClose={onClose} foot={<><Button onClick={onClose}>Cancel</Button><Button kind="main" type="submit" form="pay">Record payment</Button></>}>
      <form id="pay" className="stack" onSubmit={async (e) => { e.preventDefault(); try { await post(`/orgs/${org.id}/payments`, { ...v, amount: +v.amount, until: until(v.until) }); onDone(); } catch (x) { setError((x as Error).message); } }}>
        <p>Write down a payment you received by bank transfer, payment link or any other way. The plan then runs until the date below.</p>
        <div className="grid">
          <Field label="Plan">{(id) => <Select id={id} value={v.plan} options={plans.map((p) => [p.id, p.name])} onChange={(e) => pick(e.target.value, v.months)} />}</Field>
          <Field label="For">{(id) => <Select id={id} value={v.months} options={[["1", "One month"], ["12", "One year"]]} onChange={(e) => pick(v.plan, e.target.value)} />}</Field>
          <Field label="Amount">{(id) => <Input id={id} required type="number" min="0.01" step="0.01" value={v.amount} onChange={(e) => setV({ ...v, amount: e.target.value })} />}</Field>
          <Field label="Currency">{(id) => <Input id={id} required pattern="[A-Z]{3}" maxLength={3} value={v.currency} onChange={(e) => setV({ ...v, currency: e.target.value.toUpperCase() })} />}</Field>
          <Field label="Invoice or transfer number">{(id) => <Input id={id} maxLength={200} value={v.reference} onChange={(e) => setV({ ...v, reference: e.target.value })} />}</Field>
          <Field label="Paid until">{(id) => <Input id={id} required type="date" value={v.until} onChange={(e) => setV({ ...v, until: e.target.value })} />}</Field>
        </div>
        {error && <Notice>{error}</Notice>}
      </form>
    </Dialog>
  );
}

/** Number boxes where empty means unlimited. */
function LimitBoxes({ limits, value, onChange, empty }: { limits: { id: string; label: string }[]; value: Record<string, string>; onChange: (v: Record<string, string>) => void; empty: (id: string) => string }) {
  return <div className="grid">{limits.map((l) => <Field key={l.id} label={l.label[0].toUpperCase() + l.label.slice(1)}>{(id) => <Input id={id} inputMode="numeric" pattern="[0-9]*" placeholder={empty(l.id)} value={value[l.id] ?? ""} onChange={(e) => onChange({ ...value, [l.id]: e.target.value })} />}</Field>)}</div>;
}

function OtherLimits({ org, limits, onClose, onSave }: { org: OrgFull; limits: { id: string; label: string }[]; onClose: () => void; onSave: (extra: Limits) => Promise<void> }) {
  const [v, setV] = useState<Record<string, string>>(Object.fromEntries(limits.filter((l) => l.id in org.extra).map((l) => [l.id, org.extra[l.id] === null ? "unlimited" : String(org.extra[l.id])])));
  const [sso, setSso] = useState("sso" in org.extra ? String(org.extra.sso) : "");
  const [error, setError] = useState("");
  const save = async () => {
    const extra: Limits = {};
    for (const l of limits) {
      const t = (v[l.id] ?? "").trim().toLowerCase();
      if (!t) continue;
      if (t !== "unlimited" && !/^\d+$/.test(t)) { setError(`${l.label}: enter a whole number or the word unlimited.`); return; }
      extra[l.id] = t === "unlimited" ? null : +t;
    }
    if (sso) extra.sso = sso === "true";
    try { await onSave(extra); } catch (x) { setError((x as Error).message); }
  };
  return (
    <Dialog title={`Limits agreed with ${org.name}`} onClose={onClose} foot={<><Button onClick={onClose}>Cancel</Button><Button kind="main" onClick={save}>Save limits</Button></>}>
      <p>These replace the limits of the plan. Leave a box empty to follow the plan, or write unlimited.</p>
      <div className="grid">{limits.map((l) => <Field key={l.id} label={l.label[0].toUpperCase() + l.label.slice(1)}>{(id) => <Input id={id} placeholder={`Plan: ${org.plan_limits[l.id] === null ? "unlimited" : num(org.plan_limits[l.id] as number)}`} value={v[l.id] ?? ""} onChange={(e) => setV({ ...v, [l.id]: e.target.value })} />}</Field>)}
        <Field label="Single sign-on">{(id) => <Select id={id} value={sso} options={[["", `Plan: ${org.plan_limits.sso ? "yes" : "no"}`], ["true", "Yes"], ["false", "No"]]} onChange={(e) => setSso(e.target.value)} />}</Field></div>
      {error && <Notice>{error}</Notice>}
    </Dialog>
  );
}

// ---- requests, plans -------------------------------------------------------------
function Requests({ onChanged }: { onChanged: () => void }) {
  const { data, error, reload } = useData(() => get<Ask[]>("/requests"), []);
  const what = (r: Ask) => (r.kind === "plan" ? `Asks for the ${r.plan} plan` : r.kind === "approve" ? "Signed up and waits for approval" : "Message from the website");
  return (
    <Page title="Requests" sub="New customers, wishes for another plan, and messages from your website.">
      {error && <Notice>{error}</Notice>}{!data && !error && <Loading />}
      {data?.length === 0 && <Empty title="Nothing to answer">Requests appear here, and as an email to your support address.</Empty>}
      <ul className="asks">{data?.map((r) => <li key={r.id} className={"panel" + (r.done ? " past" : "")}>
        <div className="between"><h2>{r.company || r.name}</h2><span className="small">{when(r.at)}</span></div>
        <p>{what(r)}</p>{r.message && <p className="about quote">{r.message}</p>}
        <p className="small">{r.name}, <a href={`mailto:${r.email}`}>{r.email}</a>{r.phone && `, ${r.phone}`}</p>
        <div className="actions">{r.org_id && <Link to={`/operator/customers/${r.org_id}`} className="btn">Open customer</Link>}
          {r.done ? <span className="status good">Done{r.done_by && `, ${r.done_by}`}</span> : <Button onClick={async () => { await post(`/requests/${r.id}/done`); reload(); onChanged(); }}>Mark as done</Button>}</div></li>)}</ul>
    </Page>
  );
}

function PlansPage() {
  const { data, error, reload } = useData(() => get<Plans>("/all-plans"), []);
  const [edit, setEdit] = useState<PlanRow | "new" | null>(null);
  const [drop, setDrop] = useState<PlanRow | null>(null);
  if (!data) return <Page title="Plans">{error ? <Notice>{error}</Notice> : <Loading />}</Page>;
  return (
    <Page title="Plans" sub="What customers can choose. A change applies at once to everyone on the plan." actions={<Button kind="main" icon="plus" onClick={() => setEdit("new")}>Add a plan</Button>}>
      <Notice tone="info">Your website has its own price list. If you change a price here, change it there too.</Notice>
      <div className="plans">{data.plans.map((p) => <article key={p.id}><h3>{p.name}{!p.public && <span className="tag">Not offered</span>}</h3><p>{p.about}</p><p className="price">{price(p)}</p>{!!p.price_year && <p className="small">or {money(p.price_year, p.currency)} a year</p>}
        <p className="small">{p.orgs === 1 ? "1 customer" : `${p.orgs} customers`}{p.trial_days > 0 && `, ${p.trial_days} days trial`}</p><Included limits={p.limits} labels={data.limits} />
        <div className="actions"><Button onClick={() => setEdit(p)}>Edit</Button><Button kind="quiet" onClick={() => setDrop(p)}>Delete</Button></div></article>)}</div>
      {edit && <EditPlan plan={edit === "new" ? null : edit} limits={data.limits} onClose={() => setEdit(null)} onDone={() => { setEdit(null); reload(); }} />}
      {drop && <Confirm title={`Delete the plan ${drop.name}?`} action="Delete plan" onClose={() => setDrop(null)} onYes={async () => { await del(`/all-plans/${drop.id}`); reload(); }}><p>This only works while no customer uses it. To stop offering a plan without moving anyone, edit it instead.</p></Confirm>}
    </Page>
  );
}

function EditPlan({ plan, limits, onClose, onDone }: { plan: PlanRow | null; limits: { id: string; label: string }[]; onClose: () => void; onDone: () => void }) {
  const text = (n: number | null | undefined) => (n === null || n === undefined ? "" : String(n));
  const [v, setV] = useState({ id: plan?.id ?? "", name: plan?.name ?? "", about: plan?.about ?? "", month: text(plan?.price_month), year: text(plan?.price_year), currency: plan?.currency ?? "INR", trial: String(plan?.trial_days ?? 0), sso: !!plan?.limits.sso, public: plan?.public ?? true });
  const [most, setMost] = useState<Record<string, string>>(Object.fromEntries(limits.map((l) => [l.id, text(plan?.limits[l.id] as number | null | undefined)])));
  const [error, setError] = useState("");
  const box = (name: "id" | "name" | "about" | "month" | "year" | "currency" | "trial", label: string, more: object = {}, help?: string) => <Field label={label} help={help}>{(id) => <Input id={id} value={v[name]} onChange={(e) => setV({ ...v, [name]: e.target.value })} {...more} />}</Field>;
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const n = (t: string) => (t.trim() === "" ? null : +t);
    try {
      await put("/all-plans", { id: v.id, name: v.name, about: v.about, price_month: n(v.month), price_year: n(v.year), currency: v.currency, trial_days: +v.trial || 0, public: v.public, limits: { ...Object.fromEntries(limits.map((l) => [l.id, n(most[l.id] ?? "")])), sso: v.sso } });
      onDone();
    } catch (x) { setError((x as Error).message); }
  };
  return (
    <Dialog wide title={plan ? `Edit ${plan.name}` : "Add a plan"} onClose={onClose} foot={<><Button onClick={onClose}>Cancel</Button><Button kind="main" type="submit" form="plan">Save plan</Button></>}>
      <form id="plan" className="stack" onSubmit={submit}>
        <div className="grid">{box("name", "Name", { required: true, maxLength: 60 })}{box("id", "Short name for links", { required: true, disabled: !!plan, pattern: "[a-z0-9\\-]{2,30}" }, "Used in /signup?plan=…")}{box("about", "One line about it", { maxLength: 200 })}{box("trial", "Free trial in days", { type: "number", min: 0, max: 365 })}
          {box("month", "Price a month", { type: "number", min: 0, step: "0.01" }, "0 means free. Empty means on request.")}{box("year", "Price a year", { type: "number", min: 0, step: "0.01" })}{box("currency", "Currency", { required: true, pattern: "[A-Z]{3}", maxLength: 3 })}</div>
        <h3>Limits</h3><p className="help">Leave a box empty for no limit.</p>
        <LimitBoxes limits={limits} value={most} onChange={setMost} empty={() => "Unlimited"} />
        <label className="check"><input type="checkbox" checked={v.sso} onChange={(e) => setV({ ...v, sso: e.target.checked })} />Includes single sign-on with Microsoft Entra ID and Active Directory</label>
        <label className="check"><input type="checkbox" checked={v.public} onChange={(e) => setV({ ...v, public: e.target.checked })} />Offer it to customers</label>
        {error && <Notice>{error}</Notice>}
      </form>
    </Dialog>
  );
}

// ---- settings, operators, audit -----------------------------------------------------
type Mail = { enabled: boolean; method: string; host: string; port: number | string; security: string; username: string; password?: string; from_address: string; from_name: string; tenant: string; client_id: string; client_secret?: string; has_password: boolean; has_client_secret: boolean };
type Settings = { mode: string; confirm_email: boolean; public_url: string; support_email: string; support_phone: string; sites: string[]; grace_days: number; server_ip: string; terms_url: string; privacy_url: string; mail: Mail };

function Service() {
  const { data, error } = useData(() => get<Settings>("/settings"), []);
  return <Page title="Service settings" sub="Set up the mail account first, then the address, then open sign-up.">{error && <Notice>{error}</Notice>}{!data && !error && <Loading />}{data && <div className="split"><General saved={data} /><MailForm saved={data.mail} /></div>}</Page>;
}

function General({ saved }: { saved: Settings }) {
  const [v, setV] = useState({ ...saved, public_url: saved.public_url || location.origin, sites: saved.sites.join("\n"), grace_days: String(saved.grace_days) });
  const [error, setError] = useState("");
  const toast = useToast();
  const box = (name: "public_url" | "support_email" | "support_phone" | "terms_url" | "privacy_url" | "grace_days" | "server_ip", label: string, help?: string, more: object = {}) => <Field label={label} help={help}>{(id) => <Input id={id} value={v[name]} onChange={(e) => setV({ ...v, [name]: e.target.value })} {...more} />}</Field>;
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError("");
    try { const { mail: _, ...rest } = v; await put("/settings", { ...rest, grace_days: +v.grace_days || 0, sites: v.sites.split(/\s+/).filter(Boolean) }); toast("Settings saved"); } catch (x) { setError((x as Error).message); }
  };
  return (
    <form className="form" onSubmit={submit}>
      <section className="panel"><h2>Signing up</h2>
        <fieldset className="choices"><legend className="sr">Who can sign up</legend>{[["open", "Open", "Anyone can create an organisation."], ["approval", "With your approval", "New organisations wait under Requests until you approve them."], ["closed", "Closed", "Only you add customers."]].map(([id, label, what]) => <label key={id}><input type="radio" name="mode" checked={v.mode === id} onChange={() => setV({ ...v, mode: id })} /><span><strong>{label}</strong>{what}</span></label>)}</fieldset>
        <label className="check"><input type="checkbox" checked={v.confirm_email} onChange={(e) => setV({ ...v, confirm_email: e.target.checked })} />New customers confirm their email address</label>
        {!v.confirm_email && v.mode !== "closed" && <Notice tone="warn">Use this only for a test. Anybody can sign up with an address that is not theirs, and start a new trial each time.</Notice>}
        {box("public_url", "Address of this service", "Used in emails and in the addresses of customers' APIs.", { placeholder: "https://app.example.com" })}</section>
      <section className="panel"><h2>Shown to customers</h2>
        <div className="grid">{box("support_email", "Support email address", "Requests are sent here too.", { type: "email" })}{box("support_phone", "Support phone")}{box("terms_url", "Terms of service", undefined, { placeholder: "https://" })}{box("privacy_url", "Privacy policy", undefined, { placeholder: "https://" })}
          {box("server_ip", "Outgoing IP address of this server", "Customers let this address through their firewall, so that the service can reach their databases.")}{box("grace_days", "Days that everything keeps working after a plan ends", undefined, { type: "number", min: 0, max: 90 })}</div></section>
      <section className="panel"><h2>Your website</h2>
        <Field label="Websites that may send messages here" help="One address on each line, such as https://www.example.com. Needed for the contact form of your website.">{(id) => <textarea id={id} className="input" rows={2} value={v.sites} onChange={(e) => setV({ ...v, sites: e.target.value })} />}</Field></section>
      {error && <Notice>{error}</Notice>}<div><Button type="submit" kind="main">Save settings</Button></div>
    </form>
  );
}

function MailForm({ saved }: { saved: Mail }) {
  const [c, setC] = useState<Mail>({ ...saved, password: "", client_secret: "" });
  const [error, setError] = useState("");
  const [to, setTo] = useState("");
  const [busy, setBusy] = useState(false);
  const toast = useToast();
  const box = (name: keyof Mail, label: string, more: object = {}, help?: string) => <Field label={label} help={help}>{(id) => <Input id={id} value={String(c[name] ?? "")} onChange={(e) => setC({ ...c, [name]: e.target.value })} {...more} />}</Field>;
  const act = (fn: () => Promise<unknown>, done: string) => async () => { setBusy(true); setError(""); try { await fn(); toast(done); } catch (x) { setError((x as Error).message); } setBusy(false); };
  return (
    <aside className="panel">
      <h2>Mail account</h2>
      <p className="help">Sends invitations, confirmations, reminders and customers' notifications. A mail service made for apps, such as Amazon SES, delivers more reliably than an ordinary mailbox.</p>
      <label className="check"><input type="checkbox" checked={c.enabled} onChange={(e) => setC({ ...c, enabled: e.target.checked })} />Send email</label>
      <Field label="Send with">{(id) => <Select id={id} value={c.method} options={[["smtp", "Mail server (SMTP)"], ["microsoft", "Microsoft 365"]]} onChange={(e) => setC({ ...c, method: e.target.value })} />}</Field>
      {c.method === "smtp" ? <>{box("host", "Mail server", { placeholder: "smtp.example.com" })}
        <div className="grid"><Field label="Encryption">{(id) => <Select id={id} value={c.security} options={[["starttls", "STARTTLS"], ["tls", "TLS"], ["none", "None"]]} onChange={(e) => setC({ ...c, security: e.target.value, port: { starttls: 587, tls: 465, none: 25 }[e.target.value]! })} />}</Field>{box("port", "Port", { inputMode: "numeric" })}</div>
        {box("username", "User name")}{box("password", "Password", { type: "password", autoComplete: "new-password", placeholder: c.has_password ? "Saved. Leave empty to keep it." : "" })}</>
        : <>{box("tenant", "Directory (tenant) ID")}{box("client_id", "Application (client) ID")}{box("client_secret", "Client secret value", { type: "password", autoComplete: "new-password", placeholder: c.has_client_secret ? "Saved. Leave empty to keep it." : "" })}</>}
      {box("from_address", "Send from", { type: "email", placeholder: "dbfabric@example.com" })}{box("from_name", "Sender name")}
      {error && <Notice>{error}</Notice>}
      <div className="keybox"><Field label="Send a test to">{(id) => <Input id={id} type="email" value={to} onChange={(e) => setTo(e.target.value)} />}</Field><Button disabled={!to || busy} onClick={act(() => post("/mail/test", { to, settings: c }), "Test email accepted")}>Send test</Button></div>
      <div><Button kind="main" busy={busy} onClick={act(() => put("/mail", c), "Mail account saved")}>Save mail account</Button></div>
    </aside>
  );
}

function Operators({ me }: { me: string }) {
  const { data, error, reload } = useData(() => get<{ id: number; username: string; must_change: number; last_login: number | null }[]>("/operators"), []);
  const [adding, setAdding] = useState(false);
  const [name, setName] = useState("");
  const [fresh, setFresh] = useState("");
  const [drop, setDrop] = useState<{ id: number; username: string } | null>(null);
  const [change, setChange] = useState(false);
  const toast = useToast();
  return (
    <Page title="Operators" sub="People in your company who run this service. Every operator can do everything here." actions={<><Button onClick={() => setChange(true)}>Change my password</Button><Button kind="main" icon="plus" onClick={() => { setName(""); setFresh(""); setAdding(true); }}>Add an operator</Button></>}>
      {error && <Notice>{error}</Notice>}{!data && !error && <Loading />}
      {data && <div className="scroll"><table className="list"><thead><tr><th>User name</th><th>Last signed in</th><th>Status</th><th><span className="sr">Actions</span></th></tr></thead><tbody>{data.map((u) => <tr key={u.id}><td className="strong">{u.username}{u.username === me && <span className="tag">You</span>}</td><td>{ago(u.last_login)}</td><td>{u.must_change ? <span className="status warn">Temporary password</span> : <span className="status good">Active</span>}</td><td className="rowactions">{u.username !== me && <Button kind="quiet" onClick={() => setDrop(u)}>Delete</Button>}</td></tr>)}</tbody></table></div>}
      {adding && <Dialog title={fresh ? `Temporary password for ${name}` : "Add an operator"} onClose={() => setAdding(false)} foot={fresh ? <Button kind="main" onClick={() => setAdding(false)}>I have copied it</Button> : <Button kind="main" onClick={async () => { try { setFresh((await post<{ password: string }>("/operators", { username: name })).password); reload(); } catch (e) { toast((e as Error).message, true); } }}>Add operator</Button>}>
        {fresh ? <><p>It is shown only now, and has to be changed at the first sign-in.</p><div className="secret"><code>{fresh}</code><Copy text={fresh} /></div></> : <Field label="User name">{(id) => <Input id={id} autoFocus value={name} onChange={(e) => setName(e.target.value)} />}</Field>}</Dialog>}
      {change && <Dialog title="Change my password" onClose={() => setChange(false)}><NewPassword onDone={() => setChange(false)} /></Dialog>}
      {drop && <Confirm title={`Delete ${drop.username}?`} action="Delete operator" onClose={() => setDrop(null)} onYes={async () => { await del(`/operators/${drop.id}`); reload(); }}><p>They are signed out at once.</p></Confirm>}
    </Page>
  );
}

function Log() {
  const [rows, setRows] = useState<AuditLine[] | null>(null);
  const [more, setMore] = useState(true);
  const [error, setError] = useState("");
  const load = (before?: number) => get<AuditLine[]>("/audit" + (before ? `?before=${before}` : "")).then((r) => { setRows((x) => [...(before ? x ?? [] : []), ...r]); setMore(r.length === 100); }, (e: Error) => setError(e.message));
  useEffect(() => { load(); }, []);
  return (
    <Page title="Audit log" sub="What operators did, and who signed up. Each organisation has its own log that only its admins see.">
      {error && <Notice>{error}</Notice>}{!rows && !error && <Loading />}
      {rows && <div className="scroll"><table className="list tight"><thead><tr><th>When</th><th>Who</th><th>What</th><th>Name</th><th>Detail</th><th>From address</th></tr></thead><tbody>{rows.map((r) => <tr key={r.id}><td>{when(r.at)}</td><td>{r.actor}</td><td>{r.action}</td><td className="wrap">{r.target}</td><td className="wrap">{r.detail}</td><td>{r.client}</td></tr>)}</tbody></table></div>}
      {rows && more && rows.length > 0 && <div><Button onClick={() => load(rows[rows.length - 1].id)}>Show older</Button></div>}
    </Page>
  );
}
