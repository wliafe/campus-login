from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

import pytest

from campus_login.coordinator import CredentialConfigError, LoginCoordinator
from campus_login.logger import AppLogger
from campus_login.models import (
    EventCode,
    HTTPResponse,
    LoginStatusKind,
    TriggerSource,
)
from campus_login.network import CampusAuthenticator
from campus_login.settings import CredentialStore, SettingsStore


class _MemoryKeyring:
    def __init__(self) -> None:
        self.values: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self.values.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self.values[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        self.values.pop((service, username), None)


class _StubInterface:
    def ipv4_address(self, *, override: str = "") -> str | None:
        return override or "172.19.1.78"


def test_logger_writes_sanitized_events_and_rotates(tmp_path: Path) -> None:
    log_path = tmp_path / "CampusLogin.log"
    logger = AppLogger(log_path=log_path, max_bytes=256)

    for idx in range(25):
        code = EventCode.ONLINE if idx % 2 == 0 else EventCode.AUTH_VERIFIED
        logger.log_event(code, trigger=TriggerSource.PERIODIC)
    logger.log("line1\nline2\rline3")

    backup_path = Path(f"{log_path}.1")
    assert log_path.exists()
    assert backup_path.exists()
    combined = backup_path.read_text(encoding="utf-8") + log_path.read_text(encoding="utf-8")
    assert "event=" in combined
    assert "trigger=periodic" in combined
    assert "line1 line2 line3" in combined


def test_logger_rejects_symlink_via_mock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    log_path = tmp_path / "CampusLogin.log"
    log_path.write_text("original", encoding="utf-8")
    monkeypatch.setattr(Path, "is_symlink", lambda self: self == log_path)

    AppLogger(log_path=log_path).log("should-not-write")
    assert log_path.read_text(encoding="utf-8") == "original"


def test_logger_rejects_real_symlink(tmp_path: Path) -> None:
    decoy = tmp_path / "decoy.log"
    decoy.write_text("original", encoding="utf-8")
    symlink_log = tmp_path / "symlink.log"
    try:
        symlink_log.symlink_to(decoy)
    except OSError as exc:
        if sys.platform == "win32" and getattr(exc, "winerror", None) == 1314:
            pytest.skip("Creating symlinks on Windows requires elevated privileges or Developer Mode (WinError 1314)")
        raise

    AppLogger(log_path=symlink_log).log("should-not-write")
    assert decoy.read_text(encoding="utf-8") == "original"


def test_coordinator_debounce_mutual_exclusion_and_credential_lifecycle(tmp_path: Path) -> None:
    settings = SettingsStore(ini_path=tmp_path / "settings.ini")
    backend = _MemoryKeyring()
    creds = CredentialStore(backend=backend)
    logger = AppLogger(log_path=tmp_path / "test.log")

    lock = threading.Lock()
    active_calls = 0
    max_concurrent = 0
    total_calls = 0
    first_started = threading.Event()
    release_first = threading.Event()
    block_first = False

    class _ControlledHTTP:
        def get(self, *, url: str, referer: str | None, timeout_seconds: int, source_ip: str = "") -> HTTPResponse:
            nonlocal active_calls, max_concurrent, total_calls
            with lock:
                active_calls += 1
                max_concurrent = max(max_concurrent, active_calls)
                total_calls += 1
                should_block = block_first and total_calls == 1
            if should_block:
                first_started.set()
                release_first.wait(timeout=5.0)
            with lock:
                active_calls -= 1
            return HTTPResponse(200, {}, b"<title>Success</title><body>Success</body>")

    auth = CampusAuthenticator(
        credential_store=creds,
        http_client=_ControlledHTTP(),
        interface_provider=_StubInterface(),
        sleep=lambda _s: None,
    )
    coordinator = LoginCoordinator(
        settings_store=settings,
        credential_store=creds,
        authenticator=auth,
        logger=logger,
    )

    try:
        # 短时间内多次防抖触发应合并为 1 次
        for _ in range(5):
            coordinator.schedule_debounced_check(trigger=TriggerSource.NETWORK_CHANGE, delay=0.08)

        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            if total_calls >= 1 and not coordinator.snapshot().is_running:
                break
            time.sleep(0.02)
        time.sleep(0.15)
        assert total_calls == 1

        # 并发触发必须串行执行, 且最多合并为 1 次后续补跑
        with lock:
            total_calls = 0
            block_first = True
        coordinator.trigger_now(TriggerSource.MANUAL)
        assert first_started.wait(timeout=2.0)

        for _ in range(4):
            coordinator.trigger_now(TriggerSource.PERIODIC)
        time.sleep(0.08)
        assert max_concurrent == 1

        release_first.set()
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            if total_calls == 2 and not coordinator.snapshot().is_running:
                break
            time.sleep(0.02)
        time.sleep(0.1)
        assert total_calls == 2
        assert max_concurrent == 1

        # 凭据校验、更新与清理事务
        assert coordinator.save_credentials(username="bad user", password="pw") == CredentialConfigError.INVALID_USERNAME
        assert coordinator.save_credentials(username="user1", password="") == CredentialConfigError.EMPTY_PASSWORD
        assert coordinator.save_credentials(username="user1", password="pw1") is None
        assert creds.read_password(username="user1") == "pw1"
        assert settings.load_config().username == "user1"

        assert coordinator.save_credentials(username="user2", password="pw2") is None
        assert creds.get_password(username="user1") == ""
        assert creds.read_password(username="user2") == "pw2"

        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and coordinator.snapshot().is_running:
            time.sleep(0.02)

        coordinator.clear_credentials()
        assert creds.get_password(username="user2") == ""
        assert settings.load_config().username == ""
        assert coordinator.snapshot().status.kind == LoginStatusKind.UNCONFIGURED
    finally:
        coordinator.shutdown()
