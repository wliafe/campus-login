from __future__ import annotations

import urllib.request
from dataclasses import dataclass
from unittest.mock import patch

import pytest

from campus_login.models import (
    AppConfig,
    EventCode,
    HTTPRequestError,
    HTTPResponse,
    LoginStatus,
)
from campus_login.network import (
    CampusAuthenticator,
    CredentialInvalidError,
    CredentialUnavailableError,
    DirectHTTPClient,
    OutboundInterfaceProvider,
    build_direct_opener,
)

_V4_A41 = """
var isJSMin=1;
var enableHttps=0;
var epHTTPPort=803;
var page_data_encrypt='1';
var encryption_type='1';
var secret_key='drcom';
var apg_switch='0';
var portal_api = '/eportal/portal/';
"""
_V4_A40 = "var jsVersion='4.5.2';"
_VALID_LOAD_CONFIG = (
    'dr1001({"code":1,"data":{"program_index":"progA","page_index":"pageB",'
    '"login_method":1,"no_filter_accandpwd":"1","enable_r3":0,"en_md5":0,"captcha_enable":0}})'
)


@dataclass
class _RecordedRequest:
    url: str
    referer: str | None
    timeout_seconds: int
    source_ip: str


class _FakeHTTPClient:
    def __init__(self, handler) -> None:
        self._handler = handler
        self.requests: list[_RecordedRequest] = []

    def get(self, *, url: str, referer: str | None, timeout_seconds: int, source_ip: str = "") -> HTTPResponse:
        req = _RecordedRequest(url=url, referer=referer, timeout_seconds=timeout_seconds, source_ip=source_ip)
        self.requests.append(req)
        result = self._handler(req)
        if isinstance(result, Exception):
            raise result
        return result


class _FakeInterfaceProvider:
    def __init__(self, ip: str | None) -> None:
        self._ip = ip

    def ipv4_address(self, *, override: str = "") -> str | None:
        return override or self._ip


class _FakeCredentialStore:
    def __init__(self, passwords: dict[str, str] | None = None, *, broken: bool = False) -> None:
        self.passwords = passwords or {}
        self.broken = broken

    def read_password(self, *, username: str) -> str:
        if self.broken:
            raise CredentialUnavailableError("vault unavailable")
        value = self.passwords.get(username, "")
        if not value:
            raise CredentialInvalidError("empty password")
        return value


def test_direct_opener_disables_proxy_discovery_and_env_proxies(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:7890")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:7890")
    with patch("urllib.request.getproxies", side_effect=AssertionError("不应读取代理配置")):
        opener = build_direct_opener()
    proxy_handlers = [handler for handler in opener.handlers if isinstance(handler, urllib.request.ProxyHandler)]
    assert proxy_handlers == []


def test_direct_http_client_rejects_non_http_and_header_injection() -> None:
    client = DirectHTTPClient()
    for bad_url in ("https://captive.apple.com/", "file:///etc/hosts", "http://172.16.253.3/\r\nInjected: 1"):
        with pytest.raises(HTTPRequestError) as exc_info:
            client.get(url=bad_url, referer=None, timeout_seconds=5)
        assert exc_info.value.event_code == EventCode.REQUEST_FAILED

    with pytest.raises(HTTPRequestError) as ref_exc:
        client.get(url="http://172.16.253.3/", referer="http://172.16.253.3/\nEvil: 1", timeout_seconds=5)
    assert ref_exc.value.event_code == EventCode.REQUEST_FAILED


def test_outbound_interface_provider_respects_override_and_filters_invalid_ips() -> None:
    provider = OutboundInterfaceProvider()
    assert provider.ipv4_address(override="172.18.10.20") == "172.18.10.20"
    assert provider.ipv4_address(override="169.254.1.2") is None
    assert provider.ipv4_address(override="0.0.0.0") is None


def test_authenticator_skips_cleanly_without_local_ip_and_short_circuits_when_online() -> None:
    http = _FakeHTTPClient(lambda _req: HTTPResponse(200, {}, b"<title>Success</title><body>Success</body>"))
    cfg = AppConfig(username="student01", request_timeout_seconds=6)

    offline_auth = CampusAuthenticator(
        credential_store=_FakeCredentialStore(),
        http_client=http,
        interface_provider=_FakeInterfaceProvider(None),
        sleep=lambda _s: None,
    )
    assert offline_auth.run_once(config=cfg).event_code == EventCode.ETHERNET_UNAVAILABLE
    assert http.requests == []

    online_auth = CampusAuthenticator(
        credential_store=_FakeCredentialStore(),
        http_client=http,
        interface_provider=_FakeInterfaceProvider("172.19.1.78"),
        sleep=lambda _s: None,
    )
    outcome = online_auth.run_once(config=cfg)
    assert outcome.event_code == EventCode.ONLINE
    assert outcome.network_online is True
    assert outcome.auth_verified_change is None
    assert http.requests[0].timeout_seconds == 6


def test_authenticator_full_drcom4_workflow_and_post_auth_verify() -> None:
    probe_calls = 0
    sleep_calls: list[float] = []

    def handler(req: _RecordedRequest) -> HTTPResponse:
        nonlocal probe_calls
        if req.url == "http://captive.apple.com/":
            probe_calls += 1
            if probe_calls == 1:
                return HTTPResponse(
                    200,
                    {},
                    b"<script>window.location='http://172.16.253.3/a79.htm?wlanuserip=172.19.1.78&wlanacip=10.0.0.1';</script>",
                )
            if probe_calls == 2:
                return HTTPResponse(302, {"location": "http://172.16.253.3/a79.htm"}, b"")
            return HTTPResponse(200, {}, b"<title>Success</title><body>Success</body>")
        if req.url.startswith("http://172.16.253.3/a79.htm"):
            return HTTPResponse(200, {}, b"<!-- Dr.COMWebLoginID_0 --><script>v46ip='172.19.1.78';</script>")
        if req.url == "http://172.16.253.3/a41.js":
            return HTTPResponse(200, {}, _V4_A41.encode("utf-8"))
        if req.url == "http://172.16.253.3/a40.js":
            return HTTPResponse(200, {}, _V4_A40.encode("utf-8"))
        if req.url.startswith("http://172.16.253.3:803/eportal/portal/page/loadConfig?"):
            return HTTPResponse(200, {}, _VALID_LOAD_CONFIG.encode("utf-8"))
        if req.url.startswith("http://172.16.253.3:803/eportal/portal/login?"):
            return HTTPResponse(200, {}, 'dr1003({"result":1,"msg":"认证成功"});'.encode())
        return HTTPResponse(404, {}, b"")

    http = _FakeHTTPClient(handler)
    auth = CampusAuthenticator(
        credential_store=_FakeCredentialStore({"student01": "secret#123"}),
        http_client=http,
        interface_provider=_FakeInterfaceProvider("172.19.1.78"),
        post_auth_verify_attempts=3,
        post_auth_verify_interval=1.5,
        sleep=sleep_calls.append,
        nonce=lambda: 1234,
    )
    phases: list[LoginStatus] = []
    outcome = auth.run_once(config=AppConfig(username="student01"), on_phase_change=phases.append)

    assert outcome.event_code == EventCode.AUTH_VERIFIED
    assert outcome.auth_verified_change is True
    assert outcome.verified_username == "student01"
    assert outcome.network_online is True
    assert phases == [LoginStatus.checking(), LoginStatus.authenticating()]
    assert sleep_calls == [1.5, 1.5]
    login_req = next(req for req in http.requests if "/eportal/portal/login?" in req.url)
    assert login_req.referer == "http://172.16.253.3/a79.htm?wlanuserip=172.19.1.78&wlanacip=10.0.0.1"


@pytest.mark.parametrize(
    ("script_body", "load_config_body", "expected_event"),
    [
        (_V4_A41.replace("enableHttps=0", "enableHttps=1"), _VALID_LOAD_CONFIG, EventCode.PORTAL_PAGE_UNRECOGNIZED),
        (_V4_A41.replace("apg_switch='0'", "apg_switch='1'"), _VALID_LOAD_CONFIG, EventCode.PORTAL_PAGE_UNRECOGNIZED),
        (_V4_A41, 'dr1001({"code":1,"data":{"program_index":"p","page_index":"i","login_method":1,"captcha_enable":1}})', EventCode.PORTAL_PAGE_UNRECOGNIZED),
        (_V4_A41, 'dr1001({"code":1,"data":{"program_index":"p","page_index":"i","login_method":1,"enable_slide_verify":1}})', EventCode.PORTAL_PAGE_UNRECOGNIZED),
        (_V4_A41, 'dr1001({"code":1,"data":{"program_index":"p","page_index":"i","login_method":1,"en_md5":1}})', EventCode.PORTAL_PAGE_UNRECOGNIZED),
        (_V4_A41, 'dr1001({"code":1,"data":{"program_index":"p","page_index":"i","login_method":0,"captcha_enable":0}})', EventCode.PORTAL_PAGE_UNRECOGNIZED),
        (_V4_A41, None, EventCode.PORTAL_CONFIG_FAILED),
    ],
)
def test_authenticator_safety_guards_never_submit_credentials(
    script_body: str,
    load_config_body: str | None,
    expected_event: EventCode,
) -> None:
    def handler(req: _RecordedRequest) -> HTTPResponse:
        if req.url == "http://captive.apple.com/":
            return HTTPResponse(
                302,
                {"location": "http://172.16.253.3/a79.htm?wlanuserip=172.18.150.54&wlanacip=172.16.253.1"},
                b"",
            )
        if req.url.startswith("http://172.16.253.3/a79.htm"):
            return HTTPResponse(200, {}, b"Dr.COMWebLoginID_0")
        if req.url == "http://172.16.253.3/a41.js":
            return HTTPResponse(200, {}, script_body.encode("utf-8"))
        if req.url == "http://172.16.253.3/a40.js":
            return HTTPResponse(200, {}, _V4_A40.encode("utf-8"))
        if req.url.startswith("http://172.16.253.3:803/eportal/portal/page/loadConfig?"):
            if load_config_body is None:
                raise HTTPRequestError(EventCode.REQUEST_FAILED)
            return HTTPResponse(200, {}, load_config_body.encode("utf-8"))
        raise AssertionError(f"Unexpected request: {req.url}")

    http = _FakeHTTPClient(handler)
    auth = CampusAuthenticator(
        credential_store=_FakeCredentialStore({"student01": "secret"}),
        http_client=http,
        interface_provider=_FakeInterfaceProvider("172.18.150.54"),
        sleep=lambda _s: None,
    )
    outcome = auth.run_once(config=AppConfig(username="student01"))
    assert outcome.event_code == expected_event
    assert not any("/eportal/portal/login" in req.url for req in http.requests)


def test_authenticator_reports_connectivity_failure_after_exhausting_verify_attempts() -> None:
    def handler(req: _RecordedRequest) -> HTTPResponse:
        if req.url == "http://captive.apple.com/":
            return HTTPResponse(
                302,
                {"location": "http://172.16.253.3/a79.htm?wlanuserip=172.18.150.54&wlanacip=172.16.253.1"},
                b"",
            )
        if req.url.startswith("http://172.16.253.3/a79.htm"):
            return HTTPResponse(200, {}, b"Dr.COMWebLoginID_0")
        if req.url == "http://172.16.253.3/a41.js":
            return HTTPResponse(200, {}, _V4_A41.encode("utf-8"))
        if req.url == "http://172.16.253.3/a40.js":
            return HTTPResponse(200, {}, _V4_A40.encode("utf-8"))
        if req.url.startswith("http://172.16.253.3:803/eportal/portal/page/loadConfig?"):
            return HTTPResponse(200, {}, _VALID_LOAD_CONFIG.encode("utf-8"))
        if req.url.startswith("http://172.16.253.3:803/eportal/portal/login?"):
            return HTTPResponse(200, {}, b'dr1003({"result":1});')
        return HTTPResponse(500, {}, b"")

    http = _FakeHTTPClient(handler)
    auth = CampusAuthenticator(
        credential_store=_FakeCredentialStore({"student01": "secret"}),
        http_client=http,
        interface_provider=_FakeInterfaceProvider("172.18.150.54"),
        post_auth_verify_attempts=3,
        post_auth_verify_interval=0,
        sleep=lambda _s: None,
    )
    outcome = auth.run_once(config=AppConfig(username="student01"))
    assert outcome.event_code == EventCode.AUTH_CONNECTIVITY_FAILED
    assert sum(1 for req in http.requests if req.url == "http://captive.apple.com/") == 4
