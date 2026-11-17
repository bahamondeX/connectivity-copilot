"""Fake Athena SDK + Moto DynamoDB integration; no AWS/network calls."""

import copy
import hashlib
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from botocore.exceptions import ClientError
from tenant_workers import Analytics, TenantJobs
from test_tenant_workers import MemoryLake

from copilot.tenant_queries import cache_key, evidence_key

NOW = datetime(2026, 11, 17, 17, 0, tzinfo=timezone.utc)


class FakeAthena:
    def __init__(self, rows):
        self.records = rows
        self.started = []
        self.stopped = []
        self.queries = {}
        self.tokens = {}
        self.cutoff = 100000000
        self.enforce = True
        self.state = "ENABLED"
        self.scan = 1024
        self.query_state = "SUCCEEDED"
        self.fail_guard = False
        self.after_rows = lambda: None

    def get_work_group(self, **kwargs):
        assert kwargs == {"WorkGroup": "connectivity-copilot"}
        if self.fail_guard:
            raise ClientError(
                {"Error": {"Code": "AccessDeniedException", "Message": "denied"}}, "GetWorkGroup"
            )
        return {
            "WorkGroup": {
                "Name": "connectivity-copilot",
                "State": self.state,
                "Configuration": {
                    "EnforceWorkGroupConfiguration": self.enforce,
                    "BytesScannedCutoffPerQuery": self.cutoff,
                },
            }
        }

    def start_query_execution(self, **kwargs):
        assert kwargs["WorkGroup"] == "connectivity-copilot"
        self.started.append(kwargs)
        token = kwargs.get("ClientRequestToken")
        if token in self.tokens:
            query = self.tokens[token]
            assert self.queries[query] == kwargs["QueryString"]
        else:
            query = str(uuid.uuid4())
            self.queries[query] = kwargs["QueryString"]
            if token:
                self.tokens[token] = query
        return {"QueryExecutionId": query}

    def get_query_execution(self, **kwargs):
        assert kwargs["QueryExecutionId"] in self.queries
        return {
            "QueryExecution": {
                "Status": {"State": self.query_state},
                "Statistics": {"DataScannedInBytes": self.scan},
            }
        }

    def stop_query_execution(self, **kwargs):
        self.stopped.append(kwargs["QueryExecutionId"])

    def get_paginator(self, name):
        assert name == "get_query_results"
        return self

    def paginate(self, **kwargs):
        assert kwargs["QueryExecutionId"] in self.queries
        assert kwargs["PaginationConfig"] == {"PageSize": 1000}
        rows = self.records
        names = list(rows[0]) if rows else ["id", "observed_at"]
        values = [[{"VarCharValue": name} for name in names]]
        values += [
            [{} if r.get(name) is None else {"VarCharValue": str(r[name])} for name in names] for r in rows
        ]
        # Exercise pagination rather than one giant result page.
        yield {"ResultSet": {"Rows": [{"Data": value} for value in values[:12]]}}
        yield {"ResultSet": {"Rows": [{"Data": value} for value in values[12:]]}}
        self.after_rows()


def measurements(principal, host):
    rows = []
    for i in range(40):
        rows.append(
            {
                "id": str(uuid.uuid4()),
                "user_id": principal.user_id,
                "host_id": host["host_id"],
                "scope": "tenant",
                "target": host["url"],
                "vantage": "us-east-1",
                "mode": "live",
                "measurement_kind": "first_hop",
                "status": "ok",
                "http_status": 200,
                "total_ms": 10 + i % 3,
                "end_to_end_ms": None,
                "observed_at": (NOW - timedelta(days=3) + timedelta(hours=i)).strftime("%Y-%m-%d %H:%M:%S"),
            }
        )
    for i in range(5):
        rows.append(
            {
                **rows[i],
                "id": str(uuid.uuid4()),
                "total_ms": 50,
                "observed_at": (NOW - timedelta(minutes=5 - i)).strftime("%Y-%m-%d %H:%M:%S"),
            }
        )
    return rows


def own_host(store, principal):
    return store.create_host(principal, "https://oscarbahamonde.com/")


def test_sdk_reader_scoped_history_lineage_cost_and_retry_identity(store, tenants):
    principal, _ = tenants
    host = own_host(store, principal)
    sdk = FakeAthena(measurements(principal, host))
    jobs = TenantJobs(store, MemoryLake(), Analytics(sdk))
    result = jobs.baselines(principal, [host], now=NOW.timestamp())
    assert result["status"] == "ready"
    assert result["query_statistics"][0]["statistics"] == {"DataScannedInBytes": 1024}
    query = result["query_ids"][0]
    assert result["host_statuses"] == [{"host_id": host["host_id"], "status": "ready", "query_id": query}]
    assert result["groups"][0]["metrics"]["total_ms"]["anomaly_status"] == "elevated"
    response = result["groups"][0]["response_summary"]
    assert response["http_response_samples"] == 5  # SDK int decoding is required.
    sql = sdk.started[0]["QueryString"]
    assert "user_id='" + principal.user_id + "'" in sql
    assert "host_id='" + host["host_id"] + "'" in sql
    assert "LIMIT 10001" in sql
    repeated = jobs.baselines(principal, [host], now=NOW.timestamp() + 2)
    assert repeated["query_ids"] == [query]
    assert len(sdk.tokens) == 1
    assert sdk.started[0]["ClientRequestToken"] == sdk.started[1]["ClientRequestToken"]
    day = NOW.strftime("%Y-%m-%d")
    assert (
        store.control.get_item(Key={"pk": "USER#" + principal.user_id, "sk": "COST#" + day})["Item"][
            "used_microusd"
        ]
        == 500
    )
    # A distinct occurrence has a distinct query identity and reservation.
    sdk.records = []
    jobs.baselines(principal, [host], now=NOW.timestamp() + 300)
    assert len(sdk.tokens) == 2
    assert (
        store.control.get_item(Key={"pk": "USER#" + principal.user_id, "sk": "COST#" + day})["Item"][
            "used_microusd"
        ]
        == 1000
    )


@pytest.mark.parametrize(
    "field,value",
    [
        ("cutoff", 100000001),
        ("cutoff", None),
        ("enforce", False),
        ("state", "DISABLED"),
        ("fail_guard", True),
    ],
)
def test_guard_fails_closed_without_query_or_reservation(store, tenants, field, value):
    principal, _ = tenants
    host = own_host(store, principal)
    sdk = FakeAthena([])
    setattr(sdk, field, value)
    result = TenantJobs(store, MemoryLake(), Analytics(sdk)).baselines(principal, [host], now=NOW.timestamp())
    assert result["status"] == "partial_unavailable"
    assert result["host_statuses"][0]["status"] == "query_unavailable"
    assert sdk.started == []
    assert not any(item["sk"].startswith(("COST#", "BASELINE#")) for item in store.control.scan()["Items"])


def test_quota_rejection_prevents_query_and_preserves_optional_status(store, tenants):
    principal, _ = tenants
    host = own_host(store, principal)
    store.users.update_item(
        Key={"user_id": principal.user_id},
        UpdateExpression="SET daily_budget_microusd=:v",
        ExpressionAttributeValues={":v": 499},
    )
    sdk = FakeAthena([])
    result = TenantJobs(store, MemoryLake(), Analytics(sdk)).baselines(principal, [host], now=NOW.timestamp())
    assert result["host_statuses"][0]["status"] == "quota_blocked"
    assert not sdk.started


def test_foreign_host_and_tenant_rows_abort_instead_of_publishing(store, tenants):
    principal, other = tenants
    host = own_host(store, principal)
    rows = measurements(principal, host)
    for changes in [{"user_id": other.user_id}, {"host_id": str(uuid.uuid4())}]:
        sdk = FakeAthena([{**rows[0], **changes}])
        with pytest.raises(PermissionError):
            TenantJobs(store, MemoryLake(), Analytics(sdk)).baselines(principal, [host], now=NOW.timestamp())


def test_revocation_after_sdk_read_prevents_result(store, tenants):
    principal, _ = tenants
    host = own_host(store, principal)
    sdk = FakeAthena(measurements(principal, host))
    sdk.after_rows = lambda: store.delete_host(principal, host["host_id"])
    with pytest.raises(LookupError):
        TenantJobs(store, MemoryLake(), Analytics(sdk)).baselines(principal, [host], now=NOW.timestamp())


def test_scan_limit_cancels_and_does_not_publish_partial_values(store, tenants):
    principal, _ = tenants
    host = own_host(store, principal)
    sdk = FakeAthena([])
    sdk.scan = 100000001
    result = TenantJobs(store, MemoryLake(), Analytics(sdk)).baselines(principal, [host], now=NOW.timestamp())
    assert result["host_statuses"][0]["status"] == "query_unavailable"
    assert result["groups"] == [] and len(sdk.stopped) == 1


def test_polling_is_bounded_and_cancels_running_query(monkeypatch):
    sdk = FakeAthena([])
    sdk.query_state = "RUNNING"
    monkeypatch.setattr("tenant_workers.time.sleep", lambda _: None)
    with pytest.raises(TimeoutError):
        Analytics(sdk).read("SELECT 1", max_polls=2)
    assert len(sdk.started) == 1 and len(sdk.stopped) == 1
    with pytest.raises(ValueError):
        Analytics(sdk).read("SELECT 1", max_polls=0)
    with pytest.raises(ValueError):
        Analytics(sdk).read("SELECT 1", scan_limit=100000001)
    assert len(sdk.started) == 1


def test_sdk_reader_overflow_and_malformed_shape_rejected():
    sdk = FakeAthena([{"id": str(i), "observed_at": NOW.isoformat()} for i in range(3)])
    with pytest.raises(ValueError, match="row budget"):
        Analytics(sdk).read("SELECT 1", max_rows=2)
    with pytest.raises(ValueError):
        Analytics(sdk).read("SELECT 1", max_rows=10002)


def test_snapshot_exposes_same_baseline_in_diagnosis_overview_and_evidence(store, tenants, monkeypatch):
    principal, _ = tenants
    host = own_host(store, principal)
    rows = measurements(principal, host)
    sdk = FakeAthena(rows)
    analytics = Analytics(sdk)
    source_read = analytics.read
    current_query = str(uuid.uuid4())

    def read(sql, **kwargs):
        if kwargs:
            return source_read(sql, **kwargs)
        current = copy.deepcopy(rows[-5:])
        for r in current:
            r["observed_at"] = (
                datetime.fromisoformat(r["observed_at"]).replace(tzinfo=timezone.utc).isoformat()
            )
        return current_query, {"DataScannedInBytes": 100}, current

    analytics.read = read
    lake = MemoryLake()
    monkeypatch.setattr("tenant_workers.time.time", lambda: NOW.timestamp())
    result = TenantJobs(store, lake, analytics).snapshot(principal)
    baseline = result["diagnosis"]["baselines"]
    assert baseline["schema_version"] == "baseline-1"
    assert baseline["query_ids"] != [current_query]
    assert lake.values[evidence_key(principal, current_query)]["diagnosis"]["baselines"] == baseline
    assert lake.values[cache_key(principal, "overview")]["diagnosis"]["baselines"] == baseline
    assert lake.values[cache_key(principal, "diagnosis")]["baselines"] == baseline


def test_stable_reservation_scoped_and_rechecks_paused_account(store, tenants):
    principal, other = tenants
    host = own_host(store, principal)
    digest = hashlib.sha256(b"fixed server query").hexdigest()
    assert store.reserve_baseline(principal, host["host_id"], digest, int(NOW.timestamp())) == digest
    with pytest.raises(LookupError):
        store.reserve_baseline(other, host["host_id"], digest, int(NOW.timestamp()))
    store.users.update_item(
        Key={"user_id": principal.user_id},
        UpdateExpression="SET enabled=:v",
        ExpressionAttributeValues={":v": False},
    )
    with pytest.raises(PermissionError):
        store.reserve_baseline(principal, host["host_id"], digest, int(NOW.timestamp()))


def test_interleaved_duplicate_reservation_charges_once_even_if_first_read_misses(store, tenants):
    principal, _ = tenants
    host = own_host(store, principal)
    digest = hashlib.sha256(b"identical occurrence").hexdigest()
    original = store.control.get_item
    baseline_reads = 0

    def overlapping_read(**kwargs):
        nonlocal baseline_reads
        if kwargs["Key"]["sk"].startswith("BASELINE#"):
            baseline_reads += 1
            # Both concurrent callers may observe no reservation before one wins
            # the conditional transaction. Force the losing caller through that path.
            if baseline_reads <= 2:
                return {}
        return original(**kwargs)

    store.control.get_item = overlapping_read
    for _ in range(2):
        assert store.reserve_baseline(principal, host["host_id"], digest, int(NOW.timestamp())) == digest
    day = NOW.strftime("%Y-%m-%d")
    assert (
        original(Key={"pk": "USER#" + principal.user_id, "sk": "COST#" + day})["Item"]["used_microusd"] == 500
    )
    assert baseline_reads == 3
