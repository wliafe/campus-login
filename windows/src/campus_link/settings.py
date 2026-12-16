from __future__ import annotations

from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

import keyring
from PySide6.QtCore import QSettings

from .constants import APP_NAME, KEYRING_SERVICE, ORGANIZATION


@dataclass(slots=True, kw_only=True)
class AppConfig:
    """保存不含密码的应用配置，默认值代表首次启动状态。"""

    username: str = ""
    carrier: str = "campus"
    autostart: bool = False


class CredentialStore:
    """通过操作系统凭据库保存密码，绝不将密码写入 QSettings。"""

    def __init__(self, *, backend: object = keyring) -> None:
        """初始化凭据存储；后端参数主要用于测试替身。"""

        self._backend = backend

    def get_password(self, *, username: str) -> str:
        """读取指定账号的密码；后端不可用时安全返回空字符串。"""

        if not username:
            return ""
        try:
            return self._backend.get_password(KEYRING_SERVICE, username) or ""
        # 不同系统凭据后端的异常类型并不统一。读取失败时必须安全返回空值。
        except Exception:
            return ""

    def set_password(self, *, username: str, password: str) -> None:
        """保存指定账号的密码，账号为空时拒绝写入。"""

        if not username:
            raise ValueError("账号不能为空")
        self._backend.set_password(KEYRING_SERVICE, username, password)

    def delete_password(self, *, username: str) -> None:
        """删除指定账号的密码；密码不存在或后端异常时保持幂等。"""

        if not username:
            return
        with suppress(Exception):
            self._backend.delete_password(KEYRING_SERVICE, username)


class SettingsStore:
    """使用 QSettings 持久化不含敏感信息的应用配置。"""

    def __init__(self, *, ini_path: Path | None = None) -> None:
        """初始化设置存储；指定 INI 路径时使用独立文件以便测试。"""

        if ini_path is None:
            self._settings = QSettings(ORGANIZATION, APP_NAME)
        else:
            self._settings = QSettings(str(ini_path), QSettings.Format.IniFormat)

    def load(self) -> AppConfig:
        """读取配置并兼容 QSettings 可能返回的字符串布尔值。"""

        value = self._settings.value("autostart", False)
        enabled = value if isinstance(value, bool) else str(value).lower() in {"1", "true", "yes"}
        return AppConfig(
            username=str(self._settings.value("username", "")),
            carrier=str(self._settings.value("carrier", "campus")),
            autostart=enabled,
        )

    def save(self, *, config: AppConfig) -> None:
        """写入配置并立即同步到底层存储。"""

        self._settings.setValue("username", config.username)
        self._settings.setValue("carrier", config.carrier)
        self._settings.setValue("autostart", config.autostart)
        self._settings.sync()
