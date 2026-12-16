from __future__ import annotations

import hashlib
import os
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QUrl
from PySide6.QtNetwork import QNetworkProxy
from PySide6.QtWidgets import QApplication

from campus_login.app import ApplicationController, _configure_direct_qt_networking
from campus_login.constants import PORTAL_URL
from campus_login.models import EventCode, LoginStatus, TriggerSource
from campus_login.ui import app_icon_path, create_app_icon, create_tray_icon


def _ensure_qapp() -> QApplication:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    existing = QApplication.instance()
    if isinstance(existing, QApplication):
        return existing
    return QApplication([])


def test_qt_networking_uses_no_proxy() -> None:
    previous_proxy = QNetworkProxy.applicationProxy()
    try:
        _configure_direct_qt_networking()
        assert QNetworkProxy.applicationProxy().type() == QNetworkProxy.ProxyType.NoProxy
    finally:
        QNetworkProxy.setApplicationProxy(previous_proxy)


def test_manual_check_always_dispatches_without_stale_online_short_circuit() -> None:
    controller = object.__new__(ApplicationController)
    controller.coordinator = Mock()

    controller.check_now()

    controller.coordinator.trigger_now.assert_called_once_with(TriggerSource.MANUAL)


def test_open_portal_uses_system_browser() -> None:
    controller = object.__new__(ApplicationController)
    with patch("campus_login.app.QDesktopServices.openUrl") as open_url:
        controller.open_portal_in_browser()
    open_url.assert_called_once_with(QUrl(PORTAL_URL))


def test_app_icon_and_dynamic_tray_icons_render_across_all_statuses() -> None:
    _ensure_qapp()
    assert app_icon_path().exists()
    app_icon = create_app_icon()
    assert not app_icon.isNull()

    statuses = (
        LoginStatus.idle(),
        LoginStatus.checking(),
        LoginStatus.authenticating(),
        LoginStatus.online(),
        LoginStatus.unconfigured(network_online=False),
        LoginStatus.needs_auth(EventCode.AUTH_REJECTED),
        LoginStatus.error(EventCode.REQUEST_TIMEOUT),
    )
    for light_theme in (True, False):
        for status in statuses:
            tray_icon = create_tray_icon(status, light_theme=light_theme)
            assert not tray_icon.isNull()
            assert not tray_icon.pixmap(32, 32).isNull()


def test_windows_and_macos_app_icon_png_share_identical_sha256_and_no_webengine_imports() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    mac_icon = repo_root / "macos" / "Resources" / "AppIcon.png"
    win_icon = repo_root / "windows" / "src" / "campus_login" / "assets" / "AppIcon.png"

    assert mac_icon.exists()
    assert win_icon.exists()
    mac_sha = hashlib.sha256(mac_icon.read_bytes()).hexdigest()
    win_sha = hashlib.sha256(win_icon.read_bytes()).hexdigest()
    assert mac_sha == win_sha

    src_dir = repo_root / "windows" / "src" / "campus_login"
    for py_file in src_dir.glob("*.py"):
        text = py_file.read_text(encoding="utf-8")
        assert "QtWebEngine" not in text, f"{py_file.name} must not import QtWebEngine"


def test_windows_build_only_packages_single_executable() -> None:
    """静态检查 Windows 打包配置，确保只生成单文件程序且不再压缩目录版。"""
    scripts = Path(__file__).resolve().parents[1] / "scripts"
    spec = (scripts / "CampusLogin.spec").read_text(encoding="utf-8")
    build = (scripts / "build.ps1").read_text(encoding="utf-8").lower()

    assert spec.count("EXE(") == 1
    assert "COLLECT" not in spec
    assert "portable" not in spec.lower()
    assert "campuslogin.exe" in build
    assert "compress-archive" not in build
    assert "campuslogin-portable" not in build
