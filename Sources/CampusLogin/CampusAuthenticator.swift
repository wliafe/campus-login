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

    init(
        httpClient: HTTPClient = CurlHTTPClient(),
        interfaceProvider: NetworkInterfaceProvider = SystemNetworkInterfaceProvider(),
        credentialStore: CredentialStore = KeychainCredentialStore(),
        endpoints: PortalEndpoints = PortalEndpoints(),
        postAuthVerifyAttempts: Int = 3,
        postAuthVerifyInterval: TimeInterval = 2.0,
        sleep: @escaping (TimeInterval) -> Void = { Thread.sleep(forTimeInterval: $0) },
        now: @escaping () -> Date = { Date() }
    ) {
        self.httpClient = httpClient
        self.interfaceProvider = interfaceProvider
        self.credentialStore = credentialStore
        self.endpoints = endpoints
        self.postAuthVerifyAttempts = max(1, postAuthVerifyAttempts)
        self.postAuthVerifyInterval = max(0, postAuthVerifyInterval)
        self.sleep = sleep
        self.now = now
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

        guard case .success(let scriptResponse) = httpClient.get(
            url: endpoints.versionScriptURL,
            referer: nil,
            interfaceName: interfaceName,
            timeoutSeconds: timeoutSeconds
        ),
              scriptResponse.statusCode == 200,
              let scriptBody = PortalParser.decodeBodyText(scriptResponse.body),
              let jsVersion = PortalParser.extractJSVersion(from: scriptBody) else {
            return CheckOutcome(eventCode: .portalVersionMissing, timestamp: now())
        }

        let loginURL = PortalParser.buildLoginURL(
            endpoints: endpoints,
            context: context,
            username: username,
            password: password,
            jsVersion: jsVersion
        )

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
}
