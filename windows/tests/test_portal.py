from campus_link.portal import PortalAuthenticator


def test_login_script_prefers_drcom_api_and_preserves_credentials() -> None:
    """注入脚本应调用门户 API，并安全编码账号、密码和服务后缀。"""

    script = PortalAuthenticator._build_login_script(username='student"name', password="p</script>ass", carrier_id="2", account_suffix="@dx")

    assert "window.login.init" in script
    assert 'DDDDD: {value: "student\\"name"}' in script
    assert 'upass: {value: "p</script>ass"}' in script
    assert 'const accountSuffix = "@dx"' in script


def test_login_script_ignores_hidden_fields_in_form_fallback() -> None:
    """兼容回退应选择可见输入框，避免再次命中门户隐藏表单。"""

    script = PortalAuthenticator._build_login_script(username="student", password="secret", carrier_id="1", account_suffix="@xyw")

    assert "].find(visible)" in script
    assert "if (!user || !pass) return 'waiting'" in script
