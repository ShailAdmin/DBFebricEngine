# Install and update the service
<!-- operator -->
Run the service on a Linux server of your own.

## What you need
- A Linux server with systemd, such as Ubuntu, Debian, Amazon Linux 2023 or Red Hat. 2 GB of memory is better than 1 GB for large accounts.
- Port 8100, or another one that is free.

## Install
In the folder of the project:

```
git pull
sudo deploy/install-scanfabric.sh
```

It prints the address and a setup code. Open the address and create the first account with the code. This account belongs to your own company and is the operator.

Open the port in the firewall only for addresses that you trust, until [HTTPS](51-https-and-email.md) is in front of it.

| Option | What it does |
| --- | --- |
| `--port 8200` | Uses another port |
| `--host 127.0.0.1` | Only this server can reach it, for use behind nginx |

## Update
Run the same two commands again. Settings and data stay. The version stands at the bottom of the menu. Open pages say that there is a new version.

## Scan AWS from this server
To use roles in AWS accounts, the server needs a role of its own. The page for connecting AWS shows how to create it until it is there.

## Where things are
| What | Where |
| --- | --- |
| Program | `/opt/scanfabric` |
| Data | `/var/lib/scanfabric` |
| Settings | `/etc/scanfabric.env` |
| Log | `journalctl -u scanfabric -n 100` |

After a change in the settings file, run `sudo systemctl restart scanfabric`.
