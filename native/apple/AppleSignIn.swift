import Foundation
import AuthenticationServices
#if os(macOS)
import AppKit
#else
import UIKit
#endif

/// Shared by macOS and iOS. The server nonce is passed verbatim, never hashed twice.
@MainActor
final class AppleSignIn: NSObject, ASAuthorizationControllerDelegate, ASAuthorizationControllerPresentationContextProviding {
    struct Credential: Codable { let state: String; let id_token: String; let code: String }
    enum Failure: LocalizedError {
        case cancelled, busy, invalid, unavailable
        var errorDescription: String? {
            switch self {
            case .cancelled: return "已取消 Apple 登录"
            case .busy: return "Apple 授权正在进行，请先完成或取消"
            case .invalid: return "Apple 未返回与本次请求匹配的完整凭据，请重试"
            case .unavailable: return "无法完成 Apple 授权，请使用邮箱验证码或稍后重试"
            }
        }
    }
    private var controller: ASAuthorizationController?
    private var anchor: ASPresentationAnchor?
    private var expectedState: String?
    private var completion: ((Result<Credential, Error>) -> Void)?
    private(set) var appleUser: String? = UserDefaults.standard.string(forKey: "superlist.apple.subject")
    func authorize(nonce: String, state: String, anchor: ASPresentationAnchor, completion: @escaping (Result<Credential, Error>) -> Void) {
        guard self.completion == nil else { completion(.failure(Failure.busy)); return }
        guard (32...64).contains(nonce.count), (32...64).contains(state.count) else { completion(.failure(Failure.invalid)); return }
        self.anchor = anchor; expectedState = state; self.completion = completion
        let request = ASAuthorizationAppleIDProvider().createRequest()
        request.requestedScopes = [.fullName, .email]; request.nonce = nonce; request.state = state
        let controller = ASAuthorizationController(authorizationRequests: [request])
        self.controller = controller; controller.delegate = self; controller.presentationContextProvider = self
        controller.performRequests()
    }
    func presentationAnchor(for controller: ASAuthorizationController) -> ASPresentationAnchor { anchor ?? ASPresentationAnchor() }
    func authorizationController(controller: ASAuthorizationController, didCompleteWithAuthorization authorization: ASAuthorization) {
        guard let credential = authorization.credential as? ASAuthorizationAppleIDCredential, credential.state == expectedState,
              let state = credential.state, let data = credential.identityToken, let token = String(data: data, encoding: .utf8),
              let bytes = credential.authorizationCode, let code = String(data: bytes, encoding: .utf8), !token.isEmpty, !code.isEmpty else { finish(.failure(Failure.invalid)); return }
        appleUser = credential.user
        UserDefaults.standard.set(credential.user, forKey: "superlist.apple.subject")
        finish(.success(Credential(state: state, id_token: token, code: code)))
    }
    func authorizationController(controller: ASAuthorizationController, didCompleteWithError error: Error) {
        finish(.failure((error as? ASAuthorizationError)?.code == .canceled ? Failure.cancelled : Failure.unavailable))
    }
    private func finish(_ result: Result<Credential, Error>) {
        let done = completion; completion = nil; controller = nil; anchor = nil; expectedState = nil; done?(result)
    }
    func checkRevocation(_ revoked: @escaping () -> Void) {
        guard let user = appleUser else { return }
        ASAuthorizationAppleIDProvider().getCredentialState(forUserID: user) { state, _ in
            if state == .revoked || state == .notFound { Task { @MainActor in revoked() } }
        }
    }
}
