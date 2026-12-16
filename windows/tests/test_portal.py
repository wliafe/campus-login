from __future__ import annotations

import base64
from urllib.parse import parse_qs, urlparse

import pytest

from campus_login.models import (
    EventCode,
    HTTPResponse,
    PortalContext,
    PortalEndpoints,
    PortalPageConfig,
    PortalScriptConfig,
)
from campus_login.portal import (
    PortalParseError,
    build_load_config_url,
    build_login_url,
    encode_form_field,
    extract_portal_context,
    is_online_response,
    next_redirect_url,
    normalize_ipv4,
    parse_auth_success,
    parse_load_config_response,
    parse_portal_script_config,
    validate_username,
    xor_hex_encode,
    xor_key,
)


def _decode_xor_hex(hex_text: str, *, key: int) -> str:
    raw = bytes.fromhex(hex_text)
    return bytes(byte ^ key for byte in raw).decode("utf-8")


def test_online_response_requires_http_200_and_strict_apple_success() -> None:
    ok = HTTPResponse(status_code=200, headers={}, body=b"<HTML><HEAD><TITLE>Success</TITLE></HEAD><BODY>Success</BODY></HTML>")
    assert is_online_response(ok)

    partial = HTTPResponse(status_code=200, headers={}, body=b"<title>Success</title><body>Login</body>")
    assert not is_online_response(partial)

    redirect = HTTPResponse(status_code=302, headers={}, body=b"<title>Success</title><body>Success</body>")
    assert not is_online_response(redirect)


def test_redirect_extraction_and_strict_allowlist() -> None:
    allowed = ("172.16.253.3", "captive.apple.com")

    header_resp = HTTPResponse(
        status_code=302,
        headers={"location": "http://172.16.253.3/a79.htm?wlanuserip=172.18.1.2&amp;wlanacip=172.16.253.1"},
        body=b"",
    )
    assert next_redirect_url(
        response=header_resp,
        current_url="http://captive.apple.com/",
        allowed_hosts=allowed,
    ) == "http://172.16.253.3/a79.htm?wlanuserip=172.18.1.2&wlanacip=172.16.253.1"

    js_resp = HTTPResponse(
        status_code=200,
        headers={},
        body=b"<script>window.location.href='/a79.htm?wlanuserip=172.18.1.2';</script>",
    )
    assert next_redirect_url(
        response=js_resp,
        current_url="http://172.16.253.3/",
        allowed_hosts=allowed,
    ) == "http://172.16.253.3/a79.htm?wlanuserip=172.18.1.2"

    meta_resp = HTTPResponse(
        status_code=200,
        headers={},
        body=b'<meta http-equiv="refresh" content="0;url=http://172.16.253.3:80/a79.htm">',
    )
    assert next_redirect_url(
        response=meta_resp,
        current_url="http://captive.apple.com/",
        allowed_hosts=allowed,
    ) == "http://172.16.253.3:80/a79.htm"

    for bad_location in ("http://evil.example/login", "https://172.16.253.3/a79.htm", "http://172.16.253.3:8443/a79.htm"):
        bad_resp = HTTPResponse(status_code=302, headers={"location": bad_location}, body=b"")
        with pytest.raises(PortalParseError) as exc_info:
            next_redirect_url(response=bad_resp, current_url="http://captive.apple.com/", allowed_hosts=allowed)
        assert exc_info.value.event_code == EventCode.PORTAL_REDIRECT_REJECTED


def test_portal_context_parsing_and_ip_validation() -> None:
    assert normalize_ipv4("172.18.010.020") == "172.18.10.20"
    assert normalize_ipv4("0.0.0.0") is None
    assert normalize_ipv4("169.254.12.34") is None
    assert normalize_ipv4("256.1.1.1") is None

    url = "http://172.16.253.3/a79.htm?wlanuserip=172.19.1.78&wlanacip=172.16.253.1&wlanacname=NAS-1&vlanid=24"
    html = "<script>v46ip='172.19.1.78';ss4='aa:bb:cc:dd:ee:ff';myv6ip='2001:db8::1';</script>"
    ctx = extract_portal_context(url=url, html=html, local_ip="172.19.1.78")
    assert ctx == PortalContext(
        ip="172.19.1.78",
        ac="172.16.253.1",
        mac="aabbccddeeff",
        name="NAS-1",
        url=url,
        ipv6="2001:db8::1",
        vlan="24",
    )

    with pytest.raises(PortalParseError) as mismatch:
        extract_portal_context(url=url, html=html, local_ip="172.19.1.99")
    assert mismatch.value.event_code == EventCode.PORTAL_IP_MISMATCH

    with pytest.raises(PortalParseError) as ac_missing:
        extract_portal_context(url="http://172.16.253.3/a79.htm?wlanuserip=172.19.1.78", html=html, local_ip="172.19.1.78")
    assert ac_missing.value.event_code == EventCode.PORTAL_AC_MISSING

    with pytest.raises(PortalParseError) as mac_invalid:
        extract_portal_context(url=f"{url}&mac=NOT_A_MAC", html=html, local_ip="172.19.1.78")
    assert mac_invalid.value.event_code == EventCode.PORTAL_MAC_INVALID


def test_drcom4_script_config_encryption_and_response_parsing() -> None:
    assert encode_form_field("a+b c~1_-.中文") == "a%2Bb%20c~1_-.%E4%B8%AD%E6%96%87"

    v4_script = """
    var isJSMin=1;
    var enableHttps=0;
    var epHTTPPort=803;
    var page_data_encrypt='1';
    var encryption_type='1';
    var secret_key='drcom';
    var apg_switch='0';
    var page = { portal_api: window.location.protocol + '//' + window.location.hostname + ':' + ep_port + '/eportal/portal/' };
    """
    script_cfg = parse_portal_script_config(v4_script)
    assert script_cfg == PortalScriptConfig(
        ep_http_port=803,
        enable_https=0,
        page_data_encrypt=True,
        encryption_type="1",
        secret_key="drcom",
        apg_switch=False,
        is_js_min=True,
        js_version=None,
    )
    assert parse_portal_script_config("var jsVersion='3.3.2'; var page = { path: '/drcom/' };") is None

    key = xor_key("drcom")
    assert key == 119
    assert _decode_xor_hex(xor_hex_encode("dr1003", key=key), key=key) == "dr1003"

    load_cfg_payload = (
        b'dr1001({"code":1,"msg":"ok","data":{"program_index":"prog_1","page_index":"page_2",'
        b'"login_method":1,"no_filter_accandpwd":"1","enable_r3":"0","en_md5":0,"captcha_enable":"0"}});'
    )
    page_cfg = parse_load_config_response(load_cfg_payload)
    assert page_cfg.program_index == "prog_1"
    assert page_cfg.page_index == "page_2"
    assert page_cfg.no_filter_acc_and_pwd is True
    assert page_cfg.captcha_enable is False

    endpoints = PortalEndpoints()
    ctx = PortalContext(
        ip="172.18.150.54",
        ac="172.16.253.1",
        mac="000000000000",
        name="",
        url="http://172.16.253.3/a79.htm?wlanuserip=172.18.150.54&wlanacip=172.16.253.1",
        ipv6="",
        vlan="12",
    )
    load_url = build_load_config_url(endpoints=endpoints, port=803, context=ctx, js_version="4.5.2", nonce=2468)
    assert load_url.startswith("http://172.16.253.3:803/eportal/portal/page/loadConfig?callback=dr1001&")
    assert "wlan_vlan_id=12" in load_url
    assert load_url.endswith("v=2468&lang=zh")

    encrypted_url = build_login_url(
        endpoints=endpoints,
        script_config=script_cfg,
        page_config=page_cfg,
        context=ctx,
        username="student01",
        password="p@ss=1",
        js_version="4.5.2",
        nonce=4321,
    )
    assert encrypted_url.startswith("http://172.16.253.3:803/eportal/portal/login?")
    assert "encrypt=1" in encrypted_url
    assert "student01" not in encrypted_url
    assert "p%40ss" not in encrypted_url

    params = {k: v[0] for k, v in parse_qs(urlparse(encrypted_url).query, keep_blank_values=True).items()}
    account_b64 = _decode_xor_hex(params["user_account"], key=key)
    password_b64 = _decode_xor_hex(params["user_password"], key=key)
    assert base64.b64decode(account_b64).decode("utf-8") == "student01"
    assert base64.b64decode(password_b64).decode("utf-8") == "p@ss=1"
    assert _decode_xor_hex(params["callback"], key=key) == "dr1003"

    plain_script = PortalScriptConfig(803, 0, False, "1", "drcom", False, True, "4.5.2")
    plain_page = PortalPageConfig("p", "i", 1, False, 0, False, False, False, "")
    plain_url = build_login_url(
        endpoints=endpoints,
        script_config=plain_script,
        page_config=plain_page,
        context=ctx,
        username="student01",
        password="pw",
        js_version="4.5.2",
        nonce=999,
    )
    assert "encrypt=1" not in plain_url
    assert "is_base64encode=0" in plain_url
    assert "user_account=student01" in plain_url

    assert parse_auth_success(b'{"result":"1"}') is True
    assert parse_auth_success('dr1003({"result":1,"msg":"认证成功"});'.encode()) is True
    assert parse_auth_success(b'dr0001({"result":"ok"})') is True
    assert parse_auth_success('dr1003({"result":"1","msg":"成功"});'.encode("gb18030")) is True
    assert parse_auth_success(b'{"result":"0"}') is False
    assert parse_auth_success(b'{"result":true}') is False

    for bad_payload in (b"alert('xss');", b'campus_login({"result":1});'):
        with pytest.raises(PortalParseError) as exc_info:
            parse_auth_success(bad_payload)
        assert exc_info.value.event_code == EventCode.AUTH_REJECTED


def test_validate_username_rules() -> None:
    assert validate_username("  student01 ") == "student01"
    assert validate_username("") is None
    assert validate_username("bad user") is None
    assert validate_username("a" * 31) is None
