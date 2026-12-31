"""The databases the app offers, and the form each one needs.

Managed services speak the protocol of the engine underneath, so each entry
names a driver plus sensible defaults. To add another compatible service, add
an entry here. To add a new protocol, add a driver in this package.
"""

from __future__ import annotations

TLS = {"name": "tls", "label": "Encryption", "type": "select", "default": "auto", "options": [
    {"value": "auto", "label": "Use it if the server offers it"},
    {"value": "require", "label": "Always encrypt"},
    {"value": "verify", "label": "Always encrypt and check the certificate"},
]}
CA = {"name": "ca_cert", "label": "CA certificate (PEM)", "type": "textarea", "advanced": True,
      "help": "Only needed when the server uses a private certificate authority. Amazon RDS publishes one bundle for all regions."}


def _server(port: int, database: str = "Database", db_required: bool = True, db_help: str = "") -> list[dict]:
    return [
        {"name": "host", "label": "Host", "type": "text", "required": True, "placeholder": "db.example.com"},
        {"name": "port", "label": "Port", "type": "number", "default": port, "required": True},
        {"name": "database", "label": database, "type": "text", "required": db_required, "help": db_help},
        {"name": "username", "label": "User name", "type": "text", "required": True},
        {"name": "password", "label": "Password", "type": "password", "secret": True},
    ]


POSTGRES = _server(5432) + [TLS, CA]
MYSQL = _server(3306, db_required=False, db_help="Leave empty to see every database this user can read.") + [TLS, CA]
MSSQL = _server(1433) + [{**TLS, "options": [
    TLS["options"][0], TLS["options"][1],
    {"value": "verify", "label": "Always encrypt and check the certificate (Azure SQL, SQL Server 2022 or later)"},
]}]
ORACLE = _server(1521, "Service name", db_help="For example FREEPDB1 or ORCLPDB1.") + [
    {"name": "tls", "label": "Encryption", "type": "select", "default": "auto", "options": [
        {"value": "auto", "label": "Plain connection"},
        {"value": "verify", "label": "Encrypt and check the certificate (TCPS)"},
    ]}]
SQLITE = [
    {"name": "path", "label": "File path on this server", "type": "text", "required": True, "placeholder": "/srv/data/shop.db"},
    {"name": "create", "label": "Create the file if it is missing", "type": "checkbox", "default": False},
]
REDSHIFT = _server(5439)
SNOWFLAKE = [
    {"name": "account", "label": "Account identifier", "type": "text", "required": True, "placeholder": "myorg-account123"},
    {"name": "username", "label": "User name", "type": "text", "required": True},
    {"name": "password", "label": "Password or access token", "type": "password", "secret": True},
    {"name": "private_key", "label": "Private key (PEM)", "type": "textarea", "secret": True, "advanced": True,
     "help": "Use this instead of a password for key-pair sign-in. The key must not have a passphrase."},
    {"name": "database", "label": "Database", "type": "text", "required": True},
    {"name": "warehouse", "label": "Warehouse", "type": "text", "required": True},
    {"name": "role", "label": "Role", "type": "text", "advanced": True},
]
BIGQUERY = [
    {"name": "project", "label": "Project ID", "type": "text", "required": True},
    {"name": "credentials", "label": "Service account key (JSON)", "type": "textarea", "secret": True,
     "help": "Leave empty to use the identity of the VM when it runs on Google Cloud."},
    {"name": "location", "label": "Location", "type": "text", "placeholder": "US", "advanced": True},
]
DYNAMODB = [
    {"name": "region", "label": "Region", "type": "text", "required": True, "placeholder": "ap-south-1"},
    {"name": "access_key", "label": "Access key ID", "type": "text",
     "help": "Leave both keys empty to use the IAM role of the EC2 instance."},
    {"name": "secret_key", "label": "Secret access key", "type": "password", "secret": True},
    {"name": "session_token", "label": "Session token", "type": "password", "secret": True, "advanced": True},
    {"name": "endpoint_url", "label": "Custom endpoint", "type": "text", "advanced": True,
     "help": "For DynamoDB Local or a VPC endpoint."},
]
MONGO = [
    {"name": "host", "label": "Host", "type": "text", "required": True, "placeholder": "cluster0.abcde.mongodb.net"},
    {"name": "port", "label": "Port", "type": "number", "default": 27017},
    {"name": "srv", "label": "Find the servers through DNS (mongodb+srv)", "type": "checkbox", "default": False},
    {"name": "database", "label": "Database", "type": "text", "required": True},
    {"name": "username", "label": "User name", "type": "text"},
    {"name": "password", "label": "Password", "type": "password", "secret": True},
    {"name": "auth_source", "label": "Sign-in database", "type": "text", "default": "admin", "advanced": True},
    TLS, CA,
]
CASSANDRA = [
    {"name": "host", "label": "Hosts", "type": "text", "required": True, "help": "Separate several hosts with commas."},
    {"name": "port", "label": "Port", "type": "number", "default": 9042, "required": True},
    {"name": "datacenter", "label": "Local data centre", "type": "text", "required": True, "default": "datacenter1"},
    {"name": "username", "label": "User name", "type": "text"},
    {"name": "password", "label": "Password", "type": "password", "secret": True},
    TLS, CA,
]
CLICKHOUSE = _server(8123, db_required=False, db_help="Leave empty for the database called default.") + [TLS, CA]
SEARCH = [
    {"name": "host", "label": "Host", "type": "text", "required": True, "placeholder": "search.example.com"},
    {"name": "port", "label": "Port", "type": "number", "default": 9200, "required": True},
    {"name": "username", "label": "User name", "type": "text"},
    {"name": "password", "label": "Password", "type": "password", "secret": True},
    {"name": "api_key", "label": "API key", "type": "password", "secret": True, "advanced": True, "help": "Use this instead of a user name and password."},
    {**TLS, "options": [{"value": "auto", "label": "Plain connection"}, *TLS["options"][1:]]}, CA,
]
REDIS = [
    {"name": "host", "label": "Host", "type": "text", "required": True, "placeholder": "cache.example.com"},
    {"name": "port", "label": "Port", "type": "number", "default": 6379, "required": True},
    {"name": "database", "label": "Database number", "type": "number", "default": 0, "advanced": True},
    {"name": "username", "label": "User name", "type": "text"},
    {"name": "password", "label": "Password", "type": "password", "secret": True},
    {"name": "cluster", "label": "This is a cluster", "type": "checkbox", "default": False},
    {**TLS, "options": [{"value": "auto", "label": "Plain connection"}, *TLS["options"][1:]]}, CA,
]
DB2 = _server(50000) + [{**TLS, "options": [{"value": "auto", "label": "Plain connection"}, TLS["options"][2]]}, CA]


def _e(id, label, driver, provider, fields, **extra):
    return {"id": id, "label": label, "driver": driver, "provider": provider, "fields": fields,
            "defaults": {}, "preview": False, "note": "", **extra}


REQ = {"tls": "require"}
VER = {"tls": "verify"}

ENGINES = [
    _e("postgresql", "PostgreSQL", "postgresql", "Self-hosted", POSTGRES),
    _e("mysql", "MySQL", "mysql", "Self-hosted", MYSQL),
    _e("mariadb", "MariaDB", "mariadb", "Self-hosted", MYSQL),
    _e("mssql", "SQL Server", "mssql", "Self-hosted", MSSQL),
    _e("oracle", "Oracle Database", "oracle", "Self-hosted", ORACLE),
    _e("sqlite", "SQLite file", "sqlite", "Self-hosted", SQLITE),
    _e("mongodb", "MongoDB", "mongodb", "Self-hosted", MONGO),
    _e("cassandra", "Apache Cassandra", "cassandra", "Self-hosted", CASSANDRA),
    _e("db2", "IBM Db2", "db2", "Self-hosted", DB2),
    _e("clickhouse", "ClickHouse", "clickhouse", "Self-hosted", CLICKHOUSE),
    _e("elasticsearch", "Elasticsearch", "search", "Self-hosted", SEARCH),
    _e("opensearch", "OpenSearch", "search", "Self-hosted", SEARCH),
    _e("redis", "Redis or Valkey", "redis", "Self-hosted", REDIS),
    _e("timescaledb", "TimescaleDB", "postgresql", "Self-hosted", POSTGRES),
    _e("yugabytedb", "YugabyteDB", "postgresql", "Self-hosted", POSTGRES, defaults={"port": 5433}, preview=True),
    _e("tidb", "TiDB", "mysql", "Self-hosted", MYSQL, defaults={"port": 4000}, preview=True),
    _e("cockroachdb", "CockroachDB", "cockroachdb", "Self-hosted", _server(26257) + [TLS, CA]),

    _e("rds-postgresql", "RDS for PostgreSQL", "postgresql", "Amazon Web Services", POSTGRES, defaults=REQ),
    _e("rds-mysql", "RDS for MySQL", "mysql", "Amazon Web Services", MYSQL, defaults=REQ),
    _e("rds-mariadb", "RDS for MariaDB", "mariadb", "Amazon Web Services", MYSQL, defaults=REQ),
    _e("rds-mssql", "RDS for SQL Server", "mssql", "Amazon Web Services", MSSQL, defaults=REQ),
    _e("rds-oracle", "RDS for Oracle", "oracle", "Amazon Web Services", ORACLE),
    _e("aurora-postgresql", "Aurora PostgreSQL", "postgresql", "Amazon Web Services", POSTGRES, defaults=REQ),
    _e("aurora-mysql", "Aurora MySQL", "mysql", "Amazon Web Services", MYSQL, defaults=REQ),
    _e("redshift", "Redshift", "redshift", "Amazon Web Services", REDSHIFT, preview=True),
    _e("dynamodb", "DynamoDB", "dynamodb", "Amazon Web Services", DYNAMODB),
    _e("documentdb", "DocumentDB", "mongodb", "Amazon Web Services", MONGO, defaults=REQ),
    _e("rds-db2", "RDS for Db2", "db2", "Amazon Web Services", DB2),
    _e("aws-opensearch", "OpenSearch Service", "search", "Amazon Web Services", SEARCH, defaults={**VER, "port": 443},
       note="Sign in with the master user of the domain. Sign-in with an IAM role is not supported."),
    _e("elasticache", "ElastiCache", "redis", "Amazon Web Services", REDIS, defaults=VER),
    _e("memorydb", "MemoryDB", "redis", "Amazon Web Services", REDIS, defaults={**VER, "cluster": True}),
    _e("keyspaces", "Keyspaces (for Apache Cassandra)", "cassandra", "Amazon Web Services", CASSANDRA, defaults={**VER, "port": 9142}, preview=True),

    _e("azure-sql", "Azure SQL Database", "mssql", "Microsoft Azure", MSSQL, defaults=VER),
    _e("azure-sql-mi", "Azure SQL Managed Instance", "mssql", "Microsoft Azure", MSSQL, defaults=VER),
    _e("azure-redis", "Azure Cache for Redis", "redis", "Microsoft Azure", REDIS, defaults={**VER, "port": 6380}),
    _e("azure-postgresql", "Azure Database for PostgreSQL", "postgresql", "Microsoft Azure", POSTGRES, defaults=REQ),
    _e("azure-mysql", "Azure Database for MySQL", "mysql", "Microsoft Azure", MYSQL, defaults=REQ),
    _e("cosmos-mongodb", "Cosmos DB for MongoDB", "mongodb", "Microsoft Azure", MONGO, defaults={**REQ, "port": 10255}),

    _e("cloudsql-postgresql", "Cloud SQL for PostgreSQL", "postgresql", "Google Cloud", POSTGRES, defaults=REQ),
    _e("cloudsql-mysql", "Cloud SQL for MySQL", "mysql", "Google Cloud", MYSQL, defaults=REQ),
    _e("cloudsql-mssql", "Cloud SQL for SQL Server", "mssql", "Google Cloud", MSSQL, defaults=REQ),
    _e("memorystore", "Memorystore", "redis", "Google Cloud", REDIS),
    _e("alloydb", "AlloyDB", "postgresql", "Google Cloud", POSTGRES, defaults=REQ),
    _e("bigquery", "BigQuery", "bigquery", "Google Cloud", BIGQUERY, preview=True),

    _e("snowflake", "Snowflake", "snowflake", "Other cloud services", SNOWFLAKE, preview=True),
    _e("clickhouse-cloud", "ClickHouse Cloud", "clickhouse", "Other cloud services", CLICKHOUSE, defaults={**VER, "port": 8443}),
    _e("elastic-cloud", "Elastic Cloud", "search", "Other cloud services", SEARCH, defaults={**VER, "port": 443}),
    _e("planetscale", "PlanetScale", "mysql", "Other cloud services", MYSQL, defaults=VER, preview=True),
    _e("mongodb-atlas", "MongoDB Atlas", "mongodb", "Other cloud services", MONGO, defaults={**REQ, "srv": True}),
    _e("oracle-autonomous", "Oracle Autonomous Database", "oracle", "Other cloud services", ORACLE,
       defaults={**VER, "port": 1522}, note="Turn on TLS connections without a wallet in the Oracle console first."),
    _e("supabase", "Supabase", "postgresql", "Other cloud services", POSTGRES, defaults=REQ),
    _e("neon", "Neon", "postgresql", "Other cloud services", POSTGRES, defaults=VER),
]
for _engine in ENGINES:
    if _engine["preview"]:
        _engine["note"] = "This connector is new and has not been run against the live service yet. Try it on test data first."

BY_ID = {e["id"]: e for e in ENGINES}


def secret_names(engine_id: str) -> set[str]:
    return {f["name"] for f in BY_ID[engine_id]["fields"] if f.get("secret")}
