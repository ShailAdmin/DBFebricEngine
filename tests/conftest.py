import os
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

P = "Str0ngPassw0rd"
LIVE = {
    "postgresql": dict(host="127.0.0.1", port=15432, database="postgres", username="postgres", password=P),
    "cockroachdb": dict(host="127.0.0.1", port=26257, database="defaultdb", username="root"),
    "mysql": dict(host="127.0.0.1", port=13306, database="demo", username="root", password=P),
    "mariadb": dict(host="127.0.0.1", port=13307, database="demo", username="root", password=P),
    "mssql": dict(host="127.0.0.1", port=11433, database="demo", username="sa", password=P),
    "oracle": dict(host="127.0.0.1", port=11521, database="FREEPDB1", username="demo", password=P),
    "mongodb": dict(host="127.0.0.1", port=17017, database="demo", username="root", password=P),
    "cassandra": dict(host="127.0.0.1", port=19042, datacenter="datacenter1"),
    "clickhouse": dict(host="127.0.0.1", port=18123, database="demo", username="demo", password=P),
    "elasticsearch": dict(host="127.0.0.1", port=19200, username="elastic", password=P),
    "opensearch": dict(host="127.0.0.1", port=19201),
    "redis": dict(host="127.0.0.1", port=16379, password=P),
    "db2": dict(host="127.0.0.1", port=15000, database="demo", username="db2inst1", password=P),
    "dynamodb": dict(region="us-east-1", access_key="x", secret_key="y", endpoint_url="http://127.0.0.1:18000"),
}


class Lab:
    """A store, pool and runner in a scratch folder, with helpers to save and run things."""

    def __init__(self, folder: Path):
        from dbfabric.migrate import Runner
        from dbfabric.pool import Pool
        from dbfabric.store import Store
        self.folder = folder
        self.store = Store(folder)
        self.pool = Pool(self.store)
        self.runner = Runner(self.store, self.pool)
        self.ids: dict[str, int] = {}
        self.n = 0

    def add(self, name: str, engine: str, config: dict) -> int:
        import json
        from dbfabric.connectors import secret_names
        hidden = secret_names(engine)
        now = time.time()
        self.ids[name] = self.store.run(
            "INSERT INTO connections(name, engine, config, secrets, created, updated) VALUES (?,?,?,?,?,?)", name, engine,
            json.dumps({k: v for k, v in config.items() if k not in hidden}),
            self.store.seal({k: v for k, v in config.items() if k in hidden}), now, now)
        return self.ids[name]

    def migrate(self, source: str, target: str, tables: list[dict], timeout: float = 120, **spec) -> dict:
        import json
        self.n += 1
        now = time.time()
        mid = self.store.run("INSERT INTO migrations(name, source_id, target_id, spec, created, updated) VALUES (?,?,?,?,?,?)",
                             f"m{self.n}", self.ids[source], self.ids[target], json.dumps({"tables": tables, **spec}), now, now)
        rid = self.runner.start(mid)
        return self.wait(rid, timeout)

    def wait(self, rid: int, timeout: float = 120) -> dict:
        import json
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            row = self.store.one("SELECT * FROM runs WHERE id=?", rid)
            if row["status"] not in ("queued", "running"):
                row["tables"] = json.loads(row["tables"])
                return row
            time.sleep(0.05)
        raise AssertionError("the run did not finish in time")


@pytest.fixture
def lab(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setenv("DBFABRIC_DATA", str(data))
    lab = Lab(data)
    yield lab
    lab.runner.jobs.shutdown(wait=True)
    lab.pool.close()


@pytest.fixture
def live():
    if not os.environ.get("DBFABRIC_LIVE"):
        pytest.skip("set DBFABRIC_LIVE=1 after tests/databases.sh up")
    return LIVE
