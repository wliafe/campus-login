from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings

from campus_login.constants import (
    AUTOSTART_REGISTRY_NAME,
    KEYRING_SERVICE,
    LEGACY_AUTOSTART_REGISTRY_NAME,
    LEGACY_KEYRING_SERVICE,
)
from campus_login.models import AppConfig, CheckOutcome, EventCode
from campus_login.network import CredentialInvalidError, CredentialUnavailableError
from campus_login.settings import (
    CredentialStore,
    SettingsStore,
    migrate_from_campus_link,
    resolve_migrated_username,
)
from campus_login.startup import AutostartManager


class _FakeKeyring:
    def __init__(self, *, fail_write_service: str | None = None) -> None:
        self.values: dict[tuple[str, str], str] = {}
        self.fail_write_service = fail_write_service

    def get_password(self, service: str, username: str) -> str | None:
        return self.values.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        if self.fail_write_service == service:
            raise RuntimeError("write denied")
        self.values[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        self.values.pop((service, username), None)


class _BrokenKeyring:
    def get_password(self, *_args: object) -> str | None:
        raise RuntimeError("vault unavailable")


class _FakeRegistryBackend:
    def __init__(self, initial: dict[str, str] | None = None) -> None:
        self.entries = dict(initial or {})

    def get_value(self, name: str) -> str | None:
        return self.entries.get(name)

    def set_value(self, name: str, value: str) -> None:
        self.entries[name] = value

    def delete_value(self, name: str) -> None:
        self.entries.pop(name, None)


def _write_legacy_ini(path: Path, *, username: str, carrier: str, autostart: bool) -> SettingsStore:
    raw = QSettings(str(path), QSettings.Format.IniFormat)
    raw.setValue("username", username)
    raw.setValue("carrier", carrier)
    raw.setValue("autostart", autostart)
    raw.sync()
    return SettingsStore(ini_path=path)


def test_settings_config_and_state_round_trip(tmp_path: Path) -> None:
    store = SettingsStore(ini_path=tmp_path / "settings.ini")
    cfg = AppConfig(username="alice", autostart=True, check_interval_seconds=420, debounce_seconds=1.5, request_timeout_seconds=8)
    store.save_config(config=cfg)
    assert store.load_config() == cfg

    now = datetime(2026, 12, 16, 8, 0, 0, tzinfo=UTC)
    store.record_outcome(
        CheckOutcome(
            event_code=EventCode.AUTH_VERIFIED,
            auth_verified_change=True,
            verified_username="alice",
            network_online=True,
            timestamp=now,
        )
    )
    state = store.load_state()
    assert state.last_event == EventCode.AUTH_VERIFIED
    assert state.last_event_time == now
    assert state.auth_verified is True
    assert state.verified_username == "alice"


def test_credential_store_distinguishes_unavailable_vs_empty() -> None:
    backend = _FakeKeyring()
    store = CredentialStore(backend=backend)
    store.set_password(username="student", password="secret")
    assert store.read_password(username="student") == "secret"
    store.delete_password(username="student")
    with pytest.raises(CredentialInvalidError):
        store.read_password(username="student")

    broken_store = CredentialStore(backend=_BrokenKeyring())
    assert broken_store.get_password(username="student") == ""
    with pytest.raises(CredentialUnavailableError):
        broken_store.read_password(username="student")


def test_resolve_migrated_username_never_appends_xyw_for_campus() -> None:
    assert resolve_migrated_username(username="2024001", legacy_carrier="campus") == ("2024001", "")
    assert resolve_migrated_username(username="2024001", legacy_carrier="other") == ("2024001", "")
    assert resolve_migrated_username(username="2024001", legacy_carrier="telecom") == ("2024001@dx", "@dx")
    assert resolve_migrated_username(username="2024001", legacy_carrier="unicom") == ("2024001@lt", "@lt")
    assert resolve_migrated_username(username="2024001@dx", legacy_carrier="telecom") == ("2024001@dx", "")


def test_migrate_from_campus_link_is_idempotent_and_cleans_legacy_after_verify(tmp_path: Path) -> None:
    keyring_backend = _FakeKeyring()
    keyring_backend.set_password(LEGACY_KEYRING_SERVICE, "student01", "pw123")
    reg_backend = _FakeRegistryBackend({LEGACY_AUTOSTART_REGISTRY_NAME: r'"C:\Old\CampusLink.exe" --autostart'})

    legacy_settings = _write_legacy_ini(tmp_path / "legacy.ini", username="student01", carrier="campus", autostart=True)
    new_settings = SettingsStore(ini_path=tmp_path / "new.ini")
    new_creds = CredentialStore(service=KEYRING_SERVICE, backend=keyring_backend)
    legacy_creds = CredentialStore(service=LEGACY_KEYRING_SERVICE, backend=keyring_backend)
    autostart = AutostartManager(
        backend=reg_backend,
        command_builder=lambda: r'"C:\App\CampusLogin.exe" --autostart',
    )

    first = migrate_from_campus_link(
        new_settings=new_settings,
        new_credentials=new_creds,
        autostart_manager=autostart,
        legacy_settings=legacy_settings,
        legacy_credentials=legacy_creds,
    )
    assert first.migrated is True
    assert first.username_migrated is True
    assert first.password_migrated is True
    assert first.autostart_migrated is True
    assert first.migrated_username == "student01"
    assert first.carrier_suffix_applied == ""

    assert new_settings.load_config().username == "student01"
    assert new_settings.load_config().autostart is True
    assert new_creds.read_password(username="student01") == "pw123"
    assert legacy_creds.get_password(username="student01") == ""
    assert reg_backend.entries == {AUTOSTART_REGISTRY_NAME: r'"C:\App\CampusLogin.exe" --autostart'}
    assert new_settings.is_migrated_from_campus_link() is True

    # 幂等性: 用户更新新配置后再次运行迁移不得覆盖
    new_settings.save_config(config=AppConfig(username="new_user", autostart=False))
    second = migrate_from_campus_link(
        new_settings=new_settings,
        new_credentials=new_creds,
        autostart_manager=autostart,
        legacy_settings=legacy_settings,
        legacy_credentials=legacy_creds,
    )
    assert second.migrated is False
    assert new_settings.load_config().username == "new_user"


def test_migrate_from_campus_link_preserves_telecom_suffix_and_retries_on_keyring_error(tmp_path: Path) -> None:
    failing_backend = _FakeKeyring(fail_write_service=KEYRING_SERVICE)
    failing_backend.set_password(LEGACY_KEYRING_SERVICE, "tel01", "secret")
    reg_backend = _FakeRegistryBackend()

    legacy_settings = _write_legacy_ini(tmp_path / "legacy.ini", username="tel01", carrier="telecom", autostart=False)
    new_settings = SettingsStore(ini_path=tmp_path / "new.ini")
    autostart = AutostartManager(backend=reg_backend, command_builder=lambda: "CampusLogin.exe --autostart")

    failed_run = migrate_from_campus_link(
        new_settings=new_settings,
        new_credentials=CredentialStore(service=KEYRING_SERVICE, backend=failing_backend),
        autostart_manager=autostart,
        legacy_settings=legacy_settings,
        legacy_credentials=CredentialStore(service=LEGACY_KEYRING_SERVICE, backend=failing_backend),
    )
    assert failed_run.migrated is False
    assert failing_backend.get_password(LEGACY_KEYRING_SERVICE, "tel01") == "secret"
    assert new_settings.is_migrated_from_campus_link() is False

    # 凭据后端恢复后应可安全重试并迁移为 tel01@dx
    failing_backend.fail_write_service = None
    retry_run = migrate_from_campus_link(
        new_settings=new_settings,
        new_credentials=CredentialStore(service=KEYRING_SERVICE, backend=failing_backend),
        autostart_manager=autostart,
        legacy_settings=legacy_settings,
        legacy_credentials=CredentialStore(service=LEGACY_KEYRING_SERVICE, backend=failing_backend),
    )
    assert retry_run.migrated is True
    assert retry_run.migrated_username == "tel01@dx"
    assert retry_run.carrier_suffix_applied == "@dx"
    assert failing_backend.get_password(KEYRING_SERVICE, "tel01@dx") == "secret"
    assert failing_backend.get_password(LEGACY_KEYRING_SERVICE, "tel01") is None
