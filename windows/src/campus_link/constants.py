from __future__ import annotations

APP_NAME = "CampusLink"
DISPLAY_NAME = "校园网自动连接"
ORGANIZATION = "CampusLink"
PORTAL_URL = "http://172.16.253.3/"
KEYRING_SERVICE = "CampusLink.CampusNetwork"
AUTOSTART_REGISTRY_NAME = "CampusLink"
CHECK_INTERVAL_MS = 15_000
NETWORK_TIMEOUT_SECONDS = 4.0
PORTAL_FORM_MAX_ATTEMPTS = 30

# 服务 ID 与账号后缀来自校园网门户提供的运营商配置。
CARRIERS: tuple[tuple[str, str, str], ...] = (
    ("campus", "校园用户", "@xyw"),
    ("telecom", "校园电信", "@dx"),
    ("unicom", "校园联通", "@lt"),
    ("other", "校园其他", ""),
)


def carrier_index(*, carrier: str) -> int:
    """返回服务类型在门户选项中的索引，未知类型回退到校园用户。"""

    return next((i for i, item in enumerate(CARRIERS) if item[0] == carrier), 0)


def carrier_portal_id(*, carrier: str) -> str:
    """返回服务类型对应的门户单选框 ID。"""

    return str(carrier_index(carrier=carrier) + 1)


def carrier_suffix(*, carrier: str) -> str:
    """返回服务类型对应的校园网账号后缀。"""

    return CARRIERS[carrier_index(carrier=carrier)][2]
