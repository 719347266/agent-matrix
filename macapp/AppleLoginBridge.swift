import AppKit
import WebKit
import Security
import AuthenticationServices

/// Only the exact local app origin and main frame can request native Apple authorization.
@MainActor
final class AppleLoginBridge: NSObject, WKScriptMessageHandlerWithReply {
    private let clientURL: URL
    private let apple = AppleSignIn()
    private weak var web: WKWebView?
    private var revocationObserver: NSObjectProtocol?
    let available: Bool
    let bundleID: String
    init(clientURL: URL) {
        self.clientURL = clientURL; bundleID = Bundle.main.bundleIdentifier ?? ""; available = Self.signedForApple()
        super.init()
        revocationObserver = NotificationCenter.default.addObserver(forName: ASAuthorizationAppleIDProvider.credentialRevokedNotification, object: nil, queue: .main) { [weak self] _ in
            Task { @MainActor in self?.notifyRevoked() }
        }
    }
    static func signedForApple() -> Bool {
        var code: SecCode?; var staticCode: SecStaticCode?; var info: CFDictionary?
        guard SecCodeCopySelf([], &code) == errSecSuccess, let code,
              SecCodeCopyStaticCode(code, [], &staticCode) == errSecSuccess, let staticCode,
              SecCodeCopySigningInformation(staticCode, SecCSFlags(rawValue: kSecCSSigningInformation), &info) == errSecSuccess,
              let values = info as? [String: Any], let team = values[kSecCodeInfoTeamIdentifier as String] as? String, !team.isEmpty,
              let entitlements = values[kSecCodeInfoEntitlementsDict as String] as? [String: Any],
              let capability = entitlements["com.apple.developer.applesignin"] as? [String], capability.contains("Default"),
              FileManager.default.fileExists(atPath: Bundle.main.bundleURL.appendingPathComponent("Contents/embedded.provisionprofile").path) else { return false }
        return true
    }
    func install(on configuration: WKWebViewConfiguration) {
        configuration.userContentController.addScriptMessageHandler(self, contentWorld: .page, name: "superlistApple")
        let data = try! JSONSerialization.data(withJSONObject: ["available": available, "bundleID": bundleID])
        let script = "Object.defineProperty(window,'superlistApple',{value:\(String(data:data,encoding:.utf8)!),writable:false});"
        configuration.userContentController.addUserScript(WKUserScript(source: script, injectionTime: .atDocumentStart, forMainFrameOnly: true))
    }
    func attach(_ web: WKWebView) { self.web = web }
    private func trusted(_ message: WKScriptMessage) -> Bool {
        let origin = message.frameInfo.securityOrigin
        return message.frameInfo.isMainFrame && origin.protocol == clientURL.scheme && origin.host == clientURL.host && origin.port == (clientURL.port ?? 80)
    }
    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage, replyHandler: @escaping (Any?, String?) -> Void) {
        guard available, trusted(message), let body = message.body as? [String: Any], body["op"] as? String == "authorize",
              let nonce = body["nonce"] as? String, let state = body["state"] as? String, let window = web?.window else {
            replyHandler(["ok": false, "message": "此 App 尚未配置原生 Apple 登录，请使用邮箱验证码"], nil); return
        }
        apple.authorize(nonce: nonce, state: state, anchor: window) { result in
            switch result {
            case .success(let value): replyHandler(["ok": true,"state":value.state,"id_token":value.id_token,"code":value.code], nil)
            case .failure(let error): replyHandler(["ok": false,"cancelled":(error as? AppleSignIn.Failure) == .cancelled,"message":error.localizedDescription], nil)
            }
        }
    }
    private func notifyRevoked() {
        guard let web, web.url?.host == clientURL.host, web.url?.port == clientURL.port else { return }
        web.evaluateJavaScript("window.dispatchEvent(new Event('superlist-apple-revoked'))", completionHandler: nil)
    }
    func checkCredential() { apple.checkRevocation { [weak self] in self?.notifyRevoked() } }
}
