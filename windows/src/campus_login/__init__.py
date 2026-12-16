"""CampusLogin 桌面应用的公共入口。"""


def main() -> None:
    """延迟导入并启动桌面应用，避免包导入时初始化 Qt。"""

    from .app import main as run

    run()


__all__ = ["main"]
