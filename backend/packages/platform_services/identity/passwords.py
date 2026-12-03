"""本地账户的 scrypt 密码派生；存储值包含参数和随机盐。"""

import base64
import hashlib
import hmac
import secrets

_N = 1 << 14
_R = 8
_P = 1
_KEY_LENGTH = 32


def _encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def hash_password(password: str) -> str:
    """每次使用新盐；最小长度由账号创建路径强制。"""
    if not isinstance(password, str) or not 12 <= len(password) <= 1024:
        raise ValueError("Password must have 12–1024 characters")
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=_N, r=_R, p=_P, dklen=_KEY_LENGTH
    )
    return f"scrypt${_N}${_R}${_P}${_encode(salt)}${_encode(digest)}"


def verify_password(password: str, stored: str) -> bool:
    """固定成本参数，避免被损坏的数据库值诱导执行高成本 KDF。"""
    try:
        method, n, r, p, encoded_salt, encoded_digest = stored.split("$")
        if (method, n, r, p) != ("scrypt", str(_N), str(_R), str(_P)):
            return False
        salt, expected = _decode(encoded_salt), _decode(encoded_digest)
        if len(salt) != 16 or len(expected) != _KEY_LENGTH or len(password) > 1024:
            return False
        candidate = hashlib.scrypt(
            password.encode("utf-8"), salt=salt, n=_N, r=_R, p=_P, dklen=_KEY_LENGTH
        )
        return hmac.compare_digest(candidate, expected)
    except (AttributeError, TypeError, ValueError, UnicodeEncodeError):
        return False
