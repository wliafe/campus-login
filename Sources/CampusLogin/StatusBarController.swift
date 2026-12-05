import AppKit
import Foundation
import Network

/// Controls the macOS menu bar item, credential prompt, wake observer, and network path monitoring.
final class StatusBarController: NSObject, NSMenuDelegate {
    private let configStore: ConfigStore
    private let coordinator: LoginCoordinator
    private let launchAgentManager: LaunchAgentManager
    private let logger: AppLogger

    private let statusItem: NSStatusItem
    private let menu = NSMenu()
    private var isMenuOpen = false

    private let pathMonitor = NWPathMonitor()
    private let pathQueue = DispatchQueue(label: "io.wliafe.campus-login.nwpath")
    private var hasSeenInitialPath = false
    private var lastSatisfiedSignature: String?
    private var wakeObserver: NSObjectProtocol?

    private let timeFormatter: DateFormatter = {
        let fmt = DateFormatter()
        fmt.dateFormat = "MM-dd HH:mm:ss"
        return fmt
    }()

    init(
        configStore: ConfigStore,
        coordinator: LoginCoordinator,
        launchAgentManager: LaunchAgentManager,
        logger: AppLogger
    ) {
        self.configStore = configStore
        self.coordinator = coordinator
        self.launchAgentManager = launchAgentManager
        self.logger = logger
        self.statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        super.init()

        menu.delegate = self
        menu.autoenablesItems = false
        statusItem.menu = menu

        coordinator.onStateChange = { [weak self] in
            self?.refreshUI()
        }
        setupWakeObserver()
        setupNetworkMonitor()
        refreshUI()
    }

    func shutdown() {
        if let observer = wakeObserver {
            NSWorkspace.shared.notificationCenter.removeObserver(observer)
            wakeObserver = nil
        }
        pathMonitor.cancel()
    }

    // MARK: - NSMenuDelegate

    func menuWillOpen(_ menu: NSMenu) {
        isMenuOpen = true
        rebuildMenu()
    }

    func menuDidClose(_ menu: NSMenu) {
        isMenuOpen = false
    }

    // MARK: - UI Rendering

    private func refreshUI() {
        let snap = coordinator.snapshot()
        updateStatusButton(with: snap)
        if !isMenuOpen {
            rebuildMenu(with: snap)
        }
    }

    private func updateStatusButton(with snap: AppSnapshot) {
        guard let button = statusItem.button else { return }
        let presentation = statusPresentation(for: snap.status)

        if var image = NSImage(
            systemSymbolName: presentation.symbolName,
            accessibilityDescription: "CampusLogin"
        ) {
            let sizeCfg = NSImage.SymbolConfiguration(pointSize: 13, weight: .medium)
            if let color = presentation.color {
                let colorCfg = NSImage.SymbolConfiguration(paletteColors: [color])
                image = image.withSymbolConfiguration(sizeCfg.applying(colorCfg)) ?? image
                image.isTemplate = false
            } else {
                image = image.withSymbolConfiguration(sizeCfg) ?? image
                image.isTemplate = true
            }
            button.image = image
            button.imagePosition = .imageLeading
        }

        button.title = " \(presentation.barTitle)"
        button.toolTip = buildTooltip(for: snap, presentation: presentation)
    }

    private func rebuildMenu(with existingSnapshot: AppSnapshot? = nil) {
        let snap = existingSnapshot ?? coordinator.snapshot()
        let presentation = statusPresentation(for: snap.status)
        menu.removeAllItems()

        let statusHeader = NSMenuItem(
            title: "状态：\(presentation.menuTitle)",
            action: nil,
            keyEquivalent: ""
        )
        statusHeader.isEnabled = false
        if let dotImage = dotSymbolImage(color: presentation.color ?? .secondaryLabelColor) {
            statusHeader.image = dotImage
        }
        menu.addItem(statusHeader)

        let accountLine: String
        if let username = snap.username, !username.isEmpty {
            let verifiedLabel: String
            if snap.authVerified && snap.verifiedUsername == username {
                verifiedLabel = "真实认证：已验证"
            } else {
                verifiedLabel = "真实认证：未验证"
            }
            accountLine = "账号：\(username)（\(verifiedLabel)）"
        } else {
            accountLine = "账号：未配置（请先输入校园网账号与密码）"
        }
        let accountItem = NSMenuItem(title: accountLine, action: nil, keyEquivalent: "")
        accountItem.isEnabled = false
        menu.addItem(accountItem)

        let eventLine: String
        if let lastEvent = snap.lastEvent {
            let timeText = snap.lastEventTime.map { timeFormatter.string(from: $0) } ?? "--"
            eventLine = "最近：\(lastEvent.localizedSummary)（\(timeText)）"
        } else {
            eventLine = "最近：尚未执行检测"
        }
        let eventItem = NSMenuItem(title: eventLine, action: nil, keyEquivalent: "")
        eventItem.isEnabled = false
        menu.addItem(eventItem)

        let metaItem = NSMenuItem(
            title: "网卡 \(snap.interfaceName) · 兜底巡检每 \(snap.checkIntervalSeconds) 秒",
            action: nil,
            keyEquivalent: ""
        )
        metaItem.isEnabled = false
        menu.addItem(metaItem)

        menu.addItem(.separator())

        let checkItem = NSMenuItem(
            title: snap.isRunning ? "正在检测与认证…" : "立即检测并登录",
            action: #selector(handleCheckNow),
            keyEquivalent: "r"
        )
        checkItem.target = self
        checkItem.isEnabled = !snap.isRunning
        menu.addItem(checkItem)

        let hasUsername = !(snap.username ?? "").isEmpty
        let credItem = NSMenuItem(
            title: hasUsername ? "修改校园网账号与密码…" : "配置校园网账号与密码…",
            action: #selector(handleConfigureCredentials),
            keyEquivalent: ""
        )
        credItem.target = self
        menu.addItem(credItem)

        let clearItem = NSMenuItem(
            title: "清除已保存凭据…",
            action: #selector(handleClearCredentials),
            keyEquivalent: ""
        )
        clearItem.target = self
        clearItem.isEnabled = hasUsername
        menu.addItem(clearItem)

        menu.addItem(.separator())

        let launchItem = NSMenuItem(
            title: "开机自启",
            action: #selector(handleToggleLaunchAtLogin),
            keyEquivalent: ""
        )
        launchItem.target = self
        launchItem.state = launchAgentManager.isEnabled() ? .on : .off
        menu.addItem(launchItem)

        let logItem = NSMenuItem(
            title: "打开运行日志",
            action: #selector(handleOpenLog),
            keyEquivalent: ""
        )
        logItem.target = self
        menu.addItem(logItem)

        let dataDirItem = NSMenuItem(
            title: "打开数据目录",
            action: #selector(handleOpenDataDirectory),
            keyEquivalent: ""
        )
        dataDirItem.target = self
        menu.addItem(dataDirItem)

        menu.addItem(.separator())

        let quitItem = NSMenuItem(
            title: "退出 CampusLogin",
            action: #selector(handleQuit),
            keyEquivalent: "q"
        )
        quitItem.target = self
        menu.addItem(quitItem)
    }

    private struct StatusPresentation {
        let symbolName: String
        let color: NSColor?
        let barTitle: String
        let menuTitle: String
    }

    private func statusPresentation(for status: LoginStatus) -> StatusPresentation {
        switch status {
        case .idle:
            return StatusPresentation(
                symbolName: "network",
                color: nil,
                barTitle: "待检测",
                menuTitle: "待检测"
            )
        case .checking:
            return StatusPresentation(
                symbolName: "arrow.triangle.2.circlepath.circle.fill",
                color: .systemOrange,
                barTitle: "检测中",
                menuTitle: "正在检测网络…"
            )
        case .authenticating:
            return StatusPresentation(
                symbolName: "arrow.triangle.2.circlepath.circle.fill",
                color: .systemOrange,
                barTitle: "认证中",
                menuTitle: "正在提交校园网认证…"
            )
        case .online:
            return StatusPresentation(
                symbolName: "checkmark.circle.fill",
                color: .systemGreen,
                barTitle: "已联网",
                menuTitle: "已联网"
            )
        case .unconfigured(let networkOnline):
            return StatusPresentation(
                symbolName: "exclamationmark.circle.fill",
                color: .systemOrange,
                barTitle: "未配置",
                menuTitle: networkOnline ? "未配置账号（当前已联网）" : "未配置账号"
            )
        case .needsAuth(let code):
            return StatusPresentation(
                symbolName: "lock.circle.fill",
                color: .systemOrange,
                barTitle: "需认证",
                menuTitle: "需认证：\(code.localizedSummary)"
            )
        case .error(let code):
            let barTitle = code == .ethernetUnavailable ? "无有线" : "异常"
            return StatusPresentation(
                symbolName: "exclamationmark.triangle.fill",
                color: .systemRed,
                barTitle: barTitle,
                menuTitle: "异常：\(code.localizedSummary)"
            )
        }
    }

    private func buildTooltip(for snap: AppSnapshot, presentation: StatusPresentation) -> String {
        var lines = ["CampusLogin：\(presentation.menuTitle)"]
        if let username = snap.username, !username.isEmpty {
            let verified = (snap.authVerified && snap.verifiedUsername == username) ? "已验证" : "未验证"
            lines.append("账号：\(username)（\(verified)）")
        } else {
            lines.append("账号：未配置")
        }
        if let lastEvent = snap.lastEvent, let time = snap.lastEventTime {
            lines.append("最近事件：\(lastEvent.rawValue) (\(timeFormatter.string(from: time)))")
        }
        return lines.joined(separator: "\n")
    }

    private func dotSymbolImage(color: NSColor) -> NSImage? {
        guard let base = NSImage(systemSymbolName: "circle.fill", accessibilityDescription: nil) else {
            return nil
        }
        let cfg = NSImage.SymbolConfiguration(pointSize: 9, weight: .regular)
            .applying(NSImage.SymbolConfiguration(paletteColors: [color]))
        let result = base.withSymbolConfiguration(cfg)
        result?.isTemplate = false
        return result
    }

    // MARK: - Actions

    @objc private func handleCheckNow() {
        coordinator.triggerNow(.manual)
    }

    @objc private func handleConfigureCredentials() {
        let alert = NSAlert()
        alert.messageText = "配置校园网账号与密码"
        alert.informativeText = "请输入与校园网登录页完全一致的账号（不要自行添加 @xyw 后缀）及密码；密码将加密保存至 macOS 钥匙串。"
        alert.addButton(withTitle: "保存并检测")
        alert.addButton(withTitle: "取消")

        let container = NSView(frame: NSRect(x: 0, y: 0, width: 320, height: 64))
        let userLabel = NSTextField(labelWithString: "账号：")
        userLabel.frame = NSRect(x: 0, y: 38, width: 52, height: 20)
        let userField = NSTextField(frame: NSRect(x: 56, y: 36, width: 264, height: 24))
        userField.placeholderString = "校园网账号"
        userField.stringValue = configStore.config.username ?? ""

        let passLabel = NSTextField(labelWithString: "密码：")
        passLabel.frame = NSRect(x: 0, y: 6, width: 52, height: 20)
        let passField = NSSecureTextField(frame: NSRect(x: 56, y: 4, width: 264, height: 24))
        passField.placeholderString = "密码（密文输入）"

        userField.nextKeyView = passField
        passField.nextKeyView = userField
        container.addSubview(userLabel)
        container.addSubview(userField)
        container.addSubview(passLabel)
        container.addSubview(passField)

        alert.accessoryView = container
        alert.window.initialFirstResponder = userField.stringValue.isEmpty ? userField : passField
        NSApp.activate(ignoringOtherApps: true)

        while alert.runModal() == .alertFirstButtonReturn {
            let usernameInput = userField.stringValue
            let passwordInput = passField.stringValue
            switch coordinator.saveCredentials(username: usernameInput, password: passwordInput) {
            case .success:
                return
            case .failure(.invalidUsername):
                alert.informativeText = "账号不能为空、不能包含空白字符，且长度不超过 30 个字符。"
            case .failure(.emptyPassword):
                alert.informativeText = "密码不能为空，请输入校园网密码。"
            case .failure(.keychainFailed):
                alert.informativeText = "保存到 macOS 钥匙串失败，请确认钥匙串已解锁后重试。"
            case .failure(.storageFailed):
                alert.informativeText = "保存账号配置失败，请检查数据目录权限。"
            }
        }
    }

    @objc private func handleClearCredentials() {
        let alert = NSAlert()
        alert.alertStyle = .warning
        alert.messageText = "清除已保存凭据？"
        alert.informativeText = "将删除 CampusLogin 在 macOS 钥匙串中保存的密码以及配置中的账号名，不影响原有命令行脚本的数据。"
        alert.addButton(withTitle: "清除")
        alert.addButton(withTitle: "取消")
        NSApp.activate(ignoringOtherApps: true)

        guard alert.runModal() == .alertFirstButtonReturn else { return }
        if case .failure = coordinator.clearCredentials() {
            let errAlert = NSAlert()
            errAlert.alertStyle = .critical
            errAlert.messageText = "清除凭据失败"
            errAlert.informativeText = "无法删除钥匙串条目，请查看日志或使用「钥匙串访问」检查权限。"
            errAlert.runModal()
        }
    }

    @objc private func handleToggleLaunchAtLogin() {
        let next = !launchAgentManager.isEnabled()
        do {
            try launchAgentManager.setEnabled(next)
            logger.log("Launch at login set to \(next)")
        } catch {
            logger.log("Failed to toggle launch at login: \(error.localizedDescription)")
        }
        refreshUI()
    }

    @objc private func handleOpenLog() {
        logger.flush()
        if !FileManager.default.fileExists(atPath: logger.logURL.path) {
            logger.log("Log opened")
            logger.flush()
        }
        NSWorkspace.shared.open(logger.logURL)
    }

    @objc private func handleOpenDataDirectory() {
        try? FileSafety.ensurePrivateDirectory(at: configStore.directoryURL)
        NSWorkspace.shared.open(configStore.directoryURL)
    }

    @objc private func handleQuit() {
        NSApplication.shared.terminate(nil)
    }

    // MARK: - Wake & Network Listeners

    private func setupWakeObserver() {
        wakeObserver = NSWorkspace.shared.notificationCenter.addObserver(
            forName: NSWorkspace.didWakeNotification,
            object: nil,
            queue: .main
        ) { [weak self] _ in
            self?.coordinator.scheduleDebouncedCheck(trigger: .systemWake)
        }
    }

    private func setupNetworkMonitor() {
        pathMonitor.pathUpdateHandler = { [weak self] path in
            DispatchQueue.main.async {
                guard let self else { return }
                let interfaces = path.availableInterfaces
                    .map { "\($0.name):\($0.type)" }
                    .sorted()
                    .joined(separator: ",")
                let signature = "\(path.status)-\(interfaces)"

                if !self.hasSeenInitialPath {
                    self.hasSeenInitialPath = true
                    if path.status == .satisfied {
                        self.lastSatisfiedSignature = signature
                    }
                    return
                }

                guard path.status == .satisfied, signature != self.lastSatisfiedSignature else {
                    return
                }
                self.lastSatisfiedSignature = signature
                self.coordinator.scheduleDebouncedCheck(trigger: .networkChange)
            }
        }
        pathMonitor.start(queue: pathQueue)
    }
}
