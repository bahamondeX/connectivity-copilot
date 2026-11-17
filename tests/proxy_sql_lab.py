"""DuckDB execution of consumer SQL, not an Athena/Iceberg service emulator."""

import uuid

from copilot.proxy_queries import COLUMNS, TABLE


class SQLLab:
    def __init__(self):
        import duckdb

        self.db = duckdb.connect()
        self.db.execute("SET threads=1")
        # Explicit dialect bridge for mart-shape checks, not numerical parity.
        self.db.execute("CREATE MACRO approx_percentile(v,p) AS approx_quantile(v,p)")
        self.db.execute("CREATE SCHEMA connectivity_copilot")
        self.db.execute(f"CREATE TABLE {TABLE}(" + ",".join(k + " " + v for k, v in COLUMNS.items()) + ")")
        self.executions = {}

    def start(self, plan, token):
        if token not in self.executions:
            cursor = self.db.execute(plan.sql)
            columns = [column[0] for column in cursor.description]
            rows = []
            for values in cursor.fetchall():
                row = {}
                for key, value in zip(columns, values, strict=True):
                    row[key] = (
                        None if value is None else str(value).lower() if type(value) is bool else str(value)
                    )
                rows.append(row)
            self.executions[token] = (str(uuid.uuid4()), plan.sql, rows)
        query_id, sql, _ = self.executions[token]
        if sql != plan.sql:
            raise ValueError("query_token_conflict")
        return query_id

    def status(self, query_id):
        return "SUCCEEDED"

    def rows(self, query_id):
        return next(rows for q, _, rows in self.executions.values() if q == query_id)

    def export_parquet(self, path):
        # Path is test-controlled, never a request input.
        escaped = str(path).replace("'", "''")
        self.db.execute(f"COPY {TABLE} TO '{escaped}' (FORMAT PARQUET, COMPRESSION ZSTD)")
