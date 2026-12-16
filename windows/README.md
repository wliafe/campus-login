<p align="center">
  <img src="src/campus_login/assets/AppIcon.png" alt="CampusLogin" width="128" height="128" />
</p>

# CampusLogin（Windows 版）

轻量级 Windows 10/11 系统托盘校园网自动登录应用（`CampusLogin.exe`），基于 Python 3.13 + `PySide6-Essentials` 构建，采用与 macOS 端一致的**纯 HTTP Dr.COM 4.X 协议状态机**（彻底移除内嵌 Chromium / `QtWebEngine` 依赖）。

## 主要特性

- **纯 HTTP Dr.COM 4.X 安全认证**：
  - 通过出站路由自动识别当前访问校园网的本机 IPv4（兼容有线与 Wi-Fi），绕过系统与环境变量代理探测 `http://captive.apple.com/`，必须 HTTP 200 且同时匹配 `<title>Success</title>` 与 `<body>Success</body>` 才判在线；
  - 手动跟踪跳转（最多 6 跳、防循环），白名单仅允许 `captive.apple.com` 与 `172.16.253.3`；校验门户 HTML 特征以及页面解析 IP 与本机 IP 一致后才继续；
  - 读取 `a41.js` / `a40.js` 与 `page/loadConfig`，命中 HTTPS/APG/MD5/验证码/滑块开关时立即安全熔断，不提交凭据；
  - 经 `/eportal/portal/login` 提交 Base64 + 单字节 XOR Hex 加密参数，直接提交与网页一致的账号（严禁猜测或自动追加 `@xyw`），提交成功后再执行最多 3 次（间隔 2 秒）联网复检，通过才标记「真实认证：已验证」。
- **实时响应与低频兜底**：
  - 监听网络变化与 Windows 系统休眠唤醒（`WM_POWERBROADCAST`），经 2 秒防抖串行互斥触发检测；
  - 兜底定时巡检默认 300 秒（可在设置中调整，范围 30–86400 秒）；
  - 手动点击「立即检测并登录」始终执行实测，不被历史在线缓存短路。
- **统一图标与动态托盘状态**：
  - 与 macOS 共用 512×512 同源 `AppIcon.png` 生成多分辨率 `CampusLogin.ico` 与窗口图标；
  - 系统托盘采用自适应深浅色任务栏的矢量地球 + 右下角状态徽章（在线绿勾、检测/认证橙点、未配置/需认证橙感叹号、异常红叉）。
- **安全凭据与脱敏轮转日志**：
  - 密码仅保存于 Windows 凭据管理器（服务名 `io.wliafe.campus-login`），配置存于 `QSettings("CampusLogin", "CampusLogin")`；
  - 脱敏日志写入 `%LOCALAPPDATA%\CampusLogin\logs\CampusLogin.log`，仅记录时间、事件代码与触发来源，超过 1 MiB 自动轮转为 `.1`。
- **旧版 `CampusLink` 自动平滑迁移**：
  - 首次启动检测到旧版 `CampusLink` 配置、凭据（`CampusLink.CampusNetwork`）或开机自启项（`HKCU\...\Run\CampusLink`）时，自动执行幂等迁移：
    - 旧默认「校园用户」与「校园其他」直接保留原账号，**不追加 `@xyw`**；
    - 若旧配置显式选择了「校园电信」或「校园联通」且账号不含 `@`，自动补齐 `@dx` / `@lt` 后缀以保持原登录行为；
    - 凭据与开机自启均在写入并回读校验一致后再清理旧条目；每次启动还会自动自愈过期的自启可执行路径。

## 开发运行

项目使用 Python 3.13 和 [uv](https://docs.astral.sh/uv/)：

```powershell
cd windows
uv sync --group dev
uv run campus-login
```

模拟开机静默启动：

```powershell
uv run campus-login --autostart
```

运行测试与代码检查：

```powershell
uv run pytest
uv run ruff check .
```

> **从旧版 `.venv` 升级提示**：若当前 `.venv` 曾安装过完整的 `pyside6` / `pyside6-addons`，直接升级到 `pyside6-essentials` 后如遇到 `ImportError: DLL load failed while importing QtCore`，可运行以下命令恢复被卸载的重叠文件（全新创建的虚拟环境无此问题）：
>
> ```powershell
> uv sync --group dev --locked --reinstall-package pyside6-essentials
> ```

## 打包

在 64 位 Windows 上执行：

```powershell
.\scripts\build.ps1
```

构建产物位于 `windows/dist/`：

- `dist\CampusLogin.exe`：单文件便携版（无 `QtWebEngine` / Chromium 运行时，体积与自解压耗时大幅降低）；
- `dist\CampusLogin-portable.zip`：免安装目录版，解压后运行其中的 `CampusLogin.exe`。

## 使用

1. 打开 `CampusLogin`，填写与校园网网页登录完全一致的账号（不要自行添加 `@xyw`）与密码。
2. 按需勾选「开机自启（静默驻留系统托盘）」，点击「保存并检测」。
3. 关闭主窗口后应用继续驻留系统托盘；需要人工处理门户（如欠费、验证码等）时，点击「打开门户网页」将使用系统默认浏览器打开 `http://172.16.253.3/`。
4. 彻底退出请使用托盘右键菜单中的「退出 CampusLogin」。

## 故障排查

- 提示缺少账号或凭据异常：重新打开主窗口填写完整账号密码并点击「保存并检测」。
- 认证失败或触发安全熔断：通过托盘菜单「打开运行日志」查看事件代码，或点击「在浏览器中打开门户」在系统浏览器查看具体提示。
- 开机未启动：重新勾选开机自启，或在任务管理器「启动应用」中确认 `CampusLogin` 处于启用状态。
- 被 Windows SmartScreen 拦截：当前构建未进行代码签名，确认来源后选择继续运行即可；如单文件受安全软件限制，请改用 `CampusLogin-portable.zip` 完整解压后运行。
