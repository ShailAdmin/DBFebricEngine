"""Command line: python -m scanfabric serve | setup-code | reset-password EMAIL"""

from __future__ import annotations

import argparse
import getpass
import logging
import os
import sys

from . import __version__


def main() -> None:
    parser = argparse.ArgumentParser(prog="scanfabric", description="Compliance and Security")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)
    s = sub.add_parser("serve", help="run the web server")
    s.add_argument("--host", default=os.environ.get("SCANFABRIC_HOST", "127.0.0.1"))
    s.add_argument("--port", type=int, default=int(os.environ.get("SCANFABRIC_PORT", "8100")))
    sub.add_parser("setup-code", help="print the code needed to create the first account")
    r = sub.add_parser("reset-password", help="set a new password for an account")
    r.add_argument("email")
    args = parser.parse_args()

    from . import security
    from .store import Store
    if args.command == "serve":
        import uvicorn

        from .app import create_app
        logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
        for noisy in ("botocore", "boto3", "urllib3"):
            logging.getLogger(noisy).setLevel(logging.ERROR)
        # Only a reverse proxy on this machine may say who the caller is.
        uvicorn.run(create_app(), host=args.host, port=args.port, proxy_headers=True, forwarded_allow_ips="127.0.0.1", access_log=False, server_header=False)
        return
    store = Store()
    if args.command == "setup-code":
        print(security.setup_code(store) or "An account already exists, so no setup code is needed.")
        return
    user = store.one("SELECT id, org_id FROM users WHERE email=?", args.email)
    if not user:
        sys.exit(f"There is no account for {args.email}.")
    password = getpass.getpass("New password (at least 10 characters): ")
    if len(password) < 10:
        sys.exit("The password needs at least 10 characters.")
    store.run("UPDATE users SET password=?, must_change=0 WHERE id=?", security.hash_password(password), user["id"])
    store.run("DELETE FROM sessions WHERE user_id=?", user["id"])
    store.record(user["org_id"], "Server command line", "Password reset", args.email)
    print("Password changed. Existing sessions were signed out.")


if __name__ == "__main__":
    main()
