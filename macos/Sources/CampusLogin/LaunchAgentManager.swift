import Darwin
import Foundation

/// Manages the macOS LaunchAgent plist (`io.wliafe.campus-login`) for login auto-start.
struct LaunchAgentManager {
    let label: String
    let executablePath: String
    let plistURL: URL

    static func defaultPlistURL(label: String = "io.wliafe.campus-login") -> URL {
        FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/LaunchAgents/\(label).plist")
    }

    init(
        label: String = "io.wliafe.campus-login",
        executablePath: String = "/Applications/CampusLogin.app/Contents/MacOS/CampusLogin",
        plistURL: URL = LaunchAgentManager.defaultPlistURL()
    ) {
        self.label = label
        self.executablePath = executablePath
        self.plistURL = plistURL
    }

    func isEnabled() -> Bool {
        guard !FileSafety.isSymbolicLink(atPath: plistURL.path),
              let plist = readPlist() else {
            return false
        }
        return (plist["Label"] as? String) == label
            && (plist["RunAtLoad"] as? Bool) == true
            && (plist["ProgramArguments"] as? [String]) == [executablePath]
    }

    func plistContent() -> String {
        """
        <?xml version="1.0" encoding="UTF-8"?>
        <!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
        <plist version="1.0">
        <dict>
        \t<key>Label</key>
        \t<string>\(xmlEscape(label))</string>
        \t<key>ProgramArguments</key>
        \t<array>
        \t\t<string>\(xmlEscape(executablePath))</string>
        \t</array>
        \t<key>RunAtLoad</key>
        \t<true/>
        \t<key>KeepAlive</key>
        \t<false/>
        \t<key>ProcessType</key>
        \t<string>Interactive</string>
        \t<key>StandardOutPath</key>
        \t<string>/dev/null</string>
        \t<key>StandardErrorPath</key>
        \t<string>/dev/null</string>
        </dict>
        </plist>
        """
    }

    func setEnabled(_ enabled: Bool) throws {
        let fm = FileManager.default
        let serviceTarget = "gui/\(getuid())/\(label)"

        guard !FileSafety.isSymbolicLink(atPath: plistURL.path) else {
            throw NSError(
                domain: "CampusLogin.LaunchAgent",
                code: 1,
                userInfo: [NSLocalizedDescriptionKey: "拒绝操作符号链接启动配置"]
            )
        }

        if enabled {
            if let existing = readPlist(), !ownsPlist(existing) {
                throw NSError(
                    domain: "CampusLogin.LaunchAgent",
                    code: 2,
                    userInfo: [NSLocalizedDescriptionKey: "同名启动配置不属于 CampusLogin"]
                )
            }
            let dir = plistURL.deletingLastPathComponent()
            try fm.createDirectory(at: dir, withIntermediateDirectories: true)
            let data = Data((plistContent() + "\n").utf8)
            try data.write(to: plistURL, options: .atomic)
            try? fm.setAttributes([.posixPermissions: 0o644], ofItemAtPath: plistURL.path)
            _ = runLaunchctl(["enable", serviceTarget])
        } else {
            _ = runLaunchctl(["disable", serviceTarget])
            if fm.fileExists(atPath: plistURL.path) {
                if let existing = readPlist(), !ownsPlist(existing) {
                    throw NSError(
                        domain: "CampusLogin.LaunchAgent",
                        code: 2,
                        userInfo: [NSLocalizedDescriptionKey: "同名启动配置不属于 CampusLogin"]
                    )
                }
                try fm.removeItem(at: plistURL)
            }
        }
    }

    private func readPlist() -> [String: Any]? {
        guard let data = try? Data(contentsOf: plistURL),
              let plist = try? PropertyListSerialization.propertyList(
                  from: data,
                  options: [],
                  format: nil
              ) as? [String: Any] else {
            return nil
        }
        return plist
    }

    private func ownsPlist(_ plist: [String: Any]) -> Bool {
        let plistLabel = plist["Label"] as? String
        let args = plist["ProgramArguments"] as? [String]
        return plistLabel == label && args == [executablePath]
    }

    private func runLaunchctl(_ arguments: [String]) -> Int32 {
        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: "/bin/launchctl")
        proc.arguments = arguments
        proc.standardInput = FileHandle.nullDevice
        proc.standardOutput = FileHandle.nullDevice
        proc.standardError = FileHandle.nullDevice
        do {
            try proc.run()
            proc.waitUntilExit()
            return proc.terminationStatus
        } catch {
            return -1
        }
    }

    private func xmlEscape(_ value: String) -> String {
        value
            .replacingOccurrences(of: "&", with: "&amp;")
            .replacingOccurrences(of: "<", with: "&lt;")
            .replacingOccurrences(of: ">", with: "&gt;")
            .replacingOccurrences(of: "\"", with: "&quot;")
            .replacingOccurrences(of: "'", with: "&apos;")
    }
}
