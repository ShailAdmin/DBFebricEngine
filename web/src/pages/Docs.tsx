import { useEffect, useState } from "react";
import { BASE, get } from "../api";
import { Button, Copy, Empty, Field, Input, Link, Loading, Notice, Page } from "../ui";

type Schema = { type?: string | string[]; format?: string; description?: string; default?: unknown; minimum?: number; maximum?: number; properties?: Record<string, Schema>; required?: string[]; items?: Schema };
type Parameter = { name: string; in: "path" | "query"; required: boolean; schema: Schema; description?: string };
type Op = {
  summary: string; description?: string; parameters: Parameter[]; security: unknown[];
  requestBody?: { content: { "application/json": { schema: Schema } } };
  responses: Record<string, { description: string; content: { "application/json": { schema: Schema; example?: unknown } } }>;
};
type Doc = { servers: { url: string }[]; paths: Record<string, Record<string, Op>> };
type Input = { name: string; where: string; required: boolean; schema: Schema; about?: string };

const WORDS: Record<string, string> = { integer: "Whole number", number: "Number", boolean: "true or false", date: "Date, such as 2026-01-31", "date-time": "Date and time, such as 2026-01-31T10:30:00Z", time: "Time", uuid: "UUID", string: "Text", array: "List", object: "Object", null: "Always null" };
const q = encodeURIComponent;

function typeOf(s: Schema): string {
  const kinds = Array.isArray(s.type) ? s.type : [s.type ?? ""];
  const main = WORDS[s.format ?? ""] ?? WORDS[kinds[0]] ?? "Any value";
  return main + (kinds.length > 1 ? ", or null" : "");
}
function flatten(s: Schema, name = ""): { name: string; type: string }[] {
  if (s.properties) return Object.entries(s.properties).flatMap(([k, v]) => flatten(v, name ? `${name}.${k}` : k));
  if (s.items) return [...(name ? [{ name, type: "List" }] : []), ...(s.items.properties ? flatten(s.items, `${name}[]`) : [])];
  return name ? [{ name, type: s.type === "object" ? "Object" : typeOf(s) }] : [];
}

export function Docs({ signedIn }: { signedIn: boolean }) {
  const [doc, setDoc] = useState<Doc | null>(null);
  const [key, setKey] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [find, setFind] = useState("");
  const [open, setOpen] = useState(decodeURIComponent(location.hash.slice(1)));
  const load = async () => {
    setBusy(true);
    setError("");
    try {
      if (signedIn) setDoc(await get<Doc>("/docs"));
      else {
        const r = await fetch(BASE + "/docs/openapi.json", { headers: key.trim() ? { "X-API-Key": key.trim() } : {} });
        const body = await r.json();
        if (!r.ok) throw new Error(body.detail);
        setDoc(body);
      }
    } catch (e) {
      setError((e as Error).message);
    }
    setBusy(false);
  };
  useEffect(() => { load(); }, []);
  const save = () => {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([JSON.stringify(doc, null, 2)], { type: "application/json" }));
    a.download = "openapi.json";
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  };
  const ops = Object.entries(doc?.paths ?? {}).flatMap(([path, by]) => Object.entries(by).map(([m, op]) => ({ id: `${m.toUpperCase()} ${path}`, method: m.toUpperCase(), path, op })));
  const shown = ops.filter((o) => `${o.id} ${o.op.summary}`.toLowerCase().includes(find.toLowerCase()));
  const current = ops.find((o) => o.id === open) ?? shown[0];
  return (
    <Page title="API documentation" sub={signedIn ? "Developers can open this page without an account. They see the endpoints their API key can call." : "How to call each endpoint, and what it answers."}
      actions={ops.length > 0 && <>{signedIn && <Copy text={location.origin + BASE + "/docs"} label="Copy link for developers" />}<Button icon="down" onClick={save}>Download openapi.json</Button></>}>
      {!signedIn && <form className="keybox" onSubmit={(e) => { e.preventDefault(); load(); }}>
        <Field label="Your API key" help="Shows the endpoints this key can call, and is used when you try them. It is not stored.">{(f) => <Input id={f} type="password" value={key} onChange={(e) => setKey(e.target.value)} />}</Field>
        <Button type="submit" busy={busy}>Show my endpoints</Button></form>}
      {error && <Notice>{error}</Notice>}
      {!doc && !error && <Loading />}
      {doc && !ops.length && (signedIn
        ? <Empty title="Nothing to describe yet" action={<Link to="/endpoints" className="btn main">Go to API endpoints</Link>}>Each endpoint that answers calls is described here, with its values, its answer and a way to try it.</Empty>
        : <Empty title="No public endpoints">Enter your API key above to see the endpoints it can call.</Empty>)}
      {current && <div className="browse docs">
        <aside className="tables">
          <Input type="search" aria-label="Find an endpoint" placeholder="Find an endpoint" value={find} onChange={(e) => setFind(e.target.value)} />
          <ul>{shown.map((o) => <li key={o.id}><button className={o.id === current.id ? "on" : ""} onClick={() => { setOpen(o.id); history.replaceState(null, "", "#" + q(o.id)); }}>{o.op.summary}<span className="path code">{o.id}</span></button></li>)}</ul>
        </aside>
        <Operation key={current.id} {...current} server={doc!.servers[0].url} apiKey={key} setKey={signedIn ? setKey : null} />
      </div>}
    </Page>
  );
}

function Operation({ method, path, op, server, apiKey, setKey }: { method: string; path: string; op: Op; server: string; apiKey: string; setKey: ((k: string) => void) | null }) {
  const [values, setValues] = useState<Record<string, string>>({});
  const [reply, setReply] = useState<{ status: number; ms: number; text: string } | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const body = op.requestBody?.content["application/json"].schema;
  const inputs: Input[] = [
    ...op.parameters.map((p) => ({ name: p.name, where: p.in === "path" ? "In the address" : "After the ? in the address", required: p.required, schema: p.schema, about: p.description })),
    ...Object.entries(body?.properties ?? {}).map(([name, schema]) => ({ name, where: "In the JSON body", required: !!body!.required?.includes(name), schema, about: schema.description })),
  ];
  const locked = op.security.length > 0;
  const query = op.parameters.filter((p) => p.in === "query" && values[p.name]).map((p) => `${q(p.name)}=${q(values[p.name])}`).join("&");
  const url = server + path.replace(/\{(\w+)\}/g, (_, n) => (values[n] ? q(values[n]) : `{${n}}`)) + (query ? "?" + query : "");
  const sent = body ? JSON.stringify(Object.fromEntries(Object.keys(body.properties ?? {}).filter((n) => values[n]).map((n) => [n, values[n]]))) : null;
  const quote = (s: string) => `'${s.replace(/'/g, "'\\''")}'`;
  const curl = [`curl ${method === "GET" ? "" : `-X ${method} `}${quote(url)}`, ...(locked ? ["  -H 'X-API-Key: YOUR_KEY'"] : []), ...(sent ? ["  -H 'Content-Type: application/json'", `  -d ${quote(sent)}`] : [])].join(" \\\n");
  const send = async () => {
    setBusy(true);
    setError("");
    try {
      const begun = performance.now();
      const r = await fetch(new URL(url).pathname + new URL(url).search, { method, headers: { ...(locked && apiKey.trim() ? { "X-API-Key": apiKey.trim() } : {}), ...(sent ? { "Content-Type": "application/json" } : {}) }, body: sent ?? undefined });
      const text = await r.text();
      let shown = text;
      try { shown = JSON.stringify(JSON.parse(text), null, 2); } catch { /* shown as it came */ }
      setReply({ status: r.status, ms: Math.round(performance.now() - begun), text: shown });
    } catch {
      setReply(null);
      setError("The server did not answer.");
    }
    setBusy(false);
  };
  const writes = !!op.responses["409"];
  const missing = inputs.some((i) => i.required && !values[i.name]);
  const good = (op.responses["200"] ?? op.responses["201"]).content["application/json"];
  const fields = flatten(good.schema);
  return (
    <div className="split">
      <section className="form">
        <div><h2 className="opname">{op.summary}</h2><p className="code path">{method} {path}</p></div>
        {body?.description && <p className="about">{body.description}</p>}
        {op.description && <p className="about">{op.description}</p>}
        <p>{locked ? <>Send your API key in the <code>X-API-Key</code> header.</> : "This endpoint is public. No API key is needed."}</p>
        {inputs.length > 0 && <div><h3>What you send</h3><div className="scroll"><table className="list tight"><thead><tr><th>Name</th><th>Type</th><th>About</th></tr></thead>
          <tbody>{inputs.map((i) => <tr key={i.name}><td><span className="code">{i.name}</span></td><td className="wrap">{typeOf(i.schema)}</td>
            <td className="wrap">{i.about && <div>{i.about}</div>}<span className="small">{i.where}. {i.required ? "Required" : "Optional"}{i.schema.default !== undefined ? `, ${String(i.schema.default)} if not sent` : ""}{i.schema.maximum !== undefined ? `, at most ${i.schema.maximum.toLocaleString()}` : ""}.</span></td></tr>)}</tbody></table></div></div>}
        <div><h3>What you get back</h3>{fields.length > 0 && <div className="scroll"><table className="list tight"><thead><tr><th>Field</th><th>Type</th></tr></thead>
          <tbody>{fields.map((f) => <tr key={f.name}><td className="code">{f.name}</td><td className="wrap">{f.type}</td></tr>)}</tbody></table></div>}
          <pre className="example" tabIndex={0} aria-label="Example answer">{JSON.stringify(good.example, null, 2)}</pre></div>
        <div><h3>When something is wrong</h3><p className="help">The answer is a message in <code>error</code>, with one of these status codes.</p>
          <dl className="codes">{Object.entries(op.responses).filter(([c]) => c[0] !== "2").map(([c, r]) => <div key={c}><dt className="code">{c}</dt><dd>{r.description}</dd></div>)}</dl></div>
      </section>
      <aside className="try">
        <h2>Try it</h2>
        {locked && setKey && <Field label="API key" help="Keys are shown once, when they are created.">{(f) => <Input id={f} type="password" value={apiKey} onChange={(e) => setKey(e.target.value)} />}</Field>}
        {inputs.length > 0 && <div className="stack">{inputs.map((i) => <Field key={i.name} label={i.name + (i.required ? "" : " (optional)")}>{(f) => <Input id={f} value={values[i.name] ?? ""} placeholder={i.schema.default !== undefined ? String(i.schema.default) : ""} onChange={(e) => setValues((v) => ({ ...v, [i.name]: e.target.value }))} onKeyDown={(e) => e.key === "Enter" && !missing && send()} />}</Field>)}</div>}
        {writes && <p className="help">This request changes real data.</p>}
        <Button kind="main" icon="play" busy={busy} disabled={missing || (locked && !apiKey.trim())} onClick={send}>Send request</Button>
        {locked && !apiKey.trim() && <p className="help">Enter an API key {setKey ? "" : "at the top "}to send a request.</p>}
        {error && <Notice>{error}</Notice>}
        {reply && <div className="reply"><header><span className={"status " + (reply.status < 300 ? "good" : "bad")}>{reply.status}</span><span>{reply.ms} ms</span></header><pre tabIndex={0}>{reply.text}</pre></div>}
        <div className="curl"><header><h3>From a terminal</h3><Copy text={curl} /></header><pre tabIndex={0}>{curl}</pre></div>
      </aside>
    </div>
  );
}
