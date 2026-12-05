import Foundation

struct AppConfig: Codable, Equatable {
    var username: String?
    var interfaceName: String
    var checkIntervalSeconds: Int
    var debounceSeconds: Double
    var requestTimeoutSeconds: Int

    enum CodingKeys: String, CodingKey {
        case username
        case interfaceName
        case checkIntervalSeconds
        case debounceSeconds
        case requestTimeoutSeconds
    }

    init(
        username: String? = nil,
        interfaceName: String = "en0",
        checkIntervalSeconds: Int = 300,
        debounceSeconds: Double = 2.0,
        requestTimeoutSeconds: Int = 10
    ) {
        self.username = username
        self.interfaceName = interfaceName
        self.checkIntervalSeconds = checkIntervalSeconds
        self.debounceSeconds = debounceSeconds
        self.requestTimeoutSeconds = requestTimeoutSeconds
    }

    init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        self.username = try container.decodeIfPresent(String.self, forKey: .username)
        self.interfaceName = try container.decodeIfPresent(String.self, forKey: .interfaceName) ?? "en0"
        self.checkIntervalSeconds = try container.decodeIfPresent(Int.self, forKey: .checkIntervalSeconds) ?? 300
        self.debounceSeconds = try container.decodeIfPresent(Double.self, forKey: .debounceSeconds) ?? 2.0
        self.requestTimeoutSeconds = try container.decodeIfPresent(Int.self, forKey: .requestTimeoutSeconds) ?? 10
    }

    var effectiveInterfaceName: String {
        let trimmed = interfaceName.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? "en0" : trimmed
    }

    var effectiveCheckIntervalSeconds: Int {
        min(max(checkIntervalSeconds, 30), 86_400)
    }

    var effectiveDebounceSeconds: Double {
        min(max(debounceSeconds, 0.1), 30.0)
    }

    var effectiveRequestTimeoutSeconds: Int {
        min(max(requestTimeoutSeconds, 2), 30)
    }
}

struct AppState: Codable, Equatable {
    var lastEvent: EventCode?
    var lastEventTime: Date?
    var authVerified: Bool
    var verifiedUsername: String?

    enum CodingKeys: String, CodingKey {
        case lastEvent
        case lastEventTime
        case authVerified
        case verifiedUsername
    }

    init(
        lastEvent: EventCode? = nil,
        lastEventTime: Date? = nil,
        authVerified: Bool = false,
        verifiedUsername: String? = nil
    ) {
        self.lastEvent = lastEvent
        self.lastEventTime = lastEventTime
        self.authVerified = authVerified
        self.verifiedUsername = verifiedUsername
    }

    init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        self.lastEvent = try container.decodeIfPresent(EventCode.self, forKey: .lastEvent)
        self.lastEventTime = try container.decodeIfPresent(Date.self, forKey: .lastEventTime)
        self.authVerified = try container.decodeIfPresent(Bool.self, forKey: .authVerified) ?? false
        self.verifiedUsername = try container.decodeIfPresent(String.self, forKey: .verifiedUsername)
    }
}

/// Manages persistent application configuration and authentication verification state with 0600 atomic writes.
final class ConfigStore {
    let directoryURL: URL
    let configURL: URL
    let stateURL: URL
    private let logger: AppLogger?
    private let lock = NSLock()
    private var _config: AppConfig = AppConfig()
    private var _state: AppState = AppState()

    var config: AppConfig {
        lock.withLock { _config }
    }

    var state: AppState {
        lock.withLock { _state }
    }

    static func defaultDirectoryURL() -> URL {
        FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Application Support/CampusLoginApp")
    }

    init(directoryURL: URL = ConfigStore.defaultDirectoryURL(), logger: AppLogger? = nil) {
        self.directoryURL = directoryURL
        self.configURL = directoryURL.appendingPathComponent("config.json")
        self.stateURL = directoryURL.appendingPathComponent("state.json")
        self.logger = logger
        load()
    }

    func load() {
        lock.withLock {
            guard !FileSafety.isSymbolicLink(atPath: directoryURL.path) else {
                logger?.log("Refused to load from symbolic link directory")
                return
            }

            if let loadedConfig: AppConfig = readJSON(at: configURL, label: "config") {
                _config = loadedConfig
            } else if !FileManager.default.fileExists(atPath: configURL.path) {
                _config = AppConfig()
            }

            if let loadedState: AppState = readJSON(at: stateURL, label: "state") {
                _state = loadedState
            } else if !FileManager.default.fileExists(atPath: stateURL.path) {
                _state = AppState()
            }
        }
    }

    @discardableResult
    func saveConfig() -> Bool {
        lock.withLock {
            writeJSON(_config, to: configURL, label: "config")
        }
    }

    @discardableResult
    func saveState() -> Bool {
        lock.withLock {
            writeJSON(_state, to: stateURL, label: "state")
        }
    }

    @discardableResult
    func setUsername(_ username: String?) -> Bool {
        lock.withLock {
            let previous = _config.username
            _config.username = username
            guard writeJSON(_config, to: configURL, label: "config") else {
                _config.username = previous
                return false
            }
            return true
        }
    }

    @discardableResult
    func setCheckIntervalSeconds(_ seconds: Int) -> Bool {
        lock.withLock {
            let previous = _config.checkIntervalSeconds
            _config.checkIntervalSeconds = seconds
            guard writeJSON(_config, to: configURL, label: "config") else {
                _config.checkIntervalSeconds = previous
                return false
            }
            return true
        }
    }

    @discardableResult
    func recordOutcome(_ outcome: CheckOutcome) -> Bool {
        lock.withLock {
            let previous = _state
            _state.lastEvent = outcome.eventCode
            _state.lastEventTime = outcome.timestamp
            if let verified = outcome.authVerifiedChange {
                _state.authVerified = verified
                _state.verifiedUsername = verified ? outcome.verifiedUsername : nil
            }
            guard writeJSON(_state, to: stateURL, label: "state") else {
                _state = previous
                return false
            }
            return true
        }
    }

    @discardableResult
    func resetVerification(event: EventCode? = nil, timestamp: Date = Date()) -> Bool {
        lock.withLock {
            let previous = _state
            _state.authVerified = false
            _state.verifiedUsername = nil
            if let event {
                _state.lastEvent = event
                _state.lastEventTime = timestamp
            }
            guard writeJSON(_state, to: stateURL, label: "state") else {
                _state = previous
                return false
            }
            return true
        }
    }

    // MARK: - Private Helpers (Caller Holds Lock)

    private func readJSON<T: Decodable>(at url: URL, label: String) -> T? {
        let fm = FileManager.default
        guard fm.fileExists(atPath: url.path) else {
            return nil
        }
        guard !FileSafety.isSymbolicLink(atPath: url.path) else {
            logger?.log("Refused symbolic link \(label) file")
            return nil
        }
        do {
            let data = try Data(contentsOf: url)
            let decoder = JSONDecoder()
            decoder.dateDecodingStrategy = .iso8601
            return try decoder.decode(T.self, from: data)
        } catch {
            logger?.log("Failed to decode \(label): \(error.localizedDescription)")
            return nil
        }
    }

    private func writeJSON<T: Encodable>(_ value: T, to targetURL: URL, label: String) -> Bool {
        let fm = FileManager.default
        do {
            try FileSafety.ensurePrivateDirectory(at: directoryURL)
            guard !FileSafety.isSymbolicLink(atPath: targetURL.path) else {
                logger?.log("Refused symbolic link \(label) file")
                return false
            }

            let encoder = JSONEncoder()
            encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
            encoder.dateEncodingStrategy = .iso8601
            var data = try encoder.encode(value)
            data.append(0x0A)

            let tempURL = directoryURL.appendingPathComponent(".\(targetURL.lastPathComponent).tmp.\(UUID().uuidString)")
            defer { try? fm.removeItem(at: tempURL) }
            try data.write(to: tempURL)
            try fm.setAttributes([.posixPermissions: 0o600], ofItemAtPath: tempURL.path)

            if fm.fileExists(atPath: targetURL.path) {
                _ = try fm.replaceItemAt(targetURL, withItemAt: tempURL, options: .usingNewMetadataOnly)
            } else {
                try fm.moveItem(at: tempURL, to: targetURL)
            }
            try fm.setAttributes([.posixPermissions: 0o600], ofItemAtPath: targetURL.path)
            return true
        } catch {
            logger?.log("Failed to save \(label): \(error.localizedDescription)")
            return false
        }
    }
}
