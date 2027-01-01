# DB Fabric Engine

<img src="web/public/logo.svg" alt="Info Solution Pvt Ltd" height="56">

A self-hosted web app for a Linux VM that does two things:

1. **Migrations.** Copy data between databases, including between different engines. You choose the tables, the columns, the target names and types, and which rows. Run it once, on a schedule, or as a live sync that keeps the target within seconds of the source.
2. **API endpoints.** Define a URL such as `GET /api/customers/{id}`. When an application calls it, the app reads the chosen database and answers with the JSON payload you designed. Endpoints can also add, update and delete records.

The app has a **Documentation** section that explains how to set up, use and look after each part. Its text is in [dbfabric/docs](dbfabric/docs), and the website shows the same files.

## Databases

| Where | Supported |
| --- | --- |
| Your own servers | PostgreSQL, MySQL, MariaDB, SQL Server, Oracle, SQLite, MongoDB, Cassandra, CockroachDB, TimescaleDB, IBM Db2, ClickHouse, Elasticsearch, OpenSearch, Redis or Valkey, YugabyteDB*, TiDB* |
| Amazon Web Services | RDS (PostgreSQL, MySQL, MariaDB, SQL Server, Oracle, Db2), Aurora (PostgreSQL, MySQL), Redshift*, DynamoDB, DocumentDB, OpenSearch Service, ElastiCache, MemoryDB, Keyspaces* |
| Microsoft Azure | Azure SQL Database and Managed Instance, Database for PostgreSQL, Database for MySQL, Cosmos DB for MongoDB, Cache for Redis |
| Google Cloud | Cloud SQL (PostgreSQL, MySQL, SQL Server), AlloyDB, Memorystore, BigQuery* |
| Others | Snowflake*, MongoDB Atlas, Oracle Autonomous Database, ClickHouse Cloud, Elastic Cloud, PlanetScale*, Supabase, Neon |

The automated tests run against real PostgreSQL, MySQL, MariaDB, SQL Server, Oracle, SQLite, MongoDB, Cassandra, CockroachDB, Db2, ClickHouse, Elasticsearch, OpenSearch, Redis and DynamoDB Local servers. Managed services use the same connectors but have not been tested against each provider. Connectors marked * have not been run against the live service at all, so try them on test data first.

## Install on a Linux VM

You need Ubuntu 22.04 or later or Debian 12 or later, with 1 GB of memory and internet access for the install. The installer also handles Amazon Linux 2023 and RHEL 9 style systems, but the automated tests do not cover them. Db2 needs an x86-64 server, because IBM has no driver for ARM.

```bash
git clone https://github.com/ShailAdmin/DBFebricEngine.git
cd DBFebricEngine
sudo deploy/install.sh
```

The installer prints the address and a setup code. Open the address, enter the code, and create your account. Allow port 8080 in the VM's firewall or security group, only from addresses you trust.

- Change the port: `sudo deploy/install.sh --port 9000`
- Update: `git pull && sudo deploy/install.sh`. Your settings are kept.
- Logs: `journalctl -u dbfabric -f`
- Forgotten admin password: `sudo -u dbfabric sh -c 'cd /opt/dbfabric && DBFABRIC_DATA=/var/lib/dbfabric venv/bin/python -m dbfabric reset-password NAME'`

### Turn on HTTPS

Passwords and API keys travel in the clear over plain HTTP. Point a domain name at the VM, then:

```bash
sudo apt install nginx certbot python3-certbot-nginx
sudo cp deploy/nginx.conf /etc/nginx/conf.d/dbfabric.conf   # then change the server name in it
sudo deploy/install.sh --host 127.0.0.1                     # only nginx can reach the app now
sudo certbot --nginx -d data.example.com
```

On Amazon Linux 2023 and RHEL 9 style systems, replace the first line with these, and call `/opt/certbot/bin/certbot` in the last one:

```bash
sudo dnf install nginx && sudo systemctl enable --now nginx
sudo setsebool -P httpd_can_network_connect 1               # only if SELinux is on
sudo /opt/dbfabric/venv/bin/python -m venv /opt/certbot && sudo /opt/certbot/bin/pip install certbot certbot-nginx
```

Open ports 80 and 443 in the firewall or security group. Certificates last 90 days, so run `certbot renew` daily from cron if your system does not already.

## Users and roles

An admin adds people under **Users and sign-in**. Each new user gets a temporary password that has to be changed at the first sign-in.

| | Reader | Maintainer | Admin |
| --- | --- | --- | --- |
| See databases, tables, migrations, endpoints and their history | Yes | Yes | Yes |
| See rows of data and database sign-in details (never passwords) | No | Yes | Yes |
| Connect databases, run migrations, create endpoints and API keys | No | Yes | Yes |
| Manage users, roles, single sign-on, email notifications, backups and allowed websites, and see the audit log | No | No | Yes |

Everyone has a profile page with their name, email, phone number, job title, department and employee ID, and with the migrations, API endpoints, databases and API keys they created or ran. People open and edit their own from the bottom of the menu. Admins can open and edit anyone's from the list of users. With single sign-on, the name and email come from Entra ID or Active Directory. Work from before version 1.5 is matched to people through the audit log, so some older items may show nobody.

Role changes and turned-off accounts take effect at once. API keys belong to the app, not to a person, so they keep working when a user leaves. The app always keeps at least one admin who signs in with a password.

### Single sign-on with Microsoft Entra ID (Azure AD)

This needs HTTPS, because Microsoft only returns people to HTTPS addresses, and the server must be able to open `login.microsoftonline.com`.

1. In the Microsoft Entra admin center, open **App registrations** and create one for accounts in your directory only.
2. Add a redirect URI of type **Web**: `https://YOUR-ADDRESS/internal/sso/callback`
3. Under **Certificates & secrets**, create a client secret and copy its value.
4. Under **App roles**, create roles for users and groups with the values `Admin`, `Maintainer` and `Reader`.
5. Under **Enterprise apps**, open the app, go to **Users and groups**, and assign people or groups to a role.
6. In DB Fabric, open **Users and sign-in**, then **Microsoft Entra ID**, and enter the tenant ID, client ID, secret and address.

Instead of app roles you can use the object IDs of security groups, if you add the groups claim to the ID token under **Token configuration**. People who sign in this way get their role from Entra ID each time, and are asked to sign in again after 12 hours. To cut someone off at once, turn their account off in DB Fabric as well.

### Active Directory on your own network

People can sign in with their Windows user name and password. The server needs to reach a domain controller on port 636 (LDAPS) or 389 (StartTLS). Unencrypted connections are not offered.

1. Create an ordinary account in Active Directory for the app to look people up with.
2. Create or choose groups for Admin, Maintainer and Reader.
3. Open **Users and sign-in**, then **Active Directory**, and enter the domain controller, that account and the groups. If the server's certificate comes from your own certificate authority, paste the authority's certificate. The name you enter has to be in the server's certificate.
4. Enter someone's user name and press **Test** to see the role they would get, then save.

Groups inside groups count. The primary group of an account, usually Domain Users, does not, so use **Everyone else in your directory** for that. Roles are read at each sign-in, and people are asked to sign in again after 12 hours. To cut someone off at once, turn their account off in DB Fabric as well. Accounts with a password in this app keep working when the directory does not answer.

## Email notifications

An admin turns these on under **Notifications**, and chooses for each recipient which activities to hear about:

- a migration finishes, fails or is stopped
- an API endpoint fails because its database does not answer (at most one email an hour for each endpoint; ordinary API calls are never emailed)
- databases, migrations, endpoints, API keys, users or single sign-on settings are changed

Emails go out through your own mail server (SMTP) or Microsoft 365. Press **Send a test email** before saving. If the mail server is down, the app tries again for about two and a half hours, and **Sent emails** shows what happened to each one. A broken mail server never holds up a migration or an API call. Many cloud providers block port 25, so use 587 or 465.

### Microsoft 365

Microsoft is phasing out signing in to its mail server with a password, so use the **Microsoft 365** option. The server must be able to open `login.microsoftonline.com` and `graph.microsoft.com`.

1. In the Microsoft Entra admin center, open **App registrations** and create an app, or use the one for single sign-on.
2. Under **API permissions**, add the Microsoft Graph **application** permission `Mail.Send` and grant admin consent.
3. Under **Certificates & secrets**, create a client secret and copy its value.
4. In DB Fabric, enter the tenant ID, client ID, secret, and the mailbox to send from.

That permission lets the app send as any mailbox in your company. To limit it to one, skip step 2 and use [role based access control for applications](https://learn.microsoft.com/exchange/permissions-exo/application-rbac) in Exchange Online with the role `Application Mail.Send`.

## Audit log

**Audit log** lists who signed in, was refused, changed something or ran a migration, with the time and the address they came from. The app has no way to edit or delete a line, and keeps the newest 200,000. Someone with root access to the VM can still change the file it is stored in. You can search it and download it as CSV.

## Back up

**Settings** lists the backups of the app's own settings: accounts, connections, migrations, endpoints, API keys and history. The data in your databases is not part of them.

- A backup is made once a day and before each update that changes the settings database. The newest 7 and 5 are kept in `/var/lib/dbfabric/backups`. They are on the same disk as the app, so also download one now and then.
- **Download a backup** gives you one file, locked with a password you choose. **Restore from a file** puts it back, on this server or on a new one. On a new server, install the app and create an account first.
- Restoring signs everyone out and keeps a copy of what it replaced.
- If you use nginx with a configuration from before version 1.6, raise `client_max_body_size` as in `deploy/nginx.conf`, or uploading a large backup is refused.
- If the app does not start: `sudo systemctl stop dbfabric`, then run `backups` and `restore NAME` in the way shown for `reset-password` above, then start it again.

## How migrations behave

- A table that does not exist in the target is created with matching column types and its primary key. Indexes and foreign keys can be copied too (see below). Defaults, triggers and views are not.
- Rows already in the target can be kept, replaced, or updated by key.
- Each table is saved in one transaction, so a failed or stopped run leaves it as it was. Tables linked by foreign keys are saved together, parents first. DynamoDB, MongoDB, Cassandra, ClickHouse, Elasticsearch, OpenSearch, Redis and BigQuery have no such transactions, so rows written before a failure stay there.
- A value that does not fit its new column stops that table with a message naming the row and column. Nothing is cut short silently.
- Times with a zone are converted to UTC when the target has no zone type. SQLite and MongoDB have their own limits on decimals: SQLite stores them as floating point, MongoDB keeps 34 digits.
- Oracle treats empty text as no value, so empty strings arrive as NULL there.
- Redshift results are read into memory first by its driver. Use a row condition to copy very large Redshift tables in parts.
- DynamoDB, MongoDB and Redis have no fixed columns. The app looks at the first 200 records to list them.
- ClickHouse has no quick update, so **Update or add** removes the old copy of a row and writes the new one. For a moment the row is not there.
- Redis tables are keys with the same start: `customers:1` and `customers:2` form the table `customers`. Each row is stored as a hash, and its key column becomes the end of the key. Only hashes and strings can be read.
- Elasticsearch and OpenSearch can only filter by the first 8,000 characters of a long text, and cannot search inside JSON fields the app created.

### Schedules

- A migration can run every few minutes or hours, or on chosen days and times in a chosen time zone.
- If a scheduled run fails, only the tables that failed are tried again, as often as you choose. Rows are never added twice: if a target without transactions already received some of them, the run says so and is left for you to look at.
- If a run is still going when the next one is due, the next one is skipped. If the app was off, a missed run starts once when it is back.

### Live sync

- **Turn on live sync** on a migration's page copies new and changed rows every few seconds until you turn it off. It goes on by itself after a restart, and catches up after a connection problem. An email goes to people who asked to hear about failed migrations after three failed rounds in a row.
- Every table has to be set to **Update or add**. Give large tables a column that shows what changed, with an index on it in the source. A table without one is read whole each time and can have at most 500,000 rows.
- Deleting is off at first. When it is on, the app compares the keys of all rows every few minutes and deletes target rows that are not in the source, also rows that something else put there. If the source table is empty, or more than half of the target (and over 100 rows) would go, it deletes nothing and says so on the page.
- It works by asking the source for changes, not by reading the database's own change log. It needs no special rights, but a row that changes twice between two rounds is copied once, and a change that does not touch the last-updated column is not seen.
- While it is on, the migration cannot be run, scheduled or changed. Up to 20 can be on at the same time.

### Copying only what changed

- Pick a column that only goes up: an ID for tables that only grow, or a last-updated date and time for tables whose rows change. The app remembers the highest value it has copied.
- With **Update or add**, each run goes back five minutes, so rows saved late by a slow transaction are not missed. That is why a run with no changes can still write a few rows. With **Keep them and add** there is no such safety, so use an ID there.
- Rows deleted in the source stay in the target. Rows whose column is empty are copied only by the first run. Rows dated more than a day ahead wait until their time comes.
- Changing the table's source, target, column or conditions starts from the beginning. **Copy everything again** does the same.

### Checking after a run

- **Compare row counts** counts both sides. **Compare every value** also looks up every copied row in the target by its key and compares all columns, which takes about as long as another copy.
- Differences the target's column type cannot store, such as fractions of a second, are not reported. Tables without a key are only counted.
- If other programs write to either database at the same time, their changes are reported too.

### Changing values on the way

- Under **Changes to values** you can mask, scramble, combine, replace or empty the values of a column. **Preview rows** shows the first five rows before and after, and writes nothing.
- **Scramble** turns a value into 64 letters and digits. The same value always gives the same result on this server, so scrambled columns can still be joined. The result depends on `secret.key`, so it changes if that file is lost.
- A combined value reads the source columns as they were, before their own changes.

### Indexes and foreign keys

- Set **Indexes and foreign keys** to **Copy the missing ones** to create them after the rows are in. This works between PostgreSQL, CockroachDB, MySQL, MariaDB, SQL Server, Oracle, Db2 and SQLite. Existing ones on the same columns are left alone.
- A foreign key is copied when both tables are part of the migration. Tables that point at themselves or at each other in a circle are left out, and so are indexes on an expression or on only some rows. SQLite cannot add a foreign key to an existing table.
- The run page lists what was created and what was left out, and why. An index that cannot be created does not fail the run.

## How endpoints behave

- Callers send an API key in `X-API-Key` or as `Authorization: Bearer`. An endpoint can also be made public.
- An endpoint reads, adds, updates or deletes records. Reading works on a table or a SQL query. The other three work on a table.
- SQL queries are limited to one SELECT, but give the app a database user with read-only rights as well for any connection used only for APIs.
- Endpoints that change data always need an API key. A key for all endpoints only opens them if **Also the endpoints that add, update or delete data** is ticked, which it is not for keys made before version 1.7.
- An update or delete needs at least one condition that uses a value from the request. If more records match than the endpoint allows in one call (one, unless you raise it), it answers 409 and changes nothing.
- In an update, a value that is not sent stays as it is, and `null` empties it. Names the endpoint does not know are refused. When adding, callers can send a JSON list if you allow more than one record in a call.
- On DynamoDB, Cassandra, Redis, ClickHouse, MongoDB, Elasticsearch and OpenSearch a change of several records is not all or nothing, and the check for an existing key can be beaten by another program that writes at the same moment.
- An API key can have a last day and a limit of requests per minute. A key over its limit gets status 429 and a `Retry-After` header. Counting starts again when the app restarts.
- `/docs` describes every endpoint for developers, who can open it without an account. It shows public endpoints, and with an API key also the ones that key can call. The same description is at `/docs/openapi.json` in the OpenAPI 3.1 format.
- Web pages on another address can only call the APIs if an admin adds that address under **Settings**. Server programs and phone apps are not affected.
- Lists are paged with `?limit=` and `?offset=`. Queries stop after 30 seconds.
- Filters on DynamoDB, Cassandra and Redis are fast when they match the key. Other filters read the whole table.

Example payload template:

```json
{ "status": "success", "count": "{{count}}", "data": "{{data}}" }
```

## Sell it as a service

The hosted service serves many customer organisations from one server. It runs next to the app for your own company, with its own users, data and port, and leaves that app as it is.

Each organisation has its own folder with its own settings database and encryption key, and its own address, such as `https://app.example.com/o/meera-textiles`. Its APIs are at `/o/meera-textiles/api/...`.

**Try it first.** Without a domain or a mail account:

```bash
sudo deploy/install.sh --saas --test
```

This opens port 8090 to everybody your firewall lets in, and anybody can sign up without confirming their email address. Use test data only. Under **Service settings** you can close sign-up or turn email confirmation on.

**Set it up for customers.** Point a name such as `app.example.com` at the server, install nginx and certbot as described under [Turn on HTTPS](#turn-on-https), then:

```bash
sudo deploy/install.sh --saas --host 127.0.0.1               # prints the setup code
sudo cp deploy/nginx-saas.conf /etc/nginx/conf.d/dbfabric-saas.conf   # then change the server name in it
sudo certbot --nginx -d app.example.com
```

1. Open `https://app.example.com/operator` and create your operator account with the setup code.
2. Under **Service settings**, enter the service's address, your contact details and a mail account. Sign-up and forgotten passwords need email, so send a test first.
3. Check the prices and limits under **Plans**. The ones it starts with are proposals.
4. Enter your website's address under **Service settings** if its contact form should reach your **Requests** page.

**Plans and payment.** An operator adds customers, or they sign up at `/signup`. You choose whether anybody can sign up, whether you approve each one, or whether sign-up is closed. The app takes no payments itself: record each payment on the customer's page, and it extends the plan. Customers get an email before their plan ends. After the last day there are 7 more days, then migrations and APIs stop. Nothing is deleted.

**Limits.** Users, databases, migrations, endpoints, live syncs, migrations at the same time, API calls, copied rows and data sent out per month, and single sign-on. Data sent out is an estimate of what is written to target databases, plus the requests and answers of APIs and of the pages that show data. It limits what AWS and others charge for outgoing traffic, so a copy that fails still counts. Trying an endpoint counts as an API call. At a limit, more is refused with a message.

**What customers can't reach.** Connections to private, loopback and cloud metadata addresses are refused by the app, and again by a firewall rule for the service's own system user when `nftables` is installed. Files on the server can't be used as databases. To allow an internal network, such as a mail server on this machine, set `DBFABRIC_ALLOW_NETWORKS` in `/etc/dbfabric-saas.env` and restart. Every customer can then reach it too.

**What operators see.** Who the customers are, their plan and how much they use. Not their data, connections or users.

**Look after it.** Everything is in `/var/lib/dbfabric-saas`. Copy that folder to another machine every day: the daily backups inside it are lost with the disk. `sudo deploy/install.sh` updates both the app and the service. To set a new password for an operator, or for somebody in an organisation:

```bash
cd /opt/dbfabric && sudo -u dbfabric-saas env $(sudo grep -v '^#' /etc/dbfabric-saas.env | xargs) venv/bin/python -m dbfabric reset-password NAME
# add --org meera-textiles for somebody in that organisation
```

The service runs on one server. Before you take on paying customers, have the terms, privacy policy and prices checked, and ask somebody independent for a security test.

**Together with Compliance and Security.** When the scanner below is on the same server, the sign-up page lets people choose DB Fabric, Compliance and Security, or both. Each can be chosen only while its own **Service settings** take sign-ups. The installers link the two (`deploy/link.sh`), so run both after an update.

## Compliance and Security

A second, separate application in this repository. It scans clouds, servers and web applications for security problems, and shows for each one why it matters, how to fix it, and a command to do so. It has its own users, database, port (8100) and service (`scanfabric`), and does not need DB Fabric.

```bash
sudo deploy/install-scanfabric.sh            # also updates it, after git pull
```

The installer prints the address and a setup code. The first account belongs to your own company and is the operator, who adds customers, sets plans and prices, and opens sign-up. Customers are kept apart, and the operator sees how much they use but not what was found.

| Platform | Checks | How it gets in |
| --- | --- | --- |
| Amazon Web Services | 132 | A read-only role from a CloudFormation template, for one account, and for an organisation a second one that puts the role into every member account, also those that join later. Also an access key or, for your own company, the server's role |
| Microsoft Azure | 34 | An app registration with the Reader role, for one subscription, a management group or the whole directory |
| Google Cloud | 34 | A service account with the Viewer, Security Reviewer and Security Center Findings Viewer roles, for one project or a whole organisation. With Organization Viewer, the settings of the organisation itself are checked too |
| Linux servers, on your premises or anywhere | 20 | A script that you run on the server. It reports every night and never sends passwords, keys, files or logs |
| Web applications | 21 | From outside, after a DNS record or a file proves that the site is yours |

- **What was tested.** The AWS checks run against a simulation (moto), which does not cover every service, and Azure and Google Cloud against made-up answers in their published formats. The operator has also scanned real AWS, Azure and Google Cloud accounts and reported on 1 January 2027 that the scans worked, so none is marked as preview by default. An installation that saved its Service settings earlier keeps its own marks until they are taken off there. The list of applications, the cloud alerts and the diagrams have not been confirmed on a real account. The script for servers ran on Ubuntu 24.04 only. The web checks run against a deliberately weak test site.
- **Whole organisations.** Each platform page has the commands to set this up. On AWS all of it happens in the AWS console, and CloudShell is only an alternative. Test lists every account, subscription or project with a tick to scan it, and says for each one that cannot be reached why. Each one counts towards the plan. The commands were checked against the providers' documentation, but not run in a real organisation yet.
- **Network.** On an AWS server, calls to AWS stay on AWS's own network, also when they go to public service addresses ([VPC FAQ](https://aws.amazon.com/vpc/faqs/), which excepts China and the European Sovereign Cloud). VPC endpoints would only let the server do without an internet gateway, and are billed by the hour for each service and region. Calls to Azure and Google Cloud are encrypted but leave AWS over the internet. To keep them inside, run this service on a server in that cloud.
- **Only reads.** Every call to a cloud goes through a list of allowed reads, and AWS roles are used with a session policy that allows less than the role itself.
- **Scores.** Every cloud account has a page with a best practice score, which covers all checks and weighs serious ones more, and the steps to fix what is open. For AWS accounts it also has a CIS score: the share of controls that are met, of those that could be decided.
- **CIS Benchmark.** Checks refer to control numbers of the CIS AWS Foundations Benchmark 7.1.0, with texts of our own. CIS allows commercial use only to members, so customers do not see the numbers until the operator turns them on. The results are no certification.
- **HTTPS.** Needed before customers use it. Follow "Turn on HTTPS" above with `deploy/nginx-scanfabric.conf` and `sudo deploy/install-scanfabric.sh --host 127.0.0.1`. Then enter the address under Service settings.
- **Cost savings.** Every scan of a cloud account also looks for what costs money without being used: loose disks and addresses, idle servers, databases, load balancers and NAT gateways, gp2 disks, old snapshots, and logs without an end date. It adds the recommendations of AWS's Cost Optimization Hub (turn it on in the management account) and of Azure Advisor. Savings never change the security score. The Cost Explorer API, which is billed for each request, is not used. Idle checks ask CloudWatch once for each running server, NAT gateway and database. AWS's free tier covers a million CloudWatch requests a month, and more cost about $0.01 for 1,000.
- **Running applications.** Each scan of a cloud account also lists the applications that can be reached over the web (`scanfabric/apps.py`): load balancers, CloudFront, API Gateway, Lambda function addresses, App Runner and servers with open web ports in AWS, web, function and container apps in Azure, and Cloud Run and App Engine in Google Cloud. Listing sends nothing to them. When somebody presses Check, the application gets the same checks from outside as any other web application, and is then checked again on the schedule of its cloud account. The cloud account proves whose it is, and is asked again before every check. Each one counts as a web application in the customer's plan.
- **Last use.** The inventory also says when each resource was last used or last ran (`scanfabric/usage.py`): from a date or a state on the resource where the cloud has one, and otherwise from its metrics, which AWS keeps for 15 months, Azure for 93 days and Google Cloud for at least 6 weeks. Where a cloud does not say, as for S3 buckets, the page says that it is not available. In AWS these lookups count towards the free API requests of CloudWatch, at most 900 for each region and scan. In Google Cloud the Monitoring API has to be enabled.
- **Last activity.** Where no cloud says when a resource was last used, the inventory shows the last thing that is known to have happened with it, and says what that was (`scanfabric/activity.py`). AWS: the last change in CloudTrail's event history, which goes back 90 days, is free and allows two requests a second, and for S3 the last day on which the stored data changed. Azure: the last change that it recorded. Google Cloud: the Admin Activity audit log of the last 400 days, which needs the Logging API. Who made a change is not kept. The page keeps this apart from the last use, because a change is not the same as use.
- **Connections and diagrams.** Each scan also collects when a resource was created, how large it is, and what it is connected with (`scanfabric/relations.py`), for AWS, Azure and Google Cloud. `/map` draws a flow diagram and a resource map for every application and resource (`scanfabric/diagram.py`), which can be saved as SVG. It opens from Applications, Inventory and the findings. All connections come from settings, such as targets, triggers, attached disks and security groups. No traffic is observed, so calls that only the application's own code knows do not show. A dashed line means only that a security group lets one reach the other. Where a cloud does not report a date or a size, the page says that it is not available. Some Lambda settings name other resources: the names that match are kept as a connection, and the values are not stored.
- **Inventory and mandatory tags.** Each scan lists the resources in every AWS, Azure and Google Cloud account with their tags (`scanfabric/inventory.py`). The common kinds of AWS resources are listed with and without tags, and all others when they have a tag. In Google Cloud it covers Compute Engine, Cloud Storage, BigQuery, Cloud SQL, GKE and Pub/Sub. An admin chooses the mandatory tags, and the page shows how many resources miss each one. The missing tags can be filled in in an Excel file and uploaded (`scanfabric/tagging.py`). The admin sees what would change and confirms it. A tag that is there already is never changed. It is off for each account until an admin turns it on, and customers can only use it when fixes are allowed under Service settings. AWS uses the role `ScanFabricFix`, so older stacks need the newest template. Azure needs the role Tag Contributor, and Google Cloud a small custom role that the console shows. Labels in Google Cloud are converted to small letters.
- **Fixes from the console.** Scans only read. An admin can also run some fixes in AWS accounts, with a second role, `ScanFabricFix`, that allows only those. The same template makes it when `AllowFixes` is set to Yes (`scanfabric/fixes.py`). They are off for each account until an admin turns them on. Before each fix the admin sees what is there now, what changes, the exact call and how to turn it back. Every run is kept under Fixes and in the audit log. Only fixes that delete and interrupt nothing are offered. All others stay instructions. Customers can use this only when you allow it under Service settings. The server's own role needs `sts:AssumeRole` on `arn:aws:iam::*:role/ScanFabricFix`.
- **Security setup.** Shows which protections each cloud offers and where they are off, for every account and for the whole organisation, with the steps and commands to turn them on, and whether they cost money (`scanfabric/protection.py`). It also lists what the scans do not see, such as accounts that could not be reached. It turns nothing on by itself. Whether Security Command Center is on has to be looked at by hand.
- **Cloud alerts.** Each scan copies the open findings of GuardDuty, Inspector, Macie, IAM Access Analyzer, Security Hub, Defender for Cloud and Security Command Center (`scanfabric/alerts.py`): the 500 most serious ones for each service and region, and 10,000 for each account. They never change the score. Macie needs the newest template in AWS. Google Cloud needs the role Security Center Findings Viewer and the APIs `securitycenter` and `serviceusage`.
- **Standards.** Scores for ISO/IEC 27001:2022 Annex A, PCI DSS 4.0.1, NIST CSF 2.0, SOC 2 and the HIPAA Security Rule (`scanfabric/standards.py`). Which check belongs to which part is our own reading. The score is the average of the parts that a scan can look at. It is not a certification, and the pages say so.
- **Documentation.** The section Documentation in the console shows the files in `scanfabric/docs/`, and the website can publish the same ones. Line 1 is the title. Topics with `<!-- operator -->` on line 2 are only for the company that runs the service. Customers see the others, so those must not use the CIS name. `tests/test_scan_docs.py` checks the format.
- **After an update.** When a new version needs more read permissions, the pages say which one is missing. Update your stack with the new template from the page for connecting AWS. An organisation needs one stack, in the management account, from `scan-organisation.yaml`. It makes the role there and, through a StackSet, in every member account.
- **Roles in other AWS accounts.** Run the service on a server with an IAM role that may call `sts:AssumeRole`. Until the server has one, the page for connecting AWS shows how to create it, and gives out no template, because AWS needs to know whom to trust (`TrustedPrincipal`).
- **Back up** `/var/lib/scanfabric`. It holds the database and the key that saved credentials are encrypted with, so keep the copy safe.
- **Forgotten password of the last admin:** `sudo -u scanfabric sh -c 'cd /opt/scanfabric && SCANFABRIC_DATA=/var/lib/scanfabric venv/bin/python -m scanfabric reset-password EMAIL'`
- **Develop.** The console is in `scan-web/` and is built into `scanfabric/static` with `npm run build`. Tests: `cd tests && python -m pytest test_scan_*.py`.

## Develop

```bash
python3 -m venv venv && . venv/bin/activate && pip install -r requirements-dev.txt
python -m dbfabric serve            # http://127.0.0.1:8080, data in ./data
cd web && npm ci && npm run dev     # live-reloading console
npm run build                       # writes dbfabric/static, which is committed

pytest tests                        # skips the tests that need databases
tests/databases.sh up && DBFABRIC_LIVE=1 pytest tests -n 6
```

To add a service that speaks an existing protocol, add an entry to `dbfabric/connectors/catalog.py`. For a new protocol, add a class that implements `Connector` from `dbfabric/connectors/base.py`.
