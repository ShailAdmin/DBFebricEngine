import { type FormEvent, useEffect, useState } from "react";
import { type PlanRow, post, price } from "./api";
import type { Session } from "./main";
import { Button, Field, go, Input, Link, Loading, Notice, Select, useToast } from "./ui";

/** Sign in, create the first account, or sign up. */
export function Enter({ session, path, onDone }: { session: Session; path: string; onDone: () => void }) {
  const way = session.setup ? "setup" : path === "/signup" && session.signup !== "closed" ? "signup" : "login";
  const [v, setV] = useState({ code: "", company: "", name: "", email: "", password: "", plan: "free" });
  const [plans, setPlans] = useState<PlanRow[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [next, setNext] = useState("");
  const [product, setProduct] = useState<"scan" | "fabric" | "both">("scan");
  const [fabricOpen, setFabricOpen] = useState<boolean | null>(null);
  useEffect(() => { if (way === "signup" && session.fabric) fetch(session.fabric + "/platform/info", { signal: AbortSignal.timeout(8000) }).then((r) => r.json()).then((d: { mode: string }) => setFabricOpen(d.mode !== "closed"), () => setFabricOpen(false)); }, [way, session.fabric]);
  const elsewhere = way === "signup" && product !== "scan";  // DB Fabric's page signs up for it, and for both
  useEffect(() => { setError(""); if (way === "signup") fetch("/platform/info").then((r) => r.json()).then((d: { plans: PlanRow[] }) => {
    setPlans(d.plans);
    const asked = new URLSearchParams(location.search).get("plan"); // the website's plan buttons
    if (d.plans.some((p) => p.id === asked && p.price_month !== null)) setV((x) => ({ ...x, plan: asked! }));
  }); }, [way]);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      const r = await post<{ next?: string }>("/" + way, v);
      if (r.next) setNext(r.next);
      else { if (path === "/signup") go("/", true); onDone(); }
    } catch (x) { setError((x as Error).message); }
    setBusy(false);
  };
  const box = (name: "code" | "company" | "name" | "email" | "password", label: string, more: object = {}, help?: string) => <Field label={label} help={help}>{(id) => <Input id={id} required value={v[name]} onChange={(e) => setV({ ...v, [name]: e.target.value })} {...more} />}</Field>;
  const fresh = way !== "login";
  return (
    <main className="signin">
      <div className="pitch"><h2>See what is open in your clouds, servers and web applications. Then close it, step by step.</h2><ul>{["Amazon Web Services", "Microsoft Azure", "Google Cloud", "Linux servers", "Web applications"].map((x) => <li key={x}>{x}</li>)}</ul></div>
      {next ? <form><img className="logo" src="/logo.svg" alt={session.company} /><h1>{next === "email" ? "Check your email" : "Thank you"}</h1>
        <p>{next === "email" ? `We sent a link to ${v.email}. Open it within one day to finish.` : "We will look at your request and approve it. You can already sign in, and scans work after the approval."}</p><div><Button onClick={() => { setNext(""); go("/"); }}>Go to sign-in</Button></div></form> :
      <form onSubmit={submit}>
        <img className="logo" src="/logo.svg" alt={session.company} />
        <h1>{way === "setup" ? "Create the first account" : way === "signup" ? "Create your account" : session.product}</h1>
        <p>{way === "setup" ? "The setup code proves that you control the server. The installer printed it." : way === "signup" ? "You become the first admin of your organisation." : "Sign in to see your findings."}</p>
        {way === "signup" && session.fabric && <fieldset className="products"><legend>What do you want to use?</legend>{([["scan", session.product, "Find and fix weak spots in clouds, servers and web applications."], ["fabric", "DB Fabric", "Copy data between databases, and serve it through APIs."], ["both", "Both", "One sign-up opens an account in each."]] as const).map(([id, name, about]) =>
          <label key={id}><input type="radio" name="product" checked={product === id} disabled={id !== "scan" && !fabricOpen} onChange={() => setProduct(id)} /><span><strong>{name}</strong>{id !== "scan" && fabricOpen === false ? "Sign-up is not open yet." : about}</span></label>)}</fieldset>}
        {elsewhere ? <div className="actions"><a className="btn main" href={`${session.fabric}/signup?product=${product}${product === "both" ? `&scan_plan=${encodeURIComponent(v.plan)}` : ""}`}>Continue</a><Link to="/" className="btn quiet">I have an account</Link></div> : <>
        {way === "setup" && box("code", "Setup code")}
        {fresh && box("company", "Company", { maxLength: 100, autoComplete: "organization" })}
        {fresh && box("name", "Your name", { maxLength: 100, autoComplete: "name" })}
        {box("email", "Email address", { type: "email", autoComplete: "username" })}
        {box("password", "Password", { type: "password", autoComplete: fresh ? "new-password" : "current-password", minLength: fresh ? 10 : undefined }, fresh ? "At least 10 characters." : undefined)}
        {way === "signup" && plans.length > 0 && <Field label="Plan" help={plans.find((p) => p.id === v.plan)?.trial_days ? `Free for the first ${plans.find((p) => p.id === v.plan)!.trial_days} days.` : undefined}>{(id) => <Select id={id} value={v.plan} options={plans.filter((p) => p.price_month !== null).map((p) => [p.id, `${p.name}, ${price(p).toLowerCase()}`])} onChange={(e) => setV({ ...v, plan: e.target.value })} />}</Field>}
        {error && <Notice>{error}</Notice>}
        <div className="actions"><Button type="submit" kind="main" busy={busy}>{way === "setup" ? "Create account" : way === "signup" ? "Sign up" : "Sign in"}</Button>
          {way === "login" && session.signup !== "closed" && <Link to="/signup" className="btn quiet">Create an account</Link>}{way === "signup" && <Link to="/" className="btn quiet">I have an account</Link>}</div>
        {way === "signup" && (session.terms || session.privacy) && <p className="small">By signing up you accept the {session.terms && <a href={session.terms}>terms</a>}{session.terms && session.privacy && " and the "}{session.privacy && <a href={session.privacy}>privacy policy</a>}.</p>}
        {way === "login" && <p className="small">Forgot your password? An admin of your organisation can reset it.</p>}
        </>}
      </form>}
    </main>
  );
}

export function ConfirmEmail({ onDone }: { onDone: () => void }) {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const token = location.hash.slice(1);
  // A click, because mail programs open links by themselves to look at them.
  return <main className="bare stack"><h1>Confirm your email address</h1>{error ? <><Notice>{error}</Notice><div><Link to="/signup" className="btn">Sign up again</Link></div></> :
    <div><Button kind="main" busy={busy} onClick={async () => { setBusy(true); try { await post("/confirm", { token }); go("/", true); onDone(); } catch (x) { setError((x as Error).message); } }}>Confirm and continue</Button></div>}{!token && <Loading />}</main>;
}

export function PasswordForm({ onDone, label = "Change password" }: { onDone: () => void; label?: string }) {
  const [v, setV] = useState({ current: "", new: "" });
  const [error, setError] = useState("");
  const toast = useToast();
  return (
    <form className="stack" onSubmit={async (e) => { e.preventDefault(); try { await post("/password", v); setV({ current: "", new: "" }); setError(""); toast("Password changed"); onDone(); } catch (x) { setError((x as Error).message); } }}>
      <Field label="Current password">{(id) => <Input id={id} required type="password" autoComplete="current-password" value={v.current} onChange={(e) => setV({ ...v, current: e.target.value })} />}</Field>
      <Field label="New password" help="At least 10 characters.">{(id) => <Input id={id} required type="password" minLength={10} autoComplete="new-password" value={v.new} onChange={(e) => setV({ ...v, new: e.target.value })} />}</Field>
      {error && <Notice>{error}</Notice>}<div><Button type="submit" kind="main">{label}</Button></div>
    </form>
  );
}
