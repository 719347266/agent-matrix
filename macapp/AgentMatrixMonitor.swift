// Menu bar monitor for agent-matrix, seen from the owner's side: what needs me, what is moving,
// what happened today. System problems only appear when there is one, in plain words with the
// fix as a button. Reads `python -m agent_matrix.monitor --json` every 15 s. No model calls.
import SwiftUI
import AppKit
import WebKit
import UserNotifications

/// The 超级清单 main window: the local client served by the always-on listener (127.0.0.1 only).
@MainActor
/// The band at the top of the window: drag it to move the window, double-click it to zoom, like any title bar.
final class DragStrip: NSView {
    static let height: CGFloat = 28
    override func mouseDown(with event: NSEvent) {
        if event.clickCount == 2 { window?.performZoom(nil) } else { window?.performDrag(with: event) }
    }
}

@MainActor
final class CenterWindow: NSObject, NSWindowDelegate, WKNavigationDelegate, WKScriptMessageHandler {
    static let shared = CenterWindow()
    private var window: NSWindow?
    private var web: WKWebView?
    private var clientURL: URL?
    private var retries = 0
    private var links: ClientLinks?
    private var appleLogin: AppleLoginBridge?

    private var splash: WKWebView?
    private var begin = Date()
    private var ends = [Double]()
    private var issue: String?
    private var generation = 0
    private var startupRoot = ""
    private var launched = false
    private var fixes: [[String: String]] = []
    private var diagnosed: (String, [[String: String]])?
    private var diagnosing = false

    func startClient() {
        launched = true
        let root = Runtime.root
        PermissionCheck.shared.listen { [weak self] r in self?.pushPermissions(r) }
        PermissionCheck.shared.start(root: root)
        reload()
    }

    /// Give the page the shell's look (the page merges it with the background's own and shows the card).
    private func pushPermissions(_ r: PermissionReport) {
        guard r.checked, let web, web.url?.host == clientURL?.host else { return }
        web.callAsyncJavaScript("window.shellPermissions?.(state)", arguments: ["state": r.json], in: nil, in: .page, completionHandler: nil)
    }

    private func address(_ root: String) -> URL {
        // Never read project files on the UI thread: an unavailable volume can
        // block open() indefinitely, freezing every click and even window closing.
        if let text = Bundle.main.object(forInfoDictionaryKey: "AgentMatrixAppURL") as? String,
           let url = URL(string: text), url.scheme == "http",
           ["127.0.0.1", "localhost"].contains(url.host ?? "") { return url }
        return URL(string: "http://127.0.0.1:47865/")!
    }

    func show(_ root: String, item: Int? = nil) {
        startupRoot = root
        clientURL = address(root)
        let fresh = window == nil || window?.isVisible == false
        // item 0 opens the inbox (several new things at once); a positive number opens that item
        let target: String? = item.flatMap { $0 == 0 ? "inbox" : ($0 > 0 ? "item-\($0)" : nil) }
        if let target, !fresh, let web {
            // already showing 小清: just jump there, no reload
            web.evaluateJavaScript("location.hash='\(target)'", completionHandler: nil)
        }
        if let target, fresh, let base = clientURL,
           var parts = URLComponents(url: base, resolvingAgainstBaseURL: false) {
            parts.fragment = target
            clientURL = parts.url ?? base
        }
        if window == nil {
            // The page runs up under the title bar (no separate strip on top); it is told so, to leave room for
            // the window buttons and a band to drag the window by.
            let setup = WKWebViewConfiguration()
            setup.userContentController.add(self, name: "startupResult")
            setup.userContentController.add(self, name: "permissionAction")
            let appleLogin = AppleLoginBridge(clientURL: clientURL!)
            appleLogin.install(on: setup); self.appleLogin = appleLogin
            setup.userContentController.addUserScript(WKUserScript(
                source: "document.documentElement.classList.add('macapp')", injectionTime: .atDocumentStart, forMainFrameOnly: true))
            let web = WKWebView(frame: NSRect(x: 0, y: 0, width: 1180, height: 800), configuration: setup)
            appleLogin.attach(web)
            web.autoresizingMask = [.width, .height]
            web.navigationDelegate = self
            let links = ClientLinks(clientURL: clientURL!)
            self.links = links  // WKWebView keeps its UI delegate weakly.
            web.uiDelegate = links
            let w = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1180, height: 800),
                             styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView], backing: .buffered, defer: false)
            w.title = "超级清单"; w.titleVisibility = .hidden; w.titlebarAppearsTransparent = true
            let holder = NSView(frame: NSRect(x: 0, y: 0, width: 1180, height: 800))
            holder.addSubview(web)
            let strip = DragStrip(frame: NSRect(x: 0, y: 800 - DragStrip.height, width: 1180, height: DragStrip.height))
            strip.autoresizingMask = [.width, .minYMargin]
            holder.addSubview(strip)
            w.contentView = holder; w.isReleasedWhenClosed = false; w.delegate = self
            w.minSize = NSSize(width: 720, height: 520)
            if !w.setFrameUsingName("XinxiangMain") { w.center() }
            w.setFrameAutosaveName("XinxiangMain")
            window = w; self.web = web
            showSplash()
            if launched { reload() }
        } else if window?.isVisible == false, launched {
            reload()
        }
        NSApp.setActivationPolicy(.regular)
        window?.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    func reload() {
        guard let clientURL else { return }
        showSplash()
        generation += 1
        let attempt = generation
        begin = Date(); ends = []; issue = nil; fixes = []
        if splash?.isLoading == false { reached(1) }
        Task { @MainActor [weak self] in
            try? await Task.sleep(for: .seconds(30))
            guard let self, splash != nil, generation == attempt, issue == nil else { return }
            failStartup("等待本机服务超时，请重试。", diagnose: true)
        }
        web?.load(URLRequest(url: clientURL, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 12))
    }

    private func showSplash() {
        guard splash == nil, let web, let holder = web.superview,
              let url = Bundle.main.url(forResource: "startup", withExtension: "html"),
              let template = try? String(contentsOf: url, encoding: .utf8),
              let image = Bundle.main.url(forResource: "startup-face", withExtension: "png"),
              let bytes = try? Data(contentsOf: image) else { return }
        let config = WKWebViewConfiguration()
        config.userContentController.add(self, name: "startupAction")
        let panel = WKWebView(frame: holder.bounds, configuration: config)
        panel.autoresizingMask = [.width, .height]
        holder.addSubview(panel, positioned: .above, relativeTo: web)
        splash = panel
        panel.loadHTMLString(template.replacingOccurrences(of: "__FACE__", with: bytes.base64EncodedString()), baseURL: nil)
    }

    private func reached(_ step: Int) {
        while ends.count < step { ends.append(Date().timeIntervalSince1970 * 1000) }
        drawSplash()
    }

    private func drawSplash() {
        guard let splash else { return }
        var state: [String: Any] = ["step": ends.count, "begin": begin.timeIntervalSince1970 * 1000, "ends": ends]
        if let issue { state["error"] = issue; state["at"] = Date().timeIntervalSince1970 * 1000 }
        if issue != nil, !fixes.isEmpty { state["actions"] = fixes }
        if diagnosing { state["checking"] = true }
        splash.callAsyncJavaScript("window.startupState?.(state)", arguments: ["state": state], in: nil, in: .page, completionHandler: nil)
    }

    /// diagnose: the background does not answer. Before saying "retry", find out why (a probe in the background's
    /// context, the background task, its last exit) and say that, with the button that fixes it.
    private func failStartup(_ text: String, diagnose: Bool = false) {
        issue = text; fixes = []
        if diagnose, let (why, actions) = diagnosed { issue = why; fixes = actions }
        else if diagnose, diagnosing { issue = "连不上本机后台，正在查原因…" }
        showSplash()
        drawSplash()
        guard diagnose, diagnosed == nil, !diagnosing else { return }
        diagnosing = true
        issue = "连不上本机后台，正在查原因…"
        drawSplash()
        PermissionCheck.shared.check(root: Runtime.root) { [weak self] r in
            guard let self else { return }
            self.diagnosing = false
            self.diagnosed = PermissionCheck.diagnosis(r)
            guard self.splash != nil, self.issue != nil, let (why, actions) = self.diagnosed else { return }
            self.issue = why; self.fixes = actions
            self.drawSplash()
        }
    }

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.frameInfo.isMainFrame, let op = message.body as? String else { return }
        if message.webView === splash, message.name == "startupAction" {
            if op == "visible" { reached(1); return }
            guard let issue else { return }
            let version = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "未知"
            let report = "超级清单 Mac \(version)\n启动步骤 \(ends.count + 1)\n\(issue)"
            let logs = URL(fileURLWithPath: startupRoot).appendingPathComponent("logs", isDirectory: true)
            if op.hasPrefix("open:") { PermissionCheck.open(String(op.dropFirst(5))); return }
            switch op {
            case "retry": retries = 0; diagnosed = nil; reload()
            case "repair":
                diagnosed = nil
                // BundledBackground supervises the packaged service. For a development build,
                // start the installed agent only if it is stopped. Existing work keeps running.
                if Runtime.bundledPython == nil {
                    let p = Process(); p.executableURL = URL(fileURLWithPath: "/bin/launchctl")
                    p.arguments = ["kickstart", "gui/\(getuid())/com.agent-matrix.listen"]
                    try? p.run()
                }
                retries = 0; reload()
            case "copy": NSPasteboard.general.clearContents(); NSPasteboard.general.setString(report, forType: .string)
            case "logs": NSWorkspace.shared.open(logs)
            case "mail":
                var parts = URLComponents(); parts.scheme = "mailto"; parts.path = "ppt1748@gmail.com"
                parts.queryItems = [URLQueryItem(name:"subject",value:"超级清单 Mac 启动反馈"),URLQueryItem(name:"body",value:report + "\n\n")]
                if let url = parts.url { NSWorkspace.shared.open(url) }
            default: break
            }
            return
        }
        let origin = message.frameInfo.securityOrigin
        guard message.webView === web, origin.protocol == "http", origin.host == clientURL?.host, origin.port == clientURL?.port else { return }
        if message.name == "permissionAction" {   // the page's 「打开设置」「已开启，检测」
            if op.hasPrefix("open:") { PermissionCheck.open(String(op.dropFirst(5))) }
            else if op == "check" { PermissionCheck.shared.check(root: Runtime.root) }
            return
        }
        guard message.name == "startupResult", splash != nil else { return }
        switch op {
        case "startup-data": issue = nil; reached(3)
        case "startup-ready":
            reached(4); splash?.removeFromSuperview(); splash = nil; retries = 0; diagnosed = nil
            pushPermissions(PermissionCheck.shared.last)
        case "startup-error": failStartup("未能读取本机数据，请重试。")
        default: break
        }
    }

    func webView(_ webView: WKWebView, didCommit navigation: WKNavigation!) {
        if splash != nil, webView.url?.host == clientURL?.host { reached(2) }
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        decisionHandler(links?.policy(for: navigationAction, in: webView) ?? .cancel)
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        if webView.url?.host == clientURL?.host { retries = 0; appleLogin?.checkCredential() }
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        recover(webView)
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        if (error as NSError).code != NSURLErrorCancelled { recover(webView) }
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        if (error as NSError).code != NSURLErrorCancelled { recover(webView) }
    }

    private func recover(_ webView: WKWebView) {
        failStartup("暂时无法连接本机后台，请重试。", diagnose: true)
        guard retries < 3 else { return }
        retries += 1
        Task { @MainActor [weak self] in
            try? await Task.sleep(for: .seconds(1))
            self?.reload()
        }
    }

    func windowWillClose(_ notification: Notification) { NSApp.setActivationPolicy(.accessory) }
}

/// Where the program and its data live. A development build points at the source folder (`<root>/.venv`); the packaged
/// app carries its own Python (Resources/runtime) and code (Resources/site) and keeps the owner's data in
/// ~/Library/Application Support (AgentMatrixRoot may start with ~).
enum Runtime {
    static var root: String {
        let raw = Bundle.main.object(forInfoDictionaryKey: "AgentMatrixRoot") as? String ?? ""
        let path = (raw as NSString).expandingTildeInPath
        if bundledPython != nil, !path.isEmpty {
            let fm = FileManager.default
            try? fm.createDirectory(atPath: path, withIntermediateDirectories: true)
            // first run: start from the packaged defaults (no secrets: only where the account service lives)
            let seed = (Bundle.main.resourcePath ?? "") + "/default-config.yaml"
            if !fm.fileExists(atPath: path + "/config.yaml"), fm.fileExists(atPath: seed) { try? fm.copyItem(atPath: seed, toPath: path + "/config.yaml") }
        }
        return path
    }
    static var bundledPython: String? {
        let p = (Bundle.main.resourcePath ?? "") + "/runtime/bin/python3"
        return FileManager.default.isExecutableFile(atPath: p) ? p : nil
    }
    static func python(_ root: String) -> String { bundledPython ?? root + "/.venv/bin/python" }
    static func environment() -> [String: String] {
        var env = ProcessInfo.processInfo.environment
        env["PATH"] = (env["PATH"] ?? "") + ":" + NSHomeDirectory() + "/.npm-global/bin:" + NSHomeDirectory() + "/.local/bin:/opt/homebrew/bin"
        if bundledPython != nil {
            env["PYTHONPATH"] = (Bundle.main.resourcePath ?? "") + "/site"
            env["PYTHONNOUSERSITE"] = "1"
            // Bytecode caches created inside Resources invalidate the app's signature.
            env["PYTHONDONTWRITEBYTECODE"] = "1"
        }
        return env
    }
}

/// The packaged app runs 超级清单's background program itself (a child of this app, so macOS counts what it does as
/// this app's), and starts it again if it stops. A development build uses the launch agent instead.
final class BundledBackground: @unchecked Sendable {
    static let shared = BundledBackground()
    private var process: Process?
    private var stopped = false
    func start() {
        guard let py = Runtime.bundledPython, let exe = Bundle.main.executablePath else { return }
        let root = Runtime.root
        DispatchQueue.global(qos: .utility).async { [self] in
            while !stopped {
                let p = Process()
                p.executableURL = URL(fileURLWithPath: exe)
                p.arguments = ["--background", py, "-u", "-m", "agent_matrix.listen"]
                p.currentDirectoryURL = URL(fileURLWithPath: root)
                p.environment = Runtime.environment()
                let log = FileManager.default.createFile(atPath: root + "/listen.log", contents: nil) ? FileHandle(forWritingAtPath: root + "/listen.log") : nil
                p.standardOutput = log ?? FileHandle.nullDevice; p.standardError = log ?? FileHandle.nullDevice
                process = p
                do { try p.run() } catch { Thread.sleep(forTimeInterval: 10); continue }
                p.waitUntilExit()
                if stopped { break }
                Thread.sleep(forTimeInterval: 5)
            }
        }
    }
    func stop() { stopped = true; process?.terminate() }
}

/// Alerts: a macOS notification when the system allows this app to send one; otherwise (an app without a
/// developer signature is often never registered) 小清 shows its own banner, which always works.
final class Notifier: NSObject, UNUserNotificationCenterDelegate, @unchecked Sendable {
    static let shared = Notifier()
    let root = Runtime.root
    private var allowed = false

    func setup() {
        let center = UNUserNotificationCenter.current()
        center.delegate = self
        center.requestAuthorization(options: [.alert, .sound]) { _, _ in
            center.getNotificationSettings { s in
                self.allowed = s.authorizationStatus == .authorized || s.authorizationStatus == .provisional
            }
        }
    }

    @MainActor func post(_ title: String, _ body: String, item: Int?) {
        if allowed {
            let content = UNMutableNotificationContent()
            content.title = title; content.body = body; content.sound = .default
            content.userInfo = ["n": item ?? -1]
            UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: UUID().uuidString, content: content, trigger: nil))
        } else {
            Banner.shared.show(title: title, text: body, item: item, root: root)
        }
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse,
                                withCompletionHandler done: @escaping () -> Void) {
        let root = self.root, n = response.notification.request.content.userInfo["n"] as? Int ?? -1
        Task { @MainActor in CenterWindow.shared.show(root, item: n >= 0 ? n : nil) }
        done()
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification,
                                withCompletionHandler done: @escaping (UNNotificationPresentationOptions) -> Void) {
        done([.banner, .sound])
    }
}

/// Native macOS translucent vibrancy view backed by NSVisualEffectView.
struct VisualEffectBlur: NSViewRepresentable {
    var material: NSVisualEffectView.Material = .popover
    var blendingMode: NSVisualEffectView.BlendingMode = .behindWindow
    var emphasized: Bool = true

    func makeNSView(context: Context) -> NSVisualEffectView {
        let view = NSVisualEffectView()
        view.material = material
        view.blendingMode = blendingMode
        view.state = .active
        view.isEmphasized = emphasized
        return view
    }

    func updateNSView(_ view: NSVisualEffectView, context: Context) {
        view.material = material
        view.blendingMode = blendingMode
        view.state = .active
        view.isEmphasized = emphasized
    }
}

@MainActor
final class BannerItemState: ObservableObject {
    @Published var hovering = false
    @Published var dragOffsetX: CGFloat = 0
}

/// 小清's own notification: a small card at the top right, with a sound; click opens the item.
/// Apple-native Sonoma / Sequoia style desktop notification banner.
/// Uses real NSVisualEffectView vibrancy, continuous 16pt corners, top-left overhanging hover close button,
/// hover-to-pause auto-dismiss, right-swipe dismissal, and per-display stack management.
@MainActor
final class Banner {
    static let shared = Banner()

    private struct Entry {
        let id: UUID
        let panel: NSPanel
        let screen: NSScreen
        let state: BannerItemState
        let height: CGFloat
        var dismissTask: Task<Void, Never>?
        var dismissing = false
    }

    private var entries: [Entry] = []
    private let cardWidth: CGFloat = 344
    private let insetTop: CGFloat = 14
    private let insetLeading: CGFloat = 16
    private let insetTrailing: CGFloat = 18
    private let insetBottom: CGFloat = 20
    private let screenMarginRight: CGFloat = 14
    private let screenMarginTop: CGFloat = 12
    private let stackGap: CGFloat = 10
    private let maxVisible = 3

    func show(title: String, text: String, item: Int?, root: String) {
        // Show on the display the owner is looking at (where the pointer is).
        let mouse = NSEvent.mouseLocation
        guard let screen = NSScreen.screens.first(where: { NSMouseInRect(mouse, $0.frame, false) }) ?? NSScreen.main else { return }

        // Keep at most 3 visible banners on this display by dismissing the oldest.
        let onScreen = entries.filter { !$0.dismissing && $0.screen == screen }
        if onScreen.count >= maxVisible, let oldest = onScreen.first {
            dismiss(id: oldest.id)
        }

        let id = UUID()
        let state = BannerItemState()
        let close: () -> Void = { [weak self] in self?.dismiss(id: id) }
        let hoverChanged: (Bool) -> Void = { [weak self] hovering in self?.handleHover(id: id, hovering: hovering) }

        let view = BannerView(
            title: title,
            text: text,
            cardWidth: cardWidth,
            insetTop: insetTop,
            insetLeading: insetLeading,
            insetTrailing: insetTrailing,
            insetBottom: insetBottom,
            state: state,
            open: { CenterWindow.shared.show(root, item: item); close() },
            close: close,
            onHoverChanged: hoverChanged
        )
        let hosting = NSHostingView(rootView: view)
        let measured = hosting.fittingSize
        let cardHeight = max(68, min(98, measured.height - insetTop - insetBottom))
        let panelSize = NSSize(
            width: cardWidth + insetLeading + insetTrailing,
            height: cardHeight + insetTop + insetBottom
        )

        let panel = NSPanel(
            contentRect: NSRect(origin: .zero, size: panelSize),
            styleMask: [.nonactivatingPanel, .borderless],
            backing: .buffered,
            defer: false
        )
        panel.level = .statusBar
        panel.isFloatingPanel = true
        panel.hidesOnDeactivate = false
        panel.backgroundColor = .clear
        panel.isOpaque = false
        panel.hasShadow = false   // SwiftUI renders crisp native shadow on the card inside the padded panel
        panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary]
        hosting.frame = NSRect(origin: .zero, size: panelSize)
        panel.contentView = hosting

        var entry = Entry(id: id, panel: panel, screen: screen, state: state, height: cardHeight)
        entry.dismissTask = scheduleDismiss(id: id, after: 8.5)
        entries.append(entry)

        let target = targetOrigin(for: id, on: screen)
        panel.setFrameOrigin(NSPoint(x: target.x + 36, y: target.y))
        panel.alphaValue = 0
        panel.orderFrontRegardless()

        NSAnimationContext.runAnimationGroup { ctx in
            ctx.duration = 0.28
            ctx.timingFunction = CAMediaTimingFunction(controlPoints: 0.22, 1.0, 0.36, 1.0)
            panel.animator().setFrameOrigin(target)
            panel.animator().alphaValue = 1
        }
        reposition(on: screen, excluding: id, animated: true)

        (NSSound(named: "Tink") ?? NSSound(named: "Pop"))?.play()
    }

    private func scheduleDismiss(id: UUID, after seconds: Double) -> Task<Void, Never> {
        Task { @MainActor [weak self] in
            try? await Task.sleep(for: .seconds(seconds))
            guard let self, let entry = self.entries.first(where: { $0.id == id }), !entry.dismissing else { return }
            if !entry.state.hovering {
                self.dismiss(id: id)
            }
        }
    }

    private func handleHover(id: UUID, hovering: Bool) {
        guard let idx = entries.firstIndex(where: { $0.id == id }), !entries[idx].dismissing else { return }
        entries[idx].dismissTask?.cancel()
        entries[idx].dismissTask = hovering ? nil : scheduleDismiss(id: id, after: 2.4)
    }

    private func dismiss(id: UUID) {
        guard let idx = entries.firstIndex(where: { $0.id == id }), !entries[idx].dismissing else { return }
        entries[idx].dismissing = true
        entries[idx].dismissTask?.cancel()
        let panel = entries[idx].panel
        let endOrigin = NSPoint(x: panel.frame.origin.x + 32, y: panel.frame.origin.y)

        NSAnimationContext.runAnimationGroup({ ctx in
            ctx.duration = 0.20
            ctx.timingFunction = CAMediaTimingFunction(name: .easeIn)
            panel.animator().setFrameOrigin(endOrigin)
            panel.animator().alphaValue = 0
        }, completionHandler: { [weak self] in
            Task { @MainActor in
                panel.orderOut(nil)
                let targetScreen = self?.entries.first(where: { $0.id == id })?.screen
                self?.entries.removeAll { $0.id == id }
                if let targetScreen {
                    self?.reposition(on: targetScreen, excluding: nil, animated: true)
                }
            }
        })
    }

    private func targetOrigin(for id: UUID, on screen: NSScreen) -> NSPoint {
        let area = screen.visibleFrame
        let active = entries.filter { !$0.dismissing && $0.screen == screen }
        var topCursor = area.maxY - screenMarginTop
        for entry in active {
            let panelY = topCursor - entry.height - insetBottom
            if entry.id == id {
                let panelX = area.maxX - screenMarginRight - cardWidth - insetLeading
                return NSPoint(x: panelX, y: panelY)
            }
            topCursor -= entry.height + stackGap
        }
        return NSPoint(
            x: area.maxX - screenMarginRight - cardWidth - insetLeading,
            y: area.maxY - screenMarginTop - 76 - insetBottom
        )
    }

    private func reposition(on screen: NSScreen, excluding: UUID?, animated: Bool) {
        let active = entries.filter { !$0.dismissing && $0.screen == screen }
        for entry in active where entry.id != excluding {
            let dest = targetOrigin(for: entry.id, on: screen)
            if animated {
                NSAnimationContext.runAnimationGroup { ctx in
                    ctx.duration = 0.22
                    ctx.timingFunction = CAMediaTimingFunction(controlPoints: 0.22, 1.0, 0.36, 1.0)
                    entry.panel.animator().setFrameOrigin(dest)
                }
            } else {
                entry.panel.setFrameOrigin(dest)
            }
        }
    }
}

struct BannerView: View {
    let title: String
    let text: String
    let cardWidth: CGFloat
    let insetTop: CGFloat
    let insetLeading: CGFloat
    let insetTrailing: CGFloat
    let insetBottom: CGFloat
    @ObservedObject var state: BannerItemState
    let open: () -> Void
    let close: () -> Void
    let onHoverChanged: (Bool) -> Void

    @Environment(\.colorScheme) private var colorScheme

    var body: some View {
        let shape = RoundedRectangle(cornerRadius: 16, style: .continuous)
        let borderColor = colorScheme == .dark ? Color.white.opacity(0.18) : Color.black.opacity(0.10)
        let highlightTop = colorScheme == .dark ? Color.white.opacity(0.20) : Color.white.opacity(0.55)

        HStack(alignment: .center, spacing: 11) {
            Image(nsImage: NSApp.applicationIconImage)
                .resizable()
                .interpolation(.high)
                .frame(width: 36, height: 36)
                .clipShape(RoundedRectangle(cornerRadius: 8.5, style: .continuous))
                .shadow(color: .black.opacity(0.14), radius: 2, x: 0, y: 1)

            VStack(alignment: .leading, spacing: 2.5) {
                HStack(alignment: .firstTextBaseline, spacing: 6) {
                    Text(title)
                        .font(.system(size: 13, weight: .semibold))
                        .foregroundStyle(.primary)
                        .lineLimit(1)
                    Spacer(minLength: 4)
                    Text("现在")
                        .font(.system(size: 11))
                        .foregroundStyle(.secondary)
                }
                if !text.isEmpty {
                    Text(text)
                        .font(.system(size: 12.5))
                        .foregroundStyle(.primary.opacity(0.84))
                        .lineLimit(2)
                        .lineSpacing(1.5)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
        }
        .padding(.horizontal, 13)
        .padding(.vertical, 12)
        .frame(width: cardWidth, alignment: .leading)
        .background(
            VisualEffectBlur(material: .popover, blendingMode: .behindWindow, emphasized: true)
                .clipShape(shape)
        )
        .overlay(
            shape.strokeBorder(
                LinearGradient(colors: [highlightTop, Color.clear], startPoint: .top, endPoint: .bottom),
                lineWidth: 0.75
            )
        )
        .overlay(shape.strokeBorder(borderColor, lineWidth: 0.5))
        .shadow(color: .black.opacity(colorScheme == .dark ? 0.42 : 0.18), radius: 14, x: 0, y: 6)
        .shadow(color: .black.opacity(colorScheme == .dark ? 0.20 : 0.07), radius: 2, x: 0, y: 1)
        .overlay(alignment: .topLeading) {
            Button(action: close) {
                Image(systemName: "xmark")
                    .font(.system(size: 9.5, weight: .bold))
                    .foregroundStyle(.secondary)
                    .frame(width: 22, height: 22)
                    .background(
                        VisualEffectBlur(material: .hudWindow, blendingMode: .behindWindow, emphasized: true)
                            .clipShape(Circle())
                    )
                    .overlay(Circle().strokeBorder(borderColor, lineWidth: 0.5))
                    .shadow(color: .black.opacity(0.18), radius: 4, x: 0, y: 1.5)
            }
            .buttonStyle(.plain)
            .offset(x: -7, y: -7)
            .opacity(state.hovering ? 1 : 0)
            .scaleEffect(state.hovering ? 1 : 0.82)
            .allowsHitTesting(state.hovering)
            .animation(.easeOut(duration: 0.14), value: state.hovering)
            .help("关闭通知")
        }
        .offset(x: state.dragOffsetX)
        .contentShape(Rectangle())
        .onTapGesture(perform: open)
        .gesture(
            DragGesture(minimumDistance: 12)
                .onChanged { value in
                    if value.translation.width > 0 {
                        state.dragOffsetX = value.translation.width
                    }
                }
                .onEnded { value in
                    if value.translation.width > 64 || value.predictedEndTranslation.width > 120 {
                        close()
                    } else {
                        withAnimation(.spring(response: 0.26, dampingFraction: 0.82)) {
                            state.dragOffsetX = 0
                        }
                    }
                }
        )
        .padding(.top, insetTop)
        .padding(.leading, insetLeading)
        .padding(.trailing, insetTrailing)
        .padding(.bottom, insetBottom)
        .onHover { inside in
            state.hovering = inside
            onHoverChanged(inside)
        }
    }
}

struct News: Identifiable { let id: Int; let title: String; let body: String; let n: Int?; let time: String; let read: Bool }

struct Item: Identifiable { let id = UUID(); let n: Int; let label: String; let tone: String; let title: String; let note: String; let who: String; let due: String; let reply: String; let url: String?; let cmd: String?; let cmdLabel: String }

/// Numbers may arrive as 16 or "16"; never fall back to 0 silently.
func number(_ v: Any?) -> Int { if let i = v as? Int { return i }; if let s = v as? String, let i = Int(s) { return i }; return -1 }
struct Line: Identifiable { let id = UUID(); let time: String; let kind: String; let title: String; let ok: Bool }
struct Problem: Identifiable { let id = UUID(); let level: String; let title: String; let what: String; let done: String; let you: String; let action: String?; let urls: [String] }

@MainActor
final class Monitor: ObservableObject {
    @Published var level = "unknown"
    @Published var headline = "读取中…"
    @Published var summary = ""
    @Published var unread = 0
    // what the one-glance menu shows (主动层)
    @Published var focusTotal = 0
    @Published var focusDetail = ""
    @Published var aiLine = "读取中…"
    @Published var aiBusy = false
    @Published var quietLine = ""
    @Published var recent: [News] = []
    // The AI employee: what it is doing now, what is queued, how the last one ended.
    @Published var workerState = "idle"
    @Published var workerHead = ""
    @Published var workerStep = ""
    @Published var workerQueue = ""
    @Published var workerLast = ""
    @Published var need: [Item] = []
    @Published var moving: [Item] = []
    @Published var backlog = 0
    @Published var done: [Item] = []
    @Published var timeline: [Line] = []
    @Published var problems: [Problem] = []
    @Published var updated = ""
    @Published var busy = ""
    /// A permission the background lost (完全磁盘访问 / 后台运行 / 通知), with the settings page that fixes it.
    @Published var permLine = ""
    @Published var permKey = ""
    var boardURL: String?
    var pagePath: String?
    let root: String
    private var lastSeen: Int
    private var lastRestart = Date.distantPast
    private var timer: Timer?
    private var refreshing = false
    private var restarting = false

    init() {
        root = Runtime.root
        lastSeen = UserDefaults.standard.integer(forKey: "lastSeenEvent")
        Notifier.shared.setup()
        PermissionCheck.shared.listen { [weak self] r in
            guard let self else { return }
            if r.background == "off" { self.permLine = "后台没在运行：" + (r.backgroundDetail.isEmpty ? "后台任务被关掉了" : r.backgroundDetail); self.permKey = "background" }
            else if r.folderProblem { self.permLine = "后台读不到你的文件夹，多半是完全磁盘访问失效"; self.permKey = "fda" }
            else if r.notify == "denied" { self.permLine = "超级清单的通知被关掉了，有事不会弹提醒"; self.permKey = "notify" }
            else { self.permLine = ""; self.permKey = "" }
        }
        refresh()
        timer = Timer.scheduledTimer(withTimeInterval: 15, repeats: true) { _ in Task { @MainActor in self.refresh() } }
    }

    nonisolated static func python(_ root: String, _ args: [String]) -> Data? {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: Runtime.python(root))
        p.arguments = ["-m"] + args
        p.currentDirectoryURL = URL(fileURLWithPath: root)
        p.environment = Runtime.environment()
        let out = Pipe(); p.standardOutput = out; p.standardError = FileHandle.nullDevice
        do { try p.run() } catch { return nil }
        let timeout = DispatchWorkItem { if p.isRunning { p.terminate() } }
        DispatchQueue.global(qos: .utility).asyncAfter(deadline: .now() + 30, execute: timeout)
        defer { timeout.cancel() }
        let data = out.fileHandleForReading.readDataToEndOfFile()
        p.waitUntilExit()
        return data
    }

    func refresh() {
        guard !refreshing else { return }
        refreshing = true
        let root = self.root
        Task.detached {
            let data = Monitor.python(root, ["agent_matrix.monitor", "--json", "--write-html"])
            await MainActor.run { self.refreshing = false; self.apply(data) }
        }
    }

    private func items(_ raw: Any?) -> [Item] {
        (raw as? [[String: Any]] ?? []).map {
            Item(n: number($0["n"]), label: $0["label"] as? String ?? "", tone: $0["tone"] as? String ?? "gray",
                 title: $0["title"] as? String ?? "", note: $0["note"] as? String ?? "", who: $0["who"] as? String ?? "",
                 due: $0["due"] as? String ?? "", reply: $0["reply"] as? String ?? "", url: $0["url"] as? String,
                 cmd: $0["cmd"] as? String, cmdLabel: $0["cmd_label"] as? String ?? "完成")
        }
    }

    private func apply(_ data: Data?) {
        guard let data, let s = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            level = "error"; headline = "状态获取失败"; summary = "监控服务未返回结果，请点击 ⋯ → 重启监听"; return
        }
        level = s["level"] as? String ?? "unknown"
        headline = s["headline"] as? String ?? ""
        summary = s["summary"] as? String ?? ""
        unread = s["unread"] as? Int ?? 0
        updated = String((s["generated_at"] as? String ?? "").dropFirst(11).prefix(5))
        boardURL = s["board_url"] as? String
        pagePath = s["page"] as? String
        need = items(s["need_you"]); moving = items(s["in_progress"]); done = items(s["done_recent"])
        let w = s["worker"] as? [String: Any] ?? [:]
        workerState = w["state"] as? String ?? "idle"
        let wn = number(w["n"]), wt = w["title"] as? String ?? "", step = w["step"] as? String ?? ""
        switch workerState {
        case "working":
            workerHead = "处理中 #\(wn) \(wt)"
            workerStep = "\(step) · 已 \(w["minutes"] as? Int ?? 0) 分钟"
        case "extracting": workerHead = "正在\(step)"; workerStep = wt
        case "checking": workerHead = "正在检查待办事项"; workerStep = ""
        case "error": workerHead = "状态获取失败"; workerStep = ""
        default: workerHead = "空闲，收到新事项将自动开始"; workerStep = ""
        }
        let q = (w["queue"] as? [[String: Any]] ?? []).map { "#\(number($0["n"])) \($0["title"] as? String ?? "")" }
        workerQueue = q.isEmpty ? "" : "排队：" + q.prefix(4).joined(separator: "、") + (q.count > 4 ? " 等 \(q.count) 件" : "")
        if let l = w["last"] as? [String: Any] {
            workerLast = "上一件 \(l["time"] as? String ?? "")：#\(number(l["n"])) \(l["outcome"] as? String ?? "") · \(l["text"] as? String ?? "")"
        } else { workerLast = "" }
        backlog = s["backlog_count"] as? Int ?? 0
        timeline = (s["timeline"] as? [[String: Any]] ?? []).map {
            Line(time: $0["time"] as? String ?? "", kind: $0["kind"] as? String ?? "", title: $0["title"] as? String ?? "", ok: $0["ok"] as? Bool ?? true)
        }
        problems = (s["issues"] as? [[String: Any]] ?? []).map {
            Problem(level: $0["level"] as? String ?? "", title: $0["title"] as? String ?? "", what: $0["what"] as? String ?? "",
                    done: $0["done"] as? String ?? "", you: $0["you"] as? String ?? "", action: ($0["action"] as? [String: Any])?["kind"] as? String,
                    urls: ($0["action"] as? [String: Any])?["urls"] as? [String] ?? [])
        }
        // Self-repair: a stopped listener is restarted without asking (at most every 5 minutes).
        if (s["auto_restart_listener"] as? Bool ?? false) && Date().timeIntervalSince(lastRestart) > 300 {
            lastRestart = Date(); restartListener(quiet: true)
        }
        let f = s["focus"] as? [String: Any] ?? [:]
        focusTotal = f["total"] as? Int ?? need.count
        focusDetail = [("待验收", f["review"]), ("待答复", f["ask"]), ("待分配", f["decide"]), ("其他", f["other"])]
            .compactMap { label, v in (v as? Int ?? 0) > 0 ? "\(label) \(v as? Int ?? 0)" : nil }.joined(separator: " · ")
        let ai = s["ai"] as? [String: Any] ?? [:]
        aiLine = ai["line"] as? String ?? ""; aiBusy = ai["busy"] as? Bool ?? false
        recent = (s["recent"] as? [[String: Any]] ?? []).map {
            News(id: $0["id"] as? Int ?? 0, title: $0["title"] as? String ?? "", body: $0["body"] as? String ?? "",
                 n: $0["n"] as? Int, time: $0["time"] as? String ?? "", read: $0["read"] as? Bool ?? true)
        }
        let a = s["alerts"] as? [String: Any] ?? [:]
        quietLine = (a["quiet"] as? Bool ?? false) ? "\(a["why"] as? String ?? "会议进行中")，提醒已暂存，散会后统一推送" : ""
        notifyAlerts(a)
    }

    /// Interrupt only for what the 主动层 marked important, never twice, and not while the owner is in a meeting.
    private func notifyAlerts(_ a: [String: Any]) {
        let items = (a["items"] as? [[String: Any]] ?? []).sorted { ($0["id"] as? Int ?? 0) < ($1["id"] as? Int ?? 0) }
        let newest = items.last?["id"] as? Int ?? 0
        var seen = UserDefaults.standard.integer(forKey: "lastAlertId")
        if seen == 0 { UserDefaults.standard.set(max(newest, 1), forKey: "lastAlertId"); return }  // first run: no flood of old news
        if a["quiet"] as? Bool ?? false { return }  // in a meeting: they wait, nothing is lost
        let fresh = items.filter { ($0["id"] as? Int ?? 0) > seen }
        if fresh.count == 1, let x = fresh.first {
            Notifier.shared.post(x["title"] as? String ?? "超级清单", x["body"] as? String ?? "", item: x["n"] as? Int)
        } else if fresh.count > 1 {
            let names = ["done": "%d 项交付待验收", "blocked": "%d 项任务待答复", "new": "%d 项新事项提醒", "updated": "%d 项事项背景更新",
                         "pending": "%d 项等待条件已达成", "recall": "%d 个历史话题再次出现", "system": "%d 条待处理系统提醒"]
            var counts: [String: Int] = [:]
            for x in fresh { counts[x["kind"] as? String ?? "", default: 0] += 1 }
            let parts = ["blocked", "done", "new", "updated", "pending", "recall", "system"].compactMap { k in
                counts[k].map { String(format: names[k] ?? "%d 条", $0) } }
            Notifier.shared.post("超级清单 · \(fresh.count) 条新动态", parts.joined(separator: "；"), item: 0)
        }
        if let last = fresh.last?["id"] as? Int { seen = last; UserDefaults.standard.set(seen, forKey: "lastAlertId") }
    }

    func run(_ label: String, _ args: [String]) {
        busy = label
        let root = self.root
        Task.detached {
            let data = Monitor.python(root, args)
            // Show what happened (e.g. "#1 → 完成 ✓，交付文件没找到…") for a few seconds.
            let said = String(data: data ?? Data(), encoding: .utf8)?
                .split(separator: "\n").first.map(String.init) ?? ""
            await MainActor.run {
                self.busy = said.hasPrefix("{") ? "" : said
                self.refresh()
            }
            try? await Task.sleep(for: .seconds(10))
            await MainActor.run { if self.busy == said { self.busy = "" } }
        }
    }

    func restartListener(quiet: Bool = false) {
        guard !restarting else { return }
        restarting = true
        if !quiet { busy = "正在重启监听…" }
        Task.detached {
            let p = Process()
            p.executableURL = URL(fileURLWithPath: "/bin/launchctl")
            p.arguments = ["kickstart", "-k", "gui/\(getuid())/com.agent-matrix.listen"]
            do { try p.run(); p.waitUntilExit() } catch {}
            await MainActor.run { self.restarting = false; self.busy = ""; self.refresh() }
        }
    }

    func open(_ s: String?) { if let s, let u = URL(string: s) { NSWorkspace.shared.open(u) } }
    func perform(_ p: Problem) {
        switch p.action {
        case "restart_listener": restartListener()
        case "subscribe": p.urls.forEach { open($0) }  // links come from the local listener, never from the code
        default: break
        }
    }

    var symbol: String { level == "error" || ["fda", "background"].contains(permKey) ? "exclamationmark.triangle" : "waveform.path.ecg" }
}

func toneColor(_ t: String) -> Color {
    switch t { case "red": return .red; case "orange": return .orange; case "purple": return .purple; case "blue": return .blue; default: return .gray }
}

struct Badge: View {
    let text: String; let tone: String
    var body: some View {
        Text(text).font(.system(size: 10, weight: .semibold)).foregroundStyle(.white)
            .padding(.horizontal, 6).padding(.vertical, 2)
            .background(toneColor(tone), in: Capsule())
    }
}

struct Row: View {
    let item: Item; let m: Monitor
    var body: some View {
        HStack(alignment: .top, spacing: 8) {
            Badge(text: item.label, tone: item.tone).frame(width: 64, alignment: .leading)
            VStack(alignment: .leading, spacing: 1) {
                Text(item.n >= 0 ? "#\(item.n) \(item.title)" : item.title).font(.system(size: 12, weight: .medium)).lineLimit(1)
                let meta = [item.note, item.due].filter { !$0.isEmpty }.joined(separator: " · ")
                if !meta.isEmpty { Text(meta).font(.system(size: 11)).foregroundStyle(.secondary).lineLimit(1) }
                if !item.reply.isEmpty { Text("回复：\(item.reply)").font(.system(size: 10)).foregroundStyle(.tertiary).lineLimit(1) }
            }
            Spacer(minLength: 4)
            if let u = item.url { Button("打开") { m.open(u) }.buttonStyle(.link).font(.system(size: 11)) }
            if let c = item.cmd {
                // Same as replying "16 过" / "1 完成": written to the table, read back, then confirmed on Feishu.
                Button("✓ " + item.cmdLabel) { m.run("处理中…", ["agent_matrix.reply", "--text", c]) }
                    .controlSize(.mini)
            }
        }
    }
}

struct Section<Content: View>: View {
    let title: String; @ViewBuilder let content: Content
    var body: some View {
        VStack(alignment: .leading, spacing: 7) {
            Text(title).font(.system(size: 11, weight: .semibold)).foregroundStyle(.secondary)
            content
        }
    }
}

struct Panel: View {
    @ObservedObject var m: Monitor
    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Button { CenterWindow.shared.show(m.root) } label: {
                VStack(alignment: .leading, spacing: 4) {
                    HStack(alignment: .firstTextBaseline) {
                        Text(m.focusTotal > 0 ? "\(m.focusTotal) 项待处理" : "当前无待处理事项 ✓").font(.system(size: 20, weight: .bold))
                        Spacer()
                        Text("打开超级清单 →").font(.system(size: 12, weight: .semibold)).foregroundStyle(Color.accentColor)
                    }
                    if m.focusTotal > 0 { Text(m.focusDetail).font(.system(size: 12)).foregroundStyle(.secondary) }
                }
                .padding(12).frame(maxWidth: .infinity, alignment: .leading)
                .background(RoundedRectangle(cornerRadius: 10).fill(Color.accentColor.opacity(0.10)))
                .contentShape(Rectangle())
            }.buttonStyle(.plain)

            HStack(spacing: 6) {
                Circle().fill(m.aiBusy ? Color.blue : Color.green).frame(width: 7, height: 7)
                Text(m.aiLine).font(.system(size: 12)).lineLimit(1)
            }
            if !m.quietLine.isEmpty { Text(m.quietLine).font(.system(size: 11)).foregroundStyle(.secondary).lineLimit(2) }

            if !m.recent.isEmpty {
                VStack(alignment: .leading, spacing: 8) {
                    Text("最新").font(.system(size: 11, weight: .semibold)).foregroundStyle(.secondary)
                    ForEach(m.recent) { x in
                        Button { CenterWindow.shared.show(m.root, item: x.n) } label: {
                            HStack(alignment: .top, spacing: 8) {
                                Text(x.time).font(.system(size: 11).monospacedDigit()).foregroundStyle(.secondary)
                                VStack(alignment: .leading, spacing: 1) {
                                    Text(x.title).font(.system(size: 12, weight: x.read ? .regular : .semibold)).lineLimit(1)
                                    Text(x.body).font(.system(size: 11)).foregroundStyle(.secondary).lineLimit(1)
                                }
                                Spacer(minLength: 0)
                                if !x.read { Circle().fill(Color.accentColor).frame(width: 6, height: 6).padding(.top, 5) }
                            }.contentShape(Rectangle())
                        }.buttonStyle(.plain)
                    }
                }
            }

            ForEach(m.problems.filter { $0.level == "error" }) { p in
                HStack {
                    Text("⚠︎ " + p.title).font(.system(size: 12, weight: .semibold)).foregroundStyle(.red).lineLimit(2)
                    Spacer()
                    if p.action == "restart_listener" { Button("修复") { m.perform(p) }.controlSize(.small) }
                }
            }
            if !m.permLine.isEmpty {
                HStack {
                    Text("⚠︎ " + m.permLine).font(.system(size: 12, weight: .semibold)).foregroundStyle(.red).lineLimit(2)
                    Spacer()
                    Button("打开设置") { PermissionCheck.open(m.permKey) }.controlSize(.small)
                }
            }
            if !m.busy.isEmpty { Text(m.busy).font(.system(size: 11)).foregroundStyle(Color.accentColor).lineLimit(2) }

            HStack {
                Spacer()
                Menu {
                    Button("立即检查一次") { m.run("检查中…", ["agent_matrix.reply", "poll"]) }
                    Button("重启监听") { m.restartListener() }
                    Divider()
                    Button("退出超级清单") { NSApp.terminate(nil) }
                } label: { Image(systemName: "ellipsis.circle") }
                .menuStyle(.borderlessButton).fixedSize()
            }
        }
        .padding(14)
        .frame(width: 320)
    }
}

/// Opening 超级清单 again (Spotlight, Launchpad, Dock) while it runs in the menu bar shows the main window.
final class AppDelegate: NSObject, NSApplicationDelegate {
    func applicationDidFinishLaunching(_ notification: Notification) {
        CenterWindow.shared.show(Notifier.shared.root)
        Task { @MainActor in
            await chooseLegacyAccountService()
            BundledBackground.shared.start()
            CenterWindow.shared.startClient()
        }
    }
    @MainActor private func chooseLegacyAccountService() async {
        guard Runtime.bundledPython != nil, let resources = Bundle.main.resourceURL,
              let seed = try? String(contentsOf: resources.appendingPathComponent("default-config.yaml"), encoding: .utf8),
              seed.trimmingCharacters(in: .whitespacesAndNewlines) == "{}" else { return }
        let root = Runtime.root
        let preference = "keepLegacyAccountService." + root
        guard !UserDefaults.standard.bool(forKey: preference),
              let result = await Task.detached(operation: { Monitor.python(root, ["agent_matrix.legacy_account"]) }).value,
              String(decoding: result, as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines) == "choose" else { return }
        let alert = NSAlert()
        alert.messageText = "选择账号服务"
        alert.informativeText = "上一版使用本机账号服务。使用邮箱登录正式账号，请切换到云端。"
        alert.addButton(withTitle: "使用云端账号服务")
        alert.addButton(withTitle: "保留本机服务")
        if alert.runModal() == .alertFirstButtonReturn {
            let result = Monitor.python(root, ["agent_matrix.legacy_account", "apply"]) ?? Data()
            if String(decoding: result, as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines) != "updated" {
                let failure = NSAlert()
                failure.messageText = "设置已变化或无法保存，请重新打开超级清单再试。"
                failure.runModal()
            }
        } else {
            UserDefaults.standard.set(true, forKey: preference)
        }
    }
    func applicationWillTerminate(_ notification: Notification) { BundledBackground.shared.stop() }
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        let root = Notifier.shared.root
        Task { @MainActor in CenterWindow.shared.show(root) }
        return true
    }
}

/// 超级清单's background program runs as a child of 超级清单.app (`--background <python> -u -m agent_matrix.listen`), so macOS
/// counts what it does as 超级清单's: the owner allows 超级清单 once (完全磁盘访问权限, to read WeChat), not some Python.
enum Background {
    static var child: pid_t = 0

    static func run(_ argv: [String]) -> Int32 {
        guard let path = argv.first else { return 64 }
        setenv("XIAOBO_APP", Bundle.main.bundlePath, 1)   // the background program names 超级清单.app when it asks for permission
        var cargs: [UnsafeMutablePointer<CChar>?] = argv.map { strdup($0) }
        cargs.append(nil)
        defer { cargs.forEach { free($0) } }
        var pid: pid_t = 0
        let rc = posix_spawn(&pid, path, nil, nil, cargs, environ)
        if rc != 0 {
            fputs("超级清单后台服务启动失败：\(String(cString: strerror(rc)))\n", stderr)
            return 1
        }
        child = pid
        for sig in [SIGTERM, SIGINT, SIGHUP] {   // stopping 小清's background stops the program it runs
            signal(sig) { s in if Background.child > 0 { kill(Background.child, s) } }
        }
        var status: Int32 = 0
        while waitpid(pid, &status, 0) == -1 && errno == EINTR {}
        return (status & 0x7f) == 0 ? (status >> 8) & 0xff : 128 + (status & 0x7f)
    }
}

@main
enum Entry {
    static func main() {
        let args = CommandLine.arguments
        if args.count > 1, args[1] == "--probe" {   // a read of the background's folders, in the background's context
            exit(Probe.run(Array(args.dropFirst(2))))
        }
        if let i = args.firstIndex(of: "--background"), i + 1 < args.count {
            exit(Background.run(Array(args[(i + 1)...])))
        }
        AgentMatrixMonitorApp.main()
    }
}

struct AgentMatrixMonitorApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var delegate
    @StateObject private var monitor = Monitor()
    var body: some Scene {
        MenuBarExtra {
            Panel(m: monitor)
        } label: {
            HStack(spacing: 3) {
                Image(systemName: monitor.symbol)
                if monitor.focusTotal > 0 { Text("\(monitor.focusTotal)") }
            }
        }
        .menuBarExtraStyle(.window)
        .commands {
            CommandGroup(after: .newItem) {
                Button("刷新超级清单") { CenterWindow.shared.reload() }
                    .keyboardShortcut("r", modifiers: .command)
            }
        }
    }
}
