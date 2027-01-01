"""The documentation in dbfabric/docs, which the app and the website both show."""
import re

import pytest

from dbfabric import guide
from test_cloud import cloud, operator, org  # noqa: F401
from test_users import client  # noqa: F401

FILES = sorted(guide.DOCS.glob("*.md"))
NAMES = {f.name: f.read_text("utf-8") for f in FILES}


def slug(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


@pytest.mark.parametrize("name", NAMES)
def test_each_file_keeps_to_the_agreed_format(name):
    text = NAMES[name]
    assert guide.NAME.fullmatch(name)
    assert text.startswith("# ") and text.count("```") % 2 == 0
    prose = re.sub(r"```.*?```", "", text, flags=re.S)
    assert not re.search(r"<(?!!-- operator -->)[a-z/!]", prose), "no HTML"
    assert not re.search(r"^(#{4,}|[ \t]+[-*\d])", prose, re.M), "only ## and ###, and no lists inside lists"
    for table in re.findall(r"(?:^\|.*\n)+", prose, re.M):
        assert len({row.count("|") for row in table.splitlines()}) == 1, table
    assert len(re.findall(r"^## (.+)$", prose, re.M)) == len(set(re.findall(r"^## (.+)$", prose, re.M)))


@pytest.mark.parametrize("name", NAMES)
def test_links_and_pictures_exist(name):
    operator = guide.OPERATOR in NAMES[name]
    for picture, target in re.findall(r"(!?)\[[^\]]*\]\(([^)]+)\)", NAMES[name]):
        if target.startswith("https://"):
            continue
        if picture:
            assert guide.picture(target.removeprefix("img/")), target
        else:
            assert target in NAMES, target
            assert operator or guide.OPERATOR not in NAMES[target], f"customers can't open {target}"


def test_every_picture_is_used():
    used = set(re.findall(r"\(img/([^)]+)\)", "".join(NAMES.values())))
    assert used == {f.name for f in (guide.DOCS / "img").iterdir()}


def test_each_page_of_the_app_links_to_a_topic_that_exists():
    web = guide.DOCS.parent.parent / "web" / "src"
    main, operator = (web / "main.tsx").read_text(), (web / "pages" / "Operator.tsx").read_text()
    linked = re.findall(r': "([a-z-]+)"', re.search(r"const HELP[^{]*\{(.*?)\};", main, re.S)[1]) + re.findall(r': "([a-z-]+)"', re.search(r"const HELP[^{]*\{(.*?)\};", operator)[1]) + ["customers"]
    linked += re.findall(r'"/guide/([a-z-]+)"', (web / "pages" / "Users.tsx").read_text() + (web / "pages" / "Notifications.tsx").read_text())
    assert set(linked) <= {t["id"] for t in guide.topics()}


def test_who_can_read_what(client):
    everything = client.get("/internal/guide").json()
    assert {t["operator"] for t in everything} == {True, False}
    assert all(guide.OPERATOR not in t["text"] and t["title"] for t in everything)
    made = client.post("/internal/users", json={"username": "asha", "role": "maintainer"}).json()
    client.post("/internal/logout")
    client.post("/internal/login", json={"username": "asha", "password": made["password"]})
    client.post("/internal/password", json={"current": made["password"], "new": "another-long-one"})
    assert not any(t["operator"] for t in client.get("/internal/guide").json())
    assert client.get("/internal/guide/img/map-columns.png").headers["content-type"] == "image/png"
    for bad in ("nope.png", "..%2F01-get-started.md", "%2e%2e%2f%2e%2e%2fapp.py"):
        assert client.get(f"/internal/guide/img/{bad}").status_code == 404
    client.post("/internal/logout")
    assert client.get("/internal/guide").status_code == 401


def test_customers_do_not_see_the_operators_topics(cloud, operator):
    first = operator.get("/platform/guide").json()
    assert first[0]["operator"] and len(first) == len(NAMES)
    assert operator.get("/platform/guide/img/map-columns.png").status_code == 200
    asha = org(cloud, operator, "Asha Foods")
    mine = asha.t.get(f"/o/{asha.slug}/internal/guide").json()
    assert mine and not any(t["operator"] for t in mine)


def test_older_safari_can_read_the_built_scripts():
    """Safari before 16.4 refuses a whole script that has a lookbehind in it, and ignores (width<=900px)."""
    built = guide.DOCS.parent / "static" / "assets"
    for file in [*built.glob("*.js"), *built.glob("*.css")]:
        text = file.read_text("utf-8")
        assert "(?<!" not in text and "(?<=" not in text and "(width<" not in text, file.name
