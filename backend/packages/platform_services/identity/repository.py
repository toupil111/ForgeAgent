"""PostgreSQL 本地身份存储：账号校验、随机会话和租户归属。"""

import hashlib
import re
import secrets
from typing import Any
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from platform_services.identity.models import Principal, Role
from platform_services.identity.passwords import hash_password, verify_password

_SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,61}[a-z0-9]\Z")
_EMAIL = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+\Z")
_ROLES: set[str] = {"viewer", "operator", "approver", "admin"}
_SESSION_SECONDS = 12 * 60 * 60
_DUMMY_PASSWORD_HASH = hash_password("forgeagent-dummy-password")


def _email(value: str) -> str:
    normalized = value.strip().lower()
    if len(normalized) > 254 or _EMAIL.fullmatch(normalized) is None:
        raise ValueError("Invalid email")
    return normalized


def _identity(row: Any, session_hash: str, csrf_token: str) -> Principal:
    return Principal(
        user_id=str(row["id"]),
        email=str(row["email"]),
        tenant_id=str(row["tenant_id"]),
        tenant_name=str(row["tenant_name"]),
        role=row["role"],
        csrf_token=csrf_token,
        session_hash=session_hash,
        auth_method=str(row.get("auth_method", "local")),  # type: ignore[arg-type]
    )


class PostgresIdentityStore:
    """应用只持有令牌摘要；明文随机令牌只交给登录请求的 Cookie。"""

    def __init__(self, engine: AsyncEngine) -> None:
        self.engine = engine

    async def create_tenant_admin(
        self, slug: str, name: str, email: str, password: str
    ) -> tuple[str, str]:
        """一个事务建立租户及首个管理员，避免半初始化。"""
        slug = slug.strip().lower()
        name = name.strip()
        if _SLUG.fullmatch(slug) is None or not 1 <= len(name) <= 100:
            raise ValueError("Invalid tenant slug or name")
        email = _email(email)
        password_hash = hash_password(password)
        tenant_id, user_id = str(uuid4()), str(uuid4())
        async with self.engine.begin() as connection:
            await connection.execute(
                text("INSERT INTO tenants (id, slug, name) VALUES (:id, :slug, :name)"),
                {"id": tenant_id, "slug": slug, "name": name},
            )
            await connection.execute(
                text("""INSERT INTO users (id, tenant_id, email, password_hash, role)
                        VALUES (:id, :tenant_id, :email, :password_hash, 'admin')"""),
                {
                    "id": user_id,
                    "tenant_id": tenant_id,
                    "email": email,
                    "password_hash": password_hash,
                },
            )
            # 新租户获得固定的本地演示目录；只有首个管理员得到显式授权。
            # 后续用户默认无制造数据权限，必须由管理员分配。
            await connection.execute(
                text(
                    """INSERT INTO manufacturing_factories (id, tenant_id, code, name)
                    VALUES (:id, :tenant_id, 'DEMO', '本地演示工厂')"""
                ),
                {"id": f"{tenant_id}:factory:DEMO", "tenant_id": tenant_id},
            )
            await connection.execute(
                text(
                    """INSERT INTO manufacturing_lines
                    (id, tenant_id, factory_id, code, name)
                    VALUES (:a_id, :tenant_id, :factory_id, 'A', 'A 产线'),
                           (:b_id, :tenant_id, :factory_id, 'B', 'B 产线')"""
                ),
                {
                    "a_id": f"{tenant_id}:line:A",
                    "b_id": f"{tenant_id}:line:B",
                    "tenant_id": tenant_id,
                    "factory_id": f"{tenant_id}:factory:DEMO",
                },
            )
            await connection.execute(
                text(
                    """INSERT INTO manufacturing_access_grants
                    (id, tenant_id, user_id, line_id, valid_from, valid_to, source)
                    VALUES (:a_grant, :tenant_id, :user_id, :a_line,
                            DATE '2026-01-01', DATE '2026-12-31', 'bootstrap'),
                           (:b_grant, :tenant_id, :user_id, :b_line,
                            DATE '2026-01-01', DATE '2026-12-31', 'bootstrap')"""
                ),
                {
                    "a_grant": f"{user_id}:grant:A",
                    "b_grant": f"{user_id}:grant:B",
                    "tenant_id": tenant_id,
                    "user_id": user_id,
                    "a_line": f"{tenant_id}:line:A",
                    "b_line": f"{tenant_id}:line:B",
                },
            )
        return tenant_id, user_id

    async def create_user(self, tenant_id: str, email: str, password: str, role: Role) -> str:
        """本地管理脚本或测试的显式创建操作；HTTP 不暴露自助提权。"""
        if role not in _ROLES:
            raise ValueError("Invalid role")
        user_id = str(uuid4())
        async with self.engine.begin() as connection:
            await connection.execute(
                text("""INSERT INTO users (id, tenant_id, email, password_hash, role)
                        VALUES (:id, :tenant_id, :email, :password_hash, :role)"""),
                {
                    "id": user_id,
                    "tenant_id": tenant_id,
                    "email": _email(email),
                    "password_hash": hash_password(password),
                    "role": role,
                },
            )
        return user_id

    async def login(self, email: str, password: str) -> tuple[str, Principal] | None:
        """不区分未知账号和错误密码；每种失败都执行同成本 KDF。"""
        try:
            normalized = _email(email)
        except ValueError:
            normalized = ""
        async with self.engine.connect() as connection:
            row = (
                (
                    await connection.execute(
                        text("""SELECT u.id, u.email, u.tenant_id, u.role, u.active,
                               u.password_hash, t.name AS tenant_name
                               FROM users u JOIN tenants t ON t.id = u.tenant_id
                               WHERE u.email = :email AND u.auth_source='local'"""),
                        {"email": normalized},
                    )
                )
                .mappings()
                .first()
            )
        password_hash = str(row["password_hash"]) if row is not None else _DUMMY_PASSWORD_HASH
        valid = verify_password(password, password_hash)
        if row is None or not row["active"] or not valid:
            return None

        token = secrets.token_urlsafe(32)
        token_hash = hashlib.sha256(token.encode("ascii")).hexdigest()
        csrf_token = secrets.token_urlsafe(32)
        async with self.engine.begin() as connection:
            # Recheck activity under the INSERT so a disabled user cannot log in
            # using a row read just before deactivation.
            inserted = await connection.execute(
                text("""INSERT INTO auth_sessions
                        (token_hash, user_id, csrf_token, expires_at, auth_method)
                        SELECT :token_hash, u.id, :csrf_token,
                               now() + (:seconds * interval '1 second'), 'local'
                        FROM users u WHERE u.id = :user_id AND u.active
                        RETURNING token_hash"""),
                {
                    "token_hash": token_hash,
                    "csrf_token": csrf_token,
                    "seconds": _SESSION_SECONDS,
                    "user_id": row["id"],
                },
            )
            if inserted.first() is None:
                return None
        return token, _identity(row, token_hash, csrf_token)

    async def create_oidc_state(
        self, state: str, nonce: str, code_verifier: str, *, seconds: int = 600
    ) -> None:
        state_hash = hashlib.sha256(state.encode("ascii")).hexdigest()
        async with self.engine.begin() as connection:
            await connection.execute(
                text("DELETE FROM oidc_login_states WHERE expires_at <= now()"),
            )
            await connection.execute(
                text(
                    """INSERT INTO oidc_login_states
                    (state_hash, nonce, code_verifier, expires_at)
                    VALUES (:state_hash, :nonce, :code_verifier,
                            now() + (:seconds * interval '1 second'))"""
                ),
                {
                    "state_hash": state_hash,
                    "nonce": nonce,
                    "code_verifier": code_verifier,
                    "seconds": seconds,
                },
            )

    async def consume_oidc_state(self, state: str) -> tuple[str, str] | None:
        if not state or len(state) > 256:
            return None
        state_hash = hashlib.sha256(state.encode("ascii", errors="ignore")).hexdigest()
        async with self.engine.begin() as connection:
            row = (
                (
                    await connection.execute(
                        text(
                            """DELETE FROM oidc_login_states
                            WHERE state_hash=:state_hash AND expires_at > now()
                            RETURNING nonce, code_verifier"""
                        ),
                        {"state_hash": state_hash},
                    )
                )
                .mappings()
                .first()
            )
        return (str(row["nonce"]), str(row["code_verifier"])) if row is not None else None

    async def login_oidc(
        self,
        *,
        tenant_slug: str,
        issuer: str,
        subject: str,
        email: str,
        role: Role,
        session_seconds: int,
    ) -> tuple[str, Principal]:
        """Create or synchronize one external identity without email-based account linking."""
        normalized_email = _email(email)
        if role not in _ROLES or not issuer or not subject:
            raise ValueError("Invalid OIDC identity")
        token = secrets.token_urlsafe(32)
        token_hash = hashlib.sha256(token.encode("ascii")).hexdigest()
        csrf_token = secrets.token_urlsafe(32)
        async with self.engine.begin() as connection:
            tenant = (
                (
                    await connection.execute(
                        text("SELECT id, name FROM tenants WHERE slug=:slug"),
                        {"slug": tenant_slug},
                    )
                )
                .mappings()
                .first()
            )
            if tenant is None:
                raise LookupError("OIDC tenant is unavailable")
            row = (
                (
                    await connection.execute(
                        text(
                            """SELECT id, tenant_id, email, role, active
                            FROM users WHERE auth_source='oidc'
                              AND external_issuer=:issuer AND external_subject=:subject
                            FOR UPDATE"""
                        ),
                        {"issuer": issuer, "subject": subject},
                    )
                )
                .mappings()
                .first()
            )
            if row is None:
                collision = (
                    await connection.execute(
                        text("SELECT 1 FROM users WHERE email=:email"),
                        {"email": normalized_email},
                    )
                ).first()
                if collision is not None:
                    raise ValueError("OIDC email is already assigned")
                user_id = str(uuid4())
                row = (
                    (
                        await connection.execute(
                            text(
                                """INSERT INTO users
                                (id, tenant_id, email, password_hash, role, auth_source,
                                 external_issuer, external_subject, last_identity_sync_at)
                                VALUES (:id, :tenant_id, :email, :password_hash, :role, 'oidc',
                                        :issuer, :subject, now())
                                RETURNING id, tenant_id, email, role, active"""
                            ),
                            {
                                "id": user_id,
                                "tenant_id": tenant["id"],
                                "email": normalized_email,
                                "password_hash": hash_password(secrets.token_urlsafe(48)),
                                "role": role,
                                "issuer": issuer,
                                "subject": subject,
                            },
                        )
                    )
                    .mappings()
                    .one()
                )
            else:
                if str(row["tenant_id"]) != str(tenant["id"]):
                    raise PermissionError("OIDC identity belongs to another tenant")
                if not row["active"]:
                    raise PermissionError("OIDC account is disabled")
                collision = (
                    await connection.execute(
                        text("SELECT 1 FROM users WHERE email=:email AND id<>:id"),
                        {"email": normalized_email, "id": row["id"]},
                    )
                ).first()
                if collision is not None:
                    raise ValueError("OIDC email is already assigned")
                changed = str(row["email"]) != normalized_email or str(row["role"]) != role
                await connection.execute(
                    text(
                        """UPDATE users SET email=:email, role=:role, last_identity_sync_at=now()
                        WHERE id=:id"""
                    ),
                    {"email": normalized_email, "role": role, "id": row["id"]},
                )
                if changed:
                    await connection.execute(
                        text("DELETE FROM auth_sessions WHERE user_id=:user_id"),
                        {"user_id": row["id"]},
                    )
            await connection.execute(
                text(
                    """INSERT INTO auth_sessions
                    (token_hash, user_id, csrf_token, expires_at, auth_method)
                    VALUES (:token_hash, :user_id, :csrf_token,
                            now() + (:seconds * interval '1 second'), 'oidc')"""
                ),
                {
                    "token_hash": token_hash,
                    "user_id": row["id"],
                    "csrf_token": csrf_token,
                    "seconds": session_seconds,
                },
            )
            identity = {
                "id": row["id"],
                "email": normalized_email,
                "tenant_id": tenant["id"],
                "tenant_name": tenant["name"],
                "role": role,
                "auth_method": "oidc",
            }
        return token, _identity(identity, token_hash, csrf_token)

    async def list_users(self, tenant_id: str) -> list[dict[str, object]]:
        async with self.engine.connect() as connection:
            rows = (
                (
                    await connection.execute(
                        text(
                            """SELECT id, email, role, active, auth_source,
                                      last_identity_sync_at, created_at
                            FROM users WHERE tenant_id=:tenant_id
                            ORDER BY email, id"""
                        ),
                        {"tenant_id": tenant_id},
                    )
                )
                .mappings()
                .all()
            )
        return [dict(item) for item in rows]

    async def update_user(
        self,
        tenant_id: str,
        user_id: str,
        *,
        role: Role,
        active: bool,
        actor: str | None = None,
    ) -> dict[str, object] | None:
        if role not in _ROLES:
            raise ValueError("Invalid role")
        async with self.engine.begin() as connection:
            current = (
                (
                    await connection.execute(
                        text(
                            """SELECT id, role, active FROM users
                            WHERE id=:id AND tenant_id=:tenant_id FOR UPDATE"""
                        ),
                        {"id": user_id, "tenant_id": tenant_id},
                    )
                )
                .mappings()
                .first()
            )
            if current is None:
                return None
            removes_admin = (
                current["active"] and current["role"] == "admin" and (not active or role != "admin")
            )
            if removes_admin:
                await connection.execute(
                    text(
                        """SELECT id FROM users
                        WHERE tenant_id=:tenant_id AND active AND role='admin' FOR UPDATE"""
                    ),
                    {"tenant_id": tenant_id},
                )
                admins: int = (
                    await connection.execute(
                        text(
                            """SELECT count(*) FROM users
                            WHERE tenant_id=:tenant_id AND active AND role='admin'"""
                        ),
                        {"tenant_id": tenant_id},
                    )
                ).scalar_one()
                if admins <= 1:
                    raise ValueError("Tenant must retain an active admin")
            row = (
                (
                    await connection.execute(
                        text(
                            """UPDATE users SET role=:role, active=:active
                            WHERE id=:id AND tenant_id=:tenant_id
                            RETURNING id, email, role, active, auth_source,
                                      last_identity_sync_at, created_at"""
                        ),
                        {"role": role, "active": active, "id": user_id, "tenant_id": tenant_id},
                    )
                )
                .mappings()
                .one()
            )
            await connection.execute(
                text("DELETE FROM auth_sessions WHERE user_id=:user_id"), {"user_id": user_id}
            )
            if actor is not None and (current["role"] != role or current["active"] != active):
                await connection.execute(
                    text(
                        """SELECT forgeagent_append_governance_audit(
                        :tenant,'account_lifecycle_updated',:actor,'user',:user,
                        jsonb_build_object('old_role',:old_role,'new_role',:new_role,
                                           'old_active',:old_active,'new_active',:new_active))"""
                    ),
                    {
                        "tenant": tenant_id,
                        "actor": actor,
                        "user": user_id,
                        "old_role": current["role"],
                        "new_role": role,
                        "old_active": current["active"],
                        "new_active": active,
                    },
                )
        return dict(row)

    async def resolve_session(self, token: str | None) -> Principal | None:
        if not token or len(token) > 128 or re.fullmatch(r"[A-Za-z0-9_-]+", token) is None:
            return None
        token_hash = hashlib.sha256(token.encode("ascii")).hexdigest()
        async with self.engine.connect() as connection:
            row = await self._active_session(connection, token_hash)
        return _identity(row, token_hash, str(row["csrf_token"])) if row is not None else None

    async def session_is_active(self, session_hash: str) -> bool:
        if len(session_hash) != 64:
            return False
        async with self.engine.connect() as connection:
            return await self._active_session(connection, session_hash) is not None

    async def revoke_session(self, session_hash: str) -> None:
        async with self.engine.begin() as connection:
            await connection.execute(
                text("DELETE FROM auth_sessions WHERE token_hash = :token_hash"),
                {"token_hash": session_hash},
            )

    @staticmethod
    async def _active_session(connection: AsyncConnection, session_hash: str) -> Any | None:
        row = await connection.execute(
            text("""SELECT u.id, u.email, u.tenant_id, u.role, t.name AS tenant_name,
                   s.csrf_token, s.auth_method FROM auth_sessions s
                   JOIN users u ON u.id = s.user_id
                   JOIN tenants t ON t.id = u.tenant_id
                   WHERE s.token_hash = :token_hash AND s.expires_at > now() AND u.active"""),
            {"token_hash": session_hash},
        )
        return row.mappings().first()
