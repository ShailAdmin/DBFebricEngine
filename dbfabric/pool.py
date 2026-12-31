"""Open connectors shared by API calls, one per saved connection."""

from __future__ import annotations

import threading

from .connectors import Connector, ConnectorError, open_connector
from .store import Store


class Pool:
    def __init__(self, store: Store):
        self.store = store
        self.lock = threading.Lock()
        self.open: dict[int, tuple[float, Connector]] = {}

    def get(self, connection_id: int) -> Connector:
        row = self.store.connection(connection_id)
        if not row:
            raise ConnectorError("That database connection no longer exists.")
        with self.lock:
            hit = self.open.get(connection_id)
            if hit and hit[0] == row["updated"]:
                return hit[1]
            if hit:
                hit[1].close()
            conn = open_connector(row["engine"], row["config"], "api")
            self.open[connection_id] = (row["updated"], conn)
            return conn

    def job(self, connection_id: int) -> Connector:
        """A connector of its own for a long-running migration."""
        row = self.store.connection(connection_id)
        if not row:
            raise ConnectorError("That database connection no longer exists.")
        return open_connector(row["engine"], row["config"], "job")

    def drop(self, connection_id: int) -> None:
        with self.lock:
            hit = self.open.pop(connection_id, None)
        if hit:
            hit[1].close()

    def close(self) -> None:
        for cid in list(self.open):
            self.drop(cid)
