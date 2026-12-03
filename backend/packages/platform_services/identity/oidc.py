"""Deployment-fixed OIDC client; tokens never leave the callback transaction."""

import secrets
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, cast

from authlib.common.security import generate_token
from authlib.integrations.starlette_client import OAuth
from shared_kernel.config import Settings

from platform_services.identity.models import Role


@dataclass(frozen=True, slots=True)
class OidcConfig:
    discovery_url: str
    client_id: str
    client_secret: str
    redirect_uri: str
    tenant_slug: str
    groups_claim: str
    admin_group: str | None
    approver_group: str | None
    operator_group: str | None
    session_seconds: int

    @classmethod
    def from_settings(cls, settings: Settings) -> "OidcConfig | None":
        if settings.identity_mode == "local":
            return None
        required = {
            "OIDC_DISCOVERY_URL": settings.oidc_discovery_url,
            "OIDC_CLIENT_ID": settings.oidc_client_id,
            "OIDC_CLIENT_SECRET": settings.oidc_client_secret,
            "OIDC_REDIRECT_URI": settings.oidc_redirect_uri,
            "OIDC_TENANT_SLUG": settings.oidc_tenant_slug,
        }
        missing = [name for name, value in required.items() if not value]
        if missing:
            raise ValueError(f"OIDC configuration is incomplete: {', '.join(missing)}")
        return cls(
            discovery_url=str(settings.oidc_discovery_url),
            client_id=str(settings.oidc_client_id),
            client_secret=str(settings.oidc_client_secret),
            redirect_uri=str(settings.oidc_redirect_uri),
            tenant_slug=str(settings.oidc_tenant_slug),
            groups_claim=settings.oidc_groups_claim,
            admin_group=settings.oidc_admin_group,
            approver_group=settings.oidc_approver_group,
            operator_group=settings.oidc_operator_group,
            session_seconds=settings.oidc_session_seconds,
        )


@dataclass(frozen=True, slots=True)
class OidcAuthorization:
    url: str
    state: str
    nonce: str
    code_verifier: str


@dataclass(frozen=True, slots=True)
class VerifiedOidcIdentity:
    issuer: str
    subject: str
    email: str
    role: Role


class OidcClient:
    def __init__(self, config: OidcConfig) -> None:
        self.config = config
        registry = OAuth()
        registry.register(
            "enterprise",
            client_id=config.client_id,
            client_secret=config.client_secret,
            server_metadata_url=config.discovery_url,
            client_kwargs={
                "scope": "openid email profile",
                "code_challenge_method": "S256",
            },
        )
        # Authlib's published typing leaves create_client untyped. Narrow only
        # this dependency boundary so strict checking remains active elsewhere.
        create_client = cast(Callable[[str], Any], registry.create_client)
        client = create_client("enterprise")
        if client is None:
            raise RuntimeError("OIDC client could not be created")
        self.client = client

    async def authorization(self) -> OidcAuthorization:
        state = secrets.token_urlsafe(32)
        nonce = generate_token(32)
        verifier = generate_token(64)
        result = await self.client.create_authorization_url(
            self.config.redirect_uri,
            state=state,
            nonce=nonce,
            code_verifier=verifier,
        )
        return OidcAuthorization(str(result["url"]), state, nonce, verifier)

    async def verify_callback(
        self, *, code: str, nonce: str, code_verifier: str
    ) -> VerifiedOidcIdentity:
        token = await self.client.fetch_access_token(
            redirect_uri=self.config.redirect_uri,
            code=code,
            code_verifier=code_verifier,
        )
        claims = await self.client.parse_id_token(token, nonce=nonce)
        if claims is None:
            raise ValueError("OIDC ID token is missing")
        return self._identity(dict(claims))

    def _identity(self, claims: dict[str, Any]) -> VerifiedOidcIdentity:
        issuer = claims.get("iss")
        subject = claims.get("sub")
        email = claims.get("email")
        verified = claims.get("email_verified")
        if not all(isinstance(item, str) and item for item in (issuer, subject, email)):
            raise ValueError("OIDC identity claims are incomplete")
        if verified is not True:
            raise ValueError("OIDC email is not verified")
        raw_groups = claims.get(self.config.groups_claim, [])
        if not isinstance(raw_groups, list) or not all(
            isinstance(item, str) for item in raw_groups
        ):
            raise ValueError("OIDC groups claim must be a string array")
        groups = set(raw_groups)
        role: Role = "viewer"
        if self.config.operator_group and self.config.operator_group in groups:
            role = "operator"
        if self.config.approver_group and self.config.approver_group in groups:
            role = "approver"
        if self.config.admin_group and self.config.admin_group in groups:
            role = "admin"
        return VerifiedOidcIdentity(str(issuer), str(subject), str(email), role)
