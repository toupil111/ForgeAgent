"""交互式创建本地租户与管理员：python -m platform_services.identity.bootstrap。"""

import asyncio
import getpass
import sys

from shared_kernel.config import get_settings
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

from platform_services.identity.repository import PostgresIdentityStore


async def _create(slug: str, name: str, email: str, password: str) -> tuple[str, str]:
    engine = create_async_engine(get_settings().database_url)
    try:
        return await PostgresIdentityStore(engine).create_tenant_admin(slug, name, email, password)
    finally:
        await engine.dispose()


def main() -> int:
    """密码仅从终端读取，不支持 argv 或环境变量中的明文密码。"""
    if not sys.stdin.isatty():
        print("Run this command in an interactive terminal.", file=sys.stderr)
        return 2
    slug = input("Tenant slug (lowercase letters, digits, hyphens): ").strip()
    name = input("Tenant name: ").strip()
    email = input("Admin email: ").strip()
    password = getpass.getpass("Admin password (12+ characters): ")
    if password != getpass.getpass("Repeat admin password: "):
        print("Passwords do not match.", file=sys.stderr)
        return 2
    try:
        tenant_id, user_id = asyncio.run(_create(slug, name, email, password))
    except (ValueError, IntegrityError) as exc:
        # 数据库冲突只显示类别，避免将 SQL 参数或密码打印到终端。
        print(f"Unable to create local admin: {type(exc).__name__}", file=sys.stderr)
        return 1
    print(f"Created tenant {tenant_id} and admin {user_id}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
