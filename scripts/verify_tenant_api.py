"""Manual real-AWS staging checks with disposable users; never sends emails."""

import json
import secrets
import time
import uuid
from pathlib import Path

import boto3
import httpx
from botocore.config import Config


def main():
    config = json.loads(Path("infra/auth-config.json").read_text())
    session = boto3.Session(region_name="us-east-1")
    assert session.client("sts").get_caller_identity()["Account"] == "414135856271"
    cognito = session.client(
        "cognito-idp", config=Config(retries={"total_max_attempts": 2}, connect_timeout=3, read_timeout=10)
    )
    base = "https://vlmj7ea8uh.execute-api.us-east-1.amazonaws.com/v1"
    client = httpx.Client(timeout=35, follow_redirects=False)
    created = []
    users = []
    checks = []

    def call(method, path, token=None, **kwargs):
        return client.request(
            method, base + path, headers={"Authorization": "Bearer " + token} if token else {}, **kwargs
        )

    def expect(response, status, name):
        if response.status_code != status:
            raise AssertionError(name + ": HTTP " + str(response.status_code) + "; " + response.text[:300])
        checks.append({"check": name, "status": status})
        return response.json()

    try:
        for index, verified in enumerate([True, True, False]):
            email = "connectivity-phase2-qa-" + uuid.uuid4().hex + "@example.invalid"
            password = secrets.token_urlsafe(40) + "aA1!"
            result = cognito.admin_create_user(
                UserPoolId=config["UserPoolId"],
                Username=email,
                MessageAction="SUPPRESS",
                UserAttributes=[
                    {"Name": "email", "Value": email},
                    {"Name": "email_verified", "Value": "true" if verified else "false"},
                ],
            )
            username = result["User"]["Username"]
            created.append(username)
            cognito.admin_set_user_password(
                UserPoolId=config["UserPoolId"], Username=username, Password=password, Permanent=True
            )
            auth = cognito.initiate_auth(
                ClientId=config["ClientId"],
                AuthFlow="USER_PASSWORD_AUTH",
                AuthParameters={"USERNAME": email, "PASSWORD": password},
            )
            token = auth["AuthenticationResult"]["AccessToken"]
            users.append({"token": token, "username": username})
            del password, auth
        a, b, u = [value["token"] for value in users]
        for path in [
            "/me",
            "/hosts",
            "/overview",
            "/diagnosis",
            "/agent",
            "/measurements",
            "/openapi",
            "/evidence/" + str(uuid.uuid4()),
        ]:
            expect(call("GET", path), 401, "anonymous " + path.split("/")[1])
        expect(call("GET", "/me", u), 401, "unverified email rejected")
        pa = expect(call("GET", "/me", a), 200, "verified A profile")
        pb = expect(call("GET", "/me", b), 200, "verified B profile")
        assert pa["user_id"] != pb["user_id"] and not pa["admin"] and not pb["admin"]
        host = expect(
            call(
                "POST",
                "/hosts",
                a,
                json={
                    "url": "https://oscarbahamonde.com/",
                    "label": "Disposable Phase2 isolation check",
                    "interval_seconds": 86400,
                },
            ),
            201,
            "create own host",
        )
        hostid = host["host_id"]
        expect(call("GET", "/hosts/" + hostid, a), 200, "read own host")
        for method in ["GET", "PATCH", "DELETE"]:
            kwargs = {"json": {"enabled": False}} if method == "PATCH" else {}
            expect(call(method, "/hosts/" + hostid, b, **kwargs), 404, "foreign host " + method)
        expect(
            call("POST", "/hosts/" + hostid + "/verify", b, json={"method": "dns_txt"}),
            404,
            "foreign verification",
        )
        expect(call("POST", "/admin/pause", b, json={"paused": True}), 403, "nonadmin kill switch denied")
        expect(
            call("POST", "/hosts", a, json={"url": "http://169.254.169.254/"}), 422, "metadata SSRF denied"
        )
        expect(
            call(
                "POST", "/hosts", a, json={"url": "https://voz.oscarbahamonde.com/", "user_id": pb["user_id"]}
            ),
            422,
            "tenant injection denied",
        )
        expect(call("POST", "/analysis", a, json={}), 503, "analysis staging gate")
        expect(call("GET", "/evidence/" + str(uuid.uuid4()), b), 404, "unowned evidence denied")
        expect(call("GET", "/overview", a), 200, "own overview empty")
        expect(call("GET", "/overview", b), 200, "other overview empty")
        expect(call("DELETE", "/hosts/" + hostid, a), 202, "host purge queued")
        for index, token in enumerate([a, b]):
            expect(call("DELETE", "/me", token), 202, "account purge queued " + str(index))
            expect(call("GET", "/me", token), 401, "deleted session rejected " + str(index))
        receipt = {
            "kind": "real AWS staging API checks",
            "checks": checks,
            "public_demo_cutover": False,
            "actual_email_confirmation_tested": False,
            "google_oauth_tested": False,
            "disposable_users_created": len(created),
            "cleanup": "Cognito users removed in finally; tenant purge queued",
            "timestamp": time.time(),
        }
        Path("/tmp/copilot-phase2-api-receipt.json").write_text(json.dumps(receipt, indent=2) + "\n")
        print(json.dumps(receipt))
    finally:
        for username in created:
            try:
                cognito.admin_delete_user(UserPoolId=config["UserPoolId"], Username=username)
            except cognito.exceptions.UserNotFoundException:
                pass
        client.close()


if __name__ == "__main__":
    main()
