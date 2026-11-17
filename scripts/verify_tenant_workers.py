"""Disposable real-AWS two-user worker/agent QA; owner targets only, no email sent."""

import argparse
import json
import secrets
import time
import uuid
from pathlib import Path

import boto3
import httpx
from botocore.config import Config

from copilot.identity import Principal
from copilot.service_tokens import mint
from copilot.tenant_store import TenantStore


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify-production-web", action="store_true")
    args = parser.parse_args()
    cfg = json.loads(Path("infra/auth-config.json").read_text())
    s = boto3.Session(region_name="us-east-1")
    assert s.client("sts").get_caller_identity()["Account"] == "414135856271"
    c = s.client("cognito-idp")
    db = s.resource("dynamodb")
    store = TenantStore(db)
    q = s.client("sqs")
    lam = s.client("lambda", config=Config(read_timeout=120, retries={"total_max_attempts": 1}))
    kms = s.client("kms")
    http = httpx.Client(timeout=35)
    base = "https://vlmj7ea8uh.execute-api.us-east-1.amazonaws.com/v1"
    created = []
    subjects = []
    records = []
    purges = []

    def api(token, method, path, **kwargs):
        r = http.request(method, base + path, headers={"Authorization": "Bearer " + token}, **kwargs)
        if r.status_code >= 400:
            raise RuntimeError("API " + str(r.status_code) + " " + path)
        return r.json()

    def enqueue(job):
        q.send_message(QueueUrl=cfg["JobsQueueUrl"], MessageBody=json.dumps({"job_id": job["job_id"]}))
        store.mark_dispatched(job["job_id"])

    def wait_job(job):
        for _ in range(90):
            item = store.control.get_item(
                Key={"pk": "JOB#" + job["job_id"], "sk": "META"}, ConsistentRead=True
            )["Item"]
            if item["status"] == "done":
                return
            if item["status"] == "cancelled":
                raise RuntimeError("Job cancelled")
            time.sleep(2)
        raise TimeoutError("Worker did not complete " + job["action"])

    def invoke_tool(payload):
        r = lam.invoke(FunctionName="connectivity-copilot-tenant-tool", Payload=json.dumps(payload).encode())
        with r["Payload"] as body:
            value = json.load(body)
        return bool(r.get("FunctionError")), value

    try:
        for target in ["https://oscarbahamonde.com/", "https://voz.oscarbahamonde.com/"]:
            email = "connectivity-phase2-data-qa-" + uuid.uuid4().hex + "@example.invalid"
            pw = secrets.token_urlsafe(40) + "aA1!"
            result = c.admin_create_user(
                UserPoolId=cfg["UserPoolId"],
                Username=email,
                MessageAction="SUPPRESS",
                UserAttributes=[
                    {"Name": "email", "Value": email},
                    {"Name": "email_verified", "Value": "true"},
                ],
            )
            username = result["User"]["Username"]
            created.append(username)
            c.admin_set_user_password(
                UserPoolId=cfg["UserPoolId"], Username=username, Password=pw, Permanent=True
            )
            token = c.initiate_auth(
                ClientId=cfg["ClientId"],
                AuthFlow="USER_PASSWORD_AUTH",
                AuthParameters={"USERNAME": email, "PASSWORD": pw},
            )["AuthenticationResult"]["AccessToken"]
            del pw
            me = api(token, "GET", "/me")
            principal = Principal(me["user_id"], email, False, username)
            subjects.append(principal)
            host = api(
                token,
                "POST",
                "/hosts",
                json={
                    "url": target,
                    "interval_seconds": 86400,
                    "label": "Disposable signed-agent integration",
                },
            )
            job = store.claim_probe(host, int(time.time()))
            assert job
            enqueue(job)
            wait_job(job)
            overview = api(token, "GET", "/overview")
            qid = overview["diagnosis"]["query_id"]
            rows = api(token, "GET", "/measurements")["items"]
            assert len(rows) == 1 and all(
                r["user_id"] == principal.user_id and r["host_id"] == host["host_id"] for r in rows
            )
            records.append(
                {
                    "principal": principal,
                    "token": token,
                    "query_id": qid,
                    "row_count": len(rows),
                    "host_id": host["host_id"],
                }
            )
        a, b = records
        cross = http.get(
            base + "/evidence/" + b["query_id"], headers={"Authorization": "Bearer " + a["token"]}
        )
        assert cross.status_code == 404
        job = store.reserve_analysis(
            a["principal"],
            str(uuid.uuid4()),
            question="Resume únicamente los hechos observados y sus limitaciones. Cita la consulta.",
        )
        service = mint(a["principal"], job["job_id"], cfg["ServiceKeyArn"], kms)
        failed, _ = invoke_tool({"service_context": service, "query_id": b["query_id"]})
        assert failed
        failed, evidence = invoke_tool({"service_context": service, "query_id": a["query_id"]})
        assert not failed and evidence["query_id"] == a["query_id"] and evidence["sample_count"] == 1
        enqueue(job)
        wait_job(job)
        analysis = api(a["token"], "GET", "/agent")
        assert (
            analysis["status"] == "ok"
            and analysis["evidence_query_id"] == a["query_id"]
            and analysis["sample_count"] == 1
        )
        web_checks = []
        if args.verify_production_web:
            origin = "https://connectivity.oscarbahamonde.com"
            for record in records:
                with httpx.Client(
                    base_url=origin, timeout=30, cookies={"__Host-cc-access": record["token"]}
                ) as web:
                    response = web.get("/api/private/v1/overview")
                    assert response.status_code == 200
                    own = response.json()
                    assert own["diagnosis"]["query_id"] == record["query_id"]
                    assert sum(fact["samples"] for fact in own["diagnosis"]["facts"]) == 1
                    response = web.get("/dashboard")
                    assert response.status_code == 200 and "hosts" in response.text.lower()
                    foreign = b if record is a else a
                    assert web.get("/api/private/v1/evidence/" + foreign["query_id"]).status_code == 404
                    assert (
                        web.post("/auth/logout", headers={"Origin": "https://foreign.invalid"}).status_code
                        == 403
                    )
                    web_checks.append(
                        {
                            "own_overview": 200,
                            "private_dashboard": 200,
                            "foreign_evidence": 404,
                            "cross_origin_logout": 403,
                        }
                    )
        receipt = {
            "real_sqs_worker": True,
            "production_web_bff_checks": web_checks,
            "hosted_ui_callback_tested": False,
            "real_iceberg_athena": True,
            "real_signed_tool": True,
            "real_agentcore_model": True,
            "cross_user_rest_denied": cross.status_code,
            "cross_user_tool_denied": True,
            "queries": [r["query_id"] for r in records],
            "samples": [r["row_count"] for r in records],
            "agent_query": analysis["evidence_query_id"],
            "model": analysis["mode"],
            "email_confirmation_tested": False,
            "google_tested": False,
        }
    finally:
        for principal in subjects:
            try:
                profile = store.profile(principal)
                if not profile.get("deleted"):
                    purge = store.delete_user(principal)
                    purges.append(purge)
                    enqueue(purge)
            except PermissionError:
                pass
        for username in created:
            try:
                c.admin_delete_user(UserPoolId=cfg["UserPoolId"], Username=username)
            except c.exceptions.UserNotFoundException:
                pass
        for purge in purges:
            wait_job(purge)
        http.close()
    receipt["qa_cleanup_completed"] = True
    Path("/tmp/copilot-phase2-worker-receipt.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(json.dumps(receipt))


if __name__ == "__main__":
    main()
