"""兼容 M0 的导入路径；API 与 Worker 共用 shared_kernel 中的配置。"""

from shared_kernel.config import Settings, get_settings

__all__ = ["Settings", "get_settings"]
