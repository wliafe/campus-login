from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum

from .constants import (
    BUNDLE_SCRIPT_PATH,
    DEFAULT_CHECK_INTERVAL_SECONDS,
    DEFAULT_DEBOUNCE_SECONDS,
    DEFAULT_REQUEST_TIMEOUT_SECONDS,
    MAX_CHECK_INTERVAL_SECONDS,
    MAX_DEBOUNCE_SECONDS,
    MAX_REDIRECT_HOPS,
    MAX_REQUEST_TIMEOUT_SECONDS,
    MIN_CHECK_INTERVAL_SECONDS,
    MIN_DEBOUNCE_SECONDS,
    MIN_REQUEST_TIMEOUT_SECONDS,
    PORTAL_HOST,
    PROBE_HOST,
    PROBE_URL,
    VERSION_SCRIPT_PATH,
)


class EventCode(StrEnum):
    """结构化状态与脱敏日志事件代码（与 macOS 端保持一致）。"""

    ONLINE = "ONLINE"
    AUTH_VERIFIED = "AUTH_VERIFIED"
    ETHERNET_UNAVAILABLE = "ETHERNET_UNAVAILABLE"
    REQUEST_TIMEOUT = "REQUEST_TIMEOUT"
    REQUEST_FAILED = "REQUEST_FAILED"
    INVALID_HTTP = "INVALID_HTTP"
    REDIRECT_LOOP = "REDIRECT_LOOP"
    REDIRECT_LIMIT = "REDIRECT_LIMIT"
    PORTAL_REDIRECT_MISSING = "PORTAL_REDIRECT_MISSING"
    PORTAL_REDIRECT_REJECTED = "PORTAL_REDIRECT_REJECTED"
    PORTAL_PAGE_UNRECOGNIZED = "PORTAL_PAGE_UNRECOGNIZED"
    PORTAL_IP_MISMATCH = "PORTAL_IP_MISMATCH"
    PORTAL_AC_MISSING = "PORTAL_AC_MISSING"
    PORTAL_MAC_INVALID = "PORTAL_MAC_INVALID"
    PORTAL_CONTEXT_INVALID = "PORTAL_CONTEXT_INVALID"
    PORTAL_VERSION_MISSING = "PORTAL_VERSION_MISSING"
    PORTAL_CONFIG_FAILED = "PORTAL_CONFIG_FAILED"
    CREDENTIALS_MISSING = "CREDENTIALS_MISSING"
    KEYCHAIN_UNAVAILABLE = "KEYCHAIN_UNAVAILABLE"
    CREDENTIALS_INVALID = "CREDENTIALS_INVALID"
    AUTH_REQUEST_FAILED = "AUTH_REQUEST_FAILED"
    AUTH_REJECTED = "AUTH_REJECTED"
    AUTH_CONNECTIVITY_FAILED = "AUTH_CONNECTIVITY_FAILED"
    CREDENTIALS_UPDATED = "CREDENTIALS_UPDATED"
    CREDENTIALS_CLEARED = "CREDENTIALS_CLEARED"

    @property
    def localized_summary(self) -> str:
        return _EVENT_SUMMARIES[self]


_EVENT_SUMMARIES: dict[EventCode, str] = {
    EventCode.ONLINE: "当前已联网，无需重复认证",
    EventCode.AUTH_VERIFIED: "真实认证成功且联网复检通过",
    EventCode.ETHERNET_UNAVAILABLE: "当前暂无可用校园网 IPv4 地址",
    EventCode.REQUEST_TIMEOUT: "网络请求超时，本次未提交凭据",
    EventCode.REQUEST_FAILED: "网络请求失败，本次未提交凭据",
    EventCode.INVALID_HTTP: "收到无法解析的 HTTP 响应",
    EventCode.REDIRECT_LOOP: "认证入口出现重复跳转，已中止",
    EventCode.REDIRECT_LIMIT: "认证入口跳转次数过多，已中止",
    EventCode.PORTAL_REDIRECT_MISSING: "未获取到校园网跳转地址",
    EventCode.PORTAL_REDIRECT_REJECTED: "跳转地址不在允许的认证主机范围内",
    EventCode.PORTAL_PAGE_UNRECOGNIZED: "认证页面结构无法识别，未提交凭据",
    EventCode.PORTAL_IP_MISMATCH: "认证页面 IP 与本机地址不一致",
    EventCode.PORTAL_AC_MISSING: "认证页面缺少认证设备地址参数",
    EventCode.PORTAL_MAC_INVALID: "认证页面 MAC 参数格式异常",
    EventCode.PORTAL_CONTEXT_INVALID: "认证页面参数缺失或无效",
    EventCode.PORTAL_VERSION_MISSING: "未能获取认证页面脚本版本号",
    EventCode.PORTAL_CONFIG_FAILED: "无法获取认证页面配置，未提交凭据",
    EventCode.CREDENTIALS_MISSING: "尚未配置校园网账号",
    EventCode.KEYCHAIN_UNAVAILABLE: "无法从系统凭据管理器读取密码",
    EventCode.CREDENTIALS_INVALID: "系统凭据中的密码为空或编码异常",
    EventCode.AUTH_REQUEST_FAILED: "认证提交请求失败或超时，本轮不重试",
    EventCode.AUTH_REJECTED: "认证接口拒绝或返回异常，请检查账号密码",
    EventCode.AUTH_CONNECTIVITY_FAILED: "认证接口返回成功，但联网复检未通过",
    EventCode.CREDENTIALS_UPDATED: "已更新校园网账号与密码",
    EventCode.CREDENTIALS_CLEARED: "已清除保存的账号与密码",
}


class TriggerSource(StrEnum):
    """检测与认证流程的触发来源。"""

    STARTUP = "startup"
    MANUAL = "manual"
    NETWORK_CHANGE = "network_change"
    SYSTEM_WAKE = "system_wake"
    PERIODIC = "periodic"
    CREDENTIALS_UPDATED = "credentials_updated"


class LoginStatusKind(StrEnum):
    """与 macOS 对齐的 7 态运行状态枚举。"""

    IDLE = "idle"
    CHECKING = "checking"
    AUTHENTICATING = "authenticating"
    ONLINE = "online"
    UNCONFIGURED = "unconfigured"
    NEEDS_AUTH = "needs_auth"
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class LoginStatus:
    """运行状态及其关联上下文。"""

    kind: LoginStatusKind
    event_code: EventCode | None = None
    network_online: bool = False

    @classmethod
    def idle(cls) -> LoginStatus:
        return cls(kind=LoginStatusKind.IDLE)

    @classmethod
    def checking(cls) -> LoginStatus:
        return cls(kind=LoginStatusKind.CHECKING)

    @classmethod
    def authenticating(cls) -> LoginStatus:
        return cls(kind=LoginStatusKind.AUTHENTICATING)

    @classmethod
    def online(cls) -> LoginStatus:
        return cls(kind=LoginStatusKind.ONLINE, network_online=True)

    @classmethod
    def unconfigured(cls, *, network_online: bool = False) -> LoginStatus:
        return cls(kind=LoginStatusKind.UNCONFIGURED, network_online=network_online)

    @classmethod
    def needs_auth(cls, event_code: EventCode) -> LoginStatus:
        return cls(kind=LoginStatusKind.NEEDS_AUTH, event_code=event_code)

    @classmethod
    def error(cls, event_code: EventCode) -> LoginStatus:
        return cls(kind=LoginStatusKind.ERROR, event_code=event_code)


@dataclass(frozen=True, slots=True)
class HTTPResponse:
    """最小化 HTTP 响应模型，headers 键统一为小写。"""

    status_code: int
    headers: dict[str, str]
    body: bytes


class HTTPRequestError(Exception):
    """底层 HTTP 请求失败异常，携带确定的 EventCode 映射。"""

    def __init__(self, event_code: EventCode, message: str = "") -> None:
        super().__init__(message or event_code.value)
        self.event_code = event_code


@dataclass(frozen=True, slots=True)
class PortalContext:
    """从校园网门户页面与跳转 URL 中解析出的认证上下文。"""

    ip: str
    ac: str
    mac: str
    name: str
    url: str
    ipv6: str
    vlan: str = "0"


@dataclass(frozen=True, slots=True)
class PortalScriptConfig:
    """从 Dr.COM 4.X a41.js 提取的协议与加密配置。"""

    ep_http_port: int
    enable_https: int
    page_data_encrypt: bool
    encryption_type: str
    secret_key: str
    apg_switch: bool
    is_js_min: bool
    js_version: str | None


@dataclass(frozen=True, slots=True)
class PortalPageConfig:
    """从 /eportal/portal/page/loadConfig 提取的页面认证策略。"""

    program_index: str
    page_index: str
    login_method: int
    no_filter_acc_and_pwd: bool
    enable_r3: int
    en_md5: bool
    captcha_enable: bool
    enable_slide_verify: bool
    rcn: str


@dataclass(frozen=True, slots=True)
class PortalEndpoints:
    """校园网探测与门户端点配置。"""

    probe_url: str = PROBE_URL
    probe_host: str = PROBE_HOST
    portal_host: str = PORTAL_HOST
    version_script_path: str = VERSION_SCRIPT_PATH
    bundle_script_path: str = BUNDLE_SCRIPT_PATH
    max_redirect_hops: int = MAX_REDIRECT_HOPS

    @property
    def allowed_redirect_hosts(self) -> tuple[str, str]:
        return (self.portal_host, self.probe_host)

    @property
    def version_script_url(self) -> str:
        path = self.version_script_path if self.version_script_path.startswith("/") else f"/{self.version_script_path}"
        return f"http://{self.portal_host}{path}"

    @property
    def bundle_script_url(self) -> str:
        path = self.bundle_script_path if self.bundle_script_path.startswith("/") else f"/{self.bundle_script_path}"
        return f"http://{self.portal_host}{path}"


@dataclass(slots=True, kw_only=True)
class AppConfig:
    """不含密码的持久化应用配置。"""

    username: str = ""
    autostart: bool = False
    check_interval_seconds: int = DEFAULT_CHECK_INTERVAL_SECONDS
    debounce_seconds: float = DEFAULT_DEBOUNCE_SECONDS
    request_timeout_seconds: int = DEFAULT_REQUEST_TIMEOUT_SECONDS
    local_ip_override: str = ""

    @property
    def effective_check_interval_seconds(self) -> int:
        return min(max(int(self.check_interval_seconds), MIN_CHECK_INTERVAL_SECONDS), MAX_CHECK_INTERVAL_SECONDS)

    @property
    def effective_debounce_seconds(self) -> float:
        return min(max(float(self.debounce_seconds), MIN_DEBOUNCE_SECONDS), MAX_DEBOUNCE_SECONDS)

    @property
    def effective_request_timeout_seconds(self) -> int:
        return min(max(int(self.request_timeout_seconds), MIN_REQUEST_TIMEOUT_SECONDS), MAX_REQUEST_TIMEOUT_SECONDS)

    @property
    def effective_local_ip_override(self) -> str:
        return self.local_ip_override.strip()


@dataclass(slots=True, kw_only=True)
class AppState:
    """持久化的最近检测事件与真实认证验证标记。"""

    last_event: EventCode | None = None
    last_event_time: datetime | None = None
    auth_verified: bool = False
    verified_username: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class CheckOutcome:
    """单轮探测/认证流程的结构化输出。"""

    event_code: EventCode
    auth_verified_change: bool | None = None
    verified_username: str | None = None
    network_online: bool = False
    timestamp: datetime = field(default_factory=lambda: datetime.now(tz=UTC))


@dataclass(frozen=True, slots=True, kw_only=True)
class AppSnapshot:
    """供托盘与窗口渲染的只读状态快照。"""

    status: LoginStatus
    username: str
    auth_verified: bool
    verified_username: str | None
    last_event: EventCode | None
    last_event_time: datetime | None
    is_running: bool
    check_interval_seconds: int
    local_ip_override: str = ""
