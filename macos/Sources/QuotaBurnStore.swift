import Cocoa
import Foundation
import SwiftUI

// MARK: - 阶段 1 省额止血数据模型（P0-1 WBU 显微镜 + P0-2 压缩拐点/无损交接 + P0-3 Eco-Code 守卫）

struct BurnBucketItem: Codable, Identifiable {
    let key: String
    let label: String
    let wbu: Double
    let share_pct: Double
    let evidence: String
    let action_hint: String
    let action_id: String

    var id: String { key }
}

struct RollingReleaseInfo: Codable {
    let has_pending_release: Bool
    let next_release_in_min: Int
    let next_release_wbu: Double
    let next_release_pct: Double
    let next_release_origin_hm: String
    let summary: String
}

struct BurnActivityInfo: Codable {
    let is_actively_working: Bool
    let idle_sec: Int?
    let should_alert_low_quota: Bool
    let suppress_reason: String
}

struct CacheTTLInfo: Codable {
    let state: String          // light / warm / expiring / cold
    let remain_sec: Int
    let label: String
    let context_tokens: Int
    let latest_session_id: String
}

struct CompactInflectionInfo: Codable {
    let ok: Bool
    let state: String          // hold / suggest / urgent
    let headline: String
    let context_tokens: Int
    let avg_recent_tool_delta: Double
    let active_images: Int
    let triggers: [String]
    let estimated_wbu_savings: Double
    let compact_prompt: String
}

struct FullGuardInfo: Codable {
    let active: Bool
    let elapsed_min: Int
    let guard_minutes: Int?
    let should_remind_fallback: Bool
    let message: String?
}

struct McpModeEstimateInfo: Codable {
    let ok: Bool
    let status: String
    let target: String
    let read_target: String?
    let write_allowed: Bool?
    let write_target: String?
    let est_tokens_per_turn: Int
    let enabled_count: Int?
    let disabled_count: Int?
    let semantic_mode: String  // eco-code / dev / full / custom / unknown
    let eco_est_tokens: Int?
    let est_save_to_eco: Int?
    let full_guard: FullGuardInfo
}

struct BurnMicroscopePayload: Codable {
    let ok: Bool
    let schema_version: String
    let is_estimated: Bool?
    let data_status: String?
    let account_id: String
    let scanned_sessions: Int
    let total_wbu_5h: Double
    let window_budget_wbu: Double
    let used_pct_5h: Double
    let remain_pct_5h: Double
    let turns_5h: Int
    let user_turns_5h: Int
    let top_culprit: String
    let top_culprit_summary: String
    let buckets: [BurnBucketItem]
    let rolling_release: RollingReleaseInfo
    let activity: BurnActivityInfo
    let cache_ttl: CacheTTLInfo
    let compact_inflection: CompactInflectionInfo?
    let mcp_mode: McpModeEstimateInfo?
}

struct SmartHandoffPayload: Codable {
    let ok: Bool
    let handoff_path: String
    let written: Bool
    let char_count: Int
    let max_chars: Int
    let cold_start_prompt: String
    let copied_to_clipboard: Bool?
}

struct McpModeApplyPayload: Codable {
    let ok: Bool
    let status: String
    let profile_id: String?
    let before_est_tokens: Int?
    let after_est_tokens: Int?
    let delta_est_tokens: Int?
    let requires_restart: Bool?
}

// MARK: - 独立烧额状态域（不往 88KB SwitchStore.swift 堆砌状态）

@MainActor
final class QuotaBurnStore: ObservableObject {
    static let shared = QuotaBurnStore()

    @Published var payload: BurnMicroscopePayload?
    @Published var isLoading: Bool = false
    @Published var isSwitchingMode: Bool = false
    @Published var isPreparingHandoff: Bool = false
    @Published var errorMessage: String = ""
    @Published var statusFeedback: String = ""

    private var refreshGeneration: Int = 0
    private var lastNotifiedFullGuardKey: String = ""
    private var fullGuardTimer: Timer?

    init() {
        // 仅在 full_guard.active 时 5 分钟纯本地只读复核，首次超 45 分钟发一次去重系统通知（绝不自动回切）
        fullGuardTimer = Timer.scheduledTimer(withTimeInterval: 300, repeats: true) { [weak self] _ in
            Task { @MainActor in
                guard let self, let p = self.payload, p.mcp_mode?.full_guard.active == true else { return }
                self.refresh(accountId: p.account_id)
            }
        }
    }

    private func emitOneShotFullGuardNotificationIfNeeded(_ p: BurnMicroscopePayload) {
        guard let fg = p.mcp_mode?.full_guard, fg.should_remind_fallback else { return }
        let key = "\(p.account_id):\(fg.elapsed_min / 45)"
        guard key != lastNotifiedFullGuardKey else { return }
        lastNotifiedFullGuardKey = key
        let msg = (fg.message ?? "Full 重型模式已超过 45 分钟，建议退回 Eco-Code").replacingOccurrences(of: "\"", with: "'")
        Task.detached(priority: .utility) {
            let proc = Process()
            proc.executableURL = URL(fileURLWithPath: "/usr/bin/osascript")
            proc.arguments = ["-e", "display notification \"\(msg)\" with title \"AGY Switch 省额守卫\""]
            try? proc.run()
        }
    }

    private nonisolated static func locateServerScript() -> String {
        if let resPath = Bundle.main.resourcePath {
            let bundled = (resPath as NSString).appendingPathComponent("server.py")
            if FileManager.default.fileExists(atPath: bundled) {
                return bundled
            }
        }
        let devPath = NSString(string: "~/Desktop/workspace/agy-switch/server.py").expandingTildeInPath
        if FileManager.default.fileExists(atPath: devPath) {
            return devPath
        }
        return "/Applications/AGY Switch.app/Contents/Resources/server.py"
    }

    private nonisolated static func runCLI(_ args: [String]) -> (exitCode: Int32, stdout: Data, stderr: String) {
        let script = locateServerScript()
        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
        proc.arguments = [script] + args

        var env = ProcessInfo.processInfo.environment
        if let home = env["HOME"], home.contains("/.antigravity_multi_instances/") {
            if let base = home.components(separatedBy: "/.antigravity_multi_instances/").first, !base.isEmpty {
                env["HOME"] = base
            }
        }
        proc.environment = env

        let outPipe = Pipe()
        let errPipe = Pipe()
        proc.standardOutput = outPipe
        proc.standardError = errPipe

        do {
            try proc.run()
        } catch {
            return (-1, Data(), error.localizedDescription)
        }

        let deadline = Date().addingTimeInterval(15.0)
        while proc.isRunning && Date() < deadline {
            Thread.sleep(forTimeInterval: 0.05)
        }
        if proc.isRunning {
            proc.terminate()
            return (-2, Data(), "本地分析子进程超时 (15s)")
        }

        let outData = outPipe.fileHandleForReading.readDataToEndOfFile()
        let errData = errPipe.fileHandleForReading.readDataToEndOfFile()
        proc.waitUntilExit()
        let errText = String(data: errData, encoding: .utf8) ?? ""
        return (proc.terminationStatus, outData, errText)
    }

    func refresh(accountId: String = "") {
        refreshGeneration += 1
        let gen = refreshGeneration
        isLoading = true
        errorMessage = ""

        var args = ["--cli-burn-microscope"]
        if !accountId.isEmpty {
            args.append(contentsOf: ["--account-id", accountId])
        }

        Task.detached(priority: .userInitiated) {
            let res = Self.runCLI(args)
            await MainActor.run {
                // 切号竞态保护：只接收最新一代请求回执，丢弃过期结果
                guard gen == self.refreshGeneration else { return }
                self.isLoading = false
                guard res.exitCode == 0, !res.stdout.isEmpty else {
                    self.errorMessage = res.stderr.isEmpty ? "烧额显微镜读取失败 (exit \(res.exitCode))" : res.stderr
                    return
                }
                do {
                    let decoded = try JSONDecoder().decode(BurnMicroscopePayload.self, from: res.stdout)
                    self.payload = decoded
                    self.errorMessage = ""
                    self.emitOneShotFullGuardNotificationIfNeeded(decoded)
                } catch {
                    self.errorMessage = "烧额快照解码失败：\(error.localizedDescription)"
                }
            }
        }
    }

    func copyCompactPrompt() {
        guard let prompt = payload?.compact_inflection?.compact_prompt, !prompt.isEmpty else {
            statusFeedback = "暂无可复制的压缩指令"
            return
        }
        let pb = NSPasteboard.general
        pb.clearContents()
        pb.setString(prompt, forType: .string)
        statusFeedback = "已复制黄金 /compact 指令，回到对话框直接粘贴发送"
    }

    func applySemanticMode(_ mode: String, writeTarget: String, writeAllowed: Bool, onDone: ((String) -> Void)? = nil) {
        guard writeAllowed, !writeTarget.isEmpty else {
            let msg = "当前账号共享主模板（只读回退），请前往「省额中心」显式选择主模板调整"
            errorMessage = msg
            onDone?(msg)
            return
        }
        guard !isSwitchingMode else { return }
        isSwitchingMode = true
        errorMessage = ""
        let args = ["--cli-mcp-mode", mode, "--profile-target", writeTarget]

        Task.detached(priority: .userInitiated) {
            let res = Self.runCLI(args)
            await MainActor.run {
                self.isSwitchingMode = false
                guard res.exitCode == 0, !res.stdout.isEmpty else {
                    let msg = res.stderr.isEmpty ? "模式切换失败 (exit \(res.exitCode))" : res.stderr
                    self.errorMessage = msg
                    onDone?(msg)
                    return
                }
                do {
                    let decoded = try JSONDecoder().decode(McpModeApplyPayload.self, from: res.stdout)
                    if decoded.ok {
                        let delta = decoded.delta_est_tokens ?? 0
                        let deltaText = delta > 0
                            ? String(format: "，每轮预计降噪 -%.1fK", Double(delta) / 1000.0)
                            : ""
                        let restartHint = (decoded.requires_restart ?? true) ? "（已写盘，需重启当前 Antigravity 生效）" : "（已生效）"
                        let msg = "已写入 \(mode)\(deltaText)\(restartHint)"
                        self.statusFeedback = msg
                        onDone?(msg)
                        self.refresh(accountId: self.payload?.account_id ?? "")
                    } else if decoded.status.contains("instance_active") {
                        let msg = "该账号正在运行中（空闲门禁保护）：请先退出该账号或「交接并切号」后再切模式"
                        self.errorMessage = msg
                        onDone?(msg)
                    } else {
                        let msg = "模式切换未执行：\(decoded.status)"
                        self.errorMessage = msg
                        onDone?(msg)
                    }
                } catch {
                    let msg = "模式结果解码失败：\(error.localizedDescription)"
                    self.errorMessage = msg
                    onDone?(msg)
                }
            }
        }
    }

    func prepareSmartHandoff(accountId: String, toAccount: String, completion: @escaping (Bool, String) -> Void) {
        guard !isPreparingHandoff else { return }
        isPreparingHandoff = true
        errorMessage = ""

        var args = ["--cli-smart-handoff"]
        if !accountId.isEmpty {
            args.append(contentsOf: ["--account-id", accountId])
        }
        if !toAccount.isEmpty {
            args.append(contentsOf: ["--to-account", toAccount])
        }

        Task.detached(priority: .userInitiated) {
            let res = Self.runCLI(args)
            await MainActor.run {
                self.isPreparingHandoff = false
                guard res.exitCode == 0, !res.stdout.isEmpty else {
                    let msg = res.stderr.isEmpty ? "无损交接生成失败 (exit \(res.exitCode))" : res.stderr
                    self.errorMessage = msg
                    completion(false, msg)
                    return
                }
                do {
                    let decoded = try JSONDecoder().decode(SmartHandoffPayload.self, from: res.stdout)
                    if decoded.ok {
                        let pb = NSPasteboard.general
                        pb.clearContents()
                        pb.setString(decoded.cold_start_prompt, forType: .string)
                        let msg = "已生成 \(decoded.char_count) 字 .agy_handoff.md 并复制冷启动恢复词"
                        self.statusFeedback = msg
                        completion(true, msg)
                    } else {
                        let msg = "交接生成返回异常"
                        self.errorMessage = msg
                        completion(false, msg)
                    }
                } catch {
                    let msg = "交接结果解码失败：\(error.localizedDescription)"
                    self.errorMessage = msg
                    completion(false, msg)
                }
            }
        }
    }
}
