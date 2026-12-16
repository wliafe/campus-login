from campus_link.startup import build_launch_command


def test_frozen_launch_command() -> None:
    """打包版启动命令应直接执行包含空格的程序路径。"""

    assert build_launch_command(executable=r"C:\Program Files\CampusLink.exe", frozen=True) == ('"C:\\Program Files\\CampusLink.exe" --autostart')


def test_development_launch_command() -> None:
    """开发版启动命令应通过模块入口运行应用。"""

    command = build_launch_command(executable=r"C:\Python313\python.exe", frozen=False)
    assert command == r"C:\Python313\python.exe -m campus_link --autostart"
