from __future__ import annotations

import re

from .base import Column, Connector, ConnectorError, Filter, Refused, TableRef, Writer
from .catalog import BY_ID, ENGINES, secret_names

SQL_DRIVERS = {"postgresql", "cockroachdb", "redshift", "mysql", "mariadb", "mssql", "oracle", "sqlite", "snowflake", "bigquery", "db2"}


def open_connector(engine_id: str, config: dict, purpose: str = "job") -> Connector:
    """Build a connector. Drivers are imported on first use to keep start-up quick."""
    from .. import network
    driver = BY_ID[engine_id]["driver"]
    network.check(driver, config)
    if driver in SQL_DRIVERS:
        from .sql import SqlConnector
        return SqlConnector(config, purpose, driver)
    if driver == "dynamodb":
        from .dynamo import DynamoConnector
        return DynamoConnector(config, purpose)
    if driver == "mongodb":
        from .mongo import MongoConnector
        return MongoConnector(config, purpose)
    if driver == "clickhouse":
        from .clickhouse import ClickHouseConnector
        return ClickHouseConnector(config, purpose)
    if driver == "search":
        from .search import SearchConnector
        return SearchConnector(config, purpose)
    if driver == "redis":
        from .keyvalue import RedisConnector
        return RedisConnector(config, purpose)
    from .cassandra import CassandraConnector
    return CassandraConnector(config, purpose)


def explain(exc: BaseException, secrets: list[str] = ()) -> str:
    """A driver error as one readable line, without credentials in it."""
    if isinstance(exc, ConnectorError):
        return str(exc)
    orig = getattr(exc, "orig", None) or exc
    text = str(orig)
    if isinstance(getattr(orig, "args", None), tuple) and len(orig.args) >= 2 and isinstance(orig.args[0], int):
        text = orig.args[1].decode("utf-8", "replace") if isinstance(orig.args[1], bytes) else str(orig.args[1])
    text = re.sub(r"\s+", " ", re.sub(r"DB-Lib error message.*", "", text, flags=re.S)).strip() or type(orig).__name__
    text = re.sub(r"^ibm_db_dbi::\w+: |\[IBM\]\[[^\]]*\](\[[^\]]*\])? ?", "", text)
    if m := re.search(r"HTTPS?ConnectionPool\(host='([^']+)', port=(\d+)\)", text):
        why = "The certificate could not be checked." if "CERTIFICATE_VERIFY" in text else "Check the address, the port and the firewall."
        text = f"Could not connect to {m[1]} on port {m[2]}. {why}"
    for s in secrets:
        if s:
            text = text.replace(s, "•••")
    return text[:600]


__all__ = ["BY_ID", "ENGINES", "Column", "Connector", "ConnectorError", "Filter", "Refused", "TableRef", "Writer",
           "explain", "open_connector", "secret_names"]
