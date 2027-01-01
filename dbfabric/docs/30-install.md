# Install on a server
<!-- operator -->

Put DB Fabric on a Linux server and create the first account.

There are two programs in one package. You can run one or both on the same server:

| Program | For | Port | Settings are in |
| --- | --- | --- | --- |
| The app | Your own company | 8080 | `/var/lib/dbfabric` |
| The hosted service | Many customer organisations | 8090 | `/var/lib/dbfabric-saas` |

## Before you start

- Ubuntu 22.04 or later, or Debian 12 or later, with at least 1 GB of memory. The installer also handles Amazon Linux 2023 and RHEL 9 style systems, but the automated tests don't cover them.
- Internet access during the installation.
- Db2 connections need an x86-64 server, because IBM has no driver for ARM.

## Install the app

```bash
git clone https://github.com/ShailAdmin/DBFebricEngine.git
cd DBFebricEngine
sudo deploy/install.sh
```

1. The installer prints an address and a setup code. Copy the code.
2. Allow port 8080 in the server's firewall or security group, only from addresses you trust.
3. Open the address, enter the code, and create your account. It is an Admin.

If you lost the code, print it again:

```bash
cd /opt/dbfabric && sudo -u dbfabric env DBFABRIC_DATA=/var/lib/dbfabric venv/bin/python -m dbfabric setup-code
```

To use another port, add `--port 9000` to the installer.

To install the hosted service, see [Run the hosted service](33-hosted-service.md).

## What to do next

1. [Turn on HTTPS](31-https.md). Until then, passwords and API keys travel unprotected.
2. Follow [Get started](01-get-started.md).
3. Read [Update and look after the server](32-look-after-the-server.md).
