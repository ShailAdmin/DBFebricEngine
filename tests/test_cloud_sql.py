"""Redshift, Snowflake and BigQuery cannot run here, so check the SQL written for them."""

import pytest
import sqlalchemy as sa

from dbfabric.connectors import Column, TableRef, open_connector

CONFIG = {
    "redshift": {"host": "x.redshift.amazonaws.com", "port": 5439, "database": "d", "username": "u", "password": "p"},
    "snowflake": {"account": "a", "username": "u", "password": "p", "database": "D", "warehouse": "W"},
    "bigquery": {"project": "p", "credentials": ""},
}
KINDS = [{"kind": "integer", "bits": 64}, {"kind": "decimal", "precision": 12, "scale": 2}, {"kind": "float"}, {"kind": "boolean"}, {"kind": "string", "length": 40},
         {"kind": "text"}, {"kind": "date"}, {"kind": "time"}, {"kind": "datetime"}, {"kind": "datetimetz"}, {"kind": "json"}, {"kind": "uuid"}]


@pytest.mark.parametrize("engine", CONFIG)
def test_sql_compiles(engine, monkeypatch):
    if engine == "bigquery":
        from google.auth import credentials
        from google.cloud import bigquery
        fake = bigquery.Client(project="p", credentials=credentials.AnonymousCredentials())
        monkeypatch.setattr("sqlalchemy_bigquery.base.BigQueryDialect.create_connect_args", lambda self, url: ([fake], {}))
    conn = open_connector(engine, CONFIG[engine])
    dialect = conn.engine.dialect
    cols = [Column(f"c{i}", k, nullable=i > 0, pk=i == 0) for i, k in enumerate(KINDS)]
    made = sa.Table("t", sa.MetaData(), *[sa.Column(c.name, conn._make_type(c.type, c.pk), primary_key=c.pk, autoincrement=False) for c in cols], schema="s")
    ddl = str(sa.schema.CreateTable(made).compile(dialect=dialect))
    print(ddl)
    for c, col in zip(cols, made.columns):
        c._sa = col.type
        back = conn._neutral(col.type)["kind"]
        same = {"json": "text", "uuid": "string", "string": "text"} if engine == "bigquery" else {"json": "text", "uuid": "string"}
        if c.type["kind"] in same and not (engine == "bigquery" and c.type["kind"] == "uuid"):
            assert back in (same[c.type["kind"]], c.type["kind"], "text")
        elif c.type["kind"] != "uuid":
            assert back == c.type["kind"], (c.type, col.type)
    from dbfabric.connectors.sql import SqlWriter
    table = SqlWriter(conn, None)._table(TableRef("s", "t", cols))
    rows = [{c.name: None for c in cols}] * 2
    for stmt in (sa.insert(table).values(rows), sa.delete(table).where(sa.text("1=1")), sa.select(sa.column("c0")).select_from(sa.table("t", schema="s")).order_by(sa.column("c0")).limit(5).offset(2)):
        print(stmt.compile(dialect=dialect))
