from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QAction,
    QCloseEvent,
    QColor,
    QIcon,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QCheckBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QPushButton,
    QSpinBox,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from .constants import (
    DEFAULT_CHECK_INTERVAL_SECONDS,
    DISPLAY_NAME,
    MAX_CHECK_INTERVAL_SECONDS,
    MIN_CHECK_INTERVAL_SECONDS,
)
from .models import (
    AppConfig,
    AppSnapshot,
    EventCode,
    LoginStatus,
    LoginStatusKind,
)

_TRAY_ICON_SIZES = (16, 24, 32, 48, 64)


@dataclass(frozen=True, slots=True)
class StatusPresentation:
    """运行状态在托盘、菜单和主窗口中的展示元数据。"""

    color_hex: str | None
    bar_title: str
    menu_title: str


def status_presentation(status: LoginStatus) -> StatusPresentation:
    """按与 macOS StatusBarController 一致的语义返回状态配色与文案。"""

    if status.kind == LoginStatusKind.IDLE:
        return StatusPresentation(color_hex=None, bar_title="待检测", menu_title="待检测")
    if status.kind == LoginStatusKind.CHECKING:
        return StatusPresentation(color_hex="#F59E0B", bar_title="检测中", menu_title="正在检测网络…")
    if status.kind == LoginStatusKind.AUTHENTICATING:
        return StatusPresentation(color_hex="#F59E0B", bar_title="认证中", menu_title="正在提交校园网认证…")
    if status.kind == LoginStatusKind.ONLINE:
        return StatusPresentation(color_hex="#22C55E", bar_title="已联网", menu_title="已联网")
    if status.kind == LoginStatusKind.UNCONFIGURED:
        menu_title = "未配置账号（当前已联网）" if status.network_online else "未配置账号"
        return StatusPresentation(color_hex="#F59E0B", bar_title="未配置", menu_title=menu_title)
    if status.kind == LoginStatusKind.NEEDS_AUTH:
        summary = status.event_code.localized_summary if status.event_code else "请重新配置"
        return StatusPresentation(color_hex="#F59E0B", bar_title="需认证", menu_title=f"需认证：{summary}")

    code = status.event_code
    bar_title = "无网络" if code == EventCode.ETHERNET_UNAVAILABLE else "异常"
    summary = code.localized_summary if code else "检测异常"
    return StatusPresentation(color_hex="#EF4444", bar_title=bar_title, menu_title=f"异常：{summary}")


def app_icon_path() -> Path:
    """返回与 macOS 同源的 512x512 AppIcon.png 资源路径。"""

    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        bundled = Path(meipass) / "campus_login" / "assets" / "AppIcon.png"
        if bundled.exists():
            return bundled
    return Path(__file__).resolve().parent / "assets" / "AppIcon.png"


def create_app_icon() -> QIcon:
    """直接加载同源 AppIcon.png 作为应用与窗口图标。"""

    icon_file = app_icon_path()
    if icon_file.exists():
        icon = QIcon(str(icon_file))
        if not icon.isNull():
            return icon
    return create_tray_icon(LoginStatus.online(), light_theme=True)


def detect_light_taskbar() -> bool:
    """在 Windows 下读取 SystemUsesLightTheme 判断任务栏浅色/深色主题，非 Windows 优雅降级。"""

    if os.name != "nt":
        return True
    try:
        import winreg

        key_path = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            value, _ = winreg.QueryValueEx(key, "SystemUsesLightTheme")
        return int(value) == 1
    except Exception:
        return False


def _render_tray_pixmap(*, status: LoginStatus, pixel_size: int, light_theme: bool) -> QPixmap:
    """复刻 macOS 18x18 矢量地球 + 抠空光环 + 右下角动态状态徽章。"""

    scale = pixel_size / 18.0
    globe_center = QPointF(8.4, 8.6)
    globe_radius = 6.2
    badge_center = QPointF(13.6, 13.7)
    badge_radius = 3.2

    badge_color: QColor | None
    if status.kind == LoginStatusKind.IDLE:
        badge_color = None
    elif status.kind == LoginStatusKind.ONLINE:
        badge_color = QColor("#22C55E")
    elif status.kind in {
        LoginStatusKind.CHECKING,
        LoginStatusKind.AUTHENTICATING,
        LoginStatusKind.UNCONFIGURED,
        LoginStatusKind.NEEDS_AUTH,
    }:
        badge_color = QColor("#F59E0B")
    else:
        badge_color = QColor("#EF4444")

    # 独立透明层绘制地球并抠空徽章外环, 使徽章与地球线框之间留出清晰间隙.
    globe_layer = QPixmap(pixel_size, pixel_size)
    globe_layer.fill(Qt.GlobalColor.transparent)
    globe_painter = QPainter(globe_layer)
    globe_painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    globe_painter.scale(scale, scale)

    stroke_color = QColor(17, 24, 39, 235) if light_theme else QColor(255, 255, 255, 235)
    globe_pen = QPen(stroke_color, 1.35, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    globe_painter.setPen(globe_pen)
    globe_painter.setBrush(Qt.BrushStyle.NoBrush)

    globe_rect = QRectF(
        globe_center.x() - globe_radius,
        globe_center.y() - globe_radius,
        globe_radius * 2,
        globe_radius * 2,
    )

    globe_painter.save()
    clip_path = QPainterPath()
    clip_path.addEllipse(globe_rect)
    globe_painter.setClipPath(clip_path)

    # 中央经线椭圆
    globe_painter.drawEllipse(
        QRectF(
            globe_center.x() - 2.9,
            globe_center.y() - globe_radius,
            5.8,
            globe_radius * 2,
        )
    )
    # 赤道线
    globe_painter.drawLine(
        QPointF(globe_center.x() - globe_radius, globe_center.y()),
        QPointF(globe_center.x() + globe_radius, globe_center.y()),
    )
    # 上下两条纬线弧
    for sign in (-1.0, 1.0):
        lat_y = globe_center.y() + sign * 2.8
        arc = QPainterPath()
        arc.moveTo(globe_center.x() - 5.7, lat_y)
        arc.quadTo(globe_center.x(), lat_y - sign * 1.0, globe_center.x() + 5.7, lat_y)
        globe_painter.drawPath(arc)
    globe_painter.restore()

    # 外圈轮廓
    globe_painter.drawEllipse(globe_rect)

    if badge_color is not None:
        globe_painter.save()
        globe_painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
        globe_painter.setPen(Qt.PenStyle.NoPen)
        globe_painter.setBrush(Qt.GlobalColor.transparent)
        cutout_r = badge_radius + 1.2
        globe_painter.drawEllipse(
            QRectF(
                badge_center.x() - cutout_r,
                badge_center.y() - cutout_r,
                cutout_r * 2,
                cutout_r * 2,
            )
        )
        globe_painter.restore()
    globe_painter.end()

    final_pixmap = QPixmap(pixel_size, pixel_size)
    final_pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(final_pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.drawPixmap(0, 0, globe_layer)

    if badge_color is not None:
        painter.scale(scale, scale)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(badge_color)
        painter.drawEllipse(
            QRectF(
                badge_center.x() - badge_radius,
                badge_center.y() - badge_radius,
                badge_radius * 2,
                badge_radius * 2,
            )
        )

        white = QColor("#FFFFFF")
        if status.kind == LoginStatusKind.ONLINE:
            check_pen = QPen(white, 1.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            painter.setPen(check_pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            check = QPainterPath()
            check.moveTo(badge_center.x() - 1.4, badge_center.y())
            check.lineTo(badge_center.x() - 0.35, badge_center.y() + 1.1)
            check.lineTo(badge_center.x() + 1.5, badge_center.y() - 1.1)
            painter.drawPath(check)
        elif status.kind in {LoginStatusKind.CHECKING, LoginStatusKind.AUTHENTICATING}:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(white)
            dot_r = 1.15
            painter.drawEllipse(
                QRectF(badge_center.x() - dot_r, badge_center.y() - dot_r, dot_r * 2, dot_r * 2)
            )
        elif status.kind in {LoginStatusKind.UNCONFIGURED, LoginStatusKind.NEEDS_AUTH}:
            excl_pen = QPen(white, 1.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            painter.setPen(excl_pen)
            painter.drawLine(
                QPointF(badge_center.x(), badge_center.y() - 1.45),
                QPointF(badge_center.x(), badge_center.y() + 0.15),
            )
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(white)
            dot_r = 0.65
            painter.drawEllipse(
                QRectF(badge_center.x() - dot_r, badge_center.y() + 1.5 - dot_r, dot_r * 2, dot_r * 2)
            )
        elif status.kind == LoginStatusKind.ERROR:
            cross_pen = QPen(white, 1.15, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            painter.setPen(cross_pen)
            painter.drawLine(
                QPointF(badge_center.x() - 1.15, badge_center.y() - 1.15),
                QPointF(badge_center.x() + 1.15, badge_center.y() + 1.15),
            )
            painter.drawLine(
                QPointF(badge_center.x() - 1.15, badge_center.y() + 1.15),
                QPointF(badge_center.x() + 1.15, badge_center.y() - 1.15),
            )

    painter.end()
    return final_pixmap


def create_tray_icon(status: LoginStatus, *, light_theme: bool | None = None) -> QIcon:
    """构造多分辨率矢量地球状态托盘图标。"""

    resolved_light = detect_light_taskbar() if light_theme is None else light_theme
    icon = QIcon()
    for size in _TRAY_ICON_SIZES:
        icon.addPixmap(_render_tray_pixmap(status=status, pixel_size=size, light_theme=resolved_light))
    return icon


def _create_dot_icon(color_hex: str | None) -> QIcon:
    pixmap = QPixmap(12, 12)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(color_hex or "#94A3B8"))
    painter.drawEllipse(2, 2, 8, 8)
    painter.end()
    return QIcon(pixmap)


def _format_local_time(timestamp: datetime | None) -> str:
    if timestamp is None:
        return "--"
    return timestamp.astimezone().strftime("%m-%d %H:%M:%S")


class MainWindow(QMainWindow):
    """承载账号配置、Dr.COM 4.X 状态展示及系统托盘交互的主窗口。"""

    save_requested = Signal()
    check_requested = Signal()
    clear_credentials_requested = Signal()
    portal_requested = Signal()
    autostart_toggled = Signal(bool)
    open_log_requested = Signal()
    open_log_dir_requested = Signal()
    quit_requested = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(DISPLAY_NAME)
        self.setMinimumSize(540, 500)
        self.resize(580, 520)
        self.setWindowIcon(create_app_icon())
        self._can_quit = False
        self._tray_hint_shown = False
        self._build_ui()
        self._build_tray()

    def _build_ui(self) -> None:
        root = QWidget(self)
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(16)

        title = QLabel(DISPLAY_NAME)
        title.setObjectName("title")
        subtitle = QLabel("校园网自动登录（Dr.COM 4.X 纯 HTTP 协议）")
        subtitle.setObjectName("subtitle")
        layout.addWidget(title)
        layout.addWidget(subtitle)

        card = QFrame()
        card.setObjectName("card")
        form = QFormLayout(card)
        form.setContentsMargins(20, 20, 20, 20)
        form.setSpacing(14)

        self.username_edit = QLineEdit()
        self.username_edit.setPlaceholderText("与网页登录完全一致，无需自行添加 @xyw")
        self.password_edit = QLineEdit()
        self.password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.password_edit.setPlaceholderText("请输入校园网密码（安全保存至系统凭据管理器）")
        self.password_edit.setClearButtonEnabled(True)
        self.show_password = QCheckBox("显示")
        self.show_password.toggled.connect(
            lambda shown: self.password_edit.setEchoMode(
                QLineEdit.EchoMode.Normal if shown else QLineEdit.EchoMode.Password
            )
        )
        password_row = QHBoxLayout()
        password_row.addWidget(self.password_edit, 1)
        password_row.addWidget(self.show_password)

        self.interval_spin = QSpinBox()
        self.interval_spin.setRange(MIN_CHECK_INTERVAL_SECONDS, MAX_CHECK_INTERVAL_SECONDS)
        self.interval_spin.setValue(DEFAULT_CHECK_INTERVAL_SECONDS)
        self.interval_spin.setSuffix(" 秒")

        self.autostart_check = QCheckBox("开机自启（静默驻留系统托盘）")

        form.addRow("校园网账号", self.username_edit)
        form.addRow("密码", password_row)
        form.addRow("兜底巡检周期", self.interval_spin)
        form.addRow("", self.autostart_check)
        layout.addWidget(card)

        status_card = QFrame()
        status_card.setObjectName("card")
        status_layout = QVBoxLayout(status_card)
        status_layout.setContentsMargins(20, 16, 20, 16)
        status_layout.setSpacing(6)
        self.status_label = QLabel("● 待检测")
        self.status_label.setObjectName("status")
        self.account_label = QLabel("账号：未配置（请先输入校园网账号与密码）")
        self.last_event_label = QLabel("最近：尚未执行检测")
        self.last_event_label.setWordWrap(True)
        status_layout.addWidget(self.status_label)
        status_layout.addWidget(self.account_label)
        status_layout.addWidget(self.last_event_label)
        layout.addWidget(status_card)

        buttons = QHBoxLayout()
        self.save_button = QPushButton("保存并检测")
        self.save_button.setObjectName("primary")
        self.check_button = QPushButton("立即检测并登录")
        self.clear_button = QPushButton("清除凭据")
        self.portal_button = QPushButton("打开门户网页")
        for button in (self.save_button, self.check_button, self.clear_button, self.portal_button):
            buttons.addWidget(button)
        layout.addLayout(buttons)

        self.save_button.clicked.connect(self.save_requested)
        self.check_button.clicked.connect(self.check_requested)
        self.clear_button.clicked.connect(self.clear_credentials_requested)
        self.portal_button.clicked.connect(self.portal_requested)

        self.setStyleSheet("""
            QMainWindow { background: #f4f6f9; }
            QLabel#title { font-size: 25px; font-weight: 700; color: #0f172a; }
            QLabel#subtitle { color: #64748b; margin-bottom: 4px; }
            QFrame#card { background: white; border: 1px solid #e2e8f0; border-radius: 10px; }
            QLineEdit, QSpinBox { min-height: 34px; padding: 0 9px; border: 1px solid #cbd5e1; border-radius: 6px; background: white; }
            QPushButton { min-height: 36px; padding: 0 12px; border: 1px solid #cbd5e1; border-radius: 6px; background: white; }
            QPushButton:hover { background: #f1f5f9; }
            QPushButton#primary { color: white; background: #1d4ed8; border-color: #1d4ed8; font-weight: 600; }
            QPushButton#primary:hover { background: #1e40af; }
            QLabel#status { font-size: 16px; font-weight: 600; }
        """)

    def _build_tray(self) -> None:
        self.tray = QSystemTrayIcon(create_tray_icon(LoginStatus.idle()), self)
        self.tray.setToolTip(DISPLAY_NAME)

        self.tray_menu = QMenu()
        self.status_action = QAction("状态：待检测", self.tray_menu)
        self.status_action.setEnabled(False)
        self.account_action = QAction("账号：未配置", self.tray_menu)
        self.account_action.setEnabled(False)
        self.event_action = QAction("最近：尚未执行检测", self.tray_menu)
        self.event_action.setEnabled(False)

        self.check_action = QAction("立即检测并登录", self.tray_menu)
        self.settings_action = QAction("设置与账号配置…", self.tray_menu)
        self.portal_action = QAction("在浏览器中打开门户", self.tray_menu)

        self.autostart_action = QAction("开机自启", self.tray_menu)
        self.autostart_action.setCheckable(True)
        self.open_log_action = QAction("打开运行日志", self.tray_menu)
        self.open_log_dir_action = QAction("打开日志目录", self.tray_menu)
        self.quit_action = QAction(f"退出 {DISPLAY_NAME}", self.tray_menu)

        self.check_action.triggered.connect(self.check_requested)
        self.settings_action.triggered.connect(self.show_from_tray)
        self.portal_action.triggered.connect(self.portal_requested)
        self.autostart_action.triggered.connect(self.autostart_toggled)
        self.open_log_action.triggered.connect(self.open_log_requested)
        self.open_log_dir_action.triggered.connect(self.open_log_dir_requested)
        self.quit_action.triggered.connect(self.quit_requested)

        self.tray_menu.addAction(self.status_action)
        self.tray_menu.addAction(self.account_action)
        self.tray_menu.addAction(self.event_action)
        self.tray_menu.addSeparator()
        self.tray_menu.addAction(self.check_action)
        self.tray_menu.addAction(self.settings_action)
        self.tray_menu.addAction(self.portal_action)
        self.tray_menu.addSeparator()
        self.tray_menu.addAction(self.autostart_action)
        self.tray_menu.addAction(self.open_log_action)
        self.tray_menu.addAction(self.open_log_dir_action)
        self.tray_menu.addSeparator()
        self.tray_menu.addAction(self.quit_action)

        self.tray.setContextMenu(self.tray_menu)
        self.tray.activated.connect(self._tray_activated)
        self.tray.show()

    def load_config(self, *, config: AppConfig, password: str) -> None:
        self.username_edit.setText(config.username)
        self.password_edit.setText(password)
        self.interval_spin.setValue(config.effective_check_interval_seconds)
        self.set_autostart_checked(config.autostart)

    def current_form_values(self) -> tuple[str, str, int, bool]:
        return (
            self.username_edit.text().strip(),
            self.password_edit.text(),
            self.interval_spin.value(),
            self.autostart_check.isChecked(),
        )

    def set_autostart_checked(self, enabled: bool) -> None:
        self.autostart_check.setChecked(enabled)
        self.autostart_action.blockSignals(True)
        self.autostart_action.setChecked(enabled)
        self.autostart_action.blockSignals(False)

    def apply_snapshot(self, *, snapshot: AppSnapshot, autostart_enabled: bool) -> None:
        presentation = status_presentation(snapshot.status)
        self.tray.setIcon(create_tray_icon(snapshot.status))

        color_style = presentation.color_hex or "#475569"
        self.status_label.setText(f"● {presentation.menu_title}")
        self.status_label.setStyleSheet(f"color: {color_style};")

        if snapshot.username:
            verified = snapshot.auth_verified and snapshot.verified_username == snapshot.username
            verified_text = "真实认证：已验证" if verified else "真实认证：未验证"
            account_line = f"账号：{snapshot.username}（{verified_text}）"
        else:
            account_line = "账号：未配置（请先输入校园网账号与密码）"
        self.account_label.setText(account_line)

        if snapshot.last_event is not None:
            time_text = _format_local_time(snapshot.last_event_time)
            event_line = f"最近：{snapshot.last_event.localized_summary}（{time_text}）"
        else:
            event_line = "最近：尚未执行检测"
        self.last_event_label.setText(event_line)

        self.status_action.setText(f"状态：{presentation.menu_title}")
        self.status_action.setIcon(_create_dot_icon(presentation.color_hex))
        self.account_action.setText(account_line)
        self.event_action.setText(event_line)

        self.check_action.setText("正在检测与认证…" if snapshot.is_running else "立即检测并登录")
        self.check_action.setEnabled(not snapshot.is_running)
        self.check_button.setText("正在检测…" if snapshot.is_running else "立即检测并登录")
        self.check_button.setEnabled(not snapshot.is_running)
        self.clear_button.setEnabled(bool(snapshot.username))
        self.set_autostart_checked(autostart_enabled)

        tooltip_lines = [f"{DISPLAY_NAME}：{presentation.menu_title}", account_line]
        if snapshot.last_event is not None and snapshot.last_event_time is not None:
            tooltip_lines.append(
                f"最近事件：{snapshot.last_event.value} ({_format_local_time(snapshot.last_event_time)})"
            )
        self.tray.setToolTip("\n".join(tooltip_lines))

    def notify(self, *, title: str, message: str) -> None:
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray.showMessage(title, message, QSystemTrayIcon.MessageIcon.Information, 5_000)

    def show_from_tray(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def allow_quit(self) -> None:
        self._can_quit = True

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._can_quit:
            event.accept()
            return
        event.ignore()
        self.hide()
        if not self._tray_hint_shown:
            self.notify(title=DISPLAY_NAME, message="程序仍在系统托盘中监测网络")
            self._tray_hint_shown = True

    def _tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.DoubleClick,
            QSystemTrayIcon.ActivationReason.Trigger,
        ):
            self.show_from_tray()
