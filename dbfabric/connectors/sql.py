"""Relational databases and warehouses, through SQLAlchemy."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import warnings
from collections import defaultdict
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

import sqlalchemy as sa
from sqlalchemy import event
from sqlalchemy.dialects import mssql, mysql, oracle, postgresql
from sqlalchemy.pool import NullPool

from .. import network
from .. import types as T
from .base import Column, Connector, ConnectorError, Filter, Refused, TableRef, Writer, _alike, too_many

warnings.filterwarnings("ignore", message="Did not recognize type")
warnings.filterwarnings("ignore", message="Dialect sqlite.*Decimal")

log = logging.getLogger("dbfabric")
VALUE_ERRORS = re.compile(r"\((?:1364|1264|1366|1406|2628|8152|8115),|ORA-(?:12899|01438|01400)")  # not sorted under data errors by the drivers
API_TIMEOUT = 30  # seconds a query behind an API endpoint may run
SYSTEM_SCHEMAS = {
    "postgresql": {"information_schema", "pg_catalog", "pg_toast"},
    "cockroachdb": {"information_schema", "pg_catalog", "crdb_internal", "pg_extension"},
    "redshift": {"information_schema", "pg_catalog", "pg_internal", "catalog_history", "pg_auto_copy", "pg_automv", "pg_s3", "pg_mv"},
    "mysql": {"information_schema", "performance_schema", "mysql", "sys"},
    "mariadb": {"information_schema", "performance_schema", "mysql", "sys"},
    "mssql": {"information_schema", "sys", "guest"},
    "snowflake": {"information_schema"},
    "oracle": set(),
    "db2": {"nullid", "sqlj", "systools", "errorschema"},
    "bigquery": set(),
    "sqlite": set(),
}
ORACLE_SYSTEM = """
    select username from all_users where oracle_maintained = 'N' order by username
"""
# Engines whose drivers send executemany() one row at a time.
MULTI_VALUES = {"mssql": 10**9, "redshift": 30000, "bigquery": 9000}


def _ca_file(config: dict) -> str | None:
    pem = (config.get("ca_cert") or "").strip()
    if not pem:
        return None
    folder = Path(os.environ.get("DBFABRIC_DATA", "data")) / "certs"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (hashlib.sha256(pem.encode()).hexdigest()[:24] + ".pem")
    if not path.exists():
        path.write_text(pem + "\n")
    return str(path)


def _system_ca() -> str:
    for path in ("/etc/ssl/certs/ca-certificates.crt", "/etc/pki/tls/certs/ca-bundle.crt"):
        if os.path.exists(path):
            return path
    import certifi
    return certifi.where()


class SqlConnector(Connector):
    supports_sql = True

    def __init__(self, config: dict, purpose: str = "job", driver: str = "postgresql"):
        super().__init__(config, purpose)
        self.driver = driver
        self.transactional = driver != "bigquery"
        url, options = getattr(self, f"_open_{driver}")(config)
        if purpose == "api":
            options.setdefault("pool_size", 5)
            options.setdefault("max_overflow", 15)
            options.setdefault("pool_recycle", 1800)
            options.setdefault("pool_pre_ping", True)
        elif driver == "sqlite":
            options["poolclass"] = NullPool
        else:
            # Keep one connection between steps. Opening one for each makes some servers refuse.
            options.update(pool_size=1, max_overflow=10, pool_pre_ping=True)
        self.engine = sa.create_engine(url, **options)
        event.listen(self.engine, "connect", self._on_connect)
        event.listen(self.engine, "do_connect", self._before_connect)

    # ---- opening --------------------------------------------------------
    def _url(self, drivername: str, c: dict, **query: str) -> sa.URL:
        return sa.URL.create(drivername, c.get("username") or None, c.get("password") or None,
                             c.get("host"), int(c["port"]) if c.get("port") else None,
                             c.get("database") or None, query)

    def _open_postgresql(self, c: dict, drivername: str = "postgresql+psycopg"):
        args: dict[str, Any] = {"connect_timeout": 10, "application_name": "dbfabric"}
        tls = c.get("tls", "auto")
        ca = _ca_file(c)
        if tls == "require":
            args["sslmode"] = "require"
        elif tls == "verify":
            args.update(sslmode="verify-full", sslrootcert=ca or _system_ca())
        return self._url(drivername, c), {"connect_args": args}

    def _open_cockroachdb(self, c: dict):
        return self._open_postgresql(c, "cockroachdb+psycopg")

    def _open_redshift(self, c: dict):
        return self._url("redshift+redshift_connector", c), {"connect_args": {"timeout": 30}}

    def _open_mysql(self, c: dict, drivername: str = "mysql+pymysql"):
        args: dict[str, Any] = {"connect_timeout": 10, "charset": "utf8mb4"}
        tls = c.get("tls", "auto")
        if tls == "require":
            args["ssl"] = {"check_hostname": False, "verify_mode": "none", "ca": _system_ca()}
        elif tls == "verify":
            args["ssl"] = {"ca": _ca_file(c) or _system_ca(), "check_hostname": True, "verify_mode": "required"}
        if self.purpose == "api":
            args["read_timeout"] = API_TIMEOUT + 5
        return self._url(drivername, c), {"connect_args": args}

    def _open_mariadb(self, c: dict):
        return self._open_mysql(c, "mariadb+pymysql")

    def _open_mssql(self, c: dict):
        args: dict[str, Any] = {"login_timeout": 10, "appname": "dbfabric", "tds_version": "7.4"}
        tls = c.get("tls", "auto")
        if tls == "require":
            args["encryption"] = "require"
        elif tls == "verify":
            args["encryption"] = "strict"
            args.pop("tds_version")
        if self.purpose == "api":
            args["timeout"] = API_TIMEOUT
        return self._url("mssql+pymssql", c), {"connect_args": args}

    def _open_oracle(self, c: dict):
        import oracledb
        oracledb.defaults.fetch_lobs = False
        args = {"host": c["host"], "port": int(c["port"]), "service_name": c.get("database"),
                "user": c.get("username"), "password": c.get("password"), "tcp_connect_timeout": 10}
        if c.get("tls") == "verify":
            args["protocol"] = "tcps"
        return "oracle+oracledb://", {"connect_args": args}

    def _open_sqlite(self, c: dict):
        path = Path(c["path"]).expanduser()
        if not path.is_absolute():
            raise ConnectorError("Give the full path of the SQLite file, starting with /.")
        data = Path(os.environ.get("DBFABRIC_DATA", "data")).resolve()
        if path.resolve().is_relative_to(data):
            raise ConnectorError("That folder holds this app's own settings. Choose a file elsewhere.")
        if not path.exists() and not c.get("create"):
            raise ConnectorError(f"There is no file at {path}. Check the path, or tick “Create the file if it is missing”.")
        return sa.URL.create("sqlite", database=str(path)), {"connect_args": {"timeout": 30}}

    def _open_db2(self, c: dict):
        options = {"CONNECTTIMEOUT": "10"}
        if c.get("tls") == "verify":
            options["Security"] = "SSL"
            options["SSLServerCertificate"] = _ca_file(c) or _system_ca()
        if self.purpose == "api":
            options["QueryTimeout"] = str(API_TIMEOUT)
        return self._url("db2+ibm_db", c, **options), {}

    def _open_snowflake(self, c: dict):
        args: dict[str, Any] = {"login_timeout": 20}
        if c.get("private_key"):
            from cryptography.hazmat.primitives import serialization as s
            key = s.load_pem_private_key(c["private_key"].encode(), password=None)
            args["private_key"] = key.private_bytes(s.Encoding.DER, s.PrivateFormat.PKCS8, s.NoEncryption())
        query = {k: c[k] for k in ("warehouse", "role") if c.get(k)}
        url = sa.URL.create("snowflake", c["username"], None if c.get("private_key") else c.get("password"),
                            c["account"], database=c["database"], query=query)
        return url, {"connect_args": args}

    def _open_bigquery(self, c: dict):
        options: dict[str, Any] = {}
        if c.get("credentials"):
            try:
                options["credentials_info"] = json.loads(c["credentials"])
            except ValueError:
                raise ConnectorError("The service account key is not valid JSON. Paste the whole key file.") from None
        if c.get("location"):
            options["location"] = c["location"]
        return f"bigquery://{c['project']}", options

    def _before_connect(self, _dialect, _record, _args, kwargs: dict) -> None:
        """Look at the address again for every connection, because a name can point somewhere else by now."""
        if network.on and self.config.get("host"):
            found = network.lookup(self.config["host"])
            if self.driver in ("postgresql", "cockroachdb"):
                kwargs["hostaddr"] = found

    def _on_connect(self, raw, _record) -> None:
        api = self.purpose == "api"
        statements: list[str] = []
        if self.driver in ("postgresql", "cockroachdb", "redshift"):
            if self.driver != "redshift":
                statements.append("SET TIME ZONE 'UTC'")
            if api:
                statements.append(f"SET statement_timeout TO {API_TIMEOUT * 1000}")
        elif self.driver in ("mysql", "mariadb"):
            statements.append("SET time_zone = '+00:00'")
            if api:
                statements.append(f"SET SESSION max_execution_time = {API_TIMEOUT * 1000}" if self.driver == "mysql"
                                  else f"SET SESSION max_statement_time = {API_TIMEOUT}")
        elif self.driver == "oracle":
            statements.append("ALTER SESSION SET TIME_ZONE = '+00:00'")
            if api:
                raw.call_timeout = API_TIMEOUT * 1000
        elif self.driver == "sqlite":
            statements.append("PRAGMA foreign_keys = ON")
        if statements:
            cur = raw.cursor()
            for s in statements:
                cur.execute(s)
            cur.close()
            raw.commit()

    def close(self) -> None:
        self.engine.dispose()

    # ---- looking around -------------------------------------------------
    def version(self) -> str:
        with self.engine.connect() as conn:
            info = conn.dialect.server_version_info
            if self.driver == "sqlite":
                import sqlite3
                conn.execute(sa.text("select count(*) from sqlite_master"))
                return sqlite3.sqlite_version
            conn.execute(sa.text({"oracle": "select 1 from dual", "db2": "select 1 from sysibm.sysdummy1"}.get(self.driver, "select 1")))
            return ".".join(str(p) for p in info) if info else "connected"

    def _schema(self, schema: str | None) -> str | None:
        return None if self.driver == "sqlite" else (schema or self.default_schema())

    def default_schema(self) -> str | None:
        if self.driver == "sqlite":
            return "main"
        if self.driver in ("mysql", "mariadb"):
            return self.config.get("database") or None
        with self.engine.connect() as conn:
            return conn.dialect.default_schema_name

    def schemas(self) -> list[str]:
        if self.driver == "sqlite":
            return ["main"]
        with self.engine.connect() as conn:
            if self.driver == "oracle":
                norm = conn.dialect.normalize_name
                return [norm(r[0]) for r in conn.execute(sa.text(ORACLE_SYSTEM))]
            names = sa.inspect(conn).get_schema_names()
        hidden = SYSTEM_SCHEMAS[self.driver]
        return sorted(n for n in names if n.lower() not in hidden and not n.startswith(("pg_temp", "pg_toast"))
                      and not (self.driver == "mssql" and n.startswith("db_") or self.driver == "db2" and n.lower().startswith("sys")))

    def tables(self, schema: str | None) -> list[dict]:
        schema = self._schema(schema)
        with self.engine.connect() as conn:
            insp = sa.inspect(conn)
            tables = [{"name": n, "kind": "table"} for n in insp.get_table_names(schema=schema)]
            views = [{"name": n, "kind": "view"} for n in insp.get_view_names(schema=schema)]
        prefix = f"{schema}."
        if self.driver == "bigquery":  # returns dataset-qualified names
            for t in tables + views:
                t["name"] = t["name"].removeprefix(prefix)
        return sorted(tables, key=lambda t: t["name"].lower()) + sorted(views, key=lambda t: t["name"].lower())

    def _columns(self, schema: str | None, table: str) -> list[Column]:
        schema = self._schema(schema)
        with self.engine.connect() as conn:
            insp = sa.inspect(conn)
            try:
                cols = insp.get_columns(table, schema=schema)
                keys = insp.get_pk_constraint(table, schema=schema).get("constrained_columns") or []
            except sa.exc.NoSuchTableError:
                cols = []
            if not cols:
                raise ConnectorError(f"There is no table called “{table}”.")
            out = []
            for c in cols:
                col = Column(
                    name=str(c["name"]), type=self._neutral(c["type"]), native=self._native(c["type"]),
                    nullable=bool(c.get("nullable", True)), pk=c["name"] in keys,
                    auto=c.get("autoincrement") is True or bool(c.get("identity")),
                )
                col._sa = c["type"]
                col.computed = bool(c.get("computed"))
                out.append(col)
            order = {k: i for i, k in enumerate(keys)}
            self._keys = getattr(self, "_keys", {})
            self._keys[(schema, table)] = sorted(order, key=order.get)
        return out

    def references(self, schema: str | None, table: str) -> set[str]:
        schema = self._schema(schema)
        with self.engine.connect() as conn:
            fks = sa.inspect(conn).get_foreign_keys(table, schema=schema)
        return {f["referred_table"] for f in fks if f.get("referred_schema") in (None, schema)}

    def _native(self, t: sa.types.TypeEngine) -> str:
        try:
            return t.compile(self.engine.dialect)
        except Exception:
            return type(t).__name__

    def _neutral(self, t: sa.types.TypeEngine) -> dict:
        name = type(t).__name__.upper()
        length = getattr(t, "length", None)
        if isinstance(t, (sa.Uuid, mssql.UNIQUEIDENTIFIER)):
            return {"kind": "uuid"}
        if name in ("JSON", "JSONB", "VARIANT", "OBJECT", "SUPER") or isinstance(t, (sa.JSON, sa.ARRAY)) or name.startswith(("ARRAY", "STRUCT")):
            return {"kind": "json"}
        if isinstance(t, sa.Boolean) or name == "BIT" and self.driver == "mssql":
            return {"kind": "boolean"}
        if name == "BIT" and self.driver in ("mysql", "mariadb"):
            return {"kind": "boolean"} if (length or 1) == 1 else {"kind": "integer", "bits": 64}
        if name == "TINYINT" and getattr(t, "display_width", None) == 1:
            return {"kind": "boolean"}
        if isinstance(t, (sa.LargeBinary, sa.types._Binary)) or name in ("BYTEA", "BLOB", "RAW", "IMAGE", "ROWVERSION", "TIMESTAMP") and self.driver == "mssql" or name in ("BYTEA", "RAW", "BYTES"):
            return {"kind": "binary"}
        if isinstance(t, sa.Integer):
            unsigned = getattr(t, "unsigned", False)
            if isinstance(t, sa.BigInteger) and unsigned:
                return {"kind": "decimal", "precision": 20, "scale": 0}
            if self.driver == "oracle":
                return {"kind": "decimal", "precision": 38, "scale": 0}
            if isinstance(t, sa.BigInteger) or unsigned or self.driver in ("sqlite", "bigquery", "cockroachdb"):
                return {"kind": "integer", "bits": 64}
            return {"kind": "integer", "bits": 16 if isinstance(t, sa.SmallInteger) or name == "TINYINT" else 32}
        if isinstance(t, sa.Float) or name in ("BINARY_DOUBLE", "BINARY_FLOAT", "FLOAT64"):
            return {"kind": "float"}
        if isinstance(t, (mssql.MONEY, mssql.SMALLMONEY)):
            return {"kind": "decimal", "precision": 19, "scale": 4}
        if isinstance(t, sa.Numeric):
            p, s = t.precision, t.scale
            if self.driver == "oracle" and p and not s and p <= 19:
                return {"kind": "integer", "bits": 64}
            if self.driver == "snowflake" and p == 38 and s == 0:
                return {"kind": "integer", "bits": 64}
            return {"kind": "decimal", "precision": p, "scale": s} if p else {"kind": "decimal"}
        if name in ("TIMESTAMP_TZ", "TIMESTAMP_LTZ", "DATETIMEOFFSET", "TIMESTAMPTZ"):
            return {"kind": "datetimetz"}
        if isinstance(t, sa.DateTime) or name.startswith("TIMESTAMP"):
            aware = getattr(t, "timezone", False) or getattr(t, "local_timezone", False)
            if name == "TIMESTAMP" and self.driver in ("mysql", "mariadb", "bigquery"):
                aware = True
            return {"kind": "datetimetz" if aware else "datetime"}
        if isinstance(t, sa.Date):
            return {"kind": "datetime" if self.driver == "oracle" else "date"}
        if isinstance(t, sa.Time):
            return {"kind": "time"}
        if isinstance(t, sa.Enum):
            return {"kind": "string", "length": t.length or 64}
        if isinstance(t, sa.String):
            big = isinstance(t, (sa.Text, sa.UnicodeText)) or not length or length < 0 or length > 8000
            return {"kind": "text"} if big else {"kind": "string", "length": length}
        return {"kind": "text"}

    # ---- reading --------------------------------------------------------
    def _from(self, schema: str | None, table: str):
        return sa.table(table, schema=self._schema(schema))

    def _where(self, schema, table, filters) -> list:
        out = []
        for f in self.typed_filters(schema, table, list(filters)):
            col = sa.column(f.column)
            if f.op == "is_null":
                out.append(col.is_(None))
            elif f.op == "not_null":
                out.append(col.is_not(None))
            elif f.op == "in":
                out.append(col.in_(f.value) if f.value else sa.false())
            elif f.op in ("contains", "starts_with"):
                text = sa.func.lower(sa.cast(col, self._make_type({"kind": "string", "length": 4000}, False)))
                fn = text.contains if f.op == "contains" else text.startswith
                out.append(fn(f.value.lower(), autoescape=True))
            else:
                value = f.value
                if self.driver == "sqlite":
                    kind = next(c.type["kind"] for c in self.columns(schema, table) if c.name == f.column)
                    value = _sqlite_literal(value, kind)
                    if kind in ("datetime", "datetimetz"):  # both 2024-01-01 10:00 and 2024-01-01T10:00 are in use
                        col = sa.func.replace(col, "T", " ")
                elif self.driver == "oracle" and hasattr(value, "hour") and hasattr(value, "year"):
                    # The driver sends dates without their fractions of a second. The session runs in UTC.
                    value = sa.func.to_timestamp(value.replace(tzinfo=None).isoformat(" ", "microseconds"), "YYYY-MM-DD HH24:MI:SS.FF6")
                out.append({"eq": col.__eq__, "ne": col.__ne__, "gt": col.__gt__, "gte": col.__ge__,
                            "lt": col.__lt__, "lte": col.__le__}[f.op](value))
        return out

    def _select_list(self, schema, table, names: list[str]) -> list:
        out = []
        info = {c.name: c for c in self.columns(schema, table)}
        for n in names:
            if n not in info:
                raise ConnectorError(f"Column “{n}” does not exist in {table}.")
            col = sa.column(n)
            if self.driver == "oracle" and info[n].type["kind"] == "datetimetz":
                col = sa.func.sys_extract_utc(col).label(n)
            elif self.driver == "mssql" and info[n].native.upper() in ("SQL_VARIANT", "GEOGRAPHY", "GEOMETRY", "HIERARCHYID", "XML", "NULL"):
                col = sa.cast(col, mssql.NVARCHAR(None)).label(n)
            out.append(col)
        return out

    def read(self, schema, table, columns, *, filters=(), order=(), limit=None, offset=0, batch=1000) -> Iterator[list[tuple]]:
        stmt = sa.select(*self._select_list(schema, table, columns)).select_from(self._from(schema, table))
        for clause in self._where(schema, table, filters):
            stmt = stmt.where(clause)
        if order:
            stmt = stmt.order_by(*[sa.column(n).desc() if desc else sa.column(n).asc() for n, desc in order])
        elif limit is not None:
            # Paging needs a stable order; the key is the natural one.
            keys = getattr(self, "_keys", {}).get((self._schema(schema), table)) or []
            if keys:
                stmt = stmt.order_by(*[sa.column(k) for k in keys])
            elif offset or self.driver == "mssql":
                stmt = stmt.order_by(sa.text("1"))
        if limit is not None:
            stmt = stmt.limit(limit)
        if offset:
            stmt = stmt.offset(offset)
        with self.engine.connect() as conn:
            if self.purpose == "job" and self.driver == "postgresql":
                conn = conn.execution_options(isolation_level="REPEATABLE READ")
            yield from self._fetch(conn, stmt, schema, table, columns, batch)

    def _fetch(self, conn, stmt, schema, table, columns: list[str], batch: int) -> Iterator[list[tuple]]:
        result = conn.execution_options(stream_results=True, max_row_buffer=batch).execute(stmt)
        kinds = {c.name: c.type["kind"] for c in self.columns(schema, table)}
        # These drivers hand JSON over as text; the others decode it.
        decode = [i for i, n in enumerate(columns) if kinds[n] == "json"] if self.driver in ("mysql", "mariadb", "sqlite", "snowflake") else []
        for part in result.partitions(batch):
            rows = [_decode(tuple(r), decode) for r in part] if decode else [tuple(r) for r in part]
            yield [_from_sqlite(r, columns, kinds) for r in rows] if self.driver == "sqlite" else rows

    def highest(self, schema, table, column, filters=()):
        what = sa.column(column)
        if self.driver == "sqlite" and self._is_stamp(schema, table, column):
            what = sa.func.replace(what, "T", " ")
        stmt = sa.select(sa.func.max(what)).select_from(self._from(schema, table))
        for clause in self._where(schema, table, filters):
            stmt = stmt.where(clause)
        with self.engine.connect() as conn:
            return conn.execute(stmt).scalar()

    def _is_stamp(self, schema, table, column: str) -> bool:
        return any(c.name == column and c.type["kind"] in ("datetime", "datetimetz") for c in self.columns(schema, table))

    @contextmanager
    def lookup(self, table: TableRef, keys: list[str]):
        with self.engine.connect() as conn:
            writer = SqlWriter(self, conn)
            typed = writer._table(table)
            cols = [sa.column(k, type_=typed.c[k].type) for k in keys]
            base = sa.select(*self._select_list(table.schema, table.name, table.names)).select_from(self._from(table.schema, table.name))

            def find(wanted: list[list]) -> list[tuple]:
                out = []
                wanted = writer._adapt(wanted)
                for i in range(0, len(wanted), 200):
                    chunk = wanted[i:i + 200]
                    clause = cols[0].in_([w[0] for w in chunk]) if len(cols) == 1 else sa.or_(*[sa.and_(*[c == v for c, v in zip(cols, w)]) for w in chunk])
                    for part in self._fetch(conn, base.where(clause), table.schema, table.name, table.names, 1000):
                        out += part
                return out
            yield find

    def count(self, schema, table, filters=()) -> int:
        stmt = sa.select(sa.func.count()).select_from(self._from(schema, table))
        for clause in self._where(schema, table, filters):
            stmt = stmt.where(clause)
        with self.engine.connect() as conn:
            return int(conn.execute(stmt).scalar())

    def query(self, sql, params, limit, offset):
        stmt = check_select(sql)
        binds = [sa.bindparam(n, type_=_bind_type(kind)) for n, (kind, _) in params.items()
                 if re.search(rf"(?<![:\w\\]):{re.escape(n)}\b", stmt)]
        text = sa.text(stmt).bindparams(*binds) if binds else sa.text(stmt)
        missing = set(text._bindparams) - set(params)
        if missing:
            raise ConnectorError(f"The query uses :{sorted(missing)[0]}, which is not in the parameter list.")
        with self.engine.connect() as conn:
            if self.driver in ("postgresql", "cockroachdb", "mysql", "mariadb"):
                conn.execute(sa.text("SET TRANSACTION READ ONLY") if self.driver not in ("mysql", "mariadb")
                             else sa.text("START TRANSACTION READ ONLY"))
            elif self.driver == "sqlite":
                conn.execute(sa.text("PRAGMA query_only = ON"))
            try:
                result = conn.execution_options(stream_results=True, max_row_buffer=500).execute(
                    text, {b.key: params[b.key][1] for b in binds})
                names = [str(k) for k in result.keys()]
                left = offset
                while left > 0:
                    skipped = len(result.fetchmany(min(left, 1000)))
                    if not skipped:
                        break
                    left -= skipped
                rows = [tuple(r) for r in result.fetchmany(limit)]
                result.close()
                return names, rows
            finally:
                conn.rollback()
                if self.driver == "sqlite":
                    conn.execute(sa.text("PRAGMA query_only = OFF"))

    # ---- single records -------------------------------------------------
    @contextmanager
    def _unit(self):
        """One transaction. What breaks a rule of the table is the caller's mistake, not a broken database."""
        try:
            with self.engine.begin() as conn:
                yield conn
        except sa.exc.IntegrityError as exc:
            log.info("a change was refused: %s", exc.orig)
            raise Refused("The table does not accept this. A key may already exist, a linked record may be missing or still in use, or a value is not allowed.") from exc
        except sa.exc.DBAPIError as exc:
            if not isinstance(exc, sa.exc.DataError) and not VALUE_ERRORS.search(str(exc.orig)[:300]):
                raise
            log.info("a change was refused: %s", exc.orig)
            raise Refused("The table does not accept this. A value is missing, too long, too large or of the wrong kind for its column.") from exc

    def add(self, schema, table, rows: list[dict]) -> list[dict]:
        info = {c.name: c for c in self.columns(schema, table)}
        out = []
        with self._unit() as conn:
            writer = SqlWriter(self, conn)
            for names, group in _alike(rows):
                if len(group) > 1 or self.driver in ("bigquery", "redshift", "snowflake"):
                    writer.insert(TableRef(schema, table, [info[n] for n in names]), [[r[n] for n in names] for r in group])
                    out += group
                    continue
                t = SqlWriter(self, conn)._table(TableRef(schema, table, [c for c in info.values() if c.name in names or c.pk]))
                if self.driver == "sqlite" and len(t.primary_key) == 1 and isinstance(next(iter(t.primary_key)).type, sa.Integer):
                    next(iter(t.primary_key)).autoincrement = True
                if self.driver == "mssql":  # OUTPUT does not work on tables with triggers
                    t.implicit_returning = False
                values = dict(zip(names, writer._adapt([[group[0][n] for n in names]])[0]))
                stmt = sa.insert(t).values(values) if values else sa.insert(t)
                if conn.dialect.name in ("postgresql", "cockroachdb") and len(t.primary_key):  # also finds keys made by a default, such as a UUID
                    made = conn.execute(stmt.returning(*t.primary_key.columns)).one()
                else:
                    made = conn.execute(stmt).inserted_primary_key or ()
                out.append({**{c.name: v for c, v in zip(t.primary_key.columns, made) if v is not None}, **group[0]})
        return out

    def _changed(self, schema, table, statement, clauses: list, most: int) -> int:
        with self._unit() as conn:
            if not self.transactional or self.driver in ("redshift", "snowflake"):  # nothing to take back, or no reliable count
                n = int(conn.execute(sa.select(sa.func.count()).select_from(self._from(schema, table)).where(*clauses)).scalar())
                if 0 < n <= most:
                    conn.execute(statement)
            else:
                n = conn.execute(statement).rowcount
            if n > most:  # leaving with an error takes the change back
                raise Refused(too_many(most))
        return n

    def change(self, schema, table, values: dict, filters, most: int) -> int:
        clauses = self._where(schema, table, filters)
        if not clauses:
            raise ConnectorError("A change needs at least one condition.")
        with self.engine.connect() as conn:
            writer = SqlWriter(self, conn)
            t = writer._table(TableRef(schema, table, [c for c in self.columns(schema, table) if c.name in values]))
        values = dict(zip(values, writer._adapt([list(values.values())])[0]))
        return self._changed(schema, table, sa.update(t).values(values).where(*clauses), clauses, most)

    def remove(self, schema, table, filters, most: int) -> int:
        clauses = self._where(schema, table, filters)
        if not clauses:
            raise ConnectorError("A change needs at least one condition.")
        return self._changed(schema, table, sa.delete(self._from(schema, table)).where(*clauses), clauses, most)

    # ---- creating and writing -------------------------------------------
    def _make_type(self, t: dict, pk: bool) -> sa.types.TypeEngine:
        """The best native column type for a neutral type."""
        d, kind = self.driver, t["kind"]
        my, pg = d in ("mysql", "mariadb"), d in ("postgresql", "cockroachdb")
        length = t.get("length")
        if kind in ("text", "json") and pk and (my or d in ("mssql", "oracle")):
            kind, length = "string", 255
        if kind == "integer":
            bits = t.get("bits", 64)
            return sa.SmallInteger() if bits == 16 else sa.Integer() if bits == 32 or (d == "sqlite" and pk) else sa.BigInteger()
        if kind == "decimal":
            p, s = t.get("precision"), t.get("scale") or 0
            cap = {"mysql": 65, "mariadb": 65, "postgresql": 1000, "cockroachdb": 1000, "sqlite": 1000}.get(d, 38)
            if d == "bigquery":
                return sa.types.BIGNUMERIC() if hasattr(sa.types, "BIGNUMERIC") else sa.Numeric()
            if not p:
                return sa.Numeric() if d in ("postgresql", "cockroachdb", "oracle", "sqlite") else sa.Numeric(38, 10)
            p = min(p, cap)
            return sa.Numeric(p, max(0, min(s, p, 30)))
        if kind == "float":
            return oracle.BINARY_DOUBLE() if d == "oracle" else mssql.FLOAT(53) if d == "mssql" else sa.Double()
        if kind == "boolean":
            return sa.Boolean()
        if kind == "string":
            length = length or 255
            if my and length > 2000 or d in ("mssql", "oracle") and length > 4000 or d == "bigquery":
                return self._make_type({"kind": "text"}, False)
            if d == "mssql":
                return mssql.NVARCHAR(length)
            if d == "oracle":
                return oracle.VARCHAR2(length) if length > 1000 else oracle.NVARCHAR2(length)
            if d == "redshift":  # lengths are in bytes there
                return sa.String(min(length * 4, 65535))
            return sa.String(length)
        if d == "db2" and kind in ("text", "json", "binary") and not pk:
            return sa.LargeBinary(2**30 - 1) if kind == "binary" else sa.Text(2**30 - 1)  # one megabyte otherwise
        if kind == "text":
            return (mysql.LONGTEXT() if my else mssql.NVARCHAR(None) if d == "mssql"
                    else sa.String(65535) if d == "redshift" else sa.String() if d in ("bigquery", "snowflake") else sa.Text())
        if kind == "date":
            return sa.Date()
        if kind == "time":
            return sa.String(20) if d == "oracle" else mysql.TIME(fsp=6) if my else sa.Time()
        if kind in ("datetime", "datetimetz"):
            aware = kind == "datetimetz"
            if my:
                return mysql.DATETIME(fsp=6)
            if d == "mssql":
                return mssql.DATETIMEOFFSET(6) if aware else mssql.DATETIME2(6)
            if d == "bigquery":
                return sa.TIMESTAMP() if aware else sa.DateTime()
            if d == "snowflake":
                from snowflake.sqlalchemy import TIMESTAMP_NTZ, TIMESTAMP_TZ
                return TIMESTAMP_TZ() if aware else TIMESTAMP_NTZ()
            return sa.TIMESTAMP(timezone=aware) if d != "sqlite" else sa.DateTime()
        if kind == "binary":
            return mysql.LONGBLOB() if my else mssql.VARBINARY("max") if d == "mssql" else sa.LargeBinary()
        if kind == "json":
            return postgresql.JSONB() if pg else sa.JSON() if my or d == "sqlite" else self._make_type({"kind": "text"}, False)
        if kind == "uuid":
            return postgresql.UUID() if pg else mssql.UNIQUEIDENTIFIER() if d == "mssql" else sa.String(36)
        return sa.Text()

    def create_table(self, table: TableRef) -> None:
        keys = [c for c in table.columns if c.pk]
        cols = []
        for c in table.columns:
            auto = c.auto and len(keys) == 1 and c.pk and c.type["kind"] == "integer" and self.driver not in ("oracle", "bigquery", "redshift")
            cols.append(sa.Column(c.name, self._make_type(c.type, c.pk), primary_key=c.pk,
                                  nullable=c.nullable and not c.pk, autoincrement=auto))
        options = {"mysql_charset": "utf8mb4", "mariadb_charset": "utf8mb4"}
        t = sa.Table(table.name, sa.MetaData(), *cols, schema=self._schema(table.schema), **options)
        with self.engine.begin() as conn:
            t.create(conn)
        self._column_cache.pop((table.schema, table.name), None)

    @contextmanager
    def writer(self):
        with self.engine.connect() as conn:
            try:
                yield SqlWriter(self, conn)
                conn.commit()
            except BaseException:
                conn.rollback()
                raise


class SqlWriter(Writer):
    def __init__(self, owner: SqlConnector, conn: sa.Connection):
        self.owner, self.conn = owner, conn
        self._tables: dict = {}

    def _table(self, ref: TableRef) -> sa.Table:
        key = (ref.schema, ref.name)
        if key not in self._tables:
            cols = []
            for c in ref.columns:
                t = c._sa
                if isinstance(t, sa.JSON):  # keep SQL NULL as NULL, not JSON null
                    t = type(t)(none_as_null=True)
                elif isinstance(t, (sa.Enum, sa.Numeric)) and self.owner.driver != "postgresql":
                    t = sa.String() if isinstance(t, sa.Enum) else t
                cols.append(sa.Column(c.name, t, primary_key=c.pk, autoincrement=c.auto))
            self._tables[key] = sa.Table(ref.name, sa.MetaData(), *cols, schema=self.owner._schema(ref.schema))
        return self._tables[key]

    def _adapt(self, rows: list[list]) -> list[list]:
        if self.owner.driver == "oracle":  # the driver drops offsets; the session runs in UTC
            return [[v.replace(tzinfo=None) if getattr(v, "tzinfo", None) else v for v in r] for r in rows]
        return rows

    def clear(self, ref: TableRef) -> None:
        self.conn.execute(sa.delete(self._table(ref)).where(sa.text("1=1")))

    def insert(self, ref: TableRef, rows: list[list]) -> None:
        t = self._table(ref)
        names = ref.names
        data = [dict(zip(names, r)) for r in self._adapt(rows)]
        limit = MULTI_VALUES.get(self.owner.driver)
        if not limit:
            self.conn.execute(sa.insert(t), data)
            return
        size = max(1, min(500, limit // len(names)))
        for i in range(0, len(data), size):
            self.conn.execute(sa.insert(t).values(data[i:i + size]))

    def upsert(self, ref: TableRef, rows: list[list], keys: list[str]) -> None:
        """Update rows whose key exists, insert the rest.

        Written with plain SELECT, UPDATE and INSERT so it behaves the same on
        every engine and does not need a unique index on the key columns.
        """
        t = self._table(ref)
        pos = [ref.names.index(k) for k in keys]
        latest: dict = {}
        for r in self._adapt(rows):
            if any(r[p] is None for p in pos):
                raise ConnectorError(f"A row for {ref.name} has an empty key ({', '.join(keys)}), so it cannot be matched.")
            latest[_key(r[p] for p in pos)] = r  # the last copy of a repeated key wins
        found = set()
        items = list(latest.items())
        key_cols = [t.c[k] for k in keys]
        for i in range(0, len(items), 200):
            chunk = [r for _, r in items[i:i + 200]]
            if len(keys) == 1:
                clause = key_cols[0].in_([r[pos[0]] for r in chunk])
            else:
                clause = sa.or_(*[sa.and_(*[c == r[p] for c, p in zip(key_cols, pos)]) for r in chunk])
            for row in self.conn.execute(sa.select(*key_cols).where(clause)):
                found.add(_key(row))
        fresh = [r for k, r in items if k not in found]
        known = [r for k, r in items if k in found]
        others = [n for n in ref.names if n not in keys]
        if known and others:
            stmt = sa.update(t).where(*[t.c[k] == sa.bindparam(f"k_{i}") for i, k in enumerate(keys)])
            stmt = stmt.values({t.c[n]: sa.bindparam(f"v_{ref.names.index(n)}") for n in others})
            self.conn.execute(stmt, [
                {**{f"k_{i}": r[p] for i, p in enumerate(pos)}, **{f"v_{ref.names.index(n)}": r[ref.names.index(n)] for n in others}}
                for r in known])
        if fresh:
            self.insert(ref, fresh)

    def delete(self, ref: TableRef, rows: list[list], keys: list[str]) -> None:
        t = self._table(ref)
        cols = [t.c[k] for k in keys]
        rows = self._adapt(rows)
        for i in range(0, len(rows), 200):
            chunk = rows[i:i + 200]
            self.conn.execute(sa.delete(t).where(cols[0].in_([r[0] for r in chunk]) if len(cols) == 1 else sa.or_(*[sa.and_(*[c == v for c, v in zip(cols, r)]) for r in chunk])))

    def finish(self, ref: TableRef) -> None:
        # Loading explicit ids does not move a PostgreSQL sequence, so the next
        # insert by an application would collide. Move it past the highest id.
        if self.owner.driver != "postgresql":
            return
        q = self.owner.engine.dialect.identifier_preparer
        schema = self.owner._schema(ref.schema)
        full = f"{q.quote(schema)}.{q.quote(ref.name)}"
        for c in ref.columns:
            if c.auto and c.type["kind"] == "integer":
                seq = self.conn.execute(sa.text("select pg_get_serial_sequence(:t, :c)"), {"t": full, "c": c.name}).scalar()
                if seq:
                    self.conn.execute(sa.text(
                        f"select setval(cast(:s as regclass), greatest((select coalesce(max({q.quote(c.name)}), 0) from {full}), 1))"), {"s": seq})


def _from_sqlite(row: tuple, columns: list[str], kinds: dict[str, str]) -> tuple:
    """SQLite has no date or boolean storage, so go by the declared column type."""
    out = list(row)
    for i, name in enumerate(columns):
        if out[i] is not None and kinds[name] in ("date", "datetime", "time", "boolean"):
            try:
                out[i] = T.coerce(out[i], kinds[name])
            except T.ConversionError:
                pass  # SQLite lets any value into any column; hand it over untouched
    return tuple(out)


def _decode(row: tuple, positions: list[int]) -> tuple:
    out = list(row)
    for i in positions:
        if isinstance(out[i], (str, bytes)):
            try:
                out[i] = json.loads(out[i])
            except ValueError:
                pass
    return tuple(out)


def _key(values) -> tuple:
    out = []
    for v in values:
        if isinstance(v, bool):
            v = int(v)
        if isinstance(v, (int, float)) or type(v).__name__ == "Decimal":
            out.append(T.coerce(v, "decimal").normalize())
        elif isinstance(v, (bytes, bytearray, memoryview)):
            out.append(bytes(v))
        elif hasattr(v, "tzinfo") and hasattr(v, "date"):
            out.append(T.coerce(v, "datetimetz"))
        else:
            out.append(str(v).rstrip().lower() if type(v).__name__ == "UUID" else str(v).rstrip())
    return tuple(out)


def _sqlite_literal(value: Any, kind: str) -> Any:
    """SQLite keeps dates as text and decimals as numbers."""
    if kind == "decimal":
        return float(value)
    if kind in ("datetime", "datetimetz"):
        return value.isoformat(" ")
    if kind in ("date", "time"):
        return value.isoformat()
    if kind == "json":
        return T.to_text(value)
    return value


def _bind_type(kind: str) -> sa.types.TypeEngine:
    return {"integer": sa.BigInteger(), "number": sa.Numeric(), "boolean": sa.Boolean(), "date": sa.Date(),
            "datetime": sa.DateTime()}.get(kind, sa.String())


_FORBIDDEN = re.compile(
    r"\b(insert|update|delete|merge|drop|alter|create|truncate|grant|revoke|replace\s+into|into|call|exec|execute|"
    r"copy|attach|detach|pragma|vacuum|lock|set|do|load_extension|pg_read_file|lo_import|load_file)\b", re.I)


def check_select(sql: str) -> str:
    """Accept one SELECT statement and nothing else."""
    stmt = sql.strip().rstrip(";").strip()
    bare = re.sub(r"'(?:[^']|'')*'|\"[^\"]*\"|`[^`]*`|\[[^\]]*\]|--[^\n]*|/\*.*?\*/", " ", stmt, flags=re.S)
    if not re.match(r"\s*(select|with)\b", bare, re.I):
        raise ConnectorError("The query has to start with SELECT or WITH.")
    if ";" in bare:
        raise ConnectorError("Use a single statement, without a semicolon in the middle.")
    bad = _FORBIDDEN.search(bare)
    if bad:
        raise ConnectorError(f"Endpoints only read data, so “{bad.group(0).upper()}” is not allowed. "
                             "If it is a column name, put it in quotes.")
    return stmt
