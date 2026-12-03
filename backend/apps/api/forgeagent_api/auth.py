"""本地身份 HTTP 边界；主体只来自服务端校验的 Cookie 会话。"""

import hmac
from collections.abc import Callable, Coroutine
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import RedirectResponse
from platform_services.identity import (
    LoginRateLimitUnavailable,
    OidcClient,
    OidcConfig,
    RedisLoginRateLimiter,
)
from platform_services.identity.models import Principal, Role
from platform_services.identity.repository import PostgresIdentityStore
from pydantic import BaseModel, Field

from forgeagent_api.config import get_settings

router = APIRouter(prefix="/auth", tags=["auth"])
COOKIE_NAME = "forgeagent_session"
OIDC_STATE_COOKIE_NAME = "forgeagent_oidc_state"
SESSION_SECONDS = 12 * 60 * 60
OIDC_STATE_SECONDS = 10 * 60


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=1024)


class IdentityResponse(BaseModel):
    user_id: str
    email: str
    tenant_id: str
    tenant_name: str
    role: Role
    csrf_token: str
    auth_method: str


class AuthCapabilitiesResponse(BaseModel):
    mode: str
    local_login: bool
    oidc_login: bool


def _store(request: Request) -> PostgresIdentityStore:
    return request.app.state.identity_store  # type: ignore[no-any-return]


def _rate_limiter(request: Request) -> RedisLoginRateLimiter | None:
    # 小型路由契约测试可以不装配 Redis；正式 create_app 始终注入限流器。
    limiter = getattr(request.app.state, "login_rate_limiter", None)
    return limiter if isinstance(limiter, RedisLoginRateLimiter) else limiter


def _login_subject(request: Request, email: str) -> str:
    client_address = request.client.host if request.client is not None else "unknown"
    return RedisLoginRateLimiter.subject(email, client_address)


def _rate_limit_error(retry_after: int) -> HTTPException:
    return HTTPException(
        status_code=429,
        detail="Too many login attempts",
        headers={"Retry-After": str(max(retry_after, 1))},
    )


def _response(principal: Principal) -> IdentityResponse:
    return IdentityResponse(
        user_id=principal.user_id,
        email=principal.email,
        tenant_id=principal.tenant_id,
        tenant_name=principal.tenant_name,
        role=principal.role,
        csrf_token=principal.csrf_token,
        auth_method=principal.auth_method,
    )


def _set_session_cookie(response: Response, token: str, *, max_age: int) -> None:
    response.set_cookie(
        key=COOKIE_NAME,
        value=token,
        max_age=max_age,
        httponly=True,
        secure=get_settings().app_env != "local",
        samesite="strict",
        path="/",
    )


def _oidc(request: Request) -> tuple[OidcConfig, OidcClient]:
    config = getattr(request.app.state, "oidc_config", None)
    client = getattr(request.app.state, "oidc_client", None)
    if not isinstance(config, OidcConfig) or not isinstance(client, OidcClient):
        raise HTTPException(status_code=404, detail="Enterprise login is not configured")
    return config, client


@router.get("/capabilities", response_model=AuthCapabilitiesResponse)
async def capabilities() -> AuthCapabilitiesResponse:
    mode = get_settings().identity_mode
    return AuthCapabilitiesResponse(
        mode=mode,
        local_login=mode in {"local", "hybrid"},
        oidc_login=mode in {"hybrid", "oidc"},
    )


async def current_principal(request: Request) -> Principal:
    """缺失、过期、撤销和停用账号统一拒绝，路由不接受自报身份 Header。"""
    principal = await _store(request).resolve_session(request.cookies.get(COOKIE_NAME))
    if principal is None:
        raise HTTPException(status_code=401, detail="Authentication required")
    return principal


def require_role(*roles: Role) -> Callable[..., Coroutine[Any, Any, Principal]]:
    """角色由数据库主体决定；同租户资源权限仍需由调用方按租户查询。"""

    async def check(principal: Principal = Depends(current_principal)) -> Principal:
        check_role(principal, *roles)
        return principal

    return check


def check_role(principal: Principal, *roles: Role) -> None:
    """资源型写接口先确定对象在租户内可见，再调用此检查角色。"""
    if principal.role not in roles:
        raise HTTPException(status_code=403, detail="Insufficient role")


def require_csrf(request: Request, principal: Principal) -> None:
    """Cookie 请求的写操作需回传登录后取得的不可猜测 CSRF Token。"""
    supplied = request.headers.get("X-CSRF-Token", "")
    if not supplied or not hmac.compare_digest(supplied, principal.csrf_token):
        raise HTTPException(status_code=403, detail="Invalid CSRF token")


async def session_is_active(request: Request, principal: Principal) -> bool:
    """SSE 每轮读取前可重验，登出或禁用账户后停止输出。"""
    return await _store(request).session_is_active(principal.session_hash)


@router.post("/login", response_model=IdentityResponse)
async def login(body: LoginRequest, request: Request, response: Response) -> IdentityResponse:
    if get_settings().identity_mode == "oidc":
        raise HTTPException(status_code=404, detail="Local login is disabled")
    limiter = _rate_limiter(request)
    subject = _login_subject(request, body.email)
    try:
        if limiter is not None:
            decision = await limiter.check(subject)
            if decision.blocked:
                raise _rate_limit_error(decision.retry_after_seconds)
        result = await _store(request).login(body.email, body.password)
    except LoginRateLimitUnavailable as exc:
        raise HTTPException(
            status_code=503, detail="Authentication protection unavailable"
        ) from exc
    if result is None:
        try:
            if limiter is not None:
                decision = await limiter.record_failure(subject)
                if decision.blocked:
                    raise _rate_limit_error(decision.retry_after_seconds)
        except LoginRateLimitUnavailable as exc:
            raise HTTPException(
                status_code=503, detail="Authentication protection unavailable"
            ) from exc
        raise HTTPException(status_code=401, detail="Invalid credentials")
    token, principal = result
    try:
        if limiter is not None:
            await limiter.clear(subject)
    except LoginRateLimitUnavailable as exc:
        raise HTTPException(
            status_code=503, detail="Authentication protection unavailable"
        ) from exc
    _set_session_cookie(response, token, max_age=SESSION_SECONDS)
    response.headers["Cache-Control"] = "no-store"
    return _response(principal)


@router.get("/oidc/login")
async def oidc_login(request: Request) -> RedirectResponse:
    _, client = _oidc(request)
    try:
        authorization = await client.authorization()
        await _store(request).create_oidc_state(
            authorization.state, authorization.nonce, authorization.code_verifier
        )
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Enterprise identity is unavailable") from exc
    response = RedirectResponse(authorization.url, status_code=302)
    # 数据库一次性 state 防重放；浏览器 Cookie 绑定登录发起者，防登录 CSRF/会话置换。
    # OIDC 回调是跨站顶层导航，因此这里必须使用 Lax，而不能沿用会话 Cookie 的 Strict。
    response.set_cookie(
        key=OIDC_STATE_COOKIE_NAME,
        value=authorization.state,
        max_age=OIDC_STATE_SECONDS,
        httponly=True,
        secure=get_settings().app_env != "local",
        samesite="lax",
        path="/auth/oidc/callback",
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@router.get("/oidc/callback")
async def oidc_callback(
    request: Request,
    state: str = Query(min_length=16, max_length=256),
    code: str = Query(min_length=1, max_length=4096),
) -> RedirectResponse:
    config, client = _oidc(request)
    browser_state = request.cookies.get(OIDC_STATE_COOKIE_NAME, "")
    if not browser_state or not hmac.compare_digest(browser_state, state):
        raise HTTPException(status_code=401, detail="Enterprise login state is invalid")
    saved = await _store(request).consume_oidc_state(state)
    if saved is None:
        raise HTTPException(status_code=401, detail="Enterprise login state is invalid")
    nonce, verifier = saved
    try:
        identity = await client.verify_callback(code=code, nonce=nonce, code_verifier=verifier)
        token, principal = await _store(request).login_oidc(
            tenant_slug=config.tenant_slug,
            issuer=identity.issuer,
            subject=identity.subject,
            email=identity.email,
            role=identity.role,
            session_seconds=config.session_seconds,
        )
    except (LookupError, PermissionError, ValueError) as exc:
        raise HTTPException(
            status_code=401, detail="Enterprise identity is not authorized"
        ) from exc
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Enterprise identity is unavailable") from exc
    response = RedirectResponse(url="/", status_code=303)
    response.delete_cookie(
        key=OIDC_STATE_COOKIE_NAME,
        path="/auth/oidc/callback",
        samesite="lax",
    )
    _set_session_cookie(response, token, max_age=config.session_seconds)
    response.headers["Cache-Control"] = "no-store"
    assert principal.auth_method == "oidc"
    return response


@router.get("/me", response_model=IdentityResponse)
async def me(
    response: Response, principal: Principal = Depends(current_principal)
) -> IdentityResponse:
    response.headers["Cache-Control"] = "no-store"
    return _response(principal)


@router.post("/logout", status_code=204)
async def logout(
    request: Request, response: Response, principal: Principal = Depends(current_principal)
) -> None:
    require_csrf(request, principal)
    await _store(request).revoke_session(principal.session_hash)
    response.delete_cookie(key=COOKIE_NAME, path="/", samesite="strict")
    response.headers["Cache-Control"] = "no-store"


__all__ = [
    "Principal",
    "router",
    "current_principal",
    "require_role",
    "check_role",
    "require_csrf",
    "session_is_active",
]
