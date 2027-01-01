import { Fragment, type ReactNode, useEffect, useMemo, useState } from "react";
import { get, server } from "../api";
import { Copy, Empty, go, Input, Link, Loading, Notice, Page, useData } from "../ui";

type Topic = { id: string; title: string; operator: boolean; text: string };
type Block =
  | { kind: "h2" | "h3" | "p"; text: string }
  | { kind: "ul" | "ol"; items: string[] }
  | { kind: "code"; text: string }
  | { kind: "img"; src: string; alt: string }
  | { kind: "table"; head: string[]; rows: string[][] };

const slug = (s: string) => plain(s).toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
const plain = (s: string) => s.replace(/\[([^\]]+)\]\([^)]+\)/g, "$1").replace(/\*\*|`/g, "");
const cells = (line: string) => line.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());

/** Reads the small part of Markdown that the files in dbfabric/docs use. */
export function parse(text: string): Block[] {
  const lines = text.split("\n"), out: Block[] = [];
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    if (!line.trim()) continue;
    const picture = line.match(/^!\[([^\]]*)\]\(([^)]+)\)$/);
    if (line.startsWith("```")) {
      const from = ++i;
      while (i < lines.length && !lines[i].startsWith("```")) i++;
      out.push({ kind: "code", text: lines.slice(from, i).join("\n") });
    } else if (line.startsWith("### ")) out.push({ kind: "h3", text: line.slice(4) });
    else if (line.startsWith("## ")) out.push({ kind: "h2", text: line.slice(3) });
    else if (picture) out.push({ kind: "img", alt: picture[1], src: picture[2] });
    else if (line.startsWith("|")) {
      const rows = [];
      while (i < lines.length && lines[i].startsWith("|")) rows.push(cells(lines[i++]));
      i--;
      out.push({ kind: "table", head: rows[0], rows: rows.slice(2) });
    } else if (/^(-|\d+\.) /.test(line)) {
      const mark = line[0] === "-" ? /^- / : /^\d+\. /, items = [];
      while (i < lines.length && mark.test(lines[i])) items.push(lines[i++].replace(mark, ""));
      i--;
      out.push({ kind: line[0] === "-" ? "ul" : "ol", items });
    } else out.push({ kind: "p", text: line });
  }
  return out;
}

function inline(text: string, at: string): ReactNode[] {
  return text.split(/(`[^`]+`|\*\*[^*]+\*\*|\[[^\]]+\]\([^)]+\))/).map((part, i) => {
    if (part.startsWith("`")) return <code key={i}>{part.slice(1, -1)}</code>;
    if (part.startsWith("**")) return <strong key={i}>{part.slice(2, -2)}</strong>;
    const link = part.match(/^\[([^\]]+)\]\(([^)]+)\)$/);
    if (!link) return <Fragment key={i}>{part}</Fragment>;
    const topic = link[2].match(/^\d+-([a-z0-9-]+)\.md$/);
    return topic ? <Link key={i} to={`${at}/${topic[1]}`}>{link[1]}</Link> : <a key={i} href={link[2]} target="_blank" rel="noreferrer">{link[1]}</a>;
  });
}

const words = (s: string) => s.toLowerCase().split(/\s+/).filter(Boolean);

/** The headings under which all the words that somebody looks for stand, or "" for the part before the first. */
function places(t: Topic, find: string): string[] {
  const look = words(find), parts = t.text.split(/^## /m);
  return parts.flatMap((p, i) => { const low = plain(`${t.title} ${p}`).toLowerCase(); return look.every((w) => low.includes(w)) ? [i ? p.split("\n")[0] : ""] : []; });
}

/** How to use DB Fabric. `at` is where the pages live, and `id` is the topic that is open. */
export function Guide({ id, at, sub }: { id: string; at: string; sub: string }) {
  const { data, error } = useData(() => get<Topic[]>("/guide"), []);
  const [find, setFind] = useState("");
  const index = Math.max(0, data?.findIndex((t) => t.id === id) ?? 0);
  const topic = data?.[index];
  const blocks = useMemo(() => parse(topic?.text ?? ""), [topic]);
  useEffect(() => {
    const show = () => setTimeout(() => location.hash && document.getElementById(location.hash.slice(1))?.scrollIntoView());
    show();
    window.addEventListener("popstate", show);
    return () => window.removeEventListener("popstate", show);
  }, [topic?.id]);
  if (!data) return <Page title="Documentation">{error ? <Notice>{error}</Notice> : <Loading />}</Page>;
  const hits = find.trim() ? data.map((t) => ({ t, found: places(t, find) })).filter((h) => h.found.length) : data.map((t) => ({ t, found: [] as string[] }));
  const groups = [...new Set(hits.map((h) => h.t.operator))];
  const heads = blocks.flatMap((b) => (b.kind === "h2" ? [b.text] : []));
  const near = [data[index - 1], data[index + 1]];
  return (
    <Page title="Documentation" sub={sub}>
      <div className="browse guide">
        <aside className="tables">
          <Input type="search" aria-label="Search the documentation" placeholder="Search, for example schedule" value={find} onChange={(e) => setFind(e.target.value)} />
          <nav aria-label="Topics">{groups.map((g) => <Fragment key={String(g)}>
            {data.some((t) => t.operator) && <h3>{g ? "Running the server" : "Using the app"}</h3>}
            <ul>{hits.filter((h) => h.t.operator === g).map(({ t, found }) => <li key={t.id}>
              <Link to={`${at}/${t.id}`} className={t.id === topic!.id ? "on" : ""} aria-current={t.id === topic!.id ? "page" : undefined}>{t.title}</Link>
              {found.filter(Boolean).slice(0, 4).map((h) => <Link key={h} to={`${at}/${t.id}#${slug(h)}`} className="hit">{plain(h)}</Link>)}</li>)}</ul></Fragment>)}</nav>
          {!hits.length && <p className="none">Nothing matches. Try fewer or shorter words.</p>}
        </aside>
        {id && topic!.id !== id ? <Empty title="There is no such topic">Choose one from the list, or search.</Empty> : <article className="doc" key={topic!.id}>
          <h2 className="doctitle">{topic!.title}</h2>
          {blocks.map((b, i) => <Fragment key={i}><Shown block={b} at={at} first={i === 0} />
            {i === 0 && heads.length > 2 && <nav className="onpage" aria-label="On this page"><strong>On this page</strong><ul>{heads.map((h) => <li key={h}><Link to={`${at}/${topic!.id}#${slug(h)}`}>{plain(h)}</Link></li>)}</ul></nav>}</Fragment>)}
          <footer>{near.map((t, i) => t ? <button key={t.id} type="button" className={i ? "next" : ""} onClick={() => go(`${at}/${t.id}`)}><span>{i ? "Next" : "Previous"}</span>{t.title}</button> : <span key={i} />)}</footer>
        </article>}
      </div>
    </Page>
  );
}

function Shown({ block: b, at, first }: { block: Block; at: string; first: boolean }) {
  switch (b.kind) {
    case "h2": return <h3 className="part" id={slug(b.text)}>{inline(b.text, at)}</h3>;
    case "h3": return <h4 id={slug(b.text)}>{inline(b.text, at)}</h4>;
    case "p": return <p className={first ? "lead" : undefined}>{inline(b.text, at)}</p>;
    case "ul": return <ul>{b.items.map((x, i) => <li key={i}>{inline(x, at)}</li>)}</ul>;
    case "ol": return <ol>{b.items.map((x, i) => <li key={i}>{inline(x, at)}</li>)}</ol>;
    case "code": return <div className="snippet"><pre tabIndex={0}>{b.text}</pre><Copy text={b.text} /></div>;
    case "img": return <img src={`${server.root}/guide/${b.src}`} alt={b.alt} loading="lazy" />;
    case "table": return <div className="scroll"><table className="list tight"><thead><tr>{b.head.map((h, i) => <th key={i}>{inline(h, at)}</th>)}</tr></thead>
      <tbody>{b.rows.map((r, i) => <tr key={i}>{r.map((c, j) => <td key={j} className="wrap">{inline(c, at)}</td>)}</tr>)}</tbody></table></div>;
  }
}
