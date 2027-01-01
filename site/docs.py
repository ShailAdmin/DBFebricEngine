"""Turns the documentation of both apps into pages of the website.

The text lives with each app, in dbfabric/docs and scanfabric/docs, and the apps show the same files. So there is one text to
keep up to date. A file starts with "# Title" and a sentence about what the reader gets done. Its number sets the order.
"<!-- operator -->" on the second line keeps a topic off the website, because only whoever runs the service needs it.

Only what the files use is understood: ## and ###, paragraphs, lists, tables, fenced code, pictures, links, **bold** and `code`.
Everything else is shown as text, so nothing in a file can add HTML to a page.
"""
import html
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PRODUCTS = {"fabric": ("DB Fabric", ROOT / "dbfabric" / "docs"), "security": ("Compliance and Security", ROOT / "scanfabric" / "docs")}
OPERATOR = "<!-- operator -->"
ITEM = re.compile(r"(\s{0,1})([-*]|\d+\.)\s+(.*)")
esc = html.escape


def slug(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def size(path):
    """Width and height to show a PNG at. Screenshots are taken with two pixels for each one on the page."""
    head = path.read_bytes()[:24]
    if head[:8] != b"\x89PNG\r\n\x1a\n":
        return ""
    return f' width="{int.from_bytes(head[16:20], "big") // 2}" height="{int.from_bytes(head[20:24], "big") // 2}"'


class Topic:
    def __init__(self, product, path):
        lines = path.read_text("utf-8").strip().splitlines()
        self.product, self.file = product, path.name
        self.title = lines[0].lstrip("# ").strip()
        self.operator = any(line.strip() == OPERATOR for line in lines[1:4])
        self.lines = [line for line in lines[1:] if line.strip() != OPERATOR]
        self.page = f"docs-{product}-{slug(re.sub(r'^[0-9]+[-_]', '', path.stem))}.html"
        self.summary = re.sub(r"[*`]|\[([^\]]*)\]\([^)]*\)", r"\1", next((line for line in self.lines if line.strip()), ""))


def topics():
    """The topics for the website, for each product that has documentation."""
    out = {}
    for product, (name, folder) in PRODUCTS.items():
        found = [Topic(product, p) for p in sorted(folder.glob("[0-9]*.md"))]
        shown = []
        for t in found:
            if t.operator:
                continue
            if re.search(r"\bCIS\b", "\n".join([t.title, *t.lines])):  # needs a membership of CIS, see README.md
                print(f"Left out of the website, because it names CIS: {t.file}")
                continue
            shown.append(t)
        if shown:
            out[product] = (name, folder, shown)
    return out


class Page:
    """Renders one topic. `links` maps the file names of topics on the website to their pages."""

    def __init__(self, product, folder, links):
        self.product, self.folder, self.links, self.headings = product, folder, links, []

    def inline(self, text):
        def link(m):
            label, to = m[1], html.unescape(m[2])
            name, _, part = to.partition("#")
            if name in self.links:
                to = self.links[name] + (f"#{part}" if part else "")
            elif not re.match(r"https?://|mailto:|#", to):
                return label  # a topic that is not on the website
            return f'<a href="{esc(to)}">{label}</a>'
        codes = []  # code is taken out first, because it can hold stars and brackets

        def keep(m):
            codes.append(f"<code>{esc(m[1])}</code>")
            return f"\0{len(codes) - 1}\0"
        text = esc(re.sub(r"`([^`]+)`", keep, text.replace("\0", "")))
        text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)
        text = re.sub(r"(?<!!)\[([^\]]+)\]\(([^)\s]+)\)", link, text)
        return re.sub(r"\0(\d+)\0", lambda m: codes[int(m[1])], text)

    def blocks(self, lines):
        out, i = [], 0
        while i < len(lines):
            line = lines[i]
            if not line.strip():
                i += 1
            elif m := re.match(r"\s*(`{3,})", line):
                end = next((j for j in range(i + 1, len(lines)) if lines[j].strip() == m[1]), len(lines))
                out.append("<pre><code>" + esc("\n".join(lines[i + 1:end])) + "</code></pre>")
                i = end + 1
            elif m := re.match(r"(#{2,3})\s+(.*)", line):
                level, text = len(m[1]), m[2].strip()
                anchor = slug(text)
                if level == 2:
                    self.headings.append((anchor, text))
                out.append(f'<h{level} id="{anchor}">{self.inline(text)}</h{level}>')
                i += 1
            elif m := re.match(r"!\[([^\]]*)\]\(img/([\w.-]+)\)\s*$", line):
                if (self.folder / "img" / m[2]).exists():
                    out.append(f'<figure><img loading="lazy" src="img/docs-{self.product}/{esc(m[2])}" alt="{esc(m[1])}"{size(self.folder / "img" / m[2])}></figure>')
                i += 1
            elif line.lstrip().startswith("|") and i + 1 < len(lines) and re.match(r"\s*\|[\s:|-]+\|\s*$", lines[i + 1]):
                def cells(row):
                    return [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", row.strip().strip("|"))]
                end = i + 2
                while end < len(lines) and lines[end].lstrip().startswith("|"):
                    end += 1
                head = "".join(f'<th scope="col">{self.inline(c)}</th>' for c in cells(line))
                body = "".join("<tr>" + "".join(f"<td>{self.inline(c)}</td>" for c in cells(r)) + "</tr>" for r in lines[i + 2:end])
                out.append(f'<div class="scroll"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>')
                i = end
            elif m := ITEM.match(line):
                tag = "ol" if m[2][0].isdigit() else "ul"
                start, items = m[2].rstrip("."), []
                while i < len(lines) and (m := ITEM.match(lines[i])) and (tag == "ol") == m[2][0].isdigit():
                    item, i = [m[3]], i + 1
                    while i < len(lines):  # what is indented, or follows without an empty line, belongs to the item
                        text = lines[i]
                        if text.startswith("  ") or (text.strip() and item[-1].strip() and not ITEM.match(text) and not re.match(r"#|```|\|", text)):
                            item.append(text)
                        elif not text.strip() and next((x for x in lines[i:] if x.strip()), "").startswith("  "):
                            item.append("")
                        else:
                            break
                        i += 1
                    indent = min((len(x) - len(x.lstrip()) for x in item[1:] if x.startswith("  ")), default=0)
                    inner = self.blocks([item[0], *(x[indent:] if x.startswith("  ") else x for x in item[1:])])
                    items.append("<li>" + re.sub(r"^<p>(.*?)</p>", r"\1", inner, count=1, flags=re.S) + "</li>")
                    while i < len(lines) and not lines[i].strip() and (n := next((x for x in lines[i:] if x.strip()), None)) and ITEM.match(n):
                        i += 1
                first = f' start="{start}"' if tag == "ol" and start != "1" else ""
                out.append(f"<{tag}{first}>{''.join(items)}</{tag}>")
            else:
                end = i + 1
                while end < len(lines) and lines[end].strip() and not ITEM.match(lines[end]) and not re.match(r"\s*```|#{2,3}\s|!\[|\|", lines[end]):
                    end += 1
                out.append(f"<p>{self.inline(' '.join(x.strip() for x in lines[i:end]))}</p>")
                i = end
        return "".join(out)


def pages():
    """Yields name, title, description and body of each page, and last the folders with pictures as (product, folder)."""
    every = topics()
    if not every:
        return [], []
    out, index = [], []
    for product, (name, folder, shown) in every.items():
        links = {t.file: t.page for t in shown}
        rows = []
        for n, t in enumerate(shown):
            page = Page(product, folder, links)
            body = page.blocks(t.lines)
            menu = "".join(f'<li><a href="{x.page}"{" aria-current=page" if x is t else ""}>{esc(x.title)}</a></li>' for x in shown)
            here = "".join(f'<li><a href="#{a}">{page.inline(h)}</a></li>' for a, h in page.headings)
            here = f'<nav class="here" aria-label="On this page"><b>On this page</b><ul>{here}</ul></nav>' if len(page.headings) > 2 else ""
            first, end, rest = body.partition("</p>") if body.startswith("<p>") else ("", "", body)
            first += end
            before = f'<a href="{shown[n - 1].page}">Back: {esc(shown[n - 1].title)}</a>' if n else "<span></span>"
            after = f'<a href="{shown[n + 1].page}">Next: {esc(shown[n + 1].title)}</a>' if n + 1 < len(shown) else ""
            out.append((t.page, f"{t.title} | {name}", t.summary, f'''<div class="wrap guide">
<details class="topics" open><summary>{esc(name)} documentation</summary><nav aria-label="Topics"><ol>{menu}</ol></nav><p><a href="docs.html">All documentation</a></p></details>
<article><h1>{esc(t.title)}</h1>{first}{here}{rest}<p class="steps">{before}{after}</p></article>
</div>''', product))
            words = " ".join([t.title, t.summary, *(h for _, h in page.headings)]).lower()
            rows.append(f'<li data-words="{esc(words)}"><a href="{t.page}">{esc(t.title)}</a><span>{esc(t.summary)}</span></li>')
        index.append(f'<section class="book"><h2 id="{product}">{esc(name)}</h2><ol>{"".join(rows)}</ol></section>')
    out.insert(0, ("docs.html", "Documentation", "How to set up and use DB Fabric and Compliance and Security, step by step.", f'''<div class="wrap library">
<div class="lead"><h1>Documentation</h1><p>How to set up and use our products, step by step. The same pages are in the apps.</p></div>
<p class="find"><label for="find-topic">Find a topic</label><input id="find-topic" type="search" autocomplete="off"><span id="topics-found" role="status"></span></p>
{"".join(index)}</div>''', ""))
    return out, [(product, folder / "img") for product, (_, folder, _) in every.items() if (folder / "img").is_dir()]
