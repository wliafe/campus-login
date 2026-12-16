from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Callable
from contextlib import suppress
from typing import Protocol

from .constants import AUTOSTART_REGISTRY_NAME, LEGACY_AUTOSTART_REGISTRY_NAME

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


class RegistryBackend(Protocol):
    """Windows Run 注册表读写抽象，便于在跨平台测试中完全隔离。"""

    def get_value(self, name: str) -> str | None: ...

    def set_value(self, name: str, value: str) -> None: ...

    def delete_value(self, name: str) -> None: ...


class WinRegBackend:
    """操作当前用户 HKCU\\...\\Run 注册表项的默认实现。"""

    def __init__(self, *, run_key: str = RUN_KEY) -> None:
        self._run_key = run_key

    def get_value(self, name: str) -> str | None:
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self._run_key) as key:
                value, _ = winreg.QueryValueEx(key, name)
            return str(value)
        except FileNotFoundError:
            return None

    def set_value(self, name: str, value: str) -> None:
        import winreg

        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, self._run_key) as key:
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)

    def delete_value(self, name: str) -> None:
        import winreg

        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, self._run_key) as key, suppress(FileNotFoundError):
            winreg.DeleteValue(key, name)


def build_launch_command(*, executable: str | None = None, frozen: bool | None = None) -> str:
    """生成适用于打包版或开发版的 Windows 开机启动命令。"""

    executable = executable or sys.executable
    frozen = getattr(sys, "frozen", False) if frozen is None else frozen
    if frozen:
        return subprocess.list2cmdline([executable, "--autostart"])
    return subprocess.list2cmdline([executable, "-m", "campus_login", "--autostart"])


class AutostartManager:
    """管理当前用户注册表中的 CampusLogin 开机启动项，支持旧键迁移与路径自愈。"""

    def __init__(
        self,
        *,
        backend: RegistryBackend | None = None,
        command_builder: Callable[[], str] = build_launch_command,
        entry_name: str = AUTOSTART_REGISTRY_NAME,
        legacy_entry_name: str = LEGACY_AUTOSTART_REGISTRY_NAME,
    ) -> None:
        if backend is not None:
            self._backend: RegistryBackend | None = backend
        elif os.name == "nt":
            self._backend = WinRegBackend()
        else:
            self._backend = None
        self._command_builder = command_builder
        self._entry_name = entry_name
        self._legacy_entry_name = legacy_entry_name

    @property
    def is_supported(self) -> bool:
        return self._backend is not None

    def current_command(self) -> str | None:
        if self._backend is None:
            return None
        return self._backend.get_value(self._entry_name)

    def has_legacy_entry(self) -> bool:
        if self._backend is None:
            return False
        return self._backend.get_value(self._legacy_entry_name) is not None

    def is_enabled(self) -> bool:
        return self.current_command() is not None

    def set_enabled(self, *, enabled: bool) -> None:
        if self._backend is None:
            raise RuntimeError("开机自启动仅支持 Windows")
        if enabled:
            self._backend.set_value(self._entry_name, self._command_builder())
        else:
            self._backend.delete_value(self._entry_name)

    def migrate_legacy_entry(self) -> bool:
        """若存在旧 CampusLink 启动项且无新 CampusLogin 启动项，写入校验后再删除旧键。"""

        if self._backend is None:
            return False
        if self._backend.get_value(self._entry_name) is not None:
            return False
        if self._backend.get_value(self._legacy_entry_name) is None:
            return False

        target_command = self._command_builder()
        self._backend.set_value(self._entry_name, target_command)
        if self._backend.get_value(self._entry_name) != target_command:
            return False
        self._backend.delete_value(self._legacy_entry_name)
        return True

    def heal_path_if_needed(self) -> bool:
        """开机自启已启用但注册表路径已过期时，自动更新为当前可执行路径。"""

        if self._backend is None:
            return False
        existing = self._backend.get_value(self._entry_name)
        if existing is None:
            return False
        expected = self._command_builder()
        if existing == expected:
            return False
        self._backend.set_value(self._entry_name, expected)
        return True
