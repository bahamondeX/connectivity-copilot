import copy
import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("google_release", Path("scripts/enable_google.py"))
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)


def templates():
    before = {
        "Resources": {
            "UserPool": {"Type": "AWS::Cognito::UserPool", "Properties": {"DeletionProtection": "ACTIVE"}},
            "WebClient": {
                "Type": "AWS::Cognito::UserPoolClient",
                "Properties": {"SupportedIdentityProviders": ["COGNITO"], "WriteAttributes": ["email"]},
            },
        }
    }
    after = copy.deepcopy(before)
    after["Resources"]["WebClient"]["Properties"]["SupportedIdentityProviders"] = ["COGNITO", "Google"]
    after["Resources"]["GoogleProvider"] = {
        "Type": "AWS::Cognito::UserPoolIdentityProvider",
        "Properties": {
            "UserPoolId": {"Ref": "UserPool"},
            "ProviderName": "Google",
            "ProviderType": "Google",
            "AttributeMapping": {"email": "email", "email_verified": "email_verified"},
            "ProviderDetails": {
                "client_id": "{{resolve:secretsmanager:connectivity-copilot/google-oauth:SecretString:client_id}}",
                "client_secret": "{{resolve:secretsmanager:connectivity-copilot/google-oauth:SecretString:client_secret}}",
                "authorize_scopes": "openid email profile",
            },
        },
    }
    return before, after


def test_only_google_addition_and_existing_client_provider_list_are_permitted():
    before, after = templates()
    release.validate(before, after)
    for resource in ["UserPool", "WebClient"]:
        bad = copy.deepcopy(after)
        bad["Resources"][resource]["Properties"]["Unexpected"] = True
        with pytest.raises(ValueError):
            release.validate(before, bad)
    bad = copy.deepcopy(after)
    del bad["Resources"]["UserPool"]
    with pytest.raises(ValueError):
        release.validate(before, bad)


def test_plaintext_credential_and_other_pool_cannot_enter_the_plan():
    before, after = templates()
    for field, value in [
        ("client_secret", "opaque-test-value"),
        ("authorize_scopes", "openid email profile https://www.googleapis.com/auth/cloud-platform"),
    ]:
        bad = copy.deepcopy(after)
        bad["Resources"]["GoogleProvider"]["Properties"]["ProviderDetails"][field] = value
        with pytest.raises(AssertionError):
            release.validate(before, bad)
    after["Resources"]["GoogleProvider"]["Properties"]["UserPoolId"] = "another-pool"
    with pytest.raises(AssertionError):
        release.validate(before, after)
