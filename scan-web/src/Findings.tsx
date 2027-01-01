import { useState } from "react";
import { ago, bytes, type CheckFull, type CheckRow, count, day, get, type Kind, KINDS, type Level, LEVELS, mapOf, num, type Platforms, post, utc } from "./api";
import { FixButton } from "./Savings";
import { Button, Copy, Dialog, Field, Input, Link, Loading, Notice, Page, Segmented, Select, useCan, useData, useParam, useToast } from "./ui";

export const Sev = ({ level }: { level: Level }) => <span className={"sev " + level}>{level[0].toUpperCase() + level.slice(1)}</span>;
const q = (target: string, account = "") => (target ? `?target=${target}${account ? `&account=${encodeURIComponent(account)}` : ""}` : "");

export function TargetPicker({ list, value, onChange }: { list: Platforms; value: string; onChange: (v: string) => void }) {
  return <Select aria-label="Platform" value={value} options={[["", "All platforms"], ...list.platforms.map((p): [string, string] => [String(p.id), p.name])]} onChange={(e) => onChange(e.target.value)} />;
}
export function Reports({ target }: { target: string }) {
  return <><a className="btn" href={"/internal/report.csv" + q(target)}>Spreadsheet</a><a className="btn" href={"/internal/report.html" + q(target)} target="_blank" rel="noreferrer">Report to print</a></>;
}

// ---- all checks -------------------------------------------------------------------
export function Findings() {
  const [target, setTarget] = useParam("target");
  const [account, setAccount] = useParam("account");
  const [level, setLevel] = useParam("level");
  const [kind, setKind] = useParam("kind");
  const [show, setShow] = useParam("show");
  const [text, setText] = useState("");
  const { data, error } = useData(() => Promise.all([get<CheckRow[]>("/checks" + q(target, account)), get<Platforms>("/platforms"), target ? get<{ id: string; name: string }[]>(`/platforms/${target}/accounts`) : []]), [target, account]);
  if (!data) return <Page title="Findings">{error ? <Notice>{error}</Notice> : <Loading />}</Page>;
  const [all, list, accounts] = data;
  const state = (c: CheckRow) => (c.open ? "" : c.looked ? "fine" : c.errors ? "unknown" : "none");
  const rows = all.filter((c) => (show === "fine" ? state(c) === "fine" : show === "unknown" ? c.errors > 0 : show === "none" ? state(c) === "none" : c.open > 0) && (!level || c.severity === level) && (!kind || c.provider === kind) && (c.title + c.area + (c.example ?? "")).toLowerCase().includes(text.toLowerCase()));
  const kinds = [...new Set(all.map((c) => c.provider))];
  return (
    <Page title="Findings" sub="Open a line to see what is affected and how to fix it." actions={<Reports target={target} />}>
      <div className="filters">
        <Segmented label="What to show" value={show} options={[["", `Open ${all.filter((c) => c.open).length}`], ["fine", `Fine ${all.filter((c) => state(c) === "fine").length}`], ["unknown", `Could not check ${all.filter((c) => c.errors).length}`], ["none", "Nothing to check"]]} onChange={setShow} /></div>
      <div className="filters">
        <TargetPicker list={list} value={target} onChange={(v) => { setAccount(""); setTarget(v); }} />
        {accounts.length > 1 && <Select aria-label="Account" value={account} options={[["", "All accounts"], ...accounts.map((a): [string, string] => [a.id, a.name])]} onChange={(e) => setAccount(e.target.value)} />}
        {kinds.length > 1 && <Select aria-label="Kind of platform" value={kind} options={[["", "All kinds"], ...kinds.map((k): [string, string] => [k, KINDS[k as Kind]])]} onChange={(e) => setKind(e.target.value)} />}
        <Select aria-label="Severity" value={level} options={[["", "All severities"], ...LEVELS.map((l): [string, string] => [l, l[0].toUpperCase() + l.slice(1)])]} onChange={(e) => setLevel(e.target.value)} />
        <Input type="search" aria-label="Search" placeholder="Search" value={text} onChange={(e) => setText(e.target.value)} />
      </div>
      {rows.length === 0 ? <p className="none">{all.length ? "Nothing fits this choice." : "Nothing has been scanned yet."}</p> :
        <div className="scroll"><table className="list"><thead><tr><th>Severity</th><th>What should be true</th><th>Area</th><th className="num">Open</th><th className="num">Accepted</th><th className="num">Fine</th></tr></thead>
          <tbody>{rows.map((c) => <tr key={c.id}><td><Sev level={c.severity} /></td><td className="title"><Link to={`/findings/${c.id}${q(target, account)}`} className="strong">{c.title}</Link>{c.open > 0 && <div className="small">{c.open === 1 ? c.example : `${c.example} and ${num(c.open - 1)} more`}</div>}{c.errors > 0 && <div className="hint">Could not be checked in {count(c.errors, "place")}</div>}</td><td className="wrap">{c.area}<div className="small">{KINDS[c.provider]}</div></td><td className="num">{num(c.open)}</td><td className="num">{num(c.accepted)}</td><td className="num">{num(c.passed)}</td></tr>)}</tbody></table></div>}
    </Page>
  );
}

// ---- one check -----------------------------------------------------------------------
export function CheckPage({ id }: { id: string }) {
  const [target] = useParam("target");
  const [show, setShow] = useState<"open" | "accepted" | "fixed">("open");
  const [at, setAt] = useState(0);
  const [account, setAccount] = useParam("account");
  const { data: c, error, reload } = useData(() => get<CheckFull>(`/checks/${id}?show=${show}&offset=${at}${target ? q(target, account).replace("?", "&") : ""}`), [id, show, at, target, account]);
  const [picked, setPicked] = useState<number[]>([]);
  const [asking, setAsking] = useState(false);
  const can = useCan(), toast = useToast();
  if (!c) return <Page title="Finding">{error ? <Notice>{error}</Notice> : <Loading />}</Page>;
  const flip = (n: number) => setPicked((p) => (p.includes(n) ? p.filter((x) => x !== n) : [...p, n]));
  const reopen = async () => { try { await post("/findings/reopen", { ids: picked }); toast("Opened again"); setPicked([]); reload(); } catch (e) { toast((e as Error).message, true); } };
  return (
    <Page title={c.title} sub={<span className="row">{c.counts.open ? <span className="status bad">Not met</span> : <span className="status good">Nothing open</span>}<Sev level={c.severity} />{KINDS[c.provider]}, {c.area.toLowerCase()}</span>} actions={<Link to={"/findings" + q(target, account)} className="btn">All findings</Link>}>
      <div className="two">
        <div className="form">
          <div className="filters"><Segmented label="State" value={show} options={[["open", `Open ${c.counts.open}`], ["accepted", `Accepted ${c.counts.accepted}`], ["fixed", `Fixed ${c.counts.fixed}`]]} onChange={(v) => { setShow(v); setPicked([]); setAt(0); }} /></div>
          {account && <p className="none">Only {c.findings[0]?.account_name ?? c.errors[0]?.account_name ?? account}. <button type="button" className="linkish" onClick={() => { setAccount(""); setAt(0); }}>Show all accounts</button></p>}
          {c.errors.length > 0 && <Notice tone="warn">Could not be checked in {count(c.errors.length, "place")}, so there may be more. {[...new Set(c.errors.map((e) => e.error))].slice(0, 3).map((e) => <div key={e}>{e} <span className="small">({c.errors.filter((x) => x.error === e).slice(0, 4).map((x) => `${x.account_name} ${x.region}`).join(", ")})</span></div>)}</Notice>}
          {can && show !== "fixed" && c.findings.length > 0 && <div className="picked"><label className="check"><input type="checkbox" checked={picked.length === c.findings.length} onChange={(e) => setPicked(e.target.checked ? c.findings.map((f) => f.id) : [])} />{picked.length ? `${picked.length} chosen` : "Choose all"}</label>
            {picked.length > 0 && (show === "open" ? <Button onClick={() => setAsking(true)}>Accept the risk</Button> : <Button onClick={reopen}>Open again</Button>)}</div>}
          {c.findings.length === 0 ? <p className="none">{show === "open" ? (c.passed ? `Nothing is open. ${count(c.passed, "resource")} ${c.passed === 1 ? "is" : "are"} fine.` : "Nothing is open.") : show === "accepted" ? "Nobody accepted a finding here." : "Nothing was fixed in the last 180 days."}</p> :
            <ul className="found">{c.findings.map((f) => <li key={f.id}>
              {can && show !== "fixed" ? <input type="checkbox" aria-label={`Choose ${f.name}`} checked={picked.includes(f.id)} onChange={() => flip(f.id)} /> : <span />}
              <div className="stack" style={{ gap: 4 }}><strong>{f.title || f.name}</strong><p>{f.detail}</p><span className="where">{f.account_name}{!["server", "web", "global"].includes(f.region) && `, ${f.region}`}{f.resource !== f.name && f.resource !== f.account && !/^[\w-]{1,24}$/.test(f.resource) && <> · <span className="code">{f.resource}</span></>}</span>
                {f.about && <span className="where">{f.about.created && `Created ${utc(f.about.created)}. `}{f.about.size !== null && `${f.about.size_note}: ${bytes(f.about.size)}. `}<Link to={mapOf(f.about.target_id, f.account, f.about.rid)}>What it is connected with</Link></span>}
                {f.accepted_why && <p className="quote small">{f.accepted_why}<br />{f.accepted_by}{f.accepted_until ? `, until ${day(f.accepted_until)}` : ", without an end date"}</p>}
              </div>
              <span className="since">{show === "fixed" ? `Fixed ${ago(f.fixed)}` : `Since ${day(f.first_seen)}`}</span>
              {show === "open" && f.command && <div className="command"><code>{f.command}</code><Copy text={f.command} label="" /></div>}
              {show === "open" && c.fixable && <div className="fixit"><FixButton what={{ kind: "finding", id: f.id }} onDone={reload} /></div>}</li>)}</ul>}
          {c.counts[show] > 100 && <div className="actions"><Button disabled={!at} onClick={() => setAt(at - 100)}>Back</Button><span className="none">{at + 1} to {at + c.findings.length} of {num(c.counts[show])}</span><Button disabled={at + 100 >= c.counts[show]} onClick={() => setAt(at + 100)}>Next</Button></div>}
        </div>
        <aside className="panel fix">
          <h2>Why it matters</h2><p>{c.why}</p>
          <h2>How to fix it</h2><ol>{c.fix.map((s) => <li key={s}>{s}</li>)}</ol>
          {c.findings.some((f) => f.command) && <p className="small">Look at each command before you run it. Words in capitals are for you to fill in.</p>}
          {c.link && <p><a href={c.link} target="_blank" rel="noreferrer">Read more in the documentation</a></p>}
          {c.aws.length + c.cis.length > 0 && <><h3>Belongs to</h3><div className="refs">{c.aws.map((n) => <span key={n} className="tag">AWS {n}</span>)}{c.cis.map((n) => <span key={n} className="tag">CIS {n}</span>)}</div></>}
        </aside>
      </div>
      {asking && <Accept ids={picked} onClose={() => setAsking(false)} onDone={() => { setAsking(false); setPicked([]); reload(); }} />}
    </Page>
  );
}

function Accept({ ids, onClose, onDone }: { ids: number[]; onClose: () => void; onDone: () => void }) {
  const [why, setWhy] = useState("");
  const [days, setDays] = useState("90");
  const [error, setError] = useState("");
  return (
    <Dialog title={`Accept ${count(ids.length, "finding")}`} onClose={onClose} foot={<><Button onClick={onClose}>Cancel</Button><Button kind="main" type="submit" form="accept">Accept</Button></>}>
      <form id="accept" className="stack" onSubmit={async (e) => { e.preventDefault(); try { await post("/findings/accept", { ids, why, days: days ? +days : null }); onDone(); } catch (x) { setError((x as Error).message); } }}>
        <p>Accepted findings no longer count against your score. Your reason and your name are kept with them.</p>
        <Field label="Why is this fine?">{(id) => <textarea id={id} className="input" required minLength={3} maxLength={1000} rows={3} value={why} onChange={(e) => setWhy(e.target.value)} />}</Field>
        <Field label="Look at it again">{(id) => <Select id={id} value={days} options={[["30", "In 30 days"], ["90", "In 90 days"], ["365", "In a year"], ["", "Never"]]} onChange={(e) => setDays(e.target.value)} />}</Field>
        {error && <Notice>{error}</Notice>}
      </form>
    </Dialog>
  );
}
