from __future__ import annotations

from campus_login.constants import AUTOSTART_REGISTRY_NAME, LEGACY_AUTOSTART_REGISTRY_NAME
from campus_login.startup import AutostartManager, build_launch_command


class _FakeRegistry:
    def __init__(self, initial: dict[str, str] | None = None) -> None:
        self.entries = dict(initial or {})

    def get_value(self, name: str) -> str | None:
        return self.entries.get(name)

    def set_value(self, name: str, value: str) -> None:
        self.entries[name] = value

    def delete_value(self, name: str) -> None:
        self.entries.pop(name, None)


def test_launch_command_formatting() -> None:
    assert (
        build_launch_command(executable=r"C:\Program Files\CampusLogin.exe", frozen=True)
        == '"C:\\Program Files\\CampusLogin.exe" --autostart'
    )
    assert (
        build_launch_command(executable=r"C:\Python313\python.exe", frozen=False)
        == r"C:\Python313\python.exe -m campus_login --autostart"
    )


def test_autostart_migration_and_path_self_healing() -> None:
    reg = _FakeRegistry({LEGACY_AUTOSTART_REGISTRY_NAME: r'"C:\Old\CampusLink.exe" --autostart'})
    current_cmd = r'"C:\New\CampusLogin.exe" --autostart'
    manager = AutostartManager(backend=reg, command_builder=lambda: current_cmd)

    assert manager.migrate_legacy_entry() is True
    assert reg.entries == {AUTOSTART_REGISTRY_NAME: current_cmd}
    assert manager.is_enabled() is True
    assert manager.heal_path_if_needed() is False

    # 模拟程序移动位置后启动时的自启路径自愈
    moved_cmd = r'"D:\Portable\CampusLogin.exe" --autostart'
    moved_manager = AutostartManager(backend=reg, command_builder=lambda: moved_cmd)
    assert moved_manager.heal_path_if_needed() is True
    assert reg.entries == {AUTOSTART_REGISTRY_NAME: moved_cmd}

    moved_manager.set_enabled(enabled=False)
    assert moved_manager.is_enabled() is False
    assert moved_manager.heal_path_if_needed() is False
