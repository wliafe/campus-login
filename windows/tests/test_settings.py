from campus_link.settings import AppConfig, CredentialStore, SettingsStore


class FakeKeyring:
    """在内存中模拟系统凭据库的正常行为。"""

    def __init__(self) -> None:
        """初始化空的账号凭据映射。"""

        self.values = {}

    def get_password(self, service, username):
        """返回指定服务和账号对应的密码。"""

        return self.values.get((service, username))

    def set_password(self, service, username, password):
        """保存指定服务和账号对应的密码。"""

        self.values[(service, username)] = password

    def delete_password(self, service, username):
        """删除指定服务和账号对应的密码。"""

        del self.values[(service, username)]


class BrokenKeyring:
    """模拟无法读取凭据的异常后端。"""

    def get_password(self, *_args):
        """始终抛出后端不可用异常。"""

        raise RuntimeError("vault unavailable")


def test_settings_round_trip(tmp_path) -> None:
    """应用配置应能完整写入并从 INI 文件读回。"""

    store = SettingsStore(ini_path=tmp_path / "settings.ini")
    expected = AppConfig(username="student", carrier="telecom", autostart=True)
    store.save(config=expected)
    assert store.load() == expected


def test_credentials_round_trip() -> None:
    """凭据应能通过后端完成保存、读取和删除。"""

    backend = FakeKeyring()
    store = CredentialStore(backend=backend)
    store.set_password(username="student", password="secret")
    assert store.get_password(username="student") == "secret"
    store.delete_password(username="student")
    assert store.get_password(username="student") == ""


def test_credentials_fail_closed() -> None:
    """凭据后端异常时不得泄漏异常或返回不可信内容。"""

    assert CredentialStore(backend=BrokenKeyring()).get_password(username="student") == ""
