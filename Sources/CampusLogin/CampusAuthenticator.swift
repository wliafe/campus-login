import Foundation

/// Executes one serialized captive-portal probe and Dr.COM authentication cycle without guessing or retrying failed logins.
final class CampusAuthenticator {
    private let httpClient: HTTPClient
    private let interfaceProvider: NetworkInterfaceProvider
    private let credentialStore: CredentialStore
    private let endpoints: PortalEndpoints
    private let postAuthVerifyAttempts: Int
    private let postAuthVerifyInterval: TimeInterval
    private let sleep: (TimeInterval) -> Void
    private let now: () -> Date
    private let nonce: () -> Int

    init(
        httpClient: HTTPClient = CurlHTTPClient(),
        interfaceProvider: NetworkInterfaceProvider = SystemNetworkInterfaceProvider(),
        credentialStore: CredentialStore = KeychainCredentialStore(),
        endpoints: PortalEndpoints = PortalEndpoints(),
        postAuthVerifyAttempts: Int = 3,
        postAuthVerifyInterval: TimeInterval = 2.0,
        sleep: @escaping (TimeInterval) -> Void = { Thread.sleep(forTimeInterval: $0) },
        now: @escaping () -> Date = { Date() },
        nonce: @escaping () -> Int = { Int.random(in: 500...10_499) }
    ) {
        self.httpClient = httpClient
        self.interfaceProvider = interfaceProvider
        self.credentialStore = credentialStore
        self.endpoints = endpoints
        self.postAuthVerifyAttempts = max(1, postAuthVerifyAttempts)
        self.postAuthVerifyInterval = max(0, postAuthVerifyInterval)
        self.sleep = sleep
        self.now = now
        self.nonce = nonce
    }

    func runOnce(
        config: AppConfig,
        onPhaseChange: ((LoginStatus) -> Void)? = nil
    ) -> CheckOutcome {
        let interfaceName = config.effectiveInterfaceName
        let timeoutSeconds = config.effectiveRequestTimeoutSeconds

        onPhaseChange?(.checking)

        guard let localIP = interfaceProvider.ipv4Address(for: interfaceName) else {
            return CheckOutcome(eventCode: .ethernetUnavailable, timestamp: now())
        }

        var currentURL = endpoints.probeURL
        var visited = Set<String>()
        var discoveredContext: PortalContext?

        for _ in 0..<endpoints.maxRedirectHops {
            guard visited.insert(currentURL).inserted else {
                return CheckOutcome(eventCode: .redirectLoop, timestamp: now())
            }

            let response: HTTPResponse
            switch httpClient.get(
                url: currentURL,
                referer: nil,
                interfaceName: interfaceName,
                timeoutSeconds: timeoutSeconds
            ) {
            case .success(let value):
                response = value
            case .failure(let error):
                return CheckOutcome(eventCode: error.eventCode, timestamp: now())
            }

            if PortalParser.isOnlineResponse(response) {
                return CheckOutcome(eventCode: .online, networkOnline: true, timestamp: now())
            }

            if PortalParser.isPortalPageURL(currentURL, portalHost: endpoints.portalHost)
                && response.statusCode == 200 {
                guard let html = PortalParser.decodeBodyText(response.body),
                      PortalParser.isRecognizedPortalHTML(html) else {
                    return CheckOutcome(eventCode: .portalPageUnrecognized, timestamp: now())
                }
                do {
                    discoveredContext = try PortalParser.extractPortalContext(
                        url: currentURL,
                        html: html,
                        localIP: localIP
                    )
                } catch let error as PortalParseError {
                    return CheckOutcome(eventCode: error.eventCode, timestamp: now())
                } catch {
                    return CheckOutcome(eventCode: .portalContextInvalid, timestamp: now())
                }
                break
            }

            do {
                guard let nextURL = try PortalParser.nextRedirectURL(
                    response: response,
                    currentURL: currentURL,
                    allowedHosts: endpoints.allowedRedirectHosts
                ) else {
                    return CheckOutcome(eventCode: .portalRedirectMissing, timestamp: now())
                }
                currentURL = nextURL
            } catch let error as PortalParseError {
                return CheckOutcome(eventCode: error.eventCode, timestamp: now())
            } catch {
                return CheckOutcome(eventCode: .portalRedirectMissing, timestamp: now())
            }
        }

        guard let context = discoveredContext else {
            return CheckOutcome(eventCode: .redirectLimit, timestamp: now())
        }

        guard let rawUsername = config.username,
              let username = PortalParser.validateUsername(rawUsername) else {
            return CheckOutcome(eventCode: .credentialsMissing, timestamp: now())
        }

        let password: String
        do {
            password = try credentialStore.readPassword(account: username)
        } catch CredentialStoreError.invalidEncoding {
            return CheckOutcome(eventCode: .credentialsInvalid, timestamp: now())
        } catch {
            return CheckOutcome(eventCode: .keychainUnavailable, timestamp: now())
        }

        guard !password.isEmpty else {
            return CheckOutcome(eventCode: .credentialsInvalid, timestamp: now())
        }

        onPhaseChange?(.authenticating)

        let loginURL: String
        switch buildAuthenticatedLoginURL(
            context: context,
            username: username,
            password: password,
            interfaceName: interfaceName,
            timeoutSeconds: timeoutSeconds
        ) {
        case .ready(let builtURL):
            loginURL = builtURL
        case .failed(let eventCode):
            return CheckOutcome(eventCode: eventCode, timestamp: now())
        }

        let authResult = httpClient.get(
            url: loginURL,
            referer: context.url,
            interfaceName: interfaceName,
            timeoutSeconds: timeoutSeconds
        )
        guard case .success(let authResponse) = authResult, authResponse.statusCode == 200 else {
            return CheckOutcome(eventCode: .authRequestFailed, timestamp: now())
        }

        guard let accepted = try? PortalParser.parseAuthSuccess(authResponse.body), accepted else {
            return CheckOutcome(eventCode: .authRejected, timestamp: now())
        }

        for _ in 0..<postAuthVerifyAttempts {
            sleep(postAuthVerifyInterval)
            if case .success(let probeResponse) = httpClient.get(
                url: endpoints.probeURL,
                referer: nil,
                interfaceName: interfaceName,
                timeoutSeconds: timeoutSeconds
            ), PortalParser.isOnlineResponse(probeResponse) {
                return CheckOutcome(
                    eventCode: .authVerified,
                    authVerifiedChange: true,
                    verifiedUsername: username,
                    networkOnline: true,
                    timestamp: now()
                )
            }
        }

        return CheckOutcome(eventCode: .authConnectivityFailed, timestamp: now())
    }

    private enum LoginURLBuildResult {
        case ready(String)
        case failed(EventCode)
    }

    private func buildAuthenticatedLoginURL(
        context: PortalContext,
        username: String,
        password: String,
        interfaceName: String,
        timeoutSeconds: Int
    ) -> LoginURLBuildResult {
        guard case .success(let scriptResponse) = httpClient.get(
            url: endpoints.versionScriptURL,
            referer: nil,
            interfaceName: interfaceName,
            timeoutSeconds: timeoutSeconds
        ),
              scriptResponse.statusCode == 200,
              let scriptBody = PortalParser.decodeBodyText(scriptResponse.body),
              let scriptConfig = PortalParser.parsePortalScriptConfig(from: scriptBody) else {
            return .failed(.portalVersionMissing)
        }

        switch scriptConfig {
        case .legacy3(let jsVersion):
            return .ready(PortalParser.buildLoginURL(
                endpoints: endpoints,
                context: context,
                username: username,
                password: password,
                jsVersion: jsVersion
            ))

        case .v4(let v4Config):
            guard v4Config.enableHttps != 1, !v4Config.apgSwitch else {
                return .failed(.portalPageUnrecognized)
            }

            let jsVersion: String
            if let embeddedVersion = v4Config.jsVersion {
                jsVersion = embeddedVersion
            } else if case .success(let bundleResponse) = httpClient.get(
                url: endpoints.bundleScriptURL,
                referer: nil,
                interfaceName: interfaceName,
                timeoutSeconds: timeoutSeconds
            ),
                      bundleResponse.statusCode == 200,
                      let bundleBody = PortalParser.decodeBodyText(bundleResponse.body),
                      let extractedVersion = PortalParser.extractJSVersion(from: bundleBody) {
                jsVersion = extractedVersion
            } else {
                return .failed(.portalVersionMissing)
            }

            let loadConfigURL = PortalParser.buildLoadConfigURL(
                endpoints: endpoints,
                port: v4Config.epHTTPPort,
                context: context,
                jsVersion: jsVersion,
                nonce: nonce()
            )
            guard case .success(let configResponse) = httpClient.get(
                url: loadConfigURL,
                referer: context.url,
                interfaceName: interfaceName,
                timeoutSeconds: timeoutSeconds
            ),
                  configResponse.statusCode == 200,
                  let pageConfig = try? PortalParser.parseLoadConfigResponse(configResponse.body) else {
                return .failed(.portalConfigFailed)
            }

            guard pageConfig.loginMethod == 1,
                  !pageConfig.enMd5,
                  !pageConfig.captchaEnable,
                  !pageConfig.enableSlideVerify else {
                return .failed(.portalPageUnrecognized)
            }

            return .ready(PortalParser.buildV4LoginURL(
                endpoints: endpoints,
                scriptConfig: v4Config,
                pageConfig: pageConfig,
                context: context,
                username: username,
                password: password,
                jsVersion: jsVersion,
                nonce: nonce()
            ))
        }
    }
}
