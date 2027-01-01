# Add servers
Check Linux servers in your own rooms or in any cloud.

## Set it up
1. Open **Platforms** and press **Add servers**.
2. Copy the command and run it on each server as an administrator.
3. The server appears under **Platforms** a moment later. From then on it reports every night by itself.

The command contains a token of your organisation. Share it only with people who run your servers.

## What the script does
- It looks for missing security updates, open ports, unsafe SSH and system settings, risky accounts and wrong file rights.
- It sends names, versions and settings. It never sends passwords, keys, files or logs.
- It changes no settings. It adds a nightly job, and refreshes the list of available updates.

| Option | What it does |
| --- | --- |
| `--print` | Shows what it would send, and sends nothing |
| `--once` | Reports now, without the nightly job |
| `--remove` | Removes the nightly job |

Ubuntu, Debian, Red Hat, Amazon Linux, SUSE and their relatives work. Windows does not yet.

## Look after it
- A server that has not reported for three days says **Silent since**. Check that it runs and can reach this service.
- To take a server away, run the script with `--remove` on it, then press **Remove** on its page here. Otherwise it comes back the next night.
