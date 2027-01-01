import { useState } from "react";
import { ago, count, get, type Kind, KINDS, type Level, LEVELS, num, type Platforms } from "./api";
import { Legend, LevelBar } from "./Charts";
import { Sev, TargetPicker } from "./Findings";
import { Button, Empty, Input, Link, Loading, Notice, Page, Select, useData, useParam } from "./ui";

type Levels = Record<Level, number>;
type Service = { service: string; provider: Kind; on: number; off: number; error: number; levels: Levels; notes: { text: string; where: string[]; n: number }[] };
type Row = { id: number; service: string; title: string; severity: Level; n: number; accounts: number; at: number | null; example: string };
type Data = { services: Service[]; rows: Row[]; more: boolean; n: number };
type One = { title: string; kind: string; n: number; found: { id: number; account_name: string; region: string; severity: Level; detail: string; resource: string; name: string; fix: string; link: string; at: number | null }[] };
const all = (l: Levels) => LEVELS.reduce((n, x) => n + l[x], 0);

export function Alerts() {
  const [target, setTarget] = useParam("target"), [account, setAccount] = useParam("account"), [service, setService] = useParam("service"), [level, setLevel] = useParam("level"), [text, setText] = useParam("text");
  const [typed, setTyped] = useState(text);
  const query = new URLSearchParams(Object.entries({ target, account, service, level, text }).filter(([, v]) => v)).toString();
  const { data, error } = useData(() => Promise.all([get<Data>("/alerts?" + query), get<Platforms>("/platforms")]), [query]);
  if (!data) return <Page title="Cloud alerts">{error ? <Notice>{error}</Notice> : <Loading />}</Page>;
  const [d, list] = data, clouds = { ...list, platforms: list.platforms.filter((p) => ["aws", "azure", "gcp"].includes(p.kind)) };
  return (
    <Page title="Cloud alerts" sub="What the security services of your own clouds found, copied at each scan. They do not change your security score.">
      <div className="filters">{clouds.platforms.length > 0 && <TargetPicker list={clouds} value={target} onChange={(v) => { setAccount(""); setTarget(v); }} />}{account && <Button onClick={() => setAccount("")}>Show all accounts</Button>}</div>
      {!d.services.length ? <Empty title="Nothing to show yet" action={<Link to="/platforms" className="btn main">Platforms</Link>}>After the next scan of a cloud account you see here which security services are on, and what they found.</Empty> : <>
        <section className="panel"><div className="between"><h2>Your security services</h2><Legend /></div>
          <div className="scroll"><table className="list tight services"><thead><tr><th>Service</th><th>State</th><th>Open findings</th><th className="num">All</th></tr></thead><tbody>{d.services.map((s) => <tr key={s.service}>
            <td><button type="button" className="linklike" aria-pressed={service === s.service} onClick={() => setService(service === s.service ? "" : s.service)}>{s.service}</button><div className="small">{KINDS[s.provider]}</div></td>
            <td><span className={"status " + (s.on ? (s.off || s.error ? "warn" : "good") : s.error ? "warn" : "bad")}>{s.on ? (s.off ? `On in ${s.on} of ${s.on + s.off + s.error} places` : "On") : s.error ? "Could not look" : "Off"}</span>{s.off > 0 && <div className="small"><Link to="/protection">How to turn it on</Link></div>}</td>
            <td>{s.on > 0 ? <LevelBar levels={s.levels} label={s.service} /> : "–"}</td><td className="num">{s.on ? num(all(s.levels)) : "–"}</td></tr>)}</tbody></table></div>
          {d.services.some((s) => s.notes.length > 0) && <details><summary>What could not be read, or is left out</summary><ul className="places">{d.services.flatMap((s) => s.notes.map((n) => <li key={s.service + n.text}><b>{s.service}:</b> {n.text} <span className="small">{n.where.join("; ")}{n.n > n.where.length && ` and ${n.n - n.where.length} more`}</span></li>))}</ul></details>}</section>
        <section className="panel"><div className="between"><h2>{service || "All findings"}</h2><span className="small">{count(d.n, "finding")}</span></div>
          <form className="filters" onSubmit={(e) => { e.preventDefault(); setText(typed.trim()); }}><Select aria-label="Service" value={service} onChange={(e) => setService(e.target.value)} options={[["", "Every service"], ...d.services.map((s): [string, string] => [s.service, s.service])]} />
            <Select aria-label="Severity" value={level} onChange={(e) => setLevel(e.target.value)} options={[["", "Every severity"], ...LEVELS.map((l): [string, string] => [l, l[0].toUpperCase() + l.slice(1)])]} />
            <Input aria-label="Search" type="search" placeholder="Title or resource" value={typed} onChange={(e) => setTyped(e.target.value)} /><Button type="submit">Search</Button></form>
          {!d.rows.length ? <p className="none">{d.services.some((s) => s.on) ? "Nothing is open here." : "None of these services is on, so nobody looks for attacks in your clouds."}</p> : <ul className="measures">{d.rows.map((r) => <Group key={r.id} r={r} query={new URLSearchParams(Object.entries({ target, account }).filter(([, v]) => v)).toString()} />)}</ul>}
          {d.more && <p className="small">Only the 200 most serious are shown. Use the filters to see others.</p>}</section></>}
    </Page>
  );
}

function Group({ r, query }: { r: Row; query: string }) {
  const [open, setOpen] = useState(false);
  return <li><details onToggle={(e) => setOpen(e.currentTarget.open)}><summary className="alert"><Sev level={r.severity} /><span className="what"><b>{r.title}</b><small>{r.service}{r.n === 1 ? `, ${r.example}` : `, ${count(r.accounts, "account")}`}</small></span><span className="small nowrap">{r.at ? ago(r.at) : ""}</span><b className="num">{num(r.n)}</b></summary>{open && <Places id={r.id} query={query} />}</details></li>;
}
function Places({ id, query }: { id: number; query: string }) {
  const { data, error } = useData(() => get<One>(`/alerts/${id}?${query}`), [id, query]);
  if (!data) return error ? <Notice>{error}</Notice> : <Loading />;
  const same = data.found.every((f) => f.fix === data.found[0].fix && f.link === data.found[0].link);
  const How = ({ f }: { f: One["found"][0] }) => <>{f.fix && <p>{f.fix}</p>}{f.link && <p><a href={f.link} target="_blank" rel="noreferrer">Steps and details from the provider</a></p>}</>;
  return <div>{same && (data.found[0].fix || data.found[0].link) && <><h4>What to do</h4><How f={data.found[0]} /></>}<h4>Where</h4>
    <ul className="spots">{data.found.map((f) => <li key={f.id}><div><b>{f.name || f.resource}</b><p>{f.detail}</p>{!same && <How f={f} />}<span className="small">{f.account_name}{f.region !== "global" && `, ${f.region}`}{f.at && `, ${ago(f.at)}`}</span></div></li>)}</ul>{data.n > data.found.length && <p className="small">Only the first {num(data.found.length)} of {num(data.n)} are shown.</p>}</div>;
}
