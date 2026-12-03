"""从部署挂载文件读取密钥，避免把敏感值直接写进 Compose 或命令行。"""

from pathlib import Path


def read_secret_file(path: Path, *, setting_name: str) -> str:
    """读取一个有界普通文件；拒绝目录、空值和意外的大文件。"""
    try:
        if not path.is_file():
            raise ValueError(f"{setting_name}_FILE must reference a regular file")
        if path.stat().st_size > 64 * 1024:
            raise ValueError(f"{setting_name}_FILE is too large")
        value = path.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise ValueError(f"Unable to read {setting_name}_FILE") from exc
    if not value:
        raise ValueError(f"{setting_name}_FILE must not be empty")
    if "\x00" in value:
        raise ValueError(f"{setting_name}_FILE contains invalid data")
    return value


__all__ = ["read_secret_file"]
