"""The documentation of DB Fabric itself: the Markdown files in docs/. The website shows the same files.

Line 1 is "# Title". If line 2 is the operator mark, the topic is only for whoever runs the server.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

DOCS = Path(__file__).parent / "docs"
OPERATOR = "<!-- operator -->"
NAME = re.compile(r"(\d+)-([a-z0-9-]+)\.md")
PICTURE = re.compile(r"[a-z0-9-]+\.png")


@lru_cache(maxsize=1)
def topics() -> tuple[dict, ...]:
    """Every topic in reading order. The files only change with an update, which restarts the app."""
    out = []
    for file in sorted(DOCS.glob("*.md")):
        if not (name := NAME.fullmatch(file.name)):
            continue
        title, _, text = file.read_text("utf-8").partition("\n")
        operator = text.startswith(OPERATOR)
        out.append({"id": name[2], "title": title.removeprefix("# ").strip(), "operator": operator, "text": text.removeprefix(OPERATOR).strip()})
    return tuple(out)


def picture(name: str) -> Path | None:
    file = DOCS / "img" / name
    return file if PICTURE.fullmatch(name) and file.is_file() else None
