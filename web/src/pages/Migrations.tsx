import { useEffect, useState } from "react";
import { ago, type Connection, del, get, type Migration, type MigrationFull, post, type Run, took, when } from "../api";
import { Button, Confirm, Empty, Icon, Link, Loading, Notice, Page, Status, go, useCan, useData, useToast } from "../ui";
import { LivePanel, SyncDialog, SyncStatus } from "./Sync";
import { says, ScheduleDialog } from "./Schedule";

export function Migrations() {
  const can = useCan();
  const { data, error } = useData(() => get<Migration[]>("/migrations"), []);
  return (
    <Page title="Migrations" sub="Copy the tables and columns you choose from one database to another." actions={can && <Link to="/migrations/new" className="btn main"><Icon name="plus" />Set up a migration</Link>}>
      {error && <Notice>{error}</Notice>}
      {!data && !error && <Loading />}
      {data?.length === 0 && <Empty title="No migrations yet" action={can && <Link to="/migrations/new" className="btn main">Set up a migration</Link>}>Pick a source and a target, choose tables and columns, and run it as often as you like.</Empty>}
      {!!data?.length && <div className="scroll"><table className="list">
        <thead><tr><th>Name</th><th>From and to</th><th>Tables</th><th>Last run</th><th>Next run</th></tr></thead>
        <tbody>{data.map((m) => <tr key={m.id}><td><Link to={`/migrations/${m.id}`} className="strong">{m.name}</Link></td>
          <td><span className="ends"><b className="src">{m.source}</b><i /><b className="dst">{m.target}</b></span></td><td>{m.tables}</td>
          <td>{m.sync ? <SyncStatus state={m.sync} /> : m.last_run ? <><Status value={m.last_run.status} /> <span className="small">{ago(m.last_run.created)}</span></> : "Not run yet"}</td><td>{m.sync ? "Runs all the time" : m.retry_at ? `Trying again ${when(m.retry_at)}` : m.next_run ? when(m.next_run) : "Not scheduled"}</td></tr>)}</tbody>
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
  const [ask, setAsk] = useState<"run" | "drop" | "schedule" | "over" | "sync" | null>(null);
  const [busy, setBusy] = useState(false);
  const toast = useToast();
  const load = () => get<Run[]>(`/migrations/${id}/runs`).then((next) => setRuns((old) => { if (old?.length && next[0]?.id !== old[0].id) setShown(null); return next; }), (e: Error) => setError(e.message));
  const live = !!runs?.some((r) => LIVE.has(r.status));
  useEffect(() => { load(); }, [id]);
  useEffect(() => {
    if (!live) return;
    const t = setInterval(load, 700);
    return () => clearInterval(t);
  }, [live]);
  const timed = !!mig.data?.schedule?.on;
  useEffect(() => { // notice runs that the schedule starts while this page is open
    if (!timed || live) return;
    const t = setInterval(() => { load(); mig.reload(); }, 15000);
    return () => clearInterval(t);
  }, [timed, live]);
  useEffect(() => { if (runs && !live) mig.reload(); }, [live]);
  if (mig.error) return <Empty title="This migration is gone" action={<Link to="/migrations" className="btn">See all migrations</Link>}>{mig.error}</Empty>;
  const name = (cid?: number) => conns.data?.find((c) => c.id === cid)?.name ?? "…";
  const m = mig.data;
  const syncing = !!m?.sync?.on;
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
      {can && <Button kind="quiet" disabled={live || syncing} onClick={() => setAsk("drop")}>Delete</Button>}
      {can && <Button kind="quiet" onClick={async () => { try { const c = await post<MigrationFull>(`/migrations/${id}/copy`); toast("Copy made. It has no schedule yet."); go(`/migrations/${c.id}/edit`); } catch (e) { setError((e as Error).message); } }}>Duplicate</Button>}
      <Link to={`/migrations/${id}/edit`} className="btn">{can && !syncing && <Icon name="edit" />}{can && !syncing ? "Change mapping" : "See the mapping"}</Link>
      {!can ? null : live ? <Button icon="stop" onClick={async () => { await post(`/runs/${runs!.find((r) => LIVE.has(r.status))!.id}/stop`); toast("Stopping after the current batch"); }}>Stop</Button>
        : syncing ? null : <Button kind="main" icon="play" busy={busy} onClick={() => (wiped.length ? setAsk("run") : start())}>Run now</Button>}
    </>}>
      {error && <Notice>{error}</Notice>}
      {m?.sync?.on && <LivePanel id={id} first={m.sync} onOff={() => { mig.reload(); load(); }} />}
      {m && !syncing && <section className="plate">
        <Icon name="clock" /><div><strong>{m.schedule?.on ? says(m.schedule) : "Runs only when someone presses Run now"}</strong>
          <span>{m.retry_at ? `The last run failed. Trying again at ${when(m.retry_at)}.` : m.next_run ? `Next run ${when(m.next_run)} your time.` : ""}</span></div>
        {can && <Button onClick={() => setAsk("schedule")}>{m.schedule?.on ? "Change schedule" : "Set a schedule"}</Button>}
        {can && <Button disabled={live} onClick={() => setAsk("sync")}>Turn on live sync</Button>}
      </section>}
      {!runs && !error && <Loading />}
      {runs?.length === 0 && !syncing && <Empty title="Ready to run" action={null}>{m?.spec.tables.length} {m?.spec.tables.length === 1 ? "table is" : "tables are"} mapped. Progress for each table shows here once it runs.</Empty>}
      {run && (
        <section className="run">
          <header><Status value={run.status} /><span>{run.started ? `Started ${when(run.started)}, ${run.finished ? "took" : "running for"} ${took(run)}` : "Waiting to start"}{run.origin === "manual" ? run.actor && `. Started by ${run.actor}` : run.origin === "schedule" ? ". Started by the schedule" : `. Try number ${run.attempt} after a failure`}</span></header>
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
                  {t.note && <p className="hint">{t.note}</p>}
                  {!!t.structure?.made.length && <p className="checked">Created {t.structure.made.join("; ")}.</p>}
                  {t.structure?.left.map((x) => <p key={x} className="hint">{x}</p>)}
                  {t.status === "checking" && !!t.checked && <p className="hint">{t.checked.toLocaleString()} rows compared</p>}
                  {t.check && <p className={t.check.ok ? "checked" : "err"}>{t.check.text}</p>}
                  {!!t.check?.examples?.length && <ul className="examples">{t.check.examples.map((x) => <li key={x}>{x}</li>)}</ul>}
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
      {!!m?.marks.length && <section className="marks"><h2>Copied so far</h2><p className="none">The next run copies rows above these values.</p><div className="scroll"><table className="list tight">
        <thead><tr><th>Table</th><th>Column</th><th>Up to</th></tr></thead>
        <tbody>{m.marks.map((k) => <tr key={k.source}><td>{k.source}</td><td>{m.spec.tables.find((t) => t.source === k.source)?.changed ?? "Not used any more"}</td><td>{k.value?.replace("T", " ").slice(0, 19) ?? "Nothing yet"}</td></tr>)}</tbody></table></div>
        {can && <Button disabled={live || syncing} onClick={() => setAsk("over")}>Copy everything again</Button>}</section>}
      {ask === "schedule" && m && <ScheduleDialog migration={m} onClose={() => setAsk(null)} onSaved={() => { setAsk(null); mig.reload(); }} />}
      {ask === "sync" && m && <SyncDialog migration={m} onClose={() => setAsk(null)} onSaved={() => { setAsk(null); mig.reload(); }} />}
      {ask === "over" && <Confirm title="Copy everything again?" action="Forget what was copied" onClose={() => setAsk(null)} onYes={async () => { await post(`/migrations/${id}/start-over`); toast("The next run copies every row"); mig.reload(); }}>
        <p>The next run copies all rows, not only the changed ones. Tables set to “Keep them and add” would then get the same rows twice.</p></Confirm>}
      {ask === "run" && <Confirm title="Replace the rows in the target?" action="Replace and run" onClose={() => setAsk(null)} onYes={start}>
        <p>All existing rows in <strong>{wiped.join(", ")}</strong> on {name(m?.target_id)} are deleted and replaced by the source rows.</p></Confirm>}
      {ask === "drop" && <Confirm title={`Delete ${m?.name}?`} action="Delete migration" onClose={() => setAsk(null)} onYes={async () => { await del(`/migrations/${id}`); toast("Migration deleted"); go("/migrations"); }}>
        <p>The mapping and its run history are deleted. Data that was already copied stays where it is.</p></Confirm>}
    </Page>
  );
}
