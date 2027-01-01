import { Fragment, type ReactNode, useEffect, useState } from "react";
import { get } from "./api";
import { Copy, Empty, Input, Link, Loading, Notice, Page, useData } from "./ui";

type Topic = { id: string; file: string; title: string; about: string; text: string; operator: boolean };
const slug = (s: string) => s.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
const topicOf = (href: string) => "/docs/" + href.replace(/^\d+-/, "").replace(/\.md(#.*)?$/, "$1");

/** Bold, code and links. Nothing in the text can become HTML, because every piece is a text of its own. */
function inline(s: string): ReactNode[] {
  return s.split(/(\*\*[^*]+\*\*|`[^`]+`|\[[^\]]+\]\([^)]+\))/).map((x, i) => {
    if (x.startsWith("**")) return <b key={i}>{x.slice(2, -2)}</b>;
    if (x.startsWith("`")) return <code key={i}>{x.slice(1, -1)}</code>;
    const link = x.match(/^\[([^\]]+)\]\(([^)]+)\)$/);
    if (link) return link[2].startsWith("https://") ? <a key={i} href={link[2]} target="_blank" rel="noreferrer">{link[1]}</a> : <Link key={i} to={topicOf(link[2])}>{link[1]}</Link>;
    return x;
  });
}
const cells = (l: string) => l.replace(/^\||\|$/g, "").split("|").map((c) => c.trim());

export function Markdown({ text }: { text: string }) {
  const lines = text.split("\n"), out: ReactNode[] = [];
  for (let i = 0; i < lines.length;) {
    const l = lines[i], take = (ok: (x: string) => boolean) => { const got: string[] = []; while (i < lines.length && ok(lines[i])) got.push(lines[i++]); return got; };
    if (!l.trim()) i++;
    else if (l.startsWith("```")) { i++; const code = take((x) => !x.startsWith("```")).join("\n"); i++; out.push(<div className="command" key={i}><code>{code}</code><Copy text={code} label="" /></div>); }
    else if (l.startsWith("### ")) { out.push(<h3 key={i}>{inline(l.slice(4))}</h3>); i++; }
    else if (l.startsWith("## ")) { out.push(<h2 key={i} id={slug(l.slice(3))}>{inline(l.slice(3))}</h2>); i++; }
    else if (l.startsWith("![")) { const [, alt, src] = l.match(/^!\[([^\]]*)\]\(img\/([\w.-]+)\)/) ?? []; out.push(<img key={i} alt={alt} src={`/internal/docs/img/${src}`} loading="lazy" />); i++; }
    else if (l.startsWith("|")) { const [head, , ...rows] = take((x) => x.startsWith("|")).map(cells); out.push(<div className="scroll" key={i}><table className="list tight"><thead><tr>{head.map((c) => <th key={c}>{inline(c)}</th>)}</tr></thead><tbody>{rows.map((r, n) => <tr key={n}>{r.map((c, m) => <td key={m}>{inline(c)}</td>)}</tr>)}</tbody></table></div>); }
    else if (l.startsWith("- ")) out.push(<ul key={i}>{take((x) => x.startsWith("- ")).map((x) => <li key={x}>{inline(x.slice(2))}</li>)}</ul>);
    else if (/^\d+\. /.test(l)) { const start = parseInt(l); out.push(<ol key={i} start={start}>{take((x) => /^\d+\. /.test(x)).map((x) => <li key={x}>{inline(x.replace(/^\d+\. /, ""))}</li>)}</ol>); }
    else out.push(<p key={i}>{inline(take((x) => !!x.trim() && !/^(#|\||- |\d+\. |```|!\[)/.test(x)).join(" "))}</p>);
  }
  return <>{out.map((x, n) => <Fragment key={n}>{x}</Fragment>)}</>;
}

export function Docs({ id }: { id?: string }) {
  const { data, error } = useData(() => get<Topic[]>("/docs"), []);
  const [find, setFind] = useState("");
  const at = data?.findIndex((t) => t.id === id) ?? -1;
  useEffect(() => { if (data && location.hash) document.getElementById(location.hash.slice(1))?.scrollIntoView(); }, [data, id]);
  if (!data) return <Page title="Documentation">{error ? <Notice>{error}</Notice> : <Loading />}</Page>;
  const words = find.toLowerCase().split(/\s+/).filter(Boolean), found = data.filter((t) => words.every((w) => (t.title + " " + t.about + " " + t.text).toLowerCase().includes(w)));
  const group = (name: string, rows: Topic[]) => rows.length > 0 && <section className="panel"><h2>{name}</h2><ul className="topics">{rows.map((t) => <li key={t.id}><Link to={`/docs/${t.id}`}><strong>{t.title}</strong><span>{t.about}</span></Link></li>)}</ul></section>;
  if (!id) return <Page title="Documentation" sub="How to set up, use and look after every section.">
    <div className="filters"><Input type="search" aria-label="Search the documentation" placeholder="Search" value={find} onChange={(e) => setFind(e.target.value)} /></div>
    {!found.length && <p className="none">No page has these words.</p>}
    {group("Connect and scan", found.filter((t) => !t.operator && data.indexOf(t) < 7))}{group("Use each section", found.filter((t) => !t.operator && data.indexOf(t) >= 7))}{group("For the company that runs this service", found.filter((t) => t.operator))}</Page>;
  const t = data[at];
  if (!t) return <Empty title="This page does not exist" action={<Link to="/docs" className="btn">Documentation</Link>}>It may have a new name.</Empty>;
  const parts = [...t.text.matchAll(/^## (.+)$/gm)].map((m) => m[1]), next = data[at + 1];
  return <Page title={t.title} sub={t.about} actions={<Link to="/docs" className="btn">All topics</Link>}>
    <div className="doc"><article className="panel prose"><Markdown text={t.text} />{next && <p className="next">Next: <Link to={`/docs/${next.id}`}>{next.title}</Link></p>}</article>
      {parts.length > 1 && <nav className="onpage" aria-label="On this page"><h3>On this page</h3><ul>{parts.map((p) => <li key={p}><a href={"#" + slug(p)}>{p}</a></li>)}</ul></nav>}</div></Page>;
}
