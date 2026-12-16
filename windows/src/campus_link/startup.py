from __future__ import annotations

import os
import subprocess
import sys
from contextlib import suppress

from .constants import AUTOSTART_REGISTRY_NAME

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def build_launch_command(*, executable: str | None = None, frozen: bool | None = None) -> str:
    """生成适用于打包版或开发版的 Windows 开机启动命令。"""

    executable = executable or sys.executable
    frozen = getattr(sys, "frozen", False) if frozen is None else frozen
    if frozen:
        return subprocess.list2cmdline([executable, "--autostart"])
    return subprocess.list2cmdline([executable, "-m", "campus_link", "--autostart"])


class AutostartManager:
    """管理当前用户注册表中的 CampusLink 开机启动项。"""

    def __init__(self) -> None:
        """验证当前系统为 Windows，避免在其他平台误写配置。"""

        if os.name != "nt":
            raise RuntimeError("开机自启动仅支持 Windows")

    def set_enabled(self, *, enabled: bool) -> None:
        """按指定状态创建或删除当前用户的开机启动项。"""

        import winreg

        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            if enabled:
                winreg.SetValueEx(
                    key,
                    AUTOSTART_REGISTRY_NAME,
                    0,
                    winreg.REG_SZ,
                    build_launch_command(),
                )
            else:
                with suppress(FileNotFoundError):
                    winreg.DeleteValue(key, AUTOSTART_REGISTRY_NAME)

    def is_enabled(self) -> bool:
        """返回当前用户的开机启动项是否存在。"""

        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
                winreg.QueryValueEx(key, AUTOSTART_REGISTRY_NAME)
            return True
        except FileNotFoundError:
            return False
