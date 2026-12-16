import Foundation

enum CredentialConfigError: Error, Equatable {
    case invalidUsername
    case emptyPassword
    case keychainFailed
    case storageFailed
}

/// Coordinates serial mutual exclusion, debounced wake/network triggers, periodic checks, and credential updates.
final class LoginCoordinator {
    private let configStore: ConfigStore
    private let credentialStore: CredentialStore
    private let authenticator: CampusAuthenticator
    private let logger: AppLogger

    private let workQueue = DispatchQueue(label: "io.wliafe.campus-login.coordinator")
    private let executionQueue = DispatchQueue(label: "io.wliafe.campus-login.runner", qos: .utility)

    private var isRunning = false
    private var isShutDown = false
    private var pendingTrigger: TriggerSource?
    private var debounceWorkItem: DispatchWorkItem?
    private var periodicTimer: DispatchSourceTimer?
    private var currentStatus: LoginStatus

    var onStateChange: (() -> Void)?

    init(
        configStore: ConfigStore,
        credentialStore: CredentialStore,
        authenticator: CampusAuthenticator,
        logger: AppLogger
    ) {
        self.configStore = configStore
        self.credentialStore = credentialStore
        self.authenticator = authenticator
        self.logger = logger

        let hasUsername = PortalParser.validateUsername(configStore.config.username ?? "") != nil
        if !hasUsername {
            self.currentStatus = .unconfigured(networkOnline: false)
        } else if let lastEvent = configStore.state.lastEvent {
            let dummyOutcome = CheckOutcome(
                eventCode: lastEvent,
                networkOnline: lastEvent == .online || lastEvent == .authVerified,
                timestamp: configStore.state.lastEventTime ?? Date()
            )
            self.currentStatus = Self.deriveStatus(outcome: dummyOutcome, hasUsername: true)
        } else {
            self.currentStatus = .idle
        }
    }

    static func deriveStatus(outcome: CheckOutcome, hasUsername: Bool) -> LoginStatus {
        if !hasUsername {
            return .unconfigured(networkOnline: outcome.networkOnline)
        }
        switch outcome.eventCode {
        case .online, .authVerified:
            return .online
        case .credentialsMissing, .keychainUnavailable, .credentialsInvalid, .authRejected, .authConnectivityFailed:
            return .needsAuth(outcome.eventCode)
        default:
            return .error(outcome.eventCode)
        }
    }

    func snapshot() -> AppSnapshot {
        let cfg = configStore.config
        let st = configStore.state
        return workQueue.sync {
            AppSnapshot(
                status: currentStatus,
                username: cfg.username,
                authVerified: st.authVerified,
                verifiedUsername: st.verifiedUsername,
                lastEvent: st.lastEvent,
                lastEventTime: st.lastEventTime,
                isRunning: isRunning,
                checkIntervalSeconds: cfg.effectiveCheckIntervalSeconds,
                interfaceName: cfg.effectiveInterfaceName
            )
        }
    }

    func startPeriodicChecks() {
        workQueue.async { [weak self] in
            self?.configurePeriodicTimerOnWorkQueue()
        }
    }

    func reloadSchedule() {
        workQueue.async { [weak self] in
            self?.configurePeriodicTimerOnWorkQueue()
        }
    }

    func triggerNow(_ trigger: TriggerSource) {
        workQueue.async { [weak self] in
            self?.enqueueOrStartOnWorkQueue(trigger: trigger)
        }
    }

    func scheduleDebouncedCheck(trigger: TriggerSource, delay: TimeInterval? = nil) {
        let resolvedDelay = delay ?? configStore.config.effectiveDebounceSeconds
        workQueue.async { [weak self] in
            guard let self, !self.isShutDown else { return }
            self.debounceWorkItem?.cancel()
            let item = DispatchWorkItem { [weak self] in
                guard let self else { return }
                self.debounceWorkItem = nil
                self.enqueueOrStartOnWorkQueue(trigger: trigger)
            }
            self.debounceWorkItem = item
            self.workQueue.asyncAfter(deadline: .now() + resolvedDelay, execute: item)
        }
    }

    @discardableResult
    func saveCredentials(username rawUsername: String, password: String) -> Result<Void, CredentialConfigError> {
        guard let username = PortalParser.validateUsername(rawUsername) else {
            return .failure(.invalidUsername)
        }
        guard !password.isEmpty else {
            return .failure(.emptyPassword)
        }

        let previousUsername = configStore.config.username
        do {
            try credentialStore.savePassword(password, account: username)
        } catch {
            return .failure(.keychainFailed)
        }

        guard configStore.setUsername(username) else {
            if previousUsername != username {
                try? credentialStore.deletePassword(account: username)
            }
            return .failure(.storageFailed)
        }

        _ = configStore.resetVerification(event: .credentialsUpdated)
        if let previousUsername, previousUsername != username {
            try? credentialStore.deletePassword(account: previousUsername)
        }

        logger.logEvent(.credentialsUpdated, trigger: .credentialsUpdated)
        workQueue.async { [weak self] in
            guard let self, !self.isShutDown else { return }
            if !self.isRunning {
                self.currentStatus = .needsAuth(.credentialsUpdated)
            }
            self.notifyStateChange()
            self.enqueueOrStartOnWorkQueue(trigger: .credentialsUpdated)
        }
        return .success(())
    }

    @discardableResult
    func clearCredentials() -> Result<Void, CredentialStoreError> {
        do {
            try credentialStore.deleteAllCredentials()
        } catch let error as CredentialStoreError {
            return .failure(error)
        } catch {
            return .failure(.deleteFailed(-1))
        }

        _ = configStore.setUsername(nil)
        _ = configStore.resetVerification(event: .credentialsCleared)
        logger.logEvent(.credentialsCleared, trigger: .manual)

        workQueue.async { [weak self] in
            guard let self, !self.isShutDown else { return }
            if !self.isRunning {
                self.currentStatus = .unconfigured(networkOnline: false)
            }
            self.notifyStateChange()
        }
        return .success(())
    }

    func shutdown() {
        workQueue.sync {
            isShutDown = true
            debounceWorkItem?.cancel()
            debounceWorkItem = nil
            pendingTrigger = nil
            periodicTimer?.cancel()
            periodicTimer = nil
        }
    }

    // MARK: - Private Helpers (WorkQueue Only)

    private func configurePeriodicTimerOnWorkQueue() {
        periodicTimer?.cancel()
        periodicTimer = nil
        guard !isShutDown else { return }

        let interval = configStore.config.effectiveCheckIntervalSeconds
        let timer = DispatchSource.makeTimerSource(queue: workQueue)
        timer.schedule(deadline: .now() + .seconds(interval), repeating: .seconds(interval))
        timer.setEventHandler { [weak self] in
            self?.enqueueOrStartOnWorkQueue(trigger: .periodic)
        }
        periodicTimer = timer
        timer.resume()
    }

    private func enqueueOrStartOnWorkQueue(trigger: TriggerSource) {
        guard !isShutDown else { return }
        if isRunning {
            if pendingTrigger == nil || trigger == .manual || trigger == .credentialsUpdated {
                pendingTrigger = trigger
            }
            return
        }

        isRunning = true
        currentStatus = .checking
        notifyStateChange()

        let currentConfig = configStore.config
        executionQueue.async { [weak self] in
            guard let self else { return }
            let outcome = self.authenticator.runOnce(config: currentConfig) { [weak self] phase in
                self?.workQueue.async { [weak self] in
                    guard let self, self.isRunning, !self.isShutDown else { return }
                    self.currentStatus = phase
                    self.notifyStateChange()
                }
            }

            _ = self.configStore.recordOutcome(outcome)
            self.logger.logEvent(outcome.eventCode, trigger: trigger)

            self.workQueue.async { [weak self] in
                guard let self else { return }
                let hasUsername = PortalParser.validateUsername(self.configStore.config.username ?? "") != nil
                self.currentStatus = Self.deriveStatus(outcome: outcome, hasUsername: hasUsername)
                self.isRunning = false
                let nextTrigger = self.isShutDown ? nil : self.pendingTrigger
                self.pendingTrigger = nil
                self.notifyStateChange()
                if let nextTrigger {
                    self.enqueueOrStartOnWorkQueue(trigger: nextTrigger)
                }
            }
        }
    }

    private func notifyStateChange() {
        DispatchQueue.main.async { [weak self] in
            self?.onStateChange?()
        }
    }
}
