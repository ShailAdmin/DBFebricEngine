import { type FormEvent, type ReactNode, useState } from "react";
import { get, post } from "../api";
import { Button, Field, Input, Link, Loading, Notice, useData } from "../ui";
import { type PlanRow, price } from "./Plan";
import { Terms, Welcoming } from "./SignIn";

type Info = { company: string; mode: "open" | "approval" | "closed"; confirm: boolean; email: boolean; support_email: string; support_phone: string; terms: string; privacy: string; scan: string };
type Product = "fabric" | "scan" | "both";
const SCANNER = "Compliance and Security";

function Frame({ children, onSubmit }: { children: (info: Info) => ReactNode; onSubmit?: (e: FormEvent) => void }) {
  const { data, error } = useData(() => get<Info>("/info"), []);
  return <Welcoming><form onSubmit={onSubmit ?? ((e) => e.preventDefault())}>{data ? <><img className="logo" src="/logo.svg" alt={data.company} />{children(data)}<Terms org={data} /></> : error ? <Notice>{error}</Notice> : <Loading />}</form></Welcoming>;
}
const Help = ({ info }: { info: Info }) => (info.support_email ? <p>Write to <a href={`mailto:${info.support_email}`}>{info.support_email}</a>{info.support_phone && ` or call ${info.support_phone}`}.</p> : null);

// The organisation this browser signed up for or opened last, so that nobody has to type its address twice.
const LAST = "dbfabric.org";
const last = () => { try { return localStorage.getItem(LAST) ?? ""; } catch { return ""; } };
const remember = (slug: string) => { try { localStorage.setItem(LAST, slug); } catch { /* private window */ } };

export function Home() {
  const [slug, setSlug] = useState(last);
  const [lost, setLost] = useState(false);
  const [email, setEmail] = useState("");
  const [sent, setSent] = useState(false);
  const [error, setError] = useState("");
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError("");
    if (!lost) {
      const name = slug.trim().toLowerCase().replace(/^https?:\/\/[^/]+/, "").replace(/^\/?(o\/)?/, "").split("/")[0].replace(/\s+/g, "-");
      const r = await fetch(`/o/${encodeURIComponent(name)}/internal/session`).catch(() => null);
      if (r?.ok) { remember(name); location.href = `/o/${name}/`; }
      else setError(r ? (await r.json().catch(() => null))?.detail ?? "That did not work. Try again." : "The server did not answer. Try again.");
      return;
    }
    try { await post("/find", { email }); setSent(true); } catch (x) { setError((x as Error).message); }
  };
  return <Frame onSubmit={submit}>{(info) => sent ? <>
    <h1>Look in your inbox</h1><p>If {email} belongs to an organisation here, its address is on its way.</p>
    <button type="button" className="linkish left" onClick={() => { setSent(false); setLost(false); }}>Back</button>
  </> : <>
    <h1>{lost ? "Find your organisation" : "Sign in to DB Fabric"}</h1>
    <p>{lost ? "We email you the address where you sign in." : "Every organisation has its own address here."}</p>
    {lost ? <Field label="Your email address" key="email">{(id) => <Input id={id} required autoFocus type="email" autoComplete="email" value={email} onChange={(e) => setEmail(e.target.value)} />}</Field>
      : <Field label="Address of your organisation" key="slug">{(id) => <span className="address"><span>{location.host}/o/</span><Input id={id} required autoFocus placeholder="your-company" autoCapitalize="none" value={slug} onChange={(e) => setSlug(e.target.value)} /></span>}</Field>}
    {error && <Notice>{error}</Notice>}
    <Button type="submit" kind="main">{lost ? "Send me the address" : "Continue"}</Button>
    {info.email && <button type="button" className="linkish left" onClick={() => { setLost(!lost); setError(""); }}>{lost ? "Back" : "I do not know the address"}</button>}
    {info.mode !== "closed" && <p>New here? <Link to="/signup">Create an account for your organisation</Link></p>}
  </>}</Frame>;
}

const PRODUCTS: [Product, string, string][] = [
  ["fabric", "DB Fabric", "Copy data between databases, and serve it through APIs."],
  ["scan", SCANNER, "Find and fix weak spots in clouds, servers and web applications."],
  ["both", "Both", "One sign-up opens an account in each."],
];
type Scanner = { url: string; mode: "open" | "approval" | "closed"; plans: PlanRow[] };
/** The other app, asked by the browser because the two servers do not talk to each other. Without an answer it cannot be chosen. */
async function scanner(): Promise<Scanner | null> {
  const { scan: url } = await get<Info>("/info");
  if (!url) return null;
  try { return { url, ...(await (await fetch(url + "/platform/info", { signal: AbortSignal.timeout(8000) })).json()) }; } catch { return { url, mode: "closed", plans: [] }; }
}

const Plans = ({ name, title, plans, picked, onPick }: { name: string; title: string; plans: PlanRow[]; picked?: string; onPick: (id: string) => void }) => plans.length ? (
  <fieldset className="choices compact"><legend>{title}</legend>{plans.map((p) => <label key={p.id}><input type="radio" name={name} checked={picked === p.id} onChange={() => onPick(p.id)} />
    <span><strong>{p.name}<em>{price(p)}</em></strong>{p.about}{p.trial_days > 0 && `. ${p.trial_days} days free, no payment details needed`}</span></label>)}</fieldset>) : null;

export function SignUp() {
  const asked = new URLSearchParams(location.search).get("plan") ?? "";
  const { data: plans } = useData(() => get<PlanRow[]>("/plans"), []);
  const [v, setV] = useState({ company: "", name: "", email: "", phone: "", website: "", message: "" });
  const [picked, setPicked] = useState(asked);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState<"" | "mail" | "message">("");
  const [product, setProduct] = useState<Product>(() => { const p = new URLSearchParams(location.search).get("product"); return p === "scan" || p === "both" ? p : "fabric"; });
  const [scanPlan, setScanPlan] = useState(() => new URLSearchParams(location.search).get("scan_plan") ?? "");
  const { data: scan } = useData(scanner, []);
  const open = !!scan && scan.mode !== "closed";  // the other app takes sign-ups
  const wants: Product = open ? product : "fabric";
  const scanPlans = scan?.plans.filter((p) => p.price_month !== null) ?? [];
  const other = scanPlans.find((p) => p.id === scanPlan) ?? scanPlans[0];
  const plan = plans?.find((p) => p.id === picked) ?? plans?.find((p) => p.price_month !== null);
  const talk = wants !== "scan" && plan?.price_month === null;
  const box = (name: keyof typeof v, label: string, more: object = {}, help?: string) => (
    <Field label={label} help={help}>{(id) => <Input id={id} required value={v[name]} onChange={(e) => setV({ ...v, [name]: e.target.value })} {...more} />}</Field>);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      if (talk) await post("/contact", { ...v, message: `[${plan!.name}${wants === "both" ? `, and ${SCANNER} ${other?.name ?? ""}` : ""}] ${v.message}` });
      else {
        const { token } = await post<{ token?: string }>("/signup", { ...v, plan: plan?.id ?? "", product: wants, scan_plan: other?.id ?? "" });
        if (token) { history.replaceState(null, "", "/confirm#" + token); dispatchEvent(new PopStateEvent("popstate")); return; }
      }
      setDone(talk ? "message" : "mail");
    } catch (x) { setError((x as Error).message); }
    setBusy(false);
  };
  return <Frame onSubmit={submit}>{(info) => {
    if (info.mode === "closed" && !done && !talk) return <><h1>Signing up is closed right now</h1>{open && <a href={scan.url + "/signup"}>Sign up for {SCANNER} only</a>}<Help info={info} /><Link to="/">Go to sign-in</Link></>;
    if (done === "mail") return <><h1>Confirm your email address</h1><p>We sent a link to {v.email}. Open it within 2 days to choose your password. If it does not arrive, look in the spam folder.</p></>;
    if (done === "message") return <><h1>We got your message</h1><p>We will write to {v.email}.</p><Link to="/">Go to sign-in</Link></>;
    return <>
      <h1>{talk ? `Talk to us about ${plan.name}` : "Create your account"}</h1>
      <p>{talk ? "Tell us what you need, and we will write back with an offer." : info.mode === "approval" ? "We look at every sign-up before the account opens." : wants !== "fabric" && (scan?.mode === "approval" || !info.confirm) ? `It takes a minute. Scans in ${SCANNER} start to work when we have approved your sign-up.` : !info.confirm ? "It takes a minute, and you can start at once." : "You can start as soon as you have confirmed your email address."}</p>
      {info.scan && <fieldset className="choices compact"><legend>What do you want to use?</legend>{PRODUCTS.map(([id, name, about]) => <label key={id}><input type="radio" name="product" disabled={id !== "fabric" && !open} checked={wants === id} onChange={() => setProduct(id)} />
        <span><strong>{name}</strong>{id === "fabric" || open || !scan ? about : "Sign-up is not open yet."}</span></label>)}</fieldset>}
      {wants !== "scan" && <Plans name="plan" title={wants === "both" ? "Plan for DB Fabric" : "Plan"} plans={plans ?? []} picked={plan?.id} onPick={setPicked} />}
      {wants !== "fabric" && <Plans name="scan-plan" title={wants === "both" ? `Plan for ${SCANNER}` : "Plan"} plans={scanPlans} picked={other?.id} onPick={setScanPlan} />}
      {box("company", "Name of your organisation", { minLength: 2, maxLength: 80, autoComplete: "organization" })}
      <div className="grid">{box("name", "Your name", { maxLength: 120, autoComplete: "name" })}{box("phone", "Phone (optional)", { required: false, type: "tel", maxLength: 40, autoComplete: "tel" })}</div>
      {box("email", "Work email address", { type: "email", maxLength: 254, autoComplete: "email" }, talk ? undefined : "This becomes your user name.")}
      {talk && <Field label="What do you need?">{(id) => <textarea id={id} required className="input" rows={3} maxLength={3000} value={v.message} onChange={(e) => setV({ ...v, message: e.target.value })} />}</Field>}
      <div className="sr" aria-hidden="true"><input tabIndex={-1} name="website" autoComplete="off" value={v.website} onChange={(e) => setV({ ...v, website: e.target.value })} /></div>
      {error && <Notice>{error}</Notice>}
      <Button type="submit" kind="main" busy={busy}>{talk ? "Send message" : "Create account"}</Button>
      <p>Already have an account? <Link to="/">Sign in</Link></p>
    </>;
  }}</Frame>;
}

type Made = { mode: string; address: string; username: string; scan?: string; ticket?: string };

/** The end of a sign-up that includes Compliance and Security. Each app has its own address and its own sign-in. */
function Opened({ made, scan, info, busy, onRetry }: { made: Made; scan: { state?: string; error?: string } | null; info: Info; busy: boolean; onRetry: () => void }) {
  const waits = made.mode === "approval";
  return <>
    <h1>{scan?.error ? (made.address ? "One of two accounts is ready" : "Your account is not ready yet") : made.address ? "Your accounts are ready" : "Your account is ready"}</h1>
    <p>Your user name is {made.username}.{made.address && " The password you chose works for both. If you change it in one, the other keeps the old one."}</p>
    {made.address && <section className="opened"><h2>DB Fabric</h2>{waits && <p>We look at your sign-up and contact you when this account is ready. You will sign in at this address:</p>}
      <div className="secret"><code>{location.origin + made.address}</code></div>{!waits && <a className="btn main" href={made.address + "/"}>Open DB Fabric</a>}</section>}
    <section className="opened"><h2>{SCANNER}</h2>{scan?.error ? <><Notice>This account was not created. {scan.error}</Notice><Button type="button" busy={busy} onClick={onRetry}>Try again</Button></>
      : <>{scan?.state === "waiting" && <p>You can sign in and look around. Scans start to work when we have approved your sign-up.</p>}
        <div className="secret"><code>{made.scan}</code></div><a className="btn main" href={made.scan + "/"}>Open {SCANNER}</a></>}</section>
    <Help info={info} />
  </>;
}

export function Confirm() {
  const [token] = useState(() => location.hash.slice(1));
  const [password, setPassword] = useState("");
  const [error, setError] = useState(token ? "" : "This link is not complete. Open the whole address, or sign up again.");
  const [busy, setBusy] = useState(false);
  const [made, setMade] = useState<Made | null>(null);
  const [scan, setScan] = useState<{ state?: string; error?: string } | null>(null);
  const openScan = async (m: Made) => {
    try {
      const r = await fetch(m.scan + "/platform/signup", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ticket: m.ticket, password }) });
      const d = await r.json().catch(() => null);
      setScan(r.ok ? { state: d.state } : { error: d?.detail ?? "That did not work." });
    } catch { setScan({ error: "The server did not answer." }); }
  };
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    try { const m = await post<Made>("/signup/confirm", { token, password }); if (m.address) remember(m.address.split("/").pop()!); if (m.ticket) await openScan(m); setMade(m); } catch (x) { setError((x as Error).message); }
    setBusy(false);
  };
  return <Frame onSubmit={submit}>{(info) => made?.ticket ? <Opened made={made} scan={scan} info={info} busy={busy} onRetry={async () => { setBusy(true); await openScan(made); setBusy(false); }} /> : made ? made.mode === "approval" ? <><h1>Thank you</h1><p>We look at your sign-up and contact you when your account is ready. You will sign in at this address:</p><div className="secret"><code>{location.origin + made.address}</code></div><Help info={info} /></>
    : <><h1>Your account is ready</h1><p>This is the address of your organisation. Your user name is {made.username}.</p><div className="secret"><code>{location.origin + made.address}</code></div><a className="btn main" href={made.address + "/"}>Go and sign in</a></>
    : <><h1>Choose your password</h1><p>{info.confirm ? "With this, your email address is confirmed too." : "This is the last step."}</p>
      <Field label="Password" help="At least 10 characters.">{(id) => <Input id={id} required autoFocus type="password" minLength={10} maxLength={200} autoComplete="new-password" value={password} onChange={(e) => setPassword(e.target.value)} />}</Field>
      {error && <Notice>{error}</Notice>}
      <Button type="submit" kind="main" busy={busy} disabled={!token}>Create account</Button>
      {error && <Link to="/signup">Sign up again</Link>}</>}</Frame>;
}
