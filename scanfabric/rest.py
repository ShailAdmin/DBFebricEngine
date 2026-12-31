"""Asking the Azure and Google Cloud web services. Only reads: GET, and the few POST calls that are listed by name."""

from __future__ import annotations

import json
import re
import threading
import time
from typing import Any, Callable

import requests

from .providers import Failed, Place, Problem

HOSTS = re.compile(r"^https://(login\.microsoftonline\.com|management\.azure\.com|graph\.microsoft\.com|([a-z]+\.)?googleapis\.com|oauth2\.googleapis\.com)/")
POSTS = re.compile(r"(/oauth2/v2\.0/token|oauth2\.googleapis\.com/token|:getIamPolicy)$")  # signing in, and a read that Google made a POST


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


def send(method: str, url: str, **kw: Any) -> requests.Response:
    if not HOSTS.match(url) or method != "GET" and not (method == "POST" and POSTS.search(url.split("?")[0])):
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

    def scope(self, url: str) -> str:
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
