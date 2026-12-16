from __future__ import annotations

import json

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QDialog, QVBoxLayout, QWidget

from .constants import PORTAL_FORM_MAX_ATTEMPTS, PORTAL_URL, carrier_portal_id, carrier_suffix


class PortalAuthenticator(QObject):
    """在隐藏的 WebEngine 页面中填写并提交校园网登录表单。"""

    submitted = Signal(str)
    already_online = Signal(str)
    failed = Signal(str)

    def __init__(self, *, parent: QObject | None = None) -> None:
        """创建隔离的门户浏览配置和表单重试定时器。"""

        super().__init__(parent)
        self.profile = QWebEngineProfile("CampusLinkPortal", self)
        self.page = QWebEnginePage(self.profile, self)
        self.page.loadFinished.connect(self._on_load_finished)
        self._timer = QTimer(self)
        self._timer.setInterval(1_000)
        self._timer.timeout.connect(self._try_fill_form)
        self._username = ""
        self._password = ""
        self._carrier_id = "1"
        self._carrier_suffix = "@xyw"
        self._tries = 0
        self._active = False

    def login(self, *, username: str, password: str, carrier: str) -> None:
        """加载门户并暂存本次表单提交所需的账号信息。"""

        if self._active:
            return
        self._username = username
        self._password = password
        self._carrier_id = carrier_portal_id(carrier=carrier)
        self._carrier_suffix = carrier_suffix(carrier=carrier)
        self._tries = 0
        self._active = True
        self.page.load(QUrl(PORTAL_URL))

    def _on_load_finished(self, ok: bool) -> None:
        """处理 WebEngine 加载信号，成功后开始查找登录表单。"""

        if not self._active:
            return
        if not ok:
            self._finish_failed(message="校园网登录页加载失败")
            return
        self._timer.start()
        self._try_fill_form()

    def _try_fill_form(self) -> None:
        """向门户注入脚本以填写账号、密码、服务类型并提交。"""

        if not self._active:
            return
        self._tries += 1
        if self._tries > PORTAL_FORM_MAX_ATTEMPTS:
            self._finish_failed(message="校园网登录组件加载超时")
            return

        script = self._build_login_script(username=self._username, password=self._password, carrier_id=self._carrier_id, account_suffix=self._carrier_suffix)
        self.page.runJavaScript(script, self._handle_script_result)

    @staticmethod
    def _build_login_script(*, username: str, password: str, carrier_id: str, account_suffix: str) -> str:
        """构建优先调用门户登录 API、失败时回退到可见表单的注入脚本。"""

        username_json = json.dumps(username)
        password_json = json.dumps(password)
        carrier_id_json = json.dumps(carrier_id)
        account_suffix_json = json.dumps(account_suffix)
        script = rf"""
(() => {{
  if (window.__campusLinkSubmitted) return 'submitted';
  const visible = el => !!el && el.offsetParent !== null && !el.disabled;
  const path = window.location.pathname.toLowerCase();
  const text = (document.body && document.body.innerText || '').replace(/\s+/g, '');
  const onlinePage = /(?:^|\/)3\.htm$/.test(path)
    || /您已登录|已经登录|登录成功|在线时长|当前在线/.test(text);
  if (onlinePage) return 'already_online';

  const carrierId = {carrier_id_json};
  const accountSuffix = {account_suffix_json};
  const radios = [...document.querySelectorAll('input[type="radio"]')];
  const radio = radios.find(el => el.value === carrierId || el.id === carrierId)
    || radios[Number(carrierId) - 1];
  if (radio) {{
    radio.click();
    radio.dispatchEvent(new Event('change', {{bubbles: true}}));
  }}

  if (window.login && typeof window.login.init === 'function'
      && window.term && window.page && window.page.loginMethod !== undefined) {{
    window.login.tempAccountSuffix = accountSuffix;
    window.login.init({{
      DDDDD: {{value: {username_json}}},
      upass: {{value: {password_json}}}
    }});
    window.__campusLinkSubmitted = true;
    return 'submitted';
  }}

  const user = [...document.querySelectorAll('[name="DDDDD"], #DDDDD, #username, [name="username"], input[type="text"]')].find(visible);
  const pass = [...document.querySelectorAll('[name="upass"], #upass, #password, [name="password"], input[type="password"]')].find(visible);
  if (!user || !pass) return 'waiting';

  const setValue = (el, value) => {{
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
    setter.call(el, value);
    el.dispatchEvent(new Event('input', {{bubbles: true}}));
    el.dispatchEvent(new Event('change', {{bubbles: true}}));
  }};
  setValue(user, {username_json});
  setValue(pass, {password_json});

  const buttons = [...document.querySelectorAll('button, input[type="submit"], input[type="button"], a')];
  const login = document.querySelector('#login, #loginButton, .login-button, .login-btn')
    || buttons.find(el => /登录|登\s*录|login/i.test((el.innerText || el.value || '').trim()));
  if (!login || !visible(login)) return 'waiting';
  window.__campusLinkSubmitted = true;
  login.click();
  return 'submitted';
}})();
"""
        return script

    def _handle_script_result(self, result: object) -> None:
        """处理注入脚本结果并清除内存中的明文密码。"""

        if not self._active or result not in {"submitted", "already_online"}:
            return
        self._active = False
        self._timer.stop()
        self._password = ""
        if result == "already_online":
            self.already_online.emit("校园网账号当前已经在线")
        else:
            self.submitted.emit("登录信息已提交，正在验证网络")

    def _finish_failed(self, *, message: str) -> None:
        """终止当前登录流程、清除密码并发送失败信号。"""

        self._active = False
        self._timer.stop()
        self._password = ""
        self.failed.emit(message)


class ManualLoginDialog(QDialog):
    """展示完整校园网门户，供自动登录失败时手动处理。"""

    def __init__(self, *, profile: QWebEngineProfile, parent: QWidget | None = None) -> None:
        """使用认证器共享的浏览配置创建门户窗口。"""

        super().__init__(parent)
        self.setWindowTitle("校园网登录页")
        self.resize(900, 680)
        self.view = QWebEngineView(self)
        self.view.setPage(QWebEnginePage(profile, self.view))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.view)

    def open_portal(self) -> None:
        """加载校园网门户并将窗口置于前台。"""

        self.view.load(QUrl(PORTAL_URL))
        self.show()
        self.raise_()
        self.activateWindow()
