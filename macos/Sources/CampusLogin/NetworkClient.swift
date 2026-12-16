import Darwin
import Foundation

protocol NetworkInterfaceProvider {
    func ipv4Address(for interfaceName: String) -> String?
}

protocol HTTPClient {
    func get(
        url: String,
        referer: String?,
        interfaceName: String,
        timeoutSeconds: Int
    ) -> Result<HTTPResponse, HTTPRequestError>
}

/// Reads active IPv4 addresses directly from BSD network interfaces without spawning subprocesses.
final class SystemNetworkInterfaceProvider: NetworkInterfaceProvider {
    func ipv4Address(for interfaceName: String) -> String? {
        var ifaddrsPointer: UnsafeMutablePointer<ifaddrs>?
        guard getifaddrs(&ifaddrsPointer) == 0, let firstAddr = ifaddrsPointer else {
            return nil
        }
        defer { freeifaddrs(firstAddr) }

        var cursor: UnsafeMutablePointer<ifaddrs>? = firstAddr
        while let interface = cursor?.pointee {
            defer { cursor = interface.ifa_next }

            let name = String(cString: interface.ifa_name)
            guard name == interfaceName else { continue }

            let flags = Int32(interface.ifa_flags)
            guard (flags & IFF_UP) != 0,
                  let addr = interface.ifa_addr,
                  addr.pointee.sa_family == UInt8(AF_INET) else {
                continue
            }

            var inetAddr = addr.withMemoryRebound(to: sockaddr_in.self, capacity: 1) {
                $0.pointee.sin_addr
            }
            var buffer = [CChar](repeating: 0, count: Int(INET_ADDRSTRLEN))
            guard inet_ntop(AF_INET, &inetAddr, &buffer, socklen_t(INET_ADDRSTRLEN)) != nil else {
                continue
            }
            let rawIP = String(cString: buffer)
            if let normalized = PortalParser.normalizeIPv4(rawIP) {
                return normalized
            }
        }
        return nil
    }
}

/// Executes interface-bound HTTP requests via `/usr/bin/curl` while bypassing all system/environment proxies.
final class CurlHTTPClient: HTTPClient {
    static let defaultMaxResponseBytes = 524_288
    private static let maxCombinedPipeBytes = 1_048_576

    let curlPath: String
    let maxResponseBytes: Int

    init(
        curlPath: String = "/usr/bin/curl",
        maxResponseBytes: Int = CurlHTTPClient.defaultMaxResponseBytes
    ) {
        self.curlPath = curlPath
        self.maxResponseBytes = maxResponseBytes
    }

    static func buildCurlConfig(url: String, referer: String?) throws -> Data {
        guard !url.isEmpty, !containsControlLineBreak(url) else {
            throw HTTPRequestError.invalidURL
        }
        var lines = "url = \"\(escapeCurlQuoted(url))\"\n"
        if let referer {
            guard !containsControlLineBreak(referer) else {
                throw HTTPRequestError.invalidURL
            }
            lines += "referer = \"\(escapeCurlQuoted(referer))\"\n"
        }
        return Data(lines.utf8)
    }

    static func buildCurlArguments(
        interfaceName: String,
        timeoutSeconds: Int,
        maxResponseBytes: Int = CurlHTTPClient.defaultMaxResponseBytes
    ) -> [String] {
        let clampedTimeout = max(1, timeoutSeconds)
        let connectTimeout = min(5, clampedTimeout)
        return [
            "--disable",
            "--silent",
            "--show-error",
            "--compressed",
            "--interface", interfaceName,
            "--noproxy", "*",
            "--proxy", "",
            "--proto", "=http",
            "--connect-timeout", String(connectTimeout),
            "--max-time", String(clampedTimeout),
            "--max-filesize", String(maxResponseBytes),
            "--include",
            "--config", "-"
        ]
    }

    func get(
        url: String,
        referer: String?,
        interfaceName: String,
        timeoutSeconds: Int
    ) -> Result<HTTPResponse, HTTPRequestError> {
        let configData: Data
        do {
            configData = try Self.buildCurlConfig(url: url, referer: referer)
        } catch let error as HTTPRequestError {
            return .failure(error)
        } catch {
            return .failure(.invalidURL)
        }

        let process = Process()
        process.executableURL = URL(fileURLWithPath: curlPath)
        process.arguments = Self.buildCurlArguments(
            interfaceName: interfaceName,
            timeoutSeconds: timeoutSeconds,
            maxResponseBytes: maxResponseBytes
        )
        process.environment = ["LC_ALL": "C", "PATH": "/usr/bin:/bin"]

        let stdinPipe = Pipe()
        let stdoutPipe = Pipe()
        let stderrPipe = Pipe()
        process.standardInput = stdinPipe
        process.standardOutput = stdoutPipe
        process.standardError = stderrPipe

        let stateLock = NSLock()
        var stdoutData = Data()
        var totalBytes = 0
        var sizeExceeded = false
        var stdoutDone = false
        var stderrDone = false
        var exitStatus: Int32 = -1
        var terminated = false

        let group = DispatchGroup()
        group.enter()
        group.enter()
        group.enter()

        let stdoutHandle = stdoutPipe.fileHandleForReading
        let stderrHandle = stderrPipe.fileHandleForReading

        stdoutHandle.readabilityHandler = { handle in
            let chunk = handle.availableData
            stateLock.lock()
            if chunk.isEmpty {
                handle.readabilityHandler = nil
                if !stdoutDone {
                    stdoutDone = true
                    group.leave()
                }
                stateLock.unlock()
                return
            }
            totalBytes += chunk.count
            if totalBytes <= Self.maxCombinedPipeBytes {
                stdoutData.append(chunk)
            } else {
                sizeExceeded = true
                if process.isRunning {
                    process.terminate()
                }
            }
            stateLock.unlock()
        }

        stderrHandle.readabilityHandler = { handle in
            let chunk = handle.availableData
            stateLock.lock()
            if chunk.isEmpty {
                handle.readabilityHandler = nil
                if !stderrDone {
                    stderrDone = true
                    group.leave()
                }
                stateLock.unlock()
                return
            }
            totalBytes += chunk.count
            if totalBytes > Self.maxCombinedPipeBytes {
                sizeExceeded = true
                if process.isRunning {
                    process.terminate()
                }
            }
            stateLock.unlock()
        }

        process.terminationHandler = { proc in
            stateLock.lock()
            exitStatus = proc.terminationStatus
            if !terminated {
                terminated = true
                group.leave()
            }
            stateLock.unlock()
        }

        do {
            _ = fcntl(stdinPipe.fileHandleForWriting.fileDescriptor, F_SETNOSIGPIPE, 1)
            try process.run()
        } catch {
            stdoutHandle.readabilityHandler = nil
            stderrHandle.readabilityHandler = nil
            return .failure(.requestFailed)
        }

        do {
            try stdinPipe.fileHandleForWriting.write(contentsOf: configData)
            try stdinPipe.fileHandleForWriting.close()
        } catch {
            try? stdinPipe.fileHandleForWriting.close()
        }

        let waitLimit = max(2, timeoutSeconds + 2)
        var timedOut = false
        if group.wait(timeout: .now() + .seconds(waitLimit)) == .timedOut {
            timedOut = true
            if process.isRunning {
                process.terminate()
            }
            if group.wait(timeout: .now() + .milliseconds(150)) == .timedOut {
                if process.isRunning {
                    kill(process.processIdentifier, SIGKILL)
                }
                _ = group.wait(timeout: .now() + .seconds(1))
            }
            stdoutHandle.readabilityHandler = nil
            stderrHandle.readabilityHandler = nil
        }

        try? stdoutHandle.close()
        try? stderrHandle.close()

        let snapshot: (Data, Int32, Bool) = stateLock.withLock {
            (stdoutData, exitStatus, sizeExceeded)
        }

        if timedOut || snapshot.2 || snapshot.1 == 28 {
            return .failure(.requestTimeout)
        }
        if snapshot.1 != 0 {
            return .failure(.requestFailed)
        }
        return PortalParser.parseHTTPResponse(snapshot.0)
    }

    private static func containsControlLineBreak(_ value: String) -> Bool {
        value.contains("\r") || value.contains("\n") || value.contains("\0")
    }

    private static func escapeCurlQuoted(_ value: String) -> String {
        value
            .replacingOccurrences(of: "\\", with: "\\\\")
            .replacingOccurrences(of: "\"", with: "\\\"")
    }
}
