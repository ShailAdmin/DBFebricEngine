import { useEffect, useMemo, useRef, useState } from "react";
import {
  type Column, type Connection, get, type MapColumn, type MapTable, type MigrationFull, type MigrationSpec, NO_VALUE, OPS, type PlanRow, type Preview, post, put, type RowFilter,
  type SchemaInfo, type Table,
} from "../api";
import { Button, Dialog, Field, go, Icon, Input, Loading, Notice, Page, Select, setLeaveGuard, Threads, useCan, useData, useToast } from "../ui";
import { Changes, typeAfter } from "./Changes";

const RELATIONAL = new Set(["postgresql", "cockroachdb", "mysql", "mariadb", "mssql", "oracle", "sqlite", "db2"]);
const KINDS: [string, string][] = [
  ["integer", "Whole number"], ["decimal", "Exact decimal"], ["float", "Floating point"], ["boolean", "Yes or no"], ["string", "Short text"], ["text", "Long text"],
  ["date", "Date"], ["time", "Time"], ["datetime", "Date and time"], ["datetimetz", "Date and time with zone"], ["binary", "Binary"], ["json", "JSON"], ["uuid", "UUID"],
];
const MARKS = new Set(["integer", "decimal", "date", "datetime", "datetimetz"]);
const q = encodeURIComponent;
const same = (a: string, b: string) => a.toLowerCase() === b.toLowerCase();

export function autoMap(source: Column[], target: Column[] | null): MapColumn[] {
  if (!target) return source.map((c) => ({ source: c.name, target: c.name }));
  return source.flatMap((c) => {
    const hit = target.find((t) => t.name === c.name) ?? target.find((t) => same(t.name, c.name));
    return hit ? [{ source: c.name, target: hit.name }] : [];
  });
}

export function MigrationEditor({ id }: { id: number | null }) {
  const conns = useData(() => get<Connection[]>("/connections"), []);
  const saved = useData(() => (id ? get<MigrationFull>(`/migrations/${id}`) : Promise.resolve(null)), [id]);
  if (conns.error || saved.error) return <Notice>{conns.error ?? saved.error}</Notice>;
  if (!conns.data || (id && !saved.data)) return <Loading />;
  return <Editor conns={conns.data} saved={saved.data} />;
}

function Editor({ conns, saved }: { conns: Connection[]; saved: MigrationFull | null }) {
  const can = useCan();
  const asked = Number(new URLSearchParams(location.search).get("from")) || 0;
  const [name, setName] = useState(saved?.name ?? "");
  const [from, setFrom] = useState(saved?.source_id ?? asked);
  const [to, setTo] = useState(saved?.target_id ?? 0);
  const [spec, setSpec] = useState<MigrationSpec>(saved?.spec ?? { check: "count", tables: [] });
  const [open, setOpen] = useState<string | null>(saved?.spec.tables[0]?.source ?? null);
  const [find, setFind] = useState("");
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState<"" | "check" | "save">("");
  const [error, setError] = useState("");
  const [plan, setPlan] = useState<PlanRow[] | null>(null);
  const [preview, setPreview] = useState<(Preview & { table: string }) | null>(null);
  const toast = useToast();

  const src = useData(() => (from ? get<SchemaInfo>(`/connections/${from}/schemas`) : Promise.resolve(null)), [from]);
  const dst = useData(() => (to ? get<SchemaInfo>(`/connections/${to}/schemas`) : Promise.resolve(null)), [to]);
  const srcSchema = spec.source_schema ?? src.data?.default ?? src.data?.schemas[0] ?? "";
  const dstSchema = spec.target_schema ?? dst.data?.default ?? dst.data?.schemas[0] ?? "";
  const srcTables = useData(() => (from && src.data ? get<Table[]>(`/connections/${from}/tables?schema=${q(srcSchema)}`) : Promise.resolve(null)), [from, srcSchema, !!src.data]);
  const dstTables = useData(() => (to && dst.data ? get<Table[]>(`/connections/${to}/tables?schema=${q(dstSchema)}`) : Promise.resolve(null)), [to, dstSchema, !!dst.data]);

  useEffect(() => {
    setLeaveGuard(dirty ? () => window.confirm("Leave without saving your changes?") : null);
    const stop = (e: BeforeUnloadEvent) => { if (dirty) e.preventDefault(); };
    window.addEventListener("beforeunload", stop);
    return () => { window.removeEventListener("beforeunload", stop); setLeaveGuard(null); };
  }, [dirty]);

  const change = (next: MigrationSpec) => { setSpec(next); setDirty(true); };
  const update = (source: string, patch: Partial<MapTable>) => change({ ...spec, tables: spec.tables.map((t) => (t.source === source ? { ...t, ...patch } : t)) });
  const picked = new Set(spec.tables.map((t) => t.source));
  const toggle = (names: string[], on: boolean) => {
    const rest = spec.tables.filter((t) => !names.includes(t.source));
    const add: MapTable[] = names.map((n) => spec.tables.find((t) => t.source === n)
      ?? { source: n, target: dstTables.data?.find((t) => same(t.name, n))?.name ?? n, mode: "append", keys: [], filters: [], columns: null });
    change({ ...spec, tables: on ? [...rest, ...add] : rest });
    if (on && names.length === 1) setOpen(names[0]);
    if (!on && open && names.includes(open)) setOpen(rest[0]?.source ?? null);
  };
  const label = (cid: number) => conns.find((c) => c.id === cid)?.name ?? "";
  const body = () => ({ name: name.trim() || `${label(from)} to ${label(to)}`, source_id: from, target_id: to, spec: { ...spec, source_schema: srcSchema, target_schema: dstSchema } });
  const act = async (what: "check" | "save") => {
    setBusy(what);
    setError("");
    try {
      if (what === "check") setPlan(await post<PlanRow[]>("/migrations/check", body()));
      else {
        const m = saved ? await put<MigrationFull>(`/migrations/${saved.id}`, body()) : await post<MigrationFull>("/migrations", body());
        setLeaveGuard(null);
        toast("Migration saved");
        go(`/migrations/${m.id}`);
        return;
      }
    } catch (e) {
      setError((e as Error).message);
    }
    setBusy("");
  };
  const look = async (table: string) => {
    setError("");
    try {
      setPreview({ table, ...(await post<Preview>("/migrations/preview", { ...body(), table })) });
    } catch (e) {
      setError((e as Error).message);
      window.scrollTo({ top: 0, behavior: "smooth" });
    }
  };
  const relational = [from, to].every((i) => RELATIONAL.has(conns.find((c) => c.id === i)?.driver ?? ""));
  const options = (none: string): [string, string][] => [["0", none], ...conns.map((c): [string, string] => [String(c.id), `${c.name} (${c.engine_label})`])];
  const all = (srcTables.data ?? []).filter((t) => t.name.toLowerCase().includes(find.toLowerCase()));
  const current = spec.tables.find((t) => t.source === open);
  const ready = from > 0 && to > 0 && spec.tables.length > 0;
  const problems = plan?.filter((p) => p.problems.length).length ?? 0;
  return (
    <Page title={!can ? saved?.name ?? "Migration" : saved ? `Change ${saved.name}` : "Set up a migration"} actions={can && <>
      <Button disabled={!ready} busy={busy === "check"} onClick={() => act("check")}>Check the plan</Button>
      <Button kind="main" disabled={!ready} busy={busy === "save"} onClick={() => act("save")}>Save migration</Button>
    </>}>
      {error && <Notice>{error}</Notice>}
      <fieldset className="route" disabled={!can}>
        <div className="end src">
          <Field label="Copy from">{(f) => <Select id={f} value={String(from)} options={options("Choose the source")} onChange={(e) => { setFrom(+e.target.value); setOpen(null); change({ ...spec, source_schema: undefined, tables: [] }); }} />}</Field>
          {!!src.data && src.data.schemas.length > 1 && <Field label="Schema">{(f) => <Select id={f} value={srcSchema} options={src.data!.schemas.map((s) => [s, s])} onChange={(e) => { setOpen(null); change({ ...spec, source_schema: e.target.value, tables: [] }); }} />}</Field>}
        </div>
        <div className="end dst">
          <Field label="Copy into">{(f) => <Select id={f} value={String(to)} options={options("Choose the target")} onChange={(e) => { setTo(+e.target.value); change({ ...spec, target_schema: undefined, tables: spec.tables.map((t) => ({ ...t, columns: null, target: t.source, keys: [] })) }); }} />}</Field>
          {!!dst.data && dst.data.schemas.length > 1 && <Field label="Schema">{(f) => <Select id={f} value={dstSchema} options={dst.data!.schemas.map((s) => [s, s])} onChange={(e) => change({ ...spec, target_schema: e.target.value, tables: spec.tables.map((t) => ({ ...t, columns: null })) })} />}</Field>}
        </div>
        <Field label="Name">{(f) => <Input id={f} value={name} maxLength={80} placeholder={from && to ? `${label(from)} to ${label(to)}` : "Name this migration"} onChange={(e) => { setName(e.target.value); setDirty(true); }} />}</Field>
        <Field label="After each run">{(f) => <Select id={f} value={spec.check ?? "none"} options={[["none", "Do not check"], ["count", "Compare row counts"], ["values", "Compare every value"]]} onChange={(e) => change({ ...spec, check: e.target.value as MigrationSpec["check"] })} />}</Field>
        {(relational || spec.structure) && <Field label="Indexes and foreign keys">{(f) => <Select id={f} value={spec.structure ? "copy" : "no"} options={[["no", "Do not copy"], ["copy", "Copy the missing ones"]]} onChange={(e) => change({ ...spec, structure: e.target.value === "copy" })} />}</Field>}
      </fieldset>
      {conns.length === 0 && <Notice tone="info">Connect at least one database first.</Notice>}
      {src.error && <Notice>Source: {src.error}</Notice>}
      {dst.error && <Notice>Target: {dst.error}</Notice>}
      {dst.data && !dst.data.transactional && <Notice tone="info">This target cannot undo a half-finished load. If a run fails, rows written before the failure stay there.</Notice>}
      {from > 0 && to > 0 && src.data && dst.data && (
        <div className="browse">
          <aside className="tables">
            <Input type="search" aria-label="Find a table" placeholder="Find a table" value={find} onChange={(e) => setFind(e.target.value)} />
            {srcTables.error && <Notice>{srcTables.error}</Notice>}
            {!srcTables.data && !srcTables.error && <Loading />}
            {all.length > 0 && <label className="check all"><input type="checkbox" disabled={!can} checked={all.every((t) => picked.has(t.name))} ref={(el) => { if (el) el.indeterminate = all.some((t) => picked.has(t.name)) && !all.every((t) => picked.has(t.name)); }}
              onChange={(e) => toggle(all.map((t) => t.name), e.target.checked)} />{spec.tables.length} of {srcTables.data!.length} tables selected</label>}
            <ul>{all.map((t) => <li key={t.name} className="pick">
              <input type="checkbox" aria-label={`Copy ${t.name}`} disabled={!can} checked={picked.has(t.name)} onChange={(e) => toggle([t.name], e.target.checked)} />
              <button className={open === t.name ? "on" : ""} onClick={() => (picked.has(t.name) ? setOpen(t.name) : can && toggle([t.name], true))}>{t.name}{t.kind === "view" && <span className="tag">View</span>}</button></li>)}</ul>
          </aside>
          {current && dstTables.data
            ? <fieldset disabled={!can}><Mapping key={current.source} table={current} from={from} to={to} srcSchema={srcSchema} dstSchema={dstSchema} targets={dstTables.data} onPreview={can ? () => look(current.source) : null} onChange={(p) => can && update(current.source, p)} /></fieldset>
            : <section className="tableview"><p className="none">Tick the tables you want to copy. Select one to choose its columns.</p></section>}
        </div>
      )}
      {preview && <Dialog title={`First rows of ${preview.table}`} wide onClose={() => setPreview(null)} foot={<Button onClick={() => setPreview(null)}>Close</Button>}>
        {!preview.after.length && <p className="none">No row in this table matches the conditions.</p>}
        {preview.after.length > 0 && <div className="scroll"><table className="list tight sample"><thead><tr>{preview.target.map((n, i) => <th key={n}>{n}{preview.changed[i] && <span className="tag">Changed</span>}</th>)}</tr></thead>
          <tbody>{preview.after.map((r, y) => <tr key={y}>{r.map((v, x) => <td key={x}>{v === null ? <i>empty</i> : v}{preview.changed[x] && <div className="was">was {preview.before[y][x] ?? "empty"}</div>}</td>)}</tr>)}</tbody></table></div>}
        <p className="help">Nothing was written. These are the rows as the target would get them.</p></Dialog>}
      {plan && <Dialog title={problems ? `${problems} ${problems === 1 ? "table needs" : "tables need"} a change` : "The plan works"} wide onClose={() => setPlan(null)} foot={<><Button onClick={() => setPlan(null)}>Close</Button>{!problems && <Button kind="main" onClick={() => { setPlan(null); act("save"); }}>Save migration</Button>}</>}>
        <ul className="plan">{plan.map((p) => <li key={p.source}>
          <div><strong>{p.source}</strong> into <strong>{p.target}</strong><span className="small"> {p.creates ? "a new table" : "an existing table"}, {p.columns} {p.columns === 1 ? "column" : "columns"}</span>
            {p.problems.length ? <span className="status bad">Needs a change</span> : p.warnings.length ? <span className="status warn">Worth a look</span> : <span className="status good">Ready</span>}</div>
          {p.problems.map((x) => <p key={x} className="err">{x}</p>)}{p.warnings.map((x) => <p key={x} className="hint">{x}</p>)}</li>)}</ul>
      </Dialog>}
    </Page>
  );
}

function Mapping({ table, from, to, srcSchema, dstSchema, targets, onChange, onPreview }: {
  table: MapTable; from: number; to: number; srcSchema: string; dstSchema: string; targets: Table[]; onChange: (p: Partial<MapTable>) => void; onPreview: (() => void) | null;
}) {
  const [name, setName] = useState(table.target);
  const existing = targets.find((t) => same(t.name, table.target.trim()));
  const src = useData(() => get<Column[]>(`/connections/${from}/columns?schema=${q(srcSchema)}&table=${q(table.source)}`), []);
  const dst = useData(() => (existing ? get<Column[]>(`/connections/${to}/columns?schema=${q(dstSchema)}&table=${q(existing.name)}`) : Promise.resolve(null)), [existing?.name]);
  const [drag, setDrag] = useState<{ from: string; x: number; y: number } | null>(null);
  const [over, setOver] = useState<string | null>(null);
  const box = useRef<HTMLDivElement>(null);
  const settled = !dst.loading || !existing;
  const dstCols = existing ? dst.data : null;
  const cols = useMemo(() => table.columns ?? (src.data && settled ? autoMap(src.data, dstCols) : []), [table.columns, src.data, dstCols, settled]);

  const latest = useRef(cols);
  latest.current = cols;

  const rename = () => {
    const next = name.trim() || table.source;
    setName(next);
    if (next !== table.target) onChange({ target: next, columns: null, keys: [] });
  };
  if (src.error || dst.error) return <section className="tableview"><Notice>{src.error ?? dst.error}</Notice></section>;
  if (!src.data || !settled || (existing && !dst.data)) return <section className="tableview"><Loading what="Reading columns" /></section>;

  const byName = (n: string) => src.data!.find((c) => c.name === n);
  const set = (next: MapColumn[]) => onChange({ columns: next, keys: table.keys.filter((k) => next.some((c) => c.target === k)) });
  const mapOf = (n: string) => cols.find((c) => c.source === n);
  const order = new Map(src.data.map((c, i) => [c.name, i]));
  const join = (source: string, target: string) => {
    const rest = cols.filter((c) => c.source !== source && c.target !== target);
    set([...rest, { source, target, change: cols.find((c) => c.source === source)?.change }].sort((a, b) => order.get(a.source)! - order.get(b.source)!));
  };
  const drop = (source: string) => set(cols.filter((c) => c.source !== source));
  const edit = (source: string, patch: Partial<MapColumn>) => set(cols.map((c) => (c.source === source ? { ...c, ...patch } : c)));
  // Two edits can follow each other within one event, so they build on the latest list.
  const onEdit = (source: string, patch: Partial<MapColumn>) => { latest.current = latest.current.map((c) => (c.source === source ? { ...c, ...patch } : c)); set(latest.current); };
  const start = (e: React.PointerEvent, source: string) => {
    if (!existing) return;
    e.preventDefault();
    const at = (ev: PointerEvent) => (document.elementFromPoint(ev.clientX, ev.clientY)?.closest("[data-target]") as HTMLElement | null)?.dataset.target ?? null;
    const move = (ev: PointerEvent) => { setDrag({ from: `s:${source}`, x: ev.clientX, y: ev.clientY }); setOver(at(ev)); };
    const up = (ev: PointerEvent) => {
      const hit = at(ev);
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      setDrag(null);
      setOver(null);
      if (hit) join(source, hit);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  };
  const lines = cols.map((c) => ({ from: `s:${c.source}`, to: `t:${c.target}` }));
  return (
    <section className="tableview">
      <div className="settings">
        <Field label="Write to table" help={existing ? "This table already exists. Its columns are kept as they are." : "This table does not exist yet. The first run creates it."}>
          {(f) => <><Input id={f} list={f + "l"} value={name} onChange={(e) => setName(e.target.value)} onBlur={rename} onKeyDown={(e) => e.key === "Enter" && rename()} />
            <datalist id={f + "l"}>{targets.filter((t) => t.kind === "table").map((t) => <option key={t.name} value={t.name} />)}</datalist></>}
        </Field>
        <Field label="Rows already in the target" help={{ append: "New rows are added. Nothing is changed or removed.", replace: "Every row in the target table is deleted first.", upsert: "Rows with the same key are updated. The others are added." }[table.mode]}>
          {(f) => <Select id={f} value={table.mode} options={[["append", "Keep them and add"], ["upsert", "Update or add"], ["replace", "Replace them all"]]} onChange={(e) => {
            const mode = e.target.value as MapTable["mode"];
            const keys = mode === "upsert" && !table.keys.length ? cols.filter((c) => (dstCols ? dstCols.find((d) => d.name === c.target)?.pk : byName(c.source)?.pk)).map((c) => c.target) : table.keys;
            onChange({ mode, keys, ...(mode === "replace" ? { changed: undefined } : {}) });
          }} />}
        </Field>
      </div>
      {table.mode === "upsert" && <div className="keys" role="group" aria-label="Match rows by"><span>Match rows by</span>{cols.map((c) => <label key={c.target} className="check"><input type="checkbox" checked={table.keys.includes(c.target)}
        onChange={() => onChange({ keys: table.keys.includes(c.target) ? table.keys.filter((k) => k !== c.target) : [...table.keys, c.target] })} />{c.target}</label>)}</div>}

      <div className={"loom threads" + (drag ? " dragging" : "")} ref={box}>
        <div className="col src">
          <header><label className="check"><input type="checkbox" checked={cols.length === src.data.length} ref={(el) => { if (el) el.indeterminate = cols.length > 0 && cols.length < src.data!.length; }}
            onChange={(e) => set(e.target.checked ? autoMap(src.data!, dstCols) : [])} /><strong>{table.source}</strong></label><span>{cols.length} of {src.data.length} columns</span></header>
          <ul>{src.data.map((c) => {
            const m = mapOf(c.name);
            return (
              <li key={c.name} className={m ? "" : "off"} data-end={`s:${c.name}`}>
                <input type="checkbox" aria-label={`Copy ${c.name}`} checked={!!m} onChange={() => {
                  if (m) return drop(c.name);
                  const free = dstCols ? dstCols.find((d) => same(d.name, c.name) && !cols.some((x) => x.target === d.name)) ?? dstCols.find((d) => !cols.some((x) => x.target === d.name)) : { name: c.name };
                  if (free) join(c.name, free.name);
                }} />
                <span className="name">{c.name}{c.pk && <Icon name="key" />}</span><span className="type">{c.label}</span>
                {existing ? <span className="knob" title="Drag to a target column" onPointerDown={(e) => start(e, c.name)} /> : <span className="knob still" />}
              </li>
            );
          })}</ul>
        </div>
        <div className="col dst">
          <header><strong>{existing?.name ?? table.target}</strong><span>{existing ? "existing table" : "new table"}</span></header>
          {dstCols ? (
            <ul>{dstCols.map((d) => {
              const m = cols.find((c) => c.target === d.name);
              return (
                <li key={d.name} data-end={`t:${d.name}`} data-target={d.name} className={(m ? "" : "off") + (over === d.name ? " over" : "")}>
                  <span className="knob" /><span className="name">{d.name}{d.pk && <Icon name="key" />}</span><span className="type">{d.label}</span>
                  <Select aria-label={`Source for ${d.name}`} value={m?.source ?? ""} options={[["", d.nullable || d.auto ? "Nothing" : "Nothing (needs a value)"], ...src.data!.map((c): [string, string] => [c.name, c.name])]}
                    onChange={(e) => (e.target.value ? join(e.target.value, d.name) : m && drop(m.source))} />
                </li>
              );
            })}</ul>
          ) : (
            <ul>{src.data.map((c) => {
              const m = mapOf(c.name);
              if (!m) return <li key={c.name} className="gap" aria-hidden="true" />;
              const usual = typeAfter(c.type, m.change);
              const t = m.type ?? usual;
              return (
                <li key={c.name} data-end={`t:${m.target}`}>
                  <span className="knob still" />
                  <Input aria-label={`Name for ${c.name} in the target`} value={m.target} onChange={(e) => edit(c.name, { target: e.target.value })} onBlur={(e) => !e.target.value.trim() && edit(c.name, { target: c.name })} />
                  <Select aria-label={`Type of ${m.target}`} value={t.kind} options={KINDS} onChange={(e) => edit(c.name, { type: e.target.value === usual.kind ? undefined : { kind: e.target.value, ...(e.target.value === "string" ? { length: 255 } : e.target.value === "decimal" ? { precision: 18, scale: 2 } : {}) } })} />
                  {t.kind === "string" && <Input className="size" type="number" min={1} aria-label={`Longest text in ${m.target}`} title="Longest text, in characters" value={t.length ?? 255} onChange={(e) => edit(c.name, { type: { kind: "string", length: Math.max(1, +e.target.value) } })} />}
                  {t.kind === "decimal" && <><Input className="size" type="number" min={1} max={38} aria-label={`Digits in ${m.target}`} title="Digits in total" value={t.precision ?? ""} placeholder="any" onChange={(e) => edit(c.name, { type: { kind: "decimal", precision: +e.target.value || null, scale: t.scale ?? 0 } })} />
                    <Input className="size" type="number" min={0} max={30} aria-label={`Decimal places in ${m.target}`} title="Digits after the point" value={t.scale ?? ""} placeholder="any" onChange={(e) => edit(c.name, { type: { kind: "decimal", precision: t.precision ?? 18, scale: +e.target.value } })} /></>}
                </li>
              );
            })}</ul>
          )}
        </div>
        <Threads lines={lines} loose={drag} />
      </div>
      {existing && <p className="small">Drag from a dot on the left to a column on the right, or use the lists on the right.</p>}

      <div className="between tight"><h3>Changes to values</h3>{onPreview && <Button disabled={!cols.length} onClick={onPreview}>Preview rows</Button>}</div>
      <Changes columns={src.data} mapped={cols} onEdit={onEdit} />
      <h3>Which rows to copy</h3>
      <div className="settings">
        <Field label="Each run copies" help={table.changed ? `The first run copies everything. Later runs copy rows whose ${table.changed} is higher than last time. Rows deleted in the source stay in the target.` : undefined}>
          {(f) => <Select id={f} value={table.changed ? "changed" : "all"} options={[["all", "All rows"], ["changed", "Only new or changed rows"]]} onChange={(e) => {
            const pick = src.data!.filter((c) => MARKS.has(c.type.kind) && !(table.mode === "append" && c.type.kind === "date"));
            const best = table.mode === "append" ? pick.find((c) => c.pk) : pick.find((c) => /upd|modif|chang/i.test(c.name));
            onChange({ changed: e.target.value === "all" ? undefined : (best ?? pick[0])?.name, ...(e.target.value !== "all" && table.mode === "replace" ? { mode: "upsert", keys: cols.filter((c) => (dstCols ? dstCols.find((d) => d.name === c.target)?.pk : byName(c.source)?.pk)).map((c) => c.target) } : {}) });
          }} />}
        </Field>
        {table.changed && <Field label="Column that shows what changed" help={table.mode === "append" ? "An ID that goes up with every new row." : "A date and time that is set whenever a row is added or updated."}>
          {(f) => <Select id={f} value={table.changed} options={src.data!.filter((c) => MARKS.has(c.type.kind)).map((c) => [c.name, c.name])} onChange={(e) => onChange({ changed: e.target.value })} />}</Field>}
      </div>
      {!src.data.some((c) => MARKS.has(c.type.kind)) && <p className="small">This table has no number or date column that could show what changed.</p>}
      {table.changed && table.mode === "append" && <p className="small">Updated rows are not copied again, because rows in the target are only added to. Choose “Update or add” above to keep them up to date.</p>}
      <h3>Conditions</h3>
      <Filters columns={src.data} value={table.filters} onChange={(filters) => onChange({ filters })} />
    </section>
  );
}

export function Filters({ columns, value, onChange, params }: { columns: Column[]; value: RowFilter[]; onChange: (f: RowFilter[]) => void; params?: boolean }) {
  const set = (i: number, patch: Partial<RowFilter>) => onChange(value.map((f, j) => (j === i ? { ...f, ...patch } : f)));
  return (
    <div className="filters">
      {value.map((f, i) => (
        <div key={i} className="filter">
          <Select aria-label="Column" value={f.column} options={columns.map((c) => [c.name, c.name])} onChange={(e) => set(i, { column: e.target.value })} />
          <Select aria-label="Comparison" value={f.op} options={OPS} onChange={(e) => set(i, { op: e.target.value })} />
          {!NO_VALUE.has(f.op) && params && <Select aria-label="Where the value comes from" value={f.param !== undefined ? "param" : "fixed"} options={[["param", "from the request:"], ["fixed", "a fixed value:"]]}
            onChange={(e) => set(i, e.target.value === "param" ? { param: f.column.toLowerCase().replace(/\W+/g, "_"), value: undefined } : { param: undefined, value: "" })} />}
          {!NO_VALUE.has(f.op) && <Input aria-label={f.param !== undefined ? "Parameter name" : "Value"} placeholder={f.param !== undefined ? "parameter name" : f.op === "in" ? "a, b, c" : "value"} value={f.param ?? f.value ?? ""}
            onChange={(e) => set(i, f.param !== undefined ? { param: e.target.value } : { value: e.target.value })} />}
          <button type="button" className="plain" aria-label="Remove this condition" onClick={() => onChange(value.filter((_, j) => j !== i))}><Icon name="close" /></button>
        </div>
      ))}
      <Button icon="plus" disabled={!columns.length} onClick={() => onChange([...value, params ? { column: columns[0].name, op: "eq", param: columns[0].name.toLowerCase().replace(/\W+/g, "_") } : { column: columns[0].name, op: "eq", value: "" }])}>Add a condition</Button>
    </div>
  );
}
