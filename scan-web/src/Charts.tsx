import { type ReactNode, useEffect, useRef, useState } from "react";
import { type Level, LEVELS, num } from "./api";

type Levels = Record<Level, number>;
const Cap = (l: string) => l[0].toUpperCase() + l.slice(1);
const utcDay = (at: number, year = false) => new Date(at * 1000).toLocaleDateString(undefined, { day: "numeric", month: "short", timeZone: "UTC", ...(year && { year: "numeric" }) });

/** How wide a chart may be. Text in it keeps its size on every screen. */
function useWidth(): [React.RefObject<HTMLDivElement | null>, number] {
  const ref = useRef<HTMLDivElement>(null), [w, set] = useState(600);
  useEffect(() => {
    if (!ref.current) return;
    const o = new ResizeObserver(([e]) => set(Math.max(240, Math.round(e.contentRect.width))));
    o.observe(ref.current);
    return () => o.disconnect();
  }, []);
  return [ref, w];
}
/** The top of an axis, which can be cut into four whole parts. */
const nice = (n: number) => { for (let p = 1; ; p *= 10) { const top = [1.2, 1.6, 2, 2.4, 3.2, 4, 6, 8, 10].map((x) => Math.round(x * p)).find((x) => x >= n && x % 4 === 0); if (top) return top; } };
const tone = (score: number) => (score >= 80 ? "good" : score >= 50 ? "mid" : "low");

/** A score as a ring. The number in it says the same as the ring. */
export function Ring({ score, size = 92, label }: { score: number; size?: number; label: string }) {
  const r = size / 2 - size * .055, c = 2 * Math.PI * r;
  return <div className={"ring " + tone(score)} style={{ width: size, height: size, fontSize: size * .3 }} role="img" aria-label={`${label}: ${score} of 100`}>
    <svg viewBox={`0 0 ${size} ${size}`} aria-hidden="true"><circle cx={size / 2} cy={size / 2} r={r} strokeWidth={size * .09} className="track" />
      {score > 0 && <circle cx={size / 2} cy={size / 2} r={r} strokeWidth={size * .09} className="fill" strokeLinecap="round" strokeDasharray={`${(c * Math.min(100, score)) / 100} ${c}`} transform={`rotate(-90 ${size / 2} ${size / 2})`} />}</svg><b>{score}</b></div>;
}

export function Legend({ of = LEVELS }: { of?: Level[] }) {
  return <ul className="legend">{of.map((l) => <li key={l}><i className={"c-" + l} />{Cap(l)}</li>)}</ul>;
}

/** One whole, split by how serious the parts are. */
export function LevelBar({ levels, most, label }: { levels: Levels; most?: number; label: string }) {
  const sum = LEVELS.reduce((n, l) => n + levels[l], 0);
  return <div className="levelbar" role="img" aria-label={`${label}: ${LEVELS.map((l) => `${levels[l]} ${l}`).join(", ")}`} title={LEVELS.filter((l) => levels[l]).map((l) => `${num(levels[l])} ${l}`).join(", ") || "Nothing open"}>
    {sum > 0 && <div style={{ width: `${Math.max(3, (100 * sum) / (most || sum))}%` }}>{LEVELS.filter((l) => levels[l]).map((l) => <i key={l} className={"c-" + l} style={{ flexGrow: levels[l] }} />)}</div>}</div>;
}

export function Donut({ levels }: { levels: Levels }) {
  const sum = LEVELS.reduce((n, l) => n + levels[l], 0), r = 62, c = 2 * Math.PI * r;
  const parts = LEVELS.filter((l) => levels[l]), gap = parts.length > 1 ? 3 : 0;
  let at = 0;
  return <div className="donut" role="img" aria-label={`${sum} open: ${LEVELS.map((l) => `${levels[l]} ${l}`).join(", ")}`}>
    <svg viewBox="0 0 160 160" aria-hidden="true"><circle cx="80" cy="80" r={r} className="track" />
      {parts.map((l) => { const part = (c * levels[l]) / sum, from = at; at += part; return <circle key={l} cx="80" cy="80" r={r} className={"s-" + l} strokeDasharray={`${Math.max(1.5, part - gap)} ${c}`} strokeDashoffset={-from} transform="rotate(-90 80 80)"><title>{`${Cap(l)}: ${num(levels[l])}`}</title></circle>; })}</svg>
    <div><b>{num(sum)}</b><span>open</span></div></div>;
}

type Day = { at: number } & Levels;
export function Trend({ days }: { days: Day[] }) {
  const [ref, w] = useWidth(), [on, setOn] = useState<number | null>(null);
  const h = 210, left = 44, right = 8, top = 10, bottom = 26, last = days.length - 1;
  const total = (d: Day) => LEVELS.reduce((n, l) => n + d[l], 0), max = nice(Math.max(1, ...days.map(total)));
  const x = (i: number) => left + ((w - left - right) * i) / Math.max(1, last), y = (v: number) => top + (h - top - bottom) * (1 - v / max);
  const order = [...LEVELS].reverse();  // the most serious lie on top, where a change shows best
  const base = days.map(() => 0);
  const areas = order.map((l) => { const low = [...base]; days.forEach((d, i) => { base[i] += d[l]; }); const high = [...base];
    return { l, d: `M${high.map((v, i) => `${x(i).toFixed(1)},${y(v).toFixed(1)}`).join("L")}L${low.map((v, i) => `${x(i).toFixed(1)},${y(v).toFixed(1)}`).reverse().join("L")}Z`, line: `M${high.map((v, i) => `${x(i).toFixed(1)},${y(v).toFixed(1)}`).join("L")}` }; });
  const every = Math.max(1, Math.ceil(days.length / Math.max(2, Math.floor((w - left) / 90))));
  const d = on === null ? null : days[on];
  return <div className="chart" ref={ref}>
    <svg width={w} height={h} role="img" tabIndex={0} aria-label={`Open findings by day, from ${total(days[0])} to ${total(days[last])}. Use the arrow keys to read each day.`}
      onPointerMove={(e) => { const box = e.currentTarget.getBoundingClientRect(); setOn(Math.max(0, Math.min(last, Math.round(((e.clientX - box.left - left) / (w - left - right)) * last)))); }} onPointerLeave={() => setOn(null)} onBlur={() => setOn(null)}
      onKeyDown={(e) => { const step = { ArrowLeft: -1, ArrowRight: 1 }[e.key]; if (step) { e.preventDefault(); setOn((i) => Math.max(0, Math.min(last, (i ?? last) + step))); } }}>
      {[0, .25, .5, .75, 1].map((f) => <g key={f}><line x1={left} x2={w - right} y1={y(max * f)} y2={y(max * f)} className="grid" /><text x={left - 8} y={y(max * f) + 4} textAnchor="end">{num(max * f)}</text></g>)}
      {areas.map((a) => <g key={a.l}><path d={a.d} className={"f-" + a.l} /><path d={a.line} className="seam" /></g>)}
      {days.map((p, i) => i % every === 0 && (last - i >= every / 2 || i === last) && <text key={p.at} x={x(i)} y={h - 6} textAnchor={i === 0 ? "start" : i === last ? "end" : "middle"}>{utcDay(p.at)}</text>)}
      {on !== null && <line x1={x(on)} x2={x(on)} y1={top} y2={h - bottom} className="cross" />}
    </svg>
    {d && <Tip x={x(on!)} w={w}><b>{utcDay(d.at, true)}</b>{LEVELS.map((l) => <span key={l}><i className={"c-" + l} />{Cap(l)}<em>{num(d[l])}</em></span>)}<span>All<em>{num(total(d))}</em></span></Tip>}
  </div>;
}

function Tip({ x, w, children }: { x: number; w: number; children: ReactNode }) {
  return <div className="tip" role="status" style={x > w / 2 ? { right: w - x + 10 } : { left: x + 10 }}>{children}</div>;
}

/** What came and what went in each week, above and below one line. */
export function Weeks({ weeks }: { weeks: { at: number; new: number; closed: number }[] }) {
  const [ref, w] = useWidth(), [on, setOn] = useState<number | null>(null);
  const h = 210, left = 40, bottom = 26, top = 10, half = (h - top - bottom) / 2, mid = top + half, max = nice(Math.max(1, ...weeks.map((x) => Math.max(x.new, x.closed))));
  const band = (w - left) / weeks.length, bar = Math.min(22, band * .62), size = (v: number) => (half * v) / max;
  const column = (i: number, v: number, up: boolean) => { const t = size(v), r = Math.min(4, t, bar / 2), a = left + band * i + (band - bar) / 2, s = up ? -1 : 1, b = mid + s;
    return `M${a},${b}v${s * (t - r)}q0,${s * r} ${r},${s * r}h${bar - 2 * r}q${r},0 ${r},${-s * r}v${-s * (t - r)}z`; };
  const every = Math.ceil(weeks.length / Math.max(2, Math.floor((w - left) / 64)));
  return <div className="chart" ref={ref}>
    <svg width={w} height={h} role="group" aria-label="New and closed findings by week">
      {[1, .5, 0, -.5, -1].map((f) => <g key={f}><line x1={left} x2={w} y1={mid - half * f} y2={mid - half * f} className={f ? "grid" : "zero"} /><text x={left - 8} y={mid - half * f + 4} textAnchor="end">{num(Math.abs(max * f))}</text></g>)}
      {weeks.map((k, i) => <g key={k.at} tabIndex={0} role="img" aria-label={`Week of ${utcDay(k.at)}: ${k.new} new, ${k.closed} closed`} onPointerEnter={() => setOn(i)} onPointerLeave={() => setOn(null)} onFocus={() => setOn(i)} onBlur={() => setOn(null)}>
        <rect x={left + band * i} y={top} width={band} height={h - top - bottom} className={on === i ? "band on" : "band"} />{k.new > 0 && <path d={column(i, k.new, true)} className="w-new" />}{k.closed > 0 && <path d={column(i, k.closed, false)} className="w-closed" />}
        {i % every === 0 && <text x={left + band * (i + .5)} y={h - 6} textAnchor="middle">{utcDay(k.at)}</text>}</g>)}
    </svg>
    {on !== null && <Tip x={left + band * (on + .5)} w={w}><b>Week of {utcDay(weeks[on].at)}</b><span><i className="w-new" />New<em>{num(weeks[on].new)}</em></span><span><i className="w-closed" />Closed<em>{num(weeks[on].closed)}</em></span></Tip>}
  </div>;
}

/** The numbers of a chart, for those who would rather read them. */
export function Numbers({ head, rows }: { head: string[]; rows: (string | number)[][] }) {
  return <details className="numbers"><summary>Show as a table</summary><div className="scroll"><table className="list tight"><thead><tr>{head.map((x, i) => <th key={x} className={i ? "num" : ""}>{x}</th>)}</tr></thead>
    <tbody>{rows.map((r) => <tr key={r[0]}>{r.map((v, i) => <td key={i} className={i ? "num" : ""}>{typeof v === "number" ? num(v) : v}</td>)}</tr>)}</tbody></table></div></details>;
}
export const dayText = utcDay;
