#!/usr/bin/env bash
# Starts throwaway databases for test_engines.py. Needs Docker and about 12 GB of memory.
# Usage: tests/databases.sh up | down
set -euo pipefail
P=Str0ngPassw0rd
names="dbf-pg dbf-my dbf-maria dbf-ms dbf-ora dbf-mongo dbf-cass dbf-ddb dbf-crdb dbf-ch dbf-es dbf-os dbf-redis dbf-db2"
if [ "${1:-up}" = down ]; then docker rm -f $names; exit; fi
docker run -d --name dbf-pg -p 15432:5432 -e POSTGRES_PASSWORD=$P postgres:17
docker run -d --name dbf-my -p 13306:3306 -e MYSQL_ROOT_PASSWORD=$P -e MYSQL_DATABASE=demo mysql:8.4
docker run -d --name dbf-maria -p 13307:3306 -e MARIADB_ROOT_PASSWORD=$P -e MARIADB_DATABASE=demo mariadb:11
docker run -d --name dbf-ms -p 11433:1433 -e ACCEPT_EULA=Y -e MSSQL_SA_PASSWORD=$P -e MSSQL_MEMORY_LIMIT_MB=1500 mcr.microsoft.com/mssql/server:2022-latest
docker run -d --name dbf-ora -p 11521:1521 -e ORACLE_PASSWORD=$P -e APP_USER=demo -e APP_USER_PASSWORD=$P gvenzl/oracle-free:slim-faststart
docker run -d --name dbf-mongo -p 17017:27017 -e MONGO_INITDB_ROOT_USERNAME=root -e MONGO_INITDB_ROOT_PASSWORD=$P mongo:8
docker run -d --name dbf-cass -p 19042:9042 -e MAX_HEAP_SIZE=1G -e HEAP_NEWSIZE=200M cassandra:5
docker run -d --name dbf-ddb -p 18000:8000 amazon/dynamodb-local
docker run -d --name dbf-crdb -p 26257:26257 cockroachdb/cockroach:latest-v24.3 start-single-node --insecure
docker run -d --name dbf-ch -p 18123:8123 -e CLICKHOUSE_USER=demo -e CLICKHOUSE_PASSWORD=$P -e CLICKHOUSE_DB=demo clickhouse/clickhouse-server:25.8
docker run -d --name dbf-es -p 19200:9200 -e discovery.type=single-node -e ELASTIC_PASSWORD=$P -e xpack.security.http.ssl.enabled=false -e ES_JAVA_OPTS="-Xms512m -Xmx512m" elasticsearch:8.19.0
docker run -d --name dbf-os -p 19201:9200 -e discovery.type=single-node -e DISABLE_SECURITY_PLUGIN=true -e OPENSEARCH_JAVA_OPTS="-Xms512m -Xmx512m" opensearchproject/opensearch:2
docker run -d --name dbf-redis -p 16379:6379 redis:8 redis-server --requirepass $P
docker run -d --name dbf-db2 --privileged -p 15000:50000 -e LICENSE=accept -e DB2INST1_PASSWORD=$P -e DBNAME=demo -e ARCHIVE_LOGS=false -e AUTOCONFIG=false ibmcom/db2:11.5.8.0
echo "Waiting for Cassandra, SQL Server and Db2, the slowest to start..."
until docker exec dbf-cass cqlsh -e "create keyspace if not exists demo with replication={'class':'SimpleStrategy','replication_factor':1}" 2>/dev/null; do sleep 3; done
until docker exec dbf-ms /opt/mssql-tools18/bin/sqlcmd -C -S localhost -U sa -P $P -Q "if db_id('demo') is null create database demo" 2>/dev/null; do sleep 3; done
until docker logs dbf-db2 2>&1 | grep -q "Setup has completed"; do sleep 5; done
echo "Ready. Now run: DBFABRIC_LIVE=1 pytest tests/test_engines.py"
