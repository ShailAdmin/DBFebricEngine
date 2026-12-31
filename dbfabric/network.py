"""Where the hosted service may connect to.

Customers type the addresses of their databases, mail servers and directories. Without limits they could
point one at this server, at another machine on our own network, or at the cloud provider's metadata
address, which hands out credentials. Off by default: on a server of your own those addresses are wanted.

Three layers: names are checked before a driver starts, every connection made by Python code is checked
again at the moment it is made, and deploy/firewall.sh covers drivers written in C.
"""

from __future__ import annotations

import ipaddress
import re
import socket
import sys

from .connectors.base import ConnectorError

on = False
_allowed: list = []
_resolvers: set[str] = set()
_hooked = False
NAME = re.compile(r"[A-Za-z0-9_](?:[A-Za-z0-9._-]*[A-Za-z0-9_])?\.?")
_NAT64, _6TO4 = ipaddress.ip_network("64:ff9b::/96"), ipaddress.ip_network("2002::/16")


class Blocked(ConnectorError, OSError):
    """An address customers may not use. Also an OSError, so that drivers clean up as for any failed connection."""


def protect(allow: str = "") -> None:
    """Turn the limits on for this process. `allow` lists networks that are fine anyway, separated by commas."""
    global on, _allowed, _resolvers, _hooked
    on = True
    _allowed = [ipaddress.ip_network(n.strip(), strict=False) for n in allow.split(",") if n.strip()]
    try:
        with open("/etc/resolv.conf") as f:
            _resolvers = {w[1].split("%")[0] for line in f if len(w := line.split()) > 1 and w[0] == "nameserver"}
    except OSError:
        _resolvers = set()
    if not _hooked:
        _hooked = True
        sys.addaudithook(_watch)
        plain = socket.socket.connect, socket.socket.connect_ex
        socket.socket.connect = lambda self, address: plain[0](self, _pin(self, address))
        socket.socket.connect_ex = lambda self, address: plain[1](self, _pin(self, address))


def public(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%")[0])
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    if any(ip in n for n in _allowed if n.version == ip.version):
        return True
    if ip.version == 6 and (ip in _NAT64 or ip in _6TO4):
        return False
    return ip.is_global and not ip.is_multicast


def _refuse(host: str) -> Blocked:
    return Blocked(f"{host} is not a public address. This service can only connect to servers that are reachable over the internet.")


def lookup(host: str) -> str:
    """The address of a server, after checking that every address behind its name is allowed."""
    host = host.strip().strip("[]")
    try:
        found = [str(ipaddress.ip_address(host))]
    except ValueError:
        if not NAME.fullmatch(host):
            raise Blocked(f"“{host[:100]}” is not the name of a server.") from None
        try:
            found = [a[4][0] for a in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)]
        except (OSError, UnicodeError):
            raise Blocked(f"There is no server called {host}.") from None
    if not found or not all(public(a) for a in found):
        raise _refuse(host)
    return found[0]


def _pin(sock: socket.socket, address):
    """Turn a name into the address that was checked, so that it cannot change in between."""
    if on and sock.family in (socket.AF_INET, socket.AF_INET6) and isinstance(address, tuple):
        try:
            ipaddress.ip_address(str(address[0]).split("%")[0])
        except ValueError:
            return (lookup(str(address[0])), *address[1:])
    return address


def _watch(event: str, args: tuple) -> None:
    if not on or event not in ("socket.connect", "socket.sendto", "socket.sendmsg"):
        return
    sock, address = args[0], args[1]
    if address is None:  # sendmsg on a connected socket
        return
    if sock.family not in (socket.AF_INET, socket.AF_INET6):
        raise Blocked("Connections inside this server are not allowed.")
    host, port = str(address[0]), address[1]
    if port == 53 and host in _resolvers:
        return
    try:
        fine = public(host)
    except ValueError:
        fine = False
    if not fine:
        raise _refuse(host)


def check(driver: str, config: dict) -> None:
    """Refuse settings that would reach into this server. Runs every time a connector is opened."""
    if not on:
        return
    if driver == "sqlite":
        raise ConnectorError("SQLite files are not available here, because they would have to be on our server.")
    if driver == "dynamodb" and not (config.get("access_key") and config.get("secret_key")):
        raise ConnectorError("Enter the access key ID and the secret access key.")
    if driver == "bigquery" and not str(config.get("credentials") or "").strip():
        raise ConnectorError("Paste the service account key.")
    if driver == "snowflake" and not re.fullmatch(r"[A-Za-z0-9_.-]+", str(config.get("account") or "")):
        raise ConnectorError("That is not a Snowflake account identifier.")
    if driver == "db2" and any(set(";{}") & set(str(v)) for k, v in config.items() if k != "ca_cert"):
        raise ConnectorError("The Db2 settings cannot contain ; { or }.")
    for entry in str(config.get("host") or "").split(",") if config.get("host") else []:
        entry = entry.strip()
        if entry.startswith("["):
            name = entry[1:].split("]")[0]
        else:
            name = entry.rsplit(":", 1)[0] if entry.count(":") == 1 else entry
        if config.get("srv"):  # only names servers, which are checked when they are reached
            if not NAME.fullmatch(name):
                raise Blocked(f"“{name[:100]}” is not the name of a server.")
        else:
            lookup(name)
