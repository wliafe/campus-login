<p align="center">
  <img src="macos/Resources/AppIcon.png" alt="CampusLogin" width="128" height="128" />
</p>

# CampusLogin (`campus-login`)

校园网自动登录客户端双端单仓（Monorepo），macOS 与 Windows 统一使用 **CampusLogin** 品牌、同源应用/动态矢量地球状态图标及一致的 **纯 HTTP Dr.COM 4.X** 加密认证协议：

| 目录 | 应用名称 | 平台与技术栈 | 详细文档 |
| --- | --- | --- | --- |
| `macos/` | **CampusLogin** (`CampusLogin.app`) | macOS 原生 Swift（AppKit + Network + Security）菜单栏应用 | [macos/README.md](macos/README.md) |
| `windows/` | **CampusLogin** (`CampusLogin.exe`) | Windows 10/11（Python 3.13 + PySide6-Essentials）纯 HTTP 系统托盘应用 | [windows/README.md](windows/README.md) |

## 目录结构

```text
campus-login/
├── macos/      # 原生 Swift macOS 菜单栏应用 CampusLogin
└── windows/    # Python 3.13 + PySide6-Essentials Windows 托盘应用 CampusLogin
```

## 常用开发、测试与构建命令

### macOS (`macos/`)

在仓库根目录直接执行：

```bash
# 运行全部单元测试
./macos/scripts/test.sh

# 编译签名到 macos/build/CampusLogin.app
./macos/scripts/build.sh

# 编译并安装到 /Applications/CampusLogin.app
./macos/scripts/install.sh
```

更多配置、真机实测与排障说明见 [macos/README.md](macos/README.md)。

### Windows (`windows/`)

进入 `windows/` 目录执行开发、测试与代码检查命令：

```powershell
cd windows
uv sync --group dev
uv run pytest
uv run ruff check .
uv run campus-login
```

在 64 位 Windows 上运行以下任一命令。脚本会先清空 `windows/dist/`，然后只生成单文件程序 `windows/dist/CampusLogin.exe`。

```powershell
# 在仓库根目录执行
.\windows\scripts\build.ps1

# 或在 windows/ 目录内执行
.\scripts\build.ps1
```

更多安装、旧版 `CampusLink` 自动迁移与排障说明见 [windows/README.md](windows/README.md)。
