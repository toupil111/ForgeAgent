"""跨模块的 ID 生成入口；当前只提供随机 UUID。"""

from uuid import UUID, uuid4


def new_id() -> UUID:
    return uuid4()
