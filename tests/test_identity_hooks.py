from unittest.mock import Mock

import pytest
from auth_triggers import IdentityHooks

from copilot.identity import ADMIN_EMAIL


def event(source, email="new@gmail.com", verified=False, username="native"):
    return {
        "userPoolId": "pool",
        "userName": username,
        "triggerSource": source,
        "request": {"userAttributes": {"email": email, "email_verified": "true" if verified else "false"}},
        "response": {},
    }


def test_native_registration_requires_real_email_confirmation(store):
    cognito = Mock()
    cognito.get_paginator.return_value.paginate.return_value = []
    hook = IdentityHooks(store, cognito, "pool")
    result = hook.handle(event("PreSignUp_SignUp"))
    assert result["response"]["autoConfirmUser"] is False
    assert result["response"]["autoVerifyEmail"] is False
    for i in range(9):
        hook.handle(event("PreSignUp_SignUp", email=f"u{i}@example.invalid"))
    with pytest.raises(store.client.exceptions.TransactionCanceledException):
        hook.handle(event("PreSignUp_SignUp", email="overflow@example.invalid"))


def test_google_link_requires_both_trusted_provider_and_verified_native_email(store):
    cognito = Mock()
    cognito.get_paginator.return_value.paginate.return_value = [
        {
            "Users": [
                {
                    "Username": "native",
                    "UserStatus": "CONFIRMED",
                    "Attributes": [
                        {"Name": "email_verified", "Value": "true"},
                        {"Name": "email", "Value": "new@gmail.com"},
                    ],
                }
            ]
        }
    ]
    hook = IdentityHooks(store, cognito, "pool")
    hook.handle(event("PreSignUp_ExternalProvider", verified=True, username="Google_12345"))
    assert (
        cognito.admin_link_provider_for_user.call_args.kwargs["DestinationUser"]["ProviderAttributeValue"]
        == "native"
    )
    for username, verified in [("Google_12345", False), ("Other_12345", True)]:
        with pytest.raises(ValueError):
            hook.handle(event("PreSignUp_ExternalProvider", verified=verified, username=username))
    assert cognito.admin_link_provider_for_user.call_count == 1


def test_unverified_native_account_is_never_linked(store):
    cognito = Mock()
    cognito.get_paginator.return_value.paginate.return_value = [
        {
            "Users": [
                {
                    "Username": "native",
                    "UserStatus": "UNCONFIRMED",
                    "Attributes": [
                        {"Name": "email_verified", "Value": "false"},
                        {"Name": "email", "Value": "new@gmail.com"},
                    ],
                }
            ]
        }
    ]
    with pytest.raises(ValueError, match="Confirm the existing"):
        IdentityHooks(store, cognito, "pool").handle(
            event("PreSignUp_ExternalProvider", verified=True, username="Google_12345")
        )
    cognito.admin_link_provider_for_user.assert_not_called()


def test_admin_claim_cannot_be_self_asserted_or_kept_after_email_changes(store):
    hook = IdentityHooks(store, Mock(), "pool")
    for email, verified, admin in [
        (ADMIN_EMAIL, True, True),
        (ADMIN_EMAIL, False, False),
        ("other@example.invalid", True, False),
    ]:
        value = event("TokenGeneration_Authentication", email, verified)
        value["request"]["groupConfiguration"] = {"groupsToOverride": ["admin", "user"]}
        result = hook.handle(value)
        groups = result["response"]["claimsOverrideDetails"]["groupOverrideDetails"]["groupsToOverride"]
        assert ("admin" in groups) == admin and "user" in groups


def test_other_pool_cannot_use_hook_privileges(store):
    value = event("PreSignUp_SignUp")
    value["userPoolId"] = "foreign-pool"
    with pytest.raises(ValueError):
        IdentityHooks(store, Mock(), "pool").handle(value)


def test_different_verified_email_is_never_linked(store):
    cognito = Mock()
    cognito.get_paginator.return_value.paginate.return_value = [
        {
            "Users": [
                {
                    "Username": "other-native",
                    "UserStatus": "CONFIRMED",
                    "Attributes": [
                        {"Name": "email", "Value": "other@example.invalid"},
                        {"Name": "email_verified", "Value": "true"},
                    ],
                }
            ]
        }
    ]
    result = IdentityHooks(store, cognito, "pool").handle(
        event("PreSignUp_ExternalProvider", verified=True, username="Google_12345")
    )
    cognito.admin_link_provider_for_user.assert_not_called()
    assert result["response"]["autoVerifyEmail"] is True


def test_multiple_matching_identities_fail_closed(store):
    cognito = Mock()
    record = {
        "Username": "native",
        "UserStatus": "CONFIRMED",
        "Attributes": [
            {"Name": "email", "Value": "new@gmail.com"},
            {"Name": "email_verified", "Value": "true"},
        ],
    }
    cognito.get_paginator.return_value.paginate.return_value = [
        {"Users": [record, {**record, "Username": "another-native"}]}
    ]
    with pytest.raises(ValueError, match="Ambiguous"):
        IdentityHooks(store, cognito, "pool").handle(
            event("PreSignUp_ExternalProvider", verified=True, username="Google_12345")
        )
    cognito.admin_link_provider_for_user.assert_not_called()


def test_verified_third_party_google_email_is_not_enough_to_link(store):
    cognito = Mock()
    cognito.get_paginator.return_value.paginate.return_value = [
        {
            "Users": [
                {
                    "Username": "native",
                    "UserStatus": "CONFIRMED",
                    "Attributes": [
                        {"Name": "email", "Value": "native@company.invalid"},
                        {"Name": "email_verified", "Value": "true"},
                    ],
                }
            ]
        }
    ]
    with pytest.raises(ValueError, match="account-authenticated linking"):
        IdentityHooks(store, cognito, "pool").handle(
            event(
                "PreSignUp_ExternalProvider",
                email="native@company.invalid",
                verified=True,
                username="Google_12345",
            )
        )
    cognito.admin_link_provider_for_user.assert_not_called()


def test_native_registration_cannot_duplicate_existing_google_identity(store):
    cognito = Mock()
    cognito.get_paginator.return_value.paginate.return_value = [
        {"Users": [{"UserStatus": "EXTERNAL_PROVIDER"}]}
    ]
    with pytest.raises(ValueError, match="duplicate accounts are disabled"):
        IdentityHooks(store, cognito, "pool").handle(event("PreSignUp_SignUp"))


def test_case_insensitive_pool_google_prefix_is_supported_without_trusting_other_providers(store):
    cognito = Mock()
    cognito.get_paginator.return_value.paginate.return_value = [
        {
            "Users": [
                {
                    "Username": "native",
                    "UserStatus": "CONFIRMED",
                    "Attributes": [
                        {"Name": "email", "Value": "new@gmail.com"},
                        {"Name": "email_verified", "Value": "true"},
                    ],
                }
            ]
        }
    ]
    hook = IdentityHooks(store, cognito, "pool")
    hook.handle(event("PreSignUp_ExternalProvider", verified=True, username="google_12345"))
    args = cognito.admin_link_provider_for_user.call_args.kwargs
    assert args["SourceUser"] == {
        "ProviderName": "Google",
        "ProviderAttributeName": "Cognito_Subject",
        "ProviderAttributeValue": "12345",
    }
    for username in ["google_", "other_12345", "google"]:
        with pytest.raises(ValueError):
            hook.handle(event("PreSignUp_ExternalProvider", verified=True, username=username))
    assert cognito.admin_link_provider_for_user.call_count == 1
