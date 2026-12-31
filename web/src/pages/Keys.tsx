import { type FormEvent, useState } from "react";
import { ago, type ApiKey, del, type EndpointRow, get, post } from "../api";
import { Button, Confirm, Copy, Dialog, Empty, Field, Input, Loading, Notice, Page, Segmented, useCan, useData, useToast } from "../ui";

export function Keys() {
  const can = useCan();
  const keys = useData(() => get<ApiKey[]>("/keys"), []);
  const ends = useData(() => get<EndpointRow[]>("/endpoints"), []);
  const [adding, setAdding] = useState(false);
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
        <thead><tr><th>Name</th><th>Starts with</th><th>Can call</th><th>Created</th><th>Last used</th><th><span className="sr">Actions</span></th></tr></thead>
        <tbody>{keys.data.map((k) => <tr key={k.id}><td className="strong">{k.name}</td><td className="code">{k.prefix}…</td><td className="wrap">{k.endpoints ? k.endpoints.map(name).join(", ") : "All endpoints"}</td>
          <td>{ago(k.created)}</td><td>{ago(k.last_used)}</td><td className="rowactions">{can && <Button kind="quiet" onClick={() => setDrop(k)}>Revoke</Button>}</td></tr>)}</tbody>
      </table></div>}
      {adding && <AddKey endpoints={ends.data ?? []} onClose={() => setAdding(false)} onDone={(k) => { setAdding(false); setFresh(k); keys.reload(); }} />}
      {fresh && <Dialog title="Copy the key now" onClose={() => setFresh(null)} foot={<Button kind="main" onClick={() => setFresh(null)}>I have copied it</Button>}>
        <p>This is the only time the full key is shown. Only a fingerprint of it is stored.</p>
        <div className="secret"><code>{fresh}</code><Copy text={fresh} /></div></Dialog>}
      {drop && <Confirm title={`Revoke ${drop.name}?`} action="Revoke key" onClose={() => setDrop(null)} onYes={async () => { await del(`/keys/${drop.id}`); toast("Key revoked"); keys.reload(); }}>
        <p>Applications that use this key are refused from now on.</p></Confirm>}
    </Page>
  );
}

function AddKey({ endpoints, onClose, onDone }: { endpoints: EndpointRow[]; onClose: () => void; onDone: (key: string) => void }) {
  const [name, setName] = useState("");
  const [scope, setScope] = useState<"all" | "some">("all");
  const [picked, setPicked] = useState<number[]>([]);
  const [error, setError] = useState("");
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    try {
      onDone((await post<{ key: string }>("/keys", { name, endpoints: scope === "all" ? null : picked })).key);
    } catch (x) {
      setError((x as Error).message);
    }
  };
  return (
    <Dialog title="Create a key" onClose={onClose} foot={<><Button onClick={onClose}>Cancel</Button><Button kind="main" type="submit" form="key">Create key</Button></>}>
      <form id="key" className="stack" onSubmit={submit}>
        <Field label="Which application is it for?">{(id) => <Input id={id} autoFocus required maxLength={80} placeholder="Mobile app" value={name} onChange={(e) => setName(e.target.value)} />}</Field>
        <Segmented label="What the key can call" value={scope} onChange={setScope} options={[["all", "All endpoints"], ["some", "Only some"]]} />
        {scope === "some" && <div className="checks">{endpoints.map((e) => <label key={e.id} className="check"><input type="checkbox" checked={picked.includes(e.id)}
          onChange={() => setPicked((p) => (p.includes(e.id) ? p.filter((x) => x !== e.id) : [...p, e.id]))} />{e.method} {e.path}</label>)}{!endpoints.length && <p className="none">There are no endpoints yet.</p>}</div>}
        {error && <Notice>{error}</Notice>}
      </form>
    </Dialog>
  );
}
