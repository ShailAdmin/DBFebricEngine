import { useEffect, useState } from "react";
import { ago, count, get, type Kind, type Level, lasting, LEVELS, mapOf, num, type Platform, type Platforms, post, type Scan, type Summary, utc } from "./api";
import { Sev, TargetPicker } from "./Findings";
import { running } from "./Platforms";
import { Button, Dialog, Empty, Link, Loading, Notice, Page, Select, Status, useCan, useData, useParam, useToast } from "./ui";

type App = { id: number; target_id: number; cloud: Kind; account: string; account_name: string; region: string; kind: string; rid: string; name: string; url: string; wide: number; note: string; since: number | null; since_note: string | null; first_seen: number; web_id: number | null;
  inside: { id: string; title: string; severity: Level }[]; last: Scan | null; summary: Summary | null; every: string };
type Data = { apps: App[]; errors: { kind: string; error: string; accounts: number }[]; sites: Platform[]; clouds: number; scanned: boolean; left: number | null };

function Outcome({ web, last, summary }: { web: number | null; last: Scan | null; summary: Summary | null }) {
  if (!web || !last) return <span className="status off">Not checked yet</span>;
  if (running(last)) return <Status value={last.status} />;
  return <>{last.status === "failed" ? <span className="status bad">The last check failed</span> : last.status === "done" ? <span className="status good">Checked {ago(last.finished)}</span> : <Status value={last.status} />}
    {last.status === "failed" && <p className="err">{last.error}</p>}
    {summary && summary.score !== null && <div className="tally"><span>Score <b>{summary.score}</b> of 100</span>{LEVELS.filter((l) => summary.levels[l]).map((l) => <Link key={l} to={`/findings?target=${web}&level=${l}`}><Sev level={l} /> {num(summary.levels[l])}</Link>)}{!summary.failed && <span>Nothing wrong was found</span>}</div>}</>;
}

export function Applications() {
  const [target, setTarget] = useParam("target"), [account, setAccount] = useParam("account");
  const q = target ? `?target=${target}${account ? `&account=${encodeURIComponent(account)}` : ""}` : "";
  const { data, error, reload } = useData(() => Promise.all([get<Data>("/applications" + q), get<Platforms>("/platforms"), target ? get<{ id: string; name: string }[]>(`/platforms/${target}/accounts`) : []]), [target, account]);
  const [ask, setAsk] = useState<App[] | null>(null);
  const can = useCan();
  const live = !!data && [...data[0].apps, ...data[0].sites].some((a) => running(a.last));
  useEffect(() => { if (!live) return; const t = setInterval(reload, 2500); return () => clearInterval(t); }, [live, reload]);
  if (!data) return <Page title="Applications">{error ? <Notice>{error}</Notice> : <Loading />}</Page>;
  const [d, list, accounts] = data;
  const clouds = { ...list, platforms: list.platforms.filter((p) => ["aws", "azure", "gcp"].includes(p.kind)) };
  const idle = d.apps.filter((a) => !running(a.last));
  const unchecked = idle.filter((a) => !a.web_id && a.wide);
  return (
    <Page title="Applications" sub="The applications that run in your cloud accounts and can be reached over the web, and how secure they are." actions={can && unchecked.length > 1 && <Button kind="main" icon="play" onClick={() => setAsk(unchecked)}>Check all {num(unchecked.length)} new ones</Button>}>
      {clouds.platforms.length > 0 && <div className="filters"><TargetPicker list={clouds} value={target} onChange={(v) => { setAccount(""); setTarget(v); }} />
        {(accounts.length > 1 || account) && <Select aria-label="Account" value={account} options={[["", "All accounts"], ...accounts.map((a): [string, string] => [a.id, a.name])]} onChange={(e) => setAccount(e.target.value)} />}</div>}
      {d.errors.length > 0 && <Notice tone="warn">Not everything could be listed, so there may be more.{d.errors.map((e) => <div key={e.kind + e.error}>{e.kind}: {e.error} <span className="small">({count(e.accounts, "account")})</span></div>)}</Notice>}
      {!d.apps.length ? d.scanned ? <Empty title="No running application was found" action={<Link to="/platforms" className="btn">Platforms</Link>}>The last scan found nothing that can be reached over the web. If you updated this service since then, scan your cloud account again.</Empty>
        : <Empty title="No cloud account has been scanned yet" action={<Link to="/platforms" className="btn main">Platforms</Link>}>The next scan of a cloud account lists the applications that run there.</Empty>
        : <section className="panel apps"><h2>In your cloud accounts</h2><ul className="spots">{d.apps.map((a) => <li key={a.id}><div><b>{a.name}</b> <span className="small">{a.kind}, {a.account_name}{a.region !== "global" && `, ${a.region}`}</span>
          <div><a href={a.url} target="_blank" rel="noreferrer">{a.url}</a></div>
          <p className="small">{a.wide ? "Open to the whole internet" : "Not open to everybody, so a check from here may not reach it"}{a.note && `. ${a.note}`}</p>
          <p className="small">{a.since ? `${a.since_note} ${utc(a.since)} (${lasting(a.since)})` : `The cloud does not say since when it runs. Found here first on ${utc(a.first_seen)}`}</p>
          <Outcome web={a.web_id} last={a.last} summary={a.summary} />
          {a.inside.length > 0 && <details><summary>{count(a.inside.length, "finding")} in its cloud settings</summary><ul className="plain">{a.inside.map((f) => <li key={f.id}><Sev level={f.severity} /> <Link to={`/findings/${f.id}?target=${a.target_id}`}>{f.title}</Link></li>)}</ul></details>}</div>
          <div className="actions"><Link className="btn" to={mapOf(a.target_id, a.account, a.rid)}>Diagrams</Link>{a.web_id && a.summary && <Link className="btn" to={`/findings?target=${a.web_id}`}>Findings</Link>}{can && !running(a.last) && <Button kind={a.web_id ? undefined : "main"} onClick={() => setAsk([a])}>{a.web_id ? "Check again" : "Check"}</Button>}{a.web_id && <Link className="btn quiet" to={`/platforms/${a.web_id}`}>Settings</Link>}</div></li>)}</ul></section>}
      {!target && <section className="panel apps"><h2>Other web applications</h2>{d.sites.length ? <ul className="spots">{d.sites.map((s) => <li key={s.id}><div><b>{s.name}</b><div><a href={s.config.url} target="_blank" rel="noreferrer">{s.config.url}</a></div>{s.proven ? <Outcome web={s.id} last={s.last} summary={s.summary} /> : <span className="status warn">Waits for proof</span>}</div><div className="actions"><Link className="btn" to={`/platforms/${s.id}`}>Open</Link></div></li>)}</ul> : <p className="none">Applications elsewhere, such as in your own data centre, can be checked too. You prove first that the site is yours.</p>}
        {can && <div className="actions"><Link to="/platforms/new/web" className="btn">Add a site</Link><Link to="/platforms/new/server" className="btn">Check the software on a server</Link></div>}</section>}
      {ask && <Check apps={ask} left={d.left} onClose={() => setAsk(null)} onDone={() => { setAsk(null); reload(); }} />}
    </Page>
  );
}

function Check({ apps, left, onClose, onDone }: { apps: App[]; left: number | null; onClose: () => void; onDone: () => void }) {
  const [busy, setBusy] = useState(false);
  const [bad, setBad] = useState("");
  const toast = useToast();
  const fresh = apps.filter((a) => !a.web_id).length;
  const go = async () => {
    setBusy(true); setBad("");
    try { const r = await post<{ started: number; problems: string[] }>("/applications/check", { ids: apps.map((a) => a.id) }); toast(r.problems.length ? `${count(r.started, "check")} started. ${r.problems[0]}` : `${count(r.started, "check")} started`, r.problems.length > 0); onDone(); }
    catch (e) { setBad((e as Error).message); setBusy(false); }
  };
  return <Dialog title={apps.length === 1 ? `Check ${apps[0].name}?` : `Check ${num(apps.length)} applications?`} onClose={onClose} foot={<><Button onClick={onClose}>Cancel</Button><Button kind="main" busy={busy} onClick={go}>Start</Button></>}>
    <p>This looks at {apps.length === 1 ? "the application" : "each application"} the way a visitor does: encryption, protection in the browser, files that should not be public, and flaws such as SQL injection and cross-site scripting.</p>
    <p>It sends up to 220 harmless requests to each, one after the other, and some contain test values. They show up in your logs and can set off an alarm. It does not sign in and sends no forms that change something.</p>
    {fresh > 0 && <p className="small">Afterwards {fresh === 1 ? "it is" : "they are"} checked again on the schedule of the cloud account.{left !== null && ` Each counts as a web application in your plan, which has room for ${num(left)} more.`}</p>}
    {bad && <Notice>{bad}</Notice>}</Dialog>;
}
