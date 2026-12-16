from __future__ import annotations

import argparse
import ctypes
import sys
from collections.abc import Callable

from PySide6.QtCore import QAbstractNativeEventFilter, QObject, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtNetwork import QLocalServer, QLocalSocket, QNetworkInformation, QNetworkProxy
from PySide6.QtWidgets import QApplication, QMessageBox, QSystemTrayIcon

from .constants import APP_NAME, DISPLAY_NAME, ORGANIZATION, PORTAL_URL, SINGLE_INSTANCE_NAME
from .coordinator import CredentialConfigError, LoginCoordinator
from .logger import AppLogger
from .models import TriggerSource
from .network import CampusAuthenticator
from .settings import CredentialStore, SettingsStore, migrate_from_campus_link
from .startup import AutostartManager
from .ui import MainWindow, create_app_icon

_WM_POWERBROADCAST = 0x0218
_PBT_APMRESUMESUSPEND = 0x0007
_PBT_APMRESUMEAUTOMATIC = 0x0012


def _configure_direct_qt_networking() -> None:
    """将 Qt 应用级网络代理设置为强制直连。"""

    QNetworkProxy.setApplicationProxy(QNetworkProxy(QNetworkProxy.ProxyType.NoProxy))


class SingleInstance:
    """通过本地套接字保证仅运行一个 CampusLogin 实例。"""

    def __init__(self, *, on_activate: Callable[[], None], name: str = SINGLE_INSTANCE_NAME) -> None:
        self._name = name
        self._server = QLocalServer()
        self._server.newConnection.connect(on_activate)

    def acquire(self) -> bool:
        socket = QLocalSocket()
        socket.connectToServer(self._name)
        if socket.waitForConnected(300):
            socket.write(b"show")
            socket.waitForBytesWritten(300)
            socket.disconnectFromServer()
            return False
        QLocalServer.removeServer(self._name)
        return self._server.listen(self._name)


class WindowsPowerEventFilter(QAbstractNativeEventFilter):
    """监听 Windows 休眠/睡眠唤醒消息（WM_POWERBROADCAST），防抖触发联网检测。"""

    def __init__(self, *, on_wake: Callable[[], None]) -> None:
        super().__init__()
        self._on_wake = on_wake

    def nativeEventFilter(self, event_type, message):  # type: ignore[override]
        if sys.platform != "win32" or event_type not in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
            return False, 0
        try:
            from ctypes import wintypes

            msg = wintypes.MSG.from_address(int(message))
        except Exception:
            return False, 0
        if msg.message == _WM_POWERBROADCAST and msg.wParam in (_PBT_APMRESUMEAUTOMATIC, _PBT_APMRESUMESUSPEND):
            self._on_wake()
        return False, 0


class _StateBridge(QObject):
    """将后台协调器线程的状态变更安全转发到 Qt 主线程。"""

    state_changed = Signal()


class ApplicationController:
    """协调窗口、系统托盘、首次迁移、自启自愈、事件监听与 Dr.COM 4.X 认证调度。"""

    def __init__(self, *, app: QApplication, autostart_mode: bool) -> None:
        self.app = app
        self.logger = AppLogger()
        self.settings = SettingsStore()
        self.credentials = CredentialStore()
        self.autostart = AutostartManager()

        migration = migrate_from_campus_link(
            new_settings=self.settings,
            new_credentials=self.credentials,
            autostart_manager=self.autostart,
        )
        if migration.migrated:
            self.logger.log(
                "Migrated legacy CampusLink settings "
                f"(username={migration.username_migrated}, password={migration.password_migrated}, "
                f"autostart={migration.autostart_migrated})"
            )

        if self.autostart.heal_path_if_needed():
            self.logger.log("Healed autostart executable path")

        self.authenticator = CampusAuthenticator(credential_store=self.credentials)
        self.coordinator = LoginCoordinator(
            settings_store=self.settings,
            credential_store=self.credentials,
            authenticator=self.authenticator,
            logger=self.logger,
        )
        self.window = MainWindow()
        self._bridge = _StateBridge()
        self._bridge.state_changed.connect(self._refresh_ui)
        self.coordinator.on_state_change = self._bridge.state_changed.emit

        self._net_info: QNetworkInformation | None = None
        self._last_network_signature: str | None = None
        self._power_filter: WindowsPowerEventFilter | None = None

        config = self.settings.load_config()
        if self.autostart.is_supported:
            config.autostart = self.autostart.is_enabled()
        self.window.load_config(
            config=config,
            password=self.credentials.get_password(username=config.username),
        )
        self._connect_signals()
        self._setup_network_monitor()
        self._setup_power_monitor()
        self._refresh_ui()

        self.logger.log("CampusLogin started")
        self.coordinator.start_periodic_checks()
        self.coordinator.trigger_now(TriggerSource.STARTUP)

        if not autostart_mode:
            self.window.show()

    def _connect_signals(self) -> None:
        self.window.save_requested.connect(self.save)
        self.window.check_requested.connect(self.check_now)
        self.window.clear_credentials_requested.connect(self.clear_credentials)
        self.window.portal_requested.connect(self.open_portal_in_browser)
        self.window.autostart_toggled.connect(self.toggle_autostart)
        self.window.open_log_requested.connect(self.open_log_file)
        self.window.open_log_dir_requested.connect(self.open_log_directory)
        self.window.quit_requested.connect(self.quit)

    def _setup_network_monitor(self) -> None:
        try:
            if QNetworkInformation.instance() is None:
                QNetworkInformation.loadDefaultBackend()
            info = QNetworkInformation.instance()
        except Exception:
            info = None
        if info is None:
            return
        self._net_info = info
        self._last_network_signature = self._network_signature(info)
        info.reachabilityChanged.connect(self._on_network_changed)
        info.transportMediumChanged.connect(self._on_network_changed)

    def _network_signature(self, info: QNetworkInformation) -> str:
        return f"{info.reachability().name}:{info.transportMedium().name}"

    def _on_network_changed(self, *_args: object) -> None:
        if self._net_info is None:
            return
        signature = self._network_signature(self._net_info)
        if signature == self._last_network_signature:
            return
        self._last_network_signature = signature
        self.coordinator.schedule_debounced_check(trigger=TriggerSource.NETWORK_CHANGE)

    def _setup_power_monitor(self) -> None:
        if sys.platform != "win32":
            return
        self._power_filter = WindowsPowerEventFilter(
            on_wake=lambda: self.coordinator.schedule_debounced_check(trigger=TriggerSource.SYSTEM_WAKE)
        )
        self.app.installNativeEventFilter(self._power_filter)

    def _refresh_ui(self) -> None:
        snap = self.coordinator.snapshot()
        autostart_enabled = (
            self.autostart.is_enabled() if self.autostart.is_supported else self.settings.load_config().autostart
        )
        self.window.apply_snapshot(snapshot=snap, autostart_enabled=autostart_enabled)

    def save(self) -> None:
        username, password, interval_seconds, autostart_enabled = self.window.current_form_values()

        error = self.coordinator.save_credentials(
            username=username,
            password=password,
            check_interval_seconds=interval_seconds,
            autostart=autostart_enabled,
        )
        if error == CredentialConfigError.INVALID_USERNAME:
            QMessageBox.warning(
                self.window,
                DISPLAY_NAME,
                "账号不能为空、不能包含空白字符，且长度不超过 30 个字符。",
            )
            return
        if error == CredentialConfigError.EMPTY_PASSWORD:
            QMessageBox.warning(self.window, DISPLAY_NAME, "请输入校园网密码。")
            return
        if error == CredentialConfigError.KEYCHAIN_FAILED:
            QMessageBox.critical(self.window, DISPLAY_NAME, "保存密码到系统凭据管理器失败，请稍后重试。")
            return
        if error == CredentialConfigError.STORAGE_FAILED:
            QMessageBox.critical(self.window, DISPLAY_NAME, "保存配置失败，请检查系统权限。")
            return

        if self.autostart.is_supported:
            try:
                self.autostart.set_enabled(enabled=autostart_enabled)
            except Exception as exc:
                config = self.settings.load_config()
                config.autostart = self.autostart.is_enabled()
                self.settings.save_config(config=config)
                self._refresh_ui()
                QMessageBox.critical(self.window, DISPLAY_NAME, f"更新开机自启失败：{exc}")
                return

        self._refresh_ui()
        self.window.notify(title=DISPLAY_NAME, message="设置已保存，正在检测并验证网络")

    def check_now(self) -> None:
        """手动触发检测与认证，绝不依赖历史在线缓存短路。"""

        self.coordinator.trigger_now(TriggerSource.MANUAL)

    def clear_credentials(self) -> None:
        reply = QMessageBox.question(
            self.window,
            DISPLAY_NAME,
            "确定要清除系统凭据管理器中保存的密码和账号名吗？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        self.coordinator.clear_credentials()
        self.window.username_edit.clear()
        self.window.password_edit.clear()
        self.window.notify(title=DISPLAY_NAME, message="已清除保存的账号与密码")

    def toggle_autostart(self, enabled: bool) -> None:
        if not self.autostart.is_supported:
            self._refresh_ui()
            return
        try:
            self.autostart.set_enabled(enabled=enabled)
            config = self.settings.load_config()
            config.autostart = enabled
            self.settings.save_config(config=config)
            self.logger.log(f"Autostart set to {enabled}")
        except Exception as exc:
            self.logger.log(f"Failed to toggle autostart: {type(exc).__name__}")
            QMessageBox.critical(self.window, DISPLAY_NAME, f"切换开机自启失败：{exc}")
        self._refresh_ui()

    def open_portal_in_browser(self) -> None:
        QDesktopServices.openUrl(QUrl(PORTAL_URL))

    def open_log_file(self) -> None:
        if not self.logger.log_path.exists():
            self.logger.log("Log opened")
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.logger.log_path)))

    def open_log_directory(self) -> None:
        self.logger.log_dir.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.logger.log_dir)))

    def activate(self) -> None:
        self.window.show_from_tray()

    def quit(self) -> None:
        self.logger.log("CampusLogin terminating")
        if self._power_filter is not None:
            self.app.removeNativeEventFilter(self._power_filter)
            self._power_filter = None
        self.coordinator.shutdown()
        self.window.allow_quit()
        self.window.tray.hide()
        self.app.quit()


def parse_args(*, argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=DISPLAY_NAME)
    parser.add_argument("--autostart", action="store_true", help="静默启动到系统托盘")
    return parser.parse_args(argv)


def _set_windows_app_user_model_id() -> None:
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("io.wliafe.campus-login")
    except Exception:
        return


def main() -> None:
    args = parse_args()
    _set_windows_app_user_model_id()
    QApplication.setOrganizationName(ORGANIZATION)
    QApplication.setApplicationName(APP_NAME)
    app = QApplication(sys.argv)
    _configure_direct_qt_networking()
    app.setQuitOnLastWindowClosed(False)
    app.setWindowIcon(create_app_icon())
    if not QSystemTrayIcon.isSystemTrayAvailable():
        QMessageBox.critical(None, DISPLAY_NAME, "当前系统不支持系统托盘，程序无法启动。")
        raise SystemExit(1)

    controller: ApplicationController | None = None

    def activate() -> None:
        if controller is not None:
            controller.activate()

    instance = SingleInstance(on_activate=activate)
    if not instance.acquire():
        raise SystemExit(0)
    controller = ApplicationController(app=app, autostart_mode=args.autostart)
    raise SystemExit(app.exec())
