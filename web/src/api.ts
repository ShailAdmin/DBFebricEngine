export class ApiError extends Error {
  constructor(message: string, public status: number) {
    super(message);
  }
}

/** In the hosted service each organisation lives under /o/name. On a server of your own this is empty. */
export const BASE = location.pathname.match(/^\/o\/[^/]+/)?.[0] ?? "";
export const server = { root: BASE + "/internal" };

export async function call<T>(method: string, path: string, body?: unknown): Promise<T> {
  let r: Response;
  try {
    r = await fetch(server.root + path, {
      method,
      headers: { "X-DBFabric": "1", ...(body === undefined ? {} : { "Content-Type": "application/json" }) },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new ApiError("The server did not answer. Check that the app is still running.", 0);
  }
  const text = await r.text();
  let data: any = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    /* handled below */
  }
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

export type ColType = { kind: string; length?: number | null; precision?: number | null; scale?: number | null; bits?: number };
export type Column = { name: string; type: ColType; native: string; nullable: boolean; pk: boolean; auto: boolean; label: string };
export type Table = { name: string; kind: "table" | "view" };
export type FormField = {
  name: string; label: string; type: string; required?: boolean; secret?: boolean; advanced?: boolean; default?: unknown;
  placeholder?: string; help?: string; options?: { value: string; label: string }[];
};
export type Engine = { id: string; label: string; driver: string; provider: string; fields: FormField[]; defaults: Record<string, unknown>; preview: boolean; note: string };
export type Connection = {
  id: number; name: string; engine: string; engine_label: string; driver: string; config: Record<string, any>; saved_secrets: string[];
  ok: number | null; message: string | null; checked: number | null; place: string | null;
};
export type SchemaInfo = { schemas: string[]; default: string | null; sql: boolean; sort: boolean; transactional: boolean };
export type RowFilter = { column: string; op: string; value?: string; param?: string };
export type Change = { do: "mask" | "email" | "hash" | "empty" | "fixed" | "fill" | "replace" | "template" | "trim" | "upper" | "lower" | "year"; keep?: number; value?: string; text?: string; pairs?: { from: string; to: string }[] };
export type MapColumn = { source: string; target: string; type?: ColType; change?: Change };
export type Preview = { source: string[]; target: string[]; changed: boolean[]; before: (string | null)[][]; after: (string | null)[][] };
export type MapTable = { source: string; target: string; mode: "append" | "replace" | "upsert"; keys: string[]; filters: RowFilter[]; columns: MapColumn[] | null; changed?: string };
export type MigrationSpec = { source_schema?: string; target_schema?: string; check?: "none" | "count" | "values"; structure?: boolean; tables: MapTable[] };
export type Schedule = { on: boolean; kind: "interval" | "times"; minutes?: number; days?: number[]; times?: string[]; zone: string; retries: number; wait: number };
export type AuditLine = { id: number; at: number; actor: string; action: string; target: string; detail: string; client: string };
export type RunTable = { source: string; target: string; status: string; read: number; written: number; total: number | null; error?: string; note?: string; checked?: number; check?: { ok: boolean; text: string; examples?: string[] }; structure?: { made: string[]; left: string[] } };
export type Run = { id: number; status: string; created: number; started: number | null; finished: number | null; error: string | null; tables: RunTable[]; actor: string | null; origin: "manual" | "schedule" | "retry"; attempt: number };
export type Migration = { id: number; name: string; source_id: number; target_id: number; source: string; target: string; tables: number; last_run: Run | null; schedule: Schedule | null; next_run: number | null; retry_at: number | null; sync: SyncState | null };
export type MigrationFull = { id: number; name: string; source_id: number; target_id: number; spec: MigrationSpec; schedule: Schedule | null; next_run: number | null; retry_at: number | null; marks: { source: string; value: string | null; updated: number }[]; sync: Sync | null };
export type SyncState = "starting" | "copying" | "watching" | "failing" | "off";
export type Sync = {
  on: boolean; seconds: number; deletes: boolean; sweep: number; state: SyncState; actor: string; started: number; last_ok: number | null; last_change: number | null;
  written: number; deleted: number; error: string | null; failures: number; took: number | null;
  tables: Record<string, { written: number; deleted: number; last_change: number | null; note: string | null; whole: boolean; copying?: number }>;
};
export type PlanRow = { source: string; target: string; creates: boolean; mode: string; columns: number; problems: string[]; warnings: string[] };
export type Param = { name: string; type: string; required?: boolean; default?: string; about?: string };
export type Action = "read" | "add" | "change" | "delete";
export type FieldValue = { column: string; param?: string; value?: string; now?: boolean };
export type EndpointSpec = {
  action?: Action; values?: FieldValue[]; most?: number;
  mode: "table" | "sql"; schema?: string; table?: string; sql?: string; fields: { column: string; name?: string }[]; filters: RowFilter[]; params: Param[];
  order: { column: string; desc: boolean }[]; result: "list" | "one"; limit?: number; max_limit?: number; payload?: unknown; public?: boolean; not_found?: string; about?: string;
};
export type EndpointRow = { id: number; name: string; method: string; path: string; enabled: number; connection_id: number; connection: string; calls: number; errors: number; public: boolean; reads: string; action: Action };
export type EndpointFull = { id: number; name: string; method: string; path: string; enabled: number; connection_id: number; spec: EndpointSpec };
export type ApiKey = { id: number; name: string; prefix: string; endpoints: number[] | null; created: number; last_used: number | null; expires: number | null; per_minute: number | null; writes: number };
export type Call = { at: number; status: number; ms: number; rows: number | null; key_name: string | null; client: string; error: string | null };

export const OPS: [string, string][] = [
  ["eq", "is"], ["ne", "is not"], ["gt", "is more than"], ["gte", "is at least"], ["lt", "is less than"], ["lte", "is at most"],
  ["in", "is one of"], ["contains", "contains"], ["starts_with", "starts with"], ["is_null", "is empty"], ["not_null", "is not empty"],
];
export const NO_VALUE = new Set(["is_null", "not_null"]);

export function ago(at: number | null | undefined): string {
  if (!at) return "never";
  const s = Date.now() / 1000 - at;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return new Date(at * 1000).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
}
export function when(at: number): string {
  return new Date(at * 1000).toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", second: "2-digit" });
}
export function took(run: Pick<Run, "started" | "finished">): string {
  if (!run.started) return "";
  const s = (run.finished ?? Date.now() / 1000) - run.started;
  return s < 60 ? `${s.toFixed(1)} s` : s < 3600 ? `${Math.floor(s / 60)} min ${Math.round(s % 60)} s` : `${(s / 3600).toFixed(1)} h`;
}
