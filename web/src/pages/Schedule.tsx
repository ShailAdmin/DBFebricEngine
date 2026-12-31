import { type FormEvent, useState } from "react";
import { type MigrationFull, put, type Schedule } from "../api";
import { Button, Dialog, Field, Input, Notice, Segmented, Select, useToast } from "../ui";

const DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const EVERY: [string, string][] = [["5", "5 minutes"], ["15", "15 minutes"], ["30", "30 minutes"], ["60", "hour"], ["120", "2 hours"], ["240", "4 hours"], ["360", "6 hours"], ["720", "12 hours"]];

export function says(s: Schedule): string {
  if (s.kind === "interval") return `Every ${EVERY.find(([m]) => +m === s.minutes)?.[1] ?? `${s.minutes} minutes`}`;
  const days = s.days!.length === 7 ? "Every day" : s.days!.join() === "0,1,2,3,4" ? "Monday to Friday" : s.days!.map((d) => DAYS[d]).join(", ");
  return `${days} at ${s.times!.join(", ")}`;
}

export function ScheduleDialog({ migration, onClose, onSaved }: { migration: MigrationFull; onClose: () => void; onSaved: () => void }) {
  const here = Intl.DateTimeFormat().resolvedOptions().timeZone;
  const old = migration.schedule;
  const [s, setS] = useState<Schedule>({ kind: "times", minutes: 60, days: [0, 1, 2, 3, 4, 5, 6], times: ["02:00"], zone: here, retries: 2, wait: 10, ...old, on: old?.on ?? true });
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const toast = useToast();
  const set = (patch: Partial<Schedule>) => setS((x) => ({ ...x, ...patch }));
  const zones = Array.from(new Set([s.zone, here, "UTC", ...Intl.supportedValuesOf("timeZone")]));
  const tables = migration.spec.tables;
  const names = (list: typeof tables) => list.map((t) => t.target || t.source).join(", ");
  const doubled = tables.filter((t) => t.mode === "append" && !t.changed), wiped = tables.filter((t) => t.mode === "replace");
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    try {
      await put(`/migrations/${migration.id}/schedule`, s);
      toast(s.on ? "Schedule saved" : "Schedule turned off");
      onSaved();
    } catch (x) {
      setError((x as Error).message);
      setBusy(false);
    }
  };
  return (
    <Dialog title="Schedule" onClose={onClose} foot={<><Button onClick={onClose}>Cancel</Button><Button kind="main" type="submit" form="schedule" busy={busy}>Save schedule</Button></>}>
      <form id="schedule" className="stack" onSubmit={submit}>
        <label className="check"><input type="checkbox" checked={s.on} onChange={(e) => set({ on: e.target.checked })} />Run this migration by itself</label>
        {s.on && <>
          <Segmented label="How often" value={s.kind} onChange={(kind) => set({ kind })} options={[["times", "At set times"], ["interval", "Every so often"]]} />
          {s.kind === "interval"
            ? <Field label="Run every">{(id) => <Select id={id} value={String(s.minutes)} options={EVERY} onChange={(e) => set({ minutes: +e.target.value })} />}</Field>
            : <>
              <div className="days" role="group" aria-label="Days">{DAYS.map((d, i) => <label key={d} className="check"><input type="checkbox" checked={s.days!.includes(i)}
                onChange={() => set({ days: s.days!.includes(i) ? s.days!.filter((x) => x !== i) : [...s.days!, i].sort() })} />{d}</label>)}</div>
              <div className="times">{s.times!.map((t, i) => <span key={i} className="pick"><Input type="time" required aria-label={`Time ${i + 1}`} value={t} onChange={(e) => set({ times: s.times!.map((x, n) => (n === i ? e.target.value : x)) })} />
                {s.times!.length > 1 && <Button kind="quiet" aria-label={`Remove time ${i + 1}`} onClick={() => set({ times: s.times!.filter((_, n) => n !== i) })}>Remove</Button>}</span>)}
                <Button icon="plus" onClick={() => set({ times: [...s.times!, "12:00"] })}>Add a time</Button></div>
            </>}
          <Field label="Time zone">{(id) => <Select id={id} value={s.zone} options={zones.map((z) => [z, z.replace(/_/g, " ")])} onChange={(e) => set({ zone: e.target.value })} />}</Field>
          <div className="grid">
            <Field label="After a failure">{(id) => <Select id={id} value={String(s.retries)} options={[["0", "Do not try again"], ["1", "Try once more"], ["2", "Try 2 more times"], ["3", "Try 3 more times"], ["5", "Try 5 more times"]]} onChange={(e) => set({ retries: +e.target.value })} />}</Field>
            {s.retries > 0 && <Field label="Wait before each try">{(id) => <Select id={id} value={String(s.wait)} options={[["1", "1 minute"], ["5", "5 minutes"], ["10", "10 minutes"], ["30", "30 minutes"], ["60", "1 hour"]]} onChange={(e) => set({ wait: +e.target.value })} />}</Field>}
          </div>
          <p className="help">Only the tables that failed are tried again. A run missed while the app was off starts as soon as it is back.</p>
          {doubled.length > 0 && <Notice tone="warn">Every run copies all rows of {names(doubled)} again and adds them to what is there. In the mapping, choose to copy only new or changed rows, or “Update or add”.</Notice>}
          {wiped.length > 0 && <Notice tone="warn">Every run deletes the rows in {names(wiped)} and replaces them, without asking first.</Notice>}
        </>}
        {error && <Notice>{error}</Notice>}
      </form>
    </Dialog>
  );
}
