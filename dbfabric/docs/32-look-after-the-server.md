# Update and look after the server
<!-- operator -->

Keep DB Fabric up to date, backed up and running.

## Update

Run this in the DBFebricEngine folder:

```bash
git pull && sudo deploy/install.sh
```

If you run the hosted service, add `--saas`. Either command updates both programs. Accounts, settings and data are kept, and a backup is made before the settings database changes. People see the app stop for a few seconds, and a migration that is running is stopped, so choose a quiet moment.

## Back up

1. Download a backup once a month as described under [Settings](17-settings.md).
2. Copy the whole folder to another machine every day: `/var/lib/dbfabric` for the app, `/var/lib/dbfabric-saas` for the hosted service. In AWS, a daily snapshot of the disk does the same.

Keep these copies as safe as a password. They hold the key that opens the saved database passwords.

## See what is going on

```bash
sudo systemctl status dbfabric            # is it running?
sudo journalctl -u dbfabric -n 50 --no-pager   # the newest messages
```

Use `dbfabric-saas` instead for the hosted service. The address `/health` answers `{"status":"ok"}` when the program works. Let a monitoring service open it every minute.

The line `Invalid HTTP request received` is harmless. Somebody tried `https://` on a port that only accepts `http://`.

## Set a new password for somebody

In the app:

```bash
cd /opt/dbfabric && sudo -u dbfabric env DBFABRIC_DATA=/var/lib/dbfabric venv/bin/python -m dbfabric reset-password NAME
```

In the hosted service, for an operator. Add `--org their-address` for somebody in a customer's organisation:

```bash
cd /opt/dbfabric && sudo -u dbfabric-saas env $(sudo grep -v '^#' /etc/dbfabric-saas.env | xargs) venv/bin/python -m dbfabric reset-password NAME
```

## Restore when the app doesn't start

```bash
sudo systemctl stop dbfabric
cd /opt/dbfabric
sudo -u dbfabric env DBFABRIC_DATA=/var/lib/dbfabric venv/bin/python -m dbfabric backups
sudo -u dbfabric env DBFABRIC_DATA=/var/lib/dbfabric venv/bin/python -m dbfabric restore NAME
sudo systemctl start dbfabric
```

## Regular tasks

| How often | What to do |
| --- | --- |
| Every day | Check that the copy of the data folder was made |
| Every month | Install updates of DB Fabric and of Linux. Look at the free disk space with `df -h` |
| Every three months | Restore a backup on a test server, to know that it works |
