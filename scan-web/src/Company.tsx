import { type FormEvent, useContext, useState } from "react";
import { ago, count, day, del, get, type Limits, money, num, type Payment, type PlanRow, post, price, put, when } from "./api";
import { PasswordForm } from "./Enter";
import { SessionCtx } from "./main";
import { Button, Confirm, Copy, Dialog, Field, Input, Link, Loading, Notice, Page, Segmented, Select, useCan, useData, useToast } from "./ui";

// ---- the benchmark -----------------------------------------------------------------
type Control = { number: string; section: string; level: number; name: string; how: string; state: "met" | "failed" | "review" | "unknown" | "nothing" | "unscanned"; open: number; checks: { id: string; title: string; open: number }[]; review: { met: number; note: string; actor: string; at: number } | null; reviewable: boolean };
const STATE: Record<Control["state"], [string, string]> = { met: ["good", "Met"], failed: ["bad", "Not met"], review: ["warn", "Look yourself"], unknown: ["warn", "Could not check"], nothing: ["off", "Nothing to check"], unscanned: ["off", "Not scanned"] };

export function Benchmark() {
  const { data, error, reload } = useData(() => get<{ name: string; version: string; controls: Control[] }>("/benchmark"), []);
  const [show, setShow] = useState("");
  const [open, setOpen] = useState<Control | null>(null);
  if (!data) return <Page title="CIS Benchmark">{error ? <Notice>{error}</Notice> : <Loading />}</Page>;
  const n = (s: string) => data.controls.filter((c) => c.state === s).length;
  const sections = [...new Set(data.controls.map((c) => c.section))];
  return (
    <Page title="CIS Benchmark" sub={`Where your AWS accounts stand against the ${data.name} ${data.version}, going by our own checks. This is not a certification.`}>
      <div className="filters"><Segmented label="What to show" value={show} options={[["", `All ${data.controls.length}`], ["failed", `Not met ${n("failed")}`], ["review", `Look yourself ${n("review")}`], ["met", `Met ${n("met")}`]]} onChange={setShow} /></div>
      {sections.map((s) => { const rows = data.controls.filter((c) => c.section === s && (!show || c.state === show)); return rows.length > 0 && <section key={s}><h2>{s}</h2><div className="scroll"><table className="list tight"><thead><tr><th>Control</th><th>What it is about</th><th>Level</th><th>Status</th></tr></thead>
        <tbody>{rows.map((c) => <tr key={c.number}><td>{c.number}</td><td className="title"><button className="linkish strong" onClick={() => setOpen(c)}>{c.name}</button></td><td>{c.level}</td><td><span className={"status " + STATE[c.state][0]}>{STATE[c.state][1]}</span>{c.open > 0 && <span className="small"> {num(c.open)} open</span>}</td></tr>)}</tbody></table></div></section>; })}
      {open && <Review c={open} onClose={() => setOpen(null)} onDone={() => { setOpen(null); reload(); }} />}
    </Page>
  );
}

function Review({ c, onClose, onDone }: { c: Control; onClose: () => void; onDone: () => void }) {
  const [note, setNote] = useState(c.review?.note ?? "");
  const can = useCan(), toast = useToast();
  const save = async (met: boolean | null) => { try { await put(`/benchmark/${c.number}`, { met, note }); toast("Saved"); onDone(); } catch (e) { toast((e as Error).message, true); } };
  return (
    <Dialog title={`${c.number} ${c.name}`} onClose={onClose}>
      {c.checks.length > 0 && <div><h3>Checks for this control</h3><ul className="fixes">{c.checks.map((k) => <li key={k.id}><Link to={`/findings/${k.id}`}><span className={"status " + (k.open ? "bad" : "good")}>{k.open ? `${k.open} open` : "None open"}</span><strong>{k.title}</strong></Link></li>)}</ul></div>}
      {c.reviewable && <><div><h3>{c.checks.length ? "What the checks cannot see" : "How to look at it yourself"}</h3><p>{c.how || "Compare the control's text in the benchmark with your account."}</p></div>
        {c.review && <p className="quote small">{c.review.met ? "Met" : "Not met"}, says {c.review.actor} on {day(c.review.at)}. {c.review.note}</p>}
        {can && <><Field label="Note">{(id) => <textarea id={id} className="input" rows={2} maxLength={1000} value={note} onChange={(e) => setNote(e.target.value)} />}</Field><div className="actions"><Button onClick={() => save(true)}>It is met</Button><Button onClick={() => save(false)}>It is not met</Button>{c.review && <Button kind="quiet" onClick={() => save(null)}>Remove the answer</Button>}</div></>}</>}
    </Dialog>
  );
}

// ---- people ---------------------------------------------------------------------------
type User = { id: number; email: string; name: string; role: string; disabled: number; must_change: number; created: number; last_login: number | null };
const ROLES: [string, string][] = [["reader", "Reader"], ["maintainer", "Maintainer"], ["admin", "Admin"]];

export const Password = ({ who, password, onClose }: { who: string; password: string; onClose: () => void }) => <Dialog title="Temporary password" onClose={onClose} foot={<Button kind="main" onClick={onClose}>Done</Button>}><p>Pass it on to {who} in a safe way. It is shown only now, and has to be changed at the first sign-in.</p><div className="secret"><code>{password}</code><Copy text={password} /></div></Dialog>;

export function Users() {
  const { data, error, reload } = useData(() => get<User[]>("/users"), []);
  const [v, setV] = useState<{ email: string; name: string; role: string } | null>(null);
  const [made, setMade] = useState<{ who: string; password: string } | null>(null);
  const [gone, setGone] = useState<User | null>(null);
  const [wrong, setWrong] = useState("");
  const me = useContext(SessionCtx)?.user?.email, toast = useToast();
  const change = async (u: User, body: object) => { try { const r = await put<{ password: string | null }>(`/users/${u.id}`, body); if (r.password) setMade({ who: u.name, password: r.password }); reload(); } catch (e) { toast((e as Error).message, true); } };
  if (!data) return <Page title="Users">{error ? <Notice>{error}</Notice> : <Loading />}</Page>;
  return (
    <Page title="Users" sub="Readers see findings. Maintainers also connect platforms, scan and accept findings. Admins also manage users and the plan." actions={<Button kind="main" icon="plus" onClick={() => { setWrong(""); setV({ email: "", name: "", role: "reader" }); }}>Add a user</Button>}>
      <div className="scroll"><table className="list users"><thead><tr><th>User</th><th>Role</th><th>Last sign-in</th><th /></tr></thead><tbody>{data.map((u) => <tr key={u.id}><td className="wrap"><span className="strong">{u.name}</span><div className="small">{u.email}</div></td>
        <td><Select aria-label={`Role of ${u.name}`} value={u.role} options={ROLES} disabled={u.email === me} onChange={(e) => change(u, { role: e.target.value })} /></td><td>{u.disabled ? <span className="status off">Turned off</span> : u.last_login ? ago(u.last_login) : "Never"}</td>
        <td className="rowactions">{u.email !== me && <><Button kind="quiet" onClick={() => change(u, { reset: true })}>New password</Button><Button kind="quiet" onClick={() => change(u, { disabled: !u.disabled })}>{u.disabled ? "Turn on" : "Turn off"}</Button><Button kind="quiet" onClick={() => setGone(u)}>Delete</Button></>}</td></tr>)}</tbody></table></div>
      {v && <Dialog title="Add a user" onClose={() => setV(null)} foot={<><Button onClick={() => setV(null)}>Cancel</Button><Button kind="main" type="submit" form="user">Add user</Button></>}>
        <form id="user" className="stack" onSubmit={async (e) => { e.preventDefault(); try { const r = await post<{ password: string }>("/users", v); setV(null); setMade({ who: v.name, password: r.password }); reload(); } catch (x) { setWrong((x as Error).message); } }}>
          <Field label="Name">{(id) => <Input id={id} required autoFocus maxLength={100} value={v.name} onChange={(e) => setV({ ...v, name: e.target.value })} />}</Field><Field label="Email address">{(id) => <Input id={id} required type="email" value={v.email} onChange={(e) => setV({ ...v, email: e.target.value })} />}</Field>
          <Field label="Role">{(id) => <Select id={id} value={v.role} options={ROLES} onChange={(e) => setV({ ...v, role: e.target.value })} />}</Field>{wrong && <Notice>{wrong}</Notice>}</form></Dialog>}
      {made && <Password {...made} onClose={() => setMade(null)} />}
      {gone && <Confirm title={`Delete ${gone.name}?`} action="Delete" onClose={() => setGone(null)} onYes={async () => { await del(`/users/${gone.id}`); reload(); }}><p>They can no longer sign in. What they did stays in the audit log.</p></Confirm>}
    </Page>
  );
}

export function Audit() {
  const { data, error } = useData(() => get<{ at: number; actor: string; action: string; target: string; client: string }[]>("/audit"), []);
  return <Page title="Audit log" sub="The last 500 entries.">{!data ? error ? <Notice>{error}</Notice> : <Loading /> : <div className="scroll"><table className="list tight"><thead><tr><th>When</th><th>Who</th><th>What</th><th>From</th></tr></thead><tbody>{data.map((a, i) => <tr key={i}><td>{when(a.at)}</td><td>{a.actor}</td><td className="wrap">{a.action}{a.target && <div className="small">{a.target}</div>}</td><td>{a.client}</td></tr>)}</tbody></table></div>}</Page>;
}

export function Account() {
  const s = useContext(SessionCtx)!;
  return <Page title={s.user!.name} sub={s.user!.email}><section className="panel narrow"><h2>Password</h2><PasswordForm onDone={() => {}} /></section></Page>;
}

// ---- plan --------------------------------------------------------------------------------
export function Included({ limits, words }: { limits: Limits; words: Record<string, string> }) {
  return <ul className="included">{Object.entries(words).map(([k, w]) => { const n = limits[k] as number | null; return <li key={k}><b>{n === null ? "Unlimited" : num(n)}</b> {n === 1 ? w.replace(/s$/, "") : w}</li>; })}<li>{limits.daily ? "Daily scans" : "Weekly scans"}</li></ul>;
}
type PlanData = { plan: PlanRow; until: number | null; trial: boolean; state: string; limits: Limits; used: Record<string, number>; wanted: string; plans: PlanRow[]; words: Record<string, string>; contact: string; payments: Payment[] };

export function Plan() {
  const { data, error, reload } = useData(() => get<PlanData>("/plan"), []);
  const [want, setWant] = useState<PlanRow | null>(null);
  const [message, setMessage] = useState("");
  const toast = useToast();
  if (!data) return <Page title="Plan">{error ? <Notice>{error}</Notice> : <Loading />}</Page>;
  return (
    <Page title="Plan" sub={`You are on the ${data.plan.name} plan${data.until ? `, ${data.trial ? "on trial" : "paid"} until ${day(data.until)}` : ""}.`}>
      {data.wanted && <Notice tone="info">You asked for a plan: {data.wanted} We will contact you to arrange it.</Notice>}
      <section className="panel"><h2>What you use</h2><ul className="meters">{Object.entries(data.words).map(([k, w]) => { const most = data.limits[k] as number | null, used = data.used[k], part = most ? Math.min(100, (100 * used) / most) : 0;
        return <li key={k}><div><span>{w[0].toUpperCase() + w.slice(1)}</span><b>{num(used)}{most !== null && ` of ${num(most)}`}</b></div>{most === null ? <p className="small">No limit</p> : <div className="bar" role="meter" aria-label={w} aria-valuemin={0} aria-valuemax={most} aria-valuenow={used}><i style={{ width: `${part}%` }} /></div>}</li>; })}</ul></section>
      <section><h2>Plans</h2><div className="plans">{data.plans.map((p) => <article key={p.id} className={p.id === data.plan.id ? "mine" : ""}><h3>{p.name}</h3><p>{p.about}</p><p className="price">{price(p)}</p>{!!p.price_year && <p className="small">or {money(p.price_year, p.currency)} a year, tax not included</p>}<Included limits={p.limits} words={data.words} />
        {p.id === data.plan.id && !data.trial ? <span className="status good">Your plan</span> : <Button onClick={() => { setMessage(""); setWant(p); }}>{p.id === data.plan.id ? "Keep this plan" : `Ask for ${p.name}`}</Button>}</article>)}</div></section>
      {data.payments.length > 0 && <section><h2>Payments</h2><PaymentTable rows={data.payments} /></section>}
      {data.contact && <p>Questions? Write to {data.contact}.</p>}
      {want && <Dialog title={`Ask for the ${want.name} plan`} onClose={() => setWant(null)} foot={<><Button onClick={() => setWant(null)}>Cancel</Button><Button kind="main" onClick={async () => { try { await post("/plan", { plan: want.id, message }); toast("We got your request"); setWant(null); reload(); } catch (e) { toast((e as Error).message, true); } }}>Send request</Button></>}>
        <p>{price(want)}. We contact you to arrange the payment, and your plan changes when it arrives.</p><Field label="Message (optional)">{(id) => <textarea id={id} className="input" rows={3} maxLength={1000} value={message} onChange={(e) => setMessage(e.target.value)} />}</Field></Dialog>}
    </Page>
  );
}
const PaymentTable = ({ rows }: { rows: Payment[] }) => <div className="scroll"><table className="list tight"><thead><tr><th>Received</th><th>Amount</th><th>Reference</th><th>Paid until</th></tr></thead><tbody>{rows.map((p) => <tr key={p.at}><td>{day(p.at)}</td><td>{money(p.amount, p.currency)}</td><td className="wrap">{p.reference}</td><td>{p.until && day(p.until)}</td></tr>)}</tbody></table></div>;

// ---- for the operator ---------------------------------------------------------------------
type Customer = { id: number; name: string; plan: string; plan_name: string; until: number | null; created: number; wanted: string; note: string; trial: boolean; raw_state: "active" | "waiting" | "closed"; state: string; own: boolean; extra: Limits; limits: Limits; used: Record<string, number>; admins: { email: string; name: string }[]; last_scan: number | null; payments: Payment[] };
type Service = { public_url: string; signup: string; show_cis: boolean; fixes: boolean; preview: string; contact: string; terms: string; privacy: string; smtp_host: string; smtp_port: number; smtp_user: string; smtp_from: string; has_password: boolean; plans: PlanRow[]; words: Record<string, string> };
const ORG: Record<string, [string, string]> = { active: ["good", "Active"], late: ["warn", "Past its end date"], stopped: ["bad", "Paused, plan ended"], waiting: ["warn", "Waits for approval"], closed: ["off", "Closed"] };
const iso = (at: number | null) => (at ? new Date(at * 1000).toISOString().slice(0, 10) : "");
const until = (d: string) => (d ? Date.parse(d + "T23:59:59Z") / 1000 : null);

export function Customers({ onChanged }: { onChanged: () => void }) {
  const { data, error, reload } = useData(() => Promise.all([get<Customer[]>("/operator/customers"), get<Service>("/operator/settings")]), []);
  const [open, setOpen] = useState<Customer | null>(null);
  const [pay, setPay] = useState<Customer | null>(null);
  const [adding, setAdding] = useState(false);
  const [made, setMade] = useState<{ who: string; password: string } | null>(null);
  if (!data) return <Page title="Customers">{error ? <Notice>{error}</Notice> : <Loading />}</Page>;
  const [rows, service] = data;
  const done = () => { setOpen(null); setPay(null); setAdding(false); reload(); onChanged(); };
  return (
    <Page title="Customers" sub="You see how much each customer uses, never what was found there." actions={<Button kind="main" icon="plus" onClick={() => setAdding(true)}>Add a customer</Button>}>
      {service.signup === "closed" && <Notice tone="info">Sign-up is closed, so only you can add customers. You can open it under <Link to="/service">Service settings</Link>.</Notice>}
      <div className="scroll"><table className="list"><thead><tr><th>Organisation</th><th>Status</th><th>Plan</th><th>Uses</th><th>Last scan</th><th /></tr></thead><tbody>{rows.map((c) => <tr key={c.id}><td className="wrap"><span className="strong">{c.name}</span><div className="small">{c.admins.map((a) => a.email).join(", ")}</div>{c.wanted && <div className="hint">Asks for {c.wanted}</div>}</td>
        <td>{c.own ? <span className="none">Your company</span> : <span className={"status " + ORG[c.state][0]}>{ORG[c.state][1]}</span>}</td><td>{c.plan_name}<div className="small">{c.until ? `${c.trial ? "Trial" : "Paid"} until ${day(c.until)}` : c.own ? "" : "No end date"}</div></td>
        <td className="small">{count(c.used.accounts, "account")}, {count(c.used.servers, "server")}<br />{count(c.used.apps, "site")}, {count(c.used.users, "user")}</td><td>{ago(c.last_scan)}</td><td className="rowactions">{!c.own && <><Button kind="quiet" onClick={() => setPay(c)}>Payment</Button><Button kind="quiet" onClick={() => setOpen(c)}>{c.raw_state === "waiting" ? "Approve or edit" : "Edit"}</Button></>}</td></tr>)}</tbody></table></div>
      {adding && <Add service={service} onClose={() => setAdding(false)} onDone={(m) => { done(); setMade(m); }} />}
      {open && <EditCustomer c={open} service={service} onClose={() => setOpen(null)} onDone={done} />}
      {pay && <Pay c={pay} service={service} onClose={() => setPay(null)} onDone={done} />}
      {made && <Password {...made} onClose={() => setMade(null)} />}
    </Page>
  );
}

function Add({ service, onClose, onDone }: { service: Service; onClose: () => void; onDone: (m: { who: string; password: string }) => void }) {
  const [v, setV] = useState({ company: "", name: "", email: "", plan: service.plans[0].id });
  const [error, setError] = useState("");
  const box = (k: "company" | "name" | "email", label: string, more: object = {}) => <Field label={label}>{(id) => <Input id={id} required maxLength={100} value={v[k]} onChange={(e) => setV({ ...v, [k]: e.target.value })} {...more} />}</Field>;
  return <Dialog title="Add a customer" onClose={onClose} foot={<><Button onClick={onClose}>Cancel</Button><Button kind="main" type="submit" form="org">Add customer</Button></>}><form id="org" className="stack" onSubmit={async (e) => { e.preventDefault(); try { const r = await post<{ password: string }>("/operator/customers", v); onDone({ who: v.name, password: r.password }); } catch (x) { setError((x as Error).message); } }}>
    {box("company", "Company", { autoFocus: true })}{box("name", "First admin")}{box("email", "Their email address", { type: "email" })}<Field label="Plan">{(id) => <Select id={id} value={v.plan} options={service.plans.filter((p) => p.price_month !== null).map((p) => [p.id, p.name])} onChange={(e) => setV({ ...v, plan: e.target.value })} />}</Field>{error && <Notice>{error}</Notice>}</form></Dialog>;
}

function EditCustomer({ c, service, onClose, onDone }: { c: Customer; service: Service; onClose: () => void; onDone: () => void }) {
  const [v, setV] = useState({ name: c.name, plan: c.plan, until: iso(c.until), state: c.raw_state, note: c.note });
  const [extra, setExtra] = useState<Record<string, string>>(Object.fromEntries(Object.keys(service.words).map((k) => [k, k in c.extra ? String(c.extra[k] ?? "") : ""])));
  const [typed, setTyped] = useState("");
  const [gone, setGone] = useState(false);
  const [error, setError] = useState("");
  const save = async (state: string) => { try { await put(`/operator/customers/${c.id}`, { ...v, state, until: v.until === iso(c.until) ? c.until : until(v.until), extra: Object.fromEntries(Object.entries(extra).filter(([, x]) => x !== "").map(([k, x]) => [k, +x])) }); onDone(); } catch (x) { setError((x as Error).message); } };
  if (gone) return <Confirm title={`Delete ${c.name}?`} action="Delete for good" onClose={() => setGone(false)} onYes={async () => { await del(`/operator/customers/${c.id}?name=${encodeURIComponent(typed)}`); onDone(); }}><p>Their users, platforms, findings and history are removed and cannot be brought back.</p><Field label={`Type ${c.name} to confirm`}>{(id) => <Input id={id} value={typed} onChange={(e) => setTyped(e.target.value)} />}</Field></Confirm>;
  return (
    <Dialog title={c.name} onClose={onClose} foot={<><Button kind="quiet" className="left" onClick={() => setGone(true)}>Delete</Button><Button onClick={onClose}>Cancel</Button>{c.raw_state === "waiting" && <Button onClick={() => save("waiting")}>Save only</Button>}<Button kind="main" onClick={() => save(c.raw_state === "waiting" ? "active" : v.state)}>{c.raw_state === "waiting" ? "Approve" : "Save"}</Button></>}>
      <div className="grid"><Field label="Company">{(id) => <Input id={id} value={v.name} onChange={(e) => setV({ ...v, name: e.target.value })} />}</Field><Field label="Plan">{(id) => <Select id={id} value={v.plan} options={service.plans.map((p) => [p.id, p.name])} onChange={(e) => setV({ ...v, plan: e.target.value })} />}</Field>
        <Field label="Until" help="Empty means no end.">{(id) => <Input id={id} type="date" value={v.until} onChange={(e) => setV({ ...v, until: e.target.value })} />}</Field>
        {c.raw_state !== "waiting" && <Field label="Status">{(id) => <Select id={id} value={v.state} options={[["active", "Active"], ["closed", "Closed, nobody can sign in"]]} onChange={(e) => setV({ ...v, state: e.target.value as "active" })} />}</Field>}</div>
      <h3>Agreed limits</h3><p className="help">Fill in only what differs from the plan.</p><div className="grid">{Object.entries(service.words).map(([k, w]) => <Field key={k} label={w[0].toUpperCase() + w.slice(1)}>{(id) => <Input id={id} type="number" min={0} placeholder="As in the plan" value={extra[k]} onChange={(e) => setExtra({ ...extra, [k]: e.target.value })} />}</Field>)}</div>
      <Field label="Note for yourself">{(id) => <textarea id={id} className="input" rows={2} maxLength={2000} value={v.note} onChange={(e) => setV({ ...v, note: e.target.value })} />}</Field>
      {error && <Notice>{error}</Notice>}
    </Dialog>
  );
}

function Pay({ c, service, onClose, onDone }: { c: Customer; service: Service; onClose: () => void; onDone: () => void }) {
  const plan = service.plans.find((p) => p.id === c.plan);
  const [v, setV] = useState({ amount: String(plan?.price_month ?? ""), months: "1", reference: "" });
  const [error, setError] = useState("");
  return <Dialog title={`Payment from ${c.name}`} onClose={onClose} foot={<><Button onClick={onClose}>Cancel</Button><Button kind="main" type="submit" form="pay">Record payment</Button></>}><form id="pay" className="stack" onSubmit={async (e: FormEvent) => { e.preventDefault(); try { await post(`/operator/customers/${c.id}/payment`, { amount: +v.amount, months: +v.months, reference: v.reference }); onDone(); } catch (x) { setError((x as Error).message); } }}>
    <p>For the {c.plan_name} plan. The time is added to {c.until && c.until > Date.now() / 1000 ? `the end date, ${day(c.until)}` : "today"}.</p>
    <Field label="Paid for">{(id) => <Select id={id} value={v.months} options={[["1", "1 month"], ["3", "3 months"], ["6", "6 months"], ["12", "1 year"]]} onChange={(e) => setV({ ...v, months: e.target.value, amount: plan?.price_month ? String(e.target.value === "12" ? plan.price_year : plan.price_month * +e.target.value) : v.amount })} />}</Field>
    <Field label={`Amount in ${plan?.currency ?? "INR"}`}>{(id) => <Input id={id} required type="number" min={0} step="0.01" value={v.amount} onChange={(e) => setV({ ...v, amount: e.target.value })} />}</Field><Field label="Reference (optional)">{(id) => <Input id={id} maxLength={200} value={v.reference} onChange={(e) => setV({ ...v, reference: e.target.value })} />}</Field>
    {error && <Notice>{error}</Notice>}{c.payments.length > 0 && <PaymentTable rows={c.payments} />}</form></Dialog>;
}

export function ServiceSettings({ onChanged }: { onChanged: () => void }) {
  const { data, error } = useData(() => get<Service>("/operator/settings"), []);
  return <Page title="Service settings" sub="For the company that runs this service.">{data ? <Settings start={data} onChanged={onChanged} /> : error ? <Notice>{error}</Notice> : <Loading />}</Page>;
}

function Settings({ start, onChanged }: { start: Service; onChanged: () => void }) {
  const [v, setV] = useState({ ...start, smtp_password: "" });
  const [plans, setPlans] = useState(start.plans);
  const [error, setError] = useState("");
  const toast = useToast();
  const box = (k: "public_url" | "contact" | "terms" | "privacy" | "smtp_host" | "smtp_user" | "smtp_from" | "smtp_password", label: string, more: object = {}, help?: string) => <Field label={label} help={help}>{(id) => <Input id={id} value={v[k]} onChange={(e) => setV({ ...v, [k]: e.target.value })} {...more} />}</Field>;
  const save = async () => { try { await put("/operator/settings", v); setError(""); toast("Saved"); onChanged(); return true; } catch (x) { setError((x as Error).message); return false; } };
  const row = (i: number, patch: object) => setPlans(plans.map((p, j) => (j === i ? { ...p, ...patch } : p)));
  const cell = (n: number | null | undefined, label: string, set: (n: number | null) => void) => <Input type="number" min={0} aria-label={label} placeholder="None" value={n ?? ""} onChange={(e) => set(e.target.value === "" ? null : +e.target.value)} />;
  const preview = (k: string, on: boolean) => { const now = v.preview.split(", ").filter((x) => x && x !== k); setV({ ...v, preview: [...now, ...(on ? [k] : [])].join(", ") }); };
  return (
    <>
      <section className="panel stack"><h2>Sign-up and what customers see</h2>
        <Segmented label="Sign-up" value={v.signup} options={[["closed", "Closed"], ["approval", "You approve each one"], ["open", "Open to everybody"]]} onChange={(signup) => setV({ ...v, signup })} />
        <div className="grid">{box("public_url", "Address of this service", { placeholder: "https://scan.example.com" }, "Used in emails and in the script for servers.")}{box("contact", "Contact shown to customers", { placeholder: "sales@example.com" })}{box("terms", "Address of your terms")}{box("privacy", "Address of your privacy policy")}</div>
        <label className="check top"><input type="checkbox" checked={v.show_cis} onChange={(e) => setV({ ...v, show_cis: e.target.checked })} /><span>Show CIS control numbers to customers<span className="small" style={{ display: "block" }}>CIS allows commercial use only to its members. Turn this on once you have the membership. You see the numbers yourself either way.</span></span></label>
        <label className="check top"><input type="checkbox" checked={v.fixes} onChange={(e) => setV({ ...v, fixes: e.target.checked })} /><span>Let customers run fixes in their AWS accounts<span className="small" style={{ display: "block" }}>Their admins have to set up a second role and turn it on for each account first. Your own organisation can always do this.</span></span></label>
        <div><h3>Marked as preview</h3><p className="help">Customers see the mark beside these clouds. Take it off once scans of real accounts gave the right results.</p><div className="actions" style={{ marginTop: 8, gap: 20 }}>{[["aws", "Amazon Web Services"], ["azure", "Microsoft Azure"], ["gcp", "Google Cloud"]].map(([k, l]) => <label key={k} className="check"><input type="checkbox" checked={v.preview.includes(k)} onChange={(e) => preview(k, e.target.checked)} />{l}</label>)}</div></div>
      </section>
      <section className="panel stack"><h2>Email</h2><p className="none">Needed for open sign-up, to confirm email addresses.</p><div className="grid">{box("smtp_host", "Mail server", { placeholder: "smtp.example.com" })}<Field label="Port">{(id) => <Input id={id} type="number" value={v.smtp_port} onChange={(e) => setV({ ...v, smtp_port: +e.target.value })} />}</Field>{box("smtp_user", "User name")}{box("smtp_password", "Password", { type: "password", autoComplete: "new-password", placeholder: v.has_password ? "Saved" : "" })}{box("smtp_from", "Sender", { type: "email" })}</div>
        <div><Button onClick={async () => { if (await save()) try { await post("/operator/mail-test"); toast("Sent to your own address"); } catch (e) { toast((e as Error).message, true); } }}>Save and send a test</Button></div></section>
      {error && <Notice>{error}</Notice>}<div><Button kind="main" onClick={save}>Save settings</Button></div>
      <section><h2>Plans</h2><p className="none" style={{ marginBottom: 10 }}>An empty price means on request. An empty limit means no limit.</p><div className="scroll"><table className="list tight edit"><thead><tr><th>Plan</th><th>A month</th><th>A year</th><th>Trial days</th>{Object.values(start.words).map((w) => <th key={w}>{w[0].toUpperCase() + w.slice(1)}</th>)}<th>Daily</th></tr></thead>
        <tbody>{plans.map((p, i) => <tr key={p.id}><td><Input aria-label="Name" value={p.name} onChange={(e) => row(i, { name: e.target.value })} /></td><td>{cell(p.price_month, "Price a month", (n) => row(i, { price_month: n }))}</td><td>{cell(p.price_year, "Price a year", (n) => row(i, { price_year: n }))}</td><td>{cell(p.trial_days, "Trial days", (n) => row(i, { trial_days: n ?? 0 }))}</td>
          {Object.keys(start.words).map((k) => <td key={k}>{cell(p.limits[k] as number | null, start.words[k], (n) => row(i, { limits: { ...p.limits, [k]: n } }))}</td>)}<td><input type="checkbox" aria-label="Daily scans" checked={!!p.limits.daily} onChange={(e) => row(i, { limits: { ...p.limits, daily: e.target.checked } })} /></td></tr>)}</tbody></table></div>
        <div style={{ marginTop: 12 }}><Button onClick={async () => { try { await put("/operator/plans", plans); toast("Plans saved"); } catch (e) { toast((e as Error).message, true); } }}>Save plans</Button></div></section>
    </>
  );
}
