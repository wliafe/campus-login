import urllib.request
from unittest.mock import patch

from campus_link.network import ProbeResult, ReconnectPolicy, _build_direct_opener, check_internet


class FakeResponse:
    """模拟 urllib 响应上下文，供联网检测测试使用。"""

    def __init__(self, *, status: int, final_url: str) -> None:
        """保存待返回的 HTTP 状态码和最终响应地址。"""

        self.status = status
        self.final_url = final_url

    def __enter__(self):
        """进入响应上下文并返回当前对象。"""

        return self

    def __exit__(self, *_args):
        """退出响应上下文且不吞掉异常。"""

        return False

    def getcode(self) -> int:
        """返回模拟的 HTTP 状态码。"""

        return self.status

    def geturl(self) -> str:
        """返回模拟重定向后的最终响应地址。"""

        return self.final_url


def test_successful_baidu_response_is_online() -> None:
    """百度或其子域返回成功响应时应判定互联网可用。"""

    def opener(_request, timeout):
        """返回最终位于百度子域的模拟探测响应。"""

        assert timeout == 1
        return FakeResponse(status=200, final_url="https://www.baidu.com/")

    assert check_internet(timeout=1, urlopen=opener) == ProbeResult(online=True, detail="互联网连接正常")


def test_captive_portal_redirect_is_not_accepted() -> None:
    """重定向到校园网门户的成功响应不得被误判为联网。"""

    def opener(_request, timeout):
        """返回最终位于校园网门户的模拟成功响应。"""

        assert timeout == 1
        return FakeResponse(status=200, final_url="http://172.16.253.3/")

    assert not check_internet(timeout=1, urlopen=opener).online


def test_direct_opener_disables_proxy_discovery() -> None:
    """专用请求器应以空代理映射覆盖系统和环境代理。"""

    with patch("urllib.request.getproxies", side_effect=AssertionError("不应读取代理配置")):
        opener = _build_direct_opener()
    proxy_handlers = [handler for handler in opener.handlers if isinstance(handler, urllib.request.ProxyHandler)]
    assert proxy_handlers == []


def test_reconnect_policy_requires_two_failures_and_backs_off() -> None:
    """重连策略应等待连续两次离线并按失败次数逐级退避。"""

    policy = ReconnectPolicy()
    assert not policy.record_probe(online=False, now=0)
    assert policy.record_probe(online=False, now=1)
    policy.begin_attempt()
    assert not policy.record_probe(online=False, now=2)
    assert policy.login_failed(now=2) == 30
    assert not policy.record_probe(online=False, now=31)
    assert policy.record_probe(online=False, now=32)
    policy.begin_attempt()
    assert policy.login_failed(now=32) == 60
    policy.begin_attempt()
    assert policy.login_failed(now=100) == 120
    policy.begin_attempt()
    assert policy.login_failed(now=300) == 120


def test_online_resets_policy() -> None:
    """联网成功应清空累计的离线和失败状态。"""

    policy = ReconnectPolicy()
    policy.record_probe(online=False, now=0)
    policy.record_probe(online=False, now=1)
    policy.begin_attempt()
    policy.login_failed(now=2)
    assert not policy.record_probe(online=True, now=3)
    assert policy.offline_streak == 0
    assert policy.failures == 0
