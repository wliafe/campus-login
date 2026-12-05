import Foundation
import Security

enum CredentialStoreError: Error, Equatable {
    case itemNotFound
    case invalidEncoding
    case unavailable(OSStatus)
    case saveFailed(OSStatus)
    case deleteFailed(OSStatus)
}

protocol CredentialStore {
    func readPassword(account: String) throws -> String
    func savePassword(_ password: String, account: String) throws
    func deletePassword(account: String) throws
    func deleteAllCredentials() throws
}

/// Keychain wrapper isolated to service `io.wliafe.campus-login`.
final class KeychainCredentialStore: CredentialStore {
    let service: String
    let label: String

    init(
        service: String = "io.wliafe.campus-login",
        label: String = "CampusLogin 校园网凭据"
    ) {
        self.service = service
        self.label = label
    }

    func readPassword(account: String) throws -> String {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
            kSecReturnData as String: true,
            kSecMatchLimit as String: kSecMatchLimitOne
        ]

        var item: CFTypeRef?
        let status = SecItemCopyMatching(query as CFDictionary, &item)
        if status == errSecItemNotFound {
            throw CredentialStoreError.itemNotFound
        }
        guard status == errSecSuccess else {
            throw CredentialStoreError.unavailable(status)
        }
        guard let data = item as? Data,
              let password = String(data: data, encoding: .utf8) else {
            throw CredentialStoreError.invalidEncoding
        }
        return password
    }

    func savePassword(_ password: String, account: String) throws {
        guard let data = password.data(using: .utf8) else {
            throw CredentialStoreError.invalidEncoding
        }

        try deletePassword(account: account)

        let attributes: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
            kSecAttrLabel as String: label,
            kSecValueData as String: data
        ]

        let status = SecItemAdd(attributes as CFDictionary, nil)
        guard status == errSecSuccess else {
            throw CredentialStoreError.saveFailed(status)
        }
    }

    func deletePassword(account: String) throws {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account
        ]
        let status = SecItemDelete(query as CFDictionary)
        guard status == errSecSuccess || status == errSecItemNotFound else {
            throw CredentialStoreError.deleteFailed(status)
        }
    }

    func deleteAllCredentials() throws {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service
        ]
        for _ in 0..<32 {
            let status = SecItemDelete(query as CFDictionary)
            if status == errSecItemNotFound {
                return
            }
            guard status == errSecSuccess else {
                throw CredentialStoreError.deleteFailed(status)
            }
        }
    }
}
