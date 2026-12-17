import Cocoa
import SwiftUI

final class SwitchStore: ObservableObject {
    @Published var status: StatusPayload?
    @Published var geminiStatus: GeminiStatusPayload?
    @Published var doctor: DoctorPayload?
    @Published var analytics: AnalyticsPayload?
    @Published var isLoadingAnalytics: Bool = false
    @Published var analyticsDays: Int = 30
    @Published var analyticsAccount: String = ""
    @Published var analyticsCurrencyCNY: Bool = true
    @Published var searchPayload: SearchPayload?
    @Published var isSearching: Bool = false
    @Published var searchAccount: String = ""
    @Published var toast: String = ""
    @Published var toastKind: ToastKind = .info
    @Published var isBusy: Bool = false
    @Published var isRefreshing: Bool = false
    /// true 表示当前 status 来自冷启动快照（仅供首屏占位，等真刷新覆盖）
    @Published var snapshotOnly: Bool = false
    @Published var autoStartEnabled: Bool = false
    @Published var autoPasteEnabled: Bool = false
    @Published var zhUIEnabled: Bool = false
    @Published var upstreamRepos: [UpstreamRepoInfo] = []
    @Published var isCheckingUpstream: Bool = false
    @Published var cacheAudit: CacheAuditPayload?
    @Published var isAuditingCache: Bool = false
    @Published var syncAgyCliEnabled: Bool = true
    @Published var networkStatus: NetworkStatusInfo?
    @Published var clashStatus: ClashStatusInfo?
    @Published var isProbingNetwork: Bool = false
    @Published var isSwitchingClash: Bool = false
    @Published var powertoolsStatus: PowertoolsStatusPayload?
    @Published var isInstallingPowertools: Bool = false
    @Published var isOptimizingPowertools: Bool = false
    @Published var blockedSwitchAlert: BlockedSwitchAlert?
    @Published var lastDecodeError: String = ""
    @Published var inspectedAccountId: String? = nil
    @Published var lowQuotaThreshold: Int = UserDefaults.standard.object(forKey: "agy_low_threshold") == nil ? 20 : UserDefaults.standard.integer(forKey: "agy_low_threshold")
    @Published var autoCheckAppUpdate: Bool = UserDefaults.standard.object(forKey: "agy_auto_check_update") == nil ? true : UserDefaults.standard.bool(forKey: "agy_auto_check_update")
    @Published var latestReleaseVersion: String? = nil
    @Published var latestReleaseURL: String? = nil
    @Published var checkingAppUpdate: Bool = false
    @Published var appUpdateStatusText: String = ""
    @Published var appUpdateStatusIsError: Bool = false
    @Published var governanceSnapshot: GovernanceSnapshotPayload? = nil
    @Published var isLoadingGovernance: Bool = false
    @Published var governanceDays: Int = 1
    @Published var governanceError: String? = nil
    @Published var isExportingCliManifest: Bool = false
    @Published var isApplyingMcpProfile: Bool = false
    @Published var isCleaningGhostCaches: Bool = false
    @Published var requestedNavTab: PrimaryNavTab? = nil

    var currentAppVersion: String {
        status?.version ?? APP_VERSION
    }

    var hasNewAppRelease: Bool {
        guard let latest = latestReleaseVersion else { return false }
        return Self.compareSemver(latest, currentAppVersion) > 0
    }
    @Published var egoProfiles: [EgoProfileInfo] = []
    @Published var watchLocks: [String: WatchLockInfo] = [:]
    @Published var browserMatrix: BrowserMatrixPayload?
    @Published var trafficLedger: TrafficLedgerSummaryPayload?
    @Published var isLoadingTrafficLedger: Bool = false
    @Published var egressHealth: EgressHealthPayload?
    @Published var isHealingEgress: Bool = false

    let engineBridge: AgyEngineBridge = {
        let pin = Bundle.main.object(forInfoDictionaryKey: "AgyApprovedServerSHA256") as? String
        return AgyEngineBridge(approvedReadOnlySHA256: pin)
    }()
    private let cliQueue = DispatchQueue(label: "io.agyswitch.cli.serial", qos: .userInitiated)
    private let netQueue = DispatchQueue(label: "io.agyswitch.net.probe", qos: .utility)
    private let analyticsQueue = DispatchQueue(label: "io.agyswitch.analytics", qos: .userInitiated)
    private var stateRefreshGeneration: UInt64 = 0
    private let refreshGenerationLock = NSLock()
    private var lastAlertedAccount: String = ""
    private var lastAlertTime: Date = .distantPast
    private var prevLowG4Accounts: Set<String> = []
    private var pollTimer: Timer?
    private var pollTickCount: Int = 0
    private var lastContextAlertConvId: String = ""
    private var lastContextAlertTime: Date = .distantPast
    private var lastEgressAlertSig: String = ""
    private var lastEgressAlertTime: Date = .distantPast
    private var lastZhAppliedRunId: String = ""

    /// 解释器选择（顺序即优先级）。
    ///
    /// 关键坑：macOS 的 `/usr/bin/python3` 只是 Xcode 的 shim，真正会 re-exec 到
    /// `/Applications/Xcode.app/.../Python3.framework/.../Python.app/Contents/MacOS/Python` ——
    /// 那是一个 **GUI .app 内可执行**。由 Finder 启动的 App 里 fork 它时，进程会挂成
    /// `ps` 状态 `?`、CPU 0%、trace 只写一行 `enter` 就再也不动，30s 后被熔断杀掉，
    /// UI 于是永远「账号池 0/0」。终端里跑同样命令却只要 2.5s，所以极难复现。
    /// 因此优先选真正的 CLI 解释器（Xcode 官方 CLI 版 / Homebrew 版），最后才退回 shim。
    private var pythonPath: String {
        let override = ProcessInfo.processInfo.environment["AGYS_PYTHON"]
        let candidates = [
            override ?? "",
            "/Applications/Xcode.app/Contents/Developer/usr/bin/python3",
            "/opt/homebrew/bin/python3",
            "/usr/local/bin/python3",
            "/usr/bin/python3"
        ]
        for c in candidates where !c.isEmpty {
            if FileManager.default.isExecutableFile(atPath: c) { return c }
        }
        return "/usr/bin/python3"
    }

    var serverScriptPath: String { scriptPath }

    private var scriptPath: String {
        if let res = Bundle.main.resourcePath {
            let bundled = (res as NSString).appendingPathComponent("server.py")
            if FileManager.default.fileExists(atPath: bundled) {
                return bundled
            }
        }
        return (NSHomeDirectory() as NSString).appendingPathComponent("Desktop/workspace/agy-switch/server.py")
    }

    init() {
        // 冷启动先用上次成功快照把界面点亮（避免首屏「账号池 0 / 0」的假空状态），
        // 再按优先级错峰跑真刷新——六个 Python 同时起会互相抢 IO，首个 status 往往 >30s。
        loadStatusSnapshot()
        refresh()
        DispatchQueue.main.asyncAfter(deadline: .now() + 1.2) { [weak self] in
            self?.refreshGemini(showFeedback: false)
            self?.probeNetwork(showFeedback: false)
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + 2.4) { [weak self] in
            self?.refreshAnalytics(showFeedback: false)
            self?.refreshBrowserGuard(showFeedback: false)
            self?.refreshBrowserMatrix(showFeedback: false)
        }
        pollTimer = Timer.scheduledTimer(withTimeInterval: 60, repeats: true) { [weak self] _ in
            guard let self = self else { return }
            self.pollTickCount += 1
            let mainVisible = NSApp.windows.contains { !($0 is HUDWindow) && $0.isVisible && !$0.isMiniaturized }

            // 每 5 分钟在独立 netQueue 做一次纯本地 mihomo 出口健康预检（即使窗口隐藏也不漏防风控预警）
            if self.pollTickCount % 5 == 0 {
                self.refreshEgressHealth(showFeedback: false)
            }

            // 窗口隐藏/最小化时自动降频至 5 分钟一刷，且跳过重型分析/矩阵扫描（省电防 IO 拥堵）
            if !mainVisible {
                if self.pollTickCount % 5 == 0 {
                    self.refresh(showFeedback: false)
                }
                return
            }

            // 前台可见：60s 周期做轻量刷新（--cli-status + Gemini 槽位）
            self.refresh(showFeedback: false)
            self.refreshGemini(showFeedback: false)
            // 重活（analytics / 防风控体检 / 浏览器矩阵）改为 10 分钟一轮，错开 6s 起跑
            if self.pollTickCount % 10 == 0 {
                DispatchQueue.main.asyncAfter(deadline: .now() + 6) { [weak self] in
                    self?.refreshAnalytics(showFeedback: false)
                }
                DispatchQueue.main.asyncAfter(deadline: .now() + 12) { [weak self] in
                    self?.refreshBrowserGuard(showFeedback: false)
                }
                DispatchQueue.main.asyncAfter(deadline: .now() + 18) { [weak self] in
                    self?.refreshBrowserMatrix(showFeedback: false)
                }
            }
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + 5.0) { [weak self] in
            self?.checkAppUpdate(manual: false)
        }
    }

    deinit {
        pollTimer?.invalidate()
    }

    func setLowQuotaThreshold(_ val: Int) {
        let clamped = max(5, min(50, val))
        lowQuotaThreshold = clamped
        UserDefaults.standard.set(clamped, forKey: "agy_low_threshold")
    }

    func setAutoCheckAppUpdate(_ enabled: Bool) {
        autoCheckAppUpdate = enabled
        UserDefaults.standard.set(enabled, forKey: "agy_auto_check_update")
    }

    func checkAppUpdate(manual: Bool) {
        if !manual {
            guard autoCheckAppUpdate else { return }
            let lastTs = UserDefaults.standard.double(forKey: "agy_last_update_check_ts")
            if Date().timeIntervalSince1970 - lastTs < 21600 {
                return
            }
        }
        guard !checkingAppUpdate,
              let url = URL(string: "https://api.github.com/repos/tomyiyi/agy-switch/releases/latest")
        else { return }

        checkingAppUpdate = true
        if manual {
            appUpdateStatusIsError = false
            appUpdateStatusText = "正在查询 GitHub Releases..."
        }

        let cur = currentAppVersion
        var req = URLRequest(url: url, timeoutInterval: 10)
        req.setValue("AGY-Switch/\(cur)", forHTTPHeaderField: "User-Agent")
        req.setValue("application/vnd.github+json", forHTTPHeaderField: "Accept")

        URLSession.shared.dataTask(with: req) { [weak self] data, resp, err in
            DispatchQueue.main.async {
                guard let self = self else { return }
                self.checkingAppUpdate = false
                if let err = err {
                    if manual {
                        self.appUpdateStatusIsError = true
                        self.appUpdateStatusText = "检查更新失败：\(err.localizedDescription)（请确认网络后重试）"
                    }
                    return
                }
                UserDefaults.standard.set(Date().timeIntervalSince1970, forKey: "agy_last_update_check_ts")
                if let http = resp as? HTTPURLResponse, http.statusCode == 404 {
                    self.latestReleaseVersion = cur
                    if manual {
                        self.appUpdateStatusIsError = false
                        self.appUpdateStatusText = "当前已是最新开发版 v\(cur)（仓库暂未发布 Release Tag）"
                    }
                    return
                }
                guard let data = data,
                      let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
                      let rawTag = obj["tag_name"] as? String
                else {
                    if manual {
                        self.appUpdateStatusIsError = true
                        self.appUpdateStatusText = "未解析到有效版本信息，可直接点击「GitHub 仓库」查看"
                    }
                    return
                }
                let ver = rawTag.trimmingCharacters(in: CharacterSet(charactersIn: "vV "))
                self.latestReleaseVersion = ver
                self.latestReleaseURL = (obj["html_url"] as? String) ?? "https://github.com/tomyiyi/agy-switch/releases"
                if Self.compareSemver(ver, cur) > 0 {
                    self.appUpdateStatusIsError = false
                    self.appUpdateStatusText = "检测到新版本：v\(ver)，点击右上角按钮前往下载"
                    if UserDefaults.standard.string(forKey: "agy_notified_release_version") != ver {
                        UserDefaults.standard.set(ver, forKey: "agy_notified_release_version")
                        self.sendSafeNotification(
                            message: "检测到新版本 v\(ver)（当前 v\(cur)），打开「关于」页即可查看更新并下载。",
                            title: "AGY Switch · 发现新版本"
                        )
                    }
                } else if manual {
                    self.appUpdateStatusIsError = false
                    self.appUpdateStatusText = "当前已是最新版本 v\(cur)"
                }
            }
        }.resume()
    }

    private static func compareSemver(_ a: String, _ b: String) -> Int {
        let pa = a.split(separator: ".").map { Int($0) ?? 0 }
        let pb = b.split(separator: ".").map { Int($0) ?? 0 }
        let n = max(pa.count, pb.count)
        for i in 0..<n {
            let va = i < pa.count ? pa[i] : 0
            let vb = i < pb.count ? pb[i] : 0
            if va != vb { return va > vb ? 1 : -1 }
        }
        return 0
    }

    private func sanitizeAppleScript(_ s: String) -> String {
        s.replacingOccurrences(of: "\\", with: "\\\\")
            .replacingOccurrences(of: "\"", with: "\\\"")
            .replacingOccurrences(of: "\n", with: " ")
            .replacingOccurrences(of: "\r", with: " ")
    }

    private func sendSafeNotification(message: String, title: String) {
        let safeMsg = sanitizeAppleScript(message)
        let safeTitle = sanitizeAppleScript(title)
        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: "/usr/bin/osascript")
        proc.arguments = ["-e", "display notification \"\(safeMsg)\" with title \"\(safeTitle)\""]
        try? proc.run()
    }

    private func appendCLIDiagnosticLog(_ message: String) {
        let dir = URL(fileURLWithPath: NSHomeDirectory()).appendingPathComponent(".agy-switch")
        let logURL = dir.appendingPathComponent("ui_cli_errors.log")
        let fmt = ISO8601DateFormatter()
        let line = "[\(fmt.string(from: Date()))] \(message)\n"
        guard let data = line.data(using: .utf8) else { return }
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        if FileManager.default.fileExists(atPath: logURL.path) {
            if let fh = try? FileHandle(forWritingTo: logURL) {
                defer { try? fh.close() }
                _ = try? fh.seekToEnd()
                try? fh.write(contentsOf: data)
            }
        } else {
            try? data.write(to: logURL, options: .atomic)
        }
    }

    private func checkLowQuotaNotification(_ decoded: StatusPayload) {
        guard let active = decoded.accounts.first(where: { $0.running }) else { return }
        let threshold = lowQuotaThreshold
        let cqFresh = (active.cockpit_quota?.updated_age_min ?? 999999) <= 240
        let cqPct = cqFresh ? (active.cockpit_quota?.g4_neon_pct ?? active.cockpit_quota?.g4_carbon_pct) : nil
        let p5 = active.remain_5h_pct
        let p7 = active.remain_7d_pct
        let pct = cqPct ?? min(p5, p7)
        guard pct <= threshold else { return }
        let now = Date()
        if lastAlertedAccount == active.id && now.timeIntervalSince(lastAlertTime) < 1800 {
            return
        }
        lastAlertedAccount = active.id
        lastAlertTime = now
        let nextId = decoded.recommended_ids?.first ?? ""
        let nextLabel = decoded.accounts.first(where: { $0.id == nextId })?.label ?? nextId
        let reasonPart = (p5 <= threshold && p7 <= threshold)
            ? "5小时(\(p5)%)与周限额(\(p7)%)"
            : (p5 <= threshold ? "5小时限额仅剩 \(p5)%" : (p7 <= threshold ? "周限额仅剩 \(p7)%" : "G4 余量仅剩 \(pct)%"))
        let msg = nextLabel.isEmpty
            ? "当前账号 \(active.label) \(reasonPart)（≤\(threshold)%），建议立即切换账号！"
            : "当前账号 \(active.label) \(reasonPart)（≤\(threshold)%），推荐一键切到 \(nextLabel) 接力！"
        sendSafeNotification(
            message: msg,
            title: "AGY Switch · 额度 ≤\(threshold)% 切号提醒"
        )
    }

    private func checkHighContextNotification(_ decoded: AnalyticsPayload) {
        guard let ac = decoded.active_context, !ac.conv_id.isEmpty, ac.vialPct >= 65.0 else { return }
        let now = Date()
        if lastContextAlertConvId == ac.conv_id && now.timeIntervalSince(lastContextAlertTime) < 1800 {
            return
        }
        lastContextAlertConvId = ac.conv_id
        lastContextAlertTime = now
        sendSafeNotification(
            message: "当前对话上下文已达 \(Int(ac.vialPct.rounded()))%（\(ac.vialTotal / 1000)K / \(ac.vialMax / 1000)K），建议尽快执行 /compact 或新建对话，避免冷唤醒多扣额度！",
            title: "AGY Switch · 上下文瘦身提醒"
        )
    }

    private func runBackgroundAutomationIfDue(_ decoded: StatusPayload) {
        // 1. 简体中文 UI 自动守护：切到新运行实例时静默补注入一次
        if decoded.zh_ui_enabled == true, !decoded.running_id.isEmpty, lastZhAppliedRunId != decoded.running_id {
            lastZhAppliedRunId = decoded.running_id
            netQueue.async { [weak self] in
                _ = self?.runCLISync(["--cli-zh-ui", "apply"])
            }
        }

        let nowTs = Date().timeIntervalSince1970

        // 2. 3TB 30 天前旧会话自动归档（每 24 小时一次，仅在 3TB 在线且有归档时提醒）
        if decoded.tb3_online == true {
            let lastArch = UserDefaults.standard.double(forKey: "agy_last_auto_archive_ts")
            if nowTs - lastArch >= 86400 {
                UserDefaults.standard.set(nowTs, forKey: "agy_last_auto_archive_ts")
                netQueue.async { [weak self] in
                    guard let self = self else { return }
                    let res = self.runCLISync(["--cli-archive-old", "30"], timeoutSec: 25.0)
                    if res.exitCode == 0,
                       let data = res.data,
                       let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
                       let cnt = obj["moved_count"] as? Int, cnt > 0 {
                        let mb = obj["freed_mb"] as? Double ?? 0.0
                        self.sendSafeNotification(
                            message: "已自动归档 \(cnt) 个 30 天前旧会话到 3TB（释放 \(String(format: "%.1f", mb)) MB）",
                            title: "AGY Switch · 自动归档"
                        )
                    }
                }
            }
        }

        // 3. 上游生态版本雷达（每 24 小时一次，仅在发现新版本 tag 时通知）
        let lastUp = UserDefaults.standard.double(forKey: "agy_last_auto_upstream_ts")
        if nowTs - lastUp >= 86400 {
            UserDefaults.standard.set(nowTs, forKey: "agy_last_auto_upstream_ts")
            netQueue.async { [weak self] in
                guard let self = self else { return }
                let res = self.runCLISync(["--cli-check-upstream"], timeoutSec: 20.0)
                guard res.exitCode == 0,
                      let data = res.data,
                      let decodedUp = try? JSONDecoder().decode(UpstreamPayload.self, from: data) else {
                    return
                }
                var seen = UserDefaults.standard.dictionary(forKey: "agy_seen_upstream_tags") as? [String: String] ?? [:]
                var updatedNames: [String] = []
                for repo in decodedUp.repos where !repo.latest_tag.isEmpty {
                    if let prev = seen[repo.repo], !prev.isEmpty, prev != repo.latest_tag {
                        updatedNames.append("\(repo.name) \(repo.latest_tag)")
                    }
                    seen[repo.repo] = repo.latest_tag
                }
                UserDefaults.standard.set(seen, forKey: "agy_seen_upstream_tags")
                DispatchQueue.main.async {
                    self.upstreamRepos = decodedUp.repos
                }
                if !updatedNames.isEmpty {
                    self.sendSafeNotification(
                        message: "检测到上游新版本：\(updatedNames.joined(separator: "、"))",
                        title: "AGY Switch · 上游更新提醒"
                    )
                }
            }
        }
    }

    private func checkFullRecoveryNotification(_ decoded: StatusPayload) {
        for acc in decoded.accounts where acc.logged_in {
            guard let cq = acc.cockpit_quota,
                  let pct = cq.g4_neon_pct ?? cq.g4_carbon_pct else { continue }
            if pct <= 25 {
                prevLowG4Accounts.insert(acc.id)
            } else if pct >= 90 && prevLowG4Accounts.contains(acc.id) {
                prevLowG4Accounts.remove(acc.id)
                sendSafeNotification(
                    message: "\(acc.label) 已满血恢复（\(acc.displayModelBadge)），可随时接力！",
                    title: "AGY Switch · 满血恢复"
                )
            }
        }
    }

    private func nextStateRefreshGeneration() -> UInt64 {
        refreshGenerationLock.lock()
        defer { refreshGenerationLock.unlock() }
        stateRefreshGeneration &+= 1
        return stateRefreshGeneration
    }

    private func isCurrentStateRefreshGeneration(_ generation: UInt64) -> Bool {
        refreshGenerationLock.lock()
        defer { refreshGenerationLock.unlock() }
        return stateRefreshGeneration == generation
    }

    private func conciseStderrSnippet(_ stderr: String, limit: Int = 120) -> String {
        let lastLine = stderr
            .split(whereSeparator: \.isNewline)
            .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
            .filter { !$0.isEmpty }
            .last ?? ""
        return lastLine.count > limit ? String(lastLine.prefix(limit)) + "…" : lastLine
    }

    /// 带超时熔断与 stderr 诊断捕获的子进程调用，彻底防止 cliQueue 永久死锁
    private func runCLISync(_ args: [String], timeoutSec: TimeInterval = 30.0) -> (data: Data?, stderr: String, exitCode: Int32) {
        // 子进程输出一律落独立临时文件（stdout 与 stderr 严格分流，防止 Python 警告/堆栈污染 JSON），不用 Pipe：
        //   1) 输出常态 >32KB（--cli-status 约 30KB，--cli-analytics 到数万字节），Pipe 满即阻塞写端；
        //   2) 读线程与 terminate 之间存在「子进程已死、读端还在 wait」的假超时。
        let py = pythonPath
        let proc = Process()
        if py == "/usr/bin/env" {
            proc.executableURL = URL(fileURLWithPath: "/usr/bin/env")
            proc.arguments = ["python3", scriptPath] + args
        } else {
            proc.executableURL = URL(fileURLWithPath: py)
            proc.arguments = [scriptPath] + args
        }

        let runUUID = UUID().uuidString
        let outURL = FileManager.default.temporaryDirectory
            .appendingPathComponent("agy_cli_\(runUUID).out")
        let errURL = FileManager.default.temporaryDirectory
            .appendingPathComponent("agy_cli_\(runUUID).err")
        FileManager.default.createFile(atPath: outURL.path, contents: nil)
        FileManager.default.createFile(atPath: errURL.path, contents: nil)
        defer {
            try? FileManager.default.removeItem(at: outURL)
            try? FileManager.default.removeItem(at: errURL)
        }
        guard let outHandle = try? FileHandle(forWritingTo: outURL),
              let errHandle = try? FileHandle(forWritingTo: errURL) else {
            appendCLIDiagnosticLog("temp file unavailable args=\(args.joined(separator: " "))")
            return (nil, "", -1)
        }
        proc.standardOutput = outHandle
        proc.standardError = errHandle
        proc.standardInput = FileHandle.nullDevice
        defer {
            try? outHandle.close()
            try? errHandle.close()
        }

        // 明确声明「这不是空闲时间」，压住 App Nap 把整个子进程树一起挂起
        let activity = ProcessInfo.processInfo.beginActivity(
            options: [.userInitiated, .idleSystemSleepDisabled],
            reason: "agy-switch cli: \(args.first ?? "")"
        )
        defer { ProcessInfo.processInfo.endActivity(activity) }

        let exitSem = DispatchSemaphore(value: 0)
        proc.terminationHandler = { _ in exitSem.signal() }
        do {
            try proc.run()
        } catch {
            appendCLIDiagnosticLog("launch failed args=\(args.joined(separator: " ")) err=\(error.localizedDescription)")
            return (nil, error.localizedDescription, -1)
        }

        let waitResult = exitSem.wait(timeout: .now() + max(2.0, timeoutSec))
        if waitResult == .timedOut {
            if proc.isRunning { proc.terminate() }
            _ = exitSem.wait(timeout: .now() + 1.0)
            if proc.isRunning { kill(proc.processIdentifier, SIGKILL) }
            try? outHandle.synchronize()
            try? errHandle.synchronize()
            try? outHandle.close()
            try? errHandle.close()
            let stderrText = ((try? String(contentsOf: errURL, encoding: .utf8)) ?? "")
                .trimmingCharacters(in: .whitespacesAndNewlines)
            let tail = stderrText.isEmpty ? ((try? String(contentsOf: outURL, encoding: .utf8)) ?? "") : stderrText
            let msg = "CLI timeout (\(Int(timeoutSec))s) args=\(args.joined(separator: " ")) stderr=\(tail.suffix(400))"
            NSLog("[AGY Switch] %@", msg)
            appendCLIDiagnosticLog(msg)
            return (nil, stderrText, -15)
        }

        try? outHandle.synchronize()
        try? errHandle.synchronize()
        try? outHandle.close()
        try? errHandle.close()
        let data = (try? Data(contentsOf: outURL)) ?? Data()
        let stderrText = ((try? String(contentsOf: errURL, encoding: .utf8)) ?? "")
            .trimmingCharacters(in: .whitespacesAndNewlines)
        let status = proc.terminationStatus
        if status != 0 && !stderrText.isEmpty {
            let msg = "CLI exit=\(status) args=\(args.joined(separator: " ")) stderr=\(stderrText.suffix(400))"
            NSLog("[AGY Switch] %@", msg)
            appendCLIDiagnosticLog(msg)
        }
        return (data.isEmpty ? nil : data, stderrText, status)
    }

    /// 统一校验退出码与 JSON {"error": ...}，杜绝写操作静默吞错假报成功
    private func runMutation(
        _ args: [String],
        successToast: String,
        timeoutSec: TimeInterval = 15.0,
        onSuccess: (([String: Any]) -> Void)? = nil
    ) {
        cliQueue.async { [weak self] in
            guard let self = self else { return }
            let res = self.runCLISync(args, timeoutSec: timeoutSec)
            guard res.exitCode == 0,
                  let data = res.data,
                  let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
                let errSnippet = self.conciseStderrSnippet(res.stderr)
                if res.exitCode == 0 && !res.stderr.isEmpty {
                    let msg = "CLI decode failed args=\(args.joined(separator: " ")) stderr=\(res.stderr.suffix(400))"
                    NSLog("[AGY Switch] %@", msg)
                    self.appendCLIDiagnosticLog(msg)
                }
                DispatchQueue.main.async {
                    self.isBusy = false
                    let baseReason = res.exitCode == -15 ? "操作超时已自动熔断，请重试" : "后端执行异常 (code \(res.exitCode))"
                    let reason = errSnippet.isEmpty ? baseReason : "\(baseReason)：\(errSnippet)"
                    self.showToast("操作失败：\(reason)", kind: .error)
                }
                return
            }
            if let err = obj["error"] as? String, !err.isEmpty {
                DispatchQueue.main.async {
                    self.isBusy = false
                    self.showToast("失败：\(err)", kind: .error)
                }
                return
            }
            DispatchQueue.main.async {
                self.isBusy = false
                if !successToast.isEmpty {
                    self.showToast(successToast, kind: .success)
                }
                onSuccess?(obj)
                self.refresh()
            }
        }
    }

    func showToast(_ msg: String, kind: ToastKind = .info) {
        DispatchQueue.main.async {
            withAnimation(.spring(response: 0.28, dampingFraction: 0.85)) {
                self.toastKind = kind
                self.toast = msg
            }
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + 3.2) {
            if self.toast == msg {
                withAnimation(.easeOut(duration: 0.2)) {
                    self.toast = ""
                }
            }
        }
    }

    func runDoctor() {
        cliQueue.async { [weak self] in
            guard let self = self else { return }
            let res = self.runCLISync(["--cli-doctor"], timeoutSec: 25.0)
            guard res.exitCode == 0,
                  let data = res.data,
                  let decoded = try? JSONDecoder().decode(DoctorPayload.self, from: data) else {
                let errSnippet = self.conciseStderrSnippet(res.stderr)
                if res.exitCode == 0 && !res.stderr.isEmpty {
                    let msg = "CLI decode failed args=--cli-doctor stderr=\(res.stderr.suffix(400))"
                    NSLog("[AGY Switch] %@", msg)
                    self.appendCLIDiagnosticLog(msg)
                }
                DispatchQueue.main.async {
                    let msg = errSnippet.isEmpty ? "体检读取失败" : "体检读取失败：\(errSnippet)"
                    self.showToast(msg, kind: .error)
                }
                return
            }
            DispatchQueue.main.async { self.doctor = decoded }
        }
    }

    func syncSharedAssets() {
        DispatchQueue.main.async { self.isBusy = true }
        cliQueue.async { [weak self] in
            guard let self = self else { return }
            let res = self.runCLISync(["--cli-sync-assets"], timeoutSec: 20.0)
            guard res.exitCode == 0,
                  let data = res.data,
                  let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
                  obj["error"] == nil else {
                DispatchQueue.main.async {
                    self.isBusy = false
                    self.showToast("对齐失败，请检查目录权限", kind: .error)
                }
                return
            }
            let sc = obj["skills_count"] as? Int ?? 0
            let pc = obj["plugins_count"] as? Int ?? 0
            let ic = obj["instances_synced"] as? Int ?? 0
            DispatchQueue.main.async {
                self.isBusy = false
                self.showToast("已全池打通：\(ic) 个隔离号共享 \(sc) 个 Skills 与 \(pc) 个插件", kind: .success)
                self.runDoctor()
                self.refresh()
            }
        }
    }

    // MARK: - 冷启动快照（只用于首屏占位，永远是上次成功的数据，不参与任何决策）

    private var statusSnapshotURL: URL {
        let base = (NSHomeDirectory() as NSString).appendingPathComponent(".agy-switch")
        return URL(fileURLWithPath: (base as NSString).appendingPathComponent("status_snapshot.json"))
    }

    private func saveStatusSnapshot(_ data: Data) {
        let dir = statusSnapshotURL.deletingLastPathComponent()
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        try? data.write(to: statusSnapshotURL, options: .atomic)
    }

    private func loadStatusSnapshot() {
        guard let data = try? Data(contentsOf: statusSnapshotURL),
              let snap = try? JSONDecoder().decode(StatusPayload.self, from: data) else { return }
        // 超过 30 分钟的快照只当占位，不弹任何基于它的提醒
        let age = (try? FileManager.default.attributesOfItem(atPath: statusSnapshotURL.path)[.modificationDate] as? Date) ?? nil
        let stale = age.map { Date().timeIntervalSince($0) > 1800 } ?? true
        self.status = snap
        self.snapshotOnly = stale
    }

    func refresh(showFeedback: Bool = false) {
        let generation = nextStateRefreshGeneration()
        DispatchQueue.main.async {
            guard self.isCurrentStateRefreshGeneration(generation) else { return }
            self.isRefreshing = true
        }
        cliQueue.async { [weak self] in
            guard let self = self else { return }
            guard self.isCurrentStateRefreshGeneration(generation) else { return }
            let t0 = Date()
            let res = self.runCLISync(["--cli-status"], timeoutSec: 30.0)
            let cost = Date().timeIntervalSince(t0)
            NSLog("[AGY Switch] --cli-status finished exit=%d in %.2fs", res.exitCode, cost)
            guard res.exitCode == 0, let data = res.data else {
                let errSnippet = self.conciseStderrSnippet(res.stderr)
                DispatchQueue.main.async {
                    guard self.isCurrentStateRefreshGeneration(generation) else { return }
                    self.isRefreshing = false
                    let baseDetail = res.exitCode == -15 ? "状态读取超时已熔断" : "后端引擎退出异常 (exit \(res.exitCode))"
                    let detail = errSnippet.isEmpty ? baseDetail : "\(baseDetail)：\(errSnippet)"
                    self.lastDecodeError = "\(detail)，请检查 ~/.agy-switch/ui_cli_errors.log 或运行体检"
                    if showFeedback { self.showToast("刷新失败：\(detail)", kind: .error) }
                }
                return
            }
            let decoded: StatusPayload
            do {
                decoded = try JSONDecoder().decode(StatusPayload.self, from: data)
            } catch {
                let snippet = String(data: data.prefix(160), encoding: .utf8) ?? ""
                let errSnippet = self.conciseStderrSnippet(res.stderr)
                if !res.stderr.isEmpty {
                    let msg = "CLI decode failed args=--cli-status stderr=\(res.stderr.suffix(400))"
                    NSLog("[AGY Switch] %@", msg)
                    self.appendCLIDiagnosticLog(msg)
                }
                DispatchQueue.main.async {
                    guard self.isCurrentStateRefreshGeneration(generation) else { return }
                    self.isRefreshing = false
                    let stderrPart = errSnippet.isEmpty ? "" : " | stderr: \(errSnippet)"
                    self.lastDecodeError = "状态解码失败：\(error.localizedDescription) \(snippet.isEmpty ? "" : "[\(snippet)]")\(stderrPart)"
                    if showFeedback {
                        let toastMsg = errSnippet.isEmpty ? "状态解码失败，已显示诊断提示" : "状态解码失败：\(errSnippet)"
                        self.showToast(toastMsg, kind: .error)
                    }
                }
                return
            }
            let fmt = DateFormatter()
            fmt.dateFormat = "HH:mm:ss"
            let nowStr = fmt.string(from: Date())
            DispatchQueue.main.async {
                guard self.isCurrentStateRefreshGeneration(generation) else { return }
                NSLog("[AGY Switch] status decoded accounts=%d sessions=%d running=%@ cost=%.2fs",
                      decoded.accounts.count, decoded.sessions.count, decoded.running_id, cost)
                self.lastDecodeError = ""
                self.status = decoded
                self.snapshotOnly = false
                self.saveStatusSnapshot(data)
                if let ap = decoded.auto_paste {
                    self.autoPasteEnabled = ap
                }
                if let zh = decoded.zh_ui_enabled {
                    self.zhUIEnabled = zh
                }
                if let syncCli = decoded.sync_agy_cli {
                    self.syncAgyCliEnabled = syncCli
                }
                if self.networkStatus == nil, let cachedNet = decoded.network {
                    self.networkStatus = cachedNet
                }
                if let clash = decoded.clash {
                    self.clashStatus = clash
                }
                self.isRefreshing = false
                self.checkLowQuotaNotification(decoded)
                self.checkFullRecoveryNotification(decoded)
                self.runBackgroundAutomationIfDue(decoded)
                if showFeedback {
                    self.showToast("已刷新（\(nowStr)）· 当前：\(decoded.running_id.isEmpty ? "未运行" : decoded.running_id)", kind: .success)
                }
            }
        }
    }

    /// 独立后台队列并发探测代理节点与反重力鉴权通道（零阻塞主界面与切号队列）
    func probeNetwork(showFeedback: Bool = false) {
        DispatchQueue.main.async { self.isProbingNetwork = true }
        netQueue.async { [weak self] in
            guard let self = self else { return }
            let res = self.runCLISync(["--cli-network"], timeoutSec: 18.0)
            guard res.exitCode == 0,
                  let data = res.data,
                  let decoded = try? JSONDecoder().decode(NetworkStatusInfo.self, from: data) else {
                DispatchQueue.main.async {
                    self.isProbingNetwork = false
                    if showFeedback { self.showToast("节点探测失败，请检查代理软件状态", kind: .error) }
                }
                return
            }
            DispatchQueue.main.async {
                self.networkStatus = decoded
                if let clash = decoded.clash {
                    self.clashStatus = clash
                }
                self.isProbingNetwork = false
                if showFeedback {
                    self.showToast(
                        decoded.clean_for_antigravity
                            ? "节点健康：\(decoded.badgeTitle) (\(decoded.exit_ip))"
                            : "节点异常：\(decoded.error_message.isEmpty ? decoded.badgeTitle : decoded.error_message)",
                        kind: decoded.clean_for_antigravity ? .success : .warning
                    )
                }
            }
        }
    }

    func clashSwitchNode(group: String, node: String) {
        DispatchQueue.main.async { self.isSwitchingClash = true }
        netQueue.async { [weak self] in
            guard let self = self else { return }
            let res = self.runCLISync(["--cli-clash-switch", group, node], timeoutSec: 18.0)
            self.handleClashActionResult(res, fallbackPrefix: "切节点")
        }
    }

    func clashAutoSelect(group: String = "") {
        DispatchQueue.main.async { self.isSwitchingClash = true }
        netQueue.async { [weak self] in
            guard let self = self else { return }
            let res = self.runCLISync(["--cli-clash-auto", group], timeoutSec: 20.0)
            self.handleClashActionResult(res, fallbackPrefix: "自动优选")
        }
    }

    private func handleClashActionResult(_ res: (data: Data?, stderr: String, exitCode: Int32), fallbackPrefix: String) {
        guard res.exitCode == 0, let data = res.data,
              let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            let errSnippet = self.conciseStderrSnippet(res.stderr)
            if res.exitCode == 0 && !res.stderr.isEmpty {
                let msg = "CLI decode failed (\(fallbackPrefix)) stderr=\(res.stderr.suffix(400))"
                NSLog("[AGY Switch] %@", msg)
                self.appendCLIDiagnosticLog(msg)
            }
            DispatchQueue.main.async {
                self.isSwitchingClash = false
                let reason = errSnippet.isEmpty ? "Clash 服务未响应" : errSnippet
                self.showToast("\(fallbackPrefix)失败：\(reason)", kind: .error)
            }
            return
        }
        if let err = obj["error"] as? String, !err.isEmpty {
            DispatchQueue.main.async {
                self.isSwitchingClash = false
                self.showToast(err, kind: .error)
            }
            return
        }
        let chosenNode = obj["node"] as? String ?? ""
        let netData = (obj["network"] as? [String: Any]).flatMap { try? JSONSerialization.data(withJSONObject: $0) }
        let netDecoded = netData.flatMap { try? JSONDecoder().decode(NetworkStatusInfo.self, from: $0) }
        let clashData = (obj["clash"] as? [String: Any]).flatMap { try? JSONSerialization.data(withJSONObject: $0) }
        let clashDecoded = clashData.flatMap { try? JSONDecoder().decode(ClashStatusInfo.self, from: $0) }
        DispatchQueue.main.async {
            if let n = netDecoded { self.networkStatus = n }
            if let c = clashDecoded { self.clashStatus = c }
            self.isSwitchingClash = false
            let ok = netDecoded?.clean_for_antigravity ?? true
            self.showToast(
                ok ? "已切至节点「\(chosenNode)」且 Antigravity 通道畅通" : "已切至「\(chosenNode)」，但该节点出口受限或不可达",
                kind: ok ? .success : .warning
            )
        }
    }

    func setAutoPaste(_ enabled: Bool) {
        runMutation(
            ["--cli-autopaste", enabled ? "on" : "off"],
            successToast: enabled ? "已开启切号后自动粘贴（仅焦点在 Antigravity 时触发）" : "已关闭切号后自动粘贴"
        ) { [weak self] _ in
            self?.autoPasteEnabled = enabled
        }
    }

    func setZhUI(_ enabled: Bool) {
        runMutation(
            ["--cli-zh-ui", enabled ? "on" : "off"],
            successToast: enabled ? "已开启免改包简体中文（下次切号/重开 Antigravity 自动生效）" : "已关闭免改包简体中文"
        ) { [weak self] _ in
            self?.zhUIEnabled = enabled
        }
    }

    func setGroupNode(_ group: String, node: String) {
        let msg = node.isEmpty ? "已解绑 \(group) 组专属节点" : "已为 \(group) 组绑定节点「\(node)」"
        runMutation(["--cli-group-node", group, node], successToast: msg)
    }

    func setWorkspaceGroup(_ workspace: String, group: String) {
        let msg = group.isEmpty ? "已取消工作区首选家庭组" : "已为工作区绑定首选家庭组 \(group) 组"
        runMutation(["--cli-workspace-group", workspace, group], successToast: msg)
    }

    func setSyncAgyCli(_ enabled: Bool) {
        syncAgyCliEnabled = enabled
        runMutation(["--cli-sync-agy-cli", enabled ? "on" : "off"], successToast: enabled ? "已开启终端 agy CLI 凭证同步" : "已关闭终端 agy CLI 凭证同步")
    }

    func auditCache(showFeedback: Bool = true) {
        DispatchQueue.main.async { self.isAuditingCache = true }
        netQueue.async { [weak self] in
            guard let self = self else { return }
            let res = self.runCLISync(["--cli-cache-audit"], timeoutSec: 25.0)
            DispatchQueue.main.async {
                self.isAuditingCache = false
                if res.exitCode == 0,
                   let data = res.data,
                   let decoded = try? JSONDecoder().decode(CacheAuditPayload.self, from: data) {
                    self.cacheAudit = decoded
                    if showFeedback {
                        self.showToast("缓存体检完成：总计 \(decoded.total_mb) MB（可安全清理 \(decoded.cleanable_mb) MB）", kind: .success)
                    }
                } else if showFeedback {
                    self.showToast("缓存体检失败", kind: .error)
                }
            }
        }
    }

    func cleanSafeCaches() {
        runMutation(["--cli-cache-clean"], successToast: "", timeoutSec: 25.0) { [weak self] obj in
            let mb = obj["freed_mb"] as? Double ?? 0.0
            self?.showToast("已安全释放 \(String(format: "%.1f", mb)) MB 可再生缓存", kind: .success)
            self?.auditCache(showFeedback: false)
        }
    }

    func archiveOldSessions(days: Int = 30) {
        runMutation(["--cli-archive-old", "\(days)"], successToast: "", timeoutSec: 25.0) { [weak self] obj in
            let cnt = obj["moved_count"] as? Int ?? 0
            let mb = obj["freed_mb"] as? Double ?? 0.0
            self?.showToast("已归档 \(cnt) 个旧会话到 3TB（释放 \(String(format: "%.1f", mb)) MB）", kind: .success)
        }
    }

    func checkUpstreamReleases() {
        DispatchQueue.main.async { self.isCheckingUpstream = true }
        netQueue.async { [weak self] in
            guard let self = self else { return }
            let res = self.runCLISync(["--cli-check-upstream"], timeoutSec: 20.0)
            DispatchQueue.main.async {
                self.isCheckingUpstream = false
                if res.exitCode == 0,
                   let data = res.data,
                   let decoded = try? JSONDecoder().decode(UpstreamPayload.self, from: data) {
                    self.upstreamRepos = decoded.repos
                    self.showToast("已更新上游生态版本雷达（\(decoded.checked_at)）", kind: .success)
                } else {
                    self.showToast("检查上游版本失败，请检查网络", kind: .warning)
                }
            }
        }
    }

    func applyZhUINow() {
        cliQueue.async { [weak self] in
            guard let self = self else { return }
            let res = self.runCLISync(["--cli-zh-ui", "apply"], timeoutSec: 15.0)
            DispatchQueue.main.async {
                if res.exitCode == 0,
                   let data = res.data,
                   let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] {
                    if (obj["ok"] as? Bool) == true {
                        let cnt = obj["injected"] as? Int ?? 1
                        self.showToast("已对 \(cnt) 个 Antigravity 窗口注入简体中文", kind: .success)
                    } else {
                        let reason = obj["reason"] as? String ?? "切号重开一次 Antigravity 即可生效"
                        self.showToast(reason, kind: .warning)
                    }
                } else {
                    self.showToast("中文注入执行失败", kind: .error)
                }
            }
        }
    }

    func calibrate(_ accId: String, pct5h: Int, pct7d: Int) {
        runMutation(["--cli-calibrate", accId, "\(pct5h)", "\(pct7d)"], successToast: "已记录 \(accId) 余量校准 · 5h \(pct5h)% / 周 \(pct7d)%")
    }

    func fetchAutoStart() {
        cliQueue.async { [weak self] in
            guard let self = self else { return }
            let res = self.runCLISync(["--cli-autostart", "status"])
            guard res.exitCode == 0,
                  let data = res.data,
                  let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
                  let en = obj["enabled"] as? Bool else { return }
            DispatchQueue.main.async { self.autoStartEnabled = en }
        }
    }

    func setAutoStart(_ enabled: Bool) {
        runMutation(
            ["--cli-autostart", enabled ? "on" : "off"],
            successToast: enabled ? "已开启登录 macOS 自动启动" : "已关闭开机自动启动"
        ) { [weak self] _ in
            self?.autoStartEnabled = enabled
        }
    }

    func saveHandoff(transcript: String, note: String) {
        DispatchQueue.main.async { self.isBusy = true }
        runMutation(["--cli-handoff-save", transcript, note], successToast: "已生成 HANDOFF_AUTO.md，接力词已写入剪贴板")
    }

    func saveConfig(workspace: String, limit5h: Int, limit7d: Int) {
        runMutation(["--cli-config", workspace, "\(limit5h)", "\(limit7d)"], successToast: "设置已保存")
    }

    func switchTo(_ targetId: String, force: Bool = false) {
        guard !isBusy else { return }
        // 1) 本机禁用 / 外部设备专享账号最高优先级硬拦截（无论是否 force，均强提示且不提供强启按钮）
        if !targetId.isEmpty,
           let targetAcc = status?.accounts.first(where: { $0.id == targetId }),
           targetAcc.isAssignedExternal {
            let alertTitle = "该账号已禁用本机启动"
            let msg = "账号 \(targetAcc.label) 已设为「\(targetAcc.assignedLabel)」，为防跨机/Bot 撞车已禁止在本机启动。\n如需使用，请先在「账号与安全」右键该账号解除禁用。"
            let cancelTitle = "知道了（保持禁用）"
            showToast(msg, kind: .warning)
            let hasVisibleMain = NSApp.windows.contains { !($0 is HUDWindow) && $0.isVisible }
            if hasVisibleMain {
                blockedSwitchAlert = BlockedSwitchAlert(
                    targetId: targetId,
                    title: alertTitle,
                    message: msg,
                    cancelTitle: cancelTitle,
                    allowForce: false
                )
            } else {
                let alert = NSAlert()
                alert.messageText = alertTitle
                alert.informativeText = msg
                alert.alertStyle = .critical
                alert.addButton(withTitle: cancelTitle)
                NSApp.activate(ignoringOtherApps: true)
                _ = alert.runModal()
            }
            return
        }
        let currentRunningId = status?.running_id ?? ""
        let isSameAccountRestart = !targetId.isEmpty && targetId == currentRunningId
        if !force && !isSameAccountRestart {
            let currentId = currentRunningId
            let lockedPair: (String, WatchLockInfo)? = {
                if !targetId.isEmpty, let lock = watchLocks[targetId], lock.isActiveNow {
                    return (targetId, lock)
                }
                if !currentId.isEmpty, currentId != targetId, let lock = watchLocks[currentId], lock.isActiveNow {
                    return (currentId, lock)
                }
                return nil
            }()
            if let (lockedId, lock) = lockedPair {
                let reasonNote = lock.reason.isEmpty ? "" : "\n原因：\(lock.reason)"
                let msg = "账号 \(lockedId) 正处于 48h 高敏观察锁内（剩余约 \(lock.shortRemainingText)），频繁切号可能触发二次校验。\(reasonNote)"
                let alertTitle = "账号处于观察期锁，已拦截切号"
                let cancelTitle = "取消（保持观察期）"
                let hasVisibleMain = NSApp.windows.contains { !($0 is HUDWindow) && $0.isVisible }
                if hasVisibleMain {
                    blockedSwitchAlert = BlockedSwitchAlert(
                        targetId: targetId,
                        title: alertTitle,
                        message: msg,
                        cancelTitle: cancelTitle
                    )
                } else {
                    let alert = NSAlert()
                    alert.messageText = alertTitle
                    alert.informativeText = msg
                    alert.alertStyle = .warning
                    alert.addButton(withTitle: cancelTitle)
                    alert.addButton(withTitle: "仍要强制启动")
                    NSApp.activate(ignoringOtherApps: true)
                    if alert.runModal() == .alertSecondButtonReturn {
                        switchTo(targetId, force: true)
                    }
                }
                return
            }
        }
        DispatchQueue.main.async {
            self.isBusy = true
            if isSameAccountRestart {
                self.showToast("正在平滑重启 \(targetId)（使新 MCP/配置生效）...")
            } else {
                self.showToast(targetId.isEmpty ? "正在保存交接单并跨家庭组挑选最优满血号..." : "正在优雅退旧号并切换到 \(targetId)...")
            }
        }
        cliQueue.async { [weak self] in
            guard let self = self else { return }
            var args = ["--cli-switch", targetId]
            if force { args.append("--force") }
            let res = self.runCLISync(args, timeoutSec: 35.0)
            guard res.exitCode == 0,
                  let data = res.data,
                  let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
                let errSnippet = self.conciseStderrSnippet(res.stderr)
                if res.exitCode == 0 && !res.stderr.isEmpty {
                    let msg = "CLI decode failed args=\(args.joined(separator: " ")) stderr=\(res.stderr.suffix(400))"
                    NSLog("[AGY Switch] %@", msg)
                    self.appendCLIDiagnosticLog(msg)
                }
                DispatchQueue.main.async {
                    self.isBusy = false
                    let baseMsg = res.exitCode == -15 ? "切换超时已熔断，请检查进程状态" : "切换失败：后端异常退出"
                    let msg = errSnippet.isEmpty ? baseMsg : "\(baseMsg)（\(errSnippet)）"
                    self.showToast(msg, kind: .error)
                    self.sendSafeNotification(message: msg, title: "AGY Switch")
                }
                return
            }
            if let err = obj["error"] as? String, !err.isEmpty {
                let code = obj["code"] as? String ?? ""
                let blockedTarget = (obj["target_id"] as? String) ?? targetId
                DispatchQueue.main.async {
                    self.isBusy = false
                    self.showToast("切换未执行：\(err)", kind: .warning)
                    self.sendSafeNotification(message: err, title: "AGY Switch · 启动已拦截")
                    if code == "NETWORK_BLOCKED" || code == "ACTIVE_TURN_BLOCKED" || code == "SWITCH_VELOCITY_BLOCKED" || code == "VPS_SHARED_IP_CAP_BLOCKED" || code == "EGRESS_LEAK_BLOCKED" || code == "EGRESS_SPLIT_BLOCKED" || code == "COUNTRY_MISMATCH_BLOCKED" || code == "ASSIGNED_EXTERNAL_BLOCKED" {
                        if code == "NETWORK_BLOCKED" {
                            self.probeNetwork(showFeedback: false)
                        }
                        let alertTitle: String
                        let cancelTitle: String
                        if code == "ACTIVE_TURN_BLOCKED" {
                            alertTitle = "当前账号正在执行对话，已拦截切号"
                            cancelTitle = "取消（等它说完）"
                        } else if code == "SWITCH_VELOCITY_BLOCKED" {
                            alertTitle = "10 分钟内高频切号，已触发防风控保护"
                            cancelTitle = "取消（冷一会再切）"
                        } else if code == "VPS_SHARED_IP_CAP_BLOCKED" {
                            alertTitle = "独享 VPS 单出口账号数提醒"
                            cancelTitle = "取消（仅轮换已用号）"
                        } else if code == "ASSIGNED_EXTERNAL_BLOCKED" {
                            alertTitle = "该账号已禁用本机启动"
                            cancelTitle = "知道了（保持禁用）"
                        } else if code == "EGRESS_LEAK_BLOCKED" || code == "EGRESS_SPLIT_BLOCKED" {
                            alertTitle = "检测到出口泄漏或分裂，已拦截切号"
                            cancelTitle = "取消（先一键自愈）"
                        } else if code == "COUNTRY_MISMATCH_BLOCKED" {
                            alertTitle = "出口国家不匹配，已拦截切号"
                            cancelTitle = "取消（检查节点）"
                        } else {
                            alertTitle = "代理节点异常，已拦截启动"
                            cancelTitle = "取消（去切节点）"
                        }
                        let allowForce = (code != "ASSIGNED_EXTERNAL_BLOCKED")
                        let hasVisibleMain = NSApp.windows.contains { !($0 is HUDWindow) && $0.isVisible }
                        if hasVisibleMain {
                            self.blockedSwitchAlert = BlockedSwitchAlert(targetId: blockedTarget, title: alertTitle, message: err, cancelTitle: cancelTitle, allowForce: allowForce)
                        } else {
                            let alert = NSAlert()
                            alert.messageText = alertTitle
                            alert.informativeText = err
                            alert.alertStyle = allowForce ? .warning : .critical
                            alert.addButton(withTitle: cancelTitle)
                            if allowForce {
                                alert.addButton(withTitle: "仍要强制启动")
                            }
                            NSApp.activate(ignoringOtherApps: true)
                            if allowForce && alert.runModal() == .alertSecondButtonReturn {
                                self.switchTo(blockedTarget, force: true)
                            }
                        }
                    }
                }
                return
            }
            let switchedLabel = (obj["switched_to"] as? String) ?? targetId
            let restarted = (obj["restarted"] as? Bool) ?? isSameAccountRestart
            DispatchQueue.main.async {
                self.isBusy = false
                if restarted {
                    self.showToast("已重启 \(switchedLabel) · 新 MCP/配置已生效", kind: .success)
                } else {
                    self.showToast("已切至 \(switchedLabel) · 新窗口直接 Cmd+V 继续", kind: .success)
                }
                self.refresh()
            }
        }
    }

    func setCooldown(_ accId: String, hours: Int) {
        runMutation(
            ["--cli-cooldown", accId, "\(hours)"],
            successToast: hours > 0 ? "已标记 \(accId) 冷却 \(hours) 小时" : "已恢复 \(accId) 为可用"
        )
    }

    func markExhaustedAndSwitch(from currentId: String, to nextId: String) {
        guard !isBusy, !currentId.isEmpty, !nextId.isEmpty, currentId != nextId else { return }
        runMutation(
            ["--cli-cooldown", currentId, "5"],
            successToast: "已将 \(currentId) 标为 5h 打满，正在切往 \(nextId)..."
        ) { [weak self] _ in
            self?.switchTo(nextId)
        }
    }

    func clearAllCooldowns() {
        runMutation(["--cli-clear-cooldowns"], successToast: "已一键解除全部账号冷却")
    }

    func addAccount(id: String, note: String, launchNow: Bool) {
        DispatchQueue.main.async { self.isBusy = true }
        runMutation(["--cli-add", id, note], successToast: "已创建隔离账号 \(id)") { [weak self] _ in
            if launchNow { self?.switchTo(id) }
        }
    }

    func deleteAccount(_ accId: String) {
        runMutation(["--cli-delete", accId], successToast: "已将 \(accId) 安全移入废纸篓")
    }

    func setAccountNode(_ accId: String, node: String) {
        runMutation(["--cli-set-account-node", accId, node], successToast: node.isEmpty ? "已解除账号专属节点绑定" : "已绑定专属节点：\(node)")
    }

    func updateNote(_ accId: String, note: String) {
        runMutation(["--cli-note", accId, note], successToast: "已更新 \(accId) 分组与备注")
    }

    func setModelTier(_ accId: String, tier: String) {
        let labels = [
            "auto": "自动探测",
            "g4_neon": "Gemini 4 Neon",
            "g4_carbon": "Gemini 4 Carbon",
            "g4": "Gemini 4",
            "g38": "Gemini 3.8",
        ]
        let name = labels[tier] ?? tier
        runMutation(["--cli-set-tier", accId, tier], successToast: "已将 \(accId) 标记为 \(name)")
    }

    func restoreHandoff(_ filename: String) {
        runMutation(["--cli-restore-handoff", filename], successToast: "已恢复 \(filename) 为当前交接单，接力词已复制")
    }

    func manageWorkspace(_ action: String, path: String) {
        let msg = action == "remove" ? "已移除工作区" : "已切换接力工作区：\(URL(fileURLWithPath: path).lastPathComponent)"
        runMutation(["--cli-workspaces", action, path], successToast: msg)
    }

    var topRecommendedAccount: AccountInfo? {
        guard let s = status else { return nil }
        if let topId = s.recommended_ids?.first {
            return s.accounts.first(where: { $0.id == topId })
        }
        return s.accounts.first(where: { $0.logged_in && !$0.running && $0.health != "cooldown" && !$0.isFlagged })
    }

    var recommendedAccounts: [AccountInfo] {
        guard let s = status else { return [] }
        if let ids = s.recommended_ids, !ids.isEmpty {
            let map = Dictionary(uniqueKeysWithValues: s.accounts.map { ($0.id, $0) })
            return ids.compactMap { map[$0] }
        }
        return s.accounts.filter { $0.logged_in && !$0.running && $0.health != "cooldown" && $0.app_exists && !$0.isFlagged }
    }

    // MARK: - Gemini App 原生槽位管理
    func refreshGemini(showFeedback: Bool = false) {
        cliQueue.async { [weak self] in
            guard let self = self else { return }
            let res = self.runCLISync(["--cli-gemini-status"], timeoutSec: 15.0)
            guard res.exitCode == 0,
                  let data = res.data,
                  let decoded = try? JSONDecoder().decode(GeminiStatusPayload.self, from: data) else {
                if showFeedback {
                    DispatchQueue.main.async { self.showToast("Gemini App 状态刷新失败", kind: .error) }
                }
                return
            }
            DispatchQueue.main.async {
                self.geminiStatus = decoded
                if showFeedback {
                    let cur = decoded.running_id.isEmpty ? "未运行" : decoded.running_id
                    self.showToast("Gemini App 已刷新 · 当前：\(cur)", kind: .success)
                }
            }
        }
    }

    func addGeminiAccount(id: String, note: String, launchNow: Bool) {
        DispatchQueue.main.async { self.isBusy = true }
        runMutation(["--cli-gemini-add", id, note], successToast: "已创建 Gemini App 账号 \(id)") { [weak self] _ in
            self?.refreshGemini(showFeedback: false)
            if launchNow { self?.switchGeminiTo(id) }
        }
    }

    func switchGeminiTo(_ targetId: String) {
        guard !isBusy else { return }
        DispatchQueue.main.async {
            self.isBusy = true
            self.showToast("正在唤醒 Gemini App...")
        }
        runMutation(["--cli-gemini-switch", targetId], successToast: "已打开 Gemini App · 交接单已更新并复制续接词") { [weak self] _ in
            self?.refreshGemini(showFeedback: false)
        }
    }

    func generateGeminiHandoff(note: String = "") {
        guard !isBusy else { return }
        DispatchQueue.main.async { self.isBusy = true }
        runMutation(["--cli-gemini-handoff", note], successToast: "已写入 HANDOFF_GEMINI.md 并复制带工作区路径的续接词（直接 Cmd+V）") { [weak self] _ in
            self?.refreshGemini(showFeedback: false)
        }
    }

    func syncGeminiAssets() {
        guard !isBusy else { return }
        DispatchQueue.main.async { self.isBusy = true }
        runMutation(["--cli-gemini-sync"], successToast: "", timeoutSec: 20.0) { [weak self] obj in
            let skillsLinked = obj["skills_linked"] as? Int ?? 0
            let bookmarksTotal = obj["bookmarks_total"] as? Int ?? 0
            let syncedSlots = obj["bookmarks_synced_slots"] as? [String] ?? []
            let mcpSynced = obj["mcp_synced"] as? Int ?? 0
            var parts: [String] = []
            parts.append("Skills +\(skillsLinked)")
            if bookmarksTotal > 0 {
                parts.append(syncedSlots.isEmpty ? "书签 \(bookmarksTotal) 目录" : "书签 \(bookmarksTotal) 目录（同步 \(syncedSlots.count) 槽）")
            }
            if mcpSynced > 0 {
                parts.append("MCP 更新 \(mcpSynced)")
            } else {
                parts.append("MCP 已对齐")
            }
            self?.showToast("Gemini 资产同步完成：\(parts.joined(separator: " · "))", kind: .success)
            self?.refreshGemini(showFeedback: false)
        }
    }

    func bindGeminiNativeEmail(slot: String, email: String) {
        guard !isBusy else { return }
        DispatchQueue.main.async { self.isBusy = true }
        let msg = email.isEmpty ? "已解除 \(slot) 的邮箱绑定" : "已将 \(slot) 绑定至 \(email)"
        runMutation(["--cli-gemini-bind", slot, email], successToast: msg) { [weak self] _ in
            self?.refreshGemini(showFeedback: false)
        }
    }

    func setGeminiNativeCooldown(slot: String, hours: Double) {
        guard !isBusy else { return }
        DispatchQueue.main.async { self.isBusy = true }
        let msg = hours <= 0 ? "已解除 \(slot) 手动冷却标记" : "已标记 \(slot) 本地冷却 \(Int(hours)) 小时"
        runMutation(["--cli-gemini-cooldown", slot, String(hours)], successToast: msg) { [weak self] _ in
            self?.refreshGemini(showFeedback: false)
        }
    }

    // MARK: - 全池本地只读用量看板与上下文健康度
    func refreshAnalytics(days: Int? = nil, account: String? = nil, showFeedback: Bool = false) {
        let targetDays = days ?? analyticsDays
        let targetAccount = account ?? analyticsAccount
        DispatchQueue.main.async {
            self.analyticsDays = targetDays
            self.analyticsAccount = targetAccount
            self.isLoadingAnalytics = true
        }
        analyticsQueue.async { [weak self] in
            guard let self = self else { return }
            var args = ["--cli-analytics", "--days", String(targetDays)]
            if !targetAccount.isEmpty {
                args.append(contentsOf: ["--account", targetAccount])
            }
            let res = self.runCLISync(args, timeoutSec: 25.0)
            guard res.exitCode == 0,
                  let data = res.data,
                  let decoded = try? JSONDecoder().decode(AnalyticsPayload.self, from: data) else {
                DispatchQueue.main.async {
                    self.isLoadingAnalytics = false
                    if showFeedback { self.showToast("用量看板刷新失败", kind: .error) }
                }
                return
            }
            DispatchQueue.main.async {
                self.analytics = decoded
                self.isLoadingAnalytics = false
                self.checkHighContextNotification(decoded)
                if showFeedback {
                    self.showToast("用量看板已刷新（耗时 \(decoded.elapsed_ms)ms）", kind: .success)
                }
            }
        }
    }

    // MARK: - P2 跨账号全池历史对话全文检索
    func runCrossAccountSearch(query: String, account: String? = nil) {
        let trimmed = query.trimmingCharacters(in: .whitespacesAndNewlines)
        let targetAccount = account ?? searchAccount
        DispatchQueue.main.async {
            self.searchAccount = targetAccount
            if trimmed.isEmpty {
                self.searchPayload = nil
                self.isSearching = false
                return
            }
            self.isSearching = true
        }
        guard !trimmed.isEmpty else { return }
        netQueue.async { [weak self] in
            guard let self = self else { return }
            var args = ["--cli-search", trimmed, "--limit", "40"]
            if !targetAccount.isEmpty {
                args.append(contentsOf: ["--account", targetAccount])
            }
            let res = self.runCLISync(args, timeoutSec: 20.0)
            guard res.exitCode == 0,
                  let data = res.data,
                  let decoded = try? JSONDecoder().decode(SearchPayload.self, from: data) else {
                DispatchQueue.main.async {
                    self.isSearching = false
                    self.showToast("全池检索失败，请稍后重试", kind: .error)
                }
                return
            }
            DispatchQueue.main.async {
                self.searchPayload = decoded
                self.isSearching = false
            }
        }
    }

    func refreshBrowserGuard(showFeedback: Bool = false) {
        netQueue.async { [weak self] in
            guard let self = self else { return }
            let res = self.runCLISync(["--cli-list-ego-profiles"], timeoutSec: 12.0)
            guard res.exitCode == 0,
                  let data = res.data,
                  let decoded = try? JSONDecoder().decode(EgoProfilesResponse.self, from: data) else {
                if showFeedback {
                    DispatchQueue.main.async {
                        self.showToast("刷新 Ego Profile 列表失败", kind: .error)
                    }
                }
                return
            }
            DispatchQueue.main.async {
                self.egoProfiles = decoded.profiles
                self.watchLocks = decoded.watch_locks
                if showFeedback {
                    self.showToast("已刷新 \(decoded.profiles.count) 个 Ego Profile", kind: .success)
                }
            }
        }
    }

    func bindEgoProfile(_ accId: String, profileDir: String) {
        let msg = profileDir.isEmpty
            ? "已解绑 \(accId) 的专属 Ego Profile"
            : "已为 \(accId) 绑定专属 Ego Profile (\(profileDir))"
        runMutation(["--cli-bind-ego-profile", accId, profileDir], successToast: msg) { [weak self] _ in
            self?.refreshBrowserGuard(showFeedback: false)
            self?.refreshBrowserMatrix(showFeedback: false)
        }
    }

    func createCleanEgoProfile(_ accId: String) {
        runMutation(["--cli-create-ego-profile", accId], successToast: "已为 \(accId) 新建干净 1:1 Ego Profile 并绑定") { [weak self] _ in
            self?.refreshBrowserGuard(showFeedback: false)
            self?.refreshBrowserMatrix(showFeedback: false)
        }
    }

    func setAccountAssignment(_ accId: String, label: String) {
        let clean = label.trimmingCharacters(in: .whitespacesAndNewlines)
        let msg = clean.isEmpty ? "已恢复 \(accId) 参与本机自动接力" : "已将 \(accId) 设为「\(clean)」（移出本机接力池）"
        runMutation(["--cli-set-assignment", accId, clean], successToast: msg)
    }

    func markExhaustedAndRelay(_ accId: String, autoSwitch: Bool = true) {
        guard !accId.isEmpty else { return }
        runMutation(["--cli-mark-exhausted", accId], successToast: "已将 \(accId) 标为 0% 冷却并记录自校准样本") { [weak self] obj in
            guard let self = self else { return }
            if let calLim = obj["calibrated_limit_5h"] as? Int {
                self.showToast("\(accId) 已标冷却（5h 上限自校准为 \(calLim)）\(autoSwitch ? "，正在接力..." : "")", kind: .warning)
            }
            if autoSwitch {
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.35) {
                    self.switchTo("")
                }
            }
        }
    }

    func refreshEgressHealth(showFeedback: Bool = false) {
        netQueue.async { [weak self] in
            guard let self = self else { return }
            let res = self.runCLISync(["--cli-egress-health"], timeoutSec: 10.0)
            guard res.exitCode == 0,
                  let data = res.data,
                  let decoded = try? JSONDecoder().decode(EgressHealthPayload.self, from: data) else {
                if showFeedback {
                    DispatchQueue.main.async {
                        self.showToast("出口预检失败：后端未返回有效数据", kind: .error)
                    }
                }
                return
            }
            DispatchQueue.main.async {
                self.egressHealth = decoded
                self.checkEgressHealthNotification(decoded)
                if showFeedback {
                    self.showToast(decoded.summary, kind: decoded.ok ? .success : .warning)
                }
            }
        }
    }

    private func checkEgressHealthNotification(_ decoded: EgressHealthPayload) {
        guard !decoded.ok else {
            lastEgressAlertSig = ""
            return
        }
        let sig = "online=\(decoded.clash_online)|leaks=\(decoded.leaks.count)|split=\(decoded.split_nodes.count)"
        let now = Date()
        if sig == lastEgressAlertSig && now.timeIntervalSince(lastEgressAlertTime) < 1800 {
            return
        }
        lastEgressAlertSig = sig
        lastEgressAlertTime = now
        let msg: String
        if !decoded.clash_online {
            msg = "未检测到本地 Clash Verge 服务，请先确认代理在线再操作账号！"
        } else if !decoded.leaks.isEmpty {
            let hosts = decoded.leaks.prefix(2).joined(separator: "、")
            msg = "发现 AI 认证流量走 DIRECT 直连泄漏（\(hosts)），请立即到「健康与维护」点击「一键自愈」！"
        } else if decoded.split_nodes.count >= 2 {
            msg = "发现 AI 流量跨 \(decoded.split_nodes.count) 个出口节点分裂，请先自愈规则并避免此刻切号！"
        } else {
            msg = decoded.summary
        }
        sendSafeNotification(message: msg, title: "AGY Switch · 出口防风控预警")
    }

    func runEgressHeal() {
        guard !isHealingEgress else { return }
        isHealingEgress = true
        netQueue.async { [weak self] in
            guard let self = self else { return }
            let res = self.runCLISync(["--cli-egress-heal"], timeoutSec: 25.0)
            DispatchQueue.main.async {
                self.isHealingEgress = false
                if res.exitCode == 0,
                   let data = res.data,
                   let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] {
                    if let hObj = obj["health"],
                       let hData = try? JSONSerialization.data(withJSONObject: hObj),
                       let decoded = try? JSONDecoder().decode(EgressHealthPayload.self, from: hData) {
                        self.egressHealth = decoded
                    }
                    let ok = (obj["ok"] as? Bool) ?? false
                    self.showToast(ok ? "出口规则已自愈且无 DIRECT 泄漏" : "自愈已完成，请检查出口状态", kind: ok ? .success : .warning)
                } else {
                    self.showToast("出口自愈执行失败", kind: .error)
                }
            }
        }
    }

    func openEgoProfile(_ accId: String) {
        netQueue.async { [weak self] in
            guard let self = self else { return }
            let res = self.runCLISync(["--cli-open-ego-profile", accId], timeoutSec: 12.0)
            guard res.exitCode == 0,
                  let data = res.data,
                  let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
                DispatchQueue.main.async {
                    self.showToast("打开专属浏览器失败：后端无响应", kind: .error)
                }
                return
            }
            if let err = obj["error"] as? String, !err.isEmpty {
                DispatchQueue.main.async {
                    self.showToast(err, kind: .warning)
                }
                return
            }
            let displayName = (obj["display_name"] as? String) ?? accId
            DispatchQueue.main.async {
                let email = self.status?.accounts.first(where: { $0.id == accId })?.displayEmail ?? ""
                let targetDesc = email.isEmpty ? accId : email
                self.showToast("已启动 \(accId) 专属 Ego（\(displayName)）· 请仅登录 \(targetDesc)", kind: .success)
                self.sendSafeNotification(
                    message: "已打开 \(displayName)，此窗口仅限登录 \(targetDesc)，严禁混登其他 Google 账号！",
                    title: "AGY Switch · 1:1 防混登提醒"
                )
            }
        }
    }

    func setWatchLock(_ accId: String, hours: Double, reason: String = "") {
        var args = ["--cli-set-watch-lock", accId, String(format: "%.1f", hours)]
        if !reason.isEmpty {
            args.append(contentsOf: ["--reason", reason])
        }
        let msg = hours > 0
            ? "已为 \(accId) 开启 \(Int(hours.rounded()))h 高敏观察锁"
            : "已解除 \(accId) 的观察锁"
        runMutation(args, successToast: msg) { [weak self] _ in
            self?.refreshBrowserGuard(showFeedback: false)
            self?.refreshBrowserMatrix(showFeedback: false)
        }
    }

    func refreshBrowserMatrix(showFeedback: Bool = false) {
        netQueue.async { [weak self] in
            guard let self = self else { return }
            let res = self.runCLISync(["--cli-browser-matrix"], timeoutSec: 12.0)
            guard res.exitCode == 0,
                  let data = res.data,
                  let decoded = try? JSONDecoder().decode(BrowserMatrixPayload.self, from: data) else {
                if showFeedback {
                    DispatchQueue.main.async {
                        self.showToast("刷新浏览器隔离矩阵失败", kind: .error)
                    }
                }
                return
            }
            DispatchQueue.main.async {
                self.browserMatrix = decoded
                if let ego = decoded.browsers.first(where: { $0.browser == "ego" }) {
                    self.egoProfiles = ego.profiles
                }
                self.watchLocks = decoded.watch_locks
                if showFeedback {
                    self.showToast("已刷新 3 浏览器隔离矩阵", kind: .success)
                }
            }
        }
    }

    func bindTabbitAccount(_ email: String) {
        let msg = email.isEmpty ? "已清除 Tabbit Browser 主力 2 号绑定" : "已将 \(email) 绑定为 Tabbit Browser 主力 2 号"
        runMutation(["--cli-bind-tabbit", email], successToast: msg) { [weak self] _ in
            self?.refreshBrowserMatrix(showFeedback: false)
        }
    }

    func openBrowserProfile(browser: String, profileDir: String) {
        netQueue.async { [weak self] in
            guard let self = self else { return }
            let res = self.runCLISync(["--cli-open-browser", browser, profileDir], timeoutSec: 12.0)
            guard res.exitCode == 0,
                  let data = res.data,
                  let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
                DispatchQueue.main.async {
                    self.showToast("打开浏览器失败：后端无响应", kind: .error)
                }
                return
            }
            if let err = obj["error"] as? String, !err.isEmpty {
                DispatchQueue.main.async {
                    self.showToast(err, kind: .warning)
                }
                return
            }
            let pLabel = profileDir.isEmpty ? "默认窗口" : profileDir
            DispatchQueue.main.async {
                if browser == "ego" {
                    let egoProfs = self.browserMatrix?.browsers.first(where: { $0.browser == "ego" })?.profiles ?? self.egoProfiles
                    let boundAccId = egoProfs.first(where: { $0.dir_name == profileDir })?.boundAccountId ?? ""
                    let email = self.status?.accounts.first(where: { $0.id == boundAccId })?.displayEmail ?? ""
                    let targetDesc = !email.isEmpty ? email : (!boundAccId.isEmpty ? boundAccId : pLabel)
                    self.showToast("已打开 Ego（\(pLabel)）· 请仅登录 \(targetDesc)", kind: .success)
                    self.sendSafeNotification(
                        message: "已打开专属 Ego（\(pLabel)），此窗口仅限登录 \(targetDesc)，严禁混登其他 Google 账号！",
                        title: "AGY Switch · 1:1 防混登提醒"
                    )
                } else {
                    self.showToast("已打开 \(browser)（\(pLabel)）", kind: .success)
                }
            }
        }
    }

    func refreshTrafficLedger(hours: Int = 24, showFeedback: Bool = false) {
        DispatchQueue.main.async {
            self.isLoadingTrafficLedger = true
        }
        netQueue.async { [weak self] in
            guard let self = self else { return }
            let res = self.runCLISync(["--cli-traffic-summary", "--cli-traffic-hours", "\(hours)"], timeoutSec: 12.0)
            DispatchQueue.main.async {
                self.isLoadingTrafficLedger = false
            }
            guard res.exitCode == 0,
                  let data = res.data,
                  let decoded = try? JSONDecoder().decode(TrafficLedgerSummaryPayload.self, from: data) else {
                if showFeedback {
                    DispatchQueue.main.async {
                        self.showToast("刷新 Clash 流量账本失败", kind: .warning)
                    }
                }
                return
            }
            DispatchQueue.main.async {
                self.trafficLedger = decoded
                if showFeedback {
                    self.showToast("已刷新 Clash 双通道流量账本", kind: .success)
                }
            }
        }
    }

    func addDomainToVpsOffload(_ domain: String) {
        let trimmed = domain.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        netQueue.async { [weak self] in
            guard let self = self else { return }
            let res = self.runCLISync(["--cli-add-offload-domain", trimmed], timeoutSec: 12.0)
            guard res.exitCode == 0,
                  let data = res.data,
                  let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
                DispatchQueue.main.async {
                    self.showToast("追加分流规则失败：后端无响应", kind: .error)
                }
                return
            }
            let ok = (obj["ok"] as? Bool) ?? false
            let msg = (obj["message"] as? String) ?? (obj["error"] as? String) ?? (ok ? "已将 \(trimmed) 加入 VPS 大流量分流，请在 Clash Verge 刷新配置生效" : "追加分流规则失败")
            DispatchQueue.main.async {
                self.showToast(msg, kind: ok ? .success : .warning)
                if ok {
                    self.refreshTrafficLedger(showFeedback: false)
                }
            }
        }
    }

    // MARK: - Agy Powertools 协同检测、一键安装与一键优化
    func fetchPowertoolsStatus() {
        netQueue.async { [weak self] in
            guard let self = self else { return }
            let res = self.runCLISync(["--cli-powertools-status"], timeoutSec: 12.0)
            guard res.exitCode == 0, let data = res.data else { return }
            do {
                let decoded = try JSONDecoder().decode(PowertoolsStatusPayload.self, from: data)
                DispatchQueue.main.async {
                    self.powertoolsStatus = decoded
                }
            } catch {
                DispatchQueue.main.async {
                    self.lastDecodeError = "Powertools 状态解析失败：\(error.localizedDescription)"
                    self.showToast(self.lastDecodeError, kind: .error)
                }
            }
        }
    }

    func installPowertools() {
        guard !isInstallingPowertools else { return }
        isInstallingPowertools = true
        netQueue.async { [weak self] in
            guard let self = self else { return }
            let res = self.runCLISync(["--cli-powertools-install"], timeoutSec: 90.0)
            DispatchQueue.main.async {
                self.isInstallingPowertools = false
            }
            guard res.exitCode == 0,
                  let data = res.data,
                  let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
                DispatchQueue.main.async {
                    self.showToast("安装 Agy Powertools 失败：后端无响应", kind: .error)
                }
                return
            }
            let ok = (obj["ok"] as? Bool) ?? false
            let msg = (obj["message"] as? String) ?? (obj["error"] as? String) ?? (ok ? "已安装 Agy Powertools" : "安装失败")
            if let stObj = obj["status"],
               let stData = try? JSONSerialization.data(withJSONObject: stObj) {
                do {
                    let decoded = try JSONDecoder().decode(PowertoolsStatusPayload.self, from: stData)
                    DispatchQueue.main.async {
                        self.powertoolsStatus = decoded
                    }
                } catch {
                    DispatchQueue.main.async {
                        self.lastDecodeError = "Powertools 状态解析失败：\(error.localizedDescription)"
                        self.showToast(self.lastDecodeError, kind: .error)
                    }
                }
            } else {
                self.fetchPowertoolsStatus()
            }
            DispatchQueue.main.async {
                self.showToast(msg, kind: ok ? .success : .error)
            }
        }
    }

    func optimizePowertools(cleanCache: Bool = false) {
        guard !isOptimizingPowertools else { return }
        isOptimizingPowertools = true
        netQueue.async { [weak self] in
            guard let self = self else { return }
            let args = cleanCache ? ["--cli-powertools-optimize", "--clean-cache"] : ["--cli-powertools-optimize"]
            let res = self.runCLISync(args, timeoutSec: 25.0)
            DispatchQueue.main.async {
                self.isOptimizingPowertools = false
            }
            guard res.exitCode == 0,
                  let data = res.data,
                  let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
                DispatchQueue.main.async {
                    self.showToast("优化 Agy Powertools 失败：后端无响应", kind: .error)
                }
                return
            }
            let ok = (obj["ok"] as? Bool) ?? false
            let msg = (obj["message"] as? String) ?? (obj["error"] as? String) ?? (ok ? "协同配置已优化" : "优化失败")
            if let stObj = obj["status"],
               let stData = try? JSONSerialization.data(withJSONObject: stObj) {
                do {
                    let decoded = try JSONDecoder().decode(PowertoolsStatusPayload.self, from: stData)
                    DispatchQueue.main.async {
                        self.powertoolsStatus = decoded
                    }
                } catch {
                    DispatchQueue.main.async {
                        self.lastDecodeError = "Powertools 状态解析失败：\(error.localizedDescription)"
                        self.showToast(self.lastDecodeError, kind: .error)
                    }
                }
            } else {
                self.fetchPowertoolsStatus()
            }
            DispatchQueue.main.async {
                self.showToast(msg, kind: ok ? .success : .warning)
            }
        }
    }

    func fetchGovernanceSnapshot() {
        guard !isLoadingGovernance else { return }
        let days = max(1, governanceDays)
        isLoadingGovernance = true
        governanceError = nil
        netQueue.async { [weak self] in
            guard let self = self else { return }
            let res = self.runCLISync(["--cli-governance-snapshot", "--audit-days", "\(days)"], timeoutSec: 30.0)
            DispatchQueue.main.async {
                self.isLoadingGovernance = false
            }
            guard res.exitCode == 0, let data = res.data else {
                let errMsg = "治理体检失败（exit=\(res.exitCode)），请点击重试"
                DispatchQueue.main.async {
                    self.governanceError = errMsg
                    self.showToast(errMsg, kind: .error)
                }
                return
            }
            do {
                let decoded = try JSONDecoder().decode(GovernanceSnapshotPayload.self, from: data)
                DispatchQueue.main.async {
                    self.governanceSnapshot = decoded
                    self.governanceError = nil
                }
            } catch {
                let errMsg = "治理快照解析失败：\(error.localizedDescription)"
                DispatchQueue.main.async {
                    self.governanceError = errMsg
                    self.lastDecodeError = errMsg
                    self.showToast(errMsg, kind: .error)
                }
            }
        }
    }

    func exportCliManifests() {
        guard !isExportingCliManifest else { return }
        isExportingCliManifest = true
        netQueue.async { [weak self] in
            guard let self = self else { return }
            let res = self.runCLISync(["--cli-export-cli-manifest"], timeoutSec: 40.0)
            DispatchQueue.main.async {
                self.isExportingCliManifest = false
            }
            guard res.exitCode == 0 else {
                DispatchQueue.main.async {
                    self.showToast("导出 CLI 清单失败（exit=\(res.exitCode)）", kind: .error)
                }
                return
            }
            DispatchQueue.main.async {
                self.showToast("已刷新 M5 CLI 脱敏清单草案", kind: .success)
            }
            self.fetchGovernanceSnapshot()
        }
    }

    func applyMcpProfile(_ profileId: String, target: String = "master") {
        guard !isApplyingMcpProfile else { return }
        isApplyingMcpProfile = true
        netQueue.async { [weak self] in
            guard let self = self else { return }
            let res = self.runCLISync(
                ["--cli-mcp-profile-apply", profileId, "--profile-target", target],
                timeoutSec: 20.0
            )
            DispatchQueue.main.async {
                self.isApplyingMcpProfile = false
            }
            guard res.exitCode == 0, let data = res.data,
                  let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
                DispatchQueue.main.async {
                    self.showToast("MCP 场景切换失败（exit=\(res.exitCode)）", kind: .error)
                }
                return
            }
            let ok = (obj["ok"] as? Bool) ?? false
            let status = (obj["status"] as? String) ?? ""
            let name = (obj["profile_name"] as? String) ?? profileId
            let saved = (obj["est_saved_tokens"] as? Int) ?? 0
            DispatchQueue.main.async {
                if ok && status == "applied" {
                    let savedText = saved > 0 ? String(format: "，预计每轮省 %.1fK", Double(saved) / 1000.0) : ""
                    self.showToast("已切换至「\(name)」\(savedText)，请重启客户端生效", kind: .success)
                } else if ok && status == "noop" {
                    self.showToast("当前已是「\(name)」场景，无需写入", kind: .info)
                } else {
                    self.showToast("切换被安全拦截：\(status)", kind: .warning)
                }
            }
            self.fetchGovernanceSnapshot()
        }
    }

    func restoreLastMcpProfile(target: String = "master") {
        guard !isApplyingMcpProfile else { return }
        isApplyingMcpProfile = true
        netQueue.async { [weak self] in
            guard let self = self else { return }
            let res = self.runCLISync(
                ["--cli-mcp-profile-restore", "--profile-target", target],
                timeoutSec: 20.0
            )
            DispatchQueue.main.async {
                self.isApplyingMcpProfile = false
            }
            guard res.exitCode == 0, let data = res.data,
                  let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
                DispatchQueue.main.async {
                    self.showToast("回滚快照失败（exit=\(res.exitCode)）", kind: .error)
                }
                return
            }
            let ok = (obj["ok"] as? Bool) ?? false
            let status = (obj["status"] as? String) ?? ""
            DispatchQueue.main.async {
                if ok && status == "restored" {
                    self.showToast("已逐字节回滚至上次 MCP 快照，请重启客户端生效", kind: .success)
                } else if ok && status == "noop" {
                    self.showToast("当前配置已与最近快照一致", kind: .info)
                } else {
                    self.showToast("回滚未执行：\(status)", kind: .warning)
                }
            }
            self.fetchGovernanceSnapshot()
        }
    }

    func navigate(to tab: PrimaryNavTab) {
        DispatchQueue.main.async {
            self.requestedNavTab = tab
        }
    }

    func toggleMcpServer(_ serverName: String, enable: Bool, target: String = "master") {
        guard !isApplyingMcpProfile else { return }
        isApplyingMcpProfile = true
        let flag = enable ? "--enable" : "--disable"
        netQueue.async { [weak self] in
            guard let self = self else { return }
            let res = self.runCLISync(
                ["--cli-mcp-toggle", flag, serverName, "--profile-target", target],
                timeoutSec: 20.0
            )
            DispatchQueue.main.async {
                self.isApplyingMcpProfile = false
            }
            guard res.exitCode == 0, let data = res.data,
                  let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
                DispatchQueue.main.async {
                    self.showToast("切换 MCP「\(serverName)」失败（exit=\(res.exitCode)）", kind: .error)
                }
                return
            }
            let ok = (obj["ok"] as? Bool) ?? false
            let status = (obj["status"] as? String) ?? ""
            DispatchQueue.main.async {
                if ok && status == "applied" {
                    self.showToast("已\(enable ? "启用" : "停用")「\(serverName)」，请重启客户端生效", kind: .success)
                } else if ok && status == "noop" {
                    self.showToast("「\(serverName)」状态未变化", kind: .info)
                } else {
                    self.showToast("操作被拦截：\(status)", kind: .warning)
                }
            }
            self.fetchGovernanceSnapshot()
        }
    }

    func cleanMcpGhostCaches() {
        guard !isCleaningGhostCaches else { return }
        isCleaningGhostCaches = true
        netQueue.async { [weak self] in
            guard let self = self else { return }
            let res = self.runCLISync(["--cli-clean-ghost-caches"], timeoutSec: 20.0)
            DispatchQueue.main.async {
                self.isCleaningGhostCaches = false
            }
            guard res.exitCode == 0, let data = res.data,
                  let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
                DispatchQueue.main.async {
                    self.showToast("清理 MCP 幽灵缓存失败（exit=\(res.exitCode)）", kind: .error)
                }
                return
            }
            let cnt = (obj["cleaned_count"] as? Int) ?? 0
            DispatchQueue.main.async {
                if cnt > 0 {
                    self.showToast("已清理 \(cnt) 处孤立 MCP 幽灵缓存", kind: .success)
                } else {
                    self.showToast("未发现孤立 MCP 幽灵缓存", kind: .info)
                }
            }
            self.fetchGovernanceSnapshot()
        }
    }

    func copyRedactedDiagnosticReport() {
        netQueue.async { [weak self] in
            guard let self = self else { return }
            let res = self.runCLISync(["--cli-diagnostic-report"], timeoutSec: 30.0)
            guard res.exitCode == 0, let data = res.data,
                  let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
                  let md = obj["markdown"] as? String, !md.isEmpty else {
                DispatchQueue.main.async {
                    self.showToast("生成脱敏诊断报告失败（exit=\(res.exitCode)）", kind: .error)
                }
                return
            }
            DispatchQueue.main.async {
                NSPasteboard.general.clearContents()
                NSPasteboard.general.setString(md, forType: .string)
                self.showToast("已复制 19 项自动脱敏诊断报告（可直接粘贴至 GitHub Issue）", kind: .success)
            }
        }
    }
}
