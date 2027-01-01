import { type CheckRow, count, get, type Kind, KINDS, type Level, LEVELS, num, type Platforms, type Summary } from "./api";
import { dayText, Donut, Legend, LevelBar, Numbers, Ring, Trend, Weeks } from "./Charts";
import { Reports, Sev, TargetPicker } from "./Findings";
import { sums } from "./Savings";
import { Empty, Link, Loading, Notice, Page, useCan, useData, useParam } from "./ui";

type Levels = Record<Level, number>;
type Data = Summary & { fixed: number; new: number; worst: { target_id: number; account: string; account_name: string; n: number; critical: number; high: number; medium: number }[]; areas: { area: string; good: number; all: number }[]; first: CheckRow[];
  trend: { days: ({ at: number } & Levels)[]; weeks: { at: number; new: number; closed: number }[] }; standards: { id: string; name: string; score: number; fine: number; open: number }[]; platforms: { id: number; name: string; kind: Kind; score: number; levels: Levels }[];
  services: { service: string; provider: Kind; on: number; off: number; error: number; levels: Levels }[]; protection: { on: number; all: number; free: number; blind: number; groups: { group: string; on: number; all: number }[] }; saving: Record<string, number> };

const q = (target: string, more: Record<string, string> = {}) => { const s = new URLSearchParams({ ...(target && { target }), ...more }).toString(); return s && "?" + s; };
const Meter = ({ name, on, all, to }: { name: string; on: number; all: number; to?: string }) => <li><div>{to ? <Link to={to}>{name}</Link> : name}<span>{on} of {all}</span></div><div className="bar" role="meter" aria-label={name} aria-valuemin={0} aria-valuemax={all} aria-valuenow={on}><i style={{ width: `${(100 * on) / all}%` }} /></div></li>;

export function Overview() {
  const [target, setTarget] = useParam("target");
  const { data, error } = useData(() => Promise.all([get<Data>("/overview" + q(target)), get<Platforms>("/platforms")]), [target]);
  const can = useCan();
  if (!data) return <Page title="Overview">{error ? <Notice>{error}</Notice> : <Loading />}</Page>;
  const [o, list] = data;
  if (!list.platforms.length) return <Page title="Overview"><Empty title="Connect what you want to look after" action={can && <Link to="/platforms" className="btn main">Connect a platform</Link>}>Start with a cloud account, a server or a web application. A few minutes later you see what is open, how to close it, and where you can save money. Scans only read, and never change anything.</Empty></Page>;
  if (o.score === null) return <Page title="Overview"><Empty title="Nothing has been scanned yet" action={<Link to="/platforms" className="btn main">Go to platforms</Link>}>Your platforms are connected. Start a scan to see where you stand.</Empty></Page>;
  const alerts = o.services.reduce((n, s) => n + s.levels.critical + s.levels.high, 0), saving = sums(o.saving), { days, weeks } = o.trend;
  const all = (l: Levels) => LEVELS.reduce((n, x) => n + l[x], 0), busy = o.services.filter((s) => s.on), most = Math.max(1, ...busy.map((s) => all(s.levels))), worst = Math.max(1, ...o.worst.map((w) => w.n));
  return (
    <Page title="Overview" actions={<><TargetPicker list={list} value={target} onChange={setTarget} /><Reports target={target} /></>}>
      <div className="dash">
        <section className="panel c4 hero"><h2>Security score</h2><Ring score={o.score} size={168} label="Security score" /><p>{num(o.passed)} of {count(o.passed + o.failed, "check")} have nothing open{o.unknown ? `, and ${o.unknown} could not be done` : ""}.</p></section>
        <section className="panel c4 hero"><h2>Open findings</h2><Donut levels={o.levels} /><ul className="split">{LEVELS.map((l) => <li key={l}><Link to={"/findings" + q(target, { level: l })}><i className={"c-" + l} />{l[0].toUpperCase() + l.slice(1)}<b>{num(o.levels[l])}</b></Link></li>)}</ul></section>
        <div className="c4 tiles">
          <Link to={"/findings" + q(target)} className="tile"><span>New in 7 days</span><b>{num(o.new)}</b></Link><div className="tile"><span>Fixed in 30 days</span><b>{num(o.fixed)}</b></div>
          <Link to={"/alerts" + q(target)} className="tile"><span>Serious alerts from your clouds</span><b>{num(alerts)}</b></Link><Link to={"/protection" + q(target)} className="tile"><span>Protections turned on</span><b>{num(o.protection.on)}<small> of {num(o.protection.all)}</small></b></Link>
          <div className="tile"><span>Accounts, servers and sites</span><b>{num(o.accounts)}</b></div><Link to={"/savings" + q(target)} className="tile"><span>Could be saved each month</span><b className={saving.length > 9 ? "long" : ""}>{saving || "–"}</b></Link>
        </div>

        {o.standards.length > 0 && <section className="panel c12"><div className="between"><h2>Global security standards</h2><Link to={"/standards" + q(target)}>All standards</Link></div>
          <div className="rings">{o.standards.map((s) => <Link key={s.id} to={`/standards/${s.id}${q(target)}`}><Ring score={s.score} label={s.name} /><strong>{s.name}</strong><span>{s.open ? `${s.open} of ${s.fine + s.open} parts have gaps` : "No gaps found"}</span></Link>)}</div>
          <p className="small">Only what a scan can check. These scores are not a certification.</p></section>}

        {days.length > 1 && <section className="panel c8"><div className="between"><h2>Open findings by day</h2><Legend /></div><Trend days={days} /><Numbers head={["Day", "Critical", "High", "Medium", "Low"]} rows={[...days].reverse().map((d) => [dayText(d.at, true), d.critical, d.high, d.medium, d.low])} /></section>}
        {days.length > 1 && weeks.length > 0 && <section className="panel c4"><div className="between"><h2>New and closed by week</h2><ul className="legend"><li><i className="w-new" />New</li><li><i className="w-closed" />Closed</li></ul></div><Weeks weeks={weeks} /><Numbers head={["Week of", "New", "Closed"]} rows={[...weeks].reverse().map((k) => [dayText(k.at, true), k.new, k.closed])} /></section>}

        <section className="panel c8"><div className="between"><h2>Fix these first</h2>{o.failed > o.first.length && <Link to={"/findings" + q(target)}>All findings</Link>}</div>
          {o.first.length ? <ul className="fixes">{o.first.map((c) => <li key={c.id}><Link to={`/findings/${c.id}${q(target)}`}><Sev level={c.severity} /><strong>{c.title}</strong><span>{num(c.open)} open</span></Link></li>)}</ul> : <p className="none">Nothing is open. Well done.</p>}</section>
        <section className="panel c4"><div className="between"><h2>Security setup</h2><Link to={"/protection" + q(target)}>What to turn on</Link></div>
          {o.protection.groups.length ? <ul className="areas">{o.protection.groups.map((g) => <Meter key={g.group} name={g.group} on={g.on} all={g.all} />)}</ul> : <p className="none">Scan a cloud account to see which protections are on.</p>}
          {o.protection.free > 0 && <p className="small">{count(o.protection.free, "missing protection is", "missing protections are")} free.</p>}</section>

        <section className="panel c8"><div className="between"><h2>Where the findings are</h2><Legend /></div>
          {o.worst.length ? <ul className="rows">{o.worst.map((w) => <li key={w.target_id + w.account}><Link to={"/findings" + q(String(w.target_id), { account: w.account })}>{w.account_name}</Link><LevelBar most={worst} label={w.account_name} levels={{ critical: w.critical, high: w.high, medium: w.medium, low: w.n - w.critical - w.high - w.medium }} /><b>{num(w.n)}</b></li>)}</ul> : <p className="none">Nothing is open.</p>}</section>
        <section className="panel c4"><div className="between"><h2>Found by your clouds</h2><Link to={"/alerts" + q(target)}>See all</Link></div>
          {busy.length ? <ul className="rows slim">{busy.map((s) => <li key={s.service}><Link to={"/alerts" + q(target, { service: s.service })}>{s.service}</Link><LevelBar most={most} label={s.service} levels={s.levels} /><b>{num(all(s.levels))}</b></li>)}</ul>
            : <p className="none">{o.services.length ? "None of the security services of your clouds is on." : "After the next scan you see here what GuardDuty, Defender for Cloud and similar services found."}</p>}</section>

        {o.platforms.length > 1 && <section className="panel c4"><h2>Score of each platform</h2><ul className="areas">{o.platforms.map((p) => <li key={p.id}><div><Link to={`/?target=${p.id}`}>{p.name}</Link><span>{p.score}</span></div><div className="bar" role="meter" aria-label={p.name} aria-valuemin={0} aria-valuemax={100} aria-valuenow={p.score}><i style={{ width: `${p.score}%` }} /></div><small className="small">{KINDS[p.kind]}</small></li>)}</ul></section>}
        <section className={"panel " + (o.platforms.length > 1 ? "c8" : "c12")}><h2>Areas</h2><p className="small">How many checks of each area have nothing open.</p><ul className="areas cols">{o.areas.map((a) => <Meter key={a.area} name={a.area} on={a.good} all={a.all} />)}</ul></section>
      </div>
    </Page>
  );
}
