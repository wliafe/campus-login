from __future__ import annotations

import base64
import json
import re
from collections.abc import Sequence

from .models import (
    EventCode,
    HTTPResponse,
    PortalContext,
    PortalEndpoints,
    PortalPageConfig,
    PortalScriptConfig,
)

_UNRESERVED_BYTES = frozenset(
    b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_.~-"
)

_ONLINE_TITLE_RE = re.compile(r"<title>\s*Success\s*</title>", re.IGNORECASE)
_ONLINE_BODY_RE = re.compile(r"<body>\s*Success\s*</body>", re.IGNORECASE)
_IPV4_RE = re.compile(r"^([0-9]{1,3})\.([0-9]{1,3})\.([0-9]{1,3})\.([0-9]{1,3})$")
_RECOGNIZED_PORTAL_RE = re.compile(r"Dr\.COMWebLoginID_0|DrcomServer|page\.run\(")
_REDIRECT_PATTERNS = (
    re.compile(r"""(?:window\.|top\.)?location(?:\.href)?\s*=\s*['"]([^'"]+)['"]""", re.IGNORECASE),
    re.compile(r"""location\.replace\(\s*['"]([^'"]+)['"]\s*\)""", re.IGNORECASE),
    re.compile(r"""content\s*=\s*['"][^'"]*url\s*=\s*([^'"\s>]+)""", re.IGNORECASE),
)
_ORIGIN_RE = re.compile(r"^(http://[^/]+)", re.IGNORECASE)
_SCHEME_RE = re.compile(r"^[a-zA-Z]+:")
_MAC_HEX_RE = re.compile(r"^[0-9a-fA-F]{12}$")
_JS_VERSION_RE = re.compile(r"""\bjsVersion\s*=\s*['"]([0-9.]+)['"]""")
_JS_VARS_RE = re.compile(r"""\b(v46ip|ss5|ss4|myv6ip|vlanid)\s*=\s*(['"])(.*?)\2""", re.DOTALL)
_JSONP_RE = re.compile(r"^dr[0-9]{1,8}\s*\((.*)\)\s*;?\s*$", re.DOTALL)


class PortalParseError(Exception):
    """门户解析与安全校验失败异常，绑定对应的 EventCode。"""

    def __init__(self, event_code: EventCode, message: str = "") -> None:
        super().__init__(message or event_code.value)
        self.event_code = event_code


def decode_body_text(data: bytes) -> str | None:
    """按 UTF-8 优先、GB18030 回退解码门户文本响应。"""

    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        pass
    try:
        return data.decode("gb18030")
    except UnicodeDecodeError:
        return None


def is_online_response(response: HTTPResponse) -> bool:
    """仅接受 HTTP 200 且正文严格包含 Apple Success 标记的响应。"""

    if response.status_code != 200:
        return False
    body = decode_body_text(response.body)
    if body is None:
        return False
    return bool(_ONLINE_TITLE_RE.search(body) and _ONLINE_BODY_RE.search(body))


def normalize_ipv4(value: str | None) -> str | None:
    """规范化 IPv4 地址并过滤 0.x.x.x 与 169.254.x.x 链路本地地址。"""

    if not value:
        return None
    match = _IPV4_RE.match(value.strip())
    if not match:
        return None
    octets = [int(group) for group in match.groups()]
    if any(octet > 255 for octet in octets):
        return None
    if octets[0] == 0 or (octets[0] == 169 and octets[1] == 254):
        return None
    return ".".join(str(octet) for octet in octets)


def is_portal_page_url(url: str, portal_host: str) -> bool:
    """判断 URL 是否指向允许的校园网认证主机（仅 HTTP 80 端口）。"""

    pattern = rf"^http://{re.escape(portal_host)}(?::80)?/"
    return bool(re.match(pattern, url, re.IGNORECASE))


def is_recognized_portal_html(html: str) -> bool:
    """校验页面包含已知的 Dr.COM 门户特征标记。"""

    return bool(_RECOGNIZED_PORTAL_RE.search(html))


def next_redirect_url(
    *,
    response: HTTPResponse,
    current_url: str,
    allowed_hosts: Sequence[str],
) -> str | None:
    """提取下一跳跳转地址，并按主机与协议白名单严格校验。"""

    target = _non_empty(response.headers.get("location"))
    if target is None:
        body = decode_body_text(response.body)
        if body is not None:
            for pattern in _REDIRECT_PATTERNS:
                match = pattern.search(body)
                if match:
                    target = _non_empty(match.group(1))
                    if target is not None:
                        break
    if target is None:
        return None

    target = target.replace("&amp;", "&").strip()
    target = _resolve_url(target, current_url)

    escaped_hosts = "|".join(re.escape(host) for host in allowed_hosts)
    allow_pattern = rf"^http://(?:{escaped_hosts})(?::80)?(?:/|$)"
    if not re.match(allow_pattern, target, re.IGNORECASE):
        raise PortalParseError(EventCode.PORTAL_REDIRECT_REJECTED)
    return target


def extract_portal_context(*, url: str, html: str, local_ip: str) -> PortalContext:
    """从跳转 URL 和门户 HTML 中提取并强校验认证上下文。"""

    query = _parse_query_parameters(url)
    variables = _extract_js_variables(html)

    raw_ip = (
        _first_non_empty(query, ("ip", "wlanuserip", "userip", "user-ip", "UserIP", "uip", "station_ip"))
        or _non_empty(variables.get("v46ip"))
        or _non_empty(variables.get("ss5"))
    )
    ip = normalize_ipv4(raw_ip)
    if ip is None or ip != local_ip:
        raise PortalParseError(EventCode.PORTAL_IP_MISMATCH)

    raw_ac = _first_non_empty(query, ("wlanacip", "acip", "switchip", "nasip", "nas-ip"))
    ac = normalize_ipv4(raw_ac)
    if ac is None:
        raise PortalParseError(EventCode.PORTAL_AC_MISSING)

    raw_mac = (
        _first_non_empty(query, ("mac", "usermac", "wlanusermac", "umac", "client_mac", "station_mac"))
        or _non_empty(variables.get("ss4"))
        or "000000000000"
    )
    cleaned_mac = raw_mac.replace("-", "").replace(":", "")
    if not _MAC_HEX_RE.match(cleaned_mac):
        raise PortalParseError(EventCode.PORTAL_MAC_INVALID)

    name = _first_non_empty(query, ("wlanacname", "sysname", "nasname", "nas-name")) or ""
    ipv6 = variables.get("myv6ip", "")
    vlan = _first_non_empty(query, ("vlan", "vlanid")) or _non_empty(variables.get("vlanid")) or "0"

    return PortalContext(
        ip=ip,
        ac=ac,
        mac=cleaned_mac.lower(),
        name=name,
        url=url,
        ipv6=ipv6,
        vlan=vlan,
    )


def extract_js_version(script: str) -> str | None:
    """从 a41.js 或 a40.js 中提取 Dr.COM jsVersion。"""

    match = _JS_VERSION_RE.search(script)
    return match.group(1) if match else None


def parse_portal_script_config(script: str) -> PortalScriptConfig | None:
    """解析 Dr.COM 4.X a41.js 端口、加密开关与安全熔断字段。"""

    if "/eportal/portal/" not in script:
        return None
    port_text = _extract_js_config_value("epHTTPPort", script)
    if port_text is None:
        return None
    try:
        ep_port = int(port_text)
    except ValueError:
        return None
    if not (1 <= ep_port <= 65_535):
        return None

    enable_https_text = _extract_js_config_value("enableHttps", script)
    try:
        enable_https = int(enable_https_text) if enable_https_text is not None else 0
    except ValueError:
        enable_https = 0

    return PortalScriptConfig(
        ep_http_port=ep_port,
        enable_https=enable_https,
        page_data_encrypt=_extract_js_config_value("page_data_encrypt", script) == "1",
        encryption_type=_extract_js_config_value("encryption_type", script) or "0",
        secret_key=_extract_js_config_value("secret_key", script) or "",
        apg_switch=_extract_js_config_value("apg_switch", script) == "1",
        is_js_min=_extract_js_config_value("isJSMin", script) == "1",
        js_version=extract_js_version(script),
    )


def xor_key(seed: str) -> int:
    """按 UTF-8 字节累异或计算 Dr.COM 4.X 单字节加密密钥。"""

    key = 0
    for byte in seed.encode("utf-8"):
        key ^= byte
    return key


def xor_hex_encode(value: str, *, key: int) -> str:
    """使用单字节 XOR 加密字符串并输出小写十六进制。"""

    if not value:
        return ""
    return "".join(f"{byte ^ key:02x}" for byte in value.encode("utf-8"))


def encode_form_field(value: str) -> str:
    """按 RFC 3986 非保留字符集对 UTF-8 表单字段进行百分号编码。"""

    parts: list[str] = []
    for byte in value.encode("utf-8"):
        if byte in _UNRESERVED_BYTES:
            parts.append(chr(byte))
        else:
            parts.append(f"%{byte:02X}")
    return "".join(parts)


def build_load_config_url(
    *,
    endpoints: PortalEndpoints,
    port: int,
    context: PortalContext,
    js_version: str,
    nonce: int,
) -> str:
    """构造 Dr.COM 4.X page/loadConfig 请求 URL。"""

    params: dict[str, str] = {
        "callback": "dr1001",
        "program_index": "",
        "wlan_vlan_id": context.vlan,
        "wlan_user_ip": _b64_utf8(context.ip),
        "wlan_user_ipv6": _b64_utf8(context.ipv6) if context.ipv6 else "",
        "wlan_user_ssid": "",
        "wlan_user_areaid": "",
        "wlan_ac_ip": _b64_utf8(context.ac),
        "wlan_ap_mac": "000000000000",
        "gw_id": "",
        "jsVersion": js_version,
    }
    query = _build_jsonp_query(params=params, nonce=nonce)
    return f"http://{endpoints.portal_host}:{port}/eportal/portal/page/loadConfig?{query}"


def parse_load_config_response(data: bytes) -> PortalPageConfig:
    """解析 page/loadConfig 返回的 JSONP 页面策略。"""

    obj = _parse_json_object_from_jsonp(data, error_code=EventCode.PORTAL_CONFIG_FAILED)
    payload = obj.get("data")
    if _parse_int_value(obj.get("code")) != 1 or not isinstance(payload, dict):
        raise PortalParseError(EventCode.PORTAL_CONFIG_FAILED)

    program_index = _non_empty(payload.get("program_index") if isinstance(payload.get("program_index"), str) else None)
    page_index = _non_empty(payload.get("page_index") if isinstance(payload.get("page_index"), str) else None)
    if program_index is None or page_index is None:
        raise PortalParseError(EventCode.PORTAL_CONFIG_FAILED)

    rcn = payload.get("rcn")
    return PortalPageConfig(
        program_index=program_index,
        page_index=page_index,
        login_method=_parse_int_value(payload.get("login_method")) or 0,
        no_filter_acc_and_pwd=_parse_bool_flag(payload.get("no_filter_accandpwd")),
        enable_r3=_parse_int_value(payload.get("enable_r3")) or 0,
        en_md5=_parse_bool_flag(payload.get("en_md5")),
        captcha_enable=_parse_bool_flag(payload.get("captcha_enable")),
        enable_slide_verify=_parse_bool_flag(payload.get("enable_slide_verify")),
        rcn=rcn if isinstance(rcn, str) else "",
    )


def build_login_url(
    *,
    endpoints: PortalEndpoints,
    script_config: PortalScriptConfig,
    page_config: PortalPageConfig,
    context: PortalContext,
    username: str,
    password: str,
    js_version: str,
    nonce: int,
) -> str:
    """构造 Dr.COM 4.X /eportal/portal/login 请求 URL（严禁猜测或追加账号后缀）。"""

    account_value = _b64_utf8(username) if page_config.no_filter_acc_and_pwd else username
    password_value = _b64_utf8(password) if page_config.no_filter_acc_and_pwd else password

    params: dict[str, str] = {
        "callback": "dr1003",
        "login_method": str(page_config.login_method),
        "is_base64encode": "1" if page_config.no_filter_acc_and_pwd else "0",
        "user_account": account_value,
        "user_password": password_value,
        "wlan_user_ip": context.ip,
        "wlan_user_ipv6": context.ipv6,
        "wlan_user_mac": context.mac,
        "wlan_vlan_id": context.vlan,
        "wlan_ac_ip": context.ac,
        "wlan_ac_name": context.name,
        "authex_enable": "",
        "jsVersion": js_version,
        "uuid": "",
        "terminal_type": "1",
        "lang": "zh-cn",
        "enable_r3": str(page_config.enable_r3),
        "mac_type": "0",
        "rcn": page_config.rcn,
        "operate": "portal_login",
        "business_type": "",
        "program_index": page_config.program_index,
        "page_index": page_config.page_index,
    }

    if script_config.page_data_encrypt:
        seed = script_config.secret_key if script_config.encryption_type == "1" else context.ip
        key = xor_key(seed)
        encrypted: dict[str, str] = {"encrypt": "1"}
        for param_key, param_value in params.items():
            encrypted[param_key] = xor_hex_encode(param_value, key=key)
        params = encrypted

    query = _build_jsonp_query(params=params, nonce=nonce)
    return f"http://{endpoints.portal_host}:{script_config.ep_http_port}/eportal/portal/login?{query}"


def parse_auth_success(data: bytes) -> bool:
    """解析登录接口返回的 dr<digits>(...) JSONP 或 JSON 结果。"""

    obj = _parse_json_object_from_jsonp(data, error_code=EventCode.AUTH_REJECTED)
    result = obj.get("result")
    if isinstance(result, str):
        return result in {"1", "ok"}
    if isinstance(result, int) and not isinstance(result, bool):
        return result == 1
    return False


def validate_username(raw: str) -> str | None:
    """校验账号非空、不含空白字符且长度不超过 30 个字符。"""

    trimmed = raw.strip()
    if not trimmed or len(trimmed) > 30:
        return None
    if any(ch.isspace() for ch in trimmed):
        return None
    return trimmed


def _b64_utf8(value: str) -> str:
    return base64.b64encode(value.encode("utf-8")).decode("ascii")


def _resolve_url(target: str, current_url: str) -> str:
    origin_match = _ORIGIN_RE.match(current_url)
    origin = origin_match.group(1) if origin_match else ""
    if target.startswith("//"):
        return f"http:{target}"
    if target.startswith("/"):
        return f"{origin}{target}"
    if not _SCHEME_RE.match(target):
        base = re.split(r"[?#]", current_url, maxsplit=1)[0]
        slash_idx = base.rfind("/")
        if slash_idx != -1:
            base = base[: slash_idx + 1]
        return f"{base}{target}"
    return target


def _parse_query_parameters(url: str) -> dict[str, str]:
    match = re.search(r"\?([^#]*)", url)
    if not match:
        return {}
    result: dict[str, str] = {}
    for pair in match.group(1).split("&"):
        if not pair:
            continue
        key, sep, raw_value = pair.partition("=")
        if not key or key in result:
            continue
        result[key] = _decode_query_component(raw_value if sep else "")
    return result


def _decode_query_component(value: str) -> str:
    raw = value.encode("utf-8")
    out = bytearray()
    index = 0
    length = len(raw)
    while index < length:
        byte = raw[index]
        if byte == 0x2B:  # '+'
            out.append(0x20)
            index += 1
        elif byte == 0x25 and index + 2 < length:  # '%'
            hex_pair = raw[index + 1 : index + 3]
            try:
                out.append(int(hex_pair, 16))
                index += 3
                continue
            except ValueError:
                pass
            out.append(byte)
            index += 1
        else:
            out.append(byte)
            index += 1
    decoded = decode_body_text(bytes(out))
    return decoded if decoded is not None else out.decode("utf-8", errors="replace")


def _build_jsonp_query(*, params: dict[str, str], nonce: int) -> str:
    pairs: list[str] = []
    if "callback" in params:
        pairs.append(f"callback={encode_form_field(params['callback'])}")
    for key in sorted(params):
        if key == "callback":
            continue
        pairs.append(f"{key}={encode_form_field(params[key])}")
    pairs.append(f"v={nonce}")
    pairs.append("lang=zh")
    return "&".join(pairs)


def _parse_json_object_from_jsonp(data: bytes, *, error_code: EventCode) -> dict[str, object]:
    decoded = decode_body_text(data)
    if decoded is None:
        raise PortalParseError(error_code)
    text = decoded.strip()
    match = _JSONP_RE.match(text)
    if match:
        text = match.group(1)
    try:
        parsed = json.loads(text)
    except (ValueError, TypeError) as exc:
        raise PortalParseError(error_code) from exc
    if not isinstance(parsed, dict):
        raise PortalParseError(error_code)
    return parsed


def _parse_int_value(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            return None
    return None


def _parse_bool_flag(value: object) -> bool:
    if isinstance(value, bool):
        return value
    return _parse_int_value(value) == 1


def _extract_js_config_value(name: str, script: str) -> str | None:
    pattern = rf"""\b{re.escape(name)}\s*=\s*(?:'([^']*)'|"([^"]*)"|([A-Za-z0-9_.-]+))"""
    match = re.search(pattern, script)
    if not match:
        return None
    for group in match.groups():
        if group is not None:
            return group
    return None


def _extract_js_variables(html: str) -> dict[str, str]:
    variables: dict[str, str] = {}
    for match in _JS_VARS_RE.finditer(html):
        variables[match.group(1)] = match.group(3).strip()
    return variables


def _first_non_empty(mapping: dict[str, str], keys: Sequence[str]) -> str | None:
    for key in keys:
        value = _non_empty(mapping.get(key))
        if value is not None:
            return value
    return None


def _non_empty(value: str | None) -> str | None:
    if value is None or value == "":
        return None
    return value
