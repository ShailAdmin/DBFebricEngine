# Back up and recover the service
<!-- operator -->
Keep the data safe, and get back in when something goes wrong.

## Back up
Everything is in `/var/lib/scanfabric`: the database, and the key that saved credentials are encrypted with. Copy the folder to another machine every day, and keep the copy as safe as a password.

```
sudo systemctl stop scanfabric
sudo tar czf scanfabric-backup.tar.gz -C /var/lib scanfabric
sudo systemctl start scanfabric
```

## Restore
1. Install the service on the new server.
2. Stop it, unpack the copy, and start it again:

```
sudo systemctl stop scanfabric
sudo tar xzf scanfabric-backup.tar.gz -C /var/lib
sudo chown -R scanfabric:scanfabric /var/lib/scanfabric
sudo systemctl start scanfabric
```

## Forgotten password of the last admin
```
sudo -u scanfabric sh -c 'cd /opt/scanfabric && SCANFABRIC_DATA=/var/lib/scanfabric venv/bin/python -m scanfabric reset-password EMAIL'
```

## When it does not start
1. Read the log with `journalctl -u scanfabric -n 50`.
2. Check the free space with `df -h /var/lib`.
3. Check that no other program uses the port.

A scan that stops on a small server often ran out of memory. Lower `SCANFABRIC_THREADS` in `/etc/scanfabric.env` and restart the service.
