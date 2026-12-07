import Darwin
import Foundation

enum EventCode: String, Codable, Equatable, CaseIterable {
    case online = "ONLINE"
    case authVerified = "AUTH_VERIFIED"
    case ethernetUnavailable = "ETHERNET_UNAVAILABLE"
    case requestTimeout = "REQUEST_TIMEOUT"
    case requestFailed = "REQUEST_FAILED"
    case invalidHTTP = "INVALID_HTTP"
    case redirectLoop = "REDIRECT_LOOP"
    case redirectLimit = "REDIRECT_LIMIT"
    case portalRedirectMissing = "PORTAL_REDIRECT_MISSING"
    case portalRedirectRejected = "PORTAL_REDIRECT_REJECTED"
    case portalPageUnrecognized = "PORTAL_PAGE_UNRECOGNIZED"
    case portalIPMismatch = "PORTAL_IP_MISMATCH"
    case portalACMissing = "PORTAL_AC_MISSING"
    case portalMACInvalid = "PORTAL_MAC_INVALID"
    case portalContextInvalid = "PORTAL_CONTEXT_INVALID"
    case portalVersionMissing = "PORTAL_VERSION_MISSING"
    case portalConfigFailed = "PORTAL_CONFIG_FAILED"
    case credentialsMissing = "CREDENTIALS_MISSING"
    case keychainUnavailable = "KEYCHAIN_UNAVAILABLE"
    case credentialsInvalid = "CREDENTIALS_INVALID"
    case authRequestFailed = "AUTH_REQUEST_FAILED"
    case authRejected = "AUTH_REJECTED"
    case authConnectivityFailed = "AUTH_CONNECTIVITY_FAILED"
    case credentialsUpdated = "CREDENTIALS_UPDATED"
    case credentialsCleared = "CREDENTIALS_CLEARED"

    var localizedSummary: String {
        switch self {
        case .online:
            return "当前已联网，无需重复认证"
        case .authVerified:
            return "真实认证成功且联网复检通过"
        case .ethernetUnavailable:
            return "有线网卡暂无可用 IPv4 地址"
        case .requestTimeout:
            return "网络请求超时，本次未提交凭据"
        case .requestFailed:
            return "网络请求失败，本次未提交凭据"
        case .invalidHTTP:
            return "收到无法解析的 HTTP 响应"
        case .redirectLoop:
            return "认证入口出现重复跳转，已中止"
        case .redirectLimit:
            return "认证入口跳转次数过多，已中止"
        case .portalRedirectMissing:
            return "未获取到校园网跳转地址"
        case .portalRedirectRejected:
            return "跳转地址不在允许的认证主机范围内"
        case .portalPageUnrecognized:
            return "认证页面结构无法识别，未提交凭据"
        case .portalIPMismatch:
            return "认证页面 IP 与本机有线地址不一致"
        case .portalACMissing:
            return "认证页面缺少认证设备地址参数"
        case .portalMACInvalid:
            return "认证页面 MAC 参数格式异常"
        case .portalContextInvalid:
            return "认证页面参数缺失或无效"
        case .portalVersionMissing:
            return "未能获取认证页面脚本版本号"
        case .portalConfigFailed:
            return "无法获取认证页面配置，未提交凭据"
        case .credentialsMissing:
            return "尚未配置校园网账号"
        case .keychainUnavailable:
            return "无法从钥匙串读取密码"
        case .credentialsInvalid:
            return "钥匙串中的密码为空或编码异常"
        case .authRequestFailed:
            return "认证提交请求失败或超时，本轮不重试"
        case .authRejected:
            return "认证接口拒绝或返回异常，请检查账号密码"
        case .authConnectivityFailed:
            return "认证接口返回成功，但联网复检未通过"
        case .credentialsUpdated:
            return "已更新校园网账号与密码"
        case .credentialsCleared:
            return "已清除保存的账号与密码"
        }
    }
}

enum TriggerSource: String, Equatable {
    case startup
    case manual
    case networkChange = "network_change"
    case systemWake = "system_wake"
    case periodic
    case credentialsUpdated = "credentials_updated"
}

enum LoginStatus: Equatable {
    case idle
    case checking
    case authenticating
    case online
    case unconfigured(networkOnline: Bool)
    case needsAuth(EventCode)
    case error(EventCode)
}

struct HTTPResponse: Equatable {
    let statusCode: Int
    let headers: [String: String]
    let body: Data
}

enum HTTPRequestError: Error, Equatable {
    case invalidURL
    case requestTimeout
    case requestFailed
    case invalidHTTP

    var eventCode: EventCode {
        switch self {
        case .invalidURL, .requestFailed:
            return .requestFailed
        case .requestTimeout:
            return .requestTimeout
        case .invalidHTTP:
            return .invalidHTTP
        }
    }
}

struct PortalContext: Equatable {
    let ip: String
    let ac: String
    let mac: String
    let name: String
    let url: String
    let ipv6: String
    let vlan: String

    init(
        ip: String,
        ac: String,
        mac: String,
        name: String,
        url: String,
        ipv6: String,
        vlan: String = "0"
    ) {
        self.ip = ip
        self.ac = ac
        self.mac = mac
        self.name = name
        self.url = url
        self.ipv6 = ipv6
        self.vlan = vlan
    }
}

struct PortalV4ScriptConfig: Equatable {
    let epHTTPPort: Int
    let enableHttps: Int
    let pageDataEncrypt: Bool
    let encryptionType: String
    let secretKey: String
    let apgSwitch: Bool
    let isJSMin: Bool
    let jsVersion: String?
}

enum PortalScriptConfig: Equatable {
    case legacy3(jsVersion: String)
    case v4(PortalV4ScriptConfig)
}

struct PortalPageConfig: Equatable {
    let programIndex: String
    let pageIndex: String
    let loginMethod: Int
    let noFilterAccAndPwd: Bool
    let enableR3: Int
    let enMd5: Bool
    let captchaEnable: Bool
    let enableSlideVerify: Bool
    let rcn: String
}

struct PortalEndpoints: Equatable {
    let probeURL: String
    let probeHost: String
    let portalHost: String
    let authPort: Int
    let versionScriptPath: String
    let bundleScriptPath: String
    let maxRedirectHops: Int

    init(
        probeURL: String = "http://captive.apple.com/",
        probeHost: String = "captive.apple.com",
        portalHost: String = "172.16.253.3",
        authPort: Int = 801,
        versionScriptPath: String = "/a41.js",
        bundleScriptPath: String = "/a40.js",
        maxRedirectHops: Int = 6
    ) {
        self.probeURL = probeURL
        self.probeHost = probeHost
        self.portalHost = portalHost
        self.authPort = authPort
        self.versionScriptPath = versionScriptPath
        self.bundleScriptPath = bundleScriptPath
        self.maxRedirectHops = maxRedirectHops
    }

    var allowedRedirectHosts: [String] {
        [portalHost, probeHost]
    }

    var versionScriptURL: String {
        let normalizedPath = versionScriptPath.hasPrefix("/") ? versionScriptPath : "/\(versionScriptPath)"
        return "http://\(portalHost)\(normalizedPath)"
    }

    var bundleScriptURL: String {
        let normalizedPath = bundleScriptPath.hasPrefix("/") ? bundleScriptPath : "/\(bundleScriptPath)"
        return "http://\(portalHost)\(normalizedPath)"
    }
}

struct CheckOutcome: Equatable {
    let eventCode: EventCode
    let authVerifiedChange: Bool?
    let verifiedUsername: String?
    let networkOnline: Bool
    let timestamp: Date

    init(
        eventCode: EventCode,
        authVerifiedChange: Bool? = nil,
        verifiedUsername: String? = nil,
        networkOnline: Bool = false,
        timestamp: Date = Date()
    ) {
        self.eventCode = eventCode
        self.authVerifiedChange = authVerifiedChange
        self.verifiedUsername = verifiedUsername
        self.networkOnline = networkOnline
        self.timestamp = timestamp
    }
}

struct AppSnapshot: Equatable {
    let status: LoginStatus
    let username: String?
    let authVerified: Bool
    let verifiedUsername: String?
    let lastEvent: EventCode?
    let lastEventTime: Date?
    let isRunning: Bool
    let checkIntervalSeconds: Int
    let interfaceName: String
}

enum FileSafety {
    static func isSymbolicLink(atPath path: String) -> Bool {
        var st = stat()
        guard lstat(path, &st) == 0 else { return false }
        return (st.st_mode & S_IFMT) == S_IFLNK
    }

    static func ensurePrivateDirectory(at url: URL) throws {
        let fm = FileManager.default
        if isSymbolicLink(atPath: url.path) {
            throw NSError(
                domain: "CampusLogin.FileSafety",
                code: 1,
                userInfo: [NSLocalizedDescriptionKey: "拒绝使用符号链接目录"]
            )
        }
        try fm.createDirectory(at: url, withIntermediateDirectories: true)
        if isSymbolicLink(atPath: url.path) {
            throw NSError(
                domain: "CampusLogin.FileSafety",
                code: 1,
                userInfo: [NSLocalizedDescriptionKey: "拒绝使用符号链接目录"]
            )
        }
        try fm.setAttributes([.posixPermissions: 0o700], ofItemAtPath: url.path)
    }
}
