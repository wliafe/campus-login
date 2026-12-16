from __future__ import annotations

import argparse
import sys
from collections.abc import Callable
from functools import partial

from PySide6.QtCore import QTimer
from PySide6.QtNetwork import QLocalServer, QLocalSocket, QNetworkProxy
from PySide6.QtWidgets import QApplication, QMessageBox, QSystemTrayIcon

from .constants import APP_NAME, CHECK_INTERVAL_MS, DISPLAY_NAME, NETWORK_TIMEOUT_SECONDS
from .network import AsyncNetworkChecker, ProbeResult, ReconnectPolicy, check_internet
from .portal import ManualLoginDialog, PortalAuthenticator
from .settings import CredentialStore, SettingsStore
from .startup import AutostartManager
from .ui import MainWindow, create_app_icon


def _configure_direct_qt_networking() -> None:
    """将 Qt 与 WebEngine 的应用级网络代理设置为强制直连。"""

    QNetworkProxy.setApplicationProxy(QNetworkProxy(QNetworkProxy.ProxyType.NoProxy))


class SingleInstance:
    """通过本地套接字保证仅运行一个应用实例。"""

    def __init__(self, *, on_activate: Callable[[], None]) -> None:
        """创建单实例服务，并在其他实例唤醒时调用回调。"""

        self._name = "CampusLink.SingleInstance.v1"
        self._server = QLocalServer()
        self._server.newConnection.connect(on_activate)

    def acquire(self) -> bool:
        """尝试占用实例名；已有实例时通知其显示窗口并返回假。"""

        socket = QLocalSocket()
        socket.connectToServer(self._name)
        if socket.waitForConnected(300):
            socket.write(b"show")
            socket.waitForBytesWritten(300)
            socket.disconnectFromServer()
            return False
        QLocalServer.removeServer(self._name)
        return self._server.listen(self._name)


class ApplicationController:
    """协调主窗口、网络检测、门户认证和开机启动设置。"""

    def __init__(self, *, app: QApplication, autostart_mode: bool) -> None:
        """初始化应用服务；非开机启动模式下立即显示主窗口。"""

        self.app = app
        self.window = MainWindow()
        self.settings = SettingsStore()
        self.credentials = CredentialStore()
        self.autostart = AutostartManager()
        self.checker = AsyncNetworkChecker(probe=partial(check_internet, timeout=NETWORK_TIMEOUT_SECONDS))
        self.policy = ReconnectPolicy()
        self.authenticator = PortalAuthenticator(parent=self.window)
        self.manual_dialog = ManualLoginDialog(profile=self.authenticator.profile, parent=self.window)
        self._verification_pending = False
        self._verification_checks = 0
        self._last_online: bool | None = None

        config = self.settings.load()
        config.autostart = self.autostart.is_enabled()
        self.window.load_config(config=config, password=self.credentials.get_password(username=config.username))
        self._connect_signals()

        self.timer = QTimer(self.window)
        self.timer.setInterval(CHECK_INTERVAL_MS)
        self.timer.timeout.connect(self.checker.check)
        self.timer.start()
        QTimer.singleShot(0, self.checker.check)

        if not autostart_mode:
            self.window.show()

    def _connect_signals(self) -> None:
        """连接界面、网络检测和门户认证之间的信号。"""

        self.window.save_requested.connect(self.save)
        self.window.check_requested.connect(self.checker.check)
        self.window.login_requested.connect(self.login_now)
        self.window.portal_requested.connect(self.manual_dialog.open_portal)
        self.window.quit_requested.connect(self.quit)
        self.checker.completed.connect(self._on_probe)
        self.authenticator.submitted.connect(self._on_submitted)
        self.authenticator.already_online.connect(self._on_already_online)
        self.authenticator.failed.connect(self._on_login_failed)

    def save(self) -> None:
        """校验并保存表单设置，同时安全更新系统凭据。"""

        config = self.window.current_config()
        password = self.window.password_edit.text()
        if not config.username:
            QMessageBox.warning(self.window, DISPLAY_NAME, "请输入校园网账号。")
            return
        if not password:
            QMessageBox.warning(self.window, DISPLAY_NAME, "请输入校园网密码。")
            return
        previous = self.settings.load()
        try:
            if previous.username and previous.username != config.username:
                self.credentials.delete_password(username=previous.username)
            self.credentials.set_password(username=config.username, password=password)
            self.autostart.set_enabled(enabled=config.autostart)
            self.settings.save(config=config)
        # 保存涉及系统凭据、注册表和 QSettings。应用边界需要统一转为用户可见错误。
        except Exception as exc:
            QMessageBox.critical(self.window, DISPLAY_NAME, f"保存设置失败：{exc}")
            return
        self.window.set_login_result(message="设置已安全保存")
        self.window.notify(title=DISPLAY_NAME, message="设置已保存")

    def login_now(self) -> None:
        """使用当前表单或凭据库中的信息发起一次登录。"""

        if self._last_online is True:
            self.policy.reset()
            self.window.set_login_result(message="当前已经连接互联网，无需重复登录")
            self.window.notify(title=DISPLAY_NAME, message="当前已经联网")
            return
        config = self.window.current_config()
        password = self.window.password_edit.text() or self.credentials.get_password(username=config.username)
        if not config.username or not password:
            self.window.set_login_result(message="缺少账号或密码，请先完成设置")
            self.window.notify(title=DISPLAY_NAME, message="请先填写并保存校园网账号和密码")
            self.window.show_from_tray()
            return
        if self.policy.attempt_in_progress:
            return
        self.policy.begin_attempt()
        self.window.set_login_result(message="正在打开校园网登录页")
        self.authenticator.login(username=config.username, password=password, carrier=config.carrier)

    def _on_probe(self, result: ProbeResult) -> None:
        """处理 Qt 网络检测信号并按重连策略决定是否登录。"""

        self._last_online = result.online
        self.window.set_network_state(online=result.online, detail=result.detail)
        if result.online:
            was_verifying = self._verification_pending
            self._verification_pending = False
            self.policy.reset()
            if was_verifying:
                self.window.set_login_result(message="连接成功")
                self.window.notify(title=DISPLAY_NAME, message="校园网已连接")
            return

        if self._verification_pending:
            self._verification_checks += 1
            if self._verification_checks >= 3:
                self._verification_pending = False
                self._on_login_failed("登录后仍无法访问互联网")
            return

        if self.policy.record_probe(online=False):
            self.login_now()

    def _on_submitted(self, message: str) -> None:
        """处理门户已提交信号，并安排最多三次联网验证。"""

        self.window.set_login_result(message=message)
        self._verification_pending = True
        self._verification_checks = 0
        for delay in (5_000, 10_000, 20_000):
            QTimer.singleShot(delay, self.checker.check)

    def _on_already_online(self, message: str) -> None:
        """处理门户报告账号已在线的情况并立即复查网络。"""

        self._verification_pending = False
        self.policy.reset()
        self.window.set_login_result(message=message)
        self.window.notify(title=DISPLAY_NAME, message="校园网账号当前已经在线")
        self.checker.check()

    def _on_login_failed(self, message: str) -> None:
        """记录登录失败并向用户展示下一次允许重试的时间。"""

        delay = self.policy.login_failed()
        self.window.set_login_result(message=f"{message}；{delay} 秒后允许重试")
        self.window.notify(title=DISPLAY_NAME, message=f"{message}，可打开登录页手动处理")

    def activate(self) -> None:
        """响应其他实例的唤醒请求并显示主窗口。"""

        self.window.show_from_tray()

    def quit(self) -> None:
        """停止周期检测、隐藏托盘图标并退出 Qt 应用。"""

        self.timer.stop()
        self.window.allow_quit()
        self.window.tray.hide()
        self.app.quit()


def parse_args(*, argv: list[str] | None = None) -> argparse.Namespace:
    """解析命令行参数；省略参数列表时读取当前进程参数。"""

    parser = argparse.ArgumentParser(description=DISPLAY_NAME)
    parser.add_argument("--autostart", action="store_true", help="静默启动到系统托盘")
    return parser.parse_args(argv)


def main() -> None:
    """配置 Qt 环境、取得单实例锁并启动应用事件循环。"""

    args = parse_args()
    QApplication.setOrganizationName(APP_NAME)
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
        """在单实例服务收到唤醒请求后显示主窗口。"""

        if controller is not None:
            controller.activate()

    instance = SingleInstance(on_activate=activate)
    if not instance.acquire():
        raise SystemExit(0)
    controller = ApplicationController(app=app, autostart_mode=args.autostart)
    raise SystemExit(app.exec())
