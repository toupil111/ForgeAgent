"""OIDC claims and deployment mapping are validated without a real identity provider."""

import pytest
from platform_services.identity.oidc import OidcClient, OidcConfig


def client() -> OidcClient:
    return OidcClient(
        OidcConfig(
            discovery_url="https://identity.example.test/.well-known/openid-configuration",
            client_id="forgeagent",
            client_secret="test-only-secret",
            redirect_uri="https://forgeagent.example.test/auth/oidc/callback",
            tenant_slug="tenant-a",
            groups_claim="groups",
            admin_group="forgeagent-admins",
            approver_group="forgeagent-approvers",
            operator_group="forgeagent-operators",
            session_seconds=3600,
        )
    )


@pytest.mark.parametrize(
    ("groups", "role"),
    [
        ([], "viewer"),
        (["forgeagent-operators"], "operator"),
        (["forgeagent-approvers"], "approver"),
        (["forgeagent-admins", "forgeagent-operators"], "admin"),
    ],
)
def test_group_mapping_is_allowlisted_and_least_privilege(groups: list[str], role: str) -> None:
    identity = client()._identity(
        {
            "iss": "https://identity.example.test",
            "sub": "subject-1",
            "email": "person@example.test",
            "email_verified": True,
            "groups": groups,
        }
    )
    assert identity.role == role


@pytest.mark.parametrize(
    "claims",
    [
        {"sub": "subject", "email": "person@example.test", "email_verified": True},
        {
            "iss": "https://identity.example.test",
            "sub": "subject",
            "email": "person@example.test",
            "email_verified": False,
        },
        {
            "iss": "https://identity.example.test",
            "sub": "subject",
            "email": "person@example.test",
            "email_verified": True,
            "groups": "forgeagent-admins",
        },
    ],
)
def test_incomplete_unverified_or_malformed_claims_fail(claims: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        client()._identity(claims)
