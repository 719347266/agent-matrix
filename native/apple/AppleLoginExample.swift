#if os(iOS)
import SwiftUI
import AuthenticationServices
import Security

/// Minimal compilable iOS authentication sample; not a complete Superlist mobile app.
@MainActor
final class AppleLoginModel: ObservableObject {
    @Published var message = "通过 Apple 登录，或使用邮箱验证码"
    @Published var busy = false
    @Published var email = ""
    @Published var code = ""
    private let apple = AppleSignIn()
    private var observer: NSObjectProtocol?
    private var base: URL? {
        guard let raw = Bundle.main.object(forInfoDictionaryKey: "SuperlistServerURL") as? String,
              let url = URL(string: raw), url.scheme == "https", url.host != nil, url.user == nil, url.password == nil else { return nil }
        return url  // One explicitly configured region. Never silently route to another deployment.
    }
    init() {
        observer = NotificationCenter.default.addObserver(forName: ASAuthorizationAppleIDProvider.credentialRevokedNotification, object: nil, queue: .main) { [weak self] _ in
            Task { @MainActor in self?.clearSession(); self?.message = "Apple 授权已撤销，请重新登录" }
        }
    }
    private func request(_ path: String, _ body: [String: String]) async throws -> [String: Any] {
        guard let base else { throw AppleSignIn.Failure.unavailable }
        var request = URLRequest(url: base.appendingPathComponent(path)); request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try JSONSerialization.data(withJSONObject: body)
        let (data, response) = try await URLSession.shared.data(for: request)
        guard let http = response as? HTTPURLResponse, (200..<300).contains(http.statusCode),
              let result = try JSONSerialization.jsonObject(with: data) as? [String: Any] else { throw AppleSignIn.Failure.unavailable }
        return result
    }
    private var keychainQuery: [String: Any] {
        [kSecClass as String:kSecClassGenericPassword,kSecAttrService as String:"superlist.auth",kSecAttrAccount as String:base?.absoluteString ?? "unconfigured"]
    }
    private func store(_ result: [String: Any]) throws {
        guard result["access_token"] is String, result["refresh_token"] is String else { throw AppleSignIn.Failure.invalid }
        let data = try JSONSerialization.data(withJSONObject: result)
        let status = SecItemUpdate(keychainQuery as CFDictionary,[kSecValueData as String:data] as CFDictionary)
        if status == errSecItemNotFound {
            var query = keychainQuery; query[kSecValueData as String] = data; query[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
            guard SecItemAdd(query as CFDictionary,nil) == errSecSuccess else { throw AppleSignIn.Failure.unavailable }
        } else if status != errSecSuccess { throw AppleSignIn.Failure.unavailable }
    }
    func clearSession() { SecItemDelete(keychainQuery as CFDictionary) }
    func signIn() {
        guard !busy, let anchor = UIApplication.shared.connectedScenes.compactMap({ $0 as? UIWindowScene }).flatMap(\.windows).first(where: \.isKeyWindow), let bundleID = Bundle.main.bundleIdentifier else { return }
        busy = true
        Task {
            var flow: [String: Any] = [:]
            do {
                flow = try await request("v1/auth/apple/start",["mode":"native","client_id":bundleID])
                guard flow["client_id"] as? String == bundleID, flow["mode"] as? String == "native",
                      let nonce = flow["nonce"] as? String, let state = flow["state"] as? String, let proof = flow["flow_token"] as? String else { throw AppleSignIn.Failure.invalid }
                let credential: AppleSignIn.Credential = try await withCheckedThrowingContinuation { continuation in
                    apple.authorize(nonce:nonce,state:state,anchor:anchor) { continuation.resume(with:$0) }
                }
                let result = try await request("v1/auth/apple/complete",["state":state,"flow_token":proof,"code":credential.code,"id_token":credential.id_token])
                try store(result); message = "已登录；可继续接入现有设备登记与清单接口"
            } catch {
                if let state=flow["state"] as? String, let proof=flow["flow_token"] as? String { _ = try? await request("v1/auth/apple/cancel",["state":state,"flow_token":proof]) }
                message = (error as? AppleSignIn.Failure)?.errorDescription ?? "登录未完成，请稍后重试"
            }
            busy = false
        }
    }
    func sendEmailCode() {
        guard !busy else { return }; busy = true
        Task {
            do { _ = try await request("v1/auth/email/code",["destination":email]); message = "验证码已发送，请查看邮箱" }
            catch { message = "验证码暂未发送，请检查邮箱或稍后重试" }
            busy = false
        }
    }
    func emailSignIn() {
        guard !busy else { return }; busy = true
        Task {
            do { let result = try await request("v1/auth/email/login",["destination":email,"code":code]); try store(result); code=""; message="已登录" }
            catch { message="邮箱或验证码未通过验证，请检查后重试" }
            busy = false
        }
    }
}

struct AppleLoginExample: View {
    @StateObject private var model = AppleLoginModel()
    var body: some View {
        Form {
            Section("超级清单") {
                Button(action:model.signIn) { Label("通过 Apple 登录",systemImage:"apple.logo") }.disabled(model.busy)
                Text(model.message).font(.footnote)
            }
            Section("邮箱验证码") {
                TextField("邮箱",text:$model.email).textContentType(.emailAddress).keyboardType(.emailAddress).textInputAutocapitalization(.never)
                Button("发送验证码",action:model.sendEmailCode).disabled(model.busy)
                TextField("6 位验证码",text:$model.code).textContentType(.oneTimeCode).keyboardType(.numberPad)
                Button("登录",action:model.emailSignIn).disabled(model.busy)
            }
        }
    }
}
#endif
