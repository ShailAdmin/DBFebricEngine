import { type FormEvent, type InputHTMLAttributes, useState } from "react";
import { ago, get, post, put, when } from "../api";
import { Button, Dialog, Field, Input, Link, Loading, Notice, Page, type Role, Status, useData, useToast } from "../ui";
import { ROLES } from "./Users";

export function PasswordForm({ label, onDone }: { label: string; onDone?: () => void }) {
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const toast = useToast();
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      await post("/password", { current, new: next });
      setCurrent("");
      setNext("");
      toast("Password changed");
      onDone?.();
    } catch (x) {
      setError((x as Error).message);
    }
    setBusy(false);
  };
  return (
    <form className="panel narrow stack" onSubmit={submit}>
      <Field label="Current password">{(id) => <Input id={id} type="password" required autoComplete="current-password" value={current} onChange={(e) => setCurrent(e.target.value)} />}</Field>
      <Field label="New password" help="At least 10 characters.">{(id) => <Input id={id} type="password" required minLength={10} autoComplete="new-password" value={next} onChange={(e) => setNext(e.target.value)} />}</Field>
      {error && <Notice>{error}</Notice>}
      <div><Button type="submit" kind="main" busy={busy}>{label}</Button></div>
    </form>
  );
}

type Person = {
  id: number; username: string; role: Role; source: "local" | "entra" | "ldap"; disabled: number; must_change: number; created: number; last_login: number | null;
  full_name: string; email: string; phone: string; job_title: string; department: string; employee_id: string;
};
type Profile = {
  person: Person;
  migrations: { id: number; name: string; source: string; target: string; created: number; made: number; runs: number; last_run: number | null; status: string | null; rows: number }[];
  endpoints: { id: number; name: string; method: string; path: string; enabled: number; created: number; connection: string }[];
  connections: { id: number; name: string; engine: string; created: number }[];
  keys: { id: number; name: string; prefix: string; created: number; last_used: number | null; expires: number | null }[];
  activity: { id: number; at: number; action: string; target: string; detail: string; client: string }[];
};
export type Details = Pick<Person, "full_name" | "email" | "phone" | "job_title" | "department" | "employee_id">;
export const NO_DETAILS: Details = { full_name: "", email: "", phone: "", job_title: "", department: "", employee_id: "" };

export function DetailFields({ value, onChange, managed }: { value: Details; onChange: (d: Details) => void; managed?: boolean }) {
  const field = (name: keyof Details, label: string, more: InputHTMLAttributes<HTMLInputElement> = {}) => (
    <Field label={label}>{(id) => <Input id={id} maxLength={120} value={value[name]} onChange={(e) => onChange({ ...value, [name]: e.target.value })} {...more} />}</Field>
  );
  return <>
    {field("full_name", "Full name", { disabled: managed })}{field("email", "Email", { type: "email", disabled: managed })}
    {field("phone", "Phone number", { type: "tel", maxLength: 30 })}{field("job_title", "Job title")}
    {field("department", "Department")}{field("employee_id", "Employee ID")}
  </>;
}

/** Your own profile, or with an id someone else's, which only admins can open. */
export function ProfilePage({ id, onChanged }: { id: number | null; onChanged?: () => void }) {
  const at = id === null ? "/profile" : `/users/${id}/profile`;
  const { data, error } = useData(() => get<Profile>(at), [at]);
  if (error) return <Notice>{error}</Notice>;
  return data ? <Shown first={data} at={at} own={id === null} onChanged={onChanged} /> : <Loading />;
}

function Shown({ first, at, own, onChanged }: { first: Profile; at: string; own: boolean; onChanged?: () => void }) {
  const [data, setData] = useState(first);
  const [form, setForm] = useState<Details>(first.person);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [asking, setAsking] = useState(false);
  const toast = useToast();
  const p = data.person;
  const role = ROLES.find((r) => r.id === p.role)!;
  const dirty = (Object.keys(NO_DETAILS) as (keyof Details)[]).some((k) => form[k] !== p[k]);
  const save = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      const next = await put<Profile>(at, Object.fromEntries(Object.keys(NO_DETAILS).map((k) => [k, form[k as keyof Details]])));
      setData(next);
      setForm(next.person);
      toast("Profile saved");
      onChanged?.();
    } catch (x) {
      setError((x as Error).message);
    }
    setBusy(false);
  };
  const nothing = !data.migrations.length && !data.endpoints.length && !data.connections.length && !data.keys.length;
  const who = own ? "you" : p.full_name || p.username;
  return (
    <Page title={p.full_name || p.username} sub={own ? "Your details, and what you have done in this app." : <Link to="/users">All users</Link>}
      actions={own && p.source === "local" && <Button icon="key" onClick={() => setAsking(true)}>Change password</Button>}>
      <div className="split profile">
        <div className="form">
          {nothing && <section className="panel"><h2>Integrations</h2><p className="none">{p.role === "reader" ? "Readers can look at integrations but not create or run them." : `Migrations, API endpoints, databases and API keys that ${who} ${own ? "create" : "creates"} are listed here.`}</p></section>}
          {!!data.migrations.length && <section><h2>Migrations</h2><div className="scroll"><table className="list tight">
            <thead><tr><th>Name</th><th>From and into</th><th>Created</th><th>Runs</th><th>Rows copied</th><th>Latest run</th></tr></thead>
            <tbody>{data.migrations.map((m) => <tr key={m.id}><td className="wrap"><Link to={`/migrations/${m.id}`} className="strong">{m.name}</Link></td>
              <td><span className="ends"><b className="src">{m.source}</b><i /><b className="dst">{m.target}</b></span></td><td>{m.made ? ago(m.created) : "By someone else"}</td>
              <td>{m.runs.toLocaleString()}</td><td>{m.rows.toLocaleString()}</td><td>{m.status ? <><Status value={m.status} /> <span className="small">{ago(m.last_run)}</span></> : "Not run yet"}</td></tr>)}</tbody></table></div>
            <p className="help under">Counts only the runs that {who} started, not the scheduled ones.</p></section>}
          {!!data.endpoints.length && <section><h2>API endpoints</h2><div className="scroll"><table className="list tight">
            <thead><tr><th>Name</th><th>Address</th><th>Reads from</th><th>Created</th><th>Status</th></tr></thead>
            <tbody>{data.endpoints.map((e) => <tr key={e.id}><td className="wrap"><Link to={`/endpoints/${e.id}`} className="strong">{e.name}</Link></td><td className="code path wrap">{e.method} /api{e.path}</td><td>{e.connection}</td><td>{ago(e.created)}</td>
              <td><span className={"status " + (e.enabled ? "good" : "off")}>{e.enabled ? "On" : "Off"}</span></td></tr>)}</tbody></table></div></section>}
          {!!data.connections.length && <section><h2>Databases</h2><div className="scroll"><table className="list tight"><thead><tr><th>Name</th><th>Connected</th></tr></thead>
            <tbody>{data.connections.map((c) => <tr key={c.id}><td className="wrap"><Link to={`/databases/${c.id}`} className="strong">{c.name}</Link></td><td>{ago(c.created)}</td></tr>)}</tbody></table></div></section>}
          {!!data.keys.length && <section><h2>API keys</h2><div className="scroll"><table className="list tight"><thead><tr><th>Name</th><th>Starts with</th><th>Created</th><th>Last used</th></tr></thead>
            <tbody>{data.keys.map((k) => <tr key={k.id}><td className="wrap"><Link to="/keys" className="strong">{k.name}</Link></td><td className="code">{k.prefix}…</td><td>{ago(k.created)}</td><td>{ago(k.last_used)}</td></tr>)}</tbody></table></div></section>}
          {!!data.activity.length && <section><h2>Recent activity</h2><div className="scroll"><table className="list tight"><thead><tr><th>When</th><th>What</th><th>Name</th><th>From address</th></tr></thead>
            <tbody>{data.activity.map((a) => <tr key={a.id}><td>{when(a.at)}</td><td className="wrap">{a.action}</td><td className="wrap">{a.target}</td><td>{a.client}</td></tr>)}</tbody></table></div></section>}
        </div>
        <div className="form">
          <form className="panel" onSubmit={save}>
            <h2>Details</h2>
            {p.source !== "local" && <p className="help">The name and email come from {p.source === "entra" ? "Microsoft Entra ID" : "Active Directory"} at each sign-in.</p>}
            <div className="stack"><DetailFields value={form} onChange={setForm} managed={p.source !== "local"} /></div>
            {error && <Notice>{error}</Notice>}
            <div><Button type="submit" kind="main" busy={busy} disabled={!dirty}>Save details</Button></div>
          </form>
          <section className="panel">
            <h2>Account</h2>
            <dl className="facts">
              <div><dt>User name</dt><dd>{p.username}</dd></div>
              <div><dt>Role</dt><dd>{role.label}<span>{role.what}</span></dd></div>
              <div><dt>Signs in with</dt><dd>{p.source === "entra" ? "Microsoft" : p.source === "ldap" ? "Active Directory" : "Password"}</dd></div>
              <div><dt>Status</dt><dd>{p.disabled ? "Turned off" : p.must_change ? "Temporary password, not changed yet" : "Active"}</dd></div>
              <div><dt>Last signed in</dt><dd>{ago(p.last_login)}</dd></div>
              <div><dt>Account created</dt><dd>{ago(p.created)}</dd></div>
            </dl>
          </section>
        </div>
      </div>
      {asking && <Dialog title="Change password" onClose={() => setAsking(false)}><p className="none">This signs you out everywhere else.</p><PasswordForm label="Change password" onDone={() => setAsking(false)} /></Dialog>}
    </Page>
  );
}
