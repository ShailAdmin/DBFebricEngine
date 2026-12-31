"""Helpers for the tests of the scanner."""

import json
import time

from scanfabric.app import new_org
from scanfabric.engine import Engine
from scanfabric.store import Store


class ScanLab:
    def __init__(self, folder):
        self.store = Store(folder)
        self.engine = Engine(self.store)
        self.org = new_org(self.store, "Acme", "own")

    def target(self, kind, config, secrets=None, org=None, token=None):
        return self.store.run("INSERT INTO targets(org_id,kind,name,config,secrets,token,proven,size,created,created_by) VALUES(?,?,?,?,?,?,1,1,?,'me')", org or self.org, kind, kind, json.dumps(config),
                              self.store.seal(secrets or {}), token, time.time())

    def scan(self, tid, wait=100):
        sid = self.engine.start(self.store.one("SELECT * FROM targets WHERE id=?", tid), "me")
        end = time.time() + wait
        while (s := self.store.one("SELECT * FROM scans WHERE id=?", sid))["status"] in ("queued", "running"):
            assert time.time() < end, "the scan did not finish"
            time.sleep(0.05)
        return s

    def found(self, tid, state="open"):
        """check -> names of what is wrong"""
        out = {}
        for f in self.store.all("SELECT check_id, name FROM findings WHERE target_id=? AND state=?", tid, state):
            out.setdefault(f["check_id"], set()).add(f["name"])
        return out

    def errors(self, tid):
        return {(r["check_id"], r["error"]) for r in self.store.all("SELECT check_id, error FROM results WHERE target_id=? AND error IS NOT NULL", tid)}
