from __future__ import annotations

from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import keyring
from PySide6.QtCore import QSettings

from .constants import (
    APP_NAME,
    DEFAULT_CHECK_INTERVAL_SECONDS,
    DEFAULT_DEBOUNCE_SECONDS,
    DEFAULT_REQUEST_TIMEOUT_SECONDS,
    KEYRING_SERVICE,
    LEGACY_APP_NAME,
    LEGACY_CARRIER_SUFFIXES,
    LEGACY_KEYRING_SERVICE,
    LEGACY_ORGANIZATION,
    ORGANIZATION,
)
from .models import AppConfig, AppState, CheckOutcome, EventCode
from .network import CredentialInvalidError, CredentialUnavailableError
from .startup import AutostartManager

_MIGRATED_KEY = "migrated_from_campus_link"


class CredentialStore:
    """通过操作系统凭据库保存密码，绝不将密码写入 QSettings 或日志。"""

    def __init__(self, *, service: str = KEYRING_SERVICE, backend: object = keyring) -> None:
        self.service = service
        self._backend = backend

    def read_password(self, *, username: str) -> str:
        """读取指定账号密码；后端异常或空密码分别抛出明确异常供认证状态机区分。"""

        if not username:
            raise CredentialInvalidError("账号不能为空")
        try:
            password = self._backend.get_password(self.service, username)
        except Exception as exc:
            raise CredentialUnavailableError("系统凭据库不可用") from exc
        if not isinstance(password, str) or not password:
            raise CredentialInvalidError("系统凭据为空")
        return password

    def get_password(self, *, username: str) -> str:
        """面向界面的安全读取，凭据缺失或异常时返回空字符串。"""

        if not username:
            return ""
        try:
            password = self._backend.get_password(self.service, username)
        except Exception:
            return ""
        return password if isinstance(password, str) else ""

    def set_password(self, *, username: str, password: str) -> None:
        if not username:
            raise ValueError("账号不能为空")
        self._backend.set_password(self.service, username, password)

    def delete_password(self, *, username: str) -> None:
        if not username:
            return
        with suppress(Exception):
            self._backend.delete_password(self.service, username)


class SettingsStore:
    """使用 QSettings 持久化不含敏感信息的应用配置、最近事件与验证标记。"""

    def __init__(
        self,
        *,
        organization: str = ORGANIZATION,
        application: str = APP_NAME,
        ini_path: Path | None = None,
    ) -> None:
        if ini_path is None:
            self._settings = QSettings(organization, application)
        else:
            self._settings = QSettings(str(ini_path), QSettings.Format.IniFormat)

    def load_config(self) -> AppConfig:
        return AppConfig(
            username=str(self._settings.value("username", "") or "").strip(),
            autostart=_parse_bool(self._settings.value("autostart", False)),
            check_interval_seconds=_parse_int(
                self._settings.value("check_interval_seconds", DEFAULT_CHECK_INTERVAL_SECONDS),
                DEFAULT_CHECK_INTERVAL_SECONDS,
            ),
            debounce_seconds=_parse_float(
                self._settings.value("debounce_seconds", DEFAULT_DEBOUNCE_SECONDS),
                DEFAULT_DEBOUNCE_SECONDS,
            ),
            request_timeout_seconds=_parse_int(
                self._settings.value("request_timeout_seconds", DEFAULT_REQUEST_TIMEOUT_SECONDS),
                DEFAULT_REQUEST_TIMEOUT_SECONDS,
            ),
            local_ip_override=str(self._settings.value("local_ip_override", "") or "").strip(),
        )

    def save_config(self, *, config: AppConfig) -> None:
        self._settings.setValue("username", config.username)
        self._settings.setValue("autostart", config.autostart)
        self._settings.setValue("check_interval_seconds", config.effective_check_interval_seconds)
        self._settings.setValue("debounce_seconds", config.effective_debounce_seconds)
        self._settings.setValue("request_timeout_seconds", config.effective_request_timeout_seconds)
        self._settings.setValue("local_ip_override", config.effective_local_ip_override)
        self._settings.sync()

    def load_state(self) -> AppState:
        raw_event = self._settings.value("state/last_event", "")
        last_event: EventCode | None = None
        if isinstance(raw_event, str) and raw_event:
            with suppress(ValueError):
                last_event = EventCode(raw_event)

        raw_time = self._settings.value("state/last_event_time", "")
        last_event_time: datetime | None = None
        if isinstance(raw_time, str) and raw_time:
            with suppress(ValueError):
                last_event_time = datetime.fromisoformat(raw_time)

        raw_verified_user = self._settings.value("state/verified_username", "")
        verified_username = str(raw_verified_user) if raw_verified_user else None

        return AppState(
            last_event=last_event,
            last_event_time=last_event_time,
            auth_verified=_parse_bool(self._settings.value("state/auth_verified", False)),
            verified_username=verified_username,
        )

    def save_state(self, *, state: AppState) -> None:
        self._settings.setValue("state/last_event", state.last_event.value if state.last_event else "")
        self._settings.setValue(
            "state/last_event_time",
            state.last_event_time.isoformat() if state.last_event_time else "",
        )
        self._settings.setValue("state/auth_verified", state.auth_verified)
        self._settings.setValue("state/verified_username", state.verified_username or "")
        self._settings.sync()

    def record_outcome(self, outcome: CheckOutcome) -> AppState:
        state = self.load_state()
        state.last_event = outcome.event_code
        state.last_event_time = outcome.timestamp
        if outcome.auth_verified_change is not None:
            state.auth_verified = outcome.auth_verified_change
            state.verified_username = outcome.verified_username if outcome.auth_verified_change else None
        self.save_state(state=state)
        return state

    def reset_verification(self, *, event: EventCode | None = None, timestamp: datetime | None = None) -> AppState:
        state = self.load_state()
        state.auth_verified = False
        state.verified_username = None
        if event is not None:
            state.last_event = event
            state.last_event_time = timestamp
        self.save_state(state=state)
        return state

    def is_migrated_from_campus_link(self) -> bool:
        return _parse_bool(self._settings.value(_MIGRATED_KEY, False))

    def mark_migrated_from_campus_link(self) -> None:
        self._settings.setValue(_MIGRATED_KEY, True)
        self._settings.sync()

    def raw_value(self, key: str, default: object = "") -> object:
        return self._settings.value(key, default)


@dataclass(frozen=True, slots=True)
class MigrationResult:
    """描述旧版 CampusLink 首次迁移的执行结果。"""

    migrated: bool
    username_migrated: bool = False
    password_migrated: bool = False
    autostart_migrated: bool = False
    migrated_username: str = ""
    carrier_suffix_applied: str = ""


def resolve_migrated_username(*, username: str, legacy_carrier: str) -> tuple[str, str]:
    """将旧版 CampusLink 账号和运营商选项转换为纯 HTTP Dr.COM 4.X 直接提交的账号。

    - 旧默认 `campus` 与 `other` 均**不追加** `@xyw` 等后缀，与现网 Dr.COM 4.X 及 macOS 保持一致；
    - 仅当旧配置显式选择了电信（`telecom` -> `@dx`）或联通（`unicom` -> `@lt`）且账号本身未包含 `@` 时，
      才将对应后缀迁移到账号中，避免旧电信/联通用户升级后登录失效。
    """

    cleaned = username.strip()
    if not cleaned:
        return "", ""
    suffix = LEGACY_CARRIER_SUFFIXES.get(legacy_carrier.strip().lower(), "")
    if suffix and "@" not in cleaned:
        return f"{cleaned}{suffix}", suffix
    return cleaned, ""


def migrate_from_campus_link(
    *,
    new_settings: SettingsStore,
    new_credentials: CredentialStore,
    autostart_manager: AutostartManager,
    legacy_settings: SettingsStore | None = None,
    legacy_credentials: CredentialStore | None = None,
) -> MigrationResult:
    """幂等地将旧版 CampusLink 配置、凭据与开机自启迁移到 CampusLogin。"""

    if new_settings.is_migrated_from_campus_link():
        return MigrationResult(migrated=False)

    current_config = new_settings.load_config()
    if current_config.username:
        new_settings.mark_migrated_from_campus_link()
        return MigrationResult(migrated=False)

    legacy_store = legacy_settings or SettingsStore(
        organization=LEGACY_ORGANIZATION,
        application=LEGACY_APP_NAME,
    )
    legacy_creds = legacy_credentials or CredentialStore(service=LEGACY_KEYRING_SERVICE)

    legacy_username = str(legacy_store.raw_value("username", "") or "").strip()
    legacy_carrier = str(legacy_store.raw_value("carrier", "") or "").strip()
    legacy_autostart_flag = _parse_bool(legacy_store.raw_value("autostart", False))
    legacy_run_exists = autostart_manager.has_legacy_entry()

    if not legacy_username and not legacy_autostart_flag and not legacy_run_exists:
        new_settings.mark_migrated_from_campus_link()
        return MigrationResult(migrated=False)

    migrated_username, suffix_applied = resolve_migrated_username(
        username=legacy_username,
        legacy_carrier=legacy_carrier,
    )

    password_migrated = False
    if legacy_username:
        legacy_password = legacy_creds.get_password(username=legacy_username)
        if legacy_password:
            try:
                new_credentials.set_password(username=migrated_username, password=legacy_password)
                verified_password = new_credentials.read_password(username=migrated_username)
            except Exception:
                # 凭据写入或回读校验失败时不删除旧凭据且不打完成标记, 以便下次启动安全重试.
                return MigrationResult(migrated=False)
            if verified_password != legacy_password:
                return MigrationResult(migrated=False)
            legacy_creds.delete_password(username=legacy_username)
            password_migrated = True

    autostart_migrated = autostart_manager.migrate_legacy_entry()

    current_config.username = migrated_username
    current_config.autostart = legacy_autostart_flag or autostart_migrated or autostart_manager.is_enabled()
    new_settings.save_config(config=current_config)
    new_settings.mark_migrated_from_campus_link()

    return MigrationResult(
        migrated=True,
        username_migrated=bool(migrated_username),
        password_migrated=password_migrated,
        autostart_migrated=autostart_migrated,
        migrated_username=migrated_username,
        carrier_suffix_applied=suffix_applied,
    )


def _parse_bool(value: object) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes"}


def _parse_int(value: object, fallback: int) -> int:
    try:
        return int(str(value).strip())
    except (ValueError, TypeError):
        return fallback


def _parse_float(value: object, fallback: float) -> float:
    try:
        return float(str(value).strip())
    except (ValueError, TypeError):
        return fallback
