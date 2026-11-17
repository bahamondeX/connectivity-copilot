from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest

from copilot.baseline_queries import historical_query, read_baseline
from copilot.baselines import baseline_snapshot, percentile
from copilot.identity import Principal

USER = "11111111-1111-4111-8111-111111111111"
HOST = "22222222-2222-4222-8222-222222222222"
NAMESPACE = "33333333-3333-4333-8333-333333333333"
QUERY = "44444444-4444-4444-8444-444444444444"
PRINCIPAL = Principal(USER)
START = datetime(2026, 11, 10, tzinfo=timezone.utc)
SPLIT = START + timedelta(days=2)
END = SPLIT + timedelta(hours=1)


def row(i, value=10, **changes):
    return dict(
        id=str(i),
        user_id=USER,
        host_id=HOST,
        target="example.test",
        vantage="us-east-1",
        mode="live",
        measurement_kind="first_hop",
        scope="tenant",
        total_ms=value,
        end_to_end_ms=None,
        http_status=200,
        observed_at=(START + timedelta(hours=i)).isoformat(),
        **changes,
    )


def history():
    return [row(i, 10 + i % 3) for i in range(40)]


def current(value=50):
    return [
        {**row(100 + i, value), "observed_at": (SPLIT + timedelta(minutes=55 + i)).isoformat()}
        for i in range(5)
    ]


def snapshot(old=None, recent=None, **options):
    return baseline_snapshot(
        PRINCIPAL,
        history() if old is None else old,
        current() if recent is None else recent,
        window_start=START,
        split_at=SPLIT,
        window_end=END,
        **options,
    )


def metric(result, name="total_ms"):
    return result["groups"][0]["metrics"][name]


def test_robust_reproducible_shift_and_no_invented_missing_metric():
    result = snapshot()
    measured = metric(result)
    assert measured["baseline_status"] == "ready"
    assert measured["anomaly_status"] == "elevated"
    assert measured["historical"]["median_ms"] == 11
    assert measured["historical"]["mad_ms"] == 1
    assert measured["robust_median_shift"] == pytest.approx(39 / 1.4826)
    assert metric(result, "end_to_end_ms")["anomaly_status"] == "insufficient_history"
    assert metric(result, "end_to_end_ms")["historical"]["median_ms"] is None
    assert metric(result, "end_to_end_ms")["historical"]["coverage_fraction"] == 0
    assert result == snapshot()


def test_thresholds_sample_span_and_current_count():
    assert metric(snapshot(old=history()[:19]))["anomaly_status"] == "insufficient_history"
    compressed = [
        {**r, "observed_at": (START + timedelta(seconds=i)).isoformat()} for i, r in enumerate(history())
    ]
    assert metric(snapshot(old=compressed))["anomaly_status"] == "insufficient_history"
    assert metric(snapshot(recent=current()[:4]))["anomaly_status"] == "insufficient_current"
    assert metric(snapshot(recent=current(11)))["anomaly_status"] == "within_threshold"


def test_zero_flat_history_never_infinite_score_and_zero_is_observed():
    result = snapshot(old=[row(i, 0) for i in range(40)])
    assert metric(result)["historical"]["median_ms"] == 0
    assert metric(result)["historical"]["samples"] == 40
    assert metric(result)["anomaly_status"] == "zero_dispersion"
    assert metric(result)["robust_median_shift"] is None
    assert percentile([0, 100], 0.95) == 95


def test_outlier_does_not_move_robust_center():
    old = history()
    old[-1]["total_ms"] = 86400000
    assert metric(snapshot(old=old))["historical"]["median_ms"] == 11


@pytest.mark.parametrize(
    "field,value",
    [
        ("measurement_kind", "follow_redirects"),
        ("vantage", "eu-west-1"),
        ("mode", "replay"),
        ("host_id", NAMESPACE),
        ("target", "other.test"),
    ],
)
def test_groups_never_mix_semantics(field, value):
    result = snapshot(recent=[{**r, field: value} for r in current()])
    assert len(result["groups"]) == 2
    assert all(m["anomaly_status"] != "elevated" for g in result["groups"] for m in g["metrics"].values())


@pytest.mark.parametrize("bad", [None, "legacy", "first_hop' OR true"])
def test_missing_or_invalid_kind_rejected(bad):
    with pytest.raises(ValueError):
        snapshot(old=[{**history()[0], "measurement_kind": bad}])


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -1, True, "0"])
def test_invalid_numbers_fail_closed(bad):
    with pytest.raises(ValueError):
        snapshot(old=[{**history()[0], "total_ms": bad}])


def test_tenant_duplicates_windows_and_limits_fail_closed():
    with pytest.raises(PermissionError):
        snapshot(old=[{**history()[0], "user_id": NAMESPACE}])
    with pytest.raises(PermissionError):
        snapshot(old=[{**history()[0], "scope": "public"}])
    with pytest.raises(ValueError):
        snapshot(old=[history()[0], history()[0]])
    with pytest.raises(ValueError):
        snapshot(old=current())
    with pytest.raises(ValueError):
        snapshot(old=[history()[0]] * 10001)
    with pytest.raises(ValueError):
        baseline_snapshot(
            PRINCIPAL, [], [], window_start=START.replace(tzinfo=None), split_at=SPLIT, window_end=END
        )
    assert snapshot(old=[], recent=[])["groups"] == []


def test_redirect_response_is_not_final_destination_availability():
    rows = [{**r, "http_status": 302} for r in current()]
    result = snapshot(recent=rows, expected_interval_seconds=300)
    counts = result["groups"][0]["response_summary"]
    assert counts == {
        "current_samples": 5,
        "http_response_samples": 5,
        "redirect_samples": 5,
        "scheduled_expected_samples": 12,
    }
    assert "availability" not in counts


def test_cauce_uses_separate_scope_timings_and_observation_state():
    def convert(r):
        return {
            **r,
            "namespace_id": NAMESPACE,
            "route_id": "route-a",
            "upstream_id": None,
            "protocol": "HTTP/2",
            "duration_ms": r["total_ms"],
            "headers_ms": None,
            "headers_state": "unknown",
        }

    result = snapshot(
        old=[convert(r) for r in history()], recent=[convert(r) for r in current()], source="cauce"
    )
    group = result["groups"][0]
    assert set(group["metrics"]) == {"duration_ms", "headers_ms"}
    assert group["dimensions"]["namespace_id"] == NAMESPACE
    assert group["metrics"]["headers_ms"]["historical"]["median_ms"] is None
    assert "response_summary" not in group
    with pytest.raises(ValueError):
        snapshot(old=[{**convert(history()[0]), "headers_ms": 0}], recent=[], source="cauce")
    with pytest.raises(ValueError):
        snapshot(old=[], recent=[], source="cauce", expected_interval_seconds=300)


def test_closed_bounded_queries_and_no_injected_identifiers():
    plan = historical_query(PRINCIPAL, HOST, window_start=START, window_end=END)
    assert "user_id='" + USER + "'" in plan["sql"]
    assert "host_id='" + HOST + "'" in plan["sql"]
    assert "LIMIT 10001" in plan["sql"]
    assert "observed_at<TIMESTAMP" in plan["sql"]
    assert (
        "proxy_events"
        in historical_query(PRINCIPAL, HOST, window_start=START, window_end=END, namespace_id=NAMESPACE)[
            "sql"
        ]
    )
    for host in ["x' OR true--", USER.upper(), "invalid"]:
        if host == USER:  # UUID has no alphabetic characters in this fixture.
            continue
        with pytest.raises(ValueError):
            historical_query(PRINCIPAL, host, window_start=START, window_end=END)
    with pytest.raises(ValueError):
        historical_query(PRINCIPAL, HOST, window_start=START, window_end=START + timedelta(days=8))


def test_adapter_complete_evidence_and_reauthorization():
    calls = []

    def authorize(*args):
        calls.append(args)

    def reader(sql, limit):
        assert limit == 10001
        return QUERY, {"DataScannedInBytes": 1024}, history() + current()

    result = read_baseline(
        PRINCIPAL,
        HOST,
        reader=reader,
        authorize=authorize,
        window_start=START,
        split_at=SPLIT,
        window_end=END,
    )
    assert len(calls) == 2
    assert result["query_id"] == QUERY
    assert result["truncated_possible"] is False
    assert metric(result)["anomaly_status"] == "elevated"

    def contaminated(sql, limit):
        return QUERY, {}, [{**history()[0], "host_id": NAMESPACE}]

    with pytest.raises(PermissionError):
        read_baseline(
            PRINCIPAL,
            HOST,
            reader=contaminated,
            authorize=authorize,
            window_start=START,
            split_at=SPLIT,
            window_end=END,
        )

    def truncated(sql, limit):
        return QUERY, {}, [history()[0]] * 10001

    with pytest.raises(ValueError):
        read_baseline(
            PRINCIPAL,
            HOST,
            reader=truncated,
            authorize=authorize,
            window_start=START,
            split_at=SPLIT,
            window_end=END,
        )


def test_concurrent_pure_calls_dont_share_tenant_state():
    with ThreadPoolExecutor(max_workers=4) as executor:
        results = list(executor.map(lambda _: snapshot(), range(20)))
    assert all(result == results[0] for result in results)


def test_stale_current_not_scored():
    stale = [
        {**r, "observed_at": (SPLIT + timedelta(minutes=i)).isoformat()} for i, r in enumerate(current())
    ]
    result = metric(snapshot(recent=stale))
    assert result["anomaly_status"] == "stale_current"
    assert result["current_latest_age_seconds"] == 3360
    assert result["robust_median_shift"] is None


def test_fresh_null_does_not_hide_stale_valid_current_values():
    stale = [
        {**r, "observed_at": (SPLIT + timedelta(minutes=i)).isoformat()} for i, r in enumerate(current())
    ]
    stale.append({**current()[0], "id": "fresh-null", "total_ms": None})
    assert metric(snapshot(recent=stale))["anomaly_status"] == "stale_current"
