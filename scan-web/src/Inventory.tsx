import { useEffect, useRef, useState } from "react";
import { ApiError, bytes, count, get, type Kind, KINDS, mapOf, num, type Platforms, post, put, utc, when } from "./api";
import { TargetPicker } from "./Findings";
import { AddAccess, type Where } from "./Savings";
import { Button, Dialog, Empty, Field, Icon, Input, Link, Loading, Notice, Page, Select, Status, useCan, useData, useParam, useToast } from "./ui";

type Rule = { key: string; values: string[] };
type Part = { name: string; n: number; missing: number; untagged: number };
type Data = { resources: number; tagged: number; attached: number; complete: number; missing: number; by_hand: number; rules: (Rule & { missing: number; wrong: number })[]; kinds: (Part & { cloud: Kind })[]; accounts: (Part & { target_id: number; account: string })[];
  keys: { key: string; n: number; values: number; examples: string[] }[]; errors: { kind: string; error: string; accounts: number; regions: number }[]; scanned: boolean; may_tag: boolean };
type Resource = { id: number; target_id: number; created: number | null; size: number | null; size_note: string | null; cloud: Kind; account: string; account_name: string; region: string; kind: string; rid: string; name: string; tags: Record<string, string>; missing: string[]; wrong: string[]; here: number; used_state: "now" | "used" | "idle" | "never" | "" | null; used_at: number | null; used_note: string | null; act_at: number | null; act_note: string | null };
type Change = Resource & { status: string; error: string | null };
type Job = { id: number; at: number; actor: string; file: string; status: string; rows: number; kept: number; tags: number; problems: { row: number; name: string; text: string }[]; n_problems: number; counts: Record<string, number>; changes: Change[];
  accounts: (Where & { cloud: Kind; n: number; who: string })[] };
type Past = Pick<Job, "id" | "at" | "actor" | "file" | "status" | "counts">;

const of = (o: Record<string, string>) => { const p = new URLSearchParams(Object.entries(o).filter(([, v]) => v)); return p.size ? `?${p}` : ""; };

function Share({ n, all, label }: { n: number; all: number; label: string }) {
  const part = all ? Math.round((100 * n) / all) : 0;
  return <div className="share"><span>{label}</span><div className="meter" aria-hidden="true"><i style={{ width: `${part}%` }} /></div><b>{num(n)}</b><small>{n && !part ? "<1" : part}%</small></div>;
}

export function Inventory() {
  const [target, setTarget] = useParam("target"), [account, setAccount] = useParam("account");
  const [kind, setKind] = useParam("kind"), [missing, setMissing] = useParam("missing"), [text, setText] = useParam("text"), [used, setUsed] = useParam("used");
  const { data, error, reload } = useData(() => Promise.all([get<Data>("/inventory" + of({ target, account })), get<Platforms>("/platforms"), target ? get<{ id: string; name: string }[]>(`/platforms/${target}/accounts`) : [], get<Past[]>("/tags")]), [target, account]);
  const [edit, setEdit] = useState(false);
  const [job, setJob] = useState<Job | null>(null);
  const [busy, setBusy] = useState(false);
  const file = useRef<HTMLInputElement>(null);
  const admin = useCan("admin"), toast = useToast();
  if (!data) return <Page title="Inventory">{error ? <Notice>{error}</Notice> : <Loading />}</Page>;
  const [d, list, accounts, past] = data;
  const clouds = { ...list, platforms: list.platforms.filter((p) => ["aws", "azure", "gcp"].includes(p.kind)) };
  const upload = async (f: File) => {
    setBusy(true);
    try {
      const r = await fetch(`/internal/tags/upload?name=${encodeURIComponent(f.name)}`, { method: "POST", headers: { "X-ScanFabric": "1" }, body: f });
      const got = await r.json();
      if (!r.ok) throw new ApiError(got.detail, r.status);
      setJob(got);
    } catch (e) { toast((e as Error).message || "The file could not be uploaded", true); }
    setBusy(false);
  };
  const open = async (id: number) => { try { setJob(await get(`/tags/${id}`)); } catch (e) { toast((e as Error).message, true); } };
  const pick = (k: string, m: string) => { setKind(k); setMissing(m); document.getElementById("resources")?.scrollIntoView({ behavior: "smooth" }); };
  return (
    <Page title="Inventory" sub="Every resource found in your cloud accounts, when it was last used, and the tags it has. Each scan updates it.">
      {clouds.platforms.length > 0 && <div className="filters"><TargetPicker list={clouds} value={target} onChange={(v) => { setAccount(""); setTarget(v); }} />
        {(accounts.length > 1 || account) && <Select aria-label="Account" value={account} options={[["", "All accounts"], ...accounts.map((a): [string, string] => [a.id, a.name])]} onChange={(e) => setAccount(e.target.value)} />}</div>}
      {!d.scanned ? <><Empty title="Nothing has been listed yet" action={<Link to="/platforms" className="btn main">Platforms</Link>}>The next scan of a cloud account lists what is there.</Empty>{d.errors.map((e) => <Notice key={e.kind + e.error} tone="warn">{e.error}</Notice>)}</> : <>
        <section className="panel"><dl className="tally"><div><dt>Resources</dt><dd>{num(d.resources)}</dd></div><div><dt>With any tag</dt><dd>{num(d.tagged)}</dd></div><div><dt>Tags attached</dt><dd>{num(d.attached)}</dd></div>{d.rules.length > 0 && <div><dt>Missing mandatory tags</dt><dd>{num(d.missing)}</dd></div>}</dl></section>
        {d.errors.length > 0 && <Notice tone="warn">Not everything could be listed, so there may be more.{d.errors.map((e) => <div key={e.kind + e.error}>{e.kind && `${e.kind}: `}{e.error} <span className="small">({count(e.accounts, "account")})</span></div>)}</Notice>}
        <section className="panel"><div className="title"><h2>Mandatory tags</h2>{admin && <Button icon="edit" onClick={() => setEdit(true)}>Change the list</Button>}</div>
          {!d.rules.length ? <p className="none">Choose which tags every resource should have, and see here where they are missing.</p> : <>
            <p className="small">How many resources miss each tag. Press one to see them.</p>
            <div className="shares">{d.rules.map((r) => <button key={r.key} type="button" onClick={() => pick("", r.key)}><Share n={r.missing} all={d.resources} label={r.key} />{r.wrong > 0 && <small>{count(r.wrong, "resource")} with a value that is not allowed</small>}</button>)}</div></>}</section>
        {d.rules.length > 0 && <section className="panel"><h2>Add the missing tags with Excel</h2>
          <ol className="steps"><li>Download the file. It has a row for each resource that misses a tag.</li><li>Fill in the yellow cells and save it.</li><li>Upload it. You see what would change before anything does.</li></ol>
          <div className="actions"><a className="btn" href={"/internal/inventory.xlsx" + of({ target, account })}><Icon name="down" />Download Excel file</a>
            {admin && d.may_tag && <><Button kind="main" busy={busy} onClick={() => file.current?.click()}>Upload Excel file</Button><input ref={file} type="file" accept=".xlsx" hidden onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ""; if (f) upload(f); }} /></>}</div>
          <p className="small">{!d.may_tag ? "Adding tags from here is not available for your organisation." : !admin ? "Only an admin can upload it." : "A tag that is there already is never changed."}{d.by_hand > 0 && ` ${count(d.by_hand, "resource")} of these can only be tagged in the cloud's own console.`}</p></section>}
        {!account && d.accounts.length > 1 && <section className="panel"><h2>By account</h2><Parts rows={d.accounts.map((a) => ({ ...a, id: a.target_id + a.account, sub: a.account !== a.name ? a.account : "" }))} what="Account" onPick={(a) => { setTarget(String(a.target_id)); setAccount(a.account); }} /></section>}
        <section className="panel"><h2>By type</h2><Parts rows={d.kinds.map((k) => ({ ...k, id: k.cloud + k.name, sub: clouds.platforms.length > 1 ? KINDS[k.cloud] : "" }))} what="Type" onPick={(k) => pick(k.name, "")} /></section>
        <Resources key={target + account} at={{ target, account }} kinds={[...new Set(d.kinds.map((k) => k.name))].sort()} rules={d.rules} {...{ kind, setKind, missing, setMissing, text, setText, used, setUsed }} tick={data} />
        {d.keys.length > 0 && <section className="panel"><details><summary><b>Tags in use</b></summary><div className="scroll"><table className="list tight"><thead><tr><th>Tag</th><th className="num">Resources</th><th className="num">Values</th><th>Most used</th></tr></thead>
          <tbody>{d.keys.map((k) => <tr key={k.key}><td className="wrap"><b>{k.key}</b></td><td className="num">{num(k.n)}</td><td className="num">{num(k.values)}</td><td className="wrap">{k.examples.filter(Boolean).join(", ") || "–"}</td></tr>)}</tbody></table></div></details></section>}
        {past.length > 0 && <section className="panel"><h2>Uploaded files</h2><div className="scroll"><table className="list tight"><thead><tr><th>File</th><th>When</th><th>By</th><th>Result</th></tr></thead>
          <tbody>{past.map((p) => <tr key={p.id}><td className="wrap"><button type="button" className="linkish" onClick={() => open(p.id)}>{p.file}</button></td><td>{when(p.at)}</td><td>{p.actor}</td><td><Status value={p.status} /> <span className="small">{num(p.counts.done ?? 0)} tagged{p.counts.failed ? `, ${num(p.counts.failed)} failed` : ""}</span></td></tr>)}</tbody></table></div></section>}</>}
      {edit && <Rules rules={d.rules} onClose={() => setEdit(false)} onDone={() => { setEdit(false); reload(); }} />}
      {job && <Upload job={job} onChange={setJob} onClose={() => { setJob(null); reload(); }} />}
    </Page>
  );
}

function Parts<T extends Part & { id: string; sub: string }>({ rows, what, onPick }: { rows: T[]; what: string; onPick: (r: T) => void }) {
  const [all, setAll] = useState(false);
  return <><div className="scroll"><table className="list tight"><thead><tr><th>{what}</th><th className="num">Resources</th><th className="num">Without any tag</th><th className="num">Missing mandatory</th></tr></thead>
    <tbody>{(all ? rows : rows.slice(0, 10)).map((r) => <tr key={r.id}><td className="wrap"><button type="button" className="linkish" onClick={() => onPick(r)}>{r.name}</button>{r.sub && <div className="small">{r.sub}</div>}</td><td className="num">{num(r.n)}</td><td className="num">{num(r.untagged)}</td><td className="num">{num(r.missing)}</td></tr>)}</tbody></table></div>
    {rows.length > 10 && !all && <Button kind="quiet" onClick={() => setAll(true)}>Show all {num(rows.length)}</Button>}</>;
}

export function LastUse({ r }: { r: Pick<Resource, "used_state" | "used_at" | "used_note" | "act_at" | "act_note"> }) {
  const s = r.used_state;
  const text = s === null ? "Last use: known after the next scan" : s === "now" ? "In use now" : s === "used" ? `Last used ${utc(r.used_at!)}` : s === "idle" ? "Not in use now" : s === "never" ? (r.used_at ? `No use found since ${utc(r.used_at)}` : "No use found") : "Last use: not available";
  return <p className="use"><span className={"status " + (s === "now" ? "good" : s === "idle" || s === "never" ? "warn" : "off")}>{text}</span>{r.used_note && <span className="small">{r.used_note}</span>}{(r.act_at || r.act_note) && <span className="small act">{r.act_at && <b>Last activity {utc(r.act_at)}. </b>}{r.act_note}</span>}</p>;
}

type Filters = Record<"kind" | "missing" | "text" | "used", string> & Record<"setKind" | "setMissing" | "setText" | "setUsed", (v: string) => void>;
function Resources({ at, kinds, rules, tick, ...f }: { at: { target: string; account: string }; kinds: string[]; rules: Rule[]; tick: unknown } & Filters) {
  const [offset, setOffset] = useState(0);
  const [typed, setTyped] = useState(f.text);
  useEffect(() => { const t = setTimeout(() => { if (typed !== f.text) { f.setText(typed); setOffset(0); } }, 300); return () => clearTimeout(t); }, [typed]);
  useEffect(() => setOffset(0), [f.kind, f.missing, f.used]);
  const filters = { ...at, kind: f.kind, missing: f.missing, text: f.text, used: f.used };
  const { data, error } = useData(() => get<{ n: number; rows: Resource[] }>("/inventory/resources" + of({ ...filters, offset: String(offset) })), [...Object.values(filters), offset, tick]);
  const narrow = f.kind || f.missing || f.text || f.used;
  return <section className="panel" id="resources"><div className="title"><h2>Resources</h2>{data && data.n > 0 && <a className="btn" href={"/internal/inventory.xlsx" + of({ ...filters, missing: f.missing }) + (f.missing ? "" : (of(filters) ? "&" : "?") + "missing=")}>Excel file of this list</a>}</div>
    <div className="filters"><Input aria-label="Search" type="search" placeholder="Name, ID or tag" value={typed} onChange={(e) => setTyped(e.target.value)} />
      <Select aria-label="Type" value={f.kind} options={[["", "All types"], ...kinds.map((k): [string, string] => [k, k])]} onChange={(e) => f.setKind(e.target.value)} />
      <Select aria-label="Tags" value={f.missing} options={[["", "With and without tags"], ["any", "Missing any mandatory tag"], ["untagged", "Without any tag"], ...rules.map((r): [string, string] => [r.key, `Missing ${r.key}`])]} onChange={(e) => f.setMissing(e.target.value)} />
      <Select aria-label="Last use" value={f.used} options={[["", "Any last use"], ["now", "In use now"], ["idle", "Not in use, or no use found"], ["30", "Not used for 30 days"], ["90", "Not used for 90 days"], ["unknown", "Last use not available"]]} onChange={(e) => f.setUsed(e.target.value)} /></div>
    {f.used && f.used !== "now" && <p className="small">{f.used === "unknown" ? "The cloud does not say when these were last used, and they can still be in use. The last activity is a change that the cloud recorded, which is not the same as use." : "Ask the owner before you delete something. Some things are used only once a year, such as at the end of a financial year."}</p>}
    {!data ? error ? <Notice>{error}</Notice> : <Loading /> : !data.n ? <p className="none">{narrow ? "Nothing fits these filters." : "Nothing was found."}</p> : <>
      <ul className="spots things">{data.rows.map((r) => <li key={r.id}><div><b>{r.name}</b> <span className="small">{r.kind}, {r.account_name}{r.region !== "global" && `, ${r.region}`}</span><code className="rid">{r.rid}</code><LastUse r={r} />
        <p className="small">{r.created ? `Created ${utc(r.created)}` : r.used_state === null ? "Creation date: known after the next scan" : "Creation date: not available"}{r.size !== null && <>. {r.size_note}: <b>{bytes(r.size)}</b></>}</p>
        <div className="tags">{Object.entries(r.tags).map(([k, v]) => <span key={k} className={r.wrong.some((w) => w.toLowerCase() === k.toLowerCase()) ? "tag warn" : "tag"}>{k}{v && <>: <b>{v}</b></>}</span>)}{!Object.keys(r.tags).length && <span className="small">No tags</span>}</div>
        {r.missing.length > 0 && <p className="small">Missing: {r.missing.join(", ")}</p>}{r.wrong.length > 0 && <p className="small">Value not allowed: {r.wrong.join(", ")}</p>}</div><div className="actions"><Link className="btn" to={mapOf(r.target_id, r.account, r.rid)}>Flow diagram</Link></div></li>)}</ul>
      {data.n > 50 && <div className="actions"><Button disabled={!offset} onClick={() => setOffset(offset - 50)}>Previous</Button><span className="small">{num(offset + 1)} to {num(Math.min(offset + 50, data.n))} of {num(data.n)}</span><Button disabled={offset + 50 >= data.n} onClick={() => setOffset(offset + 50)}>Next</Button></div>}</>}</section>;
}

function Rules({ rules, onClose, onDone }: { rules: Rule[]; onClose: () => void; onDone: () => void }) {
  const [rows, setRows] = useState(rules.length ? rules.map((r) => ({ key: r.key, values: r.values.join(", ") })) : [{ key: "", values: "" }]);
  const [error, setError] = useState("");
  const change = (i: number, v: Partial<{ key: string; values: string }>) => setRows(rows.map((r, j) => (j === i ? { ...r, ...v } : r)));
  return <Dialog wide title="Mandatory tags" onClose={onClose} foot={<><Button onClick={onClose}>Cancel</Button><Button kind="main" type="submit" form="rules">Save</Button></>}>
    <form id="rules" className="stack" onSubmit={async (e) => { e.preventDefault(); try { await put("/tag-rules", { rules: rows.filter((r) => r.key.trim()).map((r) => ({ key: r.key.trim(), values: r.values.split(",").map((v) => v.trim()).filter(Boolean) })) }); onDone(); } catch (x) { setError((x as Error).message); } }}>
      <p>Every resource should have these tags. AWS treats capital letters as different, so write each name exactly. Google Cloud allows only small letters, so <code>Cost_Center</code> is <code>cost_center</code> there.</p>
      {rows.map((r, i) => <div className="rule" key={i}><Field label="Tag">{(id) => <Input id={id} value={r.key} maxLength={63} onChange={(e) => change(i, { key: e.target.value })} />}</Field>
        <Field label="Allowed values (optional)">{(id) => <Input id={id} value={r.values} placeholder="Any, or a list such as prod, test" onChange={(e) => change(i, { values: e.target.value })} />}</Field><Button kind="quiet" icon="trash" aria-label={`Remove ${r.key || "this tag"}`} onClick={() => setRows(rows.filter((_, j) => j !== i))} /></div>)}
      <div><Button icon="plus" onClick={() => setRows([...rows, { key: "", values: "" }])}>Add a tag</Button></div>{error && <Notice>{error}</Notice>}</form></Dialog>;
}

function Upload({ job, onChange, onClose }: { job: Job; onChange: (j: Job) => void; onClose: () => void }) {
  const [busy, setBusy] = useState(false);
  const [bad, setBad] = useState("");
  const [turn, setTurn] = useState<Job["accounts"][0] | null>(null);
  const load = async () => onChange(await get(`/tags/${job.id}`));
  useEffect(() => { if (job.status !== "running") return; const t = setTimeout(() => load().catch(() => setBad("The server did not answer.")), 1200); return () => clearTimeout(t); }, [job]);
  if (turn) return <AddAccess at={turn} onClose={() => setTurn(null)} onDone={() => { setTurn(null); load(); }} />;
  const n = Object.values(job.counts).reduce((a, b) => a + b, 0), on = job.accounts.filter((a) => a.on).reduce((a, b) => a + b.n, 0), c = job.counts;
  const first = job.status === "preview", running = job.status === "running";
  const run = async () => { setBusy(true); setBad(""); try { await post(`/tags/${job.id}/run`); await load(); } catch (e) { setBad((e as Error).message); } setBusy(false); };
  return <Dialog wide title={first ? n ? `Add ${count(job.tags, "tag")} to ${count(n, "resource")}?` : "Nothing to add" : job.file} onClose={onClose} foot={first && n ? <><Button onClick={onClose}>Cancel</Button><Button kind="main" busy={busy} disabled={!on} onClick={run}>{on && on < n ? `Add to ${count(on, "resource")}` : "Add the tags"}</Button></> : <Button onClick={onClose}>Close</Button>}>
    {first ? <p>{count(job.rows, "row")} read. {job.kept > 0 && `${count(job.kept, "tag")} ${job.kept === 1 ? "is" : "are"} on the resource already and will not change. `}{!n && "No empty mandatory tag was filled in for a resource that can be tagged from here."}</p>
      : running ? <><Loading what={`${num(n - (c.waiting ?? 0))} of ${num(n)} done`} /><p className="small">You can close this. It goes on, and the result is under Uploaded files.</p></>
        : <p><Status value={job.status} /> {count(c.done ?? 0, "resource")} tagged{c.kept ? `, ${num(c.kept)} had the tags already` : ""}{c.failed ? `, ${num(c.failed)} failed` : ""}{c.unknown ? `, ${num(c.unknown)} not known` : ""}. By {job.actor}, {when(job.at)}.</p>}
    {bad && <Notice>{bad}</Notice>}
    {first && n > 0 && <ul className="spots">{job.accounts.map((a) => <li key={a.target_id + a.account}><div><b>{a.account_name}</b> <span className="small">{KINDS[a.cloud]}, {count(a.n, "resource")}</span>{!a.on && <p>Adding tags is off for this account.</p>}</div>{!a.on && <div className="actions"><Button onClick={() => setTurn(a)}>Turn it on</Button></div>}</li>)}</ul>}
    {job.n_problems > 0 && <details open={!n}><summary>{count(job.n_problems, "cell or row", "cells or rows")} left out</summary><ul className="plain">{job.problems.map((p, i) => <li key={i}>Row {p.row}, {p.name}: {p.text}</li>)}</ul></details>}
    {n > 0 && <><div className="scroll"><table className="list tight"><thead><tr><th>Resource</th><th>Tags</th>{!first && <th>Result</th>}</tr></thead><tbody>{job.changes.map((x) => <tr key={x.id}><td className="wrap"><b>{x.name}</b><div className="small">{x.kind}, {x.account_name}</div></td><td className="wrap"><div className="tags">{Object.entries(x.tags).map(([k, v]) => <span key={k} className="tag">{k}: <b>{v}</b></span>)}</div></td>
      {!first && <td className="wrap">{x.status === "kept" ? "Had them already" : x.status === "unknown" ? "Not known" : <Status value={x.status} />}{x.error && <div className="small">{x.error}</div>}</td>}</tr>)}</tbody></table></div>{n > job.changes.length && <p className="small">The first {job.changes.length} of {num(n)}.</p>}</>}
  </Dialog>;
}
