import { useEffect, useState } from "react";
import { ago, type Connection, del, get, type Migration, type MigrationFull, post, type Run, took, when } from "../api";
import { Button, Confirm, Empty, Icon, Link, Loading, Notice, Page, Status, go, useCan, useData, useToast } from "../ui";

export function Migrations() {
  const can = useCan();
  const { data, error } = useData(() => get<Migration[]>("/migrations"), []);
  return (
    <Page title="Migrations" sub="Copy the tables and columns you choose from one database to another." actions={can && <Link to="/migrations/new" className="btn main"><Icon name="plus" />Set up a migration</Link>}>
      {error && <Notice>{error}</Notice>}
      {!data && !error && <Loading />}
      {data?.length === 0 && <Empty title="No migrations yet" action={can && <Link to="/migrations/new" className="btn main">Set up a migration</Link>}>Pick a source and a target, choose tables and columns, and run it as often as you like.</Empty>}
      {!!data?.length && <div className="scroll"><table className="list">
        <thead><tr><th>Name</th><th>From and to</th><th>Tables</th><th>Last run</th></tr></thead>
        <tbody>{data.map((m) => <tr key={m.id}><td><Link to={`/migrations/${m.id}`} className="strong">{m.name}</Link></td>
          <td><span className="ends"><b className="src">{m.source}</b><i /><b className="dst">{m.target}</b></span></td><td>{m.tables}</td>
          <td>{m.last_run ? <><Status value={m.last_run.status} /> <span className="small">{ago(m.last_run.created)}</span></> : "Not run yet"}</td></tr>)}</tbody>
      </table></div>}
    </Page>
  );
}

const LIVE = new Set(["queued", "running"]);

export function MigrationPage({ id }: { id: number }) {
  const can = useCan();
  const mig = useData(() => get<MigrationFull>(`/migrations/${id}`), [id]);
  const conns = useData(() => get<Connection[]>("/connections"), []);
  const [runs, setRuns] = useState<Run[] | null>(null);
  const [shown, setShown] = useState<number | null>(null);
  const [error, setError] = useState("");
  const [ask, setAsk] = useState<"run" | "drop" | null>(null);
  const [busy, setBusy] = useState(false);
  const toast = useToast();
  const load = () => get<Run[]>(`/migrations/${id}/runs`).then(setRuns, (e: Error) => setError(e.message));
  const live = !!runs?.some((r) => LIVE.has(r.status));
  useEffect(() => { load(); }, [id]);
  useEffect(() => {
    if (!live) return;
    const t = setInterval(load, 700);
    return () => clearInterval(t);
  }, [live]);
  if (mig.error) return <Empty title="This migration is gone" action={<Link to="/migrations" className="btn">See all migrations</Link>}>{mig.error}</Empty>;
  const name = (cid?: number) => conns.data?.find((c) => c.id === cid)?.name ?? "…";
  const m = mig.data;
  const wiped = m?.spec.tables.filter((t) => t.mode === "replace").map((t) => t.target || t.source) ?? [];
  const start = async () => {
    setBusy(true);
    setError("");
    try {
      const r = await post<{ id: number }>(`/migrations/${id}/run`);
      setShown(r.id);
      await load();
    } catch (e) {
      setError((e as Error).message);
    }
    setBusy(false);
  };
  const run = runs?.find((r) => r.id === shown) ?? runs?.[0];
  return (
    <Page title={m?.name ?? "…"} sub={m && <span className="ends"><b className="src">{name(m.source_id)}</b><i /><b className="dst">{name(m.target_id)}</b></span>} actions={<>
      {can && <Button kind="quiet" disabled={live} onClick={() => setAsk("drop")}>Delete</Button>}
      <Link to={`/migrations/${id}/edit`} className="btn">{can && <Icon name="edit" />}{can ? "Change mapping" : "See the mapping"}</Link>
      {!can ? null : live ? <Button icon="stop" onClick={async () => { await post(`/runs/${runs!.find((r) => LIVE.has(r.status))!.id}/stop`); toast("Stopping after the current batch"); }}>Stop</Button>
        : <Button kind="main" icon="play" busy={busy} onClick={() => (wiped.length ? setAsk("run") : start())}>Run now</Button>}
    </>}>
      {error && <Notice>{error}</Notice>}
      {!runs && !error && <Loading />}
      {runs?.length === 0 && <Empty title="Ready to run" action={null}>{m?.spec.tables.length} {m?.spec.tables.length === 1 ? "table is" : "tables are"} mapped. Progress for each table shows here once it runs.</Empty>}
      {run && (
        <section className="run">
          <header><Status value={run.status} /><span>{run.started ? `Started ${when(run.started)}, ${run.finished ? "took" : "running for"} ${took(run)}` : "Waiting to start"}</span></header>
          {run.error && <Notice tone={run.status === "failed" ? "bad" : "warn"}>{run.error}</Notice>}
          <ul>
            {run.tables.map((t, i) => {
              const part = t.status === "done" ? 1 : t.total ? Math.min(1, t.read / t.total) : 0;
              return (
                <li key={i}>
                  <div className="line"><strong>{t.source}</strong>{t.target !== t.source && <span>into {t.target}</span>}
                    <span className="num">{t.written.toLocaleString()}{t.total != null && t.status !== "done" ? ` of ${t.total.toLocaleString()}` : ""} rows</span><Status value={t.status} /></div>
                  <div className={"bar " + t.status + (t.status === "running" && t.total == null ? " unknown" : "")}><i style={{ width: `${part * 100}%` }} /></div>
                  {t.error && <p className="err">{t.error}</p>}
                </li>
              );
            })}
          </ul>
        </section>
      )}
      {runs && runs.length > 1 && <section><h2>Earlier runs</h2><div className="scroll"><table className="list tight">
        <thead><tr><th>Started</th><th>Result</th><th>Took</th><th>Rows</th></tr></thead>
        <tbody>{runs.map((r) => <tr key={r.id} className={r.id === run?.id ? "sel" : ""}><td><button className="linkish" onClick={() => setShown(r.id)}>{when(r.created)}</button></td><td><Status value={r.status} /></td><td>{took(r)}</td>
          <td>{r.tables.reduce((n, t) => n + t.written, 0).toLocaleString()}</td></tr>)}</tbody></table></div></section>}
      {ask === "run" && <Confirm title="Replace the rows in the target?" action="Replace and run" onClose={() => setAsk(null)} onYes={start}>
        <p>All existing rows in <strong>{wiped.join(", ")}</strong> on {name(m?.target_id)} are deleted and replaced by the source rows.</p></Confirm>}
      {ask === "drop" && <Confirm title={`Delete ${m?.name}?`} action="Delete migration" onClose={() => setAsk(null)} onYes={async () => { await del(`/migrations/${id}`); toast("Migration deleted"); go("/migrations"); }}>
        <p>The mapping and its run history are deleted. Data that was already copied stays where it is.</p></Confirm>}
    </Page>
  );
}
