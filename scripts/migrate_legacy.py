"""Owner-only, idempotent legacy migration. Never edits or deletes the source table.

New owner provisioning uses an unretained random password; login is through
owner-controlled recovery or linked Google. Existing credentials are untouched.
A durable migration marker prevents automatic reassignment after account deletion.
"""

import json
import secrets
from datetime import datetime, timezone
from pathlib import Path

import boto3
from boto3.dynamodb.conditions import Attr
from tenant_schema import COLUMNS
from tenant_workers import Analytics

from copilot.identity import ADMIN_EMAIL, CognitoVerifier, Principal
from copilot.tenant_store import TenantStore

ROOT = Path(__file__).resolve().parents[1]
TARGETS = ("https://oscarbahamonde.com/", "https://voz.oscarbahamonde.com/")
LEGACY = "connectivity_copilot.measurements"
TENANT = "connectivity_copilot.tenant_measurements"


def timestamp(value):
    return value.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


def migration_sql(principal, hosts, cutoff):
    if set(hosts) != set(TARGETS):
        raise ValueError("Only the two explicitly authorized legacy targets can migrate")
    from copilot.identity import subject
    from copilot.tenant_queries import identifier

    owner = subject(principal.user_id)
    ids = {url: identifier(hosts[url]) for url in TARGETS}
    where = (
        "target IN ("
        + ",".join("'" + url + "'" for url in TARGETS)
        + ") AND observed_at < TIMESTAMP '"
        + timestamp(cutoff)
        + "'"
    )
    old_columns = [name for name in COLUMNS if name not in {"user_id", "host_id", "scope"}]
    projection = [
        "COALESCE(measurement_kind, 'first_hop') AS measurement_kind" if name == "measurement_kind" else name
        for name in old_columns
    ]
    projection += [
        f"'{owner}' AS user_id",
        "CASE target " + " ".join(f"WHEN '{url}' THEN '{ids[url]}'" for url in TARGETS) + " END AS host_id",
        "'tenant' AS scope",
    ]
    source = "SELECT " + ",".join(projection) + f" FROM {LEGACY} WHERE {where}"
    columns = list(COLUMNS)
    merge = f"MERGE INTO {TENANT} t USING ({source}) s ON t.user_id=s.user_id AND t.id=s.id AND t.observed_at=s.observed_at WHEN NOT MATCHED THEN INSERT ({','.join(columns)}) VALUES ({','.join('s.' + name for name in columns)})"
    count_source = f"SELECT count(*), count(DISTINCT id) FROM {LEGACY} WHERE {where}"
    count_target = f"SELECT count(*), count(DISTINCT t.id) FROM {TENANT} t JOIN ({source}) s ON t.user_id=s.user_id AND t.id=s.id AND t.observed_at=s.observed_at WHERE t.scope = 'tenant'"
    missing = f"SELECT count(*) FROM ({source}) s LEFT JOIN {TENANT} t ON t.user_id=s.user_id AND t.id=s.id AND t.observed_at=s.observed_at WHERE t.id IS NULL"
    return {"merge": merge, "count_source": count_source, "count_target": count_target, "missing": missing}


def counts(analytics, athena, sql):
    query, statistics = analytics.execute(sql)
    rows = athena.get_query_results(QueryExecutionId=query)["ResultSet"]["Rows"]
    values = [int(value["VarCharValue"]) for value in rows[1]["Data"]]
    return query, statistics, values


def owner(cognito, config, store):
    pool = config["UserPoolId"]
    records = []
    for page in cognito.get_paginator("list_users").paginate(
        UserPoolId=pool, Filter="email = " + json.dumps(ADMIN_EMAIL)
    ):
        records.extend(page.get("Users", []))
    if len(records) > 1:
        raise ValueError("Ambiguous owner identities; do not auto-merge")
    if records:
        record = records[0]
        attrs = {v["Name"]: v["Value"] for v in record["Attributes"]}
        if attrs.get("email_verified") != "true" or record["UserStatus"] not in {
            "CONFIRMED",
            "EXTERNAL_PROVIDER",
        }:
            raise ValueError(
                "Existing owner must verify/recover the account; never auto-confirm an unknown password"
            )
        principal = Principal(attrs["sub"], ADMIN_EMAIL, True, record["Username"])
    else:
        marker = store.control.get_item(
            Key={"pk": "SYSTEM", "sk": "LEGACY_MIGRATION"}, ConsistentRead=True
        ).get("Item")
        if marker:
            raise ValueError("Previous owner no longer exists; migration requires explicit reassignment")
        password = secrets.token_urlsafe(48) + "aA1!"
        created = cognito.admin_create_user(
            UserPoolId=pool,
            Username=ADMIN_EMAIL,
            MessageAction="SUPPRESS",
            UserAttributes=[
                {"Name": "email", "Value": ADMIN_EMAIL},
                {"Name": "email_verified", "Value": "true"},
            ],
        )
        username = created["User"]["Username"]
        cognito.admin_set_user_password(UserPoolId=pool, Username=username, Password=password, Permanent=True)
        cognito.admin_add_user_to_group(UserPoolId=pool, Username=username, GroupName="admin")
        result = cognito.initiate_auth(
            ClientId=config["ClientId"],
            AuthFlow="USER_PASSWORD_AUTH",
            AuthParameters={"USERNAME": ADMIN_EMAIL, "PASSWORD": password},
        )
        principal = CognitoVerifier(config["Issuer"], config["ClientId"], cognito).verify(
            result["AuthenticationResult"]["AccessToken"]
        )
        del password, result
        if principal.email != ADMIN_EMAIL or not principal.admin:
            raise ValueError("Owner JWT verification failed")
    store.ensure_user(principal)
    marker = store.control.get_item(Key={"pk": "SYSTEM", "sk": "LEGACY_MIGRATION"}, ConsistentRead=True).get(
        "Item"
    )
    if marker and marker["user_id"] != principal.user_id:
        raise ValueError("Migration owner mismatch; do not silently reassign historical data")
    if not marker:
        store.control.put_item(
            Item={
                "pk": "SYSTEM",
                "sk": "LEGACY_MIGRATION",
                "user_id": principal.user_id,
                "state": "prepared",
            },
            ConditionExpression=Attr("pk").not_exists(),
        )
    return principal


def main():
    session = boto3.Session(region_name="us-east-1")
    identity = session.client("sts").get_caller_identity()
    assert identity["Account"] == "414135856271" and ":assumed-role/" in identity["Arn"]
    config = json.loads((ROOT / "infra/auth-config.json").read_text())
    store = TenantStore(session.resource("dynamodb"))
    principal = owner(session.client("cognito-idp"), config, store)
    existing = store.list_hosts(principal)
    hosts = {}
    for url in TARGETS:
        matches = [host for host in existing if host["url"] == url]
        if len(matches) > 1:
            raise ValueError("Ambiguous legacy host records")
        host = (
            matches[0]
            if matches
            else store.create_host(principal, url, label="Original owner target", interval_seconds=300)
        )
        # Explicit old target authorization is recorded separately from DNS/file proof.
        # The worker remains passive until a real ownership proof succeeds.
        hosts[url] = host["host_id"]
    cutoff = datetime.now(timezone.utc)
    cutoff = cutoff.replace(microsecond=(cutoff.microsecond // 1000) * 1000)
    queries = migration_sql(principal, hosts, cutoff)
    athena = session.client("athena")
    analytics = Analytics(athena)
    before_q, _, before = counts(analytics, athena, queries["count_source"])
    if before[0] != before[1]:
        raise ValueError("Legacy ids are not unique; investigate before migration")
    merge_q, merge_stats = analytics.execute(queries["merge"])
    after_q, _, after = counts(analytics, athena, queries["count_target"])
    missing_q, _, missing = counts(analytics, athena, queries["missing"])
    if before != after or missing != [0]:
        raise ValueError("Migration count/id verification failed")
    store.control.update_item(
        Key={"pk": "SYSTEM", "sk": "LEGACY_MIGRATION"},
        UpdateExpression="SET cutoff = :cutoff, #state = :state, rows_verified = :rows, merge_query_id = :query",
        ExpressionAttributeNames={"#state": "state"},
        ExpressionAttributeValues={
            ":cutoff": cutoff.isoformat(),
            ":state": "copied_not_cutover",
            ":rows": before[0],
            ":query": merge_q,
        },
    )
    receipt = {
        "owner_sub": principal.user_id,
        "host_ids": hosts,
        "cutoff_utc": cutoff.isoformat(),
        "source_rows": before[0],
        "tenant_rows": after[0],
        "missing_ids": missing[0],
        "queries": {
            "source_count": before_q,
            "merge": merge_q,
            "tenant_count": after_q,
            "missing_ids": missing_q,
        },
        "merge_statistics": merge_stats,
        "legacy_source_changed": False,
        "live_cutover": False,
        "dns_file_ownership_proof": "pending",
    }
    (ROOT / ".build/phase2-migration.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(json.dumps(receipt))


if __name__ == "__main__":
    main()
