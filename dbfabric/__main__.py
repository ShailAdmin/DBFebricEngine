"""Command line: python -m dbfabric serve | reset-password NAME | setup-code | backups | restore NAME"""

from __future__ import annotations

import argparse
import getpass
import logging
import os
import sys
from pathlib import Path

from . import __version__


def main() -> None:
    parser = argparse.ArgumentParser(prog="dbfabric", description="DB Fabric Engine")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)
    s = sub.add_parser("serve", help="run the web server")
    s.add_argument("--host", default=os.environ.get("DBFABRIC_HOST", "127.0.0.1"))
    s.add_argument("--port", type=int, default=int(os.environ.get("DBFABRIC_PORT", "8080")))
    r = sub.add_parser("reset-password", help="set a new password for an account")
    r.add_argument("username")
    sub.add_parser("setup-code", help="print the code needed to create the first account")
    sub.add_parser("backups", help="list the copies of the settings on this server")
    b = sub.add_parser("restore", help="put a copy of the settings back. Stop the service first")
    b.add_argument("name")
    for p in (r, sub.choices["backups"], b):
        p.add_argument("--org", help="in the hosted service: the address name of an organisation. Without it, the operator's own accounts")
    args = parser.parse_args()

    from . import backup, security, store as stored
    cloud = os.environ.get("DBFABRIC_MODE") == "cloud"

    def folder() -> Path:
        """Where the accounts are: the app's own folder, or in the hosted service the operator's or one organisation's."""
        root = stored.data_dir()
        if not cloud:
            return root
        if not getattr(args, "org", None):
            (root / "platform").mkdir(mode=0o700, parents=True, exist_ok=True)
            return root / "platform"
        db = stored.Store(root / "platform")
        row = db.one("SELECT 1 FROM sqlite_master WHERE name='orgs'") and db.one("SELECT folder FROM orgs WHERE slug=?", args.org)
        if not row:
            sys.exit(f"There is no organisation called {args.org}.")
        return root / "orgs" / row["folder"]

    def Store() -> stored.Store:
        return stored.Store(folder())
    if args.command == "serve":
        import uvicorn

        from .app import create_app
        logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
        logging.getLogger("cassandra").setLevel(logging.ERROR)
        if cloud:
            from .cloud import create_cloud
        # Only a reverse proxy on this machine may say who the caller is.
        uvicorn.run(create_cloud() if cloud else create_app(), host=args.host, port=args.port, proxy_headers=True, forwarded_allow_ips="127.0.0.1", access_log=False)
    elif args.command == "setup-code":
        print(security.setup_code(Store()) or "An account already exists, so no setup code is needed.")
    elif args.command == "backups":
        for b in backup.listed(folder()):
            print(b["name"])
    elif args.command == "restore":
        try:
            store = Store()
            store.restore(backup.read(store.folder, args.name))
        except backup.BackupError as exc:
            sys.exit(str(exc))
        store.record("Server command line", "Settings restored from a backup", args.name)
        print("The settings were restored. Start the service again.")
    else:
        store = Store()
        if not store.one("SELECT id FROM users WHERE username=? AND source='local'", args.username):
            sys.exit(f"There is no account with a password called {args.username}.")
        password = getpass.getpass("New password (at least 10 characters): ")
        if len(password) < 10:
            sys.exit("The password needs at least 10 characters.")
        store.run("UPDATE users SET password=? WHERE username=?", security.hash_password(password), args.username)
        store.run("DELETE FROM sessions WHERE user_id=(SELECT id FROM users WHERE username=?)", args.username)
        store.record("Server command line", "Password reset", args.username)
        print("Password changed. Existing sessions were signed out.")


if __name__ == "__main__":
    main()
