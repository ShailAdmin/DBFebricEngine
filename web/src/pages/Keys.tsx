import { type FormEvent, useState } from "react";
import { ago, type ApiKey, del, type EndpointRow, get, post, put } from "../api";
import { Button, Confirm, Copy, Dialog, Empty, Field, Input, Loading, Notice, Page, Segmented, Select, useCan, useData, useToast } from "../ui";

export function Keys() {
  const can = useCan();
  const keys = useData(() => get<ApiKey[]>("/keys"), []);
  const ends = useData(() => get<EndpointRow[]>("/endpoints"), []);
  const [adding, setAdding] = useState(false);
  const [edit, setEdit] = useState<ApiKey | null>(null);
  const [drop, setDrop] = useState<ApiKey | null>(null);
  const [fresh, setFresh] = useState<string | null>(null);
  const toast = useToast();
  const name = (id: number) => { const e = ends.data?.find((x) => x.id === id); return e ? `${e.method} ${e.path}` : "a deleted endpoint"; };
  return (
    <Page title="API keys" sub="Applications send a key in the X-API-Key header to call your endpoints." actions={can && <Button kind="main" icon="plus" onClick={() => setAdding(true)}>Create a key</Button>}>
      {keys.error && <Notice>{keys.error}</Notice>}
      {!keys.data && !keys.error && <Loading />}
      {keys.data?.length === 0 && <Empty title="No keys yet" action={can && <Button kind="main" onClick={() => setAdding(true)}>Create a key</Button>}>Give each application its own key, so you can switch one off without affecting the others.</Empty>}
      {!!keys.data?.length && <div className="scroll"><table className="list">
        <thead><tr><th>Name</th><th>Starts with</th><th>Can call</th><th>Limit</th><th>Expires</th><th>Last used</th><th><span className="sr">Actions</span></th></tr></thead>
        <tbody>{keys.data.map((k) => <tr key={k.id}><td className="strong">{k.name}</td><td className="code">{k.prefix}…</td><td className="wrap">{k.endpoints ? k.endpoints.map(name).join(", ") : k.writes ? "All endpoints" : "All endpoints that read data"}</td>
          <td>{k.per_minute ? `${k.per_minute.toLocaleString()} a minute` : "None"}</td><td><Expiry at={k.expires} /></td><td>{ago(k.last_used)}</td><td className="rowactions">{can && <><Button kind="quiet" onClick={() => setEdit(k)}>Change</Button><Button kind="quiet" onClick={() => setDrop(k)}>Revoke</Button></>}</td></tr>)}</tbody>
      </table></div>}
      {(adding || edit) && <KeyForm endpoints={ends.data ?? []} old={edit} onClose={() => { setAdding(false); setEdit(null); }} onDone={(k) => { setAdding(false); setEdit(null); if (k) setFresh(k); else toast("Changes saved"); keys.reload(); }} />}
      {fresh && <Dialog title="Copy the key now" onClose={() => setFresh(null)} foot={<Button kind="main" onClick={() => setFresh(null)}>I have copied it</Button>}>
        <p>This is the only time the full key is shown. Only a fingerprint of it is stored.</p>
        <div className="secret"><code>{fresh}</code><Copy text={fresh} /></div></Dialog>}
      {drop && <Confirm title={`Revoke ${drop.name}?`} action="Revoke key" onClose={() => setDrop(null)} onYes={async () => { await del(`/keys/${drop.id}`); toast("Key revoked"); keys.reload(); }}>
        <p>Applications that use this key are refused from now on.</p></Confirm>}
    </Page>
  );
}

const DAY = 86400;
const local = (at: number) => { const d = new Date(at * 1000); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`; };
const endOf = (day: string) => new Date(day + "T23:59:59").getTime() / 1000;

function Expiry({ at }: { at: number | null }) {
  if (!at) return <>Never</>;
  const left = at - Date.now() / 1000;
  const day = new Date(at * 1000).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
  return left <= 0 ? <span className="status bad">Expired {day}</span> : left < 14 * DAY ? <span className="status warn">{day}</span> : <>{day}</>;
}

function KeyForm({ endpoints, old, onClose, onDone }: { endpoints: EndpointRow[]; old: ApiKey | null; onClose: () => void; onDone: (key: string | null) => void }) {
  const [name, setName] = useState(old?.name ?? "");
  const [scope, setScope] = useState<"all" | "some">(old?.endpoints ? "some" : "all");
  const [writes, setWrites] = useState(!!old?.writes);
  const [picked, setPicked] = useState<number[]>(old?.endpoints?.filter((id) => endpoints.some((e) => e.id === id)) ?? []);
  const [ends, setEnds] = useState(old?.expires ? "date" : "never");
  const [day, setDay] = useState(local(old?.expires ?? Date.now() / 1000 + 90 * DAY));
  const [limit, setLimit] = useState(old?.per_minute ? String(old.per_minute) : "");
  const [error, setError] = useState("");
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const expires = ends === "never" ? null : ends === "date" ? (old?.expires && local(old.expires) === day ? old.expires : endOf(day)) : endOf(local(Date.now() / 1000 + +ends * DAY));
    const body = { name, endpoints: scope === "all" ? null : picked, expires, per_minute: limit ? +limit : null, writes: scope === "all" && writes };
    try {
      if (old) await put(`/keys/${old.id}`, body);
      onDone(old ? null : (await post<{ key: string }>("/keys", body)).key);
    } catch (x) {
      setError((x as Error).message);
    }
  };
  return (
    <Dialog title={old ? `Change ${old.name}` : "Create a key"} onClose={onClose} foot={<><Button onClick={onClose}>Cancel</Button><Button kind="main" type="submit" form="key">{old ? "Save changes" : "Create key"}</Button></>}>
      <form id="key" className="stack" onSubmit={submit}>
        <Field label="Which application is it for?">{(id) => <Input id={id} autoFocus required maxLength={80} placeholder="Mobile app" value={name} onChange={(e) => setName(e.target.value)} />}</Field>
        <Segmented label="What the key can call" value={scope} onChange={setScope} options={[["all", "All endpoints"], ["some", "Only some"]]} />
        {scope === "all" && <label className="check"><input type="checkbox" checked={writes} onChange={(e) => setWrites(e.target.checked)} />Also the endpoints that add, update or delete data</label>}
        {scope === "some" && <div className="checks">{endpoints.map((e) => <label key={e.id} className="check"><input type="checkbox" checked={picked.includes(e.id)}
          onChange={() => setPicked((p) => (p.includes(e.id) ? p.filter((x) => x !== e.id) : [...p, e.id]))} />{e.method} {e.path}</label>)}{!endpoints.length && <p className="none">There are no endpoints yet.</p>}</div>}
        <div className="grid">
          <Field label="Works until">{(id) => <Select id={id} value={ends} options={[["never", "It is revoked"], ["30", "30 days from now"], ["90", "90 days from now"], ["365", "One year from now"], ["date", "A date you choose"]]} onChange={(e) => setEnds(e.target.value)} />}</Field>
          {ends === "date" && <Field label="Last day">{(id) => <Input id={id} type="date" required value={day} onChange={(e) => setDay(e.target.value)} />}</Field>}
          <Field label="Most requests in a minute" help="Leave empty for no limit.">{(id) => <Input id={id} type="number" min={1} max={1000000} placeholder="No limit" value={limit} onChange={(e) => setLimit(e.target.value)} />}</Field>
        </div>
        {error && <Notice>{error}</Notice>}
      </form>
    </Dialog>
  );
}
