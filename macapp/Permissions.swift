// 系统权限自查（Mac 外壳这一侧）。外壳不读受保护的文件夹，也就不会被系统挂起；它在后台同样的进程上下文里跑一个很小的
// 探针（开发版：经「超级清单后台」启动器临时起一个 launchd 任务；打包版：本 App 自己的子进程，和后台一样），每个路径都有
// 超时：读不回来就是「挂起」——今晚那种情况，Python 连初始化都完成不了。再查通知授权和后台任务（登录项）有没有被关。
// 结果写进 ~/Library/Application Support/Superlist/shell-permissions.json（后台读），并直接交给页面（window.shellPermissions）。
import Foundation
import AppKit
import ServiceManagement
import UserNotifications

/// `AgentMatrixMonitor --probe <输出文件> <每项秒数> <路径>…`：逐个读一下，{路径: ok | denied | hang | missing | error}。
enum Probe {
    static func readOne(_ path: String) -> String {
        var isDir: ObjCBool = false
        if !FileManager.default.fileExists(atPath: path, isDirectory: &isDir) { return "missing" }   // stat: never held up
        func failed(_ e: Int32) -> String { e == EINTR ? "hang" : (e == EPERM || e == EACCES) ? "denied" : "error" }
        if isDir.boolValue {
            guard let d = opendir(path) else { return failed(errno) }
            errno = 0
            _ = readdir(d)
            let e = errno
            closedir(d)
            return e == 0 ? "ok" : failed(e)
        }
        let fd = open(path, O_RDONLY)
        if fd < 0 { return failed(errno) }
        var byte: UInt8 = 0
        let n = read(fd, &byte, 1)
        let e = errno
        close(fd)
        return n >= 0 ? "ok" : failed(e)
    }

    static func run(_ args: [String]) -> Int32 {
        guard args.count >= 2, let each = Double(args[1]) else { return 64 }
        let out = args[0], paths = Array(args.dropFirst(2))
        var result: [String: String] = [:]
        let lock = NSLock()
        for p in paths {
            let done = DispatchSemaphore(value: 0)
            Thread.detachNewThread {
                let r = readOne(p)
                lock.lock(); result[p] = result[p] ?? r; lock.unlock()
                done.signal()
            }
            if done.wait(timeout: .now() + each) == .timedOut { lock.lock(); result[p] = "hang"; lock.unlock() }
        }
        lock.lock(); let copy = result; lock.unlock()
        guard let data = try? JSONSerialization.data(withJSONObject: copy) else { return 1 }
        let tmp = out + ".tmp"
        FileManager.default.createFile(atPath: tmp, contents: data)
        _ = rename(tmp, out)
        return 0
    }
}

/// What the shell found: the probe of the background's folders, notifications, the background task.
struct PermissionReport {
    var probe: [String: String] = [:]
    var notify = "unknown"
    var background = "unknown"
    var backgroundDetail = ""
    var lastExit: Int? = nil
    var checked = false

    var json: [String: Any] {
        var out: [String: Any] = ["at": ISO8601DateFormatter.local.string(from: Date()), "probe": probe, "notify": notify,
                                  "background": background]
        if !backgroundDetail.isEmpty { out["background_detail"] = backgroundDetail }
        if let lastExit { out["last_exit"] = lastExit }
        return out
    }
    var folderProblem: Bool { probe.values.contains { $0 == "hang" || $0 == "denied" } }
    var hung: Bool { probe.values.contains("hang") }
}

extension ISO8601DateFormatter {
    static let local: ISO8601DateFormatter = {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime]
        f.timeZone = .current
        return f
    }()
}

final class PermissionCheck: @unchecked Sendable {
    static let shared = PermissionCheck()
    static let label = "com.agent-matrix.listen"
    static let probeLabel = "com.agent-matrix.probe"
    static let eachSeconds = 3.0
    static let settings = [
        "fda": "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles",
        "notify": "x-apple.systempreferences:com.apple.Notifications-Settings.extension",
        "background": "x-apple.systempreferences:com.apple.LoginItems-Settings.extension",
    ]
    private let queue = DispatchQueue(label: "permission-check", qos: .utility)
    private let lock = NSLock()
    private var running = false, again = false
    private var waiters: [(PermissionReport) -> Void] = []
    private var timer: Timer?
    private(set) var last = PermissionReport()
    private var listeners: [(PermissionReport) -> Void] = []
    /// Called on the main thread with every new report (the window pushes it to the page, the menu shows a line).
    func listen(_ f: @escaping (PermissionReport) -> Void) { DispatchQueue.main.async { self.listeners.append(f) } }

    static var shared_dir: URL {
        URL(fileURLWithPath: NSHomeDirectory()).appendingPathComponent("Library/Application Support/Superlist", isDirectory: true)
    }

    /// The paths the background wrote for the shell to probe (outside any protected place); the data folder's config
    /// when it has not written any yet.
    static func paths(root: String) -> [String] {
        let manifest = shared_dir.appendingPathComponent("permissions.json")
        if let data = try? Data(contentsOf: manifest),
           let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
           let list = obj["paths"] as? [String], !list.isEmpty { return Array(list.prefix(12)) }
        return [root + "/config.yaml"]
    }

    func start(root: String) {
        DispatchQueue.main.async {
            guard self.timer == nil else { return }
            self.timer?.invalidate()
            self.timer = Timer.scheduledTimer(withTimeInterval: 300, repeats: true) { _ in self.check(root: root) }
        }
        queue.asyncAfter(deadline: .now() + 8) { self.check(root: root) }
    }

    /// Look now (the page's 「已开启，检测」, coming back from System Settings, the startup page). done gets the report.
    /// Asked again while looking: one more look follows, so a switch flipped meanwhile is not missed.
    func check(root: String, done: ((PermissionReport) -> Void)? = nil) {
        lock.lock()
        let busy = running
        running = true
        if busy { again = true }
        if let done { waiters.append(done) }
        lock.unlock()
        if !busy { queue.async { self.look(root: root) } }
    }

    private func look(root: String) {
        var r = PermissionReport()
        r.checked = true
        r.probe = Self.probeAsBackground(Self.paths(root: root))
        (r.background, r.backgroundDetail, r.lastExit) = Self.backgroundState()
        r.notify = Self.notificationState()
        Self.save(r)
        lock.lock()
        last = r
        let more = again
        again = false
        let told = more ? [] : waiters
        if !more { waiters = []; running = false }
        lock.unlock()
        DispatchQueue.main.async { self.listeners.forEach { $0(r) }; told.forEach { $0(r) } }
        if more { look(root: root) }
    }

    static func save(_ r: PermissionReport) {
        try? FileManager.default.createDirectory(at: shared_dir, withIntermediateDirectories: true)
        if let data = try? JSONSerialization.data(withJSONObject: r.json, options: [.prettyPrinted]) {
            let tmp = shared_dir.appendingPathComponent("shell-permissions.json.tmp")
            try? data.write(to: tmp)
            _ = rename(tmp.path, shared_dir.appendingPathComponent("shell-permissions.json").path)
        }
    }

    static func notificationState() -> String {
        let done = DispatchSemaphore(value: 0)
        var state = "unknown"
        UNUserNotificationCenter.current().getNotificationSettings { s in
            switch s.authorizationStatus {
            case .authorized: state = "authorized"
            case .provisional, .ephemeral: state = "provisional"
            case .denied: state = "denied"
            case .notDetermined: state = "notDetermined"
            @unknown default: state = "unknown"
            }
            done.signal()
        }
        _ = done.wait(timeout: .now() + 5)
        return state
    }

    @discardableResult
    static func launchctl(_ args: [String], timeout: Double = 10) -> (Int32, String) {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/bin/launchctl")
        p.arguments = args
        let out = Pipe()
        p.standardOutput = out; p.standardError = out
        do { try p.run() } catch { return (-1, "") }
        let timer = DispatchWorkItem { if p.isRunning { p.terminate() } }
        DispatchQueue.global().asyncAfter(deadline: .now() + timeout, execute: timer)
        let data = out.fileHandleForReading.readDataToEndOfFile()
        p.waitUntilExit()
        timer.cancel()
        return (p.terminationStatus, String(decoding: data, as: UTF8.self))
    }

    /// on | off | unknown, why, and the background's last exit code (development build: the launch agent; packaged: the
    /// app's login item).
    static func backgroundState() -> (String, String, Int?) {
        if Runtime.bundledPython != nil {   // packaged: the background runs inside 超级清单, which opens at login
            switch SMAppService.mainApp.status {
            case .enabled: return ("on", "", nil)
            case .requiresApproval: return ("off", "登录项里「超级清单」等你允许", nil)
            case .notRegistered: return ("off", "「超级清单」还没有设成登录时自动打开", nil)
            default: return ("unknown", "", nil)
            }
        }
        let uid = getuid()
        let (_, disabled) = launchctl(["print-disabled", "gui/\(uid)"])
        if disabled.contains("\"\(label)\" => disabled") || disabled.contains("\"\(label)\" => true") {
            return ("off", "登录项里「超级清单后台」被关掉了", nil)
        }
        let (rc, text) = launchctl(["print", "gui/\(uid)/\(label)"])
        if rc != 0 { return ("off", "后台任务没有装上（launchd 里找不到 \(label)）", nil) }
        let lines = text.split(separator: "\n").map { $0.trimmingCharacters(in: .whitespaces) }
        let running = lines.first(where: { $0.hasPrefix("state = ") }) == "state = running"
        var exit: Int? = nil
        if let line = lines.first(where: { $0.hasPrefix("last exit code = ") }) { exit = Int(line.dropFirst("last exit code = ".count)) }
        if !running, let code = exit, code != 0 {   // starts and exits over and over: nothing comes back by itself
            return ("off", "后台任务自己起不来：每次启动都马上退出（最近一次退出码 \(code)）", code)
        }
        return ("on", "", exit)
    }

    /// The executable the background is started with (超级清单后台.app's SuperListBackground), from the launch agent.
    static func launcher() -> String? {
        let plist = URL(fileURLWithPath: NSHomeDirectory()).appendingPathComponent("Library/LaunchAgents/\(label).plist")
        guard let data = try? Data(contentsOf: plist),
              let obj = try? PropertyListSerialization.propertyList(from: data, format: nil) as? [String: Any],
              let args = obj["ProgramArguments"] as? [String], let first = args.first,
              first.hasSuffix("/SuperListBackground"), FileManager.default.isExecutableFile(atPath: first) else { return nil }
        return first
    }

    /// Read the paths the way the background would. A probe that never answers counts every path as hung.
    static func probeAsBackground(_ paths: [String]) -> [String: String] {
        guard let me = Bundle.main.executablePath else { return [:] }
        let dir = shared_dir
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let out = dir.appendingPathComponent("probe-\(getpid()).json").path
        try? FileManager.default.removeItem(atPath: out)
        let args = ["--probe", out, String(eachSeconds)] + paths
        let wait = eachSeconds * Double(paths.count) + 6
        if Runtime.bundledPython != nil {   // packaged: the background is this app's child; so is the probe
            let p = Process()
            p.executableURL = URL(fileURLWithPath: me); p.arguments = args
            p.standardOutput = FileHandle.nullDevice; p.standardError = FileHandle.nullDevice
            do { try p.run() } catch { return [:] }
            let deadline = Date().addingTimeInterval(wait)
            while p.isRunning && Date() < deadline { Thread.sleep(forTimeInterval: 0.2) }
            if p.isRunning { p.terminate() }
        } else {   // development build: a one-off launchd job through the same launcher as the background
            let uid = getuid()
            let job = dir.appendingPathComponent("\(probeLabel).plist")
            var program = [me] + args
            if let launcher = launcher() { program.insert(launcher, at: 0) }
            let plist: [String: Any] = ["Label": probeLabel, "ProgramArguments": program, "RunAtLoad": true,
                                        "StandardOutPath": "/dev/null", "StandardErrorPath": "/dev/null"]
            guard let data = try? PropertyListSerialization.data(fromPropertyList: plist, format: .xml, options: 0),
                  (try? data.write(to: job)) != nil else { return [:] }
            launchctl(["bootout", "gui/\(uid)/\(probeLabel)"], timeout: 5)
            let (rc, _) = launchctl(["bootstrap", "gui/\(uid)", job.path])
            if rc != 0 { return [:] }
            let deadline = Date().addingTimeInterval(wait)
            while !FileManager.default.fileExists(atPath: out) && Date() < deadline { Thread.sleep(forTimeInterval: 0.2) }
            launchctl(["bootout", "gui/\(uid)/\(probeLabel)"], timeout: 5)
            try? FileManager.default.removeItem(at: job)
        }
        defer { try? FileManager.default.removeItem(atPath: out) }
        guard let data = try? Data(contentsOf: URL(fileURLWithPath: out)),
              let found = try? JSONSerialization.jsonObject(with: data) as? [String: String] else {
            return Dictionary(uniqueKeysWithValues: paths.map { ($0, "hang") })   // the probe itself never came back
        }
        return found
    }

    /// Open the settings page for one permission; for 完全磁盘访问 also show the app to switch on in Finder. The packaged
    /// app first asks to become a login item itself (macOS may then want it allowed in 登录项).
    static func open(_ key: String) {
        if key == "background", Runtime.bundledPython != nil, SMAppService.mainApp.status != .enabled {
            try? SMAppService.mainApp.register()
            if SMAppService.mainApp.status == .enabled { return }
        }
        guard let url = URL(string: settings[key] ?? "") else { return }
        NSWorkspace.shared.open(url)
        if key == "fda" {
            let app = launcher().map { URL(fileURLWithPath: $0).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent() }
                ?? URL(fileURLWithPath: Bundle.main.bundlePath)
            NSWorkspace.shared.activateFileViewerSelecting([app])
        }
    }

    /// 「打开通知」: the system's own question the first time (it can only be asked once), System Settings after that.
    static func askForNotifications() {
        UNUserNotificationCenter.current().getNotificationSettings { s in
            if s.authorizationStatus == .notDetermined {
                Notifier.shared.requestThenCheck { _ in PermissionCheck.shared.check(root: Runtime.root) }
            } else {
                DispatchQueue.main.async { open("notify") }
            }
        }
    }

    /// The owner turns running in the background off or on in 超级清单. The packaged app is the login item itself; a
    /// development build's launch agent is switched by the background (permissions.set_background).
    static func setBackground(_ on: Bool) {
        if Runtime.bundledPython != nil {
            if on { try? SMAppService.mainApp.register() } else { try? SMAppService.mainApp.unregister() }
        }
        shared.check(root: Runtime.root)
    }

    /// Why the background does not answer, in words, with the button that fixes it (the startup page).
    static func diagnosis(_ r: PermissionReport) -> (String, [[String: String]]) {
        let app = launcher() == nil ? "超级清单" : "超级清单后台"
        if r.folderProblem {   // first: it also makes the background task exit at every start
            return ("后台读不到你的文件夹，多半是完全磁盘访问失效。在设置里把「\(app)」关了再开，回来点「已开启，重试」。",
                    [["op": "open:fda", "label": "打开设置"], ["op": "retry", "label": "已开启，重试"]])
        }
        if r.background == "off", r.lastExit == nil {
            return ("后台没在运行：\(r.backgroundDetail.isEmpty ? "后台任务被关掉了" : r.backgroundDetail)。在「登录项」里打开「\(app)」，回来点「已开启，重试」。",
                    [["op": "open:background", "label": "打开设置"], ["op": "retry", "label": "已开启，重试"]])
        }
        if let code = r.lastExit, code != 0 {
            return ("后台一启动就退出（退出码 \(code)）。先试「自动修复」，不行再看日志。",
                    [["op": "repair", "label": "自动修复"], ["op": "logs", "label": "打开日志文件夹"]])
        }
        return ("后台在运行，但一直没有回应。先「重试」，不行再「自动修复」。",
                [["op": "retry", "label": "重试"], ["op": "repair", "label": "自动修复"]])
    }
}
