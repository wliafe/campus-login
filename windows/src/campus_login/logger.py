from __future__ import annotations

import os
import threading
from datetime import UTC, datetime
from pathlib import Path

from .constants import APP_NAME, LOG_MAX_BYTES
from .models import EventCode, TriggerSource


def default_log_path() -> Path:
    """返回平台适配的默认脱敏日志文件路径。"""

    if os.name == "nt":
        local_app_data = os.environ.get("LOCALAPPDATA")
        base_dir = Path(local_app_data) if local_app_data else (Path.home() / "AppData" / "Local")
        return base_dir / APP_NAME / "logs" / f"{APP_NAME}.log"
    return Path.home() / ".local" / "share" / APP_NAME / "logs" / f"{APP_NAME}.log"


class AppLogger:
    """线程安全的脱敏轮转事件日志（超过 1 MiB 自动轮转为 .1，绝不记录凭据或原始 URL）。"""

    def __init__(self, *, log_path: Path | None = None, max_bytes: int = LOG_MAX_BYTES) -> None:
        self.log_path = log_path or default_log_path()
        self.log_dir = self.log_path.parent
        self._max_bytes = max(256, max_bytes)
        self._lock = threading.Lock()

    def log(self, message: str) -> None:
        """写入一条脱敏生命周期消息（自动去除换行符）。"""

        sanitized = message.replace("\r", " ").replace("\n", " ")
        timestamp = _iso_now()
        self._append(f"[{timestamp}] {sanitized}\n")

    def log_event(self, code: EventCode, *, trigger: TriggerSource) -> None:
        """按与 macOS 一致的格式写入结构化事件代码与触发来源。"""

        timestamp = _iso_now()
        self._append(f"[{timestamp}] event={code.value} trigger={trigger.value}\n")

    def _append(self, entry: str) -> None:
        with self._lock:
            try:
                if self.log_dir.is_symlink() or self.log_path.is_symlink():
                    return
                self.log_dir.mkdir(parents=True, exist_ok=True)
                self._rotate_if_needed()
                with self.log_path.open("a", encoding="utf-8") as fp:
                    fp.write(entry)
            except OSError:
                return

    def _rotate_if_needed(self) -> None:
        if not self.log_path.exists() or self.log_path.is_symlink():
            return
        if self.log_path.stat().st_size <= self._max_bytes:
            return
        backup_path = Path(f"{self.log_path}.1")
        if backup_path.is_symlink():
            return
        os.replace(self.log_path, backup_path)


def _iso_now() -> str:
    return datetime.now(tz=UTC).astimezone().replace(microsecond=0).isoformat()
