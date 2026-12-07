import Foundation

func assertEqual<T: Equatable>(_ actual: T, _ expected: T, _ message: String) {
    if actual != expected {
        fputs("FAIL: \(message) — expected \(expected), got \(actual)\n", stderr)
        exit(1)
    }
}

func assertTrue(_ condition: Bool, _ message: String) {
    if !condition {
        fputs("FAIL: \(message)\n", stderr)
        exit(1)
    }
}

func assertNil<T>(_ actual: T?, _ message: String) {
    if actual != nil {
        fputs("FAIL: \(message) — expected nil, got \(String(describing: actual))\n", stderr)
        exit(1)
    }
}

// MARK: - Test Doubles

final class MockInterfaceProvider: NetworkInterfaceProvider {
    var addresses: [String: String] = [:]

    func ipv4Address(for interfaceName: String) -> String? {
        addresses[interfaceName]
    }
}

final class MockHTTPClient: HTTPClient {
    struct RecordedRequest: Equatable {
        let url: String
        let referer: String?
        let interfaceName: String
        let timeoutSeconds: Int
    }

    private let lock = NSLock()
    var requests: [RecordedRequest] = []
    private let handler: (RecordedRequest) -> Result<HTTPResponse, HTTPRequestError>

    init(handler: @escaping (RecordedRequest) -> Result<HTTPResponse, HTTPRequestError>) {
        self.handler = handler
    }

    func get(
        url: String,
        referer: String?,
        interfaceName: String,
        timeoutSeconds: Int
    ) -> Result<HTTPResponse, HTTPRequestError> {
        let request = RecordedRequest(
            url: url,
            referer: referer,
            interfaceName: interfaceName,
            timeoutSeconds: timeoutSeconds
        )
        lock.withLock {
            requests.append(request)
        }
        return handler(request)
    }
}

final class InMemoryCredentialStore: CredentialStore {
    private let lock = NSLock()
    var passwords: [String: String] = [:]
    var readError: CredentialStoreError?
    var saveError: CredentialStoreError?
    var deleteError: CredentialStoreError?

    func readPassword(account: String) throws -> String {
        try lock.withLock {
            if let readError {
                throw readError
            }
            guard let password = passwords[account] else {
                throw CredentialStoreError.itemNotFound
            }
            return password
        }
    }

    func savePassword(_ password: String, account: String) throws {
        try lock.withLock {
            if let saveError {
                throw saveError
            }
            passwords[account] = password
        }
    }

    func deletePassword(account: String) throws {
        try lock.withLock {
            if let deleteError {
                throw deleteError
            }
            passwords.removeValue(forKey: account)
        }
    }

    func deleteAllCredentials() throws {
        try lock.withLock {
            if let deleteError {
                throw deleteError
            }
            passwords.removeAll()
        }
    }
}

func makeHTTPResponse(
    statusCode: Int,
    headers: [String: String] = [:],
    bodyString: String,
    encoding: String.Encoding = .utf8
) -> HTTPResponse {
    HTTPResponse(
        statusCode: statusCode,
        headers: headers,
        body: bodyString.data(using: encoding) ?? Data()
    )
}

func gb18030Encoding() -> String.Encoding {
    let raw = CFStringConvertEncodingToNSStringEncoding(
        CFStringEncoding(CFStringEncodings.GB_18030_2000.rawValue)
    )
    return String.Encoding(rawValue: raw)
}

// MARK: - Unit Tests

func testHTTPResponseAndOnlineDetection() {
    let validRaw = "HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nCache-Control: no-cache\r\n\r\n<HTML><HEAD><TITLE>Success</TITLE></HEAD><BODY>Success</BODY></HTML>"
    guard case .success(let parsed) = PortalParser.parseHTTPResponse(Data(validRaw.utf8)) else {
        assertTrue(false, "valid HTTP response should parse")
        return
    }
    assertEqual(parsed.statusCode, 200, "parses HTTP 200 status")
    assertEqual(parsed.headers["content-type"], "text/html", "lowercases HTTP header names")
    assertTrue(PortalParser.isOnlineResponse(parsed), "recognizes Apple Success response")

    let generic200 = makeHTTPResponse(statusCode: 200, bodyString: "<html><body>Portal Login</body></html>")
    assertTrue(!PortalParser.isOnlineResponse(generic200), "generic HTTP 200 must not be treated as online")

    let partialSuccess = makeHTTPResponse(statusCode: 200, bodyString: "<title>Success</title><body>Nope</body>")
    assertTrue(!PortalParser.isOnlineResponse(partialSuccess), "incomplete Success markers must fail online check")

    let redirect200 = makeHTTPResponse(statusCode: 302, bodyString: "<title>Success</title><body>Success</body>")
    assertTrue(!PortalParser.isOnlineResponse(redirect200), "non-200 status must not be treated as online")

    let lfOnlyRaw = "HTTP/1.0 302 Found\nLocation: http://172.16.253.3/login\n\nredirecting"
    guard case .success(let lfParsed) = PortalParser.parseHTTPResponse(Data(lfOnlyRaw.utf8)) else {
        assertTrue(false, "LF-delimited HTTP response should parse")
        return
    }
    assertEqual(lfParsed.statusCode, 302, "parses HTTP 302")
    assertEqual(lfParsed.headers["location"], "http://172.16.253.3/login", "parses Location header")

    if case .failure(let err) = PortalParser.parseHTTPResponse(Data("NOT_HTTP".utf8)) {
        assertEqual(err, .invalidHTTP, "rejects malformed HTTP")
    } else {
        assertTrue(false, "malformed HTTP must fail")
    }
}

func testRedirectExtractionAndAllowlist() {
    let endpoints = PortalEndpoints()

    let headerRedirect = makeHTTPResponse(
        statusCode: 302,
        headers: ["location": "http://172.16.253.3/drcom/login?wlanuserip=10.1.1.2&amp;wlanacip=10.0.0.1"],
        bodyString: ""
    )
    let resolvedHeader = try? PortalParser.nextRedirectURL(
        response: headerRedirect,
        currentURL: endpoints.probeURL,
        allowedHosts: endpoints.allowedRedirectHosts
    )
    assertEqual(
        resolvedHeader,
        "http://172.16.253.3/drcom/login?wlanuserip=10.1.1.2&wlanacip=10.0.0.1",
        "decodes &amp; in Location redirect"
    )

    let jsRedirect = makeHTTPResponse(
        statusCode: 200,
        bodyString: "<script>top.location.href='/eportal/?wlanuserip=10.1.1.2';</script>"
    )
    let resolvedJS = try? PortalParser.nextRedirectURL(
        response: jsRedirect,
        currentURL: "http://172.16.253.3/index.html",
        allowedHosts: endpoints.allowedRedirectHosts
    )
    assertEqual(
        resolvedJS,
        "http://172.16.253.3/eportal/?wlanuserip=10.1.1.2",
        "resolves root-relative JS redirect against origin"
    )

    let replaceRedirect = makeHTTPResponse(
        statusCode: 200,
        bodyString: "<script>location.replace('step2.html?a=1');</script>"
    )
    let resolvedReplace = try? PortalParser.nextRedirectURL(
        response: replaceRedirect,
        currentURL: "http://172.16.253.3/portal/step1.html?x=9",
        allowedHosts: endpoints.allowedRedirectHosts
    )
    assertEqual(
        resolvedReplace,
        "http://172.16.253.3/portal/step2.html?a=1",
        "resolves relative path redirect against current directory"
    )

    let metaRedirect = makeHTTPResponse(
        statusCode: 200,
        bodyString: "<meta http-equiv=\"refresh\" content=\"0;url=//captive.apple.com/hotspot\">"
    )
    let resolvedMeta = try? PortalParser.nextRedirectURL(
        response: metaRedirect,
        currentURL: endpoints.probeURL,
        allowedHosts: endpoints.allowedRedirectHosts
    )
    assertEqual(
        resolvedMeta,
        "http://captive.apple.com/hotspot",
        "resolves protocol-relative meta refresh URL"
    )

    for badLocation in [
        "http://evil.example.com/login",
        "https://172.16.253.3/login",
        "http://172.16.253.3:8080/login",
        "http://172.16.253.3.evil.com/login"
    ] {
        let badResp = makeHTTPResponse(statusCode: 302, headers: ["location": badLocation], bodyString: "")
        do {
            _ = try PortalParser.nextRedirectURL(
                response: badResp,
                currentURL: endpoints.probeURL,
                allowedHosts: endpoints.allowedRedirectHosts
            )
            assertTrue(false, "disallowed redirect \(badLocation) must be rejected")
        } catch let err as PortalParseError {
            assertEqual(err, .redirectRejected, "rejects \(badLocation)")
        } catch {
            assertTrue(false, "unexpected error type")
        }
    }
}

func testPortalContextParsingAndIPValidation() {
    assertEqual(PortalParser.normalizeIPv4("010.020.001.005"), "10.20.1.5", "normalizes leading zeroes in IPv4")
    assertNil(PortalParser.normalizeIPv4("0.0.0.0"), "rejects zero-network IPv4")
    assertNil(PortalParser.normalizeIPv4("169.254.12.34"), "rejects link-local IPv4")
    assertNil(PortalParser.normalizeIPv4("256.1.1.1"), "rejects out-of-range octet")
    assertNil(PortalParser.normalizeIPv4("not-an-ip"), "rejects non-IPv4")

    let url = "http://172.16.253.3/drcom?wlanuserip=172.19.1.78&wlanacip=10.255.0.1&wlanacname=%E6%A0%A1%E5%9B%ADAC&usermac=AA:BB:CC:DD:EE:FF"
    let html = "<script>v46ip='172.19.1.78'; myv6ip='fe80::1'; DrcomServer='1';</script>"
    let ctx = try? PortalParser.extractPortalContext(url: url, html: html, localIP: "172.19.1.78")
    assertEqual(ctx?.ip, "172.19.1.78", "extracts matching user IP")
    assertEqual(ctx?.ac, "10.255.0.1", "extracts AC IP")
    assertEqual(ctx?.mac, "aabbccddeeff", "normalizes and lowercases MAC")
    assertEqual(ctx?.name, "校园AC", "decodes UTF-8 AC name")
    assertEqual(ctx?.ipv6, "fe80::1", "extracts JS IPv6 variable")

    // Falls back to JS v46ip and default MAC when omitted from query
    let jsOnlyURL = "http://172.16.253.3/drcom?nasip=10.255.0.2"
    let jsOnlyHTML = "<script>v46ip=\"172.19.1.78\"; ss4=\"\";</script>"
    let jsCtx = try? PortalParser.extractPortalContext(url: jsOnlyURL, html: jsOnlyHTML, localIP: "172.19.1.78")
    assertEqual(jsCtx?.ip, "172.19.1.78", "falls back to JS v46ip")
    assertEqual(jsCtx?.mac, "000000000000", "uses zeroed MAC fallback when absent")

    do {
        _ = try PortalParser.extractPortalContext(url: url, html: html, localIP: "172.19.1.99")
        assertTrue(false, "IP mismatch must throw")
    } catch let err as PortalParseError {
        assertEqual(err, .ipMismatch, "throws ipMismatch when portal IP != en0 IP")
    } catch {
        assertTrue(false, "unexpected error")
    }

    do {
        _ = try PortalParser.extractPortalContext(
            url: "http://172.16.253.3/drcom?wlanuserip=172.19.1.78",
            html: html,
            localIP: "172.19.1.78"
        )
        assertTrue(false, "missing AC IP must throw")
    } catch let err as PortalParseError {
        assertEqual(err, .acMissing, "throws acMissing when AC IP is absent")
    } catch {
        assertTrue(false, "unexpected error")
    }
}

func testAuthRequestBuildingAndResponseParsing() {
    assertEqual(
        PortalParser.encodeFormField("a+b c~1_-.中文"),
        "a%2Bb%20c~1_-.%E4%B8%AD%E6%96%87",
        "UTF-8 form encoding matches RFC 3986 unreserved rules"
    )

    let ctx = PortalContext(
        ip: "172.19.1.78",
        ac: "10.255.0.1",
        mac: "aabbccddeeff",
        name: "AC-1",
        url: "http://172.16.253.3/login",
        ipv6: ""
    )
    let loginURL = PortalParser.buildLoginURL(
        endpoints: PortalEndpoints(),
        context: ctx,
        username: "20240001",
        password: "p@ss=w0rd&1",
        jsVersion: "4.1.3"
    )
    assertTrue(loginURL.hasPrefix("http://172.16.253.3:801/eportal/?c=Portal&a=login&"), "targets fixed Dr.COM endpoint")
    assertTrue(loginURL.contains("user_account=20240001&"), "preserves exact username without appending @xyw")
    assertTrue(loginURL.contains("user_password=p%40ss%3Dw0rd%261&"), "percent-encodes password safely")
    assertTrue(loginURL.contains("jsVersion=4.1.3&"), "includes jsVersion")

    assertEqual(try? PortalParser.parseAuthSuccess(Data("{\"result\":\"1\"}".utf8)), true, "parses JSON result=1")
    assertEqual(try? PortalParser.parseAuthSuccess(Data("campus_login({\"result\":\"ok\",\"msg\":\"认证成功\"});".utf8)), true, "parses JSONP result=ok")
    assertEqual(try? PortalParser.parseAuthSuccess(Data("{\"result\":\"0\"}".utf8)), false, "parses rejected JSON result=0")

    let gbPayload = "campus_login({\"result\":\"1\",\"msg\":\"成功\"});".data(using: gb18030Encoding())!
    assertEqual(try? PortalParser.parseAuthSuccess(gbPayload), true, "decodes GB18030 JSONP response")

    do {
        _ = try PortalParser.parseAuthSuccess(Data("alert('xss');".utf8))
        assertTrue(false, "arbitrary JS must not parse as valid auth JSON")
    } catch let err as PortalParseError {
        assertEqual(err, .authResponseInvalid, "rejects arbitrary JS payload")
    } catch {
        assertTrue(false, "unexpected error")
    }

    let curlConfig = try? CurlHTTPClient.buildCurlConfig(
        url: "http://172.16.253.3:801/eportal/?a=\"1\"\\2",
        referer: "http://172.16.253.3/login"
    )
    let configText = curlConfig.flatMap { String(data: $0, encoding: .utf8) } ?? ""
    assertTrue(configText.contains("url = \"http://172.16.253.3:801/eportal/?a=\\\"1\\\"\\\\2\"\n"), "escapes quotes and backslashes in curl stdin config")
    assertTrue(configText.contains("referer = \"http://172.16.253.3/login\"\n"), "includes referer in curl stdin config")

    do {
        _ = try CurlHTTPClient.buildCurlConfig(url: "http://172.16.253.3/\nproxy = evil", referer: nil)
        assertTrue(false, "newline injection in URL must throw")
    } catch let err as HTTPRequestError {
        assertEqual(err, .invalidURL, "rejects newline injection in curl URL")
    } catch {
        assertTrue(false, "unexpected error")
    }

    let customInterface = "en5"
    let customTimeout = 7
    let args = CurlHTTPClient.buildCurlArguments(interfaceName: customInterface, timeoutSeconds: customTimeout)
    assertTrue(args.contains("--interface") && args.contains(customInterface), "binds specified interface")
    assertTrue(args.contains("--noproxy") && args.contains("*"), "bypasses system proxy")
    assertTrue(args.contains("--proto") && args.contains("=http"), "restricts protocol to HTTP")
    assertTrue(args.contains("--max-time") && args.contains(String(customTimeout)), "applies configured timeout")
}

func testAuthenticatorWorkflowAndBoundaries() {
    let customConfig = AppConfig(
        username: "student01",
        interfaceName: "en9",
        checkIntervalSeconds: 180,
        debounceSeconds: 0.2,
        requestTimeoutSeconds: 6
    )

    // 1. Missing interface IP skips cleanly
    do {
        let iface = MockInterfaceProvider()
        let http = MockHTTPClient { _ in .failure(.requestFailed) }
        let creds = InMemoryCredentialStore()
        let auth = CampusAuthenticator(
            httpClient: http,
            interfaceProvider: iface,
            credentialStore: creds,
            postAuthVerifyAttempts: 2,
            postAuthVerifyInterval: 0,
            sleep: { _ in }
        )
        let outcome = auth.runOnce(config: customConfig)
        assertEqual(outcome.eventCode, .ethernetUnavailable, "missing interface IP reports ETHERNET_UNAVAILABLE")
        assertEqual(http.requests.count, 0, "does not send HTTP requests without interface IP")
    }

    // 2. Already online short-circuits
    do {
        let iface = MockInterfaceProvider()
        iface.addresses["en9"] = "172.19.1.78"
        let http = MockHTTPClient { _ in
            .success(makeHTTPResponse(statusCode: 200, bodyString: "<title>Success</title><body>Success</body>"))
        }
        let auth = CampusAuthenticator(
            httpClient: http,
            interfaceProvider: iface,
            credentialStore: InMemoryCredentialStore(),
            sleep: { _ in }
        )
        let outcome = auth.runOnce(config: customConfig)
        assertEqual(outcome.eventCode, .online, "reports ONLINE when Apple probe succeeds")
        assertNil(outcome.authVerifiedChange, "passive online probe does not alter auth_verified")
        assertEqual(http.requests.first?.interfaceName, "en9", "passes configured interface to HTTP client")
        assertEqual(http.requests.first?.timeoutSeconds, 6, "passes configured timeout to HTTP client")
    }

    // 3. Full redirect -> portal -> a41.js -> login -> post-auth verify succeeds
    do {
        let iface = MockInterfaceProvider()
        iface.addresses["en9"] = "172.19.1.78"
        let creds = InMemoryCredentialStore()
        creds.passwords["student01"] = "secret#123"
        var probeCount = 0

        let http = MockHTTPClient { req in
            if req.url == "http://captive.apple.com/" {
                probeCount += 1
                if probeCount == 1 {
                    return .success(makeHTTPResponse(
                        statusCode: 200,
                        bodyString: "<script>window.location='http://172.16.253.3/portal?wlanuserip=172.19.1.78&wlanacip=10.0.0.1';</script>"
                    ))
                }
                return .success(makeHTTPResponse(statusCode: 200, bodyString: "<title>Success</title><body>Success</body>"))
            }
            if req.url.hasPrefix("http://172.16.253.3/portal") {
                return .success(makeHTTPResponse(
                    statusCode: 200,
                    bodyString: "<!-- Dr.COMWebLoginID_0 --><script>v46ip='172.19.1.78';</script>"
                ))
            }
            if req.url == "http://172.16.253.3/a41.js" {
                return .success(makeHTTPResponse(statusCode: 200, bodyString: "var jsVersion='4.1';"))
            }
            if req.url.hasPrefix("http://172.16.253.3:801/eportal/?c=Portal&a=login&") {
                return .success(makeHTTPResponse(statusCode: 200, bodyString: "campus_login({\"result\":\"1\"});"))
            }
            return .failure(.requestFailed)
        }

        let auth = CampusAuthenticator(
            httpClient: http,
            interfaceProvider: iface,
            credentialStore: creds,
            postAuthVerifyAttempts: 3,
            postAuthVerifyInterval: 0,
            sleep: { _ in }
        )
        var phases: [LoginStatus] = []
        let outcome = auth.runOnce(config: customConfig) { phases.append($0) }
        assertEqual(outcome.eventCode, .authVerified, "full authentication verifies online connectivity")
        assertEqual(outcome.authVerifiedChange, true, "marks auth_verified true")
        assertEqual(outcome.verifiedUsername, "student01", "records verified username")
        assertEqual(phases, [.checking, .authenticating], "reports checking and authenticating phases")
        let loginReq = http.requests.first { $0.url.contains("/eportal/") }
        assertEqual(loginReq?.referer, "http://172.16.253.3/portal?wlanuserip=172.19.1.78&wlanacip=10.0.0.1", "passes portal URL as Referer")
    }

    // 4. IP mismatch never submits credentials
    do {
        let iface = MockInterfaceProvider()
        iface.addresses["en9"] = "172.19.1.78"
        let creds = InMemoryCredentialStore()
        creds.passwords["student01"] = "secret#123"
        let http = MockHTTPClient { req in
            if req.url == "http://captive.apple.com/" {
                return .success(makeHTTPResponse(
                    statusCode: 302,
                    headers: ["location": "http://172.16.253.3/portal?wlanuserip=172.19.1.55&wlanacip=10.0.0.1"],
                    bodyString: ""
                ))
            }
            return .success(makeHTTPResponse(statusCode: 200, bodyString: "Dr.COMWebLoginID_0"))
        }
        let auth = CampusAuthenticator(httpClient: http, interfaceProvider: iface, credentialStore: creds, sleep: { _ in })
        let outcome = auth.runOnce(config: customConfig)
        assertEqual(outcome.eventCode, .portalIPMismatch, "IP mismatch fails safely")
        assertTrue(!http.requests.contains { $0.url.contains("/eportal/") }, "must never submit login on IP mismatch")
    }

    // 5. Auth failure does not retry in the same round; auth success with failed connectivity does not mark verified
    do {
        let iface = MockInterfaceProvider()
        iface.addresses["en9"] = "172.19.1.78"
        let creds = InMemoryCredentialStore()
        creds.passwords["student01"] = "secret#123"
        let http = MockHTTPClient { req in
            if req.url == "http://captive.apple.com/" {
                return .success(makeHTTPResponse(
                    statusCode: 302,
                    headers: ["location": "http://172.16.253.3/portal?wlanuserip=172.19.1.78&wlanacip=10.0.0.1"],
                    bodyString: ""
                ))
            }
            if req.url.hasPrefix("http://172.16.253.3/portal") {
                return .success(makeHTTPResponse(statusCode: 200, bodyString: "page.run()"))
            }
            if req.url == "http://172.16.253.3/a41.js" {
                return .success(makeHTTPResponse(statusCode: 200, bodyString: "jsVersion='4.1'"))
            }
            if req.url.hasPrefix("http://172.16.253.3:801/eportal/") {
                return .success(makeHTTPResponse(statusCode: 200, bodyString: "{\"result\":\"0\"}"))
            }
            return .failure(.requestFailed)
        }
        let auth = CampusAuthenticator(httpClient: http, interfaceProvider: iface, credentialStore: creds, sleep: { _ in })
        let outcome = auth.runOnce(config: customConfig)
        assertEqual(outcome.eventCode, .authRejected, "rejected login reports AUTH_REJECTED")
        assertEqual(http.requests.filter { $0.url.contains("/eportal/") }.count, 1, "does not retry rejected login in same round")
    }

    do {
        let iface = MockInterfaceProvider()
        iface.addresses["en9"] = "172.19.1.78"
        let creds = InMemoryCredentialStore()
        creds.passwords["student01"] = "secret#123"
        let http = MockHTTPClient { req in
            if req.url == "http://captive.apple.com/" {
                return .success(makeHTTPResponse(
                    statusCode: 302,
                    headers: ["location": "http://172.16.253.3/portal?wlanuserip=172.19.1.78&wlanacip=10.0.0.1"],
                    bodyString: ""
                ))
            }
            if req.url.hasPrefix("http://172.16.253.3/portal") {
                return .success(makeHTTPResponse(statusCode: 200, bodyString: "DrcomServer"))
            }
            if req.url == "http://172.16.253.3/a41.js" {
                return .success(makeHTTPResponse(statusCode: 200, bodyString: "jsVersion='4.1'"))
            }
            if req.url.hasPrefix("http://172.16.253.3:801/eportal/") {
                return .success(makeHTTPResponse(statusCode: 200, bodyString: "{\"result\":\"1\"}"))
            }
            return .failure(.requestFailed)
        }
        let auth = CampusAuthenticator(
            httpClient: http,
            interfaceProvider: iface,
            credentialStore: creds,
            postAuthVerifyAttempts: 2,
            postAuthVerifyInterval: 0,
            sleep: { _ in }
        )
        let outcome = auth.runOnce(config: customConfig)
        assertEqual(outcome.eventCode, .authConnectivityFailed, "reports AUTH_CONNECTIVITY_FAILED when post-login probe fails")
        assertNil(outcome.authVerifiedChange, "does not mark auth_verified when connectivity check fails")
    }

    // 6. Redirect loop & missing credentials
    do {
        let iface = MockInterfaceProvider()
        iface.addresses["en9"] = "172.19.1.78"
        let http = MockHTTPClient { _ in
            .success(makeHTTPResponse(statusCode: 302, headers: ["location": "http://captive.apple.com/"], bodyString: ""))
        }
        let auth = CampusAuthenticator(httpClient: http, interfaceProvider: iface, credentialStore: InMemoryCredentialStore(), sleep: { _ in })
        assertEqual(auth.runOnce(config: customConfig).eventCode, .redirectLoop, "detects redirect loop")
    }

    do {
        let iface = MockInterfaceProvider()
        iface.addresses["en9"] = "172.19.1.78"
        let http = MockHTTPClient { req in
            if req.url == "http://captive.apple.com/" {
                return .success(makeHTTPResponse(
                    statusCode: 302,
                    headers: ["location": "http://172.16.253.3/portal?wlanuserip=172.19.1.78&wlanacip=10.0.0.1"],
                    bodyString: ""
                ))
            }
            return .success(makeHTTPResponse(statusCode: 200, bodyString: "DrcomServer"))
        }
        let auth = CampusAuthenticator(httpClient: http, interfaceProvider: iface, credentialStore: InMemoryCredentialStore(), sleep: { _ in })
        var unconfigured = customConfig
        unconfigured.username = nil
        assertEqual(auth.runOnce(config: unconfigured).eventCode, .credentialsMissing, "missing username reports CREDENTIALS_MISSING")
    }
}

func testConfigAndStateAtomicPersistenceAndSymlinkRejection() {
    let tempDir = FileManager.default.temporaryDirectory.appendingPathComponent("campus-login-cfg-\(UUID().uuidString)")
    defer { try? FileManager.default.removeItem(at: tempDir) }

    let store = ConfigStore(directoryURL: tempDir)
    assertTrue(store.setUsername("alice"), "saves username to config.json")
    assertTrue(store.setCheckIntervalSeconds(420), "saves custom check interval")

    let now = Date(timeIntervalSince1970: 1_760_000_000)
    assertTrue(
        store.recordOutcome(CheckOutcome(
            eventCode: .authVerified,
            authVerifiedChange: true,
            verifiedUsername: "alice",
            networkOnline: true,
            timestamp: now
        )),
        "saves state.json"
    )

    let cfgAttrs = try? FileManager.default.attributesOfItem(atPath: store.configURL.path)
    let stAttrs = try? FileManager.default.attributesOfItem(atPath: store.stateURL.path)
    assertEqual((cfgAttrs?[.posixPermissions] as? NSNumber)?.intValue, 0o600, "config.json uses 0600 permissions")
    assertEqual((stAttrs?[.posixPermissions] as? NSNumber)?.intValue, 0o600, "state.json uses 0600 permissions")

    let reloaded = ConfigStore(directoryURL: tempDir)
    assertEqual(reloaded.config.username, "alice", "reloads username")
    assertEqual(reloaded.config.checkIntervalSeconds, 420, "reloads custom check interval")
    assertEqual(reloaded.state.authVerified, true, "reloads authVerified")
    assertEqual(reloaded.state.verifiedUsername, "alice", "reloads verifiedUsername")
    assertEqual(reloaded.state.lastEvent, .authVerified, "reloads lastEvent")

    // Partial JSON still decodes with defaults
    try! Data("{\"username\":\"bob\"}\n".utf8).write(to: store.configURL)
    reloaded.load()
    assertEqual(reloaded.config.username, "bob", "partial JSON loads explicit keys")
    assertTrue(!reloaded.config.effectiveInterfaceName.isEmpty, "partial JSON fills interfaceName fallback")

    // Symlink config file must be refused
    let decoy = tempDir.appendingPathComponent("decoy.json")
    try! Data("{\"username\":\"evil\"}\n".utf8).write(to: decoy)
    try! FileManager.default.removeItem(at: store.configURL)
    try! FileManager.default.createSymbolicLink(at: store.configURL, withDestinationURL: decoy)
    assertTrue(!reloaded.setUsername("charlie"), "refuses to overwrite symlink config file")
}

func testLoggerRotationAndSanitization() {
    let tempDir = FileManager.default.temporaryDirectory.appendingPathComponent("campus-login-log-\(UUID().uuidString)")
    try! FileManager.default.createDirectory(at: tempDir, withIntermediateDirectories: true)
    defer { try? FileManager.default.removeItem(at: tempDir) }

    let logURL = tempDir.appendingPathComponent("CampusLogin.log")
    let logger = AppLogger(logURL: logURL, maxBytes: 256)

    for idx in 0..<25 {
        logger.logEvent(idx % 2 == 0 ? .online : .authVerified, trigger: .periodic)
    }
    logger.flush()

    let rotatedURL = URL(fileURLWithPath: logURL.path + ".1")
    assertTrue(FileManager.default.fileExists(atPath: logURL.path), "active log file exists")
    assertTrue(FileManager.default.fileExists(atPath: rotatedURL.path), "rotates oversized log to .1")

    let logAttrs = try? FileManager.default.attributesOfItem(atPath: logURL.path)
    assertEqual((logAttrs?[.posixPermissions] as? NSNumber)?.intValue, 0o600, "log file uses 0600 permissions")

    let activeText = (try? String(contentsOf: logURL, encoding: .utf8)) ?? ""
    assertTrue(activeText.contains("event="), "writes fixed event code")
    assertTrue(activeText.contains("trigger="), "writes trigger source")
}

func testCoordinatorDebounceAndMutualExclusion() {
    let tempDir = FileManager.default.temporaryDirectory.appendingPathComponent("campus-login-coord-\(UUID().uuidString)")
    defer { try? FileManager.default.removeItem(at: tempDir) }

    let configStore = ConfigStore(directoryURL: tempDir)
    let creds = InMemoryCredentialStore()
    let iface = MockInterfaceProvider()
    iface.addresses["en0"] = "172.19.1.78"
    let logger = AppLogger(logURL: tempDir.appendingPathComponent("test.log"))

    let counterLock = NSLock()
    var activeCalls = 0
    var maxConcurrentCalls = 0
    var totalCalls = 0
    let firstStarted = DispatchSemaphore(value: 0)
    let releaseFirst = DispatchSemaphore(value: 0)
    var blockFirstCall = false

    let http = MockHTTPClient { _ in
        counterLock.lock()
        activeCalls += 1
        maxConcurrentCalls = max(maxConcurrentCalls, activeCalls)
        totalCalls += 1
        let shouldBlock = blockFirstCall && totalCalls == 1
        counterLock.unlock()

        if shouldBlock {
            firstStarted.signal()
            _ = releaseFirst.wait(timeout: .now() + .seconds(5))
        }

        counterLock.lock()
        activeCalls -= 1
        counterLock.unlock()

        return .success(makeHTTPResponse(statusCode: 200, bodyString: "<title>Success</title><body>Success</body>"))
    }

    let auth = CampusAuthenticator(httpClient: http, interfaceProvider: iface, credentialStore: creds, sleep: { _ in })
    let coordinator = LoginCoordinator(
        configStore: configStore,
        credentialStore: creds,
        authenticator: auth,
        logger: logger
    )
    defer { coordinator.shutdown() }

    // Rapid debounced calls coalesce into one run
    for _ in 0..<5 {
        coordinator.scheduleDebouncedCheck(trigger: .networkChange, delay: 0.1)
    }
    let debounceDeadline = Date().addingTimeInterval(2.0)
    while Date() < debounceDeadline {
        let count = counterLock.withLock { totalCalls }
        if count >= 1 && !coordinator.snapshot().isRunning { break }
        Thread.sleep(forTimeInterval: 0.05)
    }
    Thread.sleep(forTimeInterval: 0.2)
    assertEqual(counterLock.withLock { totalCalls }, 1, "rapid debounced triggers coalesce into one execution")

    // Concurrent manual triggers serialize and coalesce follow-up
    counterLock.withLock {
        totalCalls = 0
        blockFirstCall = true
    }
    coordinator.triggerNow(.manual)
    assertEqual(firstStarted.wait(timeout: .now() + .seconds(2)), .success, "first run begins promptly")

    for _ in 0..<4 {
        coordinator.triggerNow(.periodic)
    }
    Thread.sleep(forTimeInterval: 0.1)
    assertEqual(counterLock.withLock { maxConcurrentCalls }, 1, "never runs more than one check concurrently")

    releaseFirst.signal()
    let mutexDeadline = Date().addingTimeInterval(2.0)
    while Date() < mutexDeadline {
        let count = counterLock.withLock { totalCalls }
        if count == 2 && !coordinator.snapshot().isRunning { break }
        Thread.sleep(forTimeInterval: 0.05)
    }
    Thread.sleep(forTimeInterval: 0.15)
    assertEqual(counterLock.withLock { totalCalls }, 2, "concurrent triggers coalesce to at most one follow-up run")
    assertEqual(counterLock.withLock { maxConcurrentCalls }, 1, "concurrency remains strictly 1")

    // Credential save / update / clear lifecycle
    if case .failure(let err) = coordinator.saveCredentials(username: "bad user", password: "pw") {
        assertEqual(err, .invalidUsername, "rejects whitespace in username")
    } else {
        assertTrue(false, "whitespace username should fail")
    }
    if case .failure(let err) = coordinator.saveCredentials(username: "user1", password: "") {
        assertEqual(err, .emptyPassword, "rejects empty password")
    } else {
        assertTrue(false, "empty password should fail")
    }
    if case .failure(let err) = coordinator.saveCredentials(username: "user1", password: "pw1") {
        assertTrue(false, "saves valid credentials failed: \(err)")
    }
    assertEqual(creds.passwords["user1"], "pw1", "persists password in credential store")
    assertEqual(configStore.config.username, "user1", "persists username in config")

    if case .failure(let err) = coordinator.saveCredentials(username: "user2", password: "pw2") {
        assertTrue(false, "updates username failed: \(err)")
    }
    assertNil(creds.passwords["user1"], "removes old account password when username changes")
    assertEqual(creds.passwords["user2"], "pw2", "stores new account password")

    if case .failure = coordinator.clearCredentials() {
        assertTrue(false, "clearCredentials should succeed")
    }
    assertTrue(creds.passwords.isEmpty, "clears credential store")
    assertNil(configStore.config.username, "clears username from config")
}

func testLaunchAgentPlistGenerationAndOwnership() {
    let tempDir = FileManager.default.temporaryDirectory.appendingPathComponent("campus-login-plist-\(UUID().uuidString)")
    try! FileManager.default.createDirectory(at: tempDir, withIntermediateDirectories: true)
    defer { try? FileManager.default.removeItem(at: tempDir) }

    let label = "io.wliafe.campus-login"
    let exePath = "/Applications/CampusLogin.app/Contents/MacOS/CampusLogin"
    let plistURL = tempDir.appendingPathComponent("\(label).plist")
    let manager = LaunchAgentManager(label: label, executablePath: exePath, plistURL: plistURL)

    let xml = manager.plistContent()
    try! Data((xml + "\n").utf8).write(to: plistURL)
    assertTrue(manager.isEnabled(), "valid owned plist reports enabled")

    let decoded = try! PropertyListSerialization.propertyList(
        from: Data(contentsOf: plistURL),
        options: [],
        format: nil
    ) as! [String: Any]
    assertEqual(decoded["Label"] as? String, label, "plist Label matches")
    assertEqual(decoded["ProgramArguments"] as? [String], [exePath], "plist ProgramArguments matches")
    assertEqual(decoded["RunAtLoad"] as? Bool, true, "plist RunAtLoad is true")
    assertEqual(decoded["KeepAlive"] as? Bool, false, "plist KeepAlive is false")
    assertEqual(decoded["StandardOutPath"] as? String, "/dev/null", "stdout redirected to /dev/null")

    let foreignPlist = """
    <?xml version="1.0" encoding="UTF-8"?>
    <!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
    <plist version="1.0"><dict>
    <key>Label</key><string>\(label)</string>
    <key>ProgramArguments</key><array><string>/tmp/other-binary</string></array>
    <key>RunAtLoad</key><true/>
    </dict></plist>
    """
    try! Data(foreignPlist.utf8).write(to: plistURL)
    assertTrue(!manager.isEnabled(), "foreign plist with different executable is not treated as ours")

    let symlinkURL = tempDir.appendingPathComponent("symlink.plist")
    try! FileManager.default.createSymbolicLink(at: symlinkURL, withDestinationURL: plistURL)
    let symlinkManager = LaunchAgentManager(label: label, executablePath: exePath, plistURL: symlinkURL)
    assertTrue(!symlinkManager.isEnabled(), "rejects symlink plist in isEnabled")
    var threwOnSymlink = false
    do {
        try symlinkManager.setEnabled(true)
    } catch {
        threwOnSymlink = true
    }
    assertTrue(threwOnSymlink, "rejects symlink plist in setEnabled")
}

func testCurlHTTPClientProcessHandling() {
    let tempDir = FileManager.default.temporaryDirectory.appendingPathComponent("campus-login-curl-\(UUID().uuidString)")
    try! FileManager.default.createDirectory(at: tempDir, withIntermediateDirectories: true)
    defer { try? FileManager.default.removeItem(at: tempDir) }

    func makeStubCurl(scriptBody: String) -> URL {
        let scriptURL = tempDir.appendingPathComponent("stub-curl-\(UUID().uuidString).sh")
        let content = "#!/bin/sh\n\(scriptBody)\n"
        try! content.write(to: scriptURL, atomically: true, encoding: .utf8)
        try! FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: scriptURL.path)
        return scriptURL
    }

    // 1. Parses HTTP response and receives stdin config safely
    let okStub = makeStubCurl(scriptBody: """
    cat >/dev/null
    printf 'HTTP/1.1 200 OK\\r\\nContent-Type: text/html\\r\\n\\r\\n<title>Success</title><body>Success</body>'
    """)
    let okClient = CurlHTTPClient(curlPath: okStub.path)
    switch okClient.get(url: "http://captive.apple.com/", referer: nil, interfaceName: "en0", timeoutSeconds: 5) {
    case .success(let resp):
        assertEqual(resp.statusCode, 200, "stub curl parses 200 response")
        assertTrue(PortalParser.isOnlineResponse(resp), "stub curl passes body cleanly")
    case .failure(let err):
        assertTrue(false, "stub curl should succeed, got \(err)")
    }

    // 2. Exit code 28 maps to requestTimeout
    let timeoutStub = makeStubCurl(scriptBody: "cat >/dev/null\nexit 28")
    let timeoutClient = CurlHTTPClient(curlPath: timeoutStub.path)
    if case .failure(let err) = timeoutClient.get(url: "http://captive.apple.com/", referer: nil, interfaceName: "en0", timeoutSeconds: 5) {
        assertEqual(err, .requestTimeout, "curl exit 28 maps to requestTimeout")
    } else {
        assertTrue(false, "curl exit 28 must fail with requestTimeout")
    }

    // 3. Other non-zero exit maps to requestFailed
    let failStub = makeStubCurl(scriptBody: "cat >/dev/null\nexit 7")
    let failClient = CurlHTTPClient(curlPath: failStub.path)
    if case .failure(let err) = failClient.get(url: "http://captive.apple.com/", referer: nil, interfaceName: "en0", timeoutSeconds: 5) {
        assertEqual(err, .requestFailed, "curl exit 7 maps to requestFailed")
    } else {
        assertTrue(false, "curl exit 7 must fail with requestFailed")
    }
}

func decodeXORHex(_ hex: String, key: UInt8) -> String? {
    let chars = Array(hex.utf8)
    guard chars.count % 2 == 0 else { return nil }
    var bytes: [UInt8] = []
    var i = 0
    while i < chars.count {
        let pair = String(decoding: chars[i..<(i + 2)], as: UTF8.self)
        guard let b = UInt8(pair, radix: 16) else { return nil }
        bytes.append(b ^ key)
        i += 2
    }
    return String(bytes: bytes, encoding: .utf8)
}

func testDrCOM4ScriptAndLoadConfigParsing() {
    let v4Script = """
    var isJSMin=1;
    var enableHttps=0;
    var epHTTPPort=803;
    var page_data_encrypt='1';
    var encryption_type='1';
    var secret_key='drcom';
    var apg_switch='0';
    var page = { portal_api: window.location.protocol + '//' + window.location.hostname + ':' + ep_port + '/eportal/portal/' };
    """
    guard case .v4(let parsedV4)? = PortalParser.parsePortalScriptConfig(from: v4Script) else {
        assertTrue(false, "Dr.COM 4.X a41.js should parse as .v4")
        return
    }
    assertEqual(parsedV4.epHTTPPort, 803, "parses epHTTPPort")
    assertEqual(parsedV4.enableHttps, 0, "parses enableHttps")
    assertTrue(parsedV4.pageDataEncrypt, "parses page_data_encrypt")
    assertEqual(parsedV4.encryptionType, "1", "parses encryption_type")
    assertEqual(parsedV4.secretKey, "drcom", "parses secret_key")
    assertTrue(!parsedV4.apgSwitch, "parses apg_switch=0")
    assertNil(parsedV4.jsVersion, "a41.js without jsVersion leaves jsVersion nil")

    let legacyScript = "var jsVersion='3.3.2'; var page = { path: '/drcom/' };"
    assertEqual(PortalParser.parsePortalScriptConfig(from: legacyScript), .legacy3(jsVersion: "3.3.2"), "legacy a41.js parses as .legacy3")

    let key = PortalParser.xorKey(for: "drcom")
    assertEqual(key, 119, "xorKey('drcom') computes byte XOR")
    let encodedCB = PortalParser.xorHexEncode("dr1003", key: key)
    assertEqual(decodeXORHex(encodedCB, key: key), "dr1003", "xorHexEncode round-trips")

    let loadConfigPayload = """
    dr1001({"code":1,"msg":"ok","data":{"program_index":"prog_1","page_index":"page_2","login_method":1,"no_filter_accandpwd":"1","enable_r3":"0","en_md5":0,"captcha_enable":"0"}});
    """
    guard let pageCfg = try? PortalParser.parseLoadConfigResponse(Data(loadConfigPayload.utf8)) else {
        assertTrue(false, "valid loadConfig JSONP should parse")
        return
    }
    assertEqual(pageCfg.programIndex, "prog_1", "extracts program_index")
    assertEqual(pageCfg.pageIndex, "page_2", "extracts page_index")
    assertEqual(pageCfg.loginMethod, 1, "extracts login_method")
    assertTrue(pageCfg.noFilterAccAndPwd, "parses string '1' for no_filter_accandpwd")
    assertTrue(!pageCfg.captchaEnable, "parses string '0' for captcha_enable")

    let endpoints = PortalEndpoints()
    let ctx = PortalContext(
        ip: "172.18.150.54",
        ac: "172.16.253.1",
        mac: "000000000000",
        name: "",
        url: "http://172.16.253.3/a79.htm?wlanuserip=172.18.150.54&wlanacip=172.16.253.1",
        ipv6: "",
        vlan: "12"
    )
    let loadURL = PortalParser.buildLoadConfigURL(
        endpoints: endpoints,
        port: parsedV4.epHTTPPort,
        context: ctx,
        jsVersion: "4.5.2",
        nonce: 2468
    )
    assertTrue(loadURL.hasPrefix("http://172.16.253.3:803/eportal/portal/page/loadConfig?callback=dr1001&"), "targets loadConfig on epHTTPPort")
    assertTrue(loadURL.contains("wlan_vlan_id=12"), "forwards extracted vlan id")
    assertTrue(loadURL.contains("v=2468&lang=zh"), "appends nonce and lang")

    let encryptedLoginURL = PortalParser.buildV4LoginURL(
        endpoints: endpoints,
        scriptConfig: parsedV4,
        pageConfig: pageCfg,
        context: ctx,
        username: "student01",
        password: "p@ss=1",
        jsVersion: "4.5.2",
        nonce: 4321
    )
    assertTrue(encryptedLoginURL.hasPrefix("http://172.16.253.3:803/eportal/portal/login?"), "targets :803/eportal/portal/login")
    assertTrue(encryptedLoginURL.contains("encrypt=1"), "marks encrypted v4 payload")
    assertTrue(!encryptedLoginURL.contains("student01"), "encrypted URL does not leak plaintext username")
    assertTrue(!encryptedLoginURL.contains("p%40ss"), "encrypted URL does not leak plaintext password")

    if let query = encryptedLoginURL.split(separator: "?", maxSplits: 1).last {
        var params: [String: String] = [:]
        for pair in query.split(separator: "&") {
            let kv = pair.split(separator: "=", maxSplits: 1)
            if kv.count == 2 {
                params[String(kv[0])] = String(kv[1])
            }
        }
        let decodedAccountB64 = params["user_account"].flatMap { decodeXORHex($0, key: key) }
        let decodedAccount = decodedAccountB64.flatMap { Data(base64Encoded: $0) }.flatMap { String(data: $0, encoding: .utf8) }
        let decodedPasswordB64 = params["user_password"].flatMap { decodeXORHex($0, key: key) }
        let decodedPassword = decodedPasswordB64.flatMap { Data(base64Encoded: $0) }.flatMap { String(data: $0, encoding: .utf8) }
        assertEqual(decodedAccount, "student01", "v4 login encodes exact username without @xyw suffix")
        assertEqual(decodedPassword, "p@ss=1", "v4 login encodes exact password")
        assertEqual(params["callback"].flatMap { decodeXORHex($0, key: key) }, "dr1003", "encrypts callback parameter")
    }

    let plainV4 = PortalV4ScriptConfig(
        epHTTPPort: 801, enableHttps: 0, pageDataEncrypt: false,
        encryptionType: "1", secretKey: "drcom", apgSwitch: false, isJSMin: true, jsVersion: "4.5.2"
    )
    let plainPage = PortalPageConfig(
        programIndex: "p", pageIndex: "i", loginMethod: 1, noFilterAccAndPwd: false,
        enableR3: 0, enMd5: false, captchaEnable: false, enableSlideVerify: false, rcn: ""
    )
    let plainURL = PortalParser.buildV4LoginURL(
        endpoints: endpoints, scriptConfig: plainV4, pageConfig: plainPage,
        context: ctx, username: "student01", password: "pw", jsVersion: "4.5.2", nonce: 999
    )
    assertTrue(!plainURL.contains("encrypt=1"), "unencrypted v4 omits encrypt=1")
    assertTrue(plainURL.contains("is_base64encode=0") && plainURL.contains("user_account=student01"), "non-base64 mode sends exact account")

    assertEqual(try? PortalParser.parseAuthSuccess(Data("dr1003({\"result\":1,\"msg\":\"ok\"});".utf8)), true, "parses dr<digits> JSONP result=1")
    assertEqual(try? PortalParser.parseAuthSuccess(Data("dr0001({\"result\":\"ok\"})".utf8)), true, "parses dr<digits> JSONP result=ok")
    assertEqual(try? PortalParser.parseAuthSuccess(Data("dr1003({\"result\":0})".utf8)), false, "parses dr<digits> JSONP result=0")
}

func testAuthenticatorDrCOM4WorkflowAndGuards() {
    let config = AppConfig(username: "student01", interfaceName: "en0")
    let v4A41 = """
    var isJSMin=1;
    var enableHttps=0;
    var epHTTPPort=803;
    var page_data_encrypt='1';
    var encryption_type='1';
    var secret_key='drcom';
    var apg_switch='0';
    var portal_api = '/eportal/portal/';
    """
    let v4A40 = "var jsVersion='4.5.2';"

    // 1. Complete Dr.COM 4.X flow succeeds and marks AUTH_VERIFIED
    do {
        let iface = MockInterfaceProvider()
        iface.addresses["en0"] = "172.18.150.54"
        let creds = InMemoryCredentialStore()
        creds.passwords["student01"] = "secret#4"
        var probeCount = 0

        let http = MockHTTPClient { req in
            if req.url == "http://captive.apple.com/" {
                probeCount += 1
                if probeCount == 1 {
                    return .success(makeHTTPResponse(
                        statusCode: 302,
                        headers: ["location": "http://172.16.253.3/a79.htm?wlanuserip=172.18.150.54&wlanacip=172.16.253.1"],
                        bodyString: ""
                    ))
                }
                return .success(makeHTTPResponse(statusCode: 200, bodyString: "<title>Success</title><body>Success</body>"))
            }
            if req.url.hasPrefix("http://172.16.253.3/a79.htm") {
                return .success(makeHTTPResponse(
                    statusCode: 200,
                    bodyString: "<!--Dr.COMWebLoginID_0.htm--><script>v46ip='172.18.150.54';vlanid='0';</script>"
                ))
            }
            if req.url == "http://172.16.253.3/a41.js" {
                return .success(makeHTTPResponse(statusCode: 200, bodyString: v4A41))
            }
            if req.url == "http://172.16.253.3/a40.js" {
                return .success(makeHTTPResponse(statusCode: 200, bodyString: v4A40))
            }
            if req.url.hasPrefix("http://172.16.253.3:803/eportal/portal/page/loadConfig?") {
                return .success(makeHTTPResponse(
                    statusCode: 200,
                    bodyString: "dr1001({\"code\":1,\"data\":{\"program_index\":\"progA\",\"page_index\":\"pageB\",\"login_method\":1,\"no_filter_accandpwd\":\"1\",\"enable_r3\":0,\"en_md5\":0,\"captcha_enable\":0}})"
                ))
            }
            if req.url.hasPrefix("http://172.16.253.3:803/eportal/portal/login?") {
                return .success(makeHTTPResponse(statusCode: 200, bodyString: "dr1003({\"result\":1,\"msg\":\"认证成功\"})"))
            }
            return .failure(.requestFailed)
        }

        let auth = CampusAuthenticator(
            httpClient: http,
            interfaceProvider: iface,
            credentialStore: creds,
            postAuthVerifyAttempts: 2,
            postAuthVerifyInterval: 0,
            sleep: { _ in },
            nonce: { 1234 }
        )
        let outcome = auth.runOnce(config: config)
        assertEqual(outcome.eventCode, .authVerified, "Dr.COM 4.X full workflow succeeds")
        assertEqual(outcome.authVerifiedChange, true, "marks authVerified true")
        assertEqual(outcome.verifiedUsername, "student01", "records verified username")
        let loginReq = http.requests.first { $0.url.contains("/eportal/portal/login?") }
        assertEqual(loginReq?.referer, "http://172.16.253.3/a79.htm?wlanuserip=172.18.150.54&wlanacip=172.16.253.1", "passes portal URL as Referer")
    }

    // 2. Safety guards block unsupported features without submitting credentials
    func runGuardCase(scriptBody: String, loadConfigBody: String?, expected: EventCode, label: String) {
        let iface = MockInterfaceProvider()
        iface.addresses["en0"] = "172.18.150.54"
        let creds = InMemoryCredentialStore()
        creds.passwords["student01"] = "secret#4"
        let http = MockHTTPClient { req in
            if req.url == "http://captive.apple.com/" {
                return .success(makeHTTPResponse(
                    statusCode: 302,
                    headers: ["location": "http://172.16.253.3/a79.htm?wlanuserip=172.18.150.54&wlanacip=172.16.253.1"],
                    bodyString: ""
                ))
            }
            if req.url.hasPrefix("http://172.16.253.3/a79.htm") {
                return .success(makeHTTPResponse(statusCode: 200, bodyString: "Dr.COMWebLoginID_0.htm"))
            }
            if req.url == "http://172.16.253.3/a41.js" {
                return .success(makeHTTPResponse(statusCode: 200, bodyString: scriptBody))
            }
            if req.url == "http://172.16.253.3/a40.js" {
                return .success(makeHTTPResponse(statusCode: 200, bodyString: v4A40))
            }
            if req.url.hasPrefix("http://172.16.253.3:803/eportal/portal/page/loadConfig?") {
                if let loadConfigBody {
                    return .success(makeHTTPResponse(statusCode: 200, bodyString: loadConfigBody))
                }
                return .failure(.requestFailed)
            }
            return .failure(.requestFailed)
        }
        let auth = CampusAuthenticator(httpClient: http, interfaceProvider: iface, credentialStore: creds, sleep: { _ in })
        let outcome = auth.runOnce(config: config)
        assertEqual(outcome.eventCode, expected, label)
        assertTrue(!http.requests.contains { $0.url.contains("/portal/login") }, "\(label): must never submit credentials")
    }

    runGuardCase(
        scriptBody: v4A41.replacingOccurrences(of: "apg_switch='0'", with: "apg_switch='1'"),
        loadConfigBody: nil,
        expected: .portalPageUnrecognized,
        label: "apg_switch=1 aborts safely"
    )
    runGuardCase(
        scriptBody: v4A41,
        loadConfigBody: "dr1001({\"code\":1,\"data\":{\"program_index\":\"p\",\"page_index\":\"i\",\"login_method\":1,\"captcha_enable\":1}})",
        expected: .portalPageUnrecognized,
        label: "captcha_enable=1 aborts safely"
    )
    runGuardCase(
        scriptBody: v4A41,
        loadConfigBody: "dr1001({\"code\":1,\"data\":{\"program_index\":\"p\",\"page_index\":\"i\",\"login_method\":0,\"captcha_enable\":0}})",
        expected: .portalPageUnrecognized,
        label: "unsupported login_method aborts safely"
    )
    runGuardCase(
        scriptBody: v4A41,
        loadConfigBody: nil,
        expected: .portalConfigFailed,
        label: "loadConfig failure reports PORTAL_CONFIG_FAILED"
    )
}

@main
enum CampusLoginTestRunner {
    static func main() {
        testHTTPResponseAndOnlineDetection()
        testRedirectExtractionAndAllowlist()
        testPortalContextParsingAndIPValidation()
        testAuthRequestBuildingAndResponseParsing()
        testAuthenticatorWorkflowAndBoundaries()
        testConfigAndStateAtomicPersistenceAndSymlinkRejection()
        testLoggerRotationAndSanitization()
        testCoordinatorDebounceAndMutualExclusion()
        testLaunchAgentPlistGenerationAndOwnership()
        testCurlHTTPClientProcessHandling()
        testDrCOM4ScriptAndLoadConfigParsing()
        testAuthenticatorDrCOM4WorkflowAndGuards()
        print("All CampusLogin unit tests passed (12/12 suites)!")
    }
}
