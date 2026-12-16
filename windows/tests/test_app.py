from unittest.mock import Mock

from PySide6.QtNetwork import QNetworkProxy

from campus_link.app import ApplicationController, _configure_direct_qt_networking


def test_qt_networking_uses_no_proxy() -> None:
    """Qt 应用代理应设为直连，并在测试后恢复原有全局状态。"""

    previous_proxy = QNetworkProxy.applicationProxy()
    try:
        _configure_direct_qt_networking()
        assert QNetworkProxy.applicationProxy().type() == QNetworkProxy.ProxyType.NoProxy
    finally:
        QNetworkProxy.setApplicationProxy(previous_proxy)


def test_manual_login_is_skipped_when_already_online() -> None:
    """网络已连接时手动登录应直接返回且重置重连策略。"""

    controller = object.__new__(ApplicationController)
    controller._last_online = True
    controller.policy = Mock()
    controller.window = Mock()

    controller.login_now()

    controller.policy.reset.assert_called_once_with()
    controller.window.set_login_result.assert_called_once_with(message="当前已经连接互联网，无需重复登录")
    controller.window.notify.assert_called_once_with(title="校园网自动连接", message="当前已经联网")
