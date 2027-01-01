import { useState } from "react";
import { ApiError, count, get, type Kind, KINDS, money, num, type Platforms, post, put, when } from "./api";
import { TargetPicker } from "./Findings";
import { Button, Copy, Dialog, Empty, Field, Link, Loading, Notice, Page, Select, Status, useCan, useData, useParam, useToast } from "./ui";

export type Amounts = Record<string, number>;
/** The sums per currency, because they cannot be added up. */
export const sums = (a: Amounts) => Object.entries(a).filter(([, n]) => n > 0).map(([c, n]) => money(Math.round(n * 100) / 100, c)).join(" + ");

// ---- a fix that an admin runs from here ----------------------------------------------------
type What = { kind: "finding" | "saving"; id: number };
export type Where = { account: string; account_name: string; target_id: number; on: boolean; role: string; whole: boolean; auth: string };
type Preview = { done: boolean; account: string; account_name: string; name: string; title: string; before: string; after: string; undo: string; note: string; seal: string; call: { service: string; operation: string; region: string; parameters: object } };

export function FixButton({ what, onDone }: { what: What; onDone: () => void }) {
  const [open, setOpen] = useState(false);
  if (!useCan("admin")) return null;
  return <><Button onClick={() => setOpen(true)}>Fix it from here</Button>{open && <Fix what={what} onClose={() => setOpen(false)} onDone={onDone} />}</>;
}

function Fix({ what, onClose, onDone }: { what: What; onClose: () => void; onDone: () => void }) {
  const { data, error, reload } = useData(async () => {
    const at = await get<Where>(`/fixes/where?kind=${what.kind}&id=${what.id}`);
    return { at, plan: at.on ? await post<Preview>("/fixes/preview", what) : null };
  }, [what.kind, what.id]);
  const [busy, setBusy] = useState(false);
  const [bad, setBad] = useState("");
  const [result, setResult] = useState<{ seen: boolean; undo: string } | null>(null);
  const close = () => { onClose(); if (result) onDone(); };
  if (result) return <Dialog title={result.seen ? "Fixed" : "AWS accepted the change"} onClose={close} foot={<Button kind="main" onClick={close}>Close</Button>}>
    <p>{result.seen ? "AWS already shows the new setting." : "AWS does not show the new setting yet. The next scan looks again."}</p><p><b>To turn it back:</b> {result.undo}</p></Dialog>;
  if (!data) return <Dialog title="Fix it from here" onClose={onClose}>{error ? <Notice>{error}</Notice> : <Loading what="Looking at how it is now" />}</Dialog>;
  const { at, plan: p } = data;
  if (!p) return <TurnOn at={at} onClose={onClose} onDone={reload} />;
  if (p.done) return <Dialog title="Nothing to do" onClose={onClose} foot={<Button onClick={onClose}>Close</Button>}><p>{p.name} is fine already. The next scan takes it off the list.</p></Dialog>;
  const run = async () => {
    setBusy(true); setBad("");
    try { setResult(await post("/fixes/run", { ...what, seal: p.seal })); } catch (e) { setBad((e as Error).message); if ((e as ApiError).status === 409) reload(); }
    setBusy(false);
  };
  return (
    <Dialog title={p.title} onClose={busy ? () => {} : close} foot={<><Button onClick={close} disabled={busy}>Cancel</Button><Button kind="main" busy={busy} onClick={run}>Change it in AWS</Button></>}>
      <dl className="facts"><div><dt>What</dt><dd>{p.name}<span>{p.account_name}{p.account !== p.account_name && ` (${p.account})`}, {p.call.region}</span></dd></div>
        <div><dt>Now</dt><dd>{p.before}</dd></div><div><dt>Afterwards</dt><dd>{p.after}</dd></div>
        {p.note && <div><dt>Good to know</dt><dd>{p.note}</dd></div>}<div><dt>To turn it back</dt><dd>{p.undo}</dd></div></dl>
      <details><summary>The exact call to AWS</summary><pre className="call">{`${p.call.service}: ${p.call.operation}\n${JSON.stringify(p.call.parameters, null, 2)}`}</pre></details>
      <p className="small">This changes your AWS account. Your name, the time and the result are kept under <Link to="/fixes">Fixes</Link>.</p>
      {bad && <Notice>{bad}</Notice>}
    </Dialog>
  );
}

/** Fixes are off for an account until an admin turns them on. */
function TurnOn({ at, onClose, onDone, tags }: { at: Where; onClose: () => void; onDone: () => void; tags?: boolean }) {
  const [busy, setBusy] = useState(false);
  const [bad, setBad] = useState("");
  const own = useData(() => get<{ own: boolean }>("/connect"), []).data?.own;
  const keys = at.auth === "keys";
  const policy = JSON.stringify({ Version: "2012-10-17", Statement: [{ Effect: "Allow", Action: "sts:AssumeRole", Resource: `arn:aws:iam::*:role/${at.role}` }] }, null, 2);
  const file = at.whole ? "scan-organisation.yaml" : "scan-role.yaml";
  const on = async () => { setBusy(true); setBad(""); try { await put(`/platforms/${at.target_id}/fixing`, { account: at.account, on: true }); onDone(); } catch (e) { setBad((e as Error).message); } setBusy(false); };
  return (
    <Dialog wide title={`${tags ? "Adding tags is" : "Fixes are"} off for ${at.account_name}`} onClose={onClose} foot={<><Button onClick={onClose}>Cancel</Button><Button kind="main" busy={busy} onClick={on}>Turn on for this account</Button></>}>
      <p>Scans can only read. To change something, this service needs a second role, <code>{at.role}</code>, which allows only the fixes offered here and adding tags. {tags && "If you made it before tags could be added from here, update it with the newest template. "}If the account has it already, turn {tags ? "it" : "fixes"} on now. Otherwise set it up once:</p>
      <ol className="steps">
        <li>In CloudFormation, open the stack that made the role for scans. Choose Update, and set <code>AllowFixes</code> to Yes. If it does not ask for that, replace the template with the newest {keys ? <>{file} from the page for <Link to="/platforms/new/aws">connecting AWS</Link></> : <a href={"/internal/aws-role.yaml" + (at.whole ? "?whole=true" : "")}>{file}</a>}.{at.whole && " It is one stack for all accounts."}</li>
        {(own || keys) && <li>In IAM, open the {keys ? "user whose access key you gave" : "role of the server that this service runs on"}, choose Add permissions, Create inline policy, and paste this as JSON. Keep the policy that is there.<div className="command"><code>{policy}</code><Copy text={policy} label="" /></div></li>}
        <li>Come back and turn it on.</li></ol>
      <p className="small">Turning it on changes nothing in AWS. Every fix is shown to you first, and only admins can run one.</p>
      {bad && <Notice>{bad}</Notice>}
    </Dialog>
  );
}

const GOOGLE = "compute.addresses.setLabels compute.disks.setLabels compute.forwardingRules.setLabels compute.globalAddresses.setLabels compute.globalForwardingRules.setLabels compute.images.setLabels compute.instances.setLabels compute.snapshots.setLabels storage.buckets.get storage.buckets.update bigquery.datasets.get bigquery.datasets.update".split(" ").join(",");
/** Letting this service add tags. In AWS that is the role for fixes, in the other clouds one more permission. */
export function AddAccess({ at, onClose, onDone }: { at: Where & { cloud: Kind; who: string }; onClose: () => void; onDone: () => void }) {
  const [busy, setBusy] = useState(false);
  const [bad, setBad] = useState("");
  if (at.cloud === "aws") return <TurnOn at={at} onClose={onClose} onDone={onDone} tags />;
  const azure = at.cloud === "azure";
  const command = azure ? `az role assignment create --assignee ${at.who} --role "Tag Contributor" --scope /subscriptions/${at.account}`
    : `gcloud iam roles create addLabels --project=${at.account} --title="Add labels" --permissions=${GOOGLE}\ngcloud projects add-iam-policy-binding ${at.account} --member=serviceAccount:${at.who} --role=projects/${at.account}/roles/addLabels --condition=None`;
  const on = async () => { setBusy(true); setBad(""); try { await put(`/platforms/${at.target_id}/fixing`, { account: at.account, on: true }); onDone(); } catch (e) { setBad((e as Error).message); } setBusy(false); };
  return <Dialog wide title={`Adding tags is off for ${at.account_name}`} onClose={onClose} foot={<><Button onClick={onClose}>Cancel</Button><Button kind="main" busy={busy} onClick={on}>Turn on for this account</Button></>}>
    <p>Scans can only read. To add tags, give this service one more {azure ? <>role, <b>Tag Contributor</b>, which allows nothing else</> : "role. Google has no permission for labels alone on buckets and datasets, so that part of the role could also change their settings. This service only ever sends labels"}.</p>
    <ol className="steps"><li>Run this in Cloud Shell, as {azure ? "an Owner of the subscription" : "an Owner of the project"}.<div className="command"><code>{command}</code><Copy text={command} label="" /></div></li><li>Wait a few minutes, then turn it on here.</li></ol>
    <p className="small">Turning it on changes nothing yet. Every upload is shown to you first, and only admins can add tags.</p>{bad && <Notice>{bad}</Notice>}</Dialog>;
}

export function Switch({ tid, account, on, onDone }: { tid: number; account: string; on: { actor: string; at: number } | null; onDone: () => void }) {
  const can = useCan("admin"), toast = useToast();
  if (!on) return null;
  const off = async () => { try { await put(`/platforms/${tid}/fixing`, { account, on: false }); toast("Changes from here are off for this account"); onDone(); } catch (e) { toast((e as Error).message, true); } };
  return <Notice tone="info">Admins can make changes in this account from here. {on.actor} turned that on, {when(on.at)}. {can && <button type="button" className="linkish" onClick={off}>Turn it off</button>}</Notice>;
}

type Run = { id: number; at: number; actor: string; account: string; account_name: string; region: string; name: string; title: string; was: string; becomes: string; undo: string; status: string; error: string | null; call: Preview["call"] };
export function Fixes() {
  const { data, error } = useData(() => get<Run[]>("/fixes"), []);
  return <Page title="Fixes" sub="Every change that was made in an AWS account from here.">{!data ? error ? <Notice>{error}</Notice> : <Loading /> : !data.length ? <Empty title="No fix has been run yet" action={<Link to="/findings" className="btn">Findings</Link>}>Where a fix is safe to automate, an admin finds the button "Fix it from here" beside the finding. All others come with steps to follow.</Empty> :
    <section className="panel"><div className="remedies wide">{data.map((r) => <details key={r.id}><summary><span>{when(r.at)}</span><b>{r.title}: {r.name}</b><span>{r.status === "started" ? "Accepted by AWS" : r.status === "unknown" ? "Not known" : <Status value={r.status} />}</span></summary>
      <div>{r.error && <Notice>{r.error}</Notice>}<dl className="facts across"><div><dt>Run by</dt><dd>{r.actor}</dd></div><div><dt>Account</dt><dd>{r.account_name}<span>{r.account}, {r.region}</span></dd></div><div><dt>Before</dt><dd>{r.was}</dd></div><div><dt>Afterwards</dt><dd>{r.becomes}</dd></div><div><dt>To turn it back</dt><dd>{r.undo}</dd></div></dl>
        <pre className="call">{`${r.call.service}: ${r.call.operation}\n${JSON.stringify(r.call.parameters, null, 2)}`}</pre></div></details>)}</div></section>}</Page>;
}

// ---- cost ----------------------------------------------------------------------------------
type Row = { id: number; target_id: number; account: string; account_name: string; region: string; name: string; detail: string; options?: string[]; monthly: number | null; currency: string; dismissed_by: string | null; dismissed_why: string | null };
type Group = { id: string; title: string; why: string; fix: string[]; link: string; provider: Kind; n: number; saving: Amounts; fixable: boolean; found: Row[] };
type Data = { saving: Amounts; n: number; scanned: boolean; errors: { error: string; accounts: number; n: number }[]; groups: Group[]; accounts: { target_id: number; account: string; name: string; n: number; saving: Amounts }[]; dismissed: (Row & { title: string })[] };

export function Savings() {
  const [target, setTarget] = useParam("target");
  const [account, setAccount] = useParam("account");
  const of = target ? `?target=${target}${account ? `&account=${encodeURIComponent(account)}` : ""}` : "";
  const { data, error, reload } = useData(() => Promise.all([get<Data>("/savings" + of), get<Platforms>("/platforms"), target ? get<{ id: string; name: string }[]>(`/platforms/${target}/accounts`) : []]), [target, account]);
  const [drop, setDrop] = useState<Row | null>(null);
  const can = useCan(), toast = useToast();
  if (!data) return <Page title="Cost optimisation">{error ? <Notice>{error}</Notice> : <Loading />}</Page>;
  const [d, list, accounts] = data;
  const clouds = { ...list, platforms: list.platforms.filter((p) => ["aws", "azure", "gcp"].includes(p.kind)) };
  const back = async (r: Row) => { try { await post(`/savings/${r.id}/restore`); toast("Back on the list"); reload(); } catch (e) { toast((e as Error).message, true); } };
  return (
    <Page title="Cost optimisation" sub="What each account could do cheaper, based on what runs there. Every scan looks again." actions={d.n > 0 && <a className="btn" href={"/internal/savings.csv" + of}>Spreadsheet</a>}>
      {clouds.platforms.length > 0 && <div className="filters"><TargetPicker list={clouds} value={target} onChange={(v) => { setAccount(""); setTarget(v); }} />
        {(accounts.length > 1 || account) && <Select aria-label="Account" value={account} options={[["", "All accounts"], ...accounts.map((a): [string, string] => [a.id, a.name])]} onChange={(e) => setAccount(e.target.value)} />}</div>}
      {!d.scanned && !d.n ? <Empty title="No cloud account has been scanned yet" action={<Link to="/platforms" className="btn main">Platforms</Link>}>Scan a cloud account to see where you can save.</Empty> : <>
        <section className="panel head"><div className="score"><span>You could save about</span><b>{sums(d.saving) || "–"}{sums(d.saving) && <small> a month</small>}</b><span>{d.n ? count(d.n, "recommendation") : "Nothing found"}</span></div>
          <p className="small">An estimate before tax. Amounts from AWS's and Azure's own recommendations include your discounts. The others use AWS's list prices in us-east-1, so yours can differ. Some recommendations have no amount, because it cannot be told honestly from here.</p></section>
        {d.errors.length > 0 && <Notice tone="warn">Not everything could be looked at, so there may be more. If a permission is missing, update your stack with the newest template from the page for connecting AWS.{d.errors.map((e) => <div key={e.error}>{e.error} <span className="small">({count(e.accounts, "account")})</span></div>)}</Notice>}
        {!account && d.accounts.length > 1 && <section className="panel"><h2>By account</h2><div className="scroll"><table className="list tight"><thead><tr><th>Account</th><th className="num">Found</th><th className="num">A month</th></tr></thead>
          <tbody>{d.accounts.map((a) => <tr key={a.target_id + a.account}><td className="wrap"><button type="button" className="linkish" onClick={() => { setTarget(String(a.target_id)); setAccount(a.account); }}>{a.name}</button>{a.name !== a.account && <div className="small">{a.account}</div>}</td><td className="num">{num(a.n)}</td><td className="num">{sums(a.saving) || "–"}</td></tr>)}</tbody></table></div></section>}
        <section className="panel"><h2>Recommendations</h2>{!d.groups.length ? <p className="none">Nothing was found{d.errors.length ? " in what could be looked at" : ""}.</p> : <div className="remedies money">{d.groups.map((g) => <details key={g.id}><summary><strong>{sums(g.saving) || "–"}</strong><b>{g.title}</b><span>{num(g.n)}</span></summary>
          <div><p>{g.why}</p><h3>Before you decide</h3><ol>{g.fix.map((x) => <li key={x}>{x}</li>)}</ol><p><a href={g.link} target="_blank" rel="noreferrer">{g.provider === "aws" ? "AWS" : KINDS[g.provider]} documentation for this</a></p>
            <h3>Where</h3><ul className="spots">{g.found.map((f) => <li key={f.id}><div><b>{f.name}</b>{f.monthly !== null && `, about ${money(f.monthly, f.currency)} a month`}<p>{f.detail}</p>{!!f.options?.length && <><h3>{f.options.length > 1 ? "Your options" : "Your option"}</h3><ul className="options">{f.options.map((o) => <li key={o}>{o}</li>)}</ul></>}<span className="small">{f.account_name}{f.region !== "global" && `, ${f.region}`}</span></div>
              <div className="actions">{g.fixable && <FixButton what={{ kind: "saving", id: f.id }} onDone={reload} />}{can && <Button kind="quiet" onClick={() => setDrop(f)}>Not for us</Button>}</div></li>)}</ul>{g.n > g.found.length && <p className="small">The first {g.found.length} of {num(g.n)}. The spreadsheet has all of them.</p>}</div></details>)}</div>}</section>
        {d.dismissed.length > 0 && <section className="panel"><h2>Not for us</h2><ul className="spots">{d.dismissed.map((r) => <li key={r.id}><div><b>{r.title}: {r.name}</b><p>{r.dismissed_why}</p><span className="small">{r.dismissed_by}</span></div>{can && <div className="actions"><Button kind="quiet" onClick={() => back(r)}>Bring back</Button></div>}</li>)}</ul></section>}</>}
      {drop && <Drop row={drop} onClose={() => setDrop(null)} onDone={() => { setDrop(null); reload(); }} />}
    </Page>
  );
}

function Drop({ row, onClose, onDone }: { row: Row; onClose: () => void; onDone: () => void }) {
  const [why, setWhy] = useState("");
  const [error, setError] = useState("");
  return <Dialog title={`Take ${row.name} off the list?`} onClose={onClose} foot={<><Button onClick={onClose}>Cancel</Button><Button kind="main" type="submit" form="drop">Take off</Button></>}>
    <form id="drop" className="stack" onSubmit={async (e) => { e.preventDefault(); try { await post(`/savings/${row.id}/dismiss`, { why }); onDone(); } catch (x) { setError((x as Error).message); } }}>
      <Field label="Why is it needed as it is?">{(id) => <textarea id={id} className="input" required minLength={3} maxLength={1000} rows={3} value={why} onChange={(e) => setWhy(e.target.value)} />}</Field>{error && <Notice>{error}</Notice>}</form></Dialog>;
}
