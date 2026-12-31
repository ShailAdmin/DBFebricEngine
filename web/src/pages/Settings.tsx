import { type FormEvent, useRef, useState } from "react";
import { BASE, get, post, put, when } from "../api";
import { Button, Confirm, Dialog, Field, Input, Loading, Notice, Page, useData, useToast } from "../ui";

type Backup = { name: string; why: "daily" | "update" | "restore"; at: number; size: number };
const WHY = { daily: "Made automatically once a day", update: "Made before an update", restore: "Made before another backup was put back" };
const size = (n: number) => (n < 1e6 ? `${Math.max(1, Math.round(n / 1000))} KB` : `${(n / 1e6).toFixed(1)} MB`);

export function Settings({ onRestored }: { onRestored: () => void }) {
  return (
    <Page title="Settings" sub="Backups of this app, and which websites may call your APIs.">
      <Backups onRestored={onRestored} />
      <Websites />
    </Page>
  );
}

function Backups({ onRestored }: { onRestored: () => void }) {
  const { data, error } = useData(() => get<Backup[]>("/backups"), []);
  const [ask, setAsk] = useState<"download" | "upload" | Backup | null>(null);
  const toast = useToast();
  const back = () => { toast("The backup is in place. Sign in again."); onRestored(); };
  return (
    <section className="panel">
      <div className="between"><h2>Backups</h2><div className="actions"><Button onClick={() => setAsk("upload")}>Restore from a file</Button><Button kind="main" onClick={() => setAsk("download")}>Download a backup</Button></div></div>
      <p className="help">A backup holds the settings of this app: accounts, database connections, migrations, endpoints, API keys and history. The data inside your databases is not part of it. Keep a downloaded file somewhere other than this server.</p>
      {error && <Notice>{error}</Notice>}
      {!data && !error && <Loading />}
      {data?.length === 0 && <p className="none">The first automatic backup is made within a day.</p>}
      {!!data?.length && <div className="scroll"><table className="list tight"><thead><tr><th>Made</th><th>Reason</th><th>Size</th><th><span className="sr">Actions</span></th></tr></thead>
        <tbody>{data.map((b) => <tr key={b.name}><td>{when(b.at)}</td><td>{WHY[b.why]}</td><td>{size(b.size)}</td><td className="rowactions"><Button kind="quiet" onClick={() => setAsk(b)}>Restore</Button></td></tr>)}</tbody></table></div>}
      {ask === "download" && <Download onClose={() => setAsk(null)} />}
      {ask === "upload" && <Upload onClose={() => setAsk(null)} onDone={back} />}
      {ask && typeof ask === "object" && <Confirm title={`Go back to ${when(ask.at)}?`} action="Restore this backup" onClose={() => setAsk(null)} onYes={async () => { await post(`/backups/${ask.name}/restore`); back(); }}>
        <Replaces /></Confirm>}
    </section>
  );
}

const Replaces = () => <p>Accounts, connections, migrations, endpoints, API keys and history go back to how they were in the backup. Everyone is signed out. A copy of the current settings is kept in the list, so you can undo this.</p>;

function Download({ onClose }: { onClose: () => void }) {
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      const r = await fetch(BASE + "/internal/backups/download", { method: "POST", headers: { "X-DBFabric": "1", "Content-Type": "application/json" }, body: JSON.stringify({ password }) });
      if (!r.ok) throw new Error((await r.json()).detail);
      const a = document.createElement("a");
      a.href = URL.createObjectURL(await r.blob());
      a.download = r.headers.get("content-disposition")?.match(/filename="([^"]+)"/)?.[1] ?? "dbfabric.backup";
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 60000);
      onClose();
    } catch (x) {
      setError((x as Error).message);
      setBusy(false);
    }
  };
  return (
    <Dialog title="Download a backup" onClose={onClose} foot={<><Button onClick={onClose}>Cancel</Button><Button kind="main" type="submit" form="save" busy={busy}>Download</Button></>}>
      <form id="save" className="stack" onSubmit={submit}>
        <p>The file holds the passwords of your databases, so it is locked with a password you choose here.</p>
        <Field label="Password for the file" help="At least 10 characters. Write it down: without it, the file cannot be opened.">{(id) => <Input id={id} type="password" autoComplete="new-password" autoFocus required minLength={10} maxLength={200} value={password} onChange={(e) => setPassword(e.target.value)} />}</Field>
        {error && <Notice>{error}</Notice>}
      </form>
    </Dialog>
  );
}

function Upload({ onClose, onDone }: { onClose: () => void; onDone: () => void }) {
  const file = useRef<HTMLInputElement>(null);
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      const r = await fetch(BASE + "/internal/backups/upload", { method: "POST", headers: { "X-DBFabric": "1", "X-Backup-Password": encodeURIComponent(password) }, body: file.current!.files![0] });
      if (!r.ok) throw new Error((await r.json().catch(() => null))?.detail ?? `The server answered with an error (${r.status}).`);
      onDone();
    } catch (x) {
      setError((x as Error).message);
      setBusy(false);
    }
  };
  return (
    <Dialog title="Restore from a file" onClose={onClose} foot={<><Button onClick={onClose}>Cancel</Button><Button kind="danger" type="submit" form="load" busy={busy}>Restore this backup</Button></>}>
      <form id="load" className="stack" onSubmit={submit}>
        <Replaces />
        <Field label="Backup file">{(id) => <input id={id} ref={file} className="input" type="file" accept=".backup" required />}</Field>
        <Field label="Password of the file">{(id) => <Input id={id} type="password" autoComplete="off" required value={password} onChange={(e) => setPassword(e.target.value)} />}</Field>
        {error && <Notice>{error}</Notice>}
      </form>
    </Dialog>
  );
}

function Websites() {
  const { data, error } = useData(() => get<{ origins: string[] }>("/sites"), []);
  const [text, setText] = useState<string | null>(null);
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  const toast = useToast();
  const value = text ?? data?.origins.join("\n") ?? "";
  const save = async () => {
    setBusy(true);
    setProblem("");
    try {
      const r = await put<{ origins: string[] }>("/sites", { origins: value.split(/[\s,]+/).filter(Boolean) });
      setText(r.origins.join("\n"));
      toast("Websites saved");
    } catch (e) {
      setProblem((e as Error).message);
    }
    setBusy(false);
  };
  return (
    <section className="panel">
      <h2>Websites that may call your APIs</h2>
      <p className="help">Browsers block a web page from reading an API on another address unless that API allows it. Programs that run on a server or a phone are not affected and need nothing here.</p>
      {error && <Notice>{error}</Notice>}
      <Field label="Addresses, one on each line" help="For example https://shop.example.com. A single * allows every website. An API key used in a web page can be read by its visitors, so give such a key access to only the endpoints the page needs.">{(id) => <textarea id={id} className="input code" rows={4} spellCheck={false} disabled={!data} value={value} onChange={(e) => setText(e.target.value)} />}</Field>
      {problem && <Notice>{problem}</Notice>}
      <div><Button kind="main" busy={busy} disabled={!data || text === null} onClick={save}>Save websites</Button></div>
    </section>
  );
}
