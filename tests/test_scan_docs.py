"""The documentation in the console, which the website publishes too."""

import re

from test_scan_app import Desk

from scanfabric import manual


def test_format():
    names, files = {t["file"] for t in manual.topics()}, sorted(manual.FOLDER.glob("*.md"))
    assert len(files) == len(names) == len({t["id"] for t in manual.topics()}) >= 20
    for f in files:
        text, lines = f.read_text("utf-8"), f.read_text("utf-8").split("\n")
        assert lines[0].startswith("# "), f.name
        plain = re.sub(r"```.*?```", "", text, flags=re.S)
        assert not re.search(r"<(?!!-- operator -->)[a-zA-Z/!]", plain), f"{f.name} has HTML in it"
        assert text.count("```") % 2 == 0 and not re.search(r"^(# .*\n(?:.*\n)*# |####)", plain, re.M), f.name
        for alt, link in re.findall(r"(!?)\[[^\]]+\]\(([^)]+)\)", plain):
            assert (link.startswith("https://") or link in names) if not alt else (manual.FOLDER / link).is_file(), f"{f.name} links to {link}"
        if manual.MARK not in text:
            assert not re.search(r"\bCIS\b", text), f"{f.name} is public, and may not use this name"
            for link in re.findall(r"\]\((\d\d-[^)]+)\)", text):
                assert manual.MARK not in (manual.FOLDER / link).read_text("utf-8"), f"{f.name} links to a page that customers do not have"
        else:
            assert lines[1] == manual.MARK


def test_who_sees_what(tmp_path):
    desk = Desk(tmp_path)
    _, ann = desk.customer("Acme")
    mine, theirs = desk.boss.get("/internal/docs").json(), ann.get("/internal/docs").json()
    assert {t["id"] for t in mine} - {t["id"] for t in theirs} == {t["id"] for t in mine if t["operator"]} and not any(t["operator"] for t in theirs)
    assert theirs[0]["id"] == "first-steps" and theirs[0]["about"].endswith(".") and "<!--" not in str(mine)
    assert ann.get("/internal/docs/img/overview.png").headers["content-type"] == "image/png" and ann.get("/internal/docs/img/..%2f01-first-steps.md").status_code == 404
