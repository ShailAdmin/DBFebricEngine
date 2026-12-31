"""Command line: python -m dbfabric serve | reset-password NAME | setup-code"""

from __future__ import annotations

import argparse
import getpass
import logging
import os
import sys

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
    args = parser.parse_args()

    from . import security
    from .store import Store
    if args.command == "serve":
        import uvicorn

        from .app import create_app
        logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
        logging.getLogger("cassandra").setLevel(logging.ERROR)
        # Only a reverse proxy on this machine may say who the caller is.
        uvicorn.run(create_app(), host=args.host, port=args.port, proxy_headers=True, forwarded_allow_ips="127.0.0.1", access_log=False)
    elif args.command == "setup-code":
        print(security.setup_code(Store()) or "An account already exists, so no setup code is needed.")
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
