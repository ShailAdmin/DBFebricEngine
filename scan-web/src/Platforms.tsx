import { type FormEvent, type ReactNode, useContext, useEffect, useState } from "react";
import { ago, count, day, del, get, type Kind, KINDS, type Level, LEVELS, num, type Platform, type Platforms as Data, post, put, type Scan, type Schedule, type Summary, when } from "./api";
import { Sev } from "./Findings";
import { SessionCtx } from "./main";
import { type Amounts, FixButton, sums, Switch } from "./Savings";
import { Button, Confirm, Copy, Dialog, Empty, Field, go, Input, Link, Loading, Notice, Page, Segmented, Select, Status, useCan, useData, useParam, useToast } from "./ui";

type Help = { external_id: string; aws: { account: string; arn: string; on_aws: boolean } | null; role: string; own: boolean; agent: string; secure: boolean; checks: Record<Kind, number> };
type Account = { id: string; name: string };
type Found = { accounts: Account[]; unreachable: (Account & { why: string })[]; left_out?: Account[]; manages?: boolean; organisations?: string[] };
const ABOUT: Record<Kind, string> = {
  aws: "One account, or every account of an organisation.", azure: "One subscription, or every subscription in the directory.", gcp: "One project, or every project in the organisation.",
  server: "Linux servers in your own rooms or in any cloud. You run a script on them.", web: "What an attacker sees from outside. You prove first that the site is yours.",
};
const DAYS: [string, string][] = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"].map((d, i) => [String(i), d]);
const LIMIT = { aws: "accounts", azure: "accounts", gcp: "accounts", server: "servers", web: "apps" } as const;
const running = (s: Scan | null) => !!s && (s.status === "queued" || s.status === "running");

export { running };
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
  if (s.status === "done" && s.summary && s.summary.score === null) return <span className="status bad">Nothing was scanned</span>;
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
  const { data: help, error, reload } = useData(() => get<Help>("/connect"), []);
  if (!(kind in KINDS)) return <Empty title="This page does not exist" action={<Link to="/platforms" className="btn">Platforms</Link>}>The address may be old.</Empty>;
  if (!help) return <Page title={KINDS[kind]}>{error ? <Notice>{error}</Notice> : <Loading />}</Page>;
  return <Page title={<>{kind === "server" ? "Add servers" : kind === "web" ? "Add a web application" : `Connect ${KINDS[kind]}`} <Preview kind={kind} /></>} sub={`${help.checks[kind]} checks, each with the steps to fix what it finds.`} actions={<Link to="/platforms" className="btn">Platforms</Link>}>
    {kind === "server" ? <Servers help={help} /> : <Form kind={kind} help={help} again={reload} />}</Page>;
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

function Form({ kind, help, again, old, onSaved }: { kind: Exclude<Kind, "server">; help: Help; again?: () => void; old?: Platform; onSaved?: () => void }) {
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
      if (what === "test") setFound(await post<Found>("/platforms/test", { ...body, id: old?.id, config: { ...c, leave_out: "" } }));  // all of them, to choose from
      else if (old) { await put(`/platforms/${old.id}`, body); onSaved?.(); }
      else {
        const { id } = await post<{ id: number }>("/platforms", body);
        if (kind !== "web") await post(`/platforms/${id}/scan`).catch(() => {});
        go(`/platforms/${id}`);
      }
    } catch (x) { setError((x as Error).message); setFound(null); }
    setBusy("");
  };
  useEffect(() => { if (old && c.whole) act("test"); }, []);  // editing starts with the list to tick
  const out = String(c.leave_out ?? "").split(/[\s,;]+/).filter(Boolean);
  const flip = (id: string) => setC({ ...c, leave_out: (out.includes(id) ? out.filter((x) => x !== id) : [...out, id]).join(", ") });
  const every = found?.accounts ?? [], chosen = every.filter((a) => !out.includes(a.id)), shut = (found?.unreachable ?? []).filter((a) => !out.includes(a.id));
  const units = { aws: ["account", "accounts"], azure: ["subscription", "subscriptions"], gcp: ["project", "projects"], web: ["", ""] }[kind];
  const scope = <Field label="What to scan">{() => <Segmented label="What to scan" value={c.whole ? "all" : "one"} options={[["one", `One ${units[0]}`], ["all", kind === "azure" ? "All subscriptions" : "The whole organisation"]]} onChange={(v) => change("whole", v === "all")} />}</Field>;
  const choose = <fieldset className="choose"><legend>{units[1][0]?.toUpperCase() + units[1].slice(1)} to scan</legend>
    {found && every.length > 0 ? <>
      <div className="checks">{every.length > 1 && <label className="check"><input type="checkbox" checked={chosen.length === every.length} onChange={(e) => setC({ ...c, leave_out: e.target.checked ? "" : every.map((a) => a.id).join(", ") })} /><b>All {every.length}</b></label>}
        {every.map((a) => <label key={a.id} className="check"><input type="checkbox" checked={!out.includes(a.id)} onChange={() => flip(a.id)} /><span>{a.name}{a.name !== a.id && <small>{a.id}</small>}</span></label>)}</div>
      {chosen.length ? <p className="help">{units[1][0].toUpperCase() + units[1].slice(1)} that join later are scanned too. Each one counts towards your plan.</p> : <p className="err">Tick at least one {units[0]}.</p>}</>
      : <p className="help">{out.length ? `All ${units[1]} except ${out.join(", ")}.` : `All ${units[1]}.`} {busy === "test" ? "Loading the list." : "Press Test to see them and choose."}</p>}</fieldset>;
  const form = (
    <form className="panel stack" onSubmit={(e: FormEvent) => { e.preventDefault(); act("save"); }}>
      <Field label="Name">{(id) => <Input id={id} required maxLength={100} placeholder={kind === "web" ? "Online shop" : "Production"} value={name} onChange={(e) => setName(e.target.value)} />}</Field>
      {kind === "aws" && <>
        <Field label="Access">{() => <Segmented label="Access" value={c.auth} options={[["role", "Role"], ["keys", "Access key"], ...(help.own ? [["server", "This server's own role"] as [string, string]] : [])]} onChange={(v) => change("auth", v)} />}</Field>
        {c.auth === "role" && text("account_id", c.whole ? "ID of the management account" : "Account ID", { required: true, inputMode: "numeric", placeholder: "123456789012" })}
        {c.auth === "keys" && <><Notice tone="info">A role is safer, because nothing secret leaves your account. If you use a key, give its user only the SecurityAudit policy.</Notice>{secret("access_key", "Access key ID", { type: "text", placeholder: "AKIA…" })}{secret("secret_key", "Secret access key")}</>}
        {scope}{c.whole && choose}
        {text("regions", "Only these regions (optional)", { placeholder: "ap-south-1, us-east-1" }, "Leave empty to scan every region that is turned on.")}
        {(c.auth !== "role" ? c.whole : true) && text("role", "Name of the role (optional)", { placeholder: help.role })}</>}
      {kind === "azure" && <>{text("tenant", "Directory (tenant) ID", { required: true })}{text("client_id", "Application (client) ID", { required: true })}{secret("client_secret", "Client secret value")}{scope}{c.whole ? choose : text("subscription", "Subscription ID", { required: true })}</>}
      {kind === "gcp" && <><Field label="Key file of the service account" help={old ? "Leave empty to keep the saved one." : "Paste the whole JSON file. Stored encrypted, and never shown again."}>{(id) => <textarea id={id} className="input code" rows={5} spellCheck={false} required={!old} placeholder={'{ "type": "service_account", …'} value={secrets.key ?? ""} onChange={(e) => { setSecrets({ key: e.target.value }); setFound(null); }} />}</Field>
        {scope}{c.whole ? choose : text("project", "Project ID", { required: true })}</>}
      {kind === "web" && (old ? <p className="none">To scan another address, add it as its own web application.</p> : text("url", "Address", { required: true, placeholder: "https://shop.example.com" }))}
      {found && <Notice tone={shut.length ? "warn" : "good"}>It works. {count(found.accounts.length, units[0])} found: {found.accounts.slice(0, 6).map((a) => a.name).join(", ")}{found.accounts.length > 6 && " and more"}.{shut.length > 0 && <> But {count(shut.length, "account")} cannot be scanned yet:{shut.slice(0, 8).map((a) => <div key={a.id}><b>{a.name}</b> ({a.id}): {a.why}</div>)}</>}</Notice>}
      {found && kind === "gcp" && c.whole && !found.organisations?.length && <Notice tone="warn">The settings of the organisation itself are left out. To include them, give the service account the role Organization Viewer on the organisation.</Notice>}
      {found?.manages && !c.whole && <Notice tone="warn">This account manages an organisation, but only this one account would be scanned. To scan all of them, choose The whole organisation above.</Notice>}
      {error && <Notice>{error}</Notice>}
      <div className="actions"><Button type="submit" kind="main" busy={busy === "save"} disabled={!!busy || (c.whole && every.length > 0 && !chosen.length)}>{old ? "Save" : kind === "web" ? "Add and prove ownership" : "Connect and scan"}</Button>{kind !== "web" && <Button busy={busy === "test"} disabled={!!busy} onClick={() => act("test")}>Test</Button>}</div>
    </form>
  );
  return old ? form : <div className="guide">{form}<Steps kind={kind} c={c} help={help} again={again} /></div>;
}

const Secret = ({ text }: { text: string }) => <div className="secret"><code>{text}</code><Copy text={text} /></div>;

function Steps({ kind, c, help, again }: { kind: Kind; c: Record<string, any>; help: Help; again?: () => void }) {
  if (kind === "web") return <section className="panel fix"><h2>What happens next</h2><ol><li>You prove that the site is yours, with a DNS record or a small file. Nothing is scanned before that.</li><li>The scan opens up to 25 pages and makes at most 220 requests, one after another.</li><li>It tries harmless test values in search fields and links. It does not send forms that change something, does not sign in, and does not guess passwords.</li></ol><p>Tell your hosting company first if your contract asks for it.</p></section>;
  if (kind === "azure") return <AzureSteps whole={c.whole} subscription={c.subscription} />;
  if (kind === "gcp") return <GoogleSteps whole={c.whole} project={c.project} />;
  return <AwsSteps c={c} help={help} again={again} />;
}

const Command = ({ text }: { text: string }) => <div className="command"><code>{text}</code><Copy text={text} label="" /></div>;
/** What somebody typed, if it can go into a command as it is. */
const safe = (v: string | undefined, or: string) => (v && /^[\w.-]+$/.test(v.trim()) ? v.trim() : or);

/** For the company that runs the service: without a role on the server, no account can say whom to let in. */
function ServerRole({ help, own, again }: { help: Help; own: boolean; again?: () => void }) {
  const allow = JSON.stringify({ Version: "2012-10-17", Statement: [{ Effect: "Allow", Action: "sts:AssumeRole", Resource: `arn:aws:iam::*:role/${help.role}` }] }, null, 2);
  return <section className="panel fix"><h2>First give this server an AWS role</h2>
    <p>The template has to name who may use the new role, as <code>TrustedPrincipal</code>. That is the role of the server that this service runs on, and it has none yet. You do this once.</p>
    <ol>
      <li>Sign in to the AWS account that the server runs in. In IAM, open Roles and create a role. Choose AWS service, then EC2. Name it, for example, <code>security-scanner</code>.{own && <> Attach the AWS policy <code>SecurityAudit</code>.</>}</li>
      <li>Open the new role, choose Add permissions, then Create inline policy, and paste this as JSON:<Command text={allow} /></li>
      <li>In EC2, select the server, then Actions, Security, Modify IAM role, and choose the new role. If the server already has a role, add the policy to that one instead.</li>
      <li>Wait a minute, then check again. The template appears here, with everything filled in.<div className="actions"><Button onClick={again}>Check again</Button></div></li></ol>
    <h3>If you already tried the template</h3><p>Delete the failed stack in CloudFormation, then download the template again.</p>
    <p>If the server does not run in AWS, choose Access key instead.</p></section>;
}

const AWS = "https://console.aws.amazon.com";
function AwsSteps({ c, help, again }: { c: Record<string, any>; help: Help; again?: () => void }) {
  const [user, setUser] = useState("");
  if (c.auth !== "keys" && !help.aws) return help.own ? <ServerRole help={help} own={c.auth === "server"} again={again} /> : <section className="panel fix"><h2>What to set up in AWS</h2><Notice tone="warn">Roles are not available at the moment. Use an access key, or write to us.</Notice></section>;
  const known = /^arn:aws:iam::\d{12}:user\/[\w+=,.@/-]+$/.test(user.trim());
  const file = "/internal/aws-role.yaml?" + new URLSearchParams({ ...(c.whole && { whole: "true" }), ...(c.whole && c.auth === "role" && c.account_id && { account: c.account_id }), ...(c.auth === "keys" && { principal: user.trim() }) });
  return <section className="panel fix"><h2>What to set up in AWS</h2>
    {!c.whole && <Notice tone="info">These steps are for one account only. If you have an organisation, choose <b>The whole organisation</b> first, because the other accounts need the role too.</Notice>}
    {c.auth === "server" && help.aws && <p>The server works as <code>{help.aws.arn}</code>.</p>}
    <ol>
      {c.auth === "server" && <li>Attach a role with the AWS policy <code>SecurityAudit</code> to the server that this service runs on.</li>}
      {c.auth === "keys" && <><li>Create a user in IAM without console access{c.whole && ", in the management account"}, and attach the AWS policy <code>SecurityAudit</code>.</li><li>Create an access key for it.</li></>}
      {c.whole ? <>
        {c.auth === "keys" && <li>Enter the ARN of the user, which is on its page in IAM.<Input aria-label="ARN of the user" placeholder="arn:aws:iam::123456789012:user/security-scan" value={user} onChange={(e) => setUser(e.target.value)} /></li>}
        {c.auth === "role" && <li>Enter the ID of the management account.</li>}
        <li>Sign in to the management account as an administrator and open <a href={`${AWS}/cloudformation/home#/stacksets`} target="_blank" rel="noreferrer">StackSets</a>. If it shows a button Activate trusted access, press it. Without it, AWS refuses the next step.</li>
        <li>Download {c.auth !== "keys" || known ? <a href={file}>scan-organisation.yaml</a> : <>scan-organisation.yaml. The link appears when the ARN is filled in</>}. This one file covers the management account and all member accounts.
          <ul><li><b>No stack from here yet:</b> open <a href={`${AWS}/cloudformation/home#/stacks/create`} target="_blank" rel="noreferrer">Create stack</a>, upload the file, and name the stack <code>compliance-and-security</code>.</li>
            <li><b>The management account has a stack that made <code>{help.role}</code>:</b> open that stack, choose Update, Replace existing template, and upload the file. The role stays, and the other accounts get theirs. If there is also a stack <code>compliance-and-security-members</code>, delete that one first and wait until it is gone.</li></ul>
          Tick the box about IAM resources and submit. If <code>OrganizationRoot</code> is empty, copy the ID that starts with <code>r-</code> from <a href={`${AWS}/organizations/v2/home/accounts`} target="_blank" rel="noreferrer">AWS Organizations</a>.</li>
        <li>When the stack is complete, open <a href={`${AWS}/cloudformation/home#/stacksets`} target="_blank" rel="noreferrer">StackSets</a>, <code>{help.role}</code>, Stack instances. Every member account should say CURRENT. The stack can say it is complete even when an account failed.</li>
        {c.auth !== "role" && <li>Allow {c.auth === "keys" ? "the user" : "this server's role"} the action <code>sts:AssumeRole</code> on <code>arn:aws:iam::*:role/{help.role}</code>.</li>}
        <li>Press Test. You see every account and choose which ones to scan.</li></>
        : c.auth === "role" && <><li>Download the <a href={file}>CloudFormation template</a>. It creates a role that can only read settings.</li>
          <li>In the account, open CloudFormation, choose Create stack, upload the template, and create it.</li><li>Come back and enter the account ID.</li></>}</ol>
    {c.whole && <><h3>If AWS shows an error</h3>
      <dl className="facts errors">
        <div><dt>{help.role} already exists</dt><dd>The account has the role from an earlier try. In the management account, update the stack that made it, as described above, instead of creating a new one. If no stack made it, delete the role in IAM and try again.</dd></div>
        <div><dt>You must enable organizations access</dt><dd>Activate trusted access as in the step above.</dd></div>
        <div><dt>ROLLBACK_COMPLETE or UPDATE_ROLLBACK_COMPLETE</dt><dd>AWS took this step back. What was there before is still there. The first line with FAILED under Events says why. After ROLLBACK_COMPLETE, delete the stack before you create it again.</dd></div>
        <div><dt>An account says OUTDATED</dt><dd>Its status reason says why. Often the role exists there already, or a policy of the organisation does not allow new roles.</dd></div></dl>
      <details><summary>Without StackSets, for a few accounts</summary><p>Sign in to each account and create a stack there from {c.auth !== "keys" || known ? <a href={"/internal/aws-role.yaml" + (c.auth === "keys" ? "?" + new URLSearchParams({ principal: user.trim() }) : "")}>scan-role.yaml</a> : "scan-role.yaml"}. The result is the same, but accounts that join later need it too.</p></details>
      <details><summary>Use CloudShell instead</summary><p>Upload the file in CloudShell with Actions, Upload file, and run this. If a stack made the role in the management account already, put the name of that stack into the second line.</p><Command text={`aws cloudformation activate-organizations-access\naws cloudformation deploy --stack-name compliance-and-security --template-file scan-organisation.yaml --capabilities CAPABILITY_NAMED_IAM --parameter-overrides OrganizationRoot=$(aws organizations list-roots --query 'Roots[0].Id' --output text)`} /></details>
      <h3>Good to know</h3><p>Accounts that join the organisation later get the role by themselves, and the next scan includes them. To cover only a part, use the ID of an organisational unit instead of the root, and untick the other accounts here. Your organisation needs all features of AWS Organizations turned on.</p></>}
    {help.aws?.on_aws && <><h3>Which way the traffic goes</h3><p>This service runs on AWS. Its calls to your accounts stay on <a href="https://aws.amazon.com/vpc/faqs/" target="_blank" rel="noreferrer">AWS's own network</a> and are encrypted. They do not cross the public internet.</p></>}
    {c.auth !== "server" && <><h3>For your records</h3><dl className="facts"><div><dt>External ID of your organisation</dt><dd><Secret text={help.external_id} /></dd></div>{c.auth === "role" && help.aws && <div><dt>The role may be used by</dt><dd><Secret text={help.aws.arn} /></dd></div>}</dl></>}</section>;
}

function AzureSteps({ whole, subscription }: { whole: boolean; subscription: string }) {
  const [group, setGroup] = useState("");
  const at = whole ? "/providers/Microsoft.Management/managementGroups/$GROUP" : `/subscriptions/${safe(subscription, "SUBSCRIPTION_ID")}`;
  return <section className="panel fix"><h2>What to set up in Azure</h2>
    {whole && <Field label="Management group ID (optional)" help="Leave empty for every subscription in the directory.">{(id) => <Input id={id} value={group} onChange={(e) => setGroup(e.target.value)} />}</Field>}
    <ol>
      {whole && !group && <li>You need to be Global Administrator. In the Azure portal, open Microsoft Entra ID, then Properties, set <b>Access management for Azure resources</b> to Yes, save, and sign in again. This lets you give access to all subscriptions.</li>}
      <li>Open Cloud Shell with Bash at the top of the portal and run this. It creates an app registration that can only read.
        <Command text={`${whole ? `GROUP=${safe(group, "$(az account show --query tenantId -o tsv)")}\n` : ""}MADE=$(az ad sp create-for-rbac --name compliance-and-security --role Reader --scopes ${at})\nAPP=$(echo "$MADE" | jq -r .appId)\naz ad app permission add --id $APP --api 00000003-0000-0000-c000-000000000000 --api-permissions 7ab1d382-f21e-4acd-a863-ba3e13f7da61=Role 246dd0d5-5bd0-4def-940b-0421030a5b68=Role\nsleep 30; az ad app permission admin-consent --id $APP\necho "$MADE"`} /></li>
      <li>It prints three values to enter here: <code>tenant</code> is the directory ID, <code>appId</code> the application ID, and <code>password</code> the client secret.</li>
      <li>In Microsoft Entra ID, open App registrations, then <code>compliance-and-security</code> and API permissions. If <code>Directory.Read.All</code> and <code>Policy.Read.All</code> are not granted yet, press Grant admin consent.</li>
      {whole && !group && <li>Set Access management for Azure resources back to No.</li>}</ol>
    <h3>Good to know</h3><p>{whole && "New subscriptions are included in the next scan by themselves. "}The secret ends after one year. Create a new one before that, and enter it under Edit.</p></section>;
}

const APIS = "cloudresourcemanager compute iam storage bigquery container sqladmin pubsub run appengine monitoring logging orgpolicy serviceusage securitycenter".split(" ").map((a) => `${a}.googleapis.com`).join(" ");
function GoogleSteps({ whole, project }: { whole: boolean; project: string }) {
  const [org, setOrg] = useState("");
  const roles = ["roles/viewer", "roles/iam.securityReviewer", "roles/securitycenter.findingsViewer", ...(whole ? ["roles/resourcemanager.organizationViewer"] : [])].join(" ");
  const target = whole ? `organizations add-iam-policy-binding ${safe(org, "ORGANISATION_ID")}` : `projects add-iam-policy-binding ${safe(project, "PROJECT_ID")}`;
  return <section className="panel fix"><h2>What to set up in Google Cloud</h2>
    <ol>
      <li>Open Cloud Shell in {whole ? "a project where the service account can live" : "the project"}.{whole && " You need to be Organization Administrator."}</li>
      {whole && <li>Find the ID of your organisation, a long number, and enter it here.<Command text="gcloud organizations list" /><Input aria-label="Organisation ID" inputMode="numeric" placeholder="123456789012" value={org} onChange={(e) => setOrg(e.target.value)} /></li>}
      <li>Run this. It creates a service account that can only read, and a key for it.
        <Command text={`HOME_PROJECT=$(gcloud config get-value project)\nSCAN=security-scan@$HOME_PROJECT.iam.gserviceaccount.com\ngcloud services enable ${APIS}\ngcloud iam service-accounts create security-scan\nsleep 10\nfor ROLE in ${roles}; do gcloud ${target} --member=serviceAccount:$SCAN --role=$ROLE --condition=None > /dev/null; done\ngcloud iam service-accounts keys create security-scan.json --iam-account=$SCAN\ncat security-scan.json`} /></li>
      <li>Paste what it prints, from the first to the last brace, and press Test.</li><li>Delete the file.<Command text="rm security-scan.json" /></li></ol>
    <h3>If Google refuses to create the key</h3><p>Newer organisations do not allow key files. An Organization Policy Administrator can make an exception for this one project. Run this, wait two minutes, and run the last two lines of the step above again.</p>
    <Command text={`for RULE in iam.disableServiceAccountKeyCreation iam.managed.disableServiceAccountKeyCreation; do\n  printf 'name: projects/%s/policies/%s\\nspec:\\n  rules:\\n  - enforce: false\\n' $HOME_PROJECT $RULE > exception.yaml\n  gcloud org-policies set-policy exception.yaml\ndone`} />
    {whole && <><h3>Good to know</h3><p>New projects are included in the next scan by themselves. Projects that Google makes for Apps Script are left out.</p></>}</section>;
}

// ---- one platform --------------------------------------------------------------------------
export function PlatformPage({ id }: { id: number }) {
  const { data, error, reload } = usePlatforms();
  const [ask, setAsk] = useState<"" | "edit" | "plan" | "delete">("");
  const [one] = useParam("account");
  const can = useCan(), toast = useToast();
  if (!data) return <Page title="Platform">{error ? <Notice>{error}</Notice> : <Loading />}</Page>;
  const p = data.platforms.find((x) => x.id === id);
  if (p && one) return <AccountPage p={p} id={one} />;
  if (!p) return <Empty title="This platform does not exist" action={<Link to="/platforms" className="btn">Platforms</Link>}>It may have been removed.</Empty>;
  const act = async (path: string, done: string) => { try { await post(path); if (done) toast(done); reload(); } catch (e) { toast((e as Error).message, true); } };
  const s = p.last, busy = running(s);
  return (
    <Page title={p.name} sub={<span className="row"><State p={p} />{KINDS[p.kind]}</span>} actions={can && <>
      {p.config.app && <Link to="/applications" className="btn">Applications</Link>}
      {p.kind !== "server" && (busy ? <Button icon="stop" onClick={() => act(`/scans/${s!.id}/cancel`, "The scan is stopping")}>Stop</Button> : <Button kind="main" icon="play" disabled={p.kind === "web" && !p.proven} onClick={() => act(`/platforms/${id}/scan`, "")}>Scan now</Button>)}
      {p.kind !== "server" && <><Button onClick={() => setAsk("plan")}>Schedule</Button><Button onClick={() => setAsk("edit")}>Edit</Button></>}<Button kind="quiet" onClick={() => setAsk("delete")}>Remove</Button></>}>
      {p.kind === "web" && !p.proven && p.proof && <section className="panel stack"><h2>Prove that {p.config.host} is yours</h2><p>Do one of the two, then press the button. Leave it in place, because it is looked for again before every scan.</p>
        <div className="guide"><div className="stack"><h3>Add a DNS record</h3><dl className="facts"><div><dt>Type</dt><dd>TXT</dd></div><div><dt>Name</dt><dd><Secret text={p.proof.record} /></dd></div><div><dt>Value</dt><dd><Secret text={p.proof.value} /></dd></div></dl></div>
          <div className="stack"><h3>Or put a file on the site</h3><dl className="facts"><div><dt>Address</dt><dd><Secret text={p.proof.file} /></dd></div><div><dt>Content</dt><dd><Secret text={p.proof.content} /></dd></div></dl></div></div>
        <div><Button kind="main" onClick={() => act(`/platforms/${id}/prove`, "The site is proven. You can scan it now")}>Check now</Button></div></section>}
      {busy && <section className="panel running"><h2>{s!.status === "queued" ? "The scan starts in a moment" : s!.total > 1 ? `Scanning ${Math.min(s!.done + 1, s!.total)} of ${s!.total}` : "Scanning"}</h2><p className="none">You can leave this page. The scan goes on.</p>{s!.total > 1 && <div className="bar" role="progressbar" aria-valuemin={0} aria-valuemax={s!.total} aria-valuenow={s!.done}><i style={{ width: `${(100 * s!.done) / s!.total}%` }} /></div>}</section>}
      {s?.status === "failed" && <Notice>{s.error}</Notice>}
      {!!s?.notes.length && s.status !== "failed" && <Notice tone="warn">Not everything could be scanned.{s.notes.map((n) => <div key={n.account}>{n.name}: {n.text}</div>)}</Notice>}
      {s?.status === "done" && p.summary?.score === null && <Notice>The last scan looked at nothing, so it says nothing about your security. Press Edit and tick what to scan{p.config.leave_out ? `. These are left out at the moment: ${p.config.leave_out}` : ""}.</Notice>}
      {p.summary && p.summary.score !== null && <section className="panel head"><div className="score"><span>Best practice score</span><b>{p.summary.score ?? "–"}<small> of 100</small></b><span>{p.summary.passed} of {p.summary.passed + p.summary.failed} checks are fine</span></div>
        <div className="levels">{LEVELS.map((l) => <Link key={l} to={`/findings?target=${id}&level=${l}`}><Sev level={l} /><b>{num(p.summary!.levels[l])}</b></Link>)}</div></section>}
      {p.summary && <div className="actions"><Link to={`/findings?target=${id}`} className="btn">Findings</Link><Link to={`/?target=${id}`} className="btn">Overview of this platform</Link></div>}
      {["aws", "azure", "gcp"].includes(p.kind) && <Accounts p={p} />}
      <section className="panel"><h2>Details</h2><dl className="facts across">
        {p.kind === "aws" && <div><dt>Access</dt><dd>{p.config.auth === "role" ? `Role ${p.config.role} in ${p.config.account_id}` : p.config.auth === "keys" ? "Access key" : "The role of this server"}<span>{p.config.whole ? "The whole organisation" : "One account"}{p.config.regions ? `, only ${p.config.regions}` : ", all regions"}{p.config.leave_out && `, without ${p.config.leave_out}`}</span></dd></div>}
        {p.kind === "azure" && <div><dt>Directory</dt><dd>{p.config.tenant}<span>{p.config.whole ? "All subscriptions" : p.config.subscription}</span></dd></div>}
        {p.kind === "gcp" && <div><dt>Service account</dt><dd>{p.config.email}<span>{p.config.whole ? "The whole organisation" : p.config.project}</span></dd></div>}
        {p.kind === "server" && <div><dt>System</dt><dd>{p.config.system}<span>Kernel {p.config.kernel}. Reports every night, unless the script was started with --once.</span></dd></div>}
        {p.kind === "web" && <div><dt>Address</dt><dd>{p.config.url}{p.config.app ? <span>Runs in the account {p.config.app.account}, which proves that it is yours</span> : p.proven && <span>Ownership proven on {day(p.proven)}</span>}</dd></div>}
        {p.kind !== "server" && <div><dt>Schedule</dt><dd>{p.schedule.every ? `Every ${p.schedule.every === "week" ? DAYS[p.schedule.day ?? 0][1] : "day"} at ${p.schedule.hour}:00` : "Only when you start it"}{p.next_run && <span>Next on {when(p.next_run)}</span>}</dd></div>}
        <div><dt>Added</dt><dd>{day(p.created)}<span>{p.created_by}</span></dd></div></dl></section>
      {ask === "plan" && <Plan p={p} daily={!!data.limits.daily} onClose={() => setAsk("")} onDone={() => { setAsk(""); toast("Schedule saved"); reload(); }} />}
      {ask === "edit" && p.kind !== "server" && <Edit p={p} onClose={() => setAsk("")} onDone={() => { setAsk(""); toast("Saved"); reload(); }} />}
      {ask === "delete" && <Confirm title={`Remove ${p.name}?`} action="Remove" onClose={() => setAsk("")} onYes={async () => { await del(`/platforms/${id}`); toast("Removed"); go("/platforms"); }}><p>Its findings and the history of its scans are deleted. {p.kind === "server" ? "Run the script with --remove on the server too, or it comes back tonight." : p.kind === "web" ? "" : "Afterwards you can delete the role or key that you created for this."}</p></Confirm>}
    </Page>
  );
}

function Accounts({ p }: { p: Platform }) {
  const { data } = useData(() => get<(Summary & Account & { why: string; cis: Cis | null; saving: Amounts })[]>(`/platforms/${p.id}/accounts`), [p.id, p.last?.done, p.last?.status]);
  const [all, setAll] = useState(false);
  if (!data?.length) return null;
  const closed = data.filter((a) => a.why).length;
  const cis = data.some((a) => a.cis), saves = data.some((a) => sums(a.saving));
  const unit = p.kind === "azure" ? "Subscriptions" : p.kind === "gcp" ? "Projects" : "Accounts";
  return (
    <section className="panel"><h2>{unit}</h2><p className="small">{data.length - closed} scanned{closed > 0 && `, ${closed} not or only partly`}</p>
      <div className="scroll"><table className="list tight"><thead><tr><th>Name</th><th className="num">Best practice</th>{cis && <th className="num">CIS</th>}<th className="num">Critical</th><th className="num">High</th><th className="num">Medium</th><th className="num">Low</th>{saves && <th className="num">Can save a month</th>}</tr></thead>
        <tbody>{(all ? data : data.slice(0, 15)).map((a) => <tr key={a.id}><td className="wrap">{a.score === null ? <b>{a.name}</b> : <Link to={`/platforms/${p.id}?account=${encodeURIComponent(a.id)}`} className="strong">{a.name}</Link>}{a.id.startsWith("organizations/") ? <div className="small">Settings of the organisation itself</div> : a.id !== a.name && <div className="small">{a.id}</div>}{a.why && <div className="err">{a.why}</div>}</td><td className="num">{a.score ?? "–"}</td>{cis && <td className="num">{a.cis?.score ?? "–"}</td>}{LEVELS.map((l) => <td key={l} className="num">{num(a.levels[l])}</td>)}{saves && <td className="num">{sums(a.saving) ? <Link to={`/savings?target=${p.id}&account=${encodeURIComponent(a.id)}`}>{sums(a.saving)}</Link> : "–"}</td>}</tr>)}</tbody></table></div>
      {data.length > 15 && !all && <Button onClick={() => setAll(true)}>Show all {data.length}</Button>}</section>
  );
}

type Cis = { score: number; met: number; failed: number; undecided: number };
type Full = Summary & Account & { saving: Amounts; fixing: { actor: string; at: number } | null; cis: Cis | null; benchmark: string; controls: { number: string; name: string; state: string; checks: { id: string; open: number }[] }[];
  open: { id: string; title: string; severity: Level; area: string; why: string; fix: string[]; link: string; aws: string[]; cis: string[]; n: number; fixable: boolean; found: { id: number; name: string; region: string; detail: string; command: string }[] }[] };

function AccountPage({ p, id }: { p: Platform; id: string }) {
  const of = `target=${p.id}&account=${encodeURIComponent(id)}`;
  const { data: a, error, reload } = useData(() => get<Full>(`/platforms/${p.id}/account?id=${encodeURIComponent(id)}`), [p.id, id, p.last?.done]);
  if (!a) return <Page title="Account">{error ? <Notice>{error}</Notice> : <Loading />}</Page>;
  const failed = a.controls.filter((c) => c.state === "failed");
  return (
    <Page title={a.name} sub={<span className="row">{a.id !== a.name && <span>{a.id}</span>}{KINDS[p.kind]}</span>} actions={<><Link to={`/platforms/${p.id}`} className="btn">{p.name}</Link><a className="btn" href={`/internal/report.csv?${of}`}>Spreadsheet</a><a className="btn" href={`/internal/report.html?${of}`} target="_blank" rel="noreferrer">Report to print</a></>}>
      <section className="panel head three"><div className="score"><span>Best practice score</span><b>{a.score ?? "–"}<small> of 100</small></b><span>{a.passed} of {a.passed + a.failed} checks are fine</span></div>
        {a.cis && <div className="score"><span>CIS score</span><b>{a.cis.score}<small> of 100</small></b><span>{a.cis.met} of {a.cis.met + a.cis.failed} controls are met</span></div>}
        <div className="levels">{LEVELS.map((l) => <Link key={l} to={`/findings?${of}&level=${l}`}><Sev level={l} /><b>{num(a.levels[l])}</b></Link>)}</div></section>
      <p className="small">The best practice score covers all checks, and serious ones weigh more.{a.cis && ` The CIS score is the share of controls of the ${a.benchmark} that are met. ${a.cis.undecided} more are not counted, because a person has to check them or there was nothing to look at. It is not a certification.`}</p>
      <Switch tid={p.id} account={id} on={a.fixing} onDone={reload} />
      {sums(a.saving) && <section className="panel"><h2>Cost optimisation</h2><p>This account could cost about {sums(a.saving)} a month less. <Link to={`/savings?${of}`}>See the recommendations</Link></p></section>}
      <section className="panel"><h2>What to fix</h2>{a.open.length === 0 ? <p className="none">Nothing is open.</p> : <><p className="small">The most serious first. Open one to see the steps.</p>
        <div className="remedies">{a.open.map((c) => <details key={c.id}><summary><Sev level={c.severity} /><b>{c.title}</b><span>{num(c.n)} open</span></summary>
          <div><p>{c.why}</p><h3>How to fix it</h3><ol>{c.fix.map((x) => <li key={x}>{x}</li>)}</ol>
            {c.link && <p><a href={c.link} target="_blank" rel="noreferrer">{p.kind === "aws" ? "AWS" : KINDS[p.kind]} documentation for this</a></p>}
            <h3>Where</h3><ul>{c.found.map((f, i) => <li key={i}><b>{f.name}</b>{f.region !== "global" && `, ${f.region}`}. {f.detail}{f.command && <Command text={f.command} />}{c.fixable && <div className="fixit"><FixButton what={{ kind: "finding", id: f.id }} onDone={reload} /></div>}</li>)}</ul>
            {c.found.some((f) => f.command) && <p className="small">Look at each command before you run it. Words in capitals are for you to fill in.</p>}
            <p><Link to={`/findings/${c.id}?${of}`}>{c.n > c.found.length ? `All ${num(c.n)}, and accepting a risk` : "Accept a risk, or see what was fixed"}</Link></p>
            {c.aws.length + c.cis.length > 0 && <div className="refs">{c.aws.map((n) => <span key={n} className="tag">AWS {n}</span>)}{c.cis.map((n) => <span key={n} className="tag">CIS {n}</span>)}</div>}</div></details>)}</div></>}</section>
      {failed.length > 0 && <section className="panel"><h2>CIS controls that are not met</h2><div className="scroll"><table className="list tight"><thead><tr><th>Control</th><th>About</th><th className="num">Open</th></tr></thead>
        <tbody>{failed.map((c) => <tr key={c.number}><td>{c.number}</td><td className="wrap">{c.name}</td><td className="num">{num(c.checks.reduce((n, x) => n + x.open, 0))}</td></tr>)}</tbody></table></div></section>}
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
