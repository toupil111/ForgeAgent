"""服务端校验后才能构造的请求主体。"""

from dataclasses import dataclass
from typing import Literal

Role = Literal["viewer", "operator", "approver", "admin"]
AuthMethod = Literal["local", "oidc"]


@dataclass(frozen=True, slots=True)
class Principal:
    user_id: str
    email: str
    tenant_id: str
    tenant_name: str
    role: Role
    csrf_token: str
    # 仅用于撤销和长连接重验，不序列化到 HTTP 响应。
    session_hash: str
    auth_method: AuthMethod = "local"
