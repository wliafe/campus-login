<p align="center">
  <img src="Resources/AppIcon.png" alt="CampusLogin" width="128" height="128" />
</p>

# CampusLogin

轻量级原生 macOS 菜单栏校园网自动登录应用（`CampusLogin.app`），以纯 Swift（AppKit + Network + Security）构建，常驻屏幕右上角且不占用 Dock 空间。

## 主要特性

- **原生菜单栏常驻**：`LSUIElement` 无 Dock 图标应用，通过状态栏图标与文字直观展示当前联网/认证状态，支持单实例文件锁防重入。
- **严谨的校园网认证与安全边界**：
  - 固定绑定有线网卡 `en0` 并完全绕过系统/环境变量代理（`--interface en0 --noproxy '*' --proxy '' --proto =http`）探测 `http://captive.apple.com/`，必须 HTTP 200 且返回完整 `<title>Success</title>` 与 `<body>Success</body>` 才判定已联网。
  - 仅允许跳转到 `captive.apple.com` 或 `172.16.253.3`，仅识别已知 Dr.COM 登录页结构，并校验页面解析的用户 IP 与本机 `en0` IP 一致且认证设备 IP 非空后才继续；不执行网页脚本，不猜测 `@xyw` 等账号后缀。
  - 登录请求仅向固定 `172.16.253.3` Dr.COM 4.X Portal 接口提交（从 `a41.js`、`a40.js` 与 `page/loadConfig` 读取端口与页面配置，经 `/eportal/portal/login` 提交加密参数），单次请求默认超时 10 秒，失败不在本轮无限循环重试；提交成功后再进行联网复检，复检通过才标记「真实认证：已验证」。
- **多路事件触发与并发互斥**：
  - `NWPathMonitor` 监听网络切换并防抖触发；
  - `NSWorkspace.didWakeNotification` 监听系统休眠唤醒并防抖触发；
  - 低频定时兜底巡检（默认 300 秒，可在 `config.json` 中调整）；
  - 内部串行互斥调度，同一时刻只执行一轮探测/认证流程，短时间多次触发自动合并。
- **安全凭据与脱敏日志**：
  - 密码仅通过密文弹窗输入并保存在独立 macOS 钥匙串服务 `io.wliafe.campus-login` 中，不进入命令行参数、环境变量或日志文件；
  - 日志仅记录时间戳、固定事件代码与触发来源，超过约 1 MiB 自动轮转为 `.1`。
- **与旧版脚本完全隔离**：使用独立的 Bundle ID、数据目录、钥匙串服务与 LaunchAgent 标签，不读取、修改或停用原有的 `local.campus-login` 命令行程序。

## 架构与文件说明

```text
Sources/CampusLogin/
├── Models.swift              # 事件代码、状态枚举、HTTP/Portal 数据模型与符号链接安全检查
├── PortalParser.swift        # HTTP 响应拆分、Success 判定、跳转白名单、页面上下文与 JSON/JSONP 解析
├── NetworkClient.swift       # en0 IPv4 读取（getifaddrs）与绕过代理的 curl HTTP 客户端
├── KeychainStore.swift       # 基于 Security.framework 的独立钥匙串凭据读写与清理
├── ConfigStore.swift         # config.json / state.json 0600 原子读写与符号链接防护
├── Logger.swift              # 约 1 MiB 自动轮转的脱敏事件日志
├── CampusAuthenticator.swift # 单轮联网探测、参数校验、Dr.COM 提交与联网复检状态机
├── LoginCoordinator.swift    # 并发互斥、防抖调度、定时巡检与凭据变更事务
├── LaunchAgentManager.swift  # 独立开机自启 plist（io.wliafe.campus-login）读写与归属校验
├── StatusBarController.swift # 菜单栏状态展示、安全输入弹窗、网络与唤醒监听
└── main.swift                # 单实例锁、Edit 快捷键菜单、信号处理与应用入口
Tests/
└── CampusLoginTests.swift    # 关键解析、安全校验、状态机、持久化、轮转与并发互斥单元测试
Resources/
├── AppIcon.icns              # macOS 原生应用图标（由 scripts/generate-icon.swift 生成）
└── AppIcon.png               # README 展示用应用图标（512×512 PNG）
scripts/
├── test.sh                   # 编译并运行全量单元测试
├── build.sh                  # 编译签名 build/CampusLogin.app
├── install.sh                # 构建并安装到 /Applications/CampusLogin.app
└── generate-icon.swift       # 生成原生矢量多分辨率 AppIcon.icns
```

## 文件路径与配置示例

- 应用程序：`/Applications/CampusLogin.app`（Bundle ID：`io.wliafe.campus-login`）
- 数据与状态目录：`~/Library/Application Support/CampusLoginApp/`（目录 `0700`，文件 `0600`）
  - `config.json`：账号名与运行参数
  - `state.json`：最近事件代码、时间及 `authVerified` 验证标记
  - `app.lock`：单实例运行锁
- 运行日志：`~/Library/Logs/CampusLogin.log`（及轮转备份 `CampusLogin.log.1`，权限 `0600`）
- 钥匙串服务名：`io.wliafe.campus-login`
- 开机自启配置：`~/Library/LaunchAgents/io.wliafe.campus-login.plist`（在菜单栏勾选「开机自启」后创建）

`~/Library/Application Support/CampusLoginApp/config.json` 示例（可按需调整巡检周期或防抖时间）：

```json
{
  "checkIntervalSeconds": 300,
  "debounceSeconds": 2,
  "interfaceName": "en0",
  "requestTimeoutSeconds": 10,
  "username": "你的校园网账号"
}
```

## 构建、测试与安装

在 `macos/` 目录下执行（也可在仓库根目录直接执行 `./macos/scripts/test.sh`、`./macos/scripts/build.sh`、`./macos/scripts/install.sh`，编译产物位于 `macos/build/CampusLogin.app`）：

```bash
# 运行全部单元测试
./scripts/test.sh

# 仅编译到 macos/build/CampusLogin.app
./scripts/build.sh

# 编译并安装到 /Applications/CampusLogin.app
./scripts/install.sh
```

> 说明：`./scripts/install.sh` 仅更新 `/Applications/CampusLogin.app`，**不会**停用或卸载旧版 `local.campus-login`，也**不会**自动启用新应用的开机自启或自动拉起进程，确保实测验证通过前旧版后台兜底不受影响。

## 首次启动与真机实测流程

1. **启动应用并配置凭据**：
   - 打开 `/Applications/CampusLogin.app`（`open /Applications/CampusLogin.app`），右上角菜单栏出现 `CampusLogin` 图标。
   - 点击菜单栏图标，选择「配置校园网账号与密码…」，输入与网页登录完全一致的账号（**不要自行添加 `@xyw`**）与密码，点击「保存并检测」。
2. **模拟未登录状态验证真实认证**：
   - 在校园网门户的「用户自助服务」→ 首页「在线信息」中，找到 IP 与 `/usr/sbin/ipconfig getifaddr en0` 输出一致的在线记录并点击该行「注销」（注意页面右上角「注销登录」仅退出自助服务网站，不会踢掉联网会话）。
   - 在菜单栏点击「立即检测并登录」，观察状态依次变为「检测中」→「认证中」→「已联网」，且菜单中显示「真实认证：已验证」。
3. **开启开机自启**：
   - 确认实测通过后，在菜单栏勾选「开机自启」，应用会自动生成并启用 `~/Library/LaunchAgents/io.wliafe.campus-login.plist`。

## 实测通过后卸载旧版命令行程序

在新版 `CampusLogin.app` 实测认证与自启均正常后，执行以下一键命令即可完整停用并清理旧版 `local.campus-login` 的 LaunchAgent、专用钥匙串条目与配置目录：

```bash
/bin/bash "$HOME/Library/Application Support/CampusLogin/campus-login.sh" uninstall
```
