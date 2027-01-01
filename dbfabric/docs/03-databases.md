# Databases

Connect the databases you want to copy from, copy into, or read through an API.

Maintainers and Admins can connect databases. Readers can see the list and the tables, but not the rows.

## Before you connect

1. **Create a user for DB Fabric in your database.** Don't use the administrator account.
2. **Give it only the rights it needs.** See the table below.
3. **Let DB Fabric through the firewall.** In the hosted service, the form shows the address to allow. Your database must be reachable over the internet, because private addresses are refused. If DB Fabric runs on your own server, allow that server's address.

| What you use the database for | Rights the user needs |
| --- | --- |
| Source of a migration | Read the tables |
| Target of a migration | Read, add, update and delete rows, and create tables |
| Target with indexes and foreign keys | The same, and change tables |
| Endpoints that read | Read the tables |
| Endpoints that add, update or delete | Only those rights, on those tables |

For example, a user that only reads, in PostgreSQL:

```sql
CREATE USER dbfabric WITH PASSWORD 'choose-a-long-one';
GRANT USAGE ON SCHEMA public TO dbfabric;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO dbfabric;
```

And in MySQL or MariaDB:

```sql
CREATE USER 'dbfabric'@'%' IDENTIFIED BY 'choose-a-long-one';
GRANT SELECT ON shop.* TO 'dbfabric'@'%';
```

## Connect a database

1. Open **Databases** and press **Connect a database**.
2. Choose the type. Type a few letters to search, such as RDS or Snowflake.
3. Give it a name that people will recognise, such as Shop production.
4. Fill in the form. See the next part for what goes where.
5. Press **Test connection**. You see the server's version, or the reason it did not work.
6. Press **Connect**.

![The form for connecting a PostgreSQL database, after a successful test](img/connect-a-database.png)

Passwords and keys are encrypted before they are stored, and the app never shows them again.

## What to enter

| Type | You need |
| --- | --- |
| PostgreSQL, MySQL, MariaDB, SQL Server, Db2, ClickHouse and their managed versions | Host, port, database, user name and password. For a managed service, the host is the endpoint in the provider's console |
| Oracle | The same, with the service name instead of a database, such as ORCLPDB1 |
| MongoDB, DocumentDB, Cosmos DB, Atlas | Host, database, user name and password. For an address that starts with `mongodb+srv`, tick **Find the servers through DNS** and enter only the host name |
| DynamoDB | Region, access key ID and secret access key. On your own EC2 server you can leave both keys empty and use the server's IAM role |
| Cassandra, Keyspaces | Hosts separated by commas, local data centre, user name and password |
| Elasticsearch, OpenSearch | Host, and a user name with password or an API key |
| Redis, Valkey, ElastiCache, MemoryDB | Host, database number and password. Tick **This is a cluster** if it is one |
| Redshift | Host, port, database, user name and password |
| Snowflake | Account identifier, user name, password or private key, database and warehouse |
| BigQuery | Project ID and the JSON of a service account key |
| SQLite | The path of the file on the server. Not in the hosted service |

**CA certificate** is under **More options**. Turn **Encryption** on for every database that is reached over the internet. Paste a CA certificate only if the server uses a private certificate authority. Amazon RDS, for example, publishes one.

Types marked **New** in the list have not been run against the live service yet: Redshift, Keyspaces, Snowflake, BigQuery, PlanetScale, YugabyteDB and TiDB. Try those on test data first. Managed versions such as RDS, Aurora, Azure SQL and Cloud SQL use the same connectors as the databases they are based on, which are tested, but have not been tested against each provider.

## Look at a database

Select its name. Choose a schema if there are several, then a table. You see the columns, their types, which ones form the key, and the first rows. From here, **Copy data from here** starts a migration and **Create an endpoint** starts an API.

## Look after it

- **Check** tries the connection again. Use it after a change to the firewall or the password.
- **Edit** changes the details. Leave a password box empty to keep the saved one. When you change a database's password, change it here at the same time, or its migrations and APIs stop working.
- **Remove** makes the app forget the connection. Nothing in the database changes. Remove the migrations and endpoints that use it first.

## Good to know

- DynamoDB, MongoDB and Redis have no fixed columns. The app reads the first 200 records to find them.
- Redis tables are keys with the same start: `customers:1` and `customers:2` form the table `customers`. Only hashes and strings can be read.
- OpenSearch Service needs the domain's master user. Sign-in with an IAM role is not supported.
- Oracle Autonomous Database needs TLS connections without a wallet, which you turn on in the Oracle console.
