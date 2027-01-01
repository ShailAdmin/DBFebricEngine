import { useEffect, useMemo, useState } from "react";
import { BASE, type Action, type Call, type Column, type Connection, del, type EndpointFull, type EndpointRow, type EndpointSpec, type FieldValue, get, type Param, post, put, type SchemaInfo, type Table, when } from "../api";
import { Button, Confirm, Copy, Empty, Field, go, Icon, Input, Link, Loading, Notice, Page, Segmented, Select, setLeaveGuard, useCan, useData, useToast } from "../ui";
import { Filters } from "./MigrationEditor";

const q = encodeURIComponent;

export function Endpoints() {
  const can = useCan();
  const { data, error } = useData(() => get<EndpointRow[]>("/endpoints"), []);
  return (
    <Page title="API endpoints" sub="Each one reads or changes one database and answers with the payload you define." actions={can && <Link to="/endpoints/new" className="btn main"><Icon name="plus" />Create an endpoint</Link>}>
      {error && <Notice>{error}</Notice>}
      {!data && !error && <Loading />}
      {data?.length === 0 && <Empty title="No endpoints yet" action={can && <Link to="/endpoints/new" className="btn main">Create an endpoint</Link>}>Choose a table or write a query, name the fields, and other applications can call it.</Empty>}
      {!!data?.length && <div className="scroll"><table className="list">
        <thead><tr><th>Address</th><th>Name</th><th>What it does</th><th>Access</th><th>Last 24 hours</th></tr></thead>
        <tbody>{data.map((e) => <tr key={e.id}><td><Link to={`/endpoints/${e.id}`} className="strong path">{e.method} /api{e.path}</Link></td><td>{e.name}</td><td className="wrap">{DOES[e.action]} {e.reads} in {e.connection}</td>
          <td>{!e.enabled ? <span className="status off">Turned off</span> : e.public ? "Anyone" : "Needs a key"}</td><td>{e.calls.toLocaleString()} {e.calls === 1 ? "call" : "calls"}{e.errors > 0 && <> <span className="status bad">{e.errors} failed</span></>}</td></tr>)}</tbody>
      </table></div>}
    </Page>
  );
}

const DOES: Record<Action, string> = { read: "Reads", add: "Adds to", change: "Updates", delete: "Deletes from" };
const METHODS: Record<Action, string[]> = { read: ["GET", "POST"], add: ["POST", "PUT"], change: ["PATCH", "PUT", "POST"], delete: ["DELETE", "POST"] };
const paramName = (c: string) => c.toLowerCase().replace(/\W+/g, "_").replace(/^(\d)/, "_$1") || "value";
const PAYLOAD = `{
  "status": "success",
  "count": "{{count}}",
  "data": "{{data}}"
}`;
const blank: EndpointSpec = { mode: "table", fields: [], filters: [], params: [], order: [], result: "list", limit: 100, max_limit: 1000, payload: JSON.parse(PAYLOAD) };
const VARS: [string, string][] = [["{{data}}", "the records"], ["{{count}}", "records in this answer"], ["{{total}}", "all matching records"], ["{{has_more}}", "true if there are more"], ["{{limit}}", "page size"], ["{{offset}}", "records skipped"], ["{{now}}", "current time"], ["{{params.name}}", "a value from the request"]];
const WRITTEN = `{
  "status": "success",
  "count": "{{count}}",
  "data": "{{data}}"
}`;
const DELETED = `{
  "status": "success",
  "count": "{{count}}"
}`;
const STARTS: Record<Action, string> = { read: PAYLOAD, add: WRITTEN, change: WRITTEN, delete: DELETED };
const VARS_WRITE: [string, string][] = [["{{data}}", "the values that were saved"], ["{{count}}", "records added, updated or deleted"], ["{{now}}", "current time"], ["{{params.name}}", "a value from the request"]];
const TYPE_OF: Record<string, string> = { integer: "integer", decimal: "number", float: "number", boolean: "boolean", date: "date", datetime: "datetime", datetimetz: "datetime", json: "json" };

export function EndpointEditor({ id }: { id: number | null }) {
  const conns = useData(() => get<Connection[]>("/connections"), []);
  const saved = useData(() => (id ? get<EndpointFull>(`/endpoints/${id}`) : Promise.resolve(null)), [id]);
  if (saved.error) return <Empty title="This endpoint is gone" action={<Link to="/endpoints" className="btn">See all endpoints</Link>}>{saved.error}</Empty>;
  if (conns.error) return <Notice>{conns.error}</Notice>;
  if (!conns.data || (id && !saved.data)) return <Loading />;
  return <Editor conns={conns.data} saved={saved.data} />;
}

function Editor({ conns, saved }: { conns: Connection[]; saved: EndpointFull | null }) {
  const can = useCan();
  const [name, setName] = useState(saved?.name ?? "");
  const [method, setMethod] = useState(saved?.method ?? "GET");
  const [path, setPath] = useState(saved?.path ?? "/");
  const [cid, setCid] = useState(saved?.connection_id ?? (Number(new URLSearchParams(location.search).get("db")) || 0));
  const [enabled, setEnabled] = useState(saved ? !!saved.enabled : true);
  const [spec, setSpec] = useState<EndpointSpec>({ ...blank, ...saved?.spec });
  const [payload, setPayload] = useState(saved ? (saved.spec.payload == null ? "" : JSON.stringify(saved.spec.payload, null, 2)) : PAYLOAD);
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [drop, setDrop] = useState(false);
  const toast = useToast();
  const action = spec.action ?? "read";

  const info = useData(() => (cid ? get<SchemaInfo>(`/connections/${cid}/schemas`) : Promise.resolve(null)), [cid]);
  const schema = spec.schema ?? info.data?.default ?? info.data?.schemas[0] ?? "";
  const tables = useData(() => (cid && info.data ? get<Table[]>(`/connections/${cid}/tables?schema=${q(schema)}`) : Promise.resolve(null)), [cid, schema, !!info.data]);
  const cols = useData(() => (cid && info.data && spec.table ? get<Column[]>(`/connections/${cid}/columns?schema=${q(schema)}&table=${q(spec.table)}`) : Promise.resolve(null)), [cid, schema, spec.table, !!info.data]);

  useEffect(() => {
    setLeaveGuard(dirty ? () => window.confirm("Leave without saving your changes?") : null);
    const stop = (e: BeforeUnloadEvent) => { if (dirty) e.preventDefault(); };
    window.addEventListener("beforeunload", stop);
    return () => { window.removeEventListener("beforeunload", stop); setLeaveGuard(null); };
  }, [dirty]);

  const change = (patch: Partial<EndpointSpec>) => { setSpec((s) => ({ ...s, ...patch })); setDirty(true); };
  // A newly chosen table starts with every column, which is easier to trim than to build up.
  useEffect(() => {
    if (!cols.data || cols.loading) return;
    if (action === "read") { if (spec.mode === "table" && !spec.fields.length) setSpec((s) => ({ ...s, fields: cols.data!.map((c) => ({ column: c.name })) })); return; }
    const own = cols.data.filter((c) => c.pk);
    setSpec((s) => ({ ...s, values: action !== "delete" && !s.values?.length ? fill(cols.data!, action) : s.values,
      filters: action !== "add" && !s.filters.length ? own.map((c) => ({ column: c.name, op: "eq", param: paramName(c.name) })) : s.filters }));
  }, [cols.data]);

  // Parameters follow from where they are used, so they are never declared twice.
  const params = useMemo<Param[]>(() => {
    const inPath = [...path.matchAll(/\{(\w+)\}/g)].map((m) => m[1]);
    const found = new Map<string, Partial<Param>>(inPath.map((n) => [n, { required: true }]));
    if (action !== "read") {
      const kindOf = (n: string) => cols.data?.find((c) => c.name === n);
      if (action !== "add") for (const f of spec.filters) if (f.param) found.set(f.param, { type: ["contains", "starts_with", "in"].includes(f.op) ? "text" : TYPE_OF[kindOf(f.column)?.type.kind ?? ""] ?? "text", required: true });
      if (action !== "delete") for (const v of spec.values ?? []) if (v.param) { const c = kindOf(v.column); if (!found.has(v.param) || inPath.includes(v.param)) found.set(v.param, { type: TYPE_OF[c?.type.kind ?? ""] ?? "text", required: inPath.includes(v.param) || action === "add" && !!c && !c.nullable && !c.auto }); }
    } else if (spec.mode === "table") {
      for (const f of spec.filters) if (f.param) {
        const kind = cols.data?.find((c) => c.name === f.column)?.type.kind ?? "";
        const type = ["contains", "starts_with", "in"].includes(f.op) ? "text" : TYPE_OF[kind] ?? "text";
        found.set(f.param, { type, ...found.get(f.param) });
      }
    } else {
      const bare = (spec.sql ?? "").replace(/'(?:[^']|'')*'|--[^\n]*|\/\*[\s\S]*?\*\//g, " ");
      // No lookbehind here: Safari before 16.4 can't read one, and then the whole app stays blank.
      for (const m of bare.matchAll(/(^|[^:\w]):([A-Za-z_]\w*)/g)) if (!found.has(m[2])) found.set(m[2], {});
    }
    return [...found].map(([n, d]) => ({ name: n, type: "text", ...d, ...spec.params.find((p) => p.name === n), ...(inPath.includes(n) ? { required: true } : {}) }));
  }, [path, spec, action, cols.data]);
  const finds = new Set(action === "add" ? [] : spec.filters.map((f) => f.param).filter(Boolean));
  // Changing what an endpoint does keeps the table, and starts the rest from something that works.
  const act = (next: Action) => {
    const own = columnsOf.filter((c) => c.pk);
    setMethod(METHODS[next][0]);
    if (Object.values(STARTS).includes(payload) || !payload.trim()) setPayload(STARTS[next]);
    const keyed = own.length ? own.map((c) => ({ column: c.name, op: "eq", param: paramName(c.name) })) : [];
    change({ action: next === "read" ? undefined : next, mode: next === "read" ? spec.mode : "table", params: [], public: next === "read" ? spec.public : undefined, most: next === "read" ? undefined : 1,
      filters: next === "read" || next === "add" ? [] : keyed, values: next === "add" || next === "change" ? fill(columnsOf, next) : undefined, result: "list", order: [] });
  };
  const setParam = (n: string, patch: Partial<Param>) => change({ params: params.map((p) => (p.name === n ? { ...p, ...patch } : p)) });

  let payloadError = "";
  let parsed: unknown = null;
  if (payload.trim()) try { parsed = JSON.parse(payload); } catch (e) { payloadError = (e as Error).message; }
  const body = () => ({ name: name.trim() || `${method} ${path}`, method, path: path.trim(), connection_id: cid, enabled, spec: { ...spec, schema, params, payload: parsed } });
  const save = async () => {
    setBusy(true);
    setError("");
    try {
      const e = saved ? await put<EndpointFull>(`/endpoints/${saved.id}`, body()) : await post<EndpointFull>("/endpoints", body());
      setDirty(false);
      setLeaveGuard(null);
      toast(saved ? "Changes saved" : "Endpoint created");
      if (!saved) go(`/endpoints/${e.id}`, true);
    } catch (e) {
      setError((e as Error).message);
      window.scrollTo({ top: 0, behavior: "smooth" });
    }
    setBusy(false);
  };
  const columnsOf = cols.data ?? [];
  const field = (n: string) => spec.fields.find((f) => f.column === n);
  const setField = (n: string, patch: { name?: string }) => change({ fields: spec.fields.map((f) => (f.column === n ? { ...f, ...patch } : f)) });
  return (
    <Page title={saved ? saved.name : "Create an endpoint"} actions={can && <>
      {saved && <Button kind="quiet" onClick={() => setDrop(true)}>Delete</Button>}
      {saved && <Button kind="quiet" disabled={dirty} onClick={async () => { try { const e = await post<EndpointFull>(`/endpoints/${saved.id}/copy`); toast("Copy made. It is turned off until you turn it on."); go(`/endpoints/${e.id}`); } catch (e) { setError((e as Error).message); } }}>Duplicate</Button>}
      <Button kind="main" busy={busy} disabled={!cid || !!payloadError || (!!saved && !dirty)} onClick={save}>{saved ? "Save changes" : "Create endpoint"}</Button></>}>
      {error && <Notice>{error}</Notice>}
      <div className="split">
        <fieldset className="form" disabled={!can}>
          <section className="panel">
            <h2>What it does</h2>
            <Segmented label="What the endpoint does" value={action} options={[["read", "Read records"], ["add", "Add records"], ["change", "Update records"], ["delete", "Delete records"]]} onChange={(a) => a !== action && act(a)} />
          </section>
          <section className="panel">
            <h2>Address</h2>
            <div className="address"><Select aria-label="Method" value={method} options={METHODS[action].map((m) => [m, m])} onChange={(e) => { setMethod(e.target.value); setDirty(true); }} /><span>/api</span>
              <Input aria-label="Path" placeholder="/customers/{id}" value={path} onChange={(e) => { setPath(e.target.value); setDirty(true); }} /></div>
            <p className="help">Put changing parts in braces, such as /customers/{"{id}"}.</p>
            <div className="grid">
              <Field label="Name">{(f) => <Input id={f} value={name} maxLength={80} placeholder="Customer list" onChange={(e) => { setName(e.target.value); setDirty(true); }} />}</Field>
              <Field label="Who can call it" help={action === "read" ? undefined : "An endpoint that changes data always needs a key that is allowed to call it."}>{(f) => action !== "read" ? <Select id={f} value="key" disabled options={[["key", "Only with an API key"]]} /> : <Select id={f} value={spec.public ? "public" : "key"} options={[["key", "Only with an API key"], ["public", "Anyone who can reach this server"]]} onChange={(e) => change({ public: e.target.value === "public" })} />}</Field>
              <Field label="Description" help="Shown to developers on the API documentation page." wide>{(f) => <textarea id={f} className="input" rows={2} maxLength={2000} value={spec.about ?? ""} onChange={(e) => change({ about: e.target.value || undefined })} />}</Field>
              <label className="check wide"><input type="checkbox" checked={enabled} onChange={(e) => { setEnabled(e.target.checked); setDirty(true); }} />Answer calls to this endpoint</label>
            </div>
          </section>

          <section className="panel">
            <h2>Data</h2>
            <div className="grid">
              <Field label="Database">{(f) => <Select id={f} value={String(cid)} options={[["0", "Choose a database"], ...conns.map((c): [string, string] => [String(c.id), `${c.name} (${c.engine_label})`])]}
                onChange={(e) => { setCid(+e.target.value); change({ schema: undefined, table: undefined, fields: [], values: [], filters: [], order: [] }); }} />}</Field>
              {!!info.data && info.data.schemas.length > 1 && spec.mode === "table" && <Field label="Schema">{(f) => <Select id={f} value={schema} options={info.data!.schemas.map((s) => [s, s])} onChange={(e) => change({ schema: e.target.value, table: undefined, fields: [], values: [], filters: [], order: [] })} />}</Field>}
            </div>
            {info.error && <Notice>{info.error}</Notice>}
            {cid > 0 && info.loading && <Loading what="Opening the database" />}
            {action === "read" && info.data?.sql && <Segmented label="How to read" value={spec.mode} options={[["table", "Read a table"], ["sql", "Write a SQL query"]]} onChange={(mode) => change({ mode, fields: [] })} />}
            {info.data && spec.mode === "table" && <>
              <Field label="Table">{(f) => <Select id={f} value={spec.table ?? ""} options={[["", tables.loading ? "Loading…" : "Choose a table"], ...(tables.data ?? []).map((t): [string, string] => [t.name, t.name])]}
                onChange={(e) => change({ table: e.target.value || undefined, fields: [], values: [], filters: [], order: [] })} />}</Field>
              {tables.error && <Notice>{tables.error}</Notice>}
              {cols.error && <Notice>{cols.error}</Notice>}
              {spec.table && cols.loading && <Loading what="Reading columns" />}
              {spec.table && cols.data && action !== "read" && <>
                {action !== "add" && <><h3>Which record to {action === "change" ? "update" : "delete"}</h3>
                  <p className="help">All of these have to match. Every condition that uses the request is required, so a call can never touch the whole table by accident.</p>
                  <Filters params columns={columnsOf} value={spec.filters} onChange={(filters) => change({ filters })} /></>}
                {action !== "delete" && <><h3>{action === "add" ? "Columns to fill" : "Columns to update"}</h3>
                  <p className="help">{action === "add" ? "A column that is not sent gets the table's own default." : "A column that is not sent keeps its value."}</p>
                  <Values columns={action === "change" ? columnsOf.filter((c) => !c.pk) : columnsOf} value={spec.values ?? []} taken={finds as Set<string>} onChange={(values) => change({ values })} /></>}
                <div className="grid"><Field label={action === "add" ? "Most records in one call" : `Most records one call can ${action === "change" ? "update" : "delete"}`} help={action === "add" ? "Above 1, callers can also send a JSON list of records." : "If more records match, nothing is changed and the call is refused."}>{(f) => <Input id={f} type="number" min={1} max={1000} value={spec.most ?? ""} onChange={(e) => change({ most: +e.target.value || undefined })} />}</Field></div>
              </>}
              {spec.table && cols.data && action === "read" && <>
                <h3>Fields in the response</h3>
                <p className="help">Rename a field, or use dots to group fields. For example, address.city goes inside address.</p>
                <ul className="fields">{columnsOf.map((c) => { const f = field(c.name); return (
                  <li key={c.name} className={f ? "" : "off"}><label className="check"><input type="checkbox" checked={!!f} onChange={() => change({ fields: f ? spec.fields.filter((x) => x.column !== c.name) : columnsOf.filter((x) => x.name === c.name || field(x.name)).map((x) => field(x.name) ?? { column: x.name }) })} />{c.name}<span className="type">{c.label}</span></label>
                    {f && <Input aria-label={`Name of ${c.name} in the response`} placeholder={c.name} value={f.name ?? ""} onChange={(e) => setField(c.name, { name: e.target.value || undefined })} />}</li>); })}</ul>
                <h3>Which records</h3>
                <Filters params columns={columnsOf} value={spec.filters} onChange={(filters) => change({ filters })} />
              </>}
            </>}
            {info.data && spec.mode === "sql" && <SqlBox cid={cid} spec={spec} params={params} change={change} />}
          </section>

          {params.length > 0 && <section className="panel">
            <h2>Values from the request</h2>
            <p className="help">{["POST", "PUT", "PATCH"].includes(method) ? "Callers send these in a JSON body or in the address." : "Callers send these in the address."}</p>
            <div className="scroll"><table className="list tight params"><thead><tr><th>Name</th><th>Type</th><th>Required</th><th>If not sent</th><th>Description</th></tr></thead>
              <tbody>{params.map((p) => { const fixed = path.includes(`{${p.name}}`); return <tr key={p.name}><td className="strong">{p.name}</td>
                <td><Select aria-label={`Type of ${p.name}`} value={p.type} options={[["text", "Text"], ["integer", "Whole number"], ["number", "Number"], ["boolean", "Yes or no"], ["date", "Date"], ["datetime", "Date and time"], ["json", "Any JSON"]]} onChange={(e) => setParam(p.name, { type: e.target.value })} /></td>
                <td><input type="checkbox" aria-label={`${p.name} is required`} checked={!!p.required} disabled={fixed || finds.has(p.name)} onChange={(e) => setParam(p.name, { required: e.target.checked })} /></td>
                <td>{p.required ? <span className="small">{fixed ? "Part of the address" : "The call is refused"}</span> : <Input aria-label={`Default for ${p.name}`} placeholder={action === "add" ? "table default" : action !== "read" ? "stays as it is" : spec.mode === "sql" ? "NULL" : "condition is skipped"} value={p.default ?? ""} onChange={(e) => setParam(p.name, { default: e.target.value || undefined })} />}</td>
                <td><Input aria-label={`Description of ${p.name}`} maxLength={200} value={p.about ?? ""} onChange={(e) => setParam(p.name, { about: e.target.value || undefined })} /></td></tr>; })}</tbody></table></div>
          </section>}

          <section className="panel">
            <h2>Response payload</h2>
            {action === "read" && <Segmented label="What the endpoint returns" value={spec.result} options={[["list", "A list of records"], ["one", "One record"]]} onChange={(result) => change({ result })} />}
            {action === "add" ? null : spec.result === "one" || action !== "read" ? <Field label="Message when nothing matches" help="Sent with status 404.">{(f) => <Input id={f} placeholder="No matching record was found." value={spec.not_found ?? ""} onChange={(e) => change({ not_found: e.target.value || undefined })} />}</Field>
              : <div className="grid">
                <Field label="Records per call" help="Callers can change this with ?limit= and page with ?offset=.">{(f) => <Input id={f} type="number" min={1} max={10000} value={spec.limit ?? ""} onChange={(e) => change({ limit: +e.target.value || undefined })} />}</Field>
                <Field label="Most a caller can ask for">{(f) => <Input id={f} type="number" min={1} max={10000} value={spec.max_limit ?? ""} onChange={(e) => change({ max_limit: +e.target.value || undefined })} />}</Field>
                {spec.mode === "table" && info.data?.sort && columnsOf.length > 0 && <Field label="Sort by" wide>{(f) => <div className="pair"><Select id={f} value={spec.order[0]?.column ?? ""} options={[["", "The table's own order"], ...columnsOf.map((c): [string, string] => [c.name, c.name])]}
                  onChange={(e) => change({ order: e.target.value ? [{ column: e.target.value, desc: spec.order[0]?.desc ?? false }] : [] })} />
                  {spec.order[0] && <Select aria-label="Direction" value={spec.order[0].desc ? "d" : "a"} options={[["a", "Lowest first"], ["d", "Highest first"]]} onChange={(e) => change({ order: [{ ...spec.order[0], desc: e.target.value === "d" }] })} />}</div>}</Field>}
              </div>}
            <Field label="Shape of the response" help="Any JSON you like. Leave it empty to return the data alone.">{(f) => <textarea id={f} className="input code" rows={Math.min(18, Math.max(6, payload.split("\n").length + 1))} spellCheck={false} value={payload} onChange={(e) => { setPayload(e.target.value); setDirty(true); }} />}</Field>
            {payloadError && <Notice>This is not valid JSON yet: {payloadError}</Notice>}
            <dl className="vars">{(action === "read" ? VARS : VARS_WRITE).map(([v, d]) => <div key={v}><dt><code>"{v}"</code></dt><dd>{d}</dd></div>)}</dl>
          </section>
        </fieldset>
        <TryIt ready={cid > 0 && !payloadError} body={body} params={params} method={method} path={path} open={!!spec.public} action={action} />
      </div>
      {saved && <Calls id={saved.id} />}
      {drop && <Confirm title={`Delete ${saved!.name}?`} action="Delete endpoint" onClose={() => setDrop(false)} onYes={async () => { await del(`/endpoints/${saved!.id}`); toast("Endpoint deleted"); setLeaveGuard(null); go("/endpoints"); }}>
        <p>Applications that call {saved!.method} /api{saved!.path} get a 404 from now on.</p></Confirm>}
    </Page>
  );
}

function fill(columns: Column[], action: Action): FieldValue[] {
  return columns.filter((c) => !c.auto && (action === "add" || !c.pk)).map((c) => ({ column: c.name, param: action === "change" && columns.some((k) => k.pk && paramName(k.name) === paramName(c.name)) ? `new_${paramName(c.name)}` : paramName(c.name) }));
}

function Values({ columns, value, taken, onChange }: { columns: Column[]; value: FieldValue[]; taken: Set<string>; onChange: (v: FieldValue[]) => void }) {
  const of = (n: string) => value.find((v) => v.column === n);
  const start = (c: Column): FieldValue => ({ column: c.name, param: taken.has(paramName(c.name)) ? `new_${paramName(c.name)}` : paramName(c.name) });
  const set = (n: string, v: FieldValue) => onChange(value.map((x) => (x.column === n ? v : x)));
  return <ul className="fields">{columns.map((c) => { const v = of(c.name); const from = !v ? "" : v.now ? "now" : v.param !== undefined ? "param" : "fixed"; return (
    <li key={c.name} className={v ? "" : "off"}><label className="check"><input type="checkbox" checked={!!v} onChange={() => onChange(v ? value.filter((x) => x !== v) : columns.filter((x) => x.name === c.name || of(x.name)).map((x) => of(x.name) ?? start(x)))} />{c.name}<span className="type">{c.label}</span></label>
      {v && <div className="pair"><Select aria-label={`Where ${c.name} comes from`} value={from} options={[["param", "sent as"], ["fixed", "always"], ...(["date", "datetime", "datetimetz"].includes(c.type.kind) || from === "now" ? [["now", "the current time"] as [string, string]] : [])]}
        onChange={(e) => set(c.name, e.target.value === "param" ? start(c) : e.target.value === "now" ? { column: c.name, now: true } : { column: c.name, value: "" })} />
        {from !== "now" && <Input aria-label={from === "param" ? `Name of ${c.name} in the request` : `Value of ${c.name}`} value={(from === "param" ? v.param : v.value) ?? ""} onChange={(e) => set(c.name, from === "param" ? { column: c.name, param: e.target.value } : { column: c.name, value: e.target.value })} />}</div>}</li>); })}</ul>;
}

function SqlBox({ cid, spec, params, change }: { cid: number; spec: EndpointSpec; params: Param[]; change: (p: Partial<EndpointSpec>) => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const read = async () => {
    setBusy(true);
    setError("");
    try {
      const names = await post<string[]>("/endpoints/sql-columns", { connection_id: cid, sql: spec.sql ?? "", params });
      change({ fields: names.map((n) => spec.fields.find((f) => f.column === n) ?? { column: n }) });
    } catch (e) {
      setError((e as Error).message);
    }
    setBusy(false);
  };
  return <>
    <Field label="Query" help="One SELECT statement. Use :name for a value from the request, for example WHERE city = :city.">{(f) => <textarea id={f} className="input code" rows={8} spellCheck={false} placeholder={"SELECT c.name, SUM(o.total) AS spent\nFROM customers c JOIN orders o ON o.customer_id = c.id\nWHERE c.city = :city\nGROUP BY c.name"} value={spec.sql ?? ""} onChange={(e) => change({ sql: e.target.value })} />}</Field>
    <div><Button busy={busy} disabled={!spec.sql?.trim()} onClick={read}>Read the columns</Button></div>
    {error && <Notice>{error}</Notice>}
    {spec.fields.length > 0 ? <><h3>Fields in the response</h3><ul className="fields">{spec.fields.map((x) => <li key={x.column}><span>{x.column}</span><Input aria-label={`Name of ${x.column} in the response`} placeholder={x.column} value={x.name ?? ""} onChange={(e) => change({ fields: spec.fields.map((y) => (y === x ? { ...y, name: e.target.value || undefined } : y)) })} /></li>)}</ul>
      <button type="button" className="linkish" onClick={() => change({ fields: [] })}>Return every column as it is</button></> : <p className="help">Every column of the query is returned under its own name. Read the columns to rename them.</p>}
  </>;
}

type Reply = { status: number; ms: number; count: number; body: unknown };
function TryIt({ ready, body, params, method, path, open, action }: { ready: boolean; body: () => object; params: Param[]; method: string; path: string; open: boolean; action: Action }) {
  const can = useCan();
  const [values, setValues] = useState<Record<string, string>>({});
  const [reply, setReply] = useState<Reply | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [sure, setSure] = useState(false);
  const send = async () => {
    setSure(false);
    setBusy(true);
    setError("");
    try {
      setReply(await post<Reply>("/endpoints/try", { ...body(), values }));
    } catch (e) {
      setReply(null);
      setError((e as Error).message);
    }
    setBusy(false);
  };
  const quote = (s: string) => `'${s.replace(/'/g, "'\\''")}'`;
  const inPath = (n: string) => path.includes(`{${n}}`);
  const rest = params.filter((p) => !inPath(p.name) && values[p.name]);
  const inBody = ["POST", "PUT", "PATCH"].includes(method);
  const url = location.origin + BASE + "/api" + path.replace(/\{(\w+)\}/g, (_, n) => q(values[n] || n)) + (!inBody && rest.length ? "?" + rest.map((p) => `${p.name}=${q(values[p.name])}`).join("&") : "");
  const curl = [`curl ${method === "GET" ? "" : `-X ${method} `}${quote(url)}`, ...(open ? [] : ["  -H 'X-API-Key: YOUR_KEY'"]), ...(inBody ? ["  -H 'Content-Type: application/json'", `  -d ${quote(JSON.stringify(Object.fromEntries(rest.map((p) => [p.name, values[p.name]]))))}`] : [])].join(" \\\n");
  return (
    <aside className="try">
      {can && <><h2>Try it</h2>
      <p className="help">Runs against the real database with what is on this page, saved or not.{action !== "read" && " It really changes the data."}</p>
      {params.length > 0 && <div className="stack">{params.map((p) => <Field key={p.name} label={p.name + (p.required ? "" : " (optional)")}>{(f) => <Input id={f} value={values[p.name] ?? ""} placeholder={p.default ?? ""} onChange={(e) => setValues((v) => ({ ...v, [p.name]: e.target.value }))} onKeyDown={(e) => e.key === "Enter" && ready && (action === "read" ? send() : setSure(true))} />}</Field>)}</div>}
      <Button kind="main" icon="play" busy={busy} disabled={!ready} onClick={() => (action === "read" ? send() : setSure(true))}>Send request</Button>
      {sure && <Confirm title={action === "add" ? "Add this record?" : action === "change" ? "Update this data?" : "Delete this data?"} action={action === "add" ? "Add record" : action === "change" ? "Update" : "Delete"} onClose={() => setSure(false)} onYes={send}><p>This runs on the real database and cannot be undone from here.</p></Confirm>}
      {error && <Notice>{error}</Notice>}
      {reply && <div className="reply"><header><span className={"status " + (reply.status < 300 ? "good" : "bad")}>{reply.status}</span><span>{reply.ms} ms</span><span>{reply.count} {reply.count === 1 ? "record" : "records"}</span></header><pre tabIndex={0}>{JSON.stringify(reply.body, null, 2)}</pre></div>}</>}
      <div className="curl"><header><h3>Call it from anywhere</h3><Copy text={curl} /></header><pre tabIndex={0}>{curl}</pre></div>
    </aside>
  );
}

function Calls({ id }: { id: number }) {
  const { data, reload } = useData(() => get<Call[]>(`/endpoints/${id}/calls`), [id]);
  return (
    <section><div className="between"><h2>Recent calls</h2><Button kind="quiet" onClick={reload}>Refresh</Button></div>
      {data?.length ? <div className="scroll"><table className="list tight"><thead><tr><th>When</th><th>Answer</th><th>Time</th><th>Records</th><th>Key</th><th>From</th><th>Problem</th></tr></thead>
        <tbody>{data.map((c, i) => <tr key={i}><td>{when(c.at)}</td><td><span className={"status " + (c.status < 300 ? "good" : c.status < 500 ? "warn" : "bad")}>{c.status}</span></td><td>{Math.round(c.ms)} ms</td><td>{c.rows ?? ""}</td><td>{c.key_name ?? "None"}</td><td>{c.client}</td><td className="wrap">{c.error}</td></tr>)}</tbody></table></div> : <p className="none">Nobody has called this endpoint yet. Requests from “Try it” are not counted.</p>}
    </section>
  );
}
