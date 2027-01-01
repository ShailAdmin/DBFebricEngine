import { count, get, type Kind, KINDS, type Level, num, type Platforms } from "./api";
import { Ring } from "./Charts";
import { Sev, TargetPicker } from "./Findings";
import { Button, Empty, Link, Loading, Notice, Page, Segmented, useData, useParam } from "./ui";

type Row = { id: string; name: string; version: string; about: string; unit: string; link: string; total: number; covered: number; score: number | null; fine: number; open: number; other: number };
type Full = Row & { parts: { number: string; name: string; state: "open" | "fine" | "unknown" | "nothing"; score: number | null; good: number; all: number; open: number; checks: { id: string; title: string; provider: Kind; severity: Level; open: number }[] }[]; first: { id: string; title: string; provider: Kind; severity: Level; open: number; parts: number }[] };
const q = (target: string, account = "") => { const s = new URLSearchParams(Object.entries({ target, account }).filter(([, v]) => v)).toString(); return s && "?" + s; };
const STATE = { open: ["Has gaps", "bad"], fine: ["No gaps found", "good"], unknown: ["Could not look", "warn"], nothing: ["Nothing to check", "off"] };
const Limits = ({ s }: { s?: Row }) => <p className="small">{s ? `A scan can say something about ${s.covered} of the ${s.total} ${s.unit}. The others are about policies, training, suppliers and buildings, which you have to show in other ways. ` : ""}These scores are not a certification or an audit. An auditor decides whether you meet a standard.</p>;

export function Standards() {
  const [target, setTarget] = useParam("target"), [account, setAccount] = useParam("account");
  const { data, error } = useData(() => Promise.all([get<Row[]>("/standards" + q(target, account)), get<Platforms>("/platforms")]), [target, account]);
  if (!data) return <Page title="Standards">{error ? <Notice>{error}</Notice> : <Loading />}</Page>;
  const [rows, list] = data;
  return <Page title="Standards" sub="Where you stand against the best-known security standards, and what to fix for each.">
    <div className="filters"><TargetPicker list={list} value={target} onChange={(v) => { setAccount(""); setTarget(v); }} />{account && <Button onClick={() => setAccount("")}>Show all accounts</Button>}</div>
    {rows.every((r) => r.score === null) ? <Empty title="Nothing has been scanned yet" action={<Link to="/platforms" className="btn main">Go to platforms</Link>}>Scan a platform to see your scores.</Empty> : <>
      <div className="cards">{rows.map((s) => <section key={s.id} className="panel standard"><div>{s.score !== null && <Ring score={s.score} size={104} label={s.name} />}<div><h2><Link to={`/standards/${s.id}${q(target, account)}`}>{s.name}</Link></h2><p className="small">{s.version}</p></div></div>
        <p>{s.about}</p><div className="bar" role="meter" aria-label={`${s.unit} without gaps`} aria-valuemin={0} aria-valuemax={s.fine + s.open} aria-valuenow={s.fine}><i style={{ width: `${(100 * s.fine) / Math.max(1, s.fine + s.open)}%` }} /></div><p className="small">{s.fine} of {s.fine + s.open} checked {s.unit} have no gaps</p>
        <Link className="btn" to={`/standards/${s.id}${q(target, account)}`}>{s.open ? "See the gaps" : "Details"}</Link></section>)}</div>
      <section className="panel"><h2>How the scores work</h2><p>Every part of a standard that a scan can look at gets a score from the checks behind it. Serious checks count more, and a check that fails in few places costs less. The score of the standard is the average of its parts. Findings that your team accepted count as fine.</p><Limits /></section></>}
  </Page>;
}

export function StandardPage({ id }: { id: string }) {
  const [target, setTarget] = useParam("target"), [account, setAccount] = useParam("account"), [show, setShow] = useParam("show");
  const { data, error } = useData(() => Promise.all([get<Full>(`/standards/${id}${q(target, account)}`), get<Platforms>("/platforms")]), [id, target, account]);
  if (!data) return <Page title="Standard">{error ? <Notice>{error}</Notice> : <Loading />}</Page>;
  const [s, list] = data, parts = s.parts.filter((p) => show === "all" || p.state === "open" || p.state === "unknown");
  return <Page title={s.name} sub={s.version} actions={<Link className="btn" to={"/standards" + q(target, account)}>All standards</Link>}>
    <div className="filters"><TargetPicker list={list} value={target} onChange={(v) => { setAccount(""); setTarget(v); }} />{account && <Button onClick={() => setAccount("")}>Show all accounts</Button>}</div>
    <section className="panel standing">{s.score !== null && <Ring score={s.score} size={132} label={s.name} />}<div><p>{s.about}</p><dl className="tally"><div><dt>No gaps found</dt><dd>{num(s.fine)}</dd></div><div><dt>With gaps</dt><dd>{num(s.open)}</dd></div>{s.other > 0 && <div><dt>Nothing to check, or could not look</dt><dd>{num(s.other)}</dd></div>}</dl><Limits s={s} /><p className="small"><a href={s.link} target="_blank" rel="noreferrer">About this standard</a></p></div></section>
    {s.first.length > 0 && <section className="panel"><h2>Fix these first for {s.name}</h2><p className="small">The most serious, and then those that help with the most {s.unit}. Open one to see the steps.</p><ul className="fixes">{s.first.map((c) => <li key={c.id}><Link to={`/findings/${c.id}${q(target, account)}`}><Sev level={c.severity} /><strong>{c.title}<small>{KINDS[c.provider]}</small></strong><span>{num(c.open)} open, in {count(c.parts, s.unit === "criteria" ? "criterion" : s.unit.slice(0, -1), s.unit)}</span></Link></li>)}</ul></section>}
    <section className="panel"><div className="title"><h2>{s.unit[0].toUpperCase() + s.unit.slice(1)}</h2><div className="actions"><Segmented label="Which" value={show === "all" ? "all" : "open"} options={[["open", "With gaps"], ["all", "All"]]} onChange={(v) => setShow(v === "all" ? v : "")} /></div></div>
      <p className="small">The names are ours. The standard itself has the exact wording.</p>{!parts.length && <p className="none">No gaps were found.</p>}
      <ul className="measures">{parts.map((p) => <li key={p.number}><details><summary className="part"><span className="code">{p.number}</span><b>{p.name}</b><span className="small nowrap">{p.all ? `${p.good} of ${p.all} checks fine` : ""}{p.score !== null && <span className="bar" aria-hidden="true"><i style={{ width: `${p.score}%` }} /></span>}</span><span className={"status " + STATE[p.state][1]}>{STATE[p.state][0]}</span></summary>
        <div>{p.checks.length ? <ul className="fixes">{p.checks.map((c) => <li key={c.id}><Link to={`/findings/${c.id}${q(target, account)}`}>{c.open ? <Sev level={c.severity} /> : <span className="status good">Fine</span>}<strong>{c.title}<small>{KINDS[c.provider]}</small></strong><span>{c.open ? `${num(c.open)} open` : ""}</span></Link></li>)}</ul> : <p className="none">None of your platforms has something that this is about.</p>}</div></details></li>)}</ul></section>
  </Page>;
}
