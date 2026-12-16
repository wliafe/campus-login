from __future__ import annotations

import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urlparse

from PySide6.QtCore import QObject, Signal


@dataclass(frozen=True, slots=True, kw_only=True)
class ProbeResult:
    """表示一次互联网探测的联网状态和可展示详情。"""

    online: bool
    detail: str


PROBE_URL = "https://www.baidu.com/"


def _build_direct_opener() -> urllib.request.OpenerDirector:
    """创建不读取系统或环境代理配置的 urllib 请求器。"""

    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


_DIRECT_OPENER = _build_direct_opener()


def check_internet(*, timeout: float, urlopen=_DIRECT_OPENER.open) -> ProbeResult:
    """直连百度探测网络，仅接受未跳转到其他主机的成功响应。"""

    try:
        request = urllib.request.Request(PROBE_URL, headers={"User-Agent": "CampusLink/0.1"})
        with urlopen(request, timeout=timeout) as response:
            status = getattr(response, "status", response.getcode())
            final_host = urlparse(response.geturl()).hostname or ""
            is_baidu_host = final_host == "baidu.com" or final_host.endswith(".baidu.com")
            if 200 <= status < 300 and is_baidu_host:
                return ProbeResult(online=True, detail="互联网连接正常")
            return ProbeResult(online=False, detail=f"百度探测响应异常（状态码 {status}，最终主机 {final_host or '未知'}）")
    except (OSError, ValueError, urllib.error.URLError, TimeoutError) as exc:
        return ProbeResult(online=False, detail=f"无法直连百度（{type(exc).__name__}）")


class AsyncNetworkChecker(QObject):
    """在线程中执行网络探测，并通过 Qt 信号返回结果。"""

    completed = Signal(object)

    def __init__(self, *, probe: Callable[[], ProbeResult]) -> None:
        """初始化检测器；同一时间最多执行一次探测。"""

        super().__init__()
        self._probe = probe
        self._lock = threading.Lock()

    def check(self) -> bool:
        """非阻塞启动探测；已有探测运行时返回假。"""

        if not self._lock.acquire(blocking=False):
            return False

        def work() -> None:
            """在线程中运行探测并保证释放互斥锁。"""

            try:
                result = self._probe()
            # 探测器允许注入不同实现。线程边界必须将未知异常转换为检测结果。
            except Exception as exc:
                result = ProbeResult(online=False, detail=f"检测异常：{type(exc).__name__}")
            finally:
                self._lock.release()
            self.completed.emit(result)

        threading.Thread(target=work, name="network-check", daemon=True).start()
        return True


class ReconnectPolicy:
    """跟踪离线次数和登录退避时间，决定何时允许重连。"""

    BACKOFF_SECONDS = (30, 60, 120)

    def __init__(self) -> None:
        """初始化为尚未离线且允许立即尝试的状态。"""

        self.offline_streak = 0
        self.failures = 0
        self.next_attempt_at = 0.0
        self.attempt_in_progress = False

    def record_probe(self, *, online: bool, now: float | None = None) -> bool:
        """记录探测结果，并返回当前是否应发起登录。"""

        now = time.monotonic() if now is None else now
        if online:
            self.reset()
            return False
        self.offline_streak += 1
        return self.offline_streak >= 2 and not self.attempt_in_progress and now >= self.next_attempt_at

    def begin_attempt(self) -> None:
        """标记登录尝试正在进行，避免并发提交。"""

        self.attempt_in_progress = True

    def login_failed(self, *, now: float | None = None) -> int:
        """记录登录失败、更新退避截止时间并返回等待秒数。"""

        now = time.monotonic() if now is None else now
        self.attempt_in_progress = False
        delay = self.BACKOFF_SECONDS[min(self.failures, len(self.BACKOFF_SECONDS) - 1)]
        self.failures += 1
        self.next_attempt_at = now + delay
        return delay

    def reset(self) -> None:
        """联网成功后清空离线、失败和退避状态。"""

        self.offline_streak = 0
        self.failures = 0
        self.next_attempt_at = 0.0
        self.attempt_in_progress = False
