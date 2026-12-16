# CampusLink 校园网自动连接

CampusLink 是一个面向 Windows 10/11 的托盘应用。它每 15 秒检查一次互联网连接，连续两次离线后自动打开学校的 Dr.COM 门户并提交已保存的账号和密码。

## 功能

- 校园用户、电信、联通和其他四种服务类型
- 密码保存到 Windows 凭据管理器，不写入普通配置文件
- 开机静默启动，无需管理员权限
- 关闭窗口后继续在系统托盘运行
- 登录失败按 30、60、120 秒逐步退避
- 自动登录失败时可打开完整登录页手动处理

校园网门户固定为 `http://172.16.253.3/`。程序不会在日志或界面状态信息中输出密码。

## 开发运行

项目使用 Python 3.13 和 [uv](https://docs.astral.sh/uv/)：

```powershell
uv sync --group dev
uv run campus-link
```

模拟开机启动：

```powershell
uv run campus-link --autostart
```

运行测试：

```powershell
uv run pytest
```

格式化并检查代码：

```powershell
uv run ruff format .
uv run ruff check .
```

## 打包

在 64 位 Windows 上执行：

```powershell
.\scripts\build.ps1
```

构建会生成两种无需安装 Python 的版本：

- `dist\CampusLink.exe`：便携式单文件，首次启动时需要临时解压 Qt WebEngine 资源。
- `dist\CampusLink-portable.zip`：免安装目录版，解压后运行其中的 `CampusLink.exe`，不需要启动时自解压，兼容性更好。

## 使用

1. 手动打开 CampusLink。
2. 填写账号和密码，选择服务类型。
3. 如需无人值守连接，勾选“开机后静默启动并驻留系统托盘”。
4. 点击“保存设置”。
5. 可以点击“立即连接”测试登录；关闭窗口后程序仍在托盘运行。

账号只填写主体，校园用户、电信和联通的后缀由门户选项处理；“校园其他”不会追加后缀。真正退出程序请使用托盘菜单中的“退出”。

## 故障排查

- 提示缺少账号或密码：重新打开设置并保存完整凭据。
- 自动登录失败：点击“打开登录页”，查看门户返回的具体错误或进行人工认证。
- 开机未启动：取消并重新勾选开机启动，然后保存；也可在任务管理器的“启动应用”中确认 CampusLink。
- 被 Windows SmartScreen 拦截：当前构建未进行代码签名，请确认程序来源后选择继续运行。
- 出现 `Failed to start embedded python interpreter!`：通常是安全软件或临时目录策略阻止了单文件自解压。请改用 `CampusLink-portable.zip`，完整解压后再运行，不能只把压缩包内的 EXE 单独拖出来。
