import { useState } from "react";
import { get, post } from "../api";
import { Button, Copy, Dialog, Field, Link, Loading, Notice, Page, useCan, useData, useOrg, useToast } from "../ui";

export type Limits = Record<string, number | null | boolean>;
export type PlanRow = { id: string; name: string; about: string; price_month: number | null; price_year: number | null; currency: string; trial_days: number; limits: Limits; public?: boolean; orgs?: number };
export type Payment = { id: number; at: number; amount: number; currency: string; reference: string; plan: string; until: number | null; actor?: string };
type Report = {
  plan: string; address: string; resets: string; limits: { id: string; label: string; most: number | null; used: number }[]; sso: boolean; plans: PlanRow[];
  support_email: string; support_phone: string; waiting: { plan: string; at: number } | null; payments: Payment[];
};

export const num = (n: number) => n.toLocaleString("en-IN");
export const money = (n: number, currency: string) => new Intl.NumberFormat(currency === "INR" ? "en-IN" : undefined, { style: "currency", currency, minimumFractionDigits: n % 1 ? 2 : 0, maximumFractionDigits: 2 }).format(n);
export const day = (at: number) => new Date(at * 1000).toLocaleDateString(undefined, { day: "numeric", month: "long", year: "numeric" });
export const price = (p: PlanRow) => (p.price_month === null ? "Price on request" : p.price_month === 0 ? "No charge" : `${money(p.price_month, p.currency)} a month`);

export const single = (label: string) => label.replace(/^(\S+(?: connection| endpoint| call| sync)?)s\b/, "$1").replace(/^(database connection|API endpoint|live sync)s/, "$1");
/** The limits of a plan as short lines. */
export function Included({ limits, labels }: { limits: Limits; labels: { id: string; label: string }[] }) {
  return <ul className="included">{labels.map((l) => { const n = limits[l.id]; return n === 0 ? <li key={l.id} className="none">No {l.label}</li> : <li key={l.id}><b>{n === null ? "Unlimited" : num(n as number)}</b> {n === 1 ? single(l.label) : l.label}</li>; })}
    <li className={limits.sso ? "" : "none"}>{limits.sso ? "Single sign-on" : "No single sign-on"}</li></ul>;
}

/** Shown above every page when the time is up or nearly up. */
export function PlanNotice() {
  const org = useOrg(), admin = useCan("admin");
  if (!org?.until || !org.state) return null;
  const left = Math.ceil((org.until - Date.now() / 1000) / 86400), what = org.trial ? "trial" : "plan";
  const act = admin ? <Link to="/plan">Choose a plan</Link> : "Ask an admin of your organisation to choose a plan.";
  if (org.state === "stopped") return <Notice>Your {what} ended on {day(org.until)}. Migrations, live syncs and APIs are stopped. Nothing was deleted. {act}</Notice>;
  if (org.state === "late") return <Notice tone="warn">Your {what} ended on {day(org.until)}. Everything keeps working until {day(org.until + (org.grace_days ?? 0) * 86400)}. {act}</Notice>;
  if (org.trial ? left <= 14 : left <= 7) return <Notice tone="info">Your {what} ends in {left} {left === 1 ? "day" : "days"}, on {day(org.until)}. {act}</Notice>;
  return null;
}

export function Plan({ onChanged }: { onChanged: () => void }) {
  const { data, error, reload } = useData(() => get<Report>("/plan"), []);
  const [want, setWant] = useState<PlanRow | null>(null);
  const org = useOrg();
  if (!data) return <Page title="Plan and usage">{error ? <Notice>{error}</Notice> : <Loading />}</Page>;
  const now = data.plans.find((p) => p.id === data.plan);
  return (
    <Page title="Plan and usage" sub={<>{org?.name} is on the {org?.plan} plan{org?.until ? `, ${org.trial ? "on trial" : "paid"} until ${day(org.until)}` : ""}.</>}>
      {data.waiting && <Notice tone="info">You asked for the {data.plans.find((p) => p.id === data.waiting!.plan)?.name ?? data.waiting.plan} plan on {day(data.waiting.at)}. We will contact you to arrange it.</Notice>}
      <section className="panel">
        <h2>What you use</h2>
        <ul className="meters">{data.limits.map((l) => {
          const part = l.most ? Math.min(100, (l.used / l.most) * 100) : 0;
          return <li key={l.id}><div><span>{l.label[0].toUpperCase() + l.label.slice(1).replace(" a month", " this month")}</span><b>{num(l.used)}{l.most === null ? "" : ` of ${num(l.most)}`}</b></div>
            {l.most === null ? <p className="small">No limit</p> : <div className="bar" role="meter" aria-label={l.label} aria-valuemin={0} aria-valuemax={l.most} aria-valuenow={Math.min(l.used, l.most)}><i className={part >= 100 ? "over" : part >= 80 ? "near" : ""} style={{ width: `${l.used ? Math.max(part, 2) : 0}%` }} /></div>}</li>;
        })}</ul>
        <p className="help">API calls, copied rows and data sent out start again from zero on {data.resets}. Data sent out is what goes to your target databases and what your APIs answer. At a limit, more is refused with a message. You are never charged extra.</p>
      </section>
      <section>
        <h2>Plans</h2>
        <div className="plans">{data.plans.map((p) => (
          <article key={p.id} className={p.id === data.plan ? "mine" : ""}>
            <h3>{p.name}</h3><p>{p.about}</p>
            <p className="price">{price(p)}</p>{!!p.price_year && <p className="small">or {money(p.price_year, p.currency)} a year, tax not included</p>}
            <Included limits={p.limits} labels={data.limits} />
            {p.id === data.plan && !org?.trial ? <span className="status good">Your plan</span> : <Button kind={now && (p.price_month ?? Infinity) >= (now.price_month ?? Infinity) ? "main" : undefined} onClick={() => setWant(p)}>{p.price_month === 0 ? "Change to Free" : p.id === data.plan ? "Keep this plan" : `Ask for ${p.name}`}</Button>}
          </article>))}</div>
      </section>
      {data.payments.length > 0 && <section><h2>Payments</h2><div className="scroll"><table className="list tight"><thead><tr><th>Received</th><th>Amount</th><th>Reference</th><th>Paid until</th></tr></thead>
        <tbody>{data.payments.map((p, i) => <tr key={i}><td>{day(p.at)}</td><td>{money(p.amount, p.currency)}</td><td>{p.reference}</td><td>{p.until ? day(p.until) : ""}</td></tr>)}</tbody></table></div></section>}
      <section className="panel">
        <h2>Your address</h2>
        <p className="help">Everyone in your organisation signs in here. Your APIs start with the same address, followed by /api.</p>
        <div className="secret"><code>{data.address}</code><Copy text={data.address} /></div>
        {(data.support_email || data.support_phone) && <p>Questions? {data.support_email && <a href={`mailto:${data.support_email}`}>{data.support_email}</a>}{data.support_email && data.support_phone && ", "}{data.support_phone}</p>}
      </section>
      {want && <Ask plan={want} onClose={() => setWant(null)} onDone={() => { setWant(null); reload(); onChanged(); }} />}
    </Page>
  );
}

function Ask({ plan, onClose, onDone }: { plan: PlanRow; onClose: () => void; onDone: () => void }) {
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const toast = useToast();
  const free = plan.price_month === 0;
  const send = async () => {
    setBusy(true);
    try {
      const r = await post<{ done: string }>("/plan", { plan: plan.id, message });
      toast(r.done === "changed" ? `You are on the ${plan.name} plan now` : "We got your request");
      onDone();
    } catch (x) { setError((x as Error).message); setBusy(false); }
  };
  return (
    <Dialog title={free ? `Change to the ${plan.name} plan?` : `Ask for the ${plan.name} plan`} onClose={onClose} foot={<><Button onClick={onClose}>Cancel</Button><Button kind="main" busy={busy} onClick={send}>{free ? "Change plan" : "Send request"}</Button></>}>
      {free ? <p>The change applies at once. Live syncs that the plan does not include are turned off.</p> : <>
        <p>{price(plan)}. We contact you to arrange the payment, and your plan changes when it arrives.</p>
        <Field label="Message (optional)">{(id) => <textarea id={id} className="input" rows={3} maxLength={2000} value={message} onChange={(e) => setMessage(e.target.value)} />}</Field></>}
      {error && <Notice>{error}</Notice>}
    </Dialog>
  );
}
