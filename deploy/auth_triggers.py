"""Cognito-only hooks: verified Google linking, bounded registration, owner-only admin claims."""

import hashlib
import json
import os
import time

import boto3
from boto3.dynamodb.conditions import Attr, Key
from botocore.config import Config

from copilot.identity import ADMIN_EMAIL
from copilot.tenant_store import TenantStore


class IdentityHooks:
    def __init__(self, store, cognito, pool_id):
        self.store = store
        self.cognito = cognito
        self.pool_id = pool_id

    def reserve(self, email):
        now = int(time.time())
        # At most ten pending/active records plus one counter, bounded by the beta cap.
        rows = self.store.control.query(
            KeyConditionExpression=Key("pk").eq("REGISTRATION"), ConsistentRead=True
        )["Items"]
        for record in rows:
            if record.get("state") != "pending" or record.get("expires_at", now + 1) > now:
                continue
            try:
                self.store.transact(
                    TransactItems=[
                        {
                            "Update": {
                                "TableName": self.store.control.name,
                                "Key": {"pk": "REGISTRATION", "sk": "COUNT"},
                                "UpdateExpression": "ADD used :minus",
                                "ExpressionAttributeValues": {":minus": -1},
                                "ConditionExpression": Attr("used").gt(0),
                            }
                        },
                        {
                            "Update": {
                                "TableName": self.store.control.name,
                                "Key": {"pk": "REGISTRATION", "sk": record["sk"]},
                                "UpdateExpression": "SET #state = :expired, #ttl = :ttl",
                                "ExpressionAttributeNames": {"#state": "state", "#ttl": "ttl"},
                                "ExpressionAttributeValues": {":expired": "expired", ":ttl": now + 172800},
                                "ConditionExpression": Attr("state").eq("pending")
                                & Attr("expires_at").lte(now),
                            }
                        },
                    ]
                )
            except self.store.client.exceptions.TransactionCanceledException:
                continue
        key = {"pk": "REGISTRATION", "sk": hashlib.sha256(email.encode()).hexdigest()}
        existing = self.store.control.get_item(Key=key, ConsistentRead=True).get("Item")
        if existing and existing.get("state") in {"pending", "active"}:
            return
        self.store.transact(
            TransactItems=[
                {
                    "Update": {
                        "TableName": self.store.control.name,
                        "Key": {"pk": "REGISTRATION", "sk": "COUNT"},
                        "UpdateExpression": "ADD used :one",
                        "ExpressionAttributeValues": {":one": 1},
                        "ConditionExpression": Attr("used").not_exists() | Attr("used").lt(10),
                    }
                },
                {
                    "Put": {
                        "TableName": self.store.control.name,
                        "Item": {**key, "state": "pending", "expires_at": now + 86400},
                        "ConditionExpression": Attr("state").not_exists()
                        | Attr("state").is_in(["expired", "deleted"]),
                    }
                },
            ]
        )

    def handle(self, event):
        if event.get("userPoolId") != self.pool_id:
            raise ValueError("Unexpected user pool")
        attributes = event.get("request", {}).get("userAttributes", {})
        email = attributes.get("email", "").lower()
        if not email or len(email) > 254 or any(c in email for c in ['"', "\\", "\r", "\n", " "]):
            raise ValueError("Valid email required")
        verified = attributes.get("email_verified") == "true"
        source = event["triggerSource"]
        if source == "PreSignUp_AdminCreateUser":
            # Privileged bootstrap/test provisioning is not public self-registration.
            return event
        if source == "PreSignUp_ExternalProvider":
            provider, separator, provider_subject = event["userName"].partition("_")
            # Case-insensitive pools lowercase the entire federated username,
            # including its provider prefix. The provider itself stays pinned.
            if provider.casefold() != "google" or not separator or not provider_subject or not verified:
                raise ValueError("Trusted verified Google email required")
            native = []
            federated = []
            for page in self.cognito.get_paginator("list_users").paginate(
                UserPoolId=self.pool_id, Filter="email = " + json.dumps(email)
            ):
                for user in page.get("Users", []):
                    attrs = {a["Name"]: a["Value"] for a in user.get("Attributes", [])}
                    if attrs.get("email", "").lower() != email:
                        continue
                    if user.get("UserStatus") == "EXTERNAL_PROVIDER":
                        federated.append(user)
                    else:
                        native.append((user, attrs))
            if len(native) > 1 or (native and federated):
                raise ValueError("Ambiguous existing identities; account linking requires support")
            if native:
                user, attrs = native[0]
                if attrs.get("email_verified") != "true" or user.get("UserStatus") != "CONFIRMED":
                    raise ValueError("Confirm the existing email account before linking Google")
                # Google is authoritative for Gmail; verified third-party addresses
                # can outlive domain control. Never auto-link those without a
                # separate account-authenticated linking flow.
                if email.rsplit("@", 1)[-1] != "gmail.com":
                    raise ValueError("This email requires account-authenticated linking")
                self.cognito.admin_link_provider_for_user(
                    UserPoolId=self.pool_id,
                    DestinationUser={"ProviderName": "Cognito", "ProviderAttributeValue": user["Username"]},
                    SourceUser={
                        "ProviderName": "Google",
                        "ProviderAttributeName": "Cognito_Subject",
                        "ProviderAttributeValue": provider_subject,
                    },
                )
                return event
            if federated:
                raise ValueError("Existing federated identity must be resolved before linking")
            self.reserve(email)
            event.setdefault("response", {}).update(autoConfirmUser=True, autoVerifyEmail=True)
        elif source == "PreSignUp_SignUp":
            for page in self.cognito.get_paginator("list_users").paginate(
                UserPoolId=self.pool_id, Filter="email = " + json.dumps(email)
            ):
                if any(user.get("UserStatus") == "EXTERNAL_PROVIDER" for user in page.get("Users", [])):
                    raise ValueError(
                        "Use the existing Google account; separate duplicate accounts are disabled"
                    )
            self.reserve(email)
            # Native registration still requires the actual email confirmation code.
            event.setdefault("response", {}).update(autoConfirmUser=False, autoVerifyEmail=False)
        elif source.startswith("PostConfirmation_"):
            key = {"pk": "REGISTRATION", "sk": hashlib.sha256(email.encode()).hexdigest()}
            try:
                self.store.control.update_item(
                    Key=key,
                    UpdateExpression="SET #state = :active",
                    ExpressionAttributeNames={"#state": "state"},
                    ExpressionAttributeValues={":active": "active"},
                    ConditionExpression=Attr("pk").exists(),
                )
            except self.store.client.exceptions.ConditionalCheckFailedException:
                pass
        elif source.startswith("TokenGeneration_"):
            if verified:
                key = {"pk": "REGISTRATION", "sk": hashlib.sha256(email.encode()).hexdigest()}
                try:
                    self.store.control.update_item(
                        Key=key,
                        UpdateExpression="SET #state = :active REMOVE #ttl",
                        ExpressionAttributeNames={"#state": "state", "#ttl": "ttl"},
                        ExpressionAttributeValues={":active": "active"},
                        ConditionExpression=Attr("pk").exists(),
                    )
                except self.store.client.exceptions.ConditionalCheckFailedException:
                    pass
            config = event.get("request", {}).get("groupConfiguration", {})
            groups = [g for g in config.get("groupsToOverride", []) if g != "admin"]
            if "user" not in groups:
                groups.append("user")
            if verified and email == ADMIN_EMAIL:
                groups.append("admin")
            event.setdefault("response", {})["claimsOverrideDetails"] = {
                "groupOverrideDetails": {"groupsToOverride": groups}
            }
        return event


CONFIG = Config(retries={"mode": "standard", "total_max_attempts": 2}, connect_timeout=2, read_timeout=2)
_instance = None


def handler(event, context):
    global _instance
    if _instance is None:
        db = boto3.resource("dynamodb", region_name="us-east-1", config=CONFIG)
        cognito = boto3.client("cognito-idp", region_name="us-east-1", config=CONFIG)
        _instance = IdentityHooks(TenantStore(db), cognito, os.environ["USER_POOL_ID"])
    return _instance.handle(event)
