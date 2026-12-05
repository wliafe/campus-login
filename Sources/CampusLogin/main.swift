import AppKit
import Darwin
import Foundation

final class AppDelegate: NSObject, NSApplicationDelegate {
    private let logger: AppLogger
    private let configStore: ConfigStore
    private let credentialStore: KeychainCredentialStore
    private let authenticator: CampusAuthenticator
    private let coordinator: LoginCoordinator
    private let launchAgentManager: LaunchAgentManager
    private var statusBarController: StatusBarController?
    private var signalSources: [DispatchSourceSignal] = []

    override init() {
        let logger = AppLogger()
        let configStore = ConfigStore(logger: logger)
        let credentialStore = KeychainCredentialStore()
        let authenticator = CampusAuthenticator(credentialStore: credentialStore)
        let coordinator = LoginCoordinator(
            configStore: configStore,
            credentialStore: credentialStore,
            authenticator: authenticator,
            logger: logger
        )
        self.logger = logger
        self.configStore = configStore
        self.credentialStore = credentialStore
        self.authenticator = authenticator
        self.coordinator = coordinator
        self.launchAgentManager = LaunchAgentManager()
        super.init()
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        installEditMenu()
        installSignalHandlers()
        statusBarController = StatusBarController(
            configStore: configStore,
            coordinator: coordinator,
            launchAgentManager: launchAgentManager,
            logger: logger
        )
        logger.log("CampusLogin started")
        coordinator.startPeriodicChecks()
        coordinator.triggerNow(.startup)
    }

    func applicationWillTerminate(_ notification: Notification) {
        logger.log("CampusLogin terminating")
        statusBarController?.shutdown()
        coordinator.shutdown()
        logger.flush()
    }

    private func installEditMenu() {
        let mainMenu = NSMenu()
        let editItem = NSMenuItem()
        let editMenu = NSMenu(title: "Edit")
        editMenu.addItem(withTitle: "Undo", action: Selector(("undo:")), keyEquivalent: "z")
        editMenu.addItem(withTitle: "Redo", action: Selector(("redo:")), keyEquivalent: "Z")
        editMenu.addItem(.separator())
        editMenu.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        editMenu.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        editMenu.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        editMenu.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editItem.submenu = editMenu
        mainMenu.addItem(editItem)
        NSApplication.shared.mainMenu = mainMenu
    }

    private func installSignalHandlers() {
        for sig in [SIGTERM, SIGINT] {
            signal(sig, SIG_IGN)
            let source = DispatchSource.makeSignalSource(signal: sig, queue: .main)
            source.setEventHandler {
                NSApplication.shared.terminate(nil)
            }
            source.resume()
            signalSources.append(source)
        }
    }
}

func acquireSingleInstanceLock() -> Int32? {
    let dirURL = ConfigStore.defaultDirectoryURL()
    do {
        try FileSafety.ensurePrivateDirectory(at: dirURL)
    } catch {
        return nil
    }
    let lockURL = dirURL.appendingPathComponent("app.lock")
    guard !FileSafety.isSymbolicLink(atPath: lockURL.path) else {
        return nil
    }

    let fd = open(lockURL.path, O_CREAT | O_RDWR, 0o600)
    guard fd >= 0 else { return nil }
    if flock(fd, LOCK_EX | LOCK_NB) != 0 {
        close(fd)
        return nil
    }
    return fd
}

guard let instanceLockFD = acquireSingleInstanceLock() else {
    exit(0)
}
_ = instanceLockFD

let app = NSApplication.shared
app.setActivationPolicy(.accessory)
let delegate = AppDelegate()
app.delegate = delegate
app.run()
