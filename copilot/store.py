import json
import sqlite3
from pathlib import Path


class Store:
    def __init__(self, path="data/copilot.db"):
        self.path = path
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS measurements (id TEXT PRIMARY KEY, observed_at TEXT NOT NULL, payload TEXT NOT NULL)"
            )

    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.execute("PRAGMA journal_mode=WAL")
        return db

    def put(self, row):
        with self.connect() as db:
            cursor = db.execute(
                "INSERT OR IGNORE INTO measurements VALUES (?, ?, ?)",
                (row["id"], row["observed_at"], json.dumps(row)),
            )
            return cursor.rowcount == 1

    def rows(self, limit=500):
        with self.connect() as db:
            return [
                json.loads(r[0])
                for r in db.execute(
                    "SELECT payload FROM measurements ORDER BY observed_at DESC, id DESC LIMIT ?", (limit,)
                )
            ]

    def count(self):
        with self.connect() as db:
            return db.execute("SELECT count(*) FROM measurements").fetchone()[0]

    def export(self, path):
        import pyarrow as pa
        import pyarrow.parquet as pq

        # Stream batches: memory does not grow with the entire event history.
        schema = pa.schema(
            [
                (k, t)
                for k, t in [
                    ("id", pa.string()),
                    ("observed_at", pa.timestamp("us", tz="UTC")),
                    ("target", pa.string()),
                    ("vantage", pa.string()),
                    ("source", pa.string()),
                    ("mode", pa.string()),
                    ("status", pa.string()),
                    ("error", pa.string()),
                    ("http_status", pa.int32()),
                    ("dns_ms", pa.float64()),
                    ("tcp_ms", pa.float64()),
                    ("tls_ms", pa.float64()),
                    ("post_tls_ttfb_ms", pa.float64()),
                    ("total_ms", pa.float64()),
                    ("selected_ip", pa.string()),
                    ("end_to_end_ms", pa.float64()),
                ]
            ]
        )
        from datetime import datetime

        Path(path).parent.mkdir(parents=True, exist_ok=True)
        count = 0
        with self.connect() as db, pq.ParquetWriter(path, schema, compression="zstd") as writer:
            cursor = db.execute("SELECT payload FROM measurements ORDER BY observed_at, id")
            while batch := cursor.fetchmany(1000):
                rows = [json.loads(item[0]) for item in batch]
                for row in rows:
                    row["observed_at"] = datetime.fromisoformat(row["observed_at"])
                writer.write_table(pa.Table.from_pylist(rows, schema=schema))
                count += len(rows)
        return {
            "rows": count,
            "bytes": Path(path).stat().st_size,
            "format": "parquet",
            "iceberg_committed": False,
        }
