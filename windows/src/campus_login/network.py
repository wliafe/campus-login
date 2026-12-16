from __future__ import annotations

import gzip
import http.client
import random
import socket
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Protocol
from urllib.parse import urlparse

from .constants import (
    DEFAULT_MAX_RESPONSE_BYTES,
    PORTAL_HOST,
    POST_AUTH_VERIFY_ATTEMPTS,
    POST_AUTH_VERIFY_INTERVAL_SECONDS,
)
from .models import (
    AppConfig,
    CheckOutcome,
    EventCode,
    HTTPRequestError,
    HTTPResponse,
    LoginStatus,
    PortalEndpoints,
)
from .portal import (
    PortalParseError,
    build_load_config_url,
    build_login_url,
    decode_body_text,
    extract_js_version,
    extract_portal_context,
    is_online_response,
    is_portal_page_url,
    is_recognized_portal_html,
    next_redirect_url,
    normalize_ipv4,
    parse_auth_success,
    parse_load_config_response,
    parse_portal_script_config,
    validate_username,
)


class CredentialStoreProtocol(Protocol):
    """认证器所需的最小凭据读取约定。"""

    def read_password(self, *, username: str) -> str: ...


class CredentialUnavailableError(Exception):
    """系统凭据后端不可用或读取失败。"""


class CredentialInvalidError(Exception):
    """系统凭据为空或编码无效。"""


class InterfaceProvider(Protocol):
    """获取当前访问校园网出站本机 IPv4 的接口约定。"""

    def ipv4_address(self, *, override: str = "") -> str | None: ...


class HTTPClient(Protocol):
    """绕过代理且不自动跳转的 HTTP GET 客户端约定。"""

    def get(
        self,
        *,
        url: str,
        referer: str | None,
        timeout_seconds: int,
        source_ip: str = "",
    ) -> HTTPResponse: ...


class OutboundInterfaceProvider:
    """通过 UDP 路由探测实际访问校园网网关的本机 IPv4（兼容 Wi-Fi 与有线）。"""

    def __init__(self, *, target_host: str = PORTAL_HOST, target_port: int = 80) -> None:
        self._target_host = target_host
        self._target_port = target_port

    def ipv4_address(self, *, override: str = "") -> str | None:
        if override:
            return normalize_ipv4(override)
        sock: socket.socket | None = None
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.connect((self._target_host, self._target_port))
            local_ip = sock.getsockname()[0]
        except OSError:
            return None
        finally:
            if sock is not None:
                sock.close()
        return normalize_ipv4(local_ip)


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """禁用 urllib 自动重定向，交由协议状态机按白名单逐跳处理。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        return None


class _PassthroughHTTPErrorProcessor(urllib.request.HTTPErrorProcessor):
    """将所有 HTTP 状态码（含 3xx/4xx/5xx）原样返回给调用方。"""

    def http_response(self, request, response):  # type: ignore[override]
        return response

    https_response = http_response


class _BoundHTTPHandler(urllib.request.HTTPHandler):
    """支持可选本机源 IP 绑定的 HTTP 处理器。"""

    def __init__(self, *, source_ip: str = "") -> None:
        super().__init__()
        self._source_ip = source_ip

    def http_open(self, req):  # type: ignore[override]
        if not self._source_ip:
            return super().http_open(req)

        def _make_connection(host, **kwargs):
            kwargs["source_address"] = (self._source_ip, 0)
            return http.client.HTTPConnection(host, **kwargs)

        return self.do_open(_make_connection, req)


def build_direct_opener(*, source_ip: str = "") -> urllib.request.OpenerDirector:
    """构建禁用系统/环境代理且禁用自动重定向的 urllib 请求器。"""

    return urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        _BoundHTTPHandler(source_ip=source_ip),
        _NoRedirectHandler(),
        _PassthroughHTTPErrorProcessor(),
    )


class DirectHTTPClient:
    """仅允许明文 HTTP、绕过代理、限制响应体大小的直连客户端。"""

    def __init__(
        self,
        *,
        max_response_bytes: int = DEFAULT_MAX_RESPONSE_BYTES,
        opener_factory: Callable[[str], urllib.request.OpenerDirector] | None = None,
    ) -> None:
        self._max_response_bytes = max(4_096, max_response_bytes)
        self._opener_factory = opener_factory or (lambda source_ip: build_direct_opener(source_ip=source_ip))

    def get(
        self,
        *,
        url: str,
        referer: str | None,
        timeout_seconds: int,
        source_ip: str = "",
    ) -> HTTPResponse:
        if not url or _contains_control_linebreak(url):
            raise HTTPRequestError(EventCode.REQUEST_FAILED, "invalid URL")
        if urlparse(url).scheme.lower() != "http":
            raise HTTPRequestError(EventCode.REQUEST_FAILED, "only HTTP is allowed")

        headers = {
            "User-Agent": "CampusLogin/1.0",
            "Accept-Encoding": "gzip, identity",
            "Connection": "close",
        }
        if referer is not None:
            if _contains_control_linebreak(referer):
                raise HTTPRequestError(EventCode.REQUEST_FAILED, "invalid Referer")
            headers["Referer"] = referer

        request = urllib.request.Request(url, headers=headers, method="GET")
        opener = self._opener_factory(source_ip)

        try:
            with opener.open(request, timeout=max(1, timeout_seconds)) as response:
                return self._read_response(response)
        except urllib.error.HTTPError as exc:
            try:
                return self._read_response(exc)
            finally:
                exc.close()
        except TimeoutError as exc:
            raise HTTPRequestError(EventCode.REQUEST_TIMEOUT) from exc
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, TimeoutError | socket.timeout):
                raise HTTPRequestError(EventCode.REQUEST_TIMEOUT) from exc
            raise HTTPRequestError(EventCode.REQUEST_FAILED) from exc
        except http.client.HTTPException as exc:
            raise HTTPRequestError(EventCode.INVALID_HTTP) from exc
        except OSError as exc:
            raise HTTPRequestError(EventCode.REQUEST_FAILED) from exc

    def _read_response(self, response: object) -> HTTPResponse:
        status = getattr(response, "status", None)
        if status is None:
            getcode = getattr(response, "getcode", None)
            status = getcode() if callable(getcode) else None
        if not isinstance(status, int):
            raise HTTPRequestError(EventCode.INVALID_HTTP)

        raw_headers = getattr(response, "headers", None)
        headers: dict[str, str] = {}
        if raw_headers is not None and hasattr(raw_headers, "items"):
            for key, value in raw_headers.items():
                headers[str(key).lower()] = str(value)

        raw_body = response.read(self._max_response_bytes + 1)  # type: ignore[attr-defined]
        if len(raw_body) > self._max_response_bytes:
            raise HTTPRequestError(EventCode.REQUEST_TIMEOUT, "response size exceeded")

        if headers.get("content-encoding", "").lower() == "gzip":
            try:
                raw_body = gzip.decompress(raw_body)
            except OSError as exc:
                raise HTTPRequestError(EventCode.INVALID_HTTP) from exc
            if len(raw_body) > self._max_response_bytes * 4:
                raise HTTPRequestError(EventCode.REQUEST_TIMEOUT, "decompressed response too large")

        return HTTPResponse(status_code=status, headers=headers, body=raw_body)


class CampusAuthenticator:
    """执行单轮无重试的校园网联网探测、Dr.COM 4.X 加密认证与联网复检状态机。"""

    def __init__(
        self,
        *,
        credential_store: CredentialStoreProtocol,
        http_client: HTTPClient | None = None,
        interface_provider: InterfaceProvider | None = None,
        endpoints: PortalEndpoints | None = None,
        post_auth_verify_attempts: int = POST_AUTH_VERIFY_ATTEMPTS,
        post_auth_verify_interval: float = POST_AUTH_VERIFY_INTERVAL_SECONDS,
        sleep: Callable[[float], None] = time.sleep,
        now: Callable[[], datetime] | None = None,
        nonce: Callable[[], int] | None = None,
    ) -> None:
        self._credential_store = credential_store
        self._http_client = http_client or DirectHTTPClient()
        self._interface_provider = interface_provider or OutboundInterfaceProvider()
        self._endpoints = endpoints or PortalEndpoints()
        self._post_auth_verify_attempts = max(1, post_auth_verify_attempts)
        self._post_auth_verify_interval = max(0.0, post_auth_verify_interval)
        self._sleep = sleep
        self._now = now or (lambda: datetime.now(tz=UTC))
        self._nonce = nonce or (lambda: random.randint(500, 10_499))

    def run_once(
        self,
        *,
        config: AppConfig,
        on_phase_change: Callable[[LoginStatus], None] | None = None,
    ) -> CheckOutcome:
        timeout_seconds = config.effective_request_timeout_seconds
        source_ip_override = config.effective_local_ip_override

        if on_phase_change is not None:
            on_phase_change(LoginStatus.checking())

        local_ip = self._interface_provider.ipv4_address(override=source_ip_override)
        if local_ip is None:
            return CheckOutcome(event_code=EventCode.ETHERNET_UNAVAILABLE, timestamp=self._now())

        current_url = self._endpoints.probe_url
        visited: set[str] = set()
        discovered_context = None

        for _ in range(self._endpoints.max_redirect_hops):
            if current_url in visited:
                return CheckOutcome(event_code=EventCode.REDIRECT_LOOP, timestamp=self._now())
            visited.add(current_url)

            try:
                response = self._http_client.get(
                    url=current_url,
                    referer=None,
                    timeout_seconds=timeout_seconds,
                    source_ip=source_ip_override,
                )
            except HTTPRequestError as exc:
                return CheckOutcome(event_code=exc.event_code, timestamp=self._now())

            if is_online_response(response):
                return CheckOutcome(
                    event_code=EventCode.ONLINE,
                    network_online=True,
                    timestamp=self._now(),
                )

            if is_portal_page_url(current_url, self._endpoints.portal_host) and response.status_code == 200:
                html = decode_body_text(response.body)
                if html is None or not is_recognized_portal_html(html):
                    return CheckOutcome(event_code=EventCode.PORTAL_PAGE_UNRECOGNIZED, timestamp=self._now())
                try:
                    discovered_context = extract_portal_context(url=current_url, html=html, local_ip=local_ip)
                except PortalParseError as exc:
                    return CheckOutcome(event_code=exc.event_code, timestamp=self._now())
                break

            try:
                next_url = next_redirect_url(
                    response=response,
                    current_url=current_url,
                    allowed_hosts=self._endpoints.allowed_redirect_hosts,
                )
            except PortalParseError as exc:
                return CheckOutcome(event_code=exc.event_code, timestamp=self._now())
            if next_url is None:
                return CheckOutcome(event_code=EventCode.PORTAL_REDIRECT_MISSING, timestamp=self._now())
            current_url = next_url

        if discovered_context is None:
            return CheckOutcome(event_code=EventCode.REDIRECT_LIMIT, timestamp=self._now())

        username = validate_username(config.username)
        if username is None:
            return CheckOutcome(event_code=EventCode.CREDENTIALS_MISSING, timestamp=self._now())

        try:
            password = self._credential_store.read_password(username=username)
        except CredentialInvalidError:
            return CheckOutcome(event_code=EventCode.CREDENTIALS_INVALID, timestamp=self._now())
        except CredentialUnavailableError:
            return CheckOutcome(event_code=EventCode.KEYCHAIN_UNAVAILABLE, timestamp=self._now())
        if not password:
            return CheckOutcome(event_code=EventCode.CREDENTIALS_INVALID, timestamp=self._now())

        if on_phase_change is not None:
            on_phase_change(LoginStatus.authenticating())

        login_url, build_error = self._build_authenticated_login_url(
            context=discovered_context,
            username=username,
            password=password,
            timeout_seconds=timeout_seconds,
            source_ip=source_ip_override,
        )
        if build_error is not None or login_url is None:
            return CheckOutcome(
                event_code=build_error or EventCode.PORTAL_CONFIG_FAILED,
                timestamp=self._now(),
            )

        try:
            auth_response = self._http_client.get(
                url=login_url,
                referer=discovered_context.url,
                timeout_seconds=timeout_seconds,
                source_ip=source_ip_override,
            )
        except HTTPRequestError:
            return CheckOutcome(event_code=EventCode.AUTH_REQUEST_FAILED, timestamp=self._now())

        if auth_response.status_code != 200:
            return CheckOutcome(event_code=EventCode.AUTH_REQUEST_FAILED, timestamp=self._now())

        try:
            accepted = parse_auth_success(auth_response.body)
        except PortalParseError:
            accepted = False
        if not accepted:
            return CheckOutcome(event_code=EventCode.AUTH_REJECTED, timestamp=self._now())

        for _ in range(self._post_auth_verify_attempts):
            self._sleep(self._post_auth_verify_interval)
            try:
                probe_response = self._http_client.get(
                    url=self._endpoints.probe_url,
                    referer=None,
                    timeout_seconds=timeout_seconds,
                    source_ip=source_ip_override,
                )
            except HTTPRequestError:
                continue
            if is_online_response(probe_response):
                return CheckOutcome(
                    event_code=EventCode.AUTH_VERIFIED,
                    auth_verified_change=True,
                    verified_username=username,
                    network_online=True,
                    timestamp=self._now(),
                )

        return CheckOutcome(event_code=EventCode.AUTH_CONNECTIVITY_FAILED, timestamp=self._now())

    def _build_authenticated_login_url(
        self,
        *,
        context,
        username: str,
        password: str,
        timeout_seconds: int,
        source_ip: str,
    ) -> tuple[str | None, EventCode | None]:
        try:
            script_response = self._http_client.get(
                url=self._endpoints.version_script_url,
                referer=None,
                timeout_seconds=timeout_seconds,
                source_ip=source_ip,
            )
        except HTTPRequestError:
            return None, EventCode.PORTAL_VERSION_MISSING

        if script_response.status_code != 200:
            return None, EventCode.PORTAL_VERSION_MISSING
        script_body = decode_body_text(script_response.body)
        script_config = parse_portal_script_config(script_body) if script_body is not None else None
        if script_config is None:
            return None, EventCode.PORTAL_VERSION_MISSING

        if script_config.enable_https == 1 or script_config.apg_switch:
            return None, EventCode.PORTAL_PAGE_UNRECOGNIZED

        js_version = script_config.js_version
        if js_version is None:
            try:
                bundle_response = self._http_client.get(
                    url=self._endpoints.bundle_script_url,
                    referer=None,
                    timeout_seconds=timeout_seconds,
                    source_ip=source_ip,
                )
            except HTTPRequestError:
                return None, EventCode.PORTAL_VERSION_MISSING
            if bundle_response.status_code != 200:
                return None, EventCode.PORTAL_VERSION_MISSING
            bundle_body = decode_body_text(bundle_response.body)
            js_version = extract_js_version(bundle_body) if bundle_body is not None else None
            if js_version is None:
                return None, EventCode.PORTAL_VERSION_MISSING

        load_config_url = build_load_config_url(
            endpoints=self._endpoints,
            port=script_config.ep_http_port,
            context=context,
            js_version=js_version,
            nonce=self._nonce(),
        )
        try:
            config_response = self._http_client.get(
                url=load_config_url,
                referer=context.url,
                timeout_seconds=timeout_seconds,
                source_ip=source_ip,
            )
        except HTTPRequestError:
            return None, EventCode.PORTAL_CONFIG_FAILED
        if config_response.status_code != 200:
            return None, EventCode.PORTAL_CONFIG_FAILED

        try:
            page_config = parse_load_config_response(config_response.body)
        except PortalParseError:
            return None, EventCode.PORTAL_CONFIG_FAILED

        if (
            page_config.login_method != 1
            or page_config.en_md5
            or page_config.captcha_enable
            or page_config.enable_slide_verify
        ):
            return None, EventCode.PORTAL_PAGE_UNRECOGNIZED

        return (
            build_login_url(
                endpoints=self._endpoints,
                script_config=script_config,
                page_config=page_config,
                context=context,
                username=username,
                password=password,
                js_version=js_version,
                nonce=self._nonce(),
            ),
            None,
        )


def _contains_control_linebreak(value: str) -> bool:
    return "\r" in value or "\n" in value or "\x00" in value
