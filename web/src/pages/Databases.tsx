import { type FormEvent, useEffect, useState } from "react";
import { ago, type Column, type Connection, del, type Engine, get, post, put, type SchemaInfo, type Table } from "../api";
import { Button, Confirm, Dialog, Empty, Field, go, Input, Link, Loading, Notice, Page, Select, useCan, useData, useOrg, useToast } from "../ui";

export function Databases() {
  const { data, error, reload } = useData(() => get<Connection[]>("/connections"), []);
  const can = useCan();
  const [edit, setEdit] = useState<Connection | "new" | null>(can && location.search === "?add" ? "new" : null);
  const [drop, setDrop] = useState<Connection | null>(null);
  const [checking, setChecking] = useState<number | null>(null);
  const toast = useToast();
  const recheck = async (c: Connection) => {
    setChecking(c.id);
    try {
      const r = await post<Connection>(`/connections/${c.id}/check`);
      toast(r.ok ? `${c.name} is reachable` : `${c.name}: ${r.message}`, !r.ok);
      reload();
    } catch (e) {
      toast((e as Error).message, true);
    }
    setChecking(null);
  };
  return (
    <Page title="Databases" sub="Everything the app can read from or write to." actions={can && <Button kind="main" icon="plus" onClick={() => setEdit("new")}>Connect a database</Button>}>
      {error && <Notice>{error}</Notice>}
      {!data && !error && <Loading />}
      {data?.length === 0 && <Empty title="No databases yet" action={can && <Button kind="main" onClick={() => setEdit("new")}>Connect a database</Button>}>
        PostgreSQL, MySQL, SQL Server, Oracle, DynamoDB, MongoDB, Redshift and more, on your own servers or in the cloud.</Empty>}
      {!!data?.length && (
        <div className="scroll"><table className="list">
          <thead><tr><th>Name</th><th>Type</th><th>Address</th><th>Status</th><th><span className="sr">Actions</span></th></tr></thead>
          <tbody>
            {data.map((c) => (
              <tr key={c.id}>
                <td><Link to={`/databases/${c.id}`} className="strong">{c.name}</Link></td>
                <td>{c.engine_label}</td>
                <td className="wrap">{c.place}</td>
                <td className="wrap">{c.ok ? <span className="status good">Reachable</span> : <><span className="status bad">Not reachable</span><p className="small">{c.message}</p></>}
                  <span className="small"> checked {ago(c.checked)}</span></td>
                <td className="rowactions">{can && <>
                  <Button kind="quiet" busy={checking === c.id} onClick={() => recheck(c)}>Check</Button>
                  <Button kind="quiet" onClick={() => setEdit(c)}>Edit</Button>
                  <Button kind="quiet" onClick={() => setDrop(c)}>Remove</Button></>}
                </td>
              </tr>
            ))}
          </tbody>
        </table></div>
      )}
      {edit && <ConnectionDialog saved={edit === "new" ? null : edit} onClose={() => setEdit(null)} onSaved={(c, isNew) => {
        setEdit(null);
        toast(c.ok ? `${c.name} is connected` : `${c.name} is saved, but it could not be reached`, !c.ok);
        if (isNew && c.ok) go(`/databases/${c.id}`);
        else reload();
      }} />}
      {drop && <Confirm title={`Remove ${drop.name}?`} action="Remove connection" onClose={() => setDrop(null)} onYes={async () => { await del(`/connections/${drop.id}`); toast("Connection removed"); reload(); }}>
        <p>The app forgets the address and password. Nothing in the database itself changes.</p></Confirm>}
    </Page>
  );
}

function ConnectionDialog({ saved, onClose, onSaved }: { saved: Connection | null; onClose: () => void; onSaved: (c: Connection, isNew: boolean) => void }) {
  const { data: engines, error: loadError } = useData(() => get<Engine[]>("/engines"), []);
  const [engine, setEngine] = useState<string | null>(saved?.engine ?? null);
  const [name, setName] = useState(saved?.name ?? "");
  const [config, setConfig] = useState<Record<string, any>>(saved?.config ?? {});
  const [find, setFind] = useState("");
  const [advanced, setAdvanced] = useState(false);
  const ip = useOrg()?.ip;
  const [busy, setBusy] = useState<"" | "test" | "save">("");
  const [result, setResult] = useState<{ ok: boolean; message: string } | null>(null);
  const chosen = engines?.find((e) => e.id === engine);

  const pick = (e: Engine) => {
    setEngine(e.id);
    setResult(null);
    setConfig(Object.fromEntries(e.fields.filter((f) => f.default !== undefined || f.name in e.defaults).map((f) => [f.name, e.defaults[f.name] ?? f.default])));
  };
  const send = async (what: "test" | "save") => {
    setBusy(what);
    setResult(null);
    try {
      const body = { name: name.trim() || chosen!.label, engine, config };
      if (what === "test") setResult(await post(`/connections/test${saved ? `?id=${saved.id}` : ""}`, body));
      else onSaved(saved ? await put(`/connections/${saved.id}`, body) : await post("/connections", body), !saved);
    } catch (e) {
      setResult({ ok: false, message: (e as Error).message });
    }
    setBusy("");
  };

  if (!chosen) {
    const hits = (engines ?? []).filter((e) => `${e.label} ${e.provider}`.toLowerCase().includes(find.toLowerCase()));
    const groups = [...new Set(hits.map((e) => e.provider))];
    return (
      <Dialog title="Connect a database" onClose={onClose} wide>
        {loadError && <Notice>{loadError}</Notice>}
        <Input autoFocus aria-label="Search database types" placeholder="Search, for example Redshift or RDS" value={find} onChange={(e) => setFind(e.target.value)} />
        {groups.map((g) => (
          <section key={g} className="engines">
            <h3>{g}</h3>
            <div>{hits.filter((e) => e.provider === g).map((e) => <button key={e.id} onClick={() => pick(e)}>{e.label}{e.preview && <span className="tag">New</span>}</button>)}</div>
          </section>
        ))}
        {engines && !hits.length && <p className="none">Nothing matches “{find}”. If the service speaks the protocol of PostgreSQL, MySQL or another type listed here, connect it as that type.</p>}
      </Dialog>
    );
  }
  const basic = chosen.fields.filter((f) => !f.advanced), extra = chosen.fields.filter((f) => f.advanced);
  const show = (list: typeof basic) => list.map((f) => {
    const value = config[f.name] ?? "";
    const set = (v: unknown) => { setConfig((c) => ({ ...c, [f.name]: v })); setResult(null); };
    if (f.type === "checkbox") return <label key={f.name} className="check wide"><input type="checkbox" checked={!!value} onChange={(e) => set(e.target.checked)} />{f.label}</label>;
    const kept = saved?.saved_secrets.includes(f.name) && engine === saved.engine;
    return (
      <Field key={f.name} label={f.label + (f.required || f.secret || f.type === "select" ? "" : " (optional)")} help={f.help} wide={f.type === "textarea" || f.name === "path" || f.name === "host"}>
        {(id) => f.type === "select" ? <Select id={id} value={value} onChange={(e) => set(e.target.value)} options={f.options!.map((o) => [o.value, o.label])} />
          : f.type === "textarea" ? <textarea id={id} className="input code" rows={4} spellCheck={false} value={value} placeholder={kept ? "Saved. Leave empty to keep it." : f.placeholder} onChange={(e) => set(e.target.value)} />
          : <Input id={id} type={f.type === "password" ? "password" : f.type === "number" ? "number" : "text"} autoComplete={f.type === "password" ? "new-password" : "off"} required={f.required}
              value={value} placeholder={kept ? "Saved. Leave empty to keep it." : f.placeholder} onChange={(e) => set(e.target.value)} />}
      </Field>
    );
  });
  return (
    <Dialog title={saved ? `Edit ${saved.name}` : `Connect ${chosen.label}`} onClose={onClose} foot={<>
      {!saved && <Button className="left" onClick={() => setEngine(null)}>Back</Button>}
      <Button busy={busy === "test"} onClick={() => send("test")}>Test connection</Button>
      <Button kind="main" type="submit" form="connection" busy={busy === "save"}>{saved ? "Save changes" : "Connect"}</Button>
    </>}>
      <form id="connection" className="grid" onSubmit={(e: FormEvent) => { e.preventDefault(); send("save"); }}>
        {ip && <div className="wide"><Notice tone="info">Your database has to be reachable over the internet. In its firewall, allow connections from {ip}.</Notice></div>}
        {chosen.note && <div className="wide"><Notice tone="info">{chosen.note}</Notice></div>}
        <Field label="Name in this app" wide>{(id) => <Input id={id} autoFocus value={name} placeholder={chosen.label} maxLength={80} onChange={(e) => setName(e.target.value)} />}</Field>
        {show(basic)}
        {extra.length > 0 && !advanced && <div className="wide"><button type="button" className="linkish" onClick={() => setAdvanced(true)}>More options</button></div>}
        {advanced && show(extra)}
        {result && <div className="wide"><Notice tone={result.ok ? "good" : "bad"}>{result.ok ? `It works. Server version: ${result.message}` : result.message}</Notice></div>}
      </form>
    </Dialog>
  );
}

export function DatabasePage({ id }: { id: number }) {
  const can = useCan();
  const conns = useData(() => get<Connection[]>("/connections"), [id]);
  const info = useData(() => get<SchemaInfo>(`/connections/${id}/schemas`), [id]);
  const [schema, setSchema] = useState<string | null>(null);
  const [table, setTable] = useState<string | null>(null);
  const [find, setFind] = useState("");
  const active = schema ?? info.data?.default ?? info.data?.schemas[0] ?? null;
  const tables = useData(() => (active === null ? Promise.resolve([]) : get<Table[]>(`/connections/${id}/tables?schema=${encodeURIComponent(active)}`)), [id, active]);
  useEffect(() => { setTable(tables.data?.[0]?.name ?? null); }, [tables.data]);
  const me = conns.data?.find((c) => c.id === id);
  if (conns.data && !me) return <Empty title="This connection no longer exists" action={<Link to="/databases" className="btn">See all databases</Link>}>It was removed.</Empty>;
  const shown = (tables.data ?? []).filter((t) => t.name.toLowerCase().includes(find.toLowerCase()));
  return (
    <Page title={me?.name ?? "…"} sub={me && `${me.engine_label} at ${me.place}`} actions={can && <>
      <Link to={`/endpoints/new?db=${id}`} className="btn">Create an endpoint</Link><Link to={`/migrations/new?from=${id}`} className="btn main">Copy data from here</Link></>}>
      {info.error && <Notice>{info.error}</Notice>}
      {info.loading && <Loading what="Opening the database" />}
      {info.data && (
        <div className="browse">
          <aside className="tables">
            {info.data.schemas.length > 1 && <Field label="Schema">{(f) => <Select id={f} value={active ?? ""} onChange={(e) => setSchema(e.target.value)} options={info.data!.schemas.map((s) => [s, s])} />}</Field>}
            <Input type="search" aria-label="Find a table" placeholder="Find a table" value={find} onChange={(e) => setFind(e.target.value)} />
            {tables.error && <Notice>{tables.error}</Notice>}
            {tables.loading ? <Loading /> : <ul>{shown.map((t) => <li key={t.name}><button className={t.name === table ? "on" : ""} onClick={() => setTable(t.name)}>{t.name}{t.kind === "view" && <span className="tag">View</span>}</button></li>)}</ul>}
            {tables.data && !tables.loading && !shown.length && <p className="none">{tables.data.length ? "No table matches." : "There are no tables here."}</p>}
          </aside>
          {table && <TableView key={table} id={id} schema={active} table={table} />}
        </div>
      )}
    </Page>
  );
}

function TableView({ id, schema, table }: { id: number; schema: string | null; table: string }) {
  const q = `?schema=${encodeURIComponent(schema ?? "")}&table=${encodeURIComponent(table)}`;
  const cols = useData(() => get<Column[]>(`/connections/${id}/columns${q}`), []);
  const can = useCan();
  const rows = useData(() => (can ? get<{ columns: string[]; rows: (string | null)[][] }>(`/connections/${id}/rows${q}`) : Promise.resolve(null)), []);
  return (
    <section className="tableview">
      <h2>{table}</h2>
      {cols.error && <Notice>{cols.error}</Notice>}
      {!cols.data && !cols.error && <Loading />}
      {cols.data && <div className="scroll"><table className="list tight">
        <thead><tr><th>Column</th><th>Type in the database</th><th>Read as</th><th>Notes</th></tr></thead>
        <tbody>{cols.data.map((c) => <tr key={c.name}><td className="strong">{c.name}</td><td>{c.native.toLowerCase()}</td><td>{c.label}</td>
          <td>{[c.pk && "Key", !c.nullable && !c.pk && "Always has a value", c.auto && "Numbered by the database"].filter(Boolean).join(", ")}</td></tr>)}</tbody>
      </table></div>}
      {can && <h3>First rows</h3>}
      {rows.error && <Notice>{rows.error}</Notice>}
      {can && !rows.data && !rows.error && <Loading />}
      {rows.data && (rows.data.rows.length ? <div className="scroll"><table className="list tight sample">
        <thead><tr>{rows.data.columns.map((c) => <th key={c}>{c}</th>)}</tr></thead>
        <tbody>{rows.data.rows.map((r, i) => <tr key={i}>{r.map((v, j) => <td key={j}>{v === null ? <i>empty</i> : v}</td>)}</tr>)}</tbody>
      </table></div> : <p className="none">The table is empty.</p>)}
    </section>
  );
}
