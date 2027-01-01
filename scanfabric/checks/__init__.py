"""The list of checks. Each one looks at one thing and says what to do when it is wrong.

Texts are our own, written from the cloud providers' documentation. Never copy text from a benchmark: the CIS
Benchmarks may not be used commercially without a licence. `cis` and `aws` only hold control numbers."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Iterator

SEVERITIES = ("critical", "high", "medium", "low")
WEIGHT = {"critical": 10, "high": 5, "medium": 2, "low": 1}


@dataclass(frozen=True)
class Row:
    """What a check found about one resource."""
    ok: bool
    resource: str
    name: str = ""
    detail: str = ""
    title: str = ""     # these three only when the finding says more than the check, as for a known vulnerability
    severity: str = ""
    fix: str = ""


def good(resource: str, name: str = "") -> Row:
    return Row(True, resource, name or resource)


def bad(resource: str, detail: str, name: str = "") -> Row:
    return Row(False, resource, name or resource, detail)


@dataclass(frozen=True)
class Check:
    id: str
    provider: str
    area: str
    title: str        # what should be true
    severity: str
    scope: str        # region, account or organization
    why: str
    fix: tuple[str, ...]
    run: Callable[[Any], Iterator[Row]] = field(repr=False)
    cli: str = ""     # {name}, {resource}, {region} and {account} are filled in and quoted
    cis: tuple[str, ...] = ()   # a ~ at the end: the check covers only a part of that control
    aws: tuple[str, ...] = ()
    link: str = ""


ALL: dict[str, Check] = {}


def check(id: str, title: str, severity: str, area: str, *, why: str, fix: list[str], scope: str = "region", provider: str = "aws",
          cli: str = "", cis: str = "", aws: str = "", link: str = ""):
    assert severity in SEVERITIES and id not in ALL, id

    def add(run):
        ALL[id] = Check(id, provider, area, title, severity, scope, why, tuple(fix), run, cli, tuple(cis.split()), tuple(aws.split()), link)
        return run
    return add


def of(provider: str) -> list[Check]:
    return [c for c in ALL.values() if c.provider == provider]


from . import aws_ai, aws_identity, aws_logging, aws_network, aws_storage, aws_workloads, azure, enable, gcp, server, web  # noqa: E402,F401
