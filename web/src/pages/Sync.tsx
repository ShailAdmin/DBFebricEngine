import { type FormEvent, useEffect, useState } from "react";
import { ago, del, get, type MigrationFull, put, type Sync, type SyncState } from "../api";
import { Button, Dialog, Field, Input, Link, Notice, useCan, useToast } from "../ui";

const WORDS: Record<SyncState, [string, string]> = { starting: ["Live sync is starting", "warn"], copying: ["Live sync, first copy", "warn"], watching: ["Live", "good"], failing: ["Live sync has a problem", "bad"], off: ["Off", "off"] };

export function SyncStatus({ state }: { state: SyncState }) {
  return <span className={`status ${WORDS[state][1]}`}>{WORDS[state][0]}</span>;
}

/** What a running live sync is doing. Asks again every second while the page is open. */
export function LivePanel({ id, first, onOff }: { id: number; first: Sync; onOff: () => void }) {
  const can = useCan();
  const [s, setS] = useState(first);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const toast = useToast();
  useEffect(() => {
    const t = setInterval(() => get<Sync>(`/migrations/${id}/sync`).then((x) => { setS(x); setError(""); if (!x.on) onOff(); }, (e: Error) => setError(e.message)), 1000);
    return () => clearInterval(t);
  }, [id]);
  const stop = async () => {
    setBusy(true);
    try {
      await del(`/migrations/${id}/sync`);
      toast("Live sync is off");
      onOff();
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  };
  const tables = Object.entries(s.tables);
  return (
    <section className="live">
      <header><SyncStatus state={s.state} /><span>Looks for changes every {s.seconds === 1 ? "second" : `${s.seconds} seconds`}. {s.deletes ? `Deleted rows are looked for every ${s.sweep === 1 ? "minute" : `${s.sweep} minutes`}.` : "Rows deleted in the source stay in the target."}</span>
        {can && <Button icon="stop" busy={busy} onClick={stop}>Turn off</Button>}</header>
      {s.error && <Notice>{s.error} The app keeps trying, and catches up by itself.</Notice>}
      {error && <Notice>{error}</Notice>}
      <dl className="figures">
        <div><dt>Last checked</dt><dd>{ago(s.last_ok)}</dd></div>
        <div><dt>Last change copied</dt><dd>{ago(s.last_change)}</dd></div>
        <div><dt>Rows written</dt><dd>{s.written.toLocaleString()}</dd></div>
        {s.deletes && <div><dt>Rows deleted</dt><dd>{s.deleted.toLocaleString()}</dd></div>}
      </dl>
      {tables.length > 0 && <div className="scroll"><table className="list tight"><thead><tr><th>Table</th><th>Written</th>{s.deletes && <th>Deleted</th>}<th>Last change</th></tr></thead>
        <tbody>{tables.map(([n, t]) => <tr key={n}><td className="wrap"><strong>{n}</strong>{t.note && <div className="small">{t.note}</div>}{t.whole && <div className="small">Read whole each time, because no column shows what changed.</div>}</td>
          <td>{(t.written + (t.copying ?? 0)).toLocaleString()}</td>{s.deletes && <td>{t.deleted.toLocaleString()}</td>}<td>{ago(t.last_change)}</td></tr>)}</tbody></table></div>}
      <p className="help">Turned on by {s.actor} {ago(s.started)}. It goes on by itself after a restart of the app.</p>
    </section>
  );
}

export function SyncDialog({ migration, onClose, onSaved }: { migration: MigrationFull; onClose: () => void; onSaved: () => void }) {
  const old = migration.sync;
  const [seconds, setSeconds] = useState(String(old?.seconds ?? 5));
  const [deletes, setDeletes] = useState(old?.deletes ?? false);
  const [sweep, setSweep] = useState(String(old?.sweep ?? 5));
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const toast = useToast();
  const tables = migration.spec.tables;
  const names = (list: typeof tables) => list.map((t) => t.source).join(", ");
  const wrong = tables.filter((t) => t.mode !== "upsert"), whole = tables.filter((t) => t.mode === "upsert" && !t.changed);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      await put(`/migrations/${migration.id}/sync`, { seconds: +seconds, deletes, sweep: +sweep });
      toast("Live sync is on");
      onSaved();
    } catch (x) {
      setError((x as Error).message);
      setBusy(false);
    }
  };
  return (
    <Dialog title="Live sync" onClose={onClose} foot={<><Button onClick={onClose}>Cancel</Button><Button kind="main" type="submit" form="sync" busy={busy} disabled={wrong.length > 0 || !!migration.schedule?.on}>Turn on live sync</Button></>}>
      <form id="sync" className="stack" onSubmit={submit}>
        <p>Keeps the target close behind the source. New and changed rows are copied within seconds, until you turn it off.</p>
        {migration.schedule?.on && <Notice tone="warn">Turn off the schedule of this migration first. A live sync takes its place.</Notice>}
        {wrong.length > 0 && <Notice tone="warn">Set {names(wrong)} to “Update or add” in <Link to={`/migrations/${migration.id}/edit`}>the mapping</Link> first, because rows are written again whenever they change.</Notice>}
        <Field label="Look for changes every (seconds)">{(id) => <Input id={id} type="number" min={1} max={3600} required value={seconds} onChange={(e) => setSeconds(e.target.value)} />}</Field>
        <label className="check"><input type="checkbox" checked={deletes} onChange={(e) => setDeletes(e.target.checked)} />Also delete rows from the target when they are gone from the source</label>
        {deletes && <>
          <Field label="Look for deleted rows every (minutes)" help="This compares the keys of all rows, so large tables take longer.">{(id) => <Input id={id} type="number" min={1} max={1440} required value={sweep} onChange={(e) => setSweep(e.target.value)} />}</Field>
          <Notice tone="warn">Every row in the target tables that is not in the source is deleted, also rows that something else put there.</Notice></>}
        {whole.length > 0 && <Notice tone="warn">{names(whole)}: no column shows what changed, so the whole table is read each time. This suits tables of up to 500,000 rows. For larger ones, choose “Only new or changed rows” in the mapping.</Notice>}
        {error && <Notice>{error}</Notice>}
      </form>
    </Dialog>
  );
}
