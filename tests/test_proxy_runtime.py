import json
import uuid
from unittest.mock import Mock

from botocore.exceptions import ClientError
from fastapi.testclient import TestClient
from proxy_ingest_api import make_ingest_app
from proxy_runtime import consume_records, dispatch

from copilot.proxy_consumer import ProxyConsumer
from tests.test_proxy_consumer import FakeAthena
from tests.test_proxy_control import EPOCH, create, issue
from tests.test_proxy_control import management as management
from tests.test_proxy_events import NOW, event
from tests.test_proxy_ingest import proposal


def test_full_local_owner_token_ingress_worker_evidence(management):  # noqa: F811
    control, owner, other, host = management
    control.source.s3.create_bucket(Bucket=control.source.bucket)
    control.source.s3.put_bucket_versioning(
        Bucket=control.source.bucket, VersioningConfiguration={"Status": "Enabled"}
    )
    ns = create(control, owner, host)
    token = issue(control, owner, ns)
    mapping = control.source.authorize(token["token"]).mapping
    row = event()
    row["route_id"] = mapping.route_id
    row["upstream_id"] = mapping.upstream_id
    api = TestClient(make_ingest_app(control.source.authorize, control.source, lambda: NOW))
    response = api.post(
        "/v1/ingest/cauce-proposal",
        content=proposal([row]),
        headers={"Authorization": "Bearer " + token["token"], "Content-Type": "application/json"},
    )
    assert response.status_code in {200, 202}, response.text
    jobs = [i for i in control.store.control.scan()["Items"] if i["pk"].startswith("INGEST_JOB#")]
    assert len(jobs) == 1
    job_id = jobs[0]["pk"].split("#", 1)[1]
    rows = control.source._read_accepted(mapping, jobs[0]["batch_id"])
    worker = ProxyConsumer(control.source, FakeAthena(mapping, rows), clock=lambda: EPOCH)
    assert consume_records(
        {"Records": [{"messageId": "a", "body": json.dumps({"job_id": job_id})}]}, worker
    ) == {"batchItemFailures": []}
    listing = control.list_jobs(owner, ns["namespace_id"])
    assert listing["items"][0]["job_id"] == job_id
    assert listing["next_batch_id"] is None
    evidence = control.evidence(owner, ns["namespace_id"], job_id)
    assert evidence["facts"]["unique_events"] == 1
    assert evidence["source"] == "cauce_client_reported_access_logs"
    assert control.job_status(owner, ns["namespace_id"], job_id)["status"] == "done"
    try:
        control.evidence(other, ns["namespace_id"], job_id)
    except LookupError:
        pass
    else:
        raise AssertionError("foreign evidence exposed")


def test_dispatch_has_durable_bounded_poll_and_no_legacy_marker(management):  # noqa: F811
    control, *_ = management
    job_id = str(uuid.uuid4())
    job = {
        "pk": "INGEST_JOB#" + job_id,
        "sk": "META",
        "dispatch_state": "proxy_pending",
        "status": "processing",
    }
    control.store.control.put_item(Item=job)
    control.source.pending_jobs = lambda: iter([job])
    sqs = Mock()
    assert dispatch(control.source, sqs, "test-queue", now=EPOCH) == {"sent": 1}
    assert dispatch(control.source, sqs, "test-queue", now=EPOCH) == {"sent": 0}
    assert dispatch(control.source, sqs, "test-queue", now=EPOCH + 60) == {"sent": 1}
    assert control._read(job["pk"])["dispatch_state"] == "proxy_pending"
    assert json.loads(sqs.send_message.call_args.kwargs["MessageBody"]) == {"job_id": job_id}
    sqs.send_message.side_effect = ClientError({"Error": {"Code": "ServiceUnavailable"}}, "SendMessage")
    try:
        dispatch(control.source, sqs, "test-queue", now=EPOCH + 120)
    except ClientError:
        pass
    assert control._read(job["pk"])["dispatch_state"] == "proxy_pending"
    sqs.send_message.side_effect = None
    assert dispatch(control.source, sqs, "test-queue", now=EPOCH + 180)["sent"] == 1


def test_malformed_queue_payload_never_runs_worker():
    worker = Mock()
    result = consume_records(
        {
            "Records": [
                {"messageId": "bad", "body": json.dumps({"user_id": "attacker", "job_id": str(uuid.uuid4())})}
            ]
        },
        worker,
    )
    assert result == {"batchItemFailures": [{"itemIdentifier": "bad"}]}
    worker.run.assert_not_called()
