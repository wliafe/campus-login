from __future__ import annotations

import threading
from collections.abc import Callable
from datetime import UTC, datetime
from enum import StrEnum

from .logger import AppLogger
from .models import (
    AppSnapshot,
    CheckOutcome,
    EventCode,
    LoginStatus,
    TriggerSource,
)
from .network import CampusAuthenticator
from .portal import validate_username
from .settings import CredentialStore, SettingsStore


class CredentialConfigError(StrEnum):
    """凭据与配置保存校验错误枚举。"""

    INVALID_USERNAME = "invalid_username"
    EMPTY_PASSWORD = "empty_password"
    KEYCHAIN_FAILED = "keychain_failed"
    STORAGE_FAILED = "storage_failed"


def derive_status(*, outcome: CheckOutcome, has_username: bool) -> LoginStatus:
    """按与 macOS LoginCoordinator.deriveStatus 一致的规则推导 7 态运行状态。"""

    if not has_username:
        return LoginStatus.unconfigured(network_online=outcome.network_online)
    if outcome.event_code in {EventCode.ONLINE, EventCode.AUTH_VERIFIED}:
        return LoginStatus.online()
    if outcome.event_code in {
        EventCode.CREDENTIALS_MISSING,
        EventCode.KEYCHAIN_UNAVAILABLE,
        EventCode.CREDENTIALS_INVALID,
        EventCode.AUTH_REJECTED,
        EventCode.AUTH_CONNECTIVITY_FAILED,
    }:
        return LoginStatus.needs_auth(outcome.event_code)
    return LoginStatus.error(outcome.event_code)


class LoginCoordinator:
    """负责串行互斥调度、事件防抖、低频兜底巡检与凭据事务管理。"""

    def __init__(
        self,
        *,
        settings_store: SettingsStore,
        credential_store: CredentialStore,
        authenticator: CampusAuthenticator,
        logger: AppLogger,
    ) -> None:
        self._settings_store = settings_store
        self._credential_store = credential_store
        self._authenticator = authenticator
        self._logger = logger

        self._lock = threading.Lock()
        self._is_running = False
        self._is_shut_down = False
        self._pending_trigger: TriggerSource | None = None
        self._debounce_timer: threading.Timer | None = None
        self._periodic_timer: threading.Timer | None = None

        self.on_state_change: Callable[[], None] | None = None

        config = self._settings_store.load_config()
        state = self._settings_store.load_state()
        has_username = validate_username(config.username) is not None
        if not has_username:
            self._current_status = LoginStatus.unconfigured(network_online=False)
        elif state.last_event is not None:
            dummy_outcome = CheckOutcome(
                event_code=state.last_event,
                network_online=state.last_event in {EventCode.ONLINE, EventCode.AUTH_VERIFIED},
                timestamp=state.last_event_time or datetime.now(tz=UTC),
            )
            self._current_status = derive_status(outcome=dummy_outcome, has_username=True)
        else:
            self._current_status = LoginStatus.idle()

    def snapshot(self) -> AppSnapshot:
        config = self._settings_store.load_config()
        state = self._settings_store.load_state()
        with self._lock:
            return AppSnapshot(
                status=self._current_status,
                username=config.username,
                auth_verified=state.auth_verified,
                verified_username=state.verified_username,
                last_event=state.last_event,
                last_event_time=state.last_event_time,
                is_running=self._is_running,
                check_interval_seconds=config.effective_check_interval_seconds,
                local_ip_override=config.effective_local_ip_override,
            )

    def start_periodic_checks(self) -> None:
        with self._lock:
            self._schedule_periodic_locked()

    def reload_schedule(self) -> None:
        with self._lock:
            self._schedule_periodic_locked()

    def trigger_now(self, trigger: TriggerSource) -> None:
        self._enqueue_or_start(trigger)

    def schedule_debounced_check(self, *, trigger: TriggerSource, delay: float | None = None) -> None:
        resolved_delay = (
            delay if delay is not None else self._settings_store.load_config().effective_debounce_seconds
        )
        with self._lock:
            if self._is_shut_down:
                return
            if self._debounce_timer is not None:
                self._debounce_timer.cancel()
            timer = threading.Timer(max(0.0, resolved_delay), self._fire_debounced, args=(trigger,))
            timer.daemon = True
            self._debounce_timer = timer
            timer.start()

    def save_credentials(
        self,
        *,
        username: str,
        password: str,
        check_interval_seconds: int | None = None,
        autostart: bool | None = None,
    ) -> CredentialConfigError | None:
        validated_username = validate_username(username)
        if validated_username is None:
            return CredentialConfigError.INVALID_USERNAME
        if not password:
            return CredentialConfigError.EMPTY_PASSWORD

        config = self._settings_store.load_config()
        previous_username = config.username

        try:
            self._credential_store.set_password(username=validated_username, password=password)
        except Exception:
            return CredentialConfigError.KEYCHAIN_FAILED

        config.username = validated_username
        if check_interval_seconds is not None:
            config.check_interval_seconds = check_interval_seconds
        if autostart is not None:
            config.autostart = autostart

        try:
            self._settings_store.save_config(config=config)
        except Exception:
            if previous_username != validated_username:
                self._credential_store.delete_password(username=validated_username)
            return CredentialConfigError.STORAGE_FAILED

        self._settings_store.reset_verification(
            event=EventCode.CREDENTIALS_UPDATED,
            timestamp=datetime.now(tz=UTC),
        )
        if previous_username and previous_username != validated_username:
            self._credential_store.delete_password(username=previous_username)

        self._logger.log_event(EventCode.CREDENTIALS_UPDATED, trigger=TriggerSource.CREDENTIALS_UPDATED)
        with self._lock:
            if not self._is_shut_down:
                if not self._is_running:
                    self._current_status = LoginStatus.needs_auth(EventCode.CREDENTIALS_UPDATED)
                self._schedule_periodic_locked()
        self._notify_state_change()
        self._enqueue_or_start(TriggerSource.CREDENTIALS_UPDATED)
        return None

    def clear_credentials(self) -> None:
        config = self._settings_store.load_config()
        if config.username:
            self._credential_store.delete_password(username=config.username)
        config.username = ""
        self._settings_store.save_config(config=config)
        self._settings_store.reset_verification(
            event=EventCode.CREDENTIALS_CLEARED,
            timestamp=datetime.now(tz=UTC),
        )
        self._logger.log_event(EventCode.CREDENTIALS_CLEARED, trigger=TriggerSource.MANUAL)
        with self._lock:
            if not self._is_shut_down and not self._is_running:
                self._current_status = LoginStatus.unconfigured(network_online=False)
        self._notify_state_change()

    def shutdown(self) -> None:
        with self._lock:
            self._is_shut_down = True
            self._pending_trigger = None
            if self._debounce_timer is not None:
                self._debounce_timer.cancel()
                self._debounce_timer = None
            if self._periodic_timer is not None:
                self._periodic_timer.cancel()
                self._periodic_timer = None

    def _fire_debounced(self, trigger: TriggerSource) -> None:
        with self._lock:
            self._debounce_timer = None
            if self._is_shut_down:
                return
        self._enqueue_or_start(trigger)

    def _schedule_periodic_locked(self) -> None:
        if self._periodic_timer is not None:
            self._periodic_timer.cancel()
            self._periodic_timer = None
        if self._is_shut_down:
            return
        interval = self._settings_store.load_config().effective_check_interval_seconds
        timer = threading.Timer(interval, self._fire_periodic)
        timer.daemon = True
        self._periodic_timer = timer
        timer.start()

    def _fire_periodic(self) -> None:
        with self._lock:
            if self._is_shut_down:
                return
            self._schedule_periodic_locked()
        self._enqueue_or_start(TriggerSource.PERIODIC)

    def _enqueue_or_start(self, trigger: TriggerSource) -> None:
        with self._lock:
            if self._is_shut_down:
                return
            if self._is_running:
                if self._pending_trigger is None or trigger in {
                    TriggerSource.MANUAL,
                    TriggerSource.CREDENTIALS_UPDATED,
                }:
                    self._pending_trigger = trigger
                return
            self._is_running = True
            self._current_status = LoginStatus.checking()

        self._notify_state_change()
        thread = threading.Thread(
            target=self._run_worker,
            args=(trigger,),
            name="campus-login-runner",
            daemon=True,
        )
        thread.start()

    def _run_worker(self, trigger: TriggerSource) -> None:
        config = self._settings_store.load_config()

        def on_phase_change(phase: LoginStatus) -> None:
            with self._lock:
                if not self._is_running or self._is_shut_down:
                    return
                self._current_status = phase
            self._notify_state_change()

        try:
            outcome = self._authenticator.run_once(config=config, on_phase_change=on_phase_change)
        except Exception:
            outcome = CheckOutcome(event_code=EventCode.REQUEST_FAILED)

        self._settings_store.record_outcome(outcome)
        self._logger.log_event(outcome.event_code, trigger=trigger)

        next_trigger: TriggerSource | None = None
        with self._lock:
            latest_config = self._settings_store.load_config()
            has_username = validate_username(latest_config.username) is not None
            self._current_status = derive_status(outcome=outcome, has_username=has_username)
            self._is_running = False
            if not self._is_shut_down:
                next_trigger = self._pending_trigger
            self._pending_trigger = None

        self._notify_state_change()
        if next_trigger is not None:
            self._enqueue_or_start(next_trigger)

    def _notify_state_change(self) -> None:
        callback = self.on_state_change
        if callback is not None:
            callback()
