"""The documentation in the console. The files in docs/ are Markdown, and the website publishes the same ones.

Line 1 of a file is its title. Files with the operator mark on line 2 are only for the company that runs the service."""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

FOLDER, MARK = Path(__file__).parent / "docs", "<!-- operator -->"


@lru_cache(1)
def topics() -> tuple[dict, ...]:
    out = []
    for f in sorted(FOLDER.glob("[0-9]*.md")):
        title, *lines = f.read_text("utf-8").strip().split("\n")
        operator = lines[:1] == [MARK]
        text = "\n".join(lines[operator:]).strip()
        out.append({"id": re.sub(r"^\d+-", "", f.stem), "file": f.name, "title": title.removeprefix("# "), "about": text.split("\n", 1)[0], "text": text.split("\n", 1)[1].strip(), "operator": operator})
    return tuple(out)


def picture(name: str) -> Path | None:
    """Only files that are in the folder, whatever somebody puts into the address."""
    return next((f for f in (FOLDER / "img").iterdir() if f.name == name and f.suffix == ".png"), None)
