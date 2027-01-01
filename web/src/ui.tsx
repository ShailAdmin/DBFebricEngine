import {
  createContext, type ButtonHTMLAttributes, type InputHTMLAttributes, type ReactNode, type SelectHTMLAttributes,
  useCallback, useContext, useEffect, useId, useLayoutEffect, useRef, useState,
} from "react";

import { BASE } from "./api";

// ---- routing ---------------------------------------------------------------
let guard: (() => boolean) | null = null;
export function setLeaveGuard(fn: (() => boolean) | null) {
  guard = fn;
}
export function go(path: string, replace = false) {
  if (guard && !guard()) return;
  guard = null;
  history[replace ? "replaceState" : "pushState"](null, "", BASE + path);
  window.dispatchEvent(new PopStateEvent("popstate"));
  window.scrollTo(0, 0);
}
export function usePath(): string {
  const now = () => location.pathname.slice(BASE.length) || "/";
  const [path, set] = useState(now);
  useEffect(() => {
    const on = () => set(now());
    window.addEventListener("popstate", on);
    return () => window.removeEventListener("popstate", on);
  }, []);
  return path;
}
export function Link({ to, children, className, ...rest }: { to: string; children: ReactNode; className?: string } & Record<string, unknown>) {
  return (
    <a href={BASE + to} className={className} {...rest} onClick={(e) => {
      if (e.metaKey || e.ctrlKey || e.shiftKey || e.button) return;
      e.preventDefault();
      go(to);
    }}>{children}</a>
  );
}

// ---- roles -----------------------------------------------------------------
export type Role = "reader" | "maintainer" | "admin";
const RANK: Record<Role, number> = { reader: 0, maintainer: 1, admin: 2 };
export const RoleCtx = createContext<Role>("reader");
/** Whether the signed-in person may do something. The server checks again. */
export function useCan(needed: Role = "maintainer") {
  return RANK[useContext(RoleCtx)] >= RANK[needed];
}

// ---- the organisation, in the hosted service -------------------------------
export type Org = { name: string; slug: string; terms: string; privacy: string; email: boolean; plan?: string; state?: "active" | "late" | "stopped"; until?: number | null; trial?: boolean; grace_days?: number; ip?: string };
export const OrgCtx = createContext<Org | null>(null);
export const useOrg = () => useContext(OrgCtx);

// ---- data ------------------------------------------------------------------
export function useData<T>(load: () => Promise<T>, deps: unknown[]): { data: T | null; error: string | null; reload: () => void; loading: boolean } {
  const [state, set] = useState<{ data: T | null; error: string | null; loading: boolean }>({ data: null, error: null, loading: true });
  const [tick, bump] = useState(0);
  useEffect(() => {
    let live = true;
    set((s) => ({ ...s, loading: true }));
    load().then(
      (data) => live && set({ data, error: null, loading: false }),
      (e: Error) => live && set({ data: null, error: e.message, loading: false }),
    );
    return () => { live = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, tick]);
  return { ...state, reload: useCallback(() => bump((n) => n + 1), []) };
}

// ---- toasts ----------------------------------------------------------------
type Toast = { id: number; text: string; bad: boolean };
const ToastCtx = createContext<(text: string, bad?: boolean) => void>(() => {});
export const useToast = () => useContext(ToastCtx);
export function Toasts({ children }: { children: ReactNode }) {
  const [list, set] = useState<Toast[]>([]);
  const push = useCallback((text: string, bad = false) => {
    const id = Math.random();
    set((l) => [...l.slice(-2), { id, text, bad }]);
    setTimeout(() => set((l) => l.filter((t) => t.id !== id)), bad ? 9000 : 3500);
  }, []);
  return (
    <ToastCtx.Provider value={push}>
      {children}
      <div className="toasts" role="status" aria-live="polite">
        {list.map((t) => (
          <div key={t.id} className={"toast" + (t.bad ? " bad" : "")}>
            <span>{t.text}</span>
            <button className="plain" aria-label="Dismiss" onClick={() => set((l) => l.filter((x) => x.id !== t.id))}><Icon name="close" /></button>
          </div>
        ))}
      </div>
    </ToastCtx.Provider>
  );
}

// ---- pieces ----------------------------------------------------------------
const PATHS: Record<string, string> = {
  close: "M4 4l8 8M12 4l-8 8", plus: "M8 3v10M3 8h10", trash: "M3 4.500h10M6.500 4.500V3h3v1.500M4.500 4.500l.6 8.500h5.800l.6-8.500", play: "M5 3.500v9l7-4.500z",
  stop: "M4.500 4.500h7v7h-7z", copy: "M5.500 5.500V3h7.500v7.500h-2.500M3 5.500h7.500V13H3z", check: "M3 8.500l3.200 3L13 4.500", edit: "M3 13l.7-3L10.500 3.200l2.300 2.300L6 12.300z",
  database: "M3 4.200C3 3 5.200 2.200 8 2.200s5 .8 5 2-2.200 2-5 2-5-.8-5-2zM3 4.200v7.600c0 1.200 2.200 2 5 2s5-.8 5-2V4.200M3 8c0 1.200 2.200 2 5 2s5-.8 5-2",
  move: "M2 5h9M8.500 2.500L11 5 8.500 7.500M14 11H5M7.500 8.500L5 11l2.500 2.500", api: "M5.500 3.500L2 8l3.500 4.500M10.500 3.500L14 8l-3.500 4.500", key: "M9.500 9.500a3.300 3.300 0 1 0-3-3L2.500 10.500V13H5v-1.500h1.500V10l.5-.5z",
  help: "M8 2.500a5.500 5.500 0 1 0 0 11 5.500 5.500 0 0 0 0-11zM6.400 6.500c0-2 3.300-2 3.300 0 0 1.300-1.700 1.300-1.700 2.600M8 11.100v.1",
  book: "M8 4C6.500 3 4.500 2.700 2.500 3v9.500c2-.3 4 0 5.500 1 1.500-1 3.500-1.300 5.500-1V3c-2-.3-4 0-5.500 1zM8 4v9.500",
  log: "M4 2.500h8v11H4zM6 5.500h4M6 8h4M6 10.500h2.500", clock: "M8 2.500a5.500 5.500 0 1 0 0 11 5.500 5.500 0 0 0 0-11zM8 5v3.200l2 1.300",
  pulse: "M2 8.500h2.800L6.500 4l3 8.500 1.700-4H14", gear: "M2.500 4.500h5M11 4.500h2.500M2.500 11.500h2.500M8.500 11.500h5M9.200 3v3M6.800 10v3",
  card: "M2 4h12v8.500H2zM2 7h12M4.500 10h3", inbox: "M2.500 9.500L4 3.500h8l1.500 6v3h-11zM2.500 9.500H6l1 1.500h2l1-1.500h3.500",
  mail: "M2.500 4h11v8.500h-11zM2.500 4.500L8 9l5.500-4.500",
  home: "M2.500 7.500L8 3l5.500 4.500M4 6.500V13h8V6.500", users: "M6 7.500a2.300 2.300 0 1 0 0-4.600 2.300 2.300 0 0 0 0 4.600zM1.800 13c.3-2.200 2-3.500 4.200-3.500s3.900 1.300 4.200 3.500M10.500 3.200a2.300 2.300 0 0 1 0 4.200M12 9.800c1.300.5 2.100 1.600 2.300 3.200", user: "M8 8a2.600 2.600 0 1 0 0-5.200A2.600 2.600 0 0 0 8 8zM3 13.500c.4-2.500 2.400-4 5-4s4.600 1.500 5 4", down: "M4 6.500l4 4 4-4", menu: "M2.500 4.500h11M2.500 8h11M2.500 11.500h11",
};
export function Icon({ name }: { name: string }) {
  return <svg className="icon" viewBox="0 0 16 16" aria-hidden="true"><path d={PATHS[name]} /></svg>;
}

type BtnProps = ButtonHTMLAttributes<HTMLButtonElement> & { kind?: "main" | "quiet" | "danger"; busy?: boolean; icon?: string };
export function Button({ kind, busy, icon, children, className = "", ...rest }: BtnProps) {
  return (
    <button type="button" {...rest} disabled={rest.disabled || busy} className={`btn ${kind ?? ""} ${className}`} aria-busy={busy || undefined}>
      {busy ? <span className="spin" /> : icon ? <Icon name={icon} /> : null}{children}
    </button>
  );
}
export function Field({ label, help, children, wide }: { label: string; help?: ReactNode; children: (id: string) => ReactNode; wide?: boolean }) {
  const id = useId();
  return (
    <div className={"field" + (wide ? " wide" : "")}>
      <label htmlFor={id}>{label}</label>
      {children(id)}
      {help && <p className="help">{help}</p>}
    </div>
  );
}
export function Input(props: InputHTMLAttributes<HTMLInputElement>) {
  return <input autoComplete="off" spellCheck={false} {...props} className={"input " + (props.className ?? "")} />;
}
export function Select({ options, ...props }: SelectHTMLAttributes<HTMLSelectElement> & { options: [string, string][] }) {
  return (
    <span className={"select " + (props.className ?? "")}>
      <select {...props} className="">{options.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>
      <Icon name="down" />
    </span>
  );
}
export function Segmented<T extends string>({ value, options, onChange, label }: { value: T; options: [T, string][]; onChange: (v: T) => void; label: string }) {
  return (
    <div className="segmented" role="radiogroup" aria-label={label}>
      {options.map(([v, l]) => (
        <button key={v} type="button" role="radio" aria-checked={v === value} onClick={() => onChange(v)}>{l}</button>
      ))}
    </div>
  );
}
const TONE: Record<string, string> = { done: "good", running: "live", queued: "live", saving: "live", failed: "bad", partial: "warn", mismatch: "warn", checking: "live", cancelled: "off", waiting: "off" };
const WORD: Record<string, string> = { done: "Done", running: "Running", queued: "Queued", saving: "Saving", failed: "Failed", partial: "Partly done", mismatch: "Check found a problem", checking: "Checking", cancelled: "Stopped", waiting: "Waiting" };
export function Status({ value }: { value: string }) {
  return <span className={"status " + (TONE[value] ?? "off")}>{WORD[value] ?? value}</span>;
}
export function Notice({ tone = "bad", children }: { tone?: "bad" | "warn" | "info" | "good"; children: ReactNode }) {
  return <div className={"notice " + tone} role={tone === "bad" ? "alert" : undefined}>{children}</div>;
}
export function Empty({ title, children, action }: { title: string; children: ReactNode; action?: ReactNode }) {
  return <div className="empty"><h2>{title}</h2><p>{children}</p>{action}</div>;
}
export function Loading({ what = "Loading" }: { what?: string }) {
  return <p className="loading"><span className="spin" />{what}…</p>;
}
/** Where the documentation of the open page is. Every page shows a link to it. */
export const HelpCtx = createContext("");
export function Page({ title, sub, actions, children }: { title: ReactNode; sub?: ReactNode; actions?: ReactNode; children: ReactNode }) {
  const help = useContext(HelpCtx);
  return (
    <>
      <header className="pagehead">
        <div><h1>{title}</h1>{(sub || help) && <p>{sub}{help && <Link to={help} className="how">How this works</Link>}</p>}</div>
        {actions && <div className="actions">{actions}</div>}
      </header>
      {children}
    </>
  );
}
export function Dialog({ title, onClose, children, foot, wide }: { title: string; onClose: () => void; children: ReactNode; foot?: ReactNode; wide?: boolean }) {
  const ref = useRef<HTMLDialogElement>(null);
  const id = useId();
  useEffect(() => {
    ref.current?.showModal();
  }, []);
  return (
    <dialog ref={ref} className={wide ? "wide" : ""} aria-labelledby={id} onCancel={(e) => { e.preventDefault(); onClose(); }}
      onMouseDown={(e) => { if (e.target === ref.current) onClose(); }}>
      <div className="dialog">
        <header><h2 id={id}>{title}</h2><button className="plain" aria-label="Close" onClick={onClose}><Icon name="close" /></button></header>
        <div className="body">{children}</div>
        {foot && <footer>{foot}</footer>}
      </div>
    </dialog>
  );
}
export function Confirm({ title, children, action, onYes, onClose }: { title: string; children: ReactNode; action: string; onYes: () => Promise<void> | void; onClose: () => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  return (
    <Dialog title={title} onClose={onClose} foot={<>
      <Button onClick={onClose}>Cancel</Button>
      <Button kind="danger" busy={busy} onClick={async () => {
        setBusy(true);
        try { await onYes(); onClose(); } catch (e) { setError((e as Error).message); setBusy(false); }
      }}>{action}</Button>
    </>}>
      <div className="prose">{children}</div>
      {error && <Notice>{error}</Notice>}
    </Dialog>
  );
}
export function Copy({ text, label = "Copy" }: { text: string; label?: string }) {
  const toast = useToast();
  return <Button kind="quiet" icon="copy" onClick={async () => {
    try {
      await navigator.clipboard.writeText(text);
    } catch { // clipboard access needs HTTPS, so fall back on plain HTTP
      const t = document.createElement("textarea");
      t.value = text;
      (document.querySelector("dialog[open]") ?? document.body).append(t);
      t.select();
      document.execCommand("copy");
      t.remove();
    }
    toast("Copied");
  }}>{label}</Button>;
}

// ---- threads: the lines that join a source to a target ---------------------
export type Thread = { from: string; to: string; tone?: "both" | "source" | "target"; dim?: boolean };
/** Draws curves between elements marked data-end="…" inside the same .threads box. */
export function Threads({ lines, loose }: { lines: Thread[]; loose?: { from: string; x: number; y: number } | null }) {
  const svg = useRef<SVGSVGElement>(null);
  const [paths, setPaths] = useState<{ d: string; tone: string; dim?: boolean }[]>([]);
  const id = useId().replace(/[^a-z0-9]/gi, "");
  const key = JSON.stringify(lines) + JSON.stringify(loose ?? null);
  const measure = useCallback(() => {
    const box = svg.current?.parentElement;
    if (!box) return;
    const o = box.getBoundingClientRect();
    const spot = (name: string, side: "from" | "to") => {
      const el = box.querySelector(`[data-end="${CSS.escape(name)}"]`);
      if (!el) return null;
      const r = el.getBoundingClientRect();
      return { x: (side === "from" ? r.right : r.left) - o.left, y: r.top + r.height / 2 - o.top };
    };
    const curve = (a: { x: number; y: number }, b: { x: number; y: number }) => {
      const bend = Math.max(24, Math.abs(b.x - a.x) * 0.5);
      // A perfectly flat line has no height, and gradients need some.
      return `M${a.x} ${a.y}C${a.x + bend} ${a.y} ${b.x - bend} ${b.y + 0.01} ${b.x} ${b.y + 0.01}`;
    };
    const out: { d: string; tone: string; dim?: boolean }[] = [];
    for (const l of lines) {
      const a = spot(l.from, "from"), b = spot(l.to, "to");
      if (a && b) out.push({ d: curve(a, b), tone: l.tone ?? "both", dim: l.dim });
    }
    if (loose) {
      const a = spot(loose.from, "from");
      if (a) out.push({ d: curve(a, { x: loose.x - o.left, y: loose.y - o.top }), tone: "both" });
    }
    setPaths(out);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);
  useLayoutEffect(measure, [measure]);
  useEffect(() => {
    const box = svg.current?.parentElement;
    if (!box) return;
    const ro = new ResizeObserver(measure);
    ro.observe(box);
    for (const c of box.children) ro.observe(c);
    document.fonts?.ready.then(measure);
    return () => ro.disconnect();
  }, [measure]);
  return (
    <svg ref={svg} className="lines" aria-hidden="true">
      <defs><linearGradient id={id} x1="0" x2="1" y1="0" y2="0"><stop offset="0.1" stopColor="var(--source)" /><stop offset="0.9" stopColor="var(--target)" /></linearGradient></defs>
      {paths.map((p, i) => (
        <path key={i} d={p.d} className={p.dim ? "dim" : ""} stroke={p.tone === "source" ? "var(--source)" : p.tone === "target" ? "var(--target)" : `url(#${id})`} />
      ))}
    </svg>
  );
}
