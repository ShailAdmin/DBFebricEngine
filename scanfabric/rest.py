"""Asking the Azure and Google Cloud web services. Only reads: GET, and the few POST calls that are listed by name.

The one exception is RestPlace.change, for tagging.py: it can set tags, and nothing else."""

from __future__ import annotations

import json
import re
import threading
import time
from typing import Any, Callable

import requests

from .providers import Failed, Place, Problem

HOSTS = re.compile(r"^https://(login\.microsoftonline\.com|management\.azure\.com|graph\.microsoft\.com|([a-z]+\.)?googleapis\.com|oauth2\.googleapis\.com)/")
POSTS = re.compile(r"(/oauth2/v2\.0/token|oauth2\.googleapis\.com/token|:getIamPolicy|:testIamPermissions|logging\.googleapis\.com/v2/entries:list)$")  # signing in, and reads that Google made a POST

NAME = r"[\w.()~%-]+"
CHANGES = {  # the only calls that change something, with what they may send
    ("PATCH", rf"https://management\.azure\.com/subscriptions/{NAME}(/{NAME})*/providers/Microsoft\.Resources/tags/default\?api-version=2021-04-01"): {"operation", "properties"},
    ("POST", rf"https://compute\.googleapis\.com/compute/v1/projects/{NAME}/(global|zones/{NAME}|regions/{NAME})/{NAME}/{NAME}/setLabels"): {"labels", "labelFingerprint"},
    ("PATCH", rf"https://storage\.googleapis\.com/storage/v1/b/{NAME}"): {"labels"},
    ("PATCH", rf"https://bigquery\.googleapis\.com/bigquery/v2/projects/{NAME}/datasets/{NAME}"): {"labels"},
}


class Tokens:
    """Sign-in tokens, renewed shortly before they end."""

    def __init__(self, ask: Callable[[str], tuple[str, float]]):
        self.ask, self.kept, self.lock = ask, {}, threading.Lock()

    def get(self, scope: str) -> str:
        with self.lock:
            token, until = self.kept.get(scope, ("", 0))
            if time.time() > until - 120:
                token, seconds = self.ask(scope)
                self.kept[scope] = token, time.time() + seconds
            return token


def only_tags(method: str, url: str, body: dict) -> bool:
    if not any(method == m and re.fullmatch(u, url) and set(body) <= keys for (m, u), keys in CHANGES.items()):
        return False
    return "properties" not in body or body.get("operation") == "Merge" and set(body["properties"]) == {"tags"}


def send(method: str, url: str, tagging: bool = False, **kw: Any) -> requests.Response:
    if not HOSTS.match(url) or tagging and not only_tags(method, url, kw["json"]) or not tagging and method != "GET" and not (method == "POST" and POSTS.search(url.split("?")[0])):
        raise Failed("NotARead", "This service does not make this call, because it could change something.")
    for wait in (2, 5, 10, 0):
        try:
            r = requests.request(method, url, timeout=(8, 40), allow_redirects=False, **kw)
        except requests.RequestException as exc:
            if not wait:
                raise Failed("NoAnswer", f"The service could not be reached ({type(exc).__name__}).") from None
        else:
            if r.status_code not in (429, 500, 502, 503, 504) or not wait:
                return r
            wait = min(int(r.headers["Retry-After"]) if r.headers.get("Retry-After", "").isdigit() else wait, 30)
        time.sleep(wait)
    raise Failed("NoAnswer", "The service did not answer.")


class RestPlace(Place):
    def __init__(self, tokens: Tokens, *args: Any):
        super().__init__(*args)
        self.tokens = tokens

    def scope(self, url: str, change: bool = False) -> str:
        raise NotImplementedError

    def wrong(self, r: requests.Response) -> Failed:
        raise NotImplementedError

    def ask(self, url: str, method: str = "GET", body: dict | None = None) -> dict:
        def go():
            r = send(method, url, headers={"Authorization": f"Bearer {self.tokens.get(self.scope(url))}"}, **({"json": body} if body is not None else {}))
            if r.status_code >= 400:
                raise self.wrong(r)
            return r.json() if r.content else {}
        return self.once((method, url, json.dumps(body)), go)

    def change(self, method: str, url: str, body: dict, etag: str | None = None) -> None:
        """Set tags. `etag` makes the cloud refuse when somebody else changed the resource meanwhile."""
        r = send(method, url, True, headers={"Authorization": f"Bearer {self.tokens.get(self.scope(url, True))}", **({"If-Match": etag} if etag else {})}, json=body)
        if r.status_code >= 400:
            raise self.wrong(r)

    def pages(self, url: str, key: str, following: Callable[[dict, str], str | None]) -> list:
        def go():
            out, at = [], url
            while at:
                got = self.ask(at)
                out += got.get(key) or []
                at = following(got, url)
            return out
        return self.once(("pages", url), go)


__all__ = ["Failed", "Problem", "RestPlace", "Tokens", "send"]
