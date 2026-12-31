import { useState } from "react";
import { ago, type Connection, type EndpointRow, get, type Migration } from "../api";
import { Days } from "./Activity";
import { Empty, Link, Loading, Notice, Page, Status, type Thread, Threads, useCan, useData } from "../ui";

export function Overview() {
  const { data, error } = useData(() => Promise.all([get<Connection[]>("/connections"), get<Migration[]>("/migrations"), get<EndpointRow[]>("/endpoints")]), []);
  const can = useCan();
  const [focus, setFocus] = useState<string | null>(null);
  if (error) return <Page title="Overview"><Notice>{error}</Notice></Page>;
  if (!data) return <Page title="Overview"><Loading /></Page>;
  const [dbs, moves, ends] = data;
  if (!dbs.length) {
    return (
      <Page title="Overview">
        <Empty title="Connect your first database" action={can && <Link to="/databases?add" className="btn main">Connect a database</Link>}>
          Add the databases you want to copy from, copy to, or read through an API. Then set up a migration or an endpoint between them.
        </Empty>
      </Page>
    );
  }
  const lines: Thread[] = [
    ...moves.flatMap((m) => [
      { from: `db${m.source_id}`, to: `m${m.id}`, tone: "source" as const },
      { from: `m${m.id}`, to: `out${m.target_id}`, tone: "target" as const },
    ]),
    ...ends.map((e) => ({ from: `db${e.connection_id}`, to: `e${e.id}`, tone: "source" as const })),
  ].map((l) => ({ ...l, dim: focus !== null && l.from !== focus && l.to !== focus && !(focus[0] === "m" && (l.to === focus || l.from === focus)) }));
  const targets = dbs.filter((d) => moves.some((m) => m.target_id === d.id));
  const hover = (id: string) => ({ onMouseEnter: () => setFocus(id), onMouseLeave: () => setFocus(null), onFocus: () => setFocus(id), onBlur: () => setFocus(null) });
  return (
    <Page title="Overview" sub="Where your data comes from, what is done with it, and where it goes.">
      {(moves.some((m) => m.last_run) || ends.length > 0) && <Days />}
      <div className="map threads">
        <section>
          <h2>Databases</h2>
          <ul>
            {dbs.map((d) => (
              <li key={d.id} data-end={`db${d.id}`}><Link to={`/databases/${d.id}`} className="node" {...hover(`db${d.id}`)}>
                <strong>{d.name}</strong><span>{d.engine_label}</span>{d.ok === 0 && <span className="status bad">Not reachable</span>}
              </Link></li>
            ))}
          </ul>
        </section>
        <section>
          <h2>Migrations</h2>
          {moves.length ? <ul>
            {moves.map((m) => (
              <li key={m.id} data-end={`m${m.id}`}><Link to={`/migrations/${m.id}`} className="node" {...hover(`m${m.id}`)}>
                <strong>{m.name}</strong><span>{m.tables} {m.tables === 1 ? "table" : "tables"}, {m.last_run ? `ran ${ago(m.last_run.created)}` : "not run yet"}</span>
                {m.last_run && <Status value={m.last_run.status} />}
              </Link></li>
            ))}
          </ul> : <p className="none">No migrations yet. {can && <Link to="/migrations/new">Set one up</Link>}</p>}
          <h2>API endpoints</h2>
          {ends.length ? <ul>
            {ends.map((e) => (
              <li key={e.id} data-end={`e${e.id}`}><Link to={`/endpoints/${e.id}`} className="node" {...hover(`e${e.id}`)}>
                <strong className="path">{e.method} /api{e.path}</strong><span>{e.enabled ? `${e.calls} ${e.calls === 1 ? "call" : "calls"} in 24 hours` : "Turned off"}</span>
                {e.errors > 0 && <span className="status bad">{e.errors} failed</span>}
              </Link></li>
            ))}
          </ul> : <p className="none">No endpoints yet. {can && <Link to="/endpoints/new">Create one</Link>}</p>}
        </section>
        <section>
          <h2>Copied into</h2>
          {targets.length ? <ul>
            {targets.map((d) => (
              <li key={d.id} data-end={`out${d.id}`}><Link to={`/databases/${d.id}`} className="node" {...hover(`out${d.id}`)}><strong>{d.name}</strong><span>{d.engine_label}</span></Link></li>
            ))}
          </ul> : <p className="none">Migration targets show up here.</p>}
        </section>
        <Threads lines={lines} />
      </div>
    </Page>
  );
}
