from __future__ import annotations

from datetime import UTC, datetime

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QAction, QCloseEvent, QColor, QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QPushButton,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from .constants import CARRIERS, DISPLAY_NAME, carrier_index
from .settings import AppConfig


def create_app_icon(*, color: str = "#2563eb") -> QIcon:
    """创建应用图标；颜色使用稳定的品牌蓝作为默认值。"""

    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(QColor(color))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawRoundedRect(4, 4, 56, 56, 14, 14)
    painter.setPen(QColor("white"))
    font = QFont("Segoe UI", 25, QFont.Weight.Bold)
    painter.setFont(font)
    painter.drawText(pixmap.rect(), Qt.AlignmentFlag.AlignCenter, "C")
    painter.end()
    return QIcon(pixmap)


class MainWindow(QMainWindow):
    """承载账号设置、网络状态及系统托盘交互的主窗口。"""

    save_requested = Signal()
    check_requested = Signal()
    login_requested = Signal()
    portal_requested = Signal()
    quit_requested = Signal()

    def __init__(self) -> None:
        """初始化窗口状态并构建主界面与系统托盘。"""

        QMainWindow.__init__(self)
        self.setWindowTitle(DISPLAY_NAME)
        self.setMinimumSize(520, 470)
        self.resize(560, 500)
        self.setWindowIcon(create_app_icon())
        self._can_quit = False
        self._tray_hint_shown = False
        self._build_ui()
        self._build_tray()

    def _build_ui(self) -> None:
        """构建主窗口控件、样式和用户操作信号。"""

        root = QWidget(self)
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(18)

        title = QLabel(DISPLAY_NAME)
        title.setObjectName("title")
        subtitle = QLabel("自动检测网络状态，并在断网时登录校园网")
        subtitle.setObjectName("subtitle")
        layout.addWidget(title)
        layout.addWidget(subtitle)

        card = QFrame()
        card.setObjectName("card")
        form = QFormLayout(card)
        form.setContentsMargins(20, 20, 20, 20)
        form.setSpacing(14)
        self.username_edit = QLineEdit()
        self.username_edit.setPlaceholderText("请输入校园网账号")
        self.password_edit = QLineEdit()
        self.password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.password_edit.setPlaceholderText("请输入校园网密码")
        self.password_edit.setClearButtonEnabled(True)
        self.show_password = QCheckBox("显示")
        self.show_password.toggled.connect(lambda shown: self.password_edit.setEchoMode(QLineEdit.EchoMode.Normal if shown else QLineEdit.EchoMode.Password))
        password_row = QHBoxLayout()
        password_row.addWidget(self.password_edit, 1)
        password_row.addWidget(self.show_password)
        self.carrier_combo = QComboBox()
        for key, name, suffix in CARRIERS:
            self.carrier_combo.addItem(f"{name}  {suffix}", key)
        self.autostart_check = QCheckBox("开机后静默启动并驻留系统托盘")
        form.addRow("校园网账号", self.username_edit)
        form.addRow("密码", password_row)
        form.addRow("服务类型", self.carrier_combo)
        form.addRow("", self.autostart_check)
        layout.addWidget(card)

        status_card = QFrame()
        status_card.setObjectName("card")
        status_layout = QVBoxLayout(status_card)
        self.network_status = QLabel("● 正在检测网络…")
        self.network_status.setObjectName("status")
        self.last_check = QLabel("最近检测：尚未检测")
        self.last_result = QLabel("最近登录：尚未尝试")
        self.last_result.setWordWrap(True)
        status_layout.addWidget(self.network_status)
        status_layout.addWidget(self.last_check)
        status_layout.addWidget(self.last_result)
        layout.addWidget(status_card)

        buttons = QHBoxLayout()
        self.save_button = QPushButton("保存设置")
        self.save_button.setObjectName("primary")
        self.check_button = QPushButton("立即检测")
        self.login_button = QPushButton("立即连接")
        self.portal_button = QPushButton("打开登录页")
        for button in (self.save_button, self.check_button, self.login_button, self.portal_button):
            buttons.addWidget(button)
        layout.addLayout(buttons)

        self.save_button.clicked.connect(self.save_requested)
        self.check_button.clicked.connect(self.check_requested)
        self.login_button.clicked.connect(self.login_requested)
        self.portal_button.clicked.connect(self.portal_requested)

        self.setStyleSheet("""
            QMainWindow { background: #f4f6f9; }
            QLabel#title { font-size: 25px; font-weight: 700; color: #172033; }
            QLabel#subtitle { color: #667085; margin-bottom: 4px; }
            QFrame#card { background: white; border: 1px solid #e5e9f0; border-radius: 10px; }
            QLineEdit, QComboBox { min-height: 34px; padding: 0 9px; border: 1px solid #ccd3df; border-radius: 6px; background: white; }
            QPushButton { min-height: 36px; padding: 0 12px; border: 1px solid #c9d1dd; border-radius: 6px; background: white; }
            QPushButton:hover { background: #f0f4fa; }
            QPushButton#primary { color: white; background: #2563eb; border-color: #2563eb; font-weight: 600; }
            QLabel#status { font-size: 16px; font-weight: 600; }
        """)

    def _build_tray(self) -> None:
        """创建系统托盘图标及其快捷菜单。"""

        self.tray = QSystemTrayIcon(create_app_icon(), self)
        self.tray.setToolTip(DISPLAY_NAME)
        menu = QMenu()
        show_action = QAction("打开设置", menu)
        connect_action = QAction("立即连接", menu)
        quit_action = QAction("退出", menu)
        show_action.triggered.connect(self.show_from_tray)
        connect_action.triggered.connect(self.login_requested)
        quit_action.triggered.connect(self.quit_requested)
        menu.addAction(show_action)
        menu.addAction(connect_action)
        menu.addSeparator()
        menu.addAction(quit_action)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._tray_activated)
        self.tray.show()

    def load_config(self, *, config: AppConfig, password: str) -> None:
        """将已保存的配置和凭据加载到表单中。"""

        self.username_edit.setText(config.username)
        self.password_edit.setText(password)
        self.carrier_combo.setCurrentIndex(carrier_index(carrier=config.carrier))
        self.autostart_check.setChecked(config.autostart)

    def current_config(self) -> AppConfig:
        """读取当前表单并返回不包含密码的应用配置。"""

        return AppConfig(
            username=self.username_edit.text().strip(),
            carrier=str(self.carrier_combo.currentData()),
            autostart=self.autostart_check.isChecked(),
        )

    def set_network_state(self, *, online: bool, detail: str) -> None:
        """更新网络状态、检测时间和托盘提示。"""

        color = "#16803a" if online else "#c2410c"
        label = "已连接互联网" if online else "互联网不可用"
        self.network_status.setText(f"● {label}")
        self.network_status.setStyleSheet(f"color: {color};")
        self.last_check.setText(f"最近检测：{datetime.now(tz=UTC).astimezone():%Y-%m-%d %H:%M:%S} · {detail}")
        self.tray.setToolTip(f"{DISPLAY_NAME} - {label}")

    def set_login_result(self, *, message: str) -> None:
        """显示最近一次登录操作的时间与结果。"""

        self.last_result.setText(f"最近登录：{datetime.now(tz=UTC).astimezone():%Y-%m-%d %H:%M:%S} · {message}")

    def notify(self, *, title: str, message: str) -> None:
        """在系统托盘可用时展示一条通知。"""

        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray.showMessage(title, message, QSystemTrayIcon.MessageIcon.Information, 5_000)

    def show_from_tray(self) -> None:
        """从托盘恢复窗口并将其置于前台。"""

        self.showNormal()
        self.raise_()
        self.activateWindow()

    def allow_quit(self) -> None:
        """允许下一次关闭事件真正销毁窗口。"""

        self._can_quit = True

    def closeEvent(self, event: QCloseEvent) -> None:
        """关闭窗口时默认隐藏到托盘，显式退出时才接受事件。"""

        if self._can_quit:
            event.accept()
            return
        event.ignore()
        self.hide()
        if not self._tray_hint_shown:
            self.notify(title=DISPLAY_NAME, message="程序仍在系统托盘中监测网络")
            self._tray_hint_shown = True

    def _tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        """响应托盘单击或双击并恢复主窗口。"""

        if reason in (
            QSystemTrayIcon.ActivationReason.DoubleClick,
            QSystemTrayIcon.ActivationReason.Trigger,
        ):
            self.show_from_tray()
