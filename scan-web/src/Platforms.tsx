import { type FormEvent, type ReactNode, useContext, useEffect, useState } from "react";
import { ago, count, day, del, get, type Kind, KINDS, LEVELS, num, type Platform, type Platforms as Data, post, put, type Scan, type Schedule, when } from "./api";
import { Sev } from "./Findings";
import { SessionCtx } from "./main";
import { Button, Confirm, Copy, Dialog, Empty, Field, go, Input, Link, Loading, Notice, Page, Segmented, Select, Status, useCan, useData, useToast } from "./ui";

type Help = { external_id: string; aws: { account: string; arn: string } | null; role: string; own: boolean; agent: string; secure: boolean; checks: Record<Kind, number> };
type Found = { accounts: { id: string; name: string }[]; unreachable: string[] };
const ABOUT: Record<Kind, string> = {
  aws: "One account, or every account of an organisation.", azure: "One subscription, or every subscription in the directory.", gcp: "One project, or every project in the organisation.",
  server: "Linux servers in your own rooms or in any cloud. You run a script on them.", web: "What an attacker sees from outside. You prove first that the site is yours.",
};
const DAYS: [string, string][] = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"].map((d, i) => [String(i), d]);
const LIMIT = { aws: "accounts", azure: "accounts", gcp: "accounts", server: "servers", web: "apps" } as const;
const running = (s: Scan | null) => !!s && (s.status === "queued" || s.status === "running");

export const Preview = ({ kind }: { kind: Kind }) => (useContext(SessionCtx)?.preview.includes(kind) ? <span className="tag new" title="Tested against simulated accounts so far. Compare the first results with the provider's console.">Preview</span> : null);

/** Loads again every few seconds while a scan runs. */
function usePlatforms() {
  const d = useData(() => get<Data>("/platforms"), []);
  const live = d.data?.platforms.some((p) => running(p.last));
  useEffect(() => { if (!live) return; const t = setInterval(d.reload, 2500); return () => clearInterval(t); }, [live, d.reload]);
  return d;
}

function State({ p }: { p: Platform }) {
  const s = p.last;
  if (p.kind === "web" && !p.proven) return <span className="status warn">Waits for proof</span>;
  if (!s) return <span className="status off">Not scanned yet</span>;
  if (running(s)) return <Status value={s.status} />;
  if (s.status === "failed") return <span className="status bad">Last scan failed</span>;
  if (p.kind === "server" && Date.now() / 1000 - s.created > 3 * 86400) return <span className="status warn">Silent since {day(s.created)}</span>;
  return s.status === "done" ? <span className={"status " + (s.notes.length ? "warn" : "good")}>{s.notes.length ? "Partly scanned" : "Scanned"} {ago(s.finished)}</span> : <Status value={s.status} />;
}

export function Platforms() {
  const { data, error } = usePlatforms();
  const can = useCan();
  if (!data) return <Page title="Platforms">{error ? <Notice>{error}</Notice> : <Loading />}</Page>;
  return (
    <Page title="Platforms" sub="Everything you look after, in one place. Scans only read.">
      {can && <section className="kinds">{(Object.keys(KINDS) as Kind[]).map((k) => {
        const most = data.limits[LIMIT[k]] as number | null, full = most !== null && data.used[LIMIT[k]] >= most;
        return <article key={k}><h3>{KINDS[k]}<Preview kind={k} /></h3><p>{ABOUT[k]}</p>{full ? <p className="hint">Your plan has no room for more.</p> : <Link to={`/platforms/new/${k}`} className="btn">{k === "server" ? "Add servers" : k === "web" ? "Add a site" : "Connect"}</Link>}</article>;
      })}</section>}
      {data.platforms.length === 0 ? <p className="none">Nothing is connected yet.</p> :
        <div className="scroll"><table className="list"><thead><tr><th>Name</th><th>Status</th><th className="num">Score</th><th className="num">Critical</th><th className="num">High</th><th>Next scan</th></tr></thead>
          <tbody>{data.platforms.map((p) => <tr key={p.id}><td className="wrap"><Link to={`/platforms/${p.id}`} className="strong">{p.name}</Link><div className="small">{KINDS[p.kind]}{p.size > 1 && `, ${p.size} ${p.kind === "azure" ? "subscriptions" : p.kind === "gcp" ? "projects" : "accounts"}`}{p.kind === "server" && `, ${p.config.system}`}{p.kind === "web" && `, ${p.config.host}`}</div></td>
            <td><State p={p} /></td><td className="num">{p.summary?.score ?? ""}</td><td className="num">{p.summary && num(p.summary.levels.critical)}</td><td className="num">{p.summary && num(p.summary.levels.high)}</td><td>{p.kind === "server" ? <span className="none">Every night</span> : p.next_run ? when(p.next_run) : <span className="none">Not planned</span>}</td></tr>)}</tbody></table></div>}
    </Page>
  );
}

// ---- connecting ---------------------------------------------------------------------
export function Connect({ kind }: { kind: Kind }) {
  const { data: help, error } = useData(() => get<Help>("/connect"), []);
  if (!(kind in KINDS)) return <Empty title="This page does not exist" action={<Link to="/platforms" className="btn">Platforms</Link>}>The address may be old.</Empty>;
  if (!help) return <Page title={KINDS[kind]}>{error ? <Notice>{error}</Notice> : <Loading />}</Page>;
  return <Page title={<>{kind === "server" ? "Add servers" : kind === "web" ? "Add a web application" : `Connect ${KINDS[kind]}`} <Preview kind={kind} /></>} sub={`${help.checks[kind]} checks, each with the steps to fix what it finds.`} actions={<Link to="/platforms" className="btn">Platforms</Link>}>
    {kind === "server" ? <Servers help={help} /> : <Form kind={kind} help={help} />}</Page>;
}

function Servers({ help }: { help: Help }) {
  return (
    <div className="guide">
      <section className="panel stack"><h2>Run this on each Linux server</h2>
        <div className="command"><code>{help.agent}</code><Copy text={help.agent} /></div>
        {!help.secure && <Notice tone="warn">This service has no HTTPS yet, so reports travel in the clear. Use this only inside your own network until it does.</Notice>}
        <p>The server appears under Platforms a moment later. From then on it reports every night by itself. The command contains a token of your organisation, so share it only with people who run your servers.</p>
      </section>
      <section className="panel fix"><h2>What the script does</h2><ol><li>It looks for missing security updates, open ports, unsafe SSH and system settings, risky accounts and wrong file rights.</li><li>It sends names, versions and settings. It never sends passwords, keys, files or logs.</li><li>It changes no settings. It adds a nightly job, and refreshes the list of available updates.</li></ol>
        <p>Put <code>--print</code> at the end to see what it would send, or <code>--once</code> to leave out the nightly job. Ubuntu, Debian, Red Hat, Amazon Linux, SUSE and their relatives work. Windows does not yet.</p></section>
    </div>
  );
}

const START: Record<string, Record<string, any>> = {
  aws: { auth: "role", account_id: "", role: "", whole: false, leave_out: "", regions: "" }, azure: { tenant: "", client_id: "", whole: true, subscription: "", leave_out: "" }, gcp: { whole: true, project: "", leave_out: "" }, web: { url: "" },
};

function Form({ kind, help, old, onSaved }: { kind: Exclude<Kind, "server">; help: Help; old?: Platform; onSaved?: () => void }) {
  const [name, setName] = useState(old?.name ?? "");
  const [c, setC] = useState<Record<string, any>>(old ? { ...START[kind], ...old.config } : START[kind]);
  const [secrets, setSecrets] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const [found, setFound] = useState<Found | null>(null);
  const change = (k: string, v: unknown) => { setC({ ...c, [k]: v }); setFound(null); };
  const body = { kind, name: name || "x", config: c, secrets };
  const text = (k: string, label: string, more: object = {}, note?: ReactNode) => <Field label={label} help={note}>{(id) => <Input id={id} value={c[k] ?? ""} onChange={(e) => change(k, e.target.value)} {...more} />}</Field>;
  const secret = (k: string, label: string, more: object = {}) => <Field label={label} help={old ? "Leave empty to keep the saved one." : "Stored encrypted, and never shown again."}>{(id) => <Input id={id} type="password" autoComplete="new-password" required={!old} value={secrets[k] ?? ""} onChange={(e) => { setSecrets({ ...secrets, [k]: e.target.value }); setFound(null); }} {...more} />}</Field>;
  const act = async (what: "test" | "save") => {
    setBusy(what); setError("");
    try {
      if (what === "test") setFound(await post<Found>("/platforms/test", body));
      else if (old) { await put(`/platforms/${old.id}`, body); onSaved?.(); }
      else {
        const { id } = await post<{ id: number }>("/platforms", body);
        if (kind !== "web") await post(`/platforms/${id}/scan`).catch(() => {});
        go(`/platforms/${id}`);
      }
    } catch (x) { setError((x as Error).message); setFound(null); }
    setBusy("");
  };
  const units = { aws: ["account", "accounts"], azure: ["subscription", "subscriptions"], gcp: ["project", "projects"], web: ["", ""] }[kind];
  const scope = <Field label="What to scan">{() => <Segmented label="What to scan" value={c.whole ? "all" : "one"} options={[["one", `One ${units[0]}`], ["all", kind === "aws" ? "The whole organisation" : `All ${units[1]}`]]} onChange={(v) => change("whole", v === "all")} />}</Field>;
  const form = (
    <form className="panel stack" onSubmit={(e: FormEvent) => { e.preventDefault(); act("save"); }}>
      <Field label="Name">{(id) => <Input id={id} required maxLength={100} placeholder={kind === "web" ? "Online shop" : "Production"} value={name} onChange={(e) => setName(e.target.value)} />}</Field>
      {kind === "aws" && <>
        <Field label="Access">{() => <Segmented label="Access" value={c.auth} options={[["role", "Role"], ["keys", "Access key"], ...(help.own ? [["server", "This server's own role"] as [string, string]] : [])]} onChange={(v) => change("auth", v)} />}</Field>
        {c.auth === "role" && text("account_id", c.whole ? "ID of the management account" : "Account ID", { required: true, inputMode: "numeric", placeholder: "123456789012" })}
        {c.auth === "keys" && <><Notice tone="info">A role is safer, because nothing secret leaves your account. If you use a key, give its user only the SecurityAudit policy.</Notice>{secret("access_key", "Access key ID", { type: "text", placeholder: "AKIA…" })}{secret("secret_key", "Secret access key")}</>}
        {scope}{c.whole && text("leave_out", "Accounts to leave out (optional)", { placeholder: "111122223333, 444455556666" })}
        {text("regions", "Only these regions (optional)", { placeholder: "ap-south-1, us-east-1" }, "Leave empty to scan every region that is turned on.")}
        {(c.auth !== "role" ? c.whole : true) && text("role", "Name of the role (optional)", { placeholder: help.role })}</>}
      {kind === "azure" && <>{text("tenant", "Directory (tenant) ID", { required: true })}{text("client_id", "Application (client) ID", { required: true })}{secret("client_secret", "Client secret value")}{scope}{c.whole ? text("leave_out", "Subscriptions to leave out (optional)") : text("subscription", "Subscription ID", { required: true })}</>}
      {kind === "gcp" && <><Field label="Key file of the service account" help={old ? "Leave empty to keep the saved one." : "Paste the whole JSON file. Stored encrypted, and never shown again."}>{(id) => <textarea id={id} className="input code" rows={5} spellCheck={false} required={!old} placeholder={'{ "type": "service_account", …'} value={secrets.key ?? ""} onChange={(e) => { setSecrets({ key: e.target.value }); setFound(null); }} />}</Field>
        {scope}{c.whole ? text("leave_out", "Projects to leave out (optional)") : text("project", "Project ID", { required: true })}</>}
      {kind === "web" && (old ? <p className="none">To scan another address, add it as its own web application.</p> : text("url", "Address", { required: true, placeholder: "https://shop.example.com" }))}
      {found && <Notice tone={found.unreachable.length ? "warn" : "good"}>It works. {count(found.accounts.length, units[0])} found: {found.accounts.slice(0, 6).map((a) => a.name).join(", ")}{found.accounts.length > 6 && " and more"}.{found.unreachable.length > 0 && <> The role is missing in {found.unreachable.slice(0, 8).join(", ")}. Those accounts are left out until it exists.</>}</Notice>}
      {error && <Notice>{error}</Notice>}
      <div className="actions"><Button type="submit" kind="main" busy={busy === "save"} disabled={!!busy}>{old ? "Save" : kind === "web" ? "Add and prove ownership" : "Connect and scan"}</Button>{kind !== "web" && !old && <Button busy={busy === "test"} disabled={!!busy} onClick={() => act("test")}>Test</Button>}</div>
    </form>
  );
  return old ? form : <div className="guide">{form}<Steps kind={kind} c={c} help={help} /></div>;
}

const Secret = ({ text }: { text: string }) => <div className="secret"><code>{text}</code><Copy text={text} /></div>;

function Steps({ kind, c, help }: { kind: Kind; c: Record<string, any>; help: Help }) {
  if (kind === "web") return <section className="panel fix"><h2>What happens next</h2><ol><li>You prove that the site is yours, with a DNS record or a small file. Nothing is scanned before that.</li><li>The scan opens up to 25 pages and makes at most 220 requests, one after another.</li><li>It tries harmless test values in search fields and links. It does not send forms that change something, does not sign in, and does not guess passwords.</li></ol><p>Tell your hosting company first if your contract asks for it.</p></section>;
  if (kind === "azure") return <section className="panel fix"><h2>What to set up in Azure</h2><ol>
    <li>In the Entra admin center, open App registrations and create a new registration. Copy its two IDs.</li><li>Under Certificates and secrets, create a client secret and copy its value.</li>
    <li>Under API permissions, add the Microsoft Graph application permissions <code>Directory.Read.All</code> and <code>Policy.Read.All</code>, and grant admin consent.</li>
    <li>Open the subscription, or the root management group for all of them, then Access control (IAM). Give the registration the <b>Reader</b> role.</li></ol><p>None of these can change anything in Azure.</p></section>;
  if (kind === "gcp") return <section className="panel fix"><h2>What to set up in Google Cloud</h2><ol>
    <li>Create a service account, for example <code>security-scan</code>.</li><li>Give it the roles <b>Viewer</b> and <b>Security Reviewer</b>, on one project or on the whole organisation.</li><li>Create a JSON key for it.</li>
    <li>In the project of the service account, turn on the APIs that are to be asked:<Secret text="gcloud services enable cloudresourcemanager.googleapis.com compute.googleapis.com iam.googleapis.com storage.googleapis.com bigquery.googleapis.com container.googleapis.com sqladmin.googleapis.com logging.googleapis.com" /></li></ol><p>None of these roles can change anything.</p></section>;
  if (c.auth === "server") return <section className="panel fix"><h2>What to set up in AWS</h2><ol><li>Attach a role with the AWS policy <code>SecurityAudit</code> to the server that this service runs on.</li>{c.whole && <li>Create the role from the <a href="/internal/aws-role.yaml">template</a> in every other account, and allow this server's role <code>sts:AssumeRole</code> on it.</li>}</ol>{help.aws ? <p>The server works as <code>{help.aws.arn}</code>.</p> : <Notice tone="warn">This server has no AWS role yet.</Notice>}</section>;
  return <section className="panel fix"><h2>What to set up in AWS</h2>
    {c.auth === "role" && !help.aws && <Notice tone="warn">{help.own ? "This server has no AWS role yet, so it cannot use roles in other accounts. Attach one to the server, or use an access key." : "Roles are not available at the moment. Use an access key, or write to us."}</Notice>}
    <ol>{c.auth === "role" ? <><li>Download the <a href="/internal/aws-role.yaml">CloudFormation template</a>. It creates a role that can only read settings.</li>
      <li>In {c.whole ? "the management account" : "the account"}, open CloudFormation, choose Create stack, upload the template, and create it.</li>
      {c.whole && <li>For all other accounts, open StackSets in the management account. Create a stack set from the same template with service-managed permissions, for the whole organisation, in one region only. Turn on automatic deployment, so that new accounts are covered too.</li>}
      <li>Come back and enter the account ID.</li></> : <><li>Create a user in IAM without console access, and attach the AWS policy <code>SecurityAudit</code>.</li><li>Create an access key for it.</li>{c.whole && <li>Create the role from the <a href="/internal/aws-role.yaml">template</a> in every other account, with this user as the trusted principal, and allow the user <code>sts:AssumeRole</code> on it.</li>}</>}</ol>
    <h3>For your records</h3><dl className="facts"><div><dt>External ID of your organisation</dt><dd><Secret text={help.external_id} /></dd></div>{help.aws && <div><dt>The role may be used by</dt><dd><Secret text={help.aws.arn} /></dd></div>}</dl></section>;
}

// ---- one platform --------------------------------------------------------------------------
export function PlatformPage({ id }: { id: number }) {
  const { data, error, reload } = usePlatforms();
  const [ask, setAsk] = useState<"" | "edit" | "plan" | "delete">("");
  const can = useCan(), toast = useToast();
  if (!data) return <Page title="Platform">{error ? <Notice>{error}</Notice> : <Loading />}</Page>;
  const p = data.platforms.find((x) => x.id === id);
  if (!p) return <Empty title="This platform does not exist" action={<Link to="/platforms" className="btn">Platforms</Link>}>It may have been removed.</Empty>;
  const act = async (path: string, done: string) => { try { await post(path); if (done) toast(done); reload(); } catch (e) { toast((e as Error).message, true); } };
  const s = p.last, busy = running(s);
  return (
    <Page title={p.name} sub={<span className="row"><State p={p} />{KINDS[p.kind]}</span>} actions={can && <>
      {p.kind !== "server" && (busy ? <Button icon="stop" onClick={() => act(`/scans/${s!.id}/cancel`, "The scan is stopping")}>Stop</Button> : <Button kind="main" icon="play" disabled={p.kind === "web" && !p.proven} onClick={() => act(`/platforms/${id}/scan`, "")}>Scan now</Button>)}
      {p.kind !== "server" && <><Button onClick={() => setAsk("plan")}>Schedule</Button><Button onClick={() => setAsk("edit")}>Edit</Button></>}<Button kind="quiet" onClick={() => setAsk("delete")}>Remove</Button></>}>
      {p.kind === "web" && !p.proven && p.proof && <section className="panel stack"><h2>Prove that {p.config.host} is yours</h2><p>Do one of the two, then press the button. Leave it in place, because it is looked for again before every scan.</p>
        <div className="guide"><div className="stack"><h3>Add a DNS record</h3><dl className="facts"><div><dt>Type</dt><dd>TXT</dd></div><div><dt>Name</dt><dd><Secret text={p.proof.record} /></dd></div><div><dt>Value</dt><dd><Secret text={p.proof.value} /></dd></div></dl></div>
          <div className="stack"><h3>Or put a file on the site</h3><dl className="facts"><div><dt>Address</dt><dd><Secret text={p.proof.file} /></dd></div><div><dt>Content</dt><dd><Secret text={p.proof.content} /></dd></div></dl></div></div>
        <div><Button kind="main" onClick={() => act(`/platforms/${id}/prove`, "The site is proven. You can scan it now")}>Check now</Button></div></section>}
      {busy && <section className="panel running"><h2>{s!.status === "queued" ? "The scan starts in a moment" : s!.total > 1 ? `Scanning ${Math.min(s!.done + 1, s!.total)} of ${s!.total}` : "Scanning"}</h2><p className="none">You can leave this page. The scan goes on.</p>{s!.total > 1 && <div className="bar" role="progressbar" aria-valuemin={0} aria-valuemax={s!.total} aria-valuenow={s!.done}><i style={{ width: `${(100 * s!.done) / s!.total}%` }} /></div>}</section>}
      {s?.status === "failed" && <Notice>{s.error}</Notice>}
      {!!s?.notes.length && s.status !== "failed" && <Notice tone="warn">Not everything could be scanned.{s.notes.map((n) => <div key={n.account}>{n.name}: {n.text}</div>)}</Notice>}
      {p.summary && <section className="panel head"><div className="score"><span>Security score</span><b>{p.summary.score ?? "–"}<small> of 100</small></b><span>{p.summary.passed} of {p.summary.passed + p.summary.failed} checks are fine</span></div>
        <div className="levels">{LEVELS.map((l) => <Link key={l} to={`/findings?target=${id}&level=${l}`}><Sev level={l} /><b>{num(p.summary!.levels[l])}</b></Link>)}</div></section>}
      {p.summary && <div className="actions"><Link to={`/findings?target=${id}`} className="btn">Findings</Link><Link to={`/?target=${id}`} className="btn">Overview of this platform</Link></div>}
      <section className="panel"><h2>Details</h2><dl className="facts across">
        {p.kind === "aws" && <div><dt>Access</dt><dd>{p.config.auth === "role" ? `Role ${p.config.role} in ${p.config.account_id}` : p.config.auth === "keys" ? "Access key" : "The role of this server"}<span>{p.config.whole ? "The whole organisation" : "One account"}{p.config.regions ? `, only ${p.config.regions}` : ", all regions"}{p.config.leave_out && `, without ${p.config.leave_out}`}</span></dd></div>}
        {p.kind === "azure" && <div><dt>Directory</dt><dd>{p.config.tenant}<span>{p.config.whole ? "All subscriptions" : p.config.subscription}</span></dd></div>}
        {p.kind === "gcp" && <div><dt>Service account</dt><dd>{p.config.email}<span>{p.config.whole ? "All projects" : p.config.project}</span></dd></div>}
        {p.kind === "server" && <div><dt>System</dt><dd>{p.config.system}<span>Kernel {p.config.kernel}. Reports every night, unless the script was started with --once.</span></dd></div>}
        {p.kind === "web" && <div><dt>Address</dt><dd>{p.config.url}{p.proven && <span>Ownership proven on {day(p.proven)}</span>}</dd></div>}
        {p.kind !== "server" && <div><dt>Schedule</dt><dd>{p.schedule.every ? `Every ${p.schedule.every === "week" ? DAYS[p.schedule.day ?? 0][1] : "day"} at ${p.schedule.hour}:00` : "Only when you start it"}{p.next_run && <span>Next on {when(p.next_run)}</span>}</dd></div>}
        <div><dt>Added</dt><dd>{day(p.created)}<span>{p.created_by}</span></dd></div></dl></section>
      {ask === "plan" && <Plan p={p} daily={!!data.limits.daily} onClose={() => setAsk("")} onDone={() => { setAsk(""); toast("Schedule saved"); reload(); }} />}
      {ask === "edit" && p.kind !== "server" && <Edit p={p} onClose={() => setAsk("")} onDone={() => { setAsk(""); toast("Saved"); reload(); }} />}
      {ask === "delete" && <Confirm title={`Remove ${p.name}?`} action="Remove" onClose={() => setAsk("")} onYes={async () => { await del(`/platforms/${id}`); toast("Removed"); go("/platforms"); }}><p>Its findings and the history of its scans are deleted. {p.kind === "server" ? "Run the script with --remove on the server too, or it comes back tonight." : p.kind === "web" ? "" : "Afterwards you can delete the role or key that you created for this."}</p></Confirm>}
    </Page>
  );
}

function Edit({ p, onClose, onDone }: { p: Platform; onClose: () => void; onDone: () => void }) {
  const { data } = useData(() => get<Help>("/connect"), []);
  return <Dialog title={`Edit ${p.name}`} onClose={onClose}>{data ? <div className="flat"><Form kind={p.kind as "aws"} help={data} old={p} onSaved={onDone} /></div> : <Loading />}</Dialog>;
}

function Plan({ p, daily, onClose, onDone }: { p: Platform; daily: boolean; onClose: () => void; onDone: () => void }) {
  const [v, setV] = useState<Schedule>({ every: p.schedule.every || "week", hour: p.schedule.hour ?? 3, day: p.schedule.day ?? 0 });
  const [error, setError] = useState("");
  const save = async () => { try { await put(`/platforms/${p.id}/schedule`, { ...v, zone: Intl.DateTimeFormat().resolvedOptions().timeZone }); onDone(); } catch (x) { setError((x as Error).message); } };
  return (
    <Dialog title="Scan by itself" onClose={onClose} foot={<><Button onClick={onClose}>Cancel</Button><Button kind="main" onClick={save}>Save</Button></>}>
      <Segmented label="How often" value={v.every ?? ""} options={[["", "Never"], ["week", "Every week"], ["day", "Every day"]]} onChange={(every) => setV({ ...v, every })} />
      {v.every === "day" && !daily && <Notice tone="info">Your plan includes weekly scans. Daily scans come with a larger plan.</Notice>}
      {v.every && <div className="grid">{v.every === "week" && <Field label="Day">{(id) => <Select id={id} value={v.day} options={DAYS} onChange={(e) => setV({ ...v, day: +e.target.value })} />}</Field>}
        <Field label="Time">{(id) => <Select id={id} value={v.hour} options={Array.from({ length: 24 }, (_, h): [string, string] => [String(h), `${h}:00`])} onChange={(e) => setV({ ...v, hour: +e.target.value })} />}</Field></div>}
      {error && <Notice>{error}</Notice>}
    </Dialog>
  );
}

// ---- every scan ------------------------------------------------------------------------------
export function Scans() {
  const { data, error } = useData(() => get<(Scan & { platform: string; kind: Kind })[]>("/scans"), []);
  return <Page title="Scans" sub="The last 100 scans.">{!data ? error ? <Notice>{error}</Notice> : <Loading /> : data.length === 0 ? <p className="none">No scan has run yet.</p> :
    <div className="scroll"><table className="list tight"><thead><tr><th>Started</th><th>Platform</th><th>Status</th><th className="num">Score</th><th className="num">Critical</th><th className="num">High</th><th>Started by</th></tr></thead>
      <tbody>{data.map((s) => <tr key={s.id}><td>{when(s.created)}</td><td className="wrap"><Link to={`/platforms/${s.target_id}`} className="strong">{s.platform}</Link></td><td className="wrap"><Status value={s.status} />{s.error && <div className="err">{s.error}</div>}{s.notes.length > 0 && <div className="hint">{count(s.notes.length, "account")} could not be read</div>}</td>
        <td className="num">{s.summary?.score}</td><td className="num">{s.summary && num(s.summary.levels.critical)}</td><td className="num">{s.summary && num(s.summary.levels.high)}</td><td>{s.actor}</td></tr>)}</tbody></table></div>}</Page>;
}
