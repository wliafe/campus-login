import Foundation

/// Thread-safe rotating file logger that writes sanitized lifecycle and event records.
final class AppLogger {
    let logURL: URL
    private let maxBytes: Int
    private let queue = DispatchQueue(label: "io.wliafe.campus-login.logger")
    private let formatter: ISO8601DateFormatter

    static func defaultLogURL() -> URL {
        FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Logs/CampusLogin.log")
    }

    init(logURL: URL = AppLogger.defaultLogURL(), maxBytes: Int = 1_048_576) {
        self.logURL = logURL
        self.maxBytes = max(256, maxBytes)
        let fmt = ISO8601DateFormatter()
        fmt.timeZone = .current
        fmt.formatOptions = [.withInternetDateTime]
        self.formatter = fmt
    }

    func log(_ message: String) {
        let sanitized = message
            .replacingOccurrences(of: "\r", with: " ")
            .replacingOccurrences(of: "\n", with: " ")
        let timestamp = formatter.string(from: Date())
        let entry = "[\(timestamp)] \(sanitized)\n"
        queue.async { [logURL, maxBytes] in
            Self.append(entry: entry, to: logURL, maxBytes: maxBytes)
        }
    }

    func logEvent(_ code: EventCode, trigger: TriggerSource) {
        let timestamp = formatter.string(from: Date())
        let entry = "[\(timestamp)] event=\(code.rawValue) trigger=\(trigger.rawValue)\n"
        queue.async { [logURL, maxBytes] in
            Self.append(entry: entry, to: logURL, maxBytes: maxBytes)
        }
    }

    func flush() {
        queue.sync {}
    }

    private static func append(entry: String, to logURL: URL, maxBytes: Int) {
        let fm = FileManager.default
        let dir = logURL.deletingLastPathComponent()
        guard !FileSafety.isSymbolicLink(atPath: dir.path),
              !FileSafety.isSymbolicLink(atPath: logURL.path) else {
            return
        }
        try? fm.createDirectory(at: dir, withIntermediateDirectories: true)

        rotateIfNeeded(at: logURL, maxBytes: maxBytes)

        if !fm.fileExists(atPath: logURL.path) {
            fm.createFile(atPath: logURL.path, contents: nil, attributes: [.posixPermissions: 0o600])
        }

        guard let data = entry.data(using: .utf8),
              let handle = try? FileHandle(forWritingTo: logURL) else {
            return
        }
        do {
            try handle.seekToEnd()
            try handle.write(contentsOf: data)
            try handle.close()
        } catch {
            try? handle.close()
        }
    }

    private static func rotateIfNeeded(at logURL: URL, maxBytes: Int) {
        let fm = FileManager.default
        guard fm.fileExists(atPath: logURL.path),
              let attrs = try? fm.attributesOfItem(atPath: logURL.path),
              let fileSize = attrs[.size] as? NSNumber,
              fileSize.intValue > maxBytes else {
            return
        }

        let backupURL = URL(fileURLWithPath: logURL.path + ".1")
        guard !FileSafety.isSymbolicLink(atPath: backupURL.path) else {
            return
        }
        try? fm.removeItem(at: backupURL)
        do {
            try fm.moveItem(at: logURL, to: backupURL)
            try? fm.setAttributes([.posixPermissions: 0o600], ofItemAtPath: backupURL.path)
        } catch {
            return
        }
    }
}
