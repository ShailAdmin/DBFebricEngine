export class ApiError extends Error {
  constructor(message: string, public status: number) { super(message); }
}
/** True once the server has a newer console than this page, which stays as it was loaded until the browser loads it again. */
export let outdated = false;
const mine = import.meta.env.PROD ? import.meta.url.split("/").pop() : "";
function compare(theirs: string | null) {
  if (outdated || !mine || !theirs || theirs === mine) return;
  outdated = true;
  window.dispatchEvent(new Event("outdated"));
}
export async function call<T>(method: string, path: string, body?: unknown): Promise<T> {
  let r: Response;
  try {
    r = await fetch("/internal" + path, { method, headers: { "X-ScanFabric": "1", ...(body === undefined ? {} : { "Content-Type": "application/json" }) }, body: body === undefined ? undefined : JSON.stringify(body) });
  } catch {
    throw new ApiError("The server did not answer. Check that the app is still running.", 0);
  }
  compare(r.headers.get("X-Console"));
  let data: any = null;
  try { data = JSON.parse(await r.text()); } catch { /* handled below */ }
  if (!r.ok) {
    if (r.status === 401) window.dispatchEvent(new Event("signed-out"));
    throw new ApiError(typeof data?.detail === "string" ? data.detail : `The server answered with an error (${r.status}).`, r.status);
  }
  return data as T;
}
export const get = <T,>(p: string) => call<T>("GET", p);
export const post = <T,>(p: string, b: unknown = {}) => call<T>("POST", p, b);
export const put = <T,>(p: string, b: unknown) => call<T>("PUT", p, b);
export const del = <T,>(p: string) => call<T>("DELETE", p);

export type Kind = "aws" | "azure" | "gcp" | "server" | "web";
export type Level = "critical" | "high" | "medium" | "low";
export const LEVELS: Level[] = ["critical", "high", "medium", "low"];
export const KINDS: Record<Kind, string> = { aws: "Amazon Web Services", azure: "Microsoft Azure", gcp: "Google Cloud", server: "Servers", web: "Web applications" };
export type Summary = { score: number | null; levels: Record<Level, number>; passed: number; failed: number; unknown: number; accounts: number };
export type CheckRow = { id: string; title: string; severity: Level; area: string; provider: Kind; open: number; example: string | null; passed: number; accepted: number; errors: number; places: number; looked: number };
export type Overview = Summary & { fixed: number; new: number; worst: { target_id: number; account: string; account_name: string; n: number; critical: number; high: number }[]; history: ({ at: number } & Record<Level, number>)[]; areas: { area: string; good: number; all: number }[]; first: CheckRow[] };
export type Finding = { id: number; account: string; account_name: string; region: string; resource: string; name: string; detail: string; title: string; first_seen: number; fixed: number | null; accepted: number | null; accepted_by: string | null; accepted_why: string | null; accepted_until: number | null; severity: Level; command: string; about: { target_id: number; rid: string; kind: string; created: number | null; size: number | null; size_note: string | null } | null };
export type CheckFull = { id: string; title: string; severity: Level; area: string; provider: Kind; why: string; fixable: boolean; fix: string[]; link: string; aws: string[]; cis: string[]; passed: number; counts: Record<"open" | "accepted" | "fixed", number>; errors: { account: string; account_name: string; region: string; error: string }[]; findings: Finding[] };
export type Scan = { id: number; target_id: number; status: string; actor: string; created: number; started: number | null; finished: number | null; total: number; done: number; error: string | null; notes: { account: string; name: string; text: string }[]; summary: Summary | null };
export type Schedule = { every?: "" | "day" | "week"; hour?: number; day?: number; zone?: string };
export type Platform = { id: number; kind: Kind; name: string; size: number; config: Record<string, any>; schedule: Schedule; next_run: number | null; proven: number | null; created: number; created_by: string; last: Scan | null; last_good: number | null; summary: Summary | null; proof: { record: string; value: string; file: string; content: string } | null };
export type Limits = Record<string, number | null | boolean>;
export type Platforms = { platforms: Platform[]; limits: Limits; used: Record<string, number> };
export type PlanRow = { id: string; name: string; about: string; price_month: number | null; price_year: number | null; currency: string; trial_days: number; limits: Limits };
export type Payment = { at: number; amount: number; currency: string; reference: string; plan: string; until: number | null; actor?: string };

export function ago(at: number | null | undefined): string {
  if (!at) return "never";
  const s = Date.now() / 1000 - at;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return day(at);
}
export const day = (at: number) => new Date(at * 1000).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
export const when = (at: number) => new Date(at * 1000).toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
/** Days that a cloud reports come in UTC, so they are shown in UTC too. */
export const utc = (at: number) => new Date(at * 1000).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });
export const lasting = (since: number) => {
  const days = Math.floor((Date.now() / 1000 - since) / 86400);
  return days < 1 ? "less than a day" : days < 60 ? count(days, "day") : days < 730 ? count(Math.floor(days / 30.44), "month") : count(Math.floor(days / 365.25), "year");
};
export const bytes = (n: number) => {
  const units = ["bytes", "KB", "MB", "GB", "TB", "PB"];
  const i = Math.max(0, Math.min(units.length - 1, Math.floor(Math.log2(n || 1) / 10)));
  return `${(n / 1024 ** i).toLocaleString(undefined, { maximumFractionDigits: n / 1024 ** i < 10 && i ? 1 : 0 })} ${units[i]}`;
};
export const mapOf = (target: number, account: string, rid: string) => `/map?${new URLSearchParams({ target: String(target), account, rid })}`;
export const num = (n: number) => n.toLocaleString("en-IN");
export const money = (n: number, currency: string) => new Intl.NumberFormat(currency === "INR" ? "en-IN" : undefined, { style: "currency", currency, minimumFractionDigits: n % 1 ? 2 : 0, maximumFractionDigits: 2 }).format(n);
export const price = (p: PlanRow) => (p.price_month === null ? "Price on request" : p.price_month === 0 ? "No charge" : `${money(p.price_month, p.currency)} a month`);
export const count = (n: number, one: string, more = one + "s") => `${num(n)} ${n === 1 ? one : more}`;
