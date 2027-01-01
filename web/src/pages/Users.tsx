import { type FormEvent, useState } from "react";
import { ago, del, get, post, put } from "../api";
import { type Details, DetailFields, NO_DETAILS } from "./Account";
import { Button, Confirm, Copy, Dialog, Field, Input, Link, Loading, Notice, Page, type Role, Segmented, Select, useData, useOrg, useToast } from "../ui";

export const ROLES: { id: Role; label: string; what: string }[] = [
  { id: "reader", label: "Reader", what: "Sees databases, tables, migrations, endpoints and their history. Cannot see rows of data, run or change anything." },
  { id: "maintainer", label: "Maintainer", what: "Also connects databases, runs migrations, and creates endpoints and API keys." },
  { id: "admin", label: "Admin", what: "Also manages users, roles, single sign-on and email notifications, and sees the audit log." },
];
const OPTIONS = ROLES.map((r): [string, string] => [r.id, r.label]);

type User = { id: number; username: string; full_name: string; email: string; phone: string; role: Role; source: "local" | "entra" | "ldap"; disabled: number; must_change: number; created: number; last_login: number | null };
type Sso = { enabled: boolean; tenant: string; client_id: string; public_url: string; reader: string; maintainer: string; admin: string; fallback: string; has_secret: boolean; client_secret?: string };

export function Users({ me }: { me: string }) {
  const [tab, setTab] = useState<"people" | "sso" | "ad">("people");
  const [adding, setAdding] = useState(false);
  return (
    <Page title="Users and sign-in" sub="Who can use this console, and what they can do." actions={tab === "people" && <Button kind="main" icon="plus" onClick={() => setAdding(true)}>Add a user</Button>}>
      <Segmented label="Section" value={tab} onChange={setTab} options={[["people", "Users"], ["sso", "Microsoft Entra ID"], ["ad", "Active Directory"]]} />
      {tab === "people" ? <People me={me} adding={adding} setAdding={setAdding} /> : tab === "sso" ? <SignOn /> : <Ad />}
    </Page>
  );
}

function People({ me, adding, setAdding }: { me: string; adding: boolean; setAdding: (v: boolean) => void }) {
  const { data, error, reload } = useData(() => get<User[]>("/users"), []);
  const [ask, setAsk] = useState<{ what: "reset" | "drop"; user: User } | null>(null);
  const [fresh, setFresh] = useState<{ name: string; password: string } | null>(null);
  const org = useOrg();
  const toast = useToast();
  const edit = async (u: User, patch: { role?: string; disabled?: boolean }, done: string) => {
    try {
      await put(`/users/${u.id}`, patch);
      toast(done);
    } catch (e) {
      toast((e as Error).message, true);
    }
    reload();
  };
  return <>
    {error && <Notice>{error}</Notice>}
    {!data && !error && <Loading />}
    {data && <div className="scroll"><table className="list users">
      <thead><tr><th>Name</th><th>Contact</th><th>Role</th><th>Signs in with</th><th>Last signed in</th><th>Status</th><th><span className="sr">Actions</span></th></tr></thead>
      <tbody>{data.map((u) => { const self = u.source === "local" && u.username === me; return (
        <tr key={u.id}><td><Link to={self ? "/account" : `/users/${u.id}`} className="strong">{u.full_name || u.username}</Link>{self && <span className="tag">You</span>}{u.full_name && <div className="small">{u.username}</div>}</td>
          <td>{u.email && u.email !== u.username ? <a href={`mailto:${u.email}`}>{u.email}</a> : u.email ? "Same as user name" : ""}{u.phone && <div className="small">{u.phone}</div>}{!u.email && !u.phone && <span className="none">Not given</span>}</td>
          <td>{u.source === "local" ? <Select aria-label={`Role of ${u.username}`} value={u.role} options={OPTIONS} disabled={self} onChange={(e) => edit(u, { role: e.target.value }, `${u.username} is now ${e.target.value === "admin" ? "an" : "a"} ${e.target.value}`)} /> : <>{ROLES.find((r) => r.id === u.role)?.label} <span className="small">set in {u.source === "entra" ? "Entra ID" : "Active Directory"}</span></>}</td>
          <td>{u.source === "local" ? "Password" : u.source === "entra" ? "Microsoft" : "Active Directory"}</td><td>{ago(u.last_login)}</td>
          <td>{u.disabled ? <span className="status off">Turned off</span> : u.must_change ? <span className="status warn">{org && !u.last_login ? "Invited" : "Temporary password"}</span> : <span className="status good">Active</span>}</td>
          <td className="rowactions">{!self && <>
            {u.source === "local" && <Button kind="quiet" onClick={() => setAsk({ what: "reset", user: u })}>Reset password</Button>}
            <Button kind="quiet" onClick={() => edit(u, { disabled: !u.disabled }, u.disabled ? `${u.username} can sign in again` : `${u.username} can no longer sign in`)}>{u.disabled ? "Turn on" : "Turn off"}</Button>
            <Button kind="quiet" onClick={() => setAsk({ what: "drop", user: u })}>Delete</Button></>}</td></tr>); })}</tbody>
    </table></div>}
    <dl className="roles">{ROLES.map((r) => <div key={r.id}><dt>{r.label}</dt><dd>{r.what}</dd></div>)}</dl>
    {adding && <AddUser onClose={() => setAdding(false)} onDone={(name, r) => { setAdding(false); if (r.password) setFresh({ name, password: r.password }); else toast(`Invitation sent to ${r.invited}`); reload(); }} />}
    {fresh && <Dialog title={`Temporary password for ${fresh.name}`} onClose={() => setFresh(null)} foot={<Button kind="main" onClick={() => setFresh(null)}>I have copied it</Button>}>
      <p>Pass it on in a safe way. It is shown only now, and {fresh.name} has to choose a new one at the first sign-in.</p>
      <div className="secret"><code>{fresh.password}</code><Copy text={fresh.password} /></div></Dialog>}
    {ask?.what === "reset" && <Confirm title={`Reset the password of ${ask.user.username}?`} action="Reset password" onClose={() => setAsk(null)} onYes={async () => { const r = await post<{ password: string }>(`/users/${ask.user.id}/reset`); setFresh({ name: ask.user.username, password: r.password }); reload(); }}>
      <p>The current password stops working, and {ask.user.username} is signed out everywhere.</p></Confirm>}
    {ask?.what === "drop" && <Confirm title={`Delete ${ask.user.username}?`} action="Delete user" onClose={() => setAsk(null)} onYes={async () => { await del(`/users/${ask.user.id}`); toast("User deleted"); reload(); }}>
      <p>Migrations, endpoints and API keys they created stay.{ask.user.source !== "local" && ` While they have a role in ${ask.user.source === "entra" ? "Entra ID" : "Active Directory"}, they can sign in again and get a new account. To keep them out, turn the account off instead.`}</p></Confirm>}
  </>;
}

function AddUser({ onClose, onDone }: { onClose: () => void; onDone: (name: string, r: { password?: string; invited?: string }) => void }) {
  const [username, setUsername] = useState("");
  const [role, setRole] = useState<Role>("reader");
  const mails = useOrg()?.email;
  const [about, setAbout] = useState<Details>(NO_DETAILS);
  const [error, setError] = useState("");
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    try {
      onDone(username.trim(), await post("/users", { username, role, ...about }));
    } catch (x) {
      setError((x as Error).message);
    }
  };
  return (
    <Dialog title="Add a user" onClose={onClose} foot={<><Button onClick={onClose}>Cancel</Button><Button kind="main" type="submit" form="user">Add user</Button></>}>
      <form id="user" className="stack" onSubmit={submit}>
        <Field label={mails ? "Email address or user name" : "User name"} help={mails ? "With an email address, the person gets an invitation to choose a password. Otherwise a temporary password is created for you to pass on." : "A temporary password is created for you to pass on."}>{(id) => <Input id={id} autoFocus required maxLength={120} value={username} onChange={(e) => setUsername(e.target.value)} />}</Field>
        <div className="grid"><DetailFields value={about} onChange={setAbout} /></div>
        <p className="help">These details are optional. Each person can also fill them in on their own profile.</p>
        <fieldset className="choices"><legend>Role</legend>{ROLES.map((r) => <label key={r.id}><input type="radio" name="role" checked={role === r.id} onChange={() => setRole(r.id)} /><span><strong>{r.label}</strong>{r.what}</span></label>)}</fieldset>
        {error && <Notice>{error}</Notice>}
      </form>
    </Dialog>
  );
}

function SignOn() {
  const { data, error } = useData(() => get<Sso>("/sso/settings"), []);
  if (error) return <Notice>{error}</Notice>;
  return data ? <SsoForm saved={data} /> : <Loading />;
}

function SsoForm({ saved }: { saved: Sso }) {
  const [c, setC] = useState<Sso>({ ...saved, client_secret: "", public_url: saved.public_url || (location.protocol === "https:" ? location.origin : "") });
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const toast = useToast();
  const set = (patch: Partial<Sso>) => setC((x) => ({ ...x, ...patch }));
  const text = (name: keyof Sso, label: string, help?: string, placeholder?: string) => (
    <Field label={label} help={help}>{(id) => <Input id={id} value={String(c[name] ?? "")} placeholder={placeholder} onChange={(e) => set({ [name]: e.target.value })} />}</Field>
  );
  const org = useOrg();
  const back = (c.public_url.trim().replace(/\/+$/, "") || "https://YOUR-ADDRESS") + "/internal/sso/callback";
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      const r = await put<Sso>("/sso/settings", c);
      setC({ ...r, client_secret: "" });
      toast(r.enabled ? "Single sign-on is on" : "Settings saved. Single sign-on is off");
    } catch (x) {
      setError((x as Error).message);
    }
    setBusy(false);
  };
  return (
    <form className="split" onSubmit={submit}>
      <div className="form">
        <section className="panel">
          <h2>Microsoft Entra ID (Azure AD)</h2>
          <label className="check"><input type="checkbox" checked={c.enabled} onChange={(e) => set({ enabled: e.target.checked })} />Let people sign in with their Microsoft work account</label>
          {!org && location.protocol !== "https:" && location.hostname !== "localhost" && <Notice tone="warn">You opened this app over plain HTTP. Microsoft only signs people in to HTTPS addresses, so turn on HTTPS first. <Link to="/guide/https">See the steps</Link></Notice>}
          <div className="grid">
            {text("tenant", "Directory (tenant) ID", undefined, "00000000-0000-0000-0000-000000000000")}
            {text("client_id", "Application (client) ID", undefined, "00000000-0000-0000-0000-000000000000")}
            <Field label="Client secret value">{(id) => <Input id={id} type="password" autoComplete="new-password" placeholder={c.has_secret ? "Saved. Leave empty to keep it." : ""} value={c.client_secret ?? ""} onChange={(e) => set({ client_secret: e.target.value })} />}</Field>
            {!org && text("public_url", "Address of this app", undefined, "https://data.example.com")}
          </div>
        </section>
        <section className="panel">
          <h2>Who gets which role</h2>
          <p className="help">Enter an app role value or the object ID of a security group. Separate several with commas. Someone with more than one gets the highest.</p>
          <div className="grid">
            {text("admin", "Admin")}{text("maintainer", "Maintainer")}{text("reader", "Reader")}
            <Field label="Everyone else in your directory">{(id) => <Select id={id} value={c.fallback} options={[["", "Cannot sign in"], ["reader", "Reader"]]} onChange={(e) => set({ fallback: e.target.value })} />}</Field>
          </div>
        </section>
        {error && <Notice>{error}</Notice>}
        <div><Button type="submit" kind="main" busy={busy}>Save settings</Button></div>
      </div>
      <aside className="panel steps">
        <h2>Set it up in Entra ID</h2>
        <ol>
          <li>In the Microsoft Entra admin center, open App registrations and create one for accounts in this directory only.</li>
          <li>Add a redirect URI of type Web: <span className="secret"><code>{back}</code><Copy text={back} /></span></li>
          <li>Copy the tenant ID and the client ID from its Overview page.</li>
          <li>Under Certificates &amp; secrets, create a client secret and copy its value.</li>
          <li>Under App roles, create three roles for users and groups with the values Admin, Maintainer and Reader.</li>
          <li>Under Enterprise apps, open the app and assign people or groups to a role under Users and groups.</li>
        </ol>
        <p className="help">Signing in with a password keeps working, so you can still get in if Microsoft or these settings fail.</p>
      </aside>
    </form>
  );
}

type AdSettings = { enabled: boolean; servers: string; port: number | string | null; security: string; check: string; ca: string; base: string; bind_user: string; bind_password?: string; reader: string; maintainer: string; admin: string; fallback: string; has_password: boolean };
type AdTest = { server: string; base: string; missing: string[]; person?: { found: boolean; name?: string; role?: Role | null; disabled?: boolean } };

function Ad() {
  const { data, error } = useData(() => get<AdSettings>("/directory"), []);
  if (error) return <Notice>{error}</Notice>;
  return data ? <AdForm saved={data} /> : <Loading />;
}

function AdForm({ saved }: { saved: AdSettings }) {
  const [c, setC] = useState<AdSettings>({ ...saved, bind_password: "" });
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const [person, setPerson] = useState("");
  const [result, setResult] = useState<AdTest | null>(null);
  const toast = useToast();
  const set = (patch: Partial<AdSettings>) => { setC((x) => ({ ...x, ...patch })); setResult(null); };
  const text = (name: keyof AdSettings, label: string, help?: string, placeholder?: string) => (
    <Field label={label} help={help}>{(id) => <Input id={id} value={String(c[name] ?? "")} placeholder={placeholder} onChange={(e) => set({ [name]: e.target.value })} />}</Field>
  );
  const groups = (name: "admin" | "maintainer" | "reader", label: string) => (
    <Field label={label}>{(id) => <textarea id={id} className="input" rows={2} value={c[name]} onChange={(e) => set({ [name]: e.target.value })} />}</Field>
  );
  const run = async (what: "save" | "test") => {
    setBusy(what);
    setError("");
    setResult(null);
    try {
      if (what === "test") setResult(await post<AdTest>("/directory/test", { ...c, person }));
      else {
        const r = await put<AdSettings>("/directory", c);
        setC({ ...r, bind_password: "" });
        toast(r.enabled ? "Active Directory sign-in is on" : "Settings saved. Active Directory sign-in is off");
      }
    } catch (x) {
      setError((x as Error).message);
    }
    setBusy("");
  };
  const p = result?.person;
  return (
    <form className="split" onSubmit={(e) => { e.preventDefault(); run("save"); }}>
      <div className="form">
        <section className="panel">
          <h2>Active Directory server</h2>
          <label className="check"><input type="checkbox" checked={c.enabled} onChange={(e) => set({ enabled: e.target.checked })} />Let people sign in with their Windows user name and password</label>
          <div className="grid">
            {text("servers", "Domain controller", "Separate several with commas. The next one is used when one does not answer.", "dc1.corp.example.com")}
            {text("port", "Port", undefined, c.security === "ldaps" ? "636" : "389")}
            <Field label="Encryption">{(id) => <Select id={id} value={c.security} options={[["ldaps", "LDAPS"], ["starttls", "StartTLS"]]} onChange={(e) => set({ security: e.target.value })} />}</Field>
            <Field label="Certificate of the server">{(id) => <Select id={id} value={c.check} options={[["system", "Check with this server's list"], ["ca", "Check with a certificate I paste"], ["none", "Do not check"]]} onChange={(e) => set({ check: e.target.value })} />}</Field>
          </div>
          {c.check === "ca" && <Field label="Certificate of your own authority">{(id) => <textarea id={id} className="input code" rows={5} spellCheck={false} placeholder="-----BEGIN CERTIFICATE-----" value={c.ca} onChange={(e) => set({ ca: e.target.value })} />}</Field>}
          {c.check === "none" && <Notice tone="warn">Without this check, someone on your network could pretend to be the server and collect passwords. Use it only to try things out.</Notice>}
          <div className="grid">
            {text("bind_user", "Account that reads the directory", "An ordinary account without extra rights is enough.", "dbfabric@corp.example.com")}
            <Field label="Its password">{(id) => <Input id={id} type="password" autoComplete="new-password" placeholder={c.has_password ? "Saved. Leave empty to keep it." : ""} value={c.bind_password ?? ""} onChange={(e) => set({ bind_password: e.target.value })} />}</Field>
            {text("base", "Search base", "Leave empty to search the whole domain.", "DC=corp,DC=example,DC=com")}
          </div>
        </section>
        <section className="panel">
          <h2>Who gets which role</h2>
          <p className="help">Enter the names of groups, separated by commas. Someone in more than one gets the highest role. Groups inside groups count too.</p>
          <div className="grid">
            {groups("admin", "Admin")}{groups("maintainer", "Maintainer")}{groups("reader", "Reader")}
            <Field label="Everyone else in your directory">{(id) => <Select id={id} value={c.fallback} options={[["", "Cannot sign in"], ["reader", "Reader"]]} onChange={(e) => set({ fallback: e.target.value })} />}</Field>
          </div>
        </section>
        {error && <Notice>{error}</Notice>}
        <div><Button type="submit" kind="main" busy={busy === "save"}>Save settings</Button></div>
      </div>
      <aside className="panel steps">
        <h2>Test the settings</h2>
        <p className="help">Uses what is on this page, saved or not. Enter someone's user name to see which role they would get.</p>
        <Field label="User name (optional)">{(id) => <Input id={id} value={person} onChange={(e) => setPerson(e.target.value)} />}</Field>
        <div><Button busy={busy === "test"} onClick={() => run("test")}>Test</Button></div>
        {result && <div className="stack">
          <span className="status good">Connected to {result.server}</span>
          {result.missing.length > 0 && <span className="status bad">No group called {result.missing.join(", ")}</span>}
          {p && !p.found && <span className="status bad">Nobody has this user name</span>}
          {p?.found && <span className={"status " + (p.role && !p.disabled ? "good" : "bad")}>{p.name} {p.disabled ? "is disabled in Active Directory" : p.role ? `gets the role ${ROLES.find((r) => r.id === p.role)?.label}` : "has no role and cannot sign in"}</span>}
        </div>}
        <p className="help">People sign in on the usual page with a name such as asha, CORP\asha or asha@corp.example.com. Accounts with a password in this app keep working, so you can still get in when the directory does not answer.</p>
      </aside>
    </form>
  );
}
