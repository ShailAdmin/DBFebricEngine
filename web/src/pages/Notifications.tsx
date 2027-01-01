import { type FormEvent, useEffect, useState } from "react";
import { get, post, put, when } from "../api";
import { Button, Dialog, Empty, Field, Input, Link, Loading, Notice, Page, Segmented, Select, useData, useOrg, useToast } from "../ui";

type Recipient = { address: string; events: string[] };
type Settings = {
  enabled: boolean; method: "included" | "smtp" | "microsoft"; host: string; port: number | string; security: string; username: string; password?: string;
  tenant: string; client_id: string; client_secret?: string; from_address: string; from_name: string; public_url: string; details: boolean;
  recipients: Recipient[]; has_password: boolean; has_client_secret: boolean; events: { id: string; label: string }[];
};
type Mail = { id: number; created: number; recipient: string; subject: string; status: "queued" | "sent" | "failed"; attempts: number; sent: number | null; error: string | null };
const PORTS: Record<string, number> = { starttls: 587, tls: 465, none: 25 };

export function Notifications() {
  const { data, error } = useData(() => get<Settings>("/email"), []);
  const [tab, setTab] = useState<"settings" | "sent">("settings");
  return (
    <Page title="Notifications" sub="Send an email when an activity finishes or something changes.">
      <Segmented label="Section" value={tab} onChange={setTab} options={[["settings", "Settings"], ["sent", "Sent emails"]]} />
      {error && <Notice>{error}</Notice>}
      {!data && !error && <Loading />}
      {data && <div hidden={tab !== "settings"}><Form saved={data} /></div>}
      {tab === "sent" && <Sent />}
    </Page>
  );
}

function Form({ saved }: { saved: Settings }) {
  const fresh = (s: Settings): Settings => ({ ...s, password: "", client_secret: "", public_url: s.public_url || location.origin });
  const all = saved.events.map((e) => e.id);
  const [c, setC] = useState<Settings>(() => ({ ...fresh(saved), recipients: saved.recipients.length ? saved.recipients : [{ address: "", events: all }] }));
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [testing, setTesting] = useState(false);
  const org = useOrg();
  const toast = useToast();
  const set = (patch: Partial<Settings>) => setC((x) => ({ ...x, ...patch }));
  const person = (i: number, patch: Partial<Recipient>) => set({ recipients: c.recipients.map((r, n) => (n === i ? { ...r, ...patch } : r)) });
  const text = (name: keyof Settings, label: string, placeholder?: string, help?: string) => (
    <Field label={label} help={help}>{(id) => <Input id={id} value={String(c[name] ?? "")} placeholder={placeholder} onChange={(e) => set({ [name]: e.target.value })} />}</Field>
  );
  const secret = (name: "password" | "client_secret", label: string, has: boolean) => (
    <Field label={label}>{(id) => <Input id={id} type="password" autoComplete="new-password" value={c[name] ?? ""} placeholder={has ? "Saved. Leave empty to keep it." : ""} onChange={(e) => set({ [name]: e.target.value })} />}</Field>
  );
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      const r = await put<Settings>("/email", { ...c, recipients: c.recipients.filter((x) => x.address.trim()) });
      setC({ ...fresh(r), recipients: r.recipients.length ? r.recipients : [{ address: "", events: all }] });
      toast(r.enabled ? "Email notifications are on" : "Settings saved. Email notifications are off");
    } catch (x) {
      setError((x as Error).message);
    }
    setBusy(false);
  };
  return (
    <form className="split" onSubmit={submit}>
      <div className="form">
        <section className="panel">
          <h2>Who is told, and about what</h2>
          <label className="check"><input type="checkbox" checked={c.enabled} onChange={(e) => set({ enabled: e.target.checked })} />Send email notifications</label>
          {c.recipients.map((r, i) => (
            <fieldset key={i} className="recipient">
              <legend className="sr">Recipient {i + 1}</legend>
              <div className="pick">
                <Input type="email" aria-label={`Email address of recipient ${i + 1}`} placeholder="name@example.com" value={r.address} onChange={(e) => person(i, { address: e.target.value })} />
                <Button kind="quiet" onClick={() => person(i, { events: r.events.length === all.length ? [] : all })}>{r.events.length === all.length ? "Clear all" : "Choose all"}</Button>
                {c.recipients.length > 1 && <Button kind="quiet" aria-label={`Remove recipient ${i + 1}`} onClick={() => set({ recipients: c.recipients.filter((_, n) => n !== i) })}>Remove</Button>}
              </div>
              <div className="events">{c.events.map((e) => <label key={e.id} className="check"><input type="checkbox" checked={r.events.includes(e.id)}
                onChange={() => person(i, { events: r.events.includes(e.id) ? r.events.filter((x) => x !== e.id) : [...r.events, e.id] })} />{e.label}</label>)}</div>
            </fieldset>
          ))}
          <div><Button icon="plus" onClick={() => set({ recipients: [...c.recipients, { address: "", events: all }] })}>Add a recipient</Button></div>
        </section>
        <section className="panel">
          <h2>What the emails contain</h2>
          <label className="check top"><input type="checkbox" checked={c.details} onChange={(e) => set({ details: e.target.checked })} /><span>Include the database's error message when something fails. These messages can contain values from your rows.</span></label>
          {!org && text("public_url", "Address of this app", "https://data.example.com", "Used for the link in each email. Leave it empty to send no link.")}
        </section>
      </div>
      <aside className="panel">
        <h2>How emails are sent</h2>
        <Segmented label="Send with" value={c.method} onChange={(method) => set({ method })} options={[...(org ? [["included", "DB Fabric"] as ["included", string]] : []), ["smtp", "Mail server (SMTP)"], ["microsoft", "Microsoft 365"]]} />
        {c.method === "included" ? <p className="help">We send the emails for you. Recipients have to be users of this organisation. To write to anyone else, use your own mail server or Microsoft 365.</p> : c.method === "smtp" ? <>
          {text("host", "Mail server", "smtp.example.com")}
          <div className="grid">
            <Field label="Encryption">{(id) => <Select id={id} value={c.security} options={[["starttls", "STARTTLS"], ["tls", "TLS"], ["none", "None"]]}
              onChange={(e) => set({ security: e.target.value, ...(Object.values(PORTS).includes(+c.port) ? { port: PORTS[e.target.value] } : {}) })} />}</Field>
            <Field label="Port">{(id) => <Input id={id} inputMode="numeric" value={c.port} onChange={(e) => set({ port: e.target.value })} />}</Field>
          </div>
          {text("username", "User name", undefined, "Leave it empty if your server needs no sign-in.")}
          {secret("password", "Password", c.has_password)}
        </> : <>
          <p className="help">For companies on Microsoft 365, where signing in to the mail server with a password is being phased out. In Entra ID, give an app registration the Microsoft Graph application permission Mail.Send and grant admin consent. <Link to="/guide/notifications">See each step</Link></p>
          {text("tenant", "Directory (tenant) ID", "00000000-0000-0000-0000-000000000000")}
          {text("client_id", "Application (client) ID", "00000000-0000-0000-0000-000000000000")}
          {secret("client_secret", "Client secret value", c.has_client_secret)}
        </>}
        {c.method !== "included" && text("from_address", "Send from", "dbfabric@example.com", c.method === "microsoft" ? "An existing mailbox in your Microsoft 365." : undefined)}
        {c.method === "smtp" && text("from_name", "Sender name")}
        <div><Button onClick={() => setTesting(true)}>Send a test email</Button></div>
      </aside>
      <div className="saverow">{error && <Notice>{error}</Notice>}<Button type="submit" kind="main" busy={busy}>Save settings</Button></div>
      {testing && <Test settings={c} onClose={() => setTesting(false)} />}
    </form>
  );
}

function Test({ settings, onClose }: { settings: Settings; onClose: () => void }) {
  const [to, setTo] = useState(settings.recipients[0]?.address ?? "");
  const [state, setState] = useState<{ busy?: boolean; error?: string; done?: string }>({});
  const send = async () => {
    setState({ busy: true });
    try {
      await post("/email/test", { to, settings });
      setState({ done: `Accepted for ${to}. If it does not arrive, look in the spam folder.` });
    } catch (x) {
      setState({ error: (x as Error).message });
    }
  };
  return (
    <Dialog title="Send a test email" onClose={onClose} foot={<><Button onClick={onClose}>Close</Button><Button kind="main" busy={state.busy} onClick={send}>Send test email</Button></>}>
      <div className="stack">
        <p>This uses the settings on the screen, even if you have not saved them yet.</p>
        <Field label="Send it to">{(id) => <Input id={id} type="email" autoFocus value={to} onChange={(e) => setTo(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); send(); } }} />}</Field>
        {state.error && <Notice>{state.error}</Notice>}
        {state.done && <Notice tone="good">{state.done}</Notice>}
      </div>
    </Dialog>
  );
}

function Sent() {
  const { data, error, reload } = useData(() => get<Mail[]>("/email/log"), []);
  const waiting = data?.some((m) => m.status === "queued");
  useEffect(() => {
    if (!waiting) return;
    const t = setInterval(reload, 4000);
    return () => clearInterval(t);
  }, [waiting, reload]);
  if (error) return <Notice>{error}</Notice>;
  if (!data) return <Loading />;
  if (!data.length) return <Empty title="No emails yet">Once notifications are on, each email is listed here with whether it was sent.</Empty>;
  return (
    <div className="scroll"><table className="list">
      <thead><tr><th>When</th><th>To</th><th>Subject</th><th>Status</th></tr></thead>
      <tbody>{data.map((m) => <tr key={m.id}><td>{when(m.created)}</td><td>{m.recipient}</td><td className="wrap">{m.subject.replace("[DB Fabric] ", "")}{m.error && <div className="small">{m.error}</div>}</td>
        <td>{m.status === "sent" ? <span className="status good">Sent</span> : m.status === "failed" ? <span className="status bad">Not sent</span> : <span className={"status " + (m.attempts ? "warn" : "live")}>{m.attempts ? "Will try again" : "Sending"}</span>}</td></tr>)}</tbody>
    </table></div>
  );
}
