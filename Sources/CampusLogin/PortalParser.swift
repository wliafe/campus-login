import CoreFoundation
import Foundation

enum PortalParseError: Error, Equatable {
    case redirectRejected
    case ipMismatch
    case acMissing
    case macInvalid
    case authResponseInvalid

    var eventCode: EventCode {
        switch self {
        case .redirectRejected:
            return .portalRedirectRejected
        case .ipMismatch:
            return .portalIPMismatch
        case .acMissing:
            return .portalACMissing
        case .macInvalid:
            return .portalMACInvalid
        case .authResponseInvalid:
            return .authRejected
        }
    }
}

enum PortalParser {
    private static let unreservedBytes: Set<UInt8> = {
        var bytes = Set<UInt8>()
        for byte in UInt8(ascii: "A")...UInt8(ascii: "Z") { bytes.insert(byte) }
        for byte in UInt8(ascii: "a")...UInt8(ascii: "z") { bytes.insert(byte) }
        for byte in UInt8(ascii: "0")...UInt8(ascii: "9") { bytes.insert(byte) }
        bytes.insert(UInt8(ascii: "_"))
        bytes.insert(UInt8(ascii: "."))
        bytes.insert(UInt8(ascii: "~"))
        bytes.insert(UInt8(ascii: "-"))
        return bytes
    }()

    // MARK: - HTTP & Text Decoding

    static func parseHTTPResponse(_ rawData: Data) -> Result<HTTPResponse, HTTPRequestError> {
        guard let (headData, bodyData) = splitHTTPMessage(rawData),
              let head = String(data: headData, encoding: .isoLatin1) else {
            return .failure(.invalidHTTP)
        }

        guard let statusText = firstCapture(
            pattern: #"^HTTP/\S+\s+([0-9]{3})"#,
            in: head
        ), let statusCode = Int(statusText) else {
            return .failure(.invalidHTTP)
        }

        var headers: [String: String] = [:]
        for rawLine in head.components(separatedBy: "\n") {
            let line = rawLine.hasSuffix("\r") ? String(rawLine.dropLast()) : rawLine
            if let captures = allCaptures(pattern: #"^([^:]+):\s*(.*)$"#, in: line), captures.count == 2 {
                headers[captures[0].lowercased()] = captures[1]
            }
        }

        return .success(HTTPResponse(statusCode: statusCode, headers: headers, body: bodyData))
    }

    static func decodeBodyText(_ data: Data) -> String? {
        if let utf8 = String(data: data, encoding: .utf8) {
            return utf8
        }
        let gbEncoding = CFStringConvertEncodingToNSStringEncoding(
            CFStringEncoding(CFStringEncodings.GB_18030_2000.rawValue)
        )
        return String(data: data, encoding: String.Encoding(rawValue: gbEncoding))
    }

    static func isOnlineResponse(_ response: HTTPResponse) -> Bool {
        guard response.statusCode == 200,
              let body = decodeBodyText(response.body) else {
            return false
        }
        return matches(pattern: #"<title>\s*Success\s*</title>"#, in: body, options: [.caseInsensitive])
            && matches(pattern: #"<body>\s*Success\s*</body>"#, in: body, options: [.caseInsensitive])
    }

    // MARK: - Network & Redirect Parsing

    static func normalizeIPv4(_ value: String?) -> String? {
        guard let value,
              let octets = allCaptures(
                  pattern: #"^([0-9]{1,3})\.([0-9]{1,3})\.([0-9]{1,3})\.([0-9]{1,3})$"#,
                  in: value
              ),
              octets.count == 4 else {
            return nil
        }

        var parsed: [Int] = []
        parsed.reserveCapacity(4)
        for text in octets {
            guard let num = Int(text), num <= 255 else {
                return nil
            }
            parsed.append(num)
        }

        if parsed[0] == 0 || (parsed[0] == 169 && parsed[1] == 254) {
            return nil
        }
        return parsed.map(String.init).joined(separator: ".")
    }

    static func isPortalPageURL(_ url: String, portalHost: String) -> Bool {
        let escapedHost = NSRegularExpression.escapedPattern(for: portalHost)
        return matches(pattern: "^http://\(escapedHost)(?::80)?/", in: url, options: [.caseInsensitive])
    }

    static func isRecognizedPortalHTML(_ html: String) -> Bool {
        matches(pattern: #"Dr\.COMWebLoginID_0|DrcomServer|page\.run\("#, in: html)
    }

    static func nextRedirectURL(
        response: HTTPResponse,
        currentURL: String,
        allowedHosts: [String]
    ) throws -> String? {
        var next = nonEmpty(response.headers["location"])
        if next == nil, let body = decodeBodyText(response.body) {
            let redirectPatterns = [
                #"(?:window\.|top\.)?location(?:\.href)?\s*=\s*['"]([^'"]+)['"]"#,
                #"location\.replace\(\s*['"]([^'"]+)['"]\s*\)"#,
                #"content\s*=\s*['"][^'"]*url\s*=\s*([^'"\s>]+)"#
            ]
            for pattern in redirectPatterns {
                if let found = firstCapture(pattern: pattern, in: body, options: [.caseInsensitive]) {
                    next = found
                    break
                }
            }
        }

        guard var target = next else {
            return nil
        }
        target = target.replacingOccurrences(of: "&amp;", with: "&")
        target = resolveURL(target, relativeTo: currentURL)

        let escapedHosts = allowedHosts.map { NSRegularExpression.escapedPattern(for: $0) }.joined(separator: "|")
        let allowPattern = "^http://(?:\(escapedHosts))(?::80)?(?:/|$)"
        guard matches(pattern: allowPattern, in: target, options: [.caseInsensitive]) else {
            throw PortalParseError.redirectRejected
        }
        return target
    }

    // MARK: - Portal Context & Form Encoding

    static func extractPortalContext(url: String, html: String, localIP: String) throws -> PortalContext {
        let query = parseQueryParameters(from: url)
        let variables = extractJSVariables(from: html)

        let rawIP = firstNonEmpty(in: query, keys: ["ip", "wlanuserip", "userip", "user-ip", "UserIP", "uip", "station_ip"])
            ?? nonEmpty(variables["v46ip"])
            ?? nonEmpty(variables["ss5"])
        guard let ip = normalizeIPv4(rawIP), ip == localIP else {
            throw PortalParseError.ipMismatch
        }

        let rawAC = firstNonEmpty(in: query, keys: ["wlanacip", "acip", "switchip", "nasip", "nas-ip"])
        guard let ac = normalizeIPv4(rawAC) else {
            throw PortalParseError.acMissing
        }

        let rawMAC = firstNonEmpty(in: query, keys: ["mac", "usermac", "wlanusermac", "umac", "client_mac", "station_mac"])
            ?? nonEmpty(variables["ss4"])
            ?? "000000000000"
        let cleanedMAC = rawMAC
            .replacingOccurrences(of: "-", with: "")
            .replacingOccurrences(of: ":", with: "")
        guard matches(pattern: #"^[0-9a-fA-F]{12}$"#, in: cleanedMAC) else {
            throw PortalParseError.macInvalid
        }

        let name = firstNonEmpty(in: query, keys: ["wlanacname", "sysname", "nasname", "nas-name"]) ?? ""
        let ipv6 = variables["myv6ip"] ?? ""

        return PortalContext(
            ip: ip,
            ac: ac,
            mac: cleanedMAC.lowercased(),
            name: name,
            url: url,
            ipv6: ipv6
        )
    }

    static func extractJSVersion(from script: String) -> String? {
        firstCapture(pattern: #"\bjsVersion\s*=\s*['"]([0-9.]+)['"]"#, in: script)
    }

    static func encodeFormField(_ value: String) -> String {
        var result = ""
        result.reserveCapacity(value.utf8.count)
        for byte in value.utf8 {
            if unreservedBytes.contains(byte) {
                result.append(Character(UnicodeScalar(byte)))
            } else {
                result.append(String(format: "%%%02X", byte))
            }
        }
        return result
    }

    static func buildLoginURL(
        endpoints: PortalEndpoints,
        context: PortalContext,
        username: String,
        password: String,
        jsVersion: String
    ) -> String {
        let fields: [String: String] = [
            "callback": "campus_login",
            "login_method": "1",
            "user_account": username,
            "user_password": password,
            "wlan_user_ip": context.ip,
            "wlan_user_ipv6": context.ipv6,
            "wlan_user_mac": context.mac,
            "wlan_ac_ip": context.ac,
            "wlan_ac_name": context.name,
            "jsVersion": jsVersion
        ]
        let query = fields.keys.sorted().map { key in
            "\(key)=\(encodeFormField(fields[key] ?? ""))"
        }.joined(separator: "&")

        return "http://\(endpoints.portalHost):\(endpoints.authPort)/eportal/?c=Portal&a=login&\(query)"
    }

    static func parseAuthSuccess(_ data: Data) throws -> Bool {
        guard let decoded = decodeBodyText(data) else {
            throw PortalParseError.authResponseInvalid
        }
        var text = decoded.trimmingCharacters(in: .whitespacesAndNewlines)
        if let inner = firstCapture(
            pattern: #"^campus_login\s*\((.*)\)\s*;?\s*$"#,
            in: text,
            options: [.dotMatchesLineSeparators]
        ) {
            text = inner
        }

        guard let jsonData = text.data(using: .utf8),
              let object = try? JSONSerialization.jsonObject(with: jsonData, options: []),
              let dict = object as? [String: Any] else {
            throw PortalParseError.authResponseInvalid
        }

        guard let result = dict["result"] else {
            return false
        }
        if let str = result as? String {
            return str == "1" || str == "ok"
        }
        if let num = result as? NSNumber, CFGetTypeID(num) != CFBooleanGetTypeID() {
            return num.intValue == 1
        }
        return false
    }

    static func validateUsername(_ raw: String) -> String? {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, trimmed.count <= 30 else {
            return nil
        }
        let hasWhitespace = trimmed.unicodeScalars.contains { CharacterSet.whitespacesAndNewlines.contains($0) }
        return hasWhitespace ? nil : trimmed
    }

    // MARK: - Private Helpers

    private static func splitHTTPMessage(_ data: Data) -> (Data, Data)? {
        let start = data.startIndex
        let end = data.endIndex
        var index = start
        while index < end {
            if data[index] == 0x0A {
                let next1 = data.index(after: index)
                if next1 < end && data[next1] == 0x0A {
                    let headEnd = (index > start && data[data.index(before: index)] == 0x0D)
                        ? data.index(before: index)
                        : index
                    let bodyStart = data.index(after: next1)
                    return (Data(data[start..<headEnd]), Data(data[bodyStart..<end]))
                }
                if next1 < end && data[next1] == 0x0D {
                    let next2 = data.index(after: next1)
                    if next2 < end && data[next2] == 0x0A {
                        let headEnd = (index > start && data[data.index(before: index)] == 0x0D)
                            ? data.index(before: index)
                            : index
                        let bodyStart = data.index(after: next2)
                        return (Data(data[start..<headEnd]), Data(data[bodyStart..<end]))
                    }
                }
            }
            index = data.index(after: index)
        }
        return nil
    }

    private static func resolveURL(_ next: String, relativeTo currentURL: String) -> String {
        let origin = firstCapture(pattern: #"^(http://[^/]+)"#, in: currentURL, options: [.caseInsensitive]) ?? ""
        if next.hasPrefix("//") {
            return "http:\(next)"
        }
        if next.hasPrefix("/") {
            return "\(origin)\(next)"
        }
        if !matches(pattern: #"^[a-zA-Z]+:"#, in: next) {
            var base = currentURL
            if let cutIndex = base.firstIndex(where: { $0 == "?" || $0 == "#" }) {
                base = String(base[..<cutIndex])
            }
            if let lastSlash = base.lastIndex(of: "/") {
                base = String(base[...lastSlash])
            }
            return "\(base)\(next)"
        }
        return next
    }

    private static func parseQueryParameters(from url: String) -> [String: String] {
        guard let rawQuery = firstCapture(pattern: #"\?([^#]*)"#, in: url) else {
            return [:]
        }
        var result: [String: String] = [:]
        for pair in rawQuery.split(separator: "&", omittingEmptySubsequences: false) {
            let parts = pair.split(separator: "=", maxSplits: 1, omittingEmptySubsequences: false)
            guard let rawKey = parts.first, !rawKey.isEmpty else { continue }
            let key = String(rawKey)
            guard result[key] == nil else { continue }
            let rawValue = parts.count > 1 ? String(parts[1]) : ""
            result[key] = decodeQueryComponent(rawValue)
        }
        return result
    }

    private static func decodeQueryComponent(_ value: String) -> String {
        var bytes: [UInt8] = []
        bytes.reserveCapacity(value.utf8.count)
        let scalars = Array(value.utf8)
        var i = 0
        while i < scalars.count {
            let b = scalars[i]
            if b == UInt8(ascii: "+") {
                bytes.append(0x20)
                i += 1
            } else if b == UInt8(ascii: "%"),
                      i + 2 < scalars.count,
                      let hi = hexNibble(scalars[i + 1]),
                      let lo = hexNibble(scalars[i + 2]) {
                bytes.append((hi << 4) | lo)
                i += 3
            } else {
                bytes.append(b)
                i += 1
            }
        }
        return decodeBodyText(Data(bytes)) ?? String(decoding: bytes, as: UTF8.self)
    }

    private static func hexNibble(_ ascii: UInt8) -> UInt8? {
        switch ascii {
        case UInt8(ascii: "0")...UInt8(ascii: "9"):
            return ascii - UInt8(ascii: "0")
        case UInt8(ascii: "a")...UInt8(ascii: "f"):
            return ascii - UInt8(ascii: "a") + 10
        case UInt8(ascii: "A")...UInt8(ascii: "F"):
            return ascii - UInt8(ascii: "A") + 10
        default:
            return nil
        }
    }

    private static func extractJSVariables(from html: String) -> [String: String] {
        guard let regex = try? NSRegularExpression(
            pattern: #"\b(v46ip|ss5|ss4|myv6ip)\s*=\s*(['"])(.*?)\2"#,
            options: [.dotMatchesLineSeparators]
        ) else {
            return [:]
        }
        let nsHTML = html as NSString
        let matches = regex.matches(in: html, range: NSRange(location: 0, length: nsHTML.length))
        var variables: [String: String] = [:]
        for match in matches where match.numberOfRanges >= 4 {
            let name = nsHTML.substring(with: match.range(at: 1))
            let val = nsHTML.substring(with: match.range(at: 3))
                .trimmingCharacters(in: .whitespacesAndNewlines)
            variables[name] = val
        }
        return variables
    }

    private static func firstNonEmpty(in dict: [String: String], keys: [String]) -> String? {
        for key in keys {
            if let value = nonEmpty(dict[key]) {
                return value
            }
        }
        return nil
    }

    private static func nonEmpty(_ value: String?) -> String? {
        guard let value, !value.isEmpty else { return nil }
        return value
    }

    private static func matches(
        pattern: String,
        in text: String,
        options: NSRegularExpression.Options = []
    ) -> Bool {
        guard let regex = try? NSRegularExpression(pattern: pattern, options: options) else {
            return false
        }
        let range = NSRange(location: 0, length: (text as NSString).length)
        return regex.firstMatch(in: text, range: range) != nil
    }

    private static func firstCapture(
        pattern: String,
        in text: String,
        options: NSRegularExpression.Options = []
    ) -> String? {
        guard let regex = try? NSRegularExpression(pattern: pattern, options: options) else {
            return nil
        }
        let nsText = text as NSString
        guard let match = regex.firstMatch(in: text, range: NSRange(location: 0, length: nsText.length)),
              match.numberOfRanges >= 2 else {
            return nil
        }
        let groupRange = match.range(at: 1)
        guard groupRange.location != NSNotFound else { return nil }
        return nsText.substring(with: groupRange)
    }

    private static func allCaptures(
        pattern: String,
        in text: String,
        options: NSRegularExpression.Options = []
    ) -> [String]? {
        guard let regex = try? NSRegularExpression(pattern: pattern, options: options) else {
            return nil
        }
        let nsText = text as NSString
        guard let match = regex.firstMatch(in: text, range: NSRange(location: 0, length: nsText.length)) else {
            return nil
        }
        var captures: [String] = []
        captures.reserveCapacity(max(0, match.numberOfRanges - 1))
        for index in 1..<match.numberOfRanges {
            let groupRange = match.range(at: index)
            guard groupRange.location != NSNotFound else { return nil }
            captures.append(nsText.substring(with: groupRange))
        }
        return captures
    }
}
