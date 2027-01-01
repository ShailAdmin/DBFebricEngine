import { Fragment } from "react";
import { count, get, type Kind, KINDS, type Level, num, type Platforms } from "./api";
import { Sev, TargetPicker } from "./Findings";
import { Button, Copy, Empty, Link, Loading, Notice, Page, Segmented, useData, useParam } from "./ui";

type State = "on" | "accepted" | "part" | "off" | "unknown" | "look" | "org" | "later" | "none";
type Measure = { id: string; check: string | null; provider: Kind; group: string; name: string; cost: "free" | "storage" | "paid"; price: string; price_link: string; severity: Level; why: string; fix: string[]; link: string; state: State; command: string;
  accounts: { target_id: number; account: string; name: string; state: State; note: string }[] };
type Board = { target_id: number; account: string; name: string; provider: Kind; groups: { group: string; on: number; all: number }[]; off: string[] };
type Review = { measures: Measure[]; on: number; all: number; free: number; groups: string[]; accounts: Board[]; blind: { target_id: number; platform: string; provider: Kind; text: string; how: string }[] };

const WORD: Record<State, [string, string]> = { on: ["On", "good"], accepted: ["Accepted", "off"], part: ["Partly on", "warn"], off: ["Off", "bad"], unknown: ["Could not look", "warn"], look: ["Look yourself", "warn"], org: ["Organisation not scanned", "off"], later: ["Known after the next scan", "off"], none: ["Nothing to protect", "off"] };
const COST = { free: "Free", storage: "Storage only", paid: "Costs money" };
const TODO = new Set<State>(["off", "part", "unknown", "look"]);
const State = ({ s }: { s: State }) => <span className={"status " + WORD[s][1]}>{WORD[s][0]}</span>;

export function Protection() {
  const [target, setTarget] = useParam("target"), [account, setAccount] = useParam("account"), [show, setShow] = useParam("show"), [cost, setCost] = useParam("cost");
  const { data, error } = useData(() => Promise.all([get<Review>(`/protection?${new URLSearchParams({ ...(target && { target }), ...(account && { account }) })}`), get<Platforms>("/platforms")]), [target, account]);
  if (!data) return <Page title="Security setup">{error ? <Notice>{error}</Notice> : <Loading />}</Page>;
  const [d, list] = data, clouds = { ...list, platforms: list.platforms.filter((p) => ["aws", "azure", "gcp"].includes(p.kind)) };
  const rows = d.measures.filter((m) => (show === "all" || TODO.has(m.state)) && (!cost || m.cost === "free"));
  const one = account && d.accounts.find((a) => a.account === account);
  return (
    <Page title="Security setup" sub="What your clouds offer to protect you, where it is not turned on, and how to turn it on.">
      <div className="filters">{clouds.platforms.length > 0 && <TargetPicker list={clouds} value={target} onChange={(v) => { setAccount(""); setTarget(v); }} />}
        {account && <Button onClick={() => setAccount("")}>Show all accounts</Button>}</div>
      {!d.measures.length ? <Empty title="Nothing to show yet" action={<Link to="/platforms" className="btn main">Platforms</Link>}>Connect a cloud account and scan it. Then you see here what is missing.</Empty> : <>
        <section className="panel"><dl className="tally"><div><dt>Turned on everywhere</dt><dd>{num(d.on)} of {num(d.all)}</dd></div><div><dt>Missing and free</dt><dd>{num(d.free)}</dd></div>{!account && <div><dt>Accounts</dt><dd>{num(d.accounts.length)}</dd></div>}</dl>
          {one && <p>Only <b>{one.name}</b>.</p>}</section>
        {!account && d.accounts.length > 0 && <section className="panel"><h2>Gaps in each account</h2><p className="small">How many protections are on, of those that fit what the account uses. Press an account to see only its gaps.</p>
          <div className="scroll"><table className="list tight gaps"><thead><tr><th>Account</th>{d.groups.map((g) => <th key={g}>{g}</th>)}</tr></thead>
            <tbody>{d.accounts.map((a) => <tr key={a.target_id + a.account}><td><button type="button" className="linklike" onClick={() => { setTarget(String(a.target_id)); setAccount(a.account); window.scrollTo(0, 0); }}>{a.name}</button><div className="small">{KINDS[a.provider]}</div></td>
              {d.groups.map((g) => { const c = a.groups.find((x) => x.group === g)!; return <td key={g}>{c.all ? <><span className="nowrap">{c.on} of {c.all}</span><div className="meter" aria-hidden="true"><i style={{ width: `${(100 * c.on) / c.all}%` }} /></div></> : <span className="small">–</span>}</td>; })}</tr>)}</tbody></table></div></section>}
        {d.blind.length > 0 && <section className="panel"><details><summary><h2>What the scans do not see</h2><span className="tag warn">{d.blind.length}</span></summary><p className="small">A gap in these places would not show on any page.</p>
          <ul className="spots blind">{d.blind.map((b, i) => <li key={i}><div><b>{b.platform}</b><p>{b.text}</p><p className="small">{b.how}</p></div><Link className="btn" to={`/platforms/${b.target_id}`}>Open</Link></li>)}</ul></details></section>}
        <section className="panel"><div className="title"><h2>What to turn on</h2><div className="actions"><Segmented label="Which" value={show === "all" ? "all" : "todo"} options={[["todo", "To do"], ["all", "All"]]} onChange={(v) => setShow(v === "all" ? v : "")} /><Segmented label="Cost" value={cost === "free" ? "free" : "any"} options={[["any", "Any cost"], ["free", "Free only"]]} onChange={(v) => setCost(v === "free" ? v : "")} /></div></div>
          <p className="small">The most important come first. Prices depend on how much you use, so look at the provider's page before you turn on something that costs money.</p>
          {!rows.length && <p className="none">Nothing is missing here.</p>}
          {d.groups.map((g) => { const mine = rows.filter((m) => m.group === g); return mine.length > 0 && <Fragment key={g}><h3 className="group">{g}</h3><ul className="measures">{mine.map((m) => <li key={m.provider + m.id}><details>
            <summary><span className="what"><b>{m.name}</b><small>{KINDS[m.provider]}</small></span><span className={"tag" + (m.cost === "paid" ? " warn" : "")}>{COST[m.cost]}</span><Sev level={m.severity} /><State s={m.state} /></summary>
            <div><p>{m.why}</p>
              {m.accounts.some((a) => a.state !== "on") && <><h4>Where</h4><ul className="places">{m.accounts.filter((a) => a.state !== "on").slice(0, 30).map((a) => <li key={a.target_id + a.account}><State s={a.state} /> <b>{a.name}</b> {a.note && <span className="small">{a.note}</span>} {m.check && a.state !== "unknown" && <Link to={`/findings/${m.check}?${new URLSearchParams({ target: String(a.target_id), account: a.account })}`}>Details</Link>}</li>)}</ul>{m.accounts.filter((a) => a.state !== "on").length > 30 && <p className="small">and {count(m.accounts.filter((a) => a.state !== "on").length - 30, "more account")}</p>}</>}
              {m.state === "org" && <p className="small">This is a setting of the whole organisation. Connect the organisation, not only one account, to see it.</p>}
              <h4>How to turn it on</h4><ol className="steps">{m.fix.map((f) => <li key={f}>{f}</li>)}</ol>
              {m.command && <div className="command"><code>{m.command}</code><Copy text={m.command} label="" /></div>}
              <h4>What it costs</h4><p>{m.price}{m.price_link && <> <a href={m.price_link} target="_blank" rel="noreferrer">Prices</a></>}</p>
              {m.link && <p><a href={m.link} target="_blank" rel="noreferrer">Read more in the documentation</a></p>}</div></details></li>)}</ul></Fragment>; })}</section></>}
    </Page>
  );
}
