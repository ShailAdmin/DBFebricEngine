import { useRef } from "react";
import { bytes, count, get, lasting, mapOf, num, utc } from "./api";
import { LastUse } from "./Inventory";
import { Button, Link, Loading, Notice, Page, useData, useParam } from "./ui";

type Box = { key: string; kind: string; name: string; rid: string | null; main: boolean; area: string };
type Line = { a: string; b: string; what: string; flow: 0 | 1 | 2 };
type Drawing = { columns: { title: string; nodes: Box[] }[]; edges: Line[] };
type Facts = { id?: number; rid: string | null; kind: string; name: string; region: string; created?: number | null; size?: number | null; size_note?: string | null };
type Picture = { resource: Facts & { area: string; used_state?: "now" | "used" | "idle" | "never" | "" | null; used_at?: number | null; used_note?: string | null; act_at?: number | null; act_note?: string | null }; doors: { id: number; name: string; url: string; since: number | null; since_note: string | null; first_seen: number }[];
  flow: Drawing; shape: "way" | "around" | "alone"; map: Drawing | null; n: number; connected: (Facts & { ties: { to: string; what: string; out: boolean }[]; n_ties: number })[]; errors: { kind: string; error: string; n: number }[] };

// The picture is also saved as a file, so its looks are in the drawing and not in the style sheet.
const W = 184, H = 50, GAP = 72, ROW = 16, PAD = 20, HEAD = 26;
const HUE: Record<string, string> = { Network: "#6b7aa6", Access: "#8a5600", Entry: "#17764c", "Runs here": "#4450d6", Data: "#c2500f", "Also used": "#6b6f85" };
const FONT = "'Schibsted Grotesk Variable', system-ui, sans-serif";
const cut = (s: string, n: number) => (s.length > n ? s.slice(0, n - 1) + "…" : s);

function Diagram({ d, label, file, to }: { d: Drawing; label: string; file: string; to: (rid: string) => string }) {
  const svg = useRef<SVGSVGElement>(null);
  const titled = d.columns.some((c) => c.title), top = PAD + (titled ? HEAD : 0);
  const tall = Math.max(...d.columns.map((c) => c.nodes.length)) * (H + ROW) - ROW;
  const width = PAD * 2 + d.columns.length * W + (d.columns.length - 1) * GAP, height = top + tall + PAD;
  const at = new Map<string, { x: number; y: number; col: number; box: Box }>();
  d.columns.forEach((c, i) => { const own = c.nodes.length * (H + ROW) - ROW; c.nodes.forEach((n, j) => at.set(n.key, { x: PAD + i * (W + GAP), y: top + (titled ? 0 : (tall - own) / 2) + j * (H + ROW), col: i, box: n })); });
  const way = (e: Line) => {
    const a = at.get(e.a)!, b = at.get(e.b)!, ay = a.y + H / 2, by = b.y + H / 2;
    if (a.col === b.col) { const x = a.x + W, out = 26 + Math.min(30, Math.abs(ay - by) / 8); return `M${x} ${ay}C${x + out} ${ay} ${x + out} ${by} ${x + 3} ${by}`; }
    const right = a.col < b.col, x1 = right ? a.x + W : a.x, x2 = right ? b.x - 3 : b.x + W + 3, bend = (right ? 1 : -1) * Math.abs(x2 - x1) / 2;
    const step = right ? 1 : -1;
    if (Math.abs(a.col - b.col) > 1) { // a long way goes between the boxes of the columns on its way, never behind one
      const boxes = d.columns.slice(Math.min(a.col, b.col) + 1, Math.max(a.col, b.col)).flatMap((c) => c.nodes.map((n) => at.get(n.key)!.y)), mid = (ay + by) / 2;
      const y = [mid, ...boxes.flatMap((v) => [v - ROW / 2, v + H + ROW / 2])].filter((v) => boxes.every((o) => v < o - 4 || v > o + H + 4)).sort((p, q) => Math.abs(p - mid) - Math.abs(q - mid))[0];
      const in1 = x1 + step * (GAP - 6), in2 = x2 - step * (GAP - 9), half = step * GAP / 2;
      return `M${x1} ${ay}C${x1 + half} ${ay} ${in1 - half} ${y} ${in1} ${y}L${in2} ${y}C${in2 + half} ${y} ${x2 - half} ${by} ${x2} ${by}`;
    }
    return `M${x1} ${ay}C${x1 + bend} ${ay} ${x2 - bend} ${by} ${x2} ${by}`;
  };
  const save = () => {
    const copy = svg.current!.cloneNode(true) as SVGSVGElement;
    copy.removeAttribute("style");
    copy.querySelectorAll("a").forEach((a) => { const g = document.createElementNS("http://www.w3.org/2000/svg", "g"); g.append(...Array.from(a.childNodes)); a.replaceWith(g); });
    const url = URL.createObjectURL(new Blob([new XMLSerializer().serializeToString(copy)], { type: "image/svg+xml" }));
    const a = document.createElement("a"); a.href = url; a.download = `${file.replace(/[^\w.-]+/g, "-").slice(0, 80)}.svg`; a.click();
    setTimeout(() => URL.revokeObjectURL(url), 5000);
  };
  const some = (f: number) => d.edges.some((e) => e.flow === f);
  return <>
    <div className="diagram" tabIndex={0} role="group" aria-label={label}>
      <svg ref={svg} xmlns="http://www.w3.org/2000/svg" width={width} height={height} viewBox={`0 0 ${width} ${height}`} fontFamily={FONT} style={{ width: "100%", maxWidth: width, minWidth: Math.round(width * 0.72), height: "auto" }}>
        <title>{label}</title>
        <defs>{[["go", "#4450d6"], ["may", "#8a5600"]].map(([id, c]) => <marker key={id} id={`${file}-${id}`.replace(/[^\w-]/g, "")} viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto"><path d="M0 0L8 4L0 8z" fill={c} /></marker>)}</defs>
        <rect width={width} height={height} fill="#fff" />
        {d.columns.map((c, i) => c.title && <text key={c.title} x={PAD + i * (W + GAP)} y={PAD + 10} fontSize="12.5" fontWeight="600" fill="#596184">{c.title}</text>)}
        {d.edges.filter((e) => at.has(e.a) && at.has(e.b)).sort((a, b) => a.flow - b.flow).map((e) => <path key={e.a + "|" + e.b} d={way(e)} fill="none" stroke={e.flow === 1 ? "#4450d6" : e.flow === 2 ? "#8a5600" : "#b9c0da"} strokeWidth={e.flow ? 1.6 : 1.2} strokeDasharray={e.flow === 2 ? "5 4" : undefined}
          markerEnd={e.flow ? `url(#${`${file}-${e.flow === 1 ? "go" : "may"}`.replace(/[^\w-]/g, "")})` : undefined}><title>{`${at.get(e.a)!.box.name} ${e.what} ${at.get(e.b)!.box.name}`}</title></path>)}
        {[...at.values()].map(({ x, y, box: n }) => {
          const inner = <><rect x={x} y={y} width={W} height={H} rx="7" fill={n.main ? "#e8eafd" : "#fff"} stroke={n.main ? "#4450d6" : "#b9c0da"} strokeWidth={n.main ? 2 : 1} /><rect x={x + 7} y={y + 9} width="4" height={H - 18} rx="2" fill={HUE[n.area] ?? HUE["Also used"]} />
            <text x={x + 20} y={y + 21} fontSize="13.5" fontWeight="620" fill="#1c2250">{cut(n.name, 20)}</text><text x={x + 20} y={y + 38} fontSize="11.5" fill="#596184">{cut(n.kind, 26)}</text><title>{`${n.name}, ${n.kind}`}</title></>;
          return n.rid && !n.main ? <a key={n.key} href={to(n.rid)} onClick={(e) => { if (e.metaKey || e.ctrlKey || e.shiftKey) return; e.preventDefault(); history.pushState(null, "", to(n.rid!)); window.dispatchEvent(new PopStateEvent("popstate")); window.scrollTo(0, 0); }}>{inner}</a> : <g key={n.key}>{inner}</g>;
        })}
      </svg>
    </div>
    <div className="between"><p className="lines">{some(1) && <span><Mark c="#4450d6" />Requests or data go this way</span>}{some(2) && <span><Mark c="#8a5600" dash />May reach it, says a security group</span>}{some(0) && <span><Mark c="#b9c0da" />Belongs together</span>}</p><Button onClick={save}>Save the picture</Button></div></>;
}
const Mark = ({ c, dash }: { c: string; dash?: boolean }) => <svg width="26" height="8" aria-hidden="true"><path d="M0 4H26" stroke={c} strokeWidth="2" strokeDasharray={dash ? "5 4" : undefined} /></svg>;

const SHAPE = {
  way: "How requests and data go through it, from the left to the right.",
  around: "No requests go through this kind of resource itself. This shows what belongs to it, and how requests and data go through that.",
  alone: "Its settings name no other resource, so there is no way to draw. If this service was updated since the last scan, scan the account again.",
};

export function MapPage() {
  const [target] = useParam("target"), [account] = useParam("account"), [rid] = useParam("rid");
  const { data: d, error } = useData(() => get<Picture>(`/map?${new URLSearchParams({ target, account, rid })}`), [target, account, rid]);
  if (!d) return <Page title="Connections">{error ? <Notice>{error}</Notice> : <Loading />}</Page>;
  const r = d.resource, to = (x: string) => mapOf(+target, account, x), door = d.doors[0];
  return (
    <Page title={r.name} sub={`${r.kind}${r.region && r.region !== "global" ? `, ${r.region}` : ""}`} actions={<><Link className="btn" to="/applications">Applications</Link><Link className="btn" to="/inventory">Inventory</Link></>}>
      <section className="panel"><dl className="tally words">
        <div><dt>Created</dt><dd>{r.created ? utc(r.created) : door?.since && door.since_note === "Created" ? utc(door.since) : "Not available"}</dd></div>
        {door && door.since_note !== "Created" && door.since && <div><dt>{door.since_note}</dt><dd>{utc(door.since)}</dd><small>{lasting(door.since)}</small></div>}
        {typeof r.size === "number" && <div><dt>{r.size_note}</dt><dd>{bytes(r.size)}</dd></div>}
        <div><dt>Connected resources</dt><dd>{num(d.n)}</dd></div></dl>
        {r.used_state !== undefined && <LastUse r={{ used_state: r.used_state, used_at: r.used_at ?? null, used_note: r.used_note ?? null, act_at: r.act_at ?? null, act_note: r.act_note ?? null }} />}
        {d.doors.map((x) => <p key={x.id}><a href={x.url} target="_blank" rel="noreferrer">{x.url}</a></p>)}
        {r.rid && <code className="rid">{r.rid}</code>}</section>
      {d.errors.length > 0 && <Notice tone="warn">Some connections in this account could not be read, so there may be more.{d.errors.map((e) => <div key={e.kind + e.error}>{e.kind}: {e.error}</div>)}</Notice>}
      <section className="panel"><h2>Flow diagram</h2><p className="small">{SHAPE[d.shape]}</p><Diagram d={d.flow} label={`Flow diagram of ${r.name}`} file={`flow-${r.name}`} to={to} /></section>
      {d.map && <section className="panel"><h2>Resource map</h2><p className="small">Everything that it is connected with, and what those belong to. Press a box to see its own map.</p><Diagram d={d.map} label={`Resource map of ${r.name}`} file={`map-${r.name}`} to={to} /></section>}
      <section className="panel"><h2>Connected resources</h2>{!d.connected.length ? <p className="none">No connection was found. If this service was updated since the last scan, scan the account again.</p> : <>
        <div className="scroll"><table className="list tight"><thead><tr><th>Resource</th><th>Connection</th><th>Created</th><th className="num">Size</th></tr></thead>
          <tbody>{d.connected.map((c, i) => <tr key={(c.rid ?? "") + i}><td className="wrap">{c.rid ? <Link to={to(c.rid)}>{c.name}</Link> : <b>{c.name}</b>}<div className="small">{c.kind}</div></td>
            <td className="wrap">{c.ties.map((t, j) => <div key={j} className="small">{t.out ? <>{t.what} <b>{t.to}</b></> : <><b>{t.to}</b> {t.what} this</>}</div>)}{c.n_ties > c.ties.length && <div className="small">and {num(c.n_ties - c.ties.length)} more</div>}</td>
            <td>{c.created ? utc(c.created) : "Not available"}</td><td style={{ textAlign: "right", whiteSpace: "nowrap" }}>{typeof c.size === "number" ? bytes(c.size) : "–"}</td></tr>)}</tbody></table></div>
        {d.n > d.connected.length && <p className="small">The first {num(d.connected.length)} of {count(d.n, "resource")}.</p>}</>}
        <p className="small">This comes from the settings of the resources. What an application calls in its own code, such as another company's service, does not show here.</p></section>
    </Page>
  );
}
