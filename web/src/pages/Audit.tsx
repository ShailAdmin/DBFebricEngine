import { useEffect, useState } from "react";
import { BASE, type AuditLine, get, when } from "../api";
import { Button, Empty, Input, Loading, Notice, Page } from "../ui";

export function Audit() {
  const [q, setQ] = useState("");
  const [rows, setRows] = useState<AuditLine[] | null>(null);
  const [more, setMore] = useState(false);
  const [error, setError] = useState("");
  const url = `/audit?q=${encodeURIComponent(q)}`;
  useEffect(() => {
    let live = true;
    const t = setTimeout(() => get<AuditLine[]>(url).then((r) => { if (live) { setRows(r); setMore(r.length === 100); setError(""); } }, (e: Error) => live && setError(e.message)), q ? 250 : 0);
    return () => { live = false; clearTimeout(t); };
  }, [url]);
  const older = async () => {
    try {
      const r = await get<AuditLine[]>(`${url}&before=${rows!.at(-1)!.id}`);
      setRows([...rows!, ...r]);
      setMore(r.length === 100);
    } catch (e) {
      setError((e as Error).message);
    }
  };
  return (
    <Page title="Audit log" sub="Who signed in, changed something or ran a migration. Nobody can edit it here." actions={<a className="btn" href={`${BASE}/internal/audit/file?q=${encodeURIComponent(q)}`} download>Download as CSV</a>}>
      <Input type="search" className="find" aria-label="Search the audit log" placeholder="Search by person, activity or name" value={q} onChange={(e) => setQ(e.target.value)} />
      {error && <Notice>{error}</Notice>}
      {!rows && !error && <Loading />}
      {rows?.length === 0 && <Empty title={q ? "Nothing matches" : "Nothing yet"}>{q ? "Try a shorter search." : "Activities from now on are listed here."}</Empty>}
      {!!rows?.length && <div className="scroll"><table className="list">
        <thead><tr><th>When</th><th>Who</th><th>What</th><th>Name</th><th>Detail</th><th>From address</th></tr></thead>
        <tbody>{rows.map((r) => <tr key={r.id}><td>{when(r.at)}</td><td className="strong">{r.actor}</td><td>{r.action}</td><td className="wrap">{r.target}</td><td className="wrap small">{r.detail}</td><td>{r.client}</td></tr>)}</tbody>
      </table></div>}
      {more && <div><Button onClick={older}>Show older</Button></div>}
    </Page>
  );
}
