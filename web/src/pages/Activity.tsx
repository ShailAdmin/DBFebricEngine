import { useEffect, useState } from "react";
import { get, took, when } from "../api";
import { Button, Link, Loading, Notice, Page, Segmented, Select, Status, useData } from "../ui";

type Day = { day: number; good: number; bad: number; rows: number; calls: number; errors: number };
type RunLine = { id: number; migration_id: number; name: string; status: string; created: number; started: number | null; finished: number | null; error: string | null; actor: string | null; origin: string; attempt: number; tables: number; rows: number };
type CallLine = { id: number; endpoint_id: number; at: number; status: number; ms: number; rows: number | null; key_name: string | null; client: string; error: string | null; method: string; path: string };

const date = (d: Day) => new Date(d.day * 1000).toLocaleDateString(undefined, { day: "numeric", month: "short", timeZone: "UTC" });
const many = (n: number, one: string, more = one + "s") => `${n.toLocaleString()} ${n === 1 ? one : more}`;

/** Two small charts on one row of days: migration runs, and API calls. */
export function Days() {
  const { data } = useData(() => get<Day[]>(`/activity/days?offset=${-new Date().getTimezoneOffset()}`), []);
  if (!data) return null;
  const runs = data.reduce((n, d) => n + d.good + d.bad, 0), failed = data.reduce((n, d) => n + d.bad, 0);
  const calls = data.reduce((n, d) => n + d.calls, 0), errors = data.reduce((n, d) => n + d.errors, 0);
  return (
    <div className="days">
      <Bars title="Migration runs" total={many(runs, "run")} bad={failed ? `${failed.toLocaleString()} with a problem` : ""} data={data} good={(d) => d.good} wrong={(d) => d.bad}
        says={(d) => `${many(d.good + d.bad, "run")}${d.bad ? `, ${d.bad} with a problem` : ""}, ${many(d.rows, "row")} written`} />
      <Bars title="API calls" total={many(calls, "call")} bad={errors ? `${errors.toLocaleString()} failed` : ""} data={data} good={(d) => d.calls - d.errors} wrong={(d) => d.errors}
        says={(d) => `${many(d.calls, "call")}${d.errors ? `, ${d.errors} failed` : ""}`} />
    </div>
  );
}

function Bars({ title, total, bad, data, good, wrong, says }: { title: string; total: string; bad: string; data: Day[]; good: (d: Day) => number; wrong: (d: Day) => number; says: (d: Day) => string }) {
  const [at, setAt] = useState<number | null>(null);
  const top = Math.max(1, ...data.map((d) => good(d) + wrong(d)));
  const d = at === null ? null : data[at];
  return (
    <figure className="bars">
      <figcaption><strong>{title}</strong><span>{d ? `${date(d)}: ${says(d)}` : <>{total} in 14 days{bad && <span className="status bad">{bad}</span>}</>}</span></figcaption>
      <div className="plot" onMouseLeave={() => setAt(null)}>
        {data.map((x, i) => (
          <button key={x.day} type="button" className={"day" + (i === at ? " on" : "")} aria-label={`${date(x)}: ${says(x)}`} onMouseEnter={() => setAt(i)} onFocus={() => setAt(i)} onBlur={() => setAt(null)}>
            {wrong(x) > 0 && <i className="wrong" style={{ height: `max(3px, ${(wrong(x) / top) * 100}%)` }} />}
            {good(x) > 0 && <i style={{ height: `max(3px, ${(good(x) / top) * 100}%)` }} />}
          </button>
        ))}
      </div>
      <div className="axis"><span>{date(data[0])}</span><span>Most in a day: {top.toLocaleString()}</span><span>Today</span></div>
    </figure>
  );
}

export function Activity() {
  const [what, setWhat] = useState<"runs" | "calls">(new URLSearchParams(location.search).has("calls") ? "calls" : "runs");
  return (
    <Page title="Activity" sub="Every migration run and API call, newest first.">
      <Days />
      <Segmented label="What to show" value={what} options={[["runs", "Migration runs"], ["calls", "API calls"]]} onChange={setWhat} />
      {what === "runs" ? <Runs /> : <Calls />}
    </Page>
  );
}

function useLines<T extends { id: number }>(path: string, only: string) {
  const [lines, setLines] = useState<T[] | null>(null);
  const [more, setMore] = useState(false);
  const [error, setError] = useState("");
  const load = async (before?: number) => {
    try {
      const next = await get<T[]>(`${path}?only=${only}${before ? `&before=${before}` : ""}`);
      setLines((old) => (before ? [...(old ?? []), ...next] : next));
      setMore(next.length === 50);
      setError("");
    } catch (e) {
      setError((e as Error).message);
    }
  };
  useEffect(() => { setLines(null); load(); }, [path, only]);
  const foot = <>{error && <Notice>{error}</Notice>}{!lines && !error && <Loading />}{more && lines && <div><Button onClick={() => load(lines[lines.length - 1].id)}>Show older</Button></div>}</>;
  return { lines, foot, reload: () => load() };
}

function Runs() {
  const [only, setOnly] = useState("");
  const { lines, foot, reload } = useLines<RunLine>("/activity/runs", only);
  return <>
    <div className="between"><Select aria-label="Which runs" value={only} options={[["", "All runs"], ["bad", "Runs with a problem"], ["live", "Running now"]]} onChange={(e) => setOnly(e.target.value)} /><Button kind="quiet" onClick={reload}>Refresh</Button></div>
    {lines?.length === 0 && <p className="none">{only ? "There are none." : "No migration has run yet."}</p>}
    {!!lines?.length && <div className="scroll"><table className="list tight"><thead><tr><th>Started</th><th>Migration</th><th>Result</th><th>Rows</th><th>Took</th><th>Started by</th><th>Problem</th></tr></thead>
      <tbody>{lines.map((r) => <tr key={r.id}><td>{when(r.created)}</td><td className="wrap"><Link to={`/migrations/${r.migration_id}`} className="strong">{r.name}</Link></td><td><Status value={r.status} /></td><td>{r.rows.toLocaleString()}</td><td>{took(r)}</td>
        <td>{r.origin === "manual" ? r.actor ?? "Unknown" : r.origin === "retry" ? `Schedule, try ${r.attempt}` : "Schedule"}</td><td className="wrap">{r.error}</td></tr>)}</tbody></table></div>}
    {foot}
  </>;
}

function Calls() {
  const [only, setOnly] = useState("");
  const { lines, foot, reload } = useLines<CallLine>("/activity/calls", only);
  return <>
    <div className="between"><Select aria-label="Which calls" value={only} options={[["", "All calls"], ["bad", "Failed calls"], ["refused", "Refused calls"]]} onChange={(e) => setOnly(e.target.value)} /><Button kind="quiet" onClick={reload}>Refresh</Button></div>
    {lines?.length === 0 && <p className="none">{only ? "There are none." : "Nobody has called an endpoint yet."}</p>}
    {!!lines?.length && <div className="scroll"><table className="list tight"><thead><tr><th>When</th><th>Endpoint</th><th>Answer</th><th>Records</th><th>Time</th><th>Key</th><th>From</th><th>Problem</th></tr></thead>
      <tbody>{lines.map((c) => <tr key={c.id}><td>{when(c.at)}</td><td className="wrap"><Link to={`/endpoints/${c.endpoint_id}`} className="strong path">{c.method} /api{c.path}</Link></td><td><span className={"status " + (c.status < 300 ? "good" : c.status < 500 ? "warn" : "bad")}>{c.status}</span></td>
        <td>{c.rows ?? ""}</td><td>{Math.round(c.ms)} ms</td><td>{c.key_name ?? "None"}</td><td>{c.client}</td><td className="wrap">{c.error}</td></tr>)}</tbody></table></div>}
    {foot}
  </>;
}
