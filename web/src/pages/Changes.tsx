import type { Change, Column, ColType, MapColumn } from "../api";
import { Button, Icon, Input, Select } from "../ui";

const TEXT = new Set(["string", "text"]);
const DATES = new Set(["date", "datetime", "datetimetz"]);
const CHOICES: [Change["do"], string][] = [
  ["mask", "Mask with ***"], ["email", "Mask an email address"], ["hash", "Scramble"], ["empty", "Leave empty"], ["template", "Combine columns"], ["replace", "Replace values"],
  ["fixed", "Always write"], ["fill", "If empty, write"], ["trim", "Trim spaces"], ["upper", "Make upper case"], ["lower", "Make lower case"], ["year", "Keep only the year"],
];
const ABOUT: Partial<Record<Change["do"], string>> = {
  email: "asha@example.com becomes a***@example.com.",
  hash: "Becomes 64 letters and digits. The same value always gives the same result, so rows can still be matched.",
  empty: "The target column gets no value.",
  year: "1990-05-06 becomes 1990-01-01.",
  template: "Write column names in braces.",
};
const start = (kind: Change["do"], from: string): Change => ({ do: kind, ...(kind === "mask" ? { keep: 4 } : kind === "fixed" || kind === "fill" ? { value: "" } : kind === "replace" ? { pairs: [{ from: "", to: "" }] } : kind === "template" ? { text: `{${from}} ` } : {}) });

/** The type a new column gets for the changed value. The server works it out the same way. */
export function typeAfter(before: ColType, change?: Change): ColType {
  if (!change) return before;
  if (change.do === "hash") return { kind: "string", length: 64 };
  if (change.do === "template" || ((change.do === "mask" || change.do === "email") && !TEXT.has(before.kind))) return { kind: "text" };
  const values = change.do === "replace" ? change.pairs!.map((p) => p.to) : change.do === "fixed" || change.do === "fill" ? [change.value ?? ""] : [];
  return before.kind === "string" && before.length ? { ...before, length: Math.max(before.length, ...values.map((v) => v.length)) } : before;
}

export function Changes({ columns, mapped, onEdit }: { columns: Column[]; mapped: MapColumn[]; onEdit: (source: string, patch: Partial<MapColumn>) => void }) {
  const used = mapped.filter((c) => c.change);
  const free = mapped.filter((c) => !c.change);
  const allowed = (source: string, now?: string) => {
    const kind = columns.find((c) => c.name === source)?.type.kind ?? "";
    return CHOICES.filter(([v]) => v === now || !((["trim", "upper", "lower", "email"].includes(v) && !TEXT.has(kind)) || (v === "year" && !DATES.has(kind))));
  };
  const swap = (from: MapColumn, to: string) => {
    onEdit(from.source, { change: undefined });
    onEdit(to, { change: allowed(to).some(([v]) => v === from.change!.do) ? from.change : start("mask", to) });
  };
  return (
    <div className="filters">
      {used.map((c) => {
        const ch = c.change!;
        const set = (patch: Partial<Change>) => onEdit(c.source, { change: { ...ch, ...patch } });
        return (
          <div key={c.source} className="change">
            <div className="filter">
              <Select aria-label="Column to change" value={c.source} options={[c, ...free].map((x) => [x.source, x.target === x.source ? x.source : `${x.source} into ${x.target}`])} onChange={(e) => swap(c, e.target.value)} />
              <Select aria-label={`Change to ${c.source}`} value={ch.do} options={allowed(c.source, ch.do)} onChange={(e) => onEdit(c.source, { change: start(e.target.value as Change["do"], c.source) })} />
              {ch.do === "mask" && <label className="keep">Keep the last <Input type="number" min={0} max={20} value={ch.keep ?? 0} onChange={(e) => set({ keep: Math.min(20, Math.max(0, Math.round(+e.target.value))) })} /></label>}
              {(ch.do === "fixed" || ch.do === "fill") && <Input aria-label="Value to write" placeholder="value" value={ch.value ?? ""} onChange={(e) => set({ value: e.target.value })} />}
              {ch.do === "template" && <Input aria-label="How to combine" placeholder="{first_name} {last_name}" value={ch.text ?? ""} onChange={(e) => set({ text: e.target.value })} />}
              <button type="button" className="plain" aria-label={`Remove the change to ${c.source}`} onClick={() => onEdit(c.source, { change: undefined })}><Icon name="close" /></button>
            </div>
            {ch.do === "replace" && <div className="pairs">{ch.pairs!.map((p, i) => <div key={i}>
              <Input aria-label="Value to replace" placeholder="M" value={p.from} onChange={(e) => set({ pairs: ch.pairs!.map((x, j) => (j === i ? { ...x, from: e.target.value } : x)) })} /><span>becomes</span>
              <Input aria-label="New value" placeholder="Male" value={p.to} onChange={(e) => set({ pairs: ch.pairs!.map((x, j) => (j === i ? { ...x, to: e.target.value } : x)) })} />
              <button type="button" className="plain" aria-label="Remove this value" disabled={ch.pairs!.length === 1} onClick={() => set({ pairs: ch.pairs!.filter((_, j) => j !== i) })}><Icon name="close" /></button></div>)}
              <button type="button" className="linkish" onClick={() => set({ pairs: [...ch.pairs!, { from: "", to: "" }] })}>Add another value</button></div>}
            {ABOUT[ch.do] && <p className="help">{ABOUT[ch.do]}</p>}
          </div>
        );
      })}
      <Button icon="plus" disabled={!free.length} onClick={() => { const c = free.find((x) => /mail|phone|mobile|name|address|birth|dob/i.test(x.source)) ?? free.find((x) => !columns.find((k) => k.name === x.source)?.pk) ?? free[0]; onEdit(c.source, { change: start(/mail/i.test(c.source) && allowed(c.source).some(([v]) => v === "email") ? "email" : "mask", c.source) }); }}>Add a change</Button>
    </div>
  );
}
