import Cocoa
import Foundation
import SwiftUI
import UniformTypeIdentifiers

// MARK: - P0-4 省额战果与 Gemini App 外包分流数据模型

struct McpNoiseReductionInfo: Codable {
    let current_est_tokens: Int
    let full_est_tokens: Int
    let saved_per_turn: Int
    let saved_today: Int
}

struct RecentBriefItem: Codable, Identifiable {
    let iso: String
    let source: String
    let saved_tokens_est: Int
    let brief_path: String
    var id: String { brief_path + iso }
}

struct GeminiOffloadSummaryInfo: Codable {
    let count_today: Int
    let count_total: Int
    let saved_tokens_today: Int
    let saved_tokens_total: Int
    let briefs_count: Int
    let recent_briefs: [RecentBriefItem]
}

struct RtkSavingsInfo: Codable {
    let available: Bool
    let saved_tokens: Int
    let commands: Int
}

struct SavingsSummaryPayload: Codable {
    let ok: Bool
    let schema_version: String
    let total_saved_tokens_today: Int
    let mcp_noise_reduction: McpNoiseReductionInfo
    let gemini_offload: GeminiOffloadSummaryInfo
    let rtk: RtkSavingsInfo
}

struct OffloadGeminiResultPayload: Codable {
    let ok: Bool
    let status: String
    let source: String?
    let orig_chars: Int?
    let brief_chars: Int?
    let saved_tokens_est: Int?
    let brief_path: String?
    let agy_read_hint: String?
    let reason: String?
}

// MARK: - 独立省额战果与分流状态域（不往 SwitchStore.swift 堆砌）

@MainActor
final class SavingsBridgeStore: ObservableObject {
    @Published var summary: SavingsSummaryPayload?
    @Published var isLoading: Bool = false
    @Published var isOffloading: Bool = false
    @Published var feedback: String = ""
    @Published var errorMessage: String = ""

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
        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
        proc.arguments = [locateServerScript()] + args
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
        let outData = outPipe.fileHandleForReading.readDataToEndOfFile()
        let errData = errPipe.fileHandleForReading.readDataToEndOfFile()
        proc.waitUntilExit()
        return (proc.terminationStatus, outData, String(data: errData, encoding: .utf8) ?? "")
    }

    func refreshSummary() {
        guard !isLoading else { return }
        isLoading = true
        errorMessage = ""

        Task.detached(priority: .userInitiated) {
            let res = Self.runCLI(["--cli-savings-summary"])
            await MainActor.run {
                self.isLoading = false
                guard res.exitCode == 0, !res.stdout.isEmpty else {
                    self.errorMessage = res.stderr.isEmpty ? "省额战果加载失败" : res.stderr
                    return
                }
                do {
                    self.summary = try JSONDecoder().decode(SavingsSummaryPayload.self, from: res.stdout)
                } catch {
                    self.errorMessage = "省额战果解码失败：\(error.localizedDescription)"
                }
            }
        }
    }

    func offloadClipboard(liveDispatch: Bool = false) {
        var args = ["--cli-offload-gemini", "--offload-clipboard"]
        if liveDispatch {
            args.append("--offload-live")
        }
        runOffload(args: args)
    }

    func offloadFiles(_ urls: [URL], liveDispatch: Bool = false) {
        guard !urls.isEmpty else { return }
        var args = ["--cli-offload-gemini"]
        for u in urls {
            args.append(contentsOf: ["--offload-file", u.path])
        }
        if liveDispatch {
            args.append("--offload-live")
        }
        runOffload(args: args)
    }

    private func runOffload(args: [String]) {
        guard !isOffloading else { return }
        isOffloading = true
        errorMessage = ""
        feedback = ""

        Task.detached(priority: .userInitiated) {
            let res = Self.runCLI(args)
            await MainActor.run {
                self.isOffloading = false
                guard res.exitCode == 0, !res.stdout.isEmpty else {
                    self.errorMessage = res.stderr.isEmpty ? "外包分流失败 (exit \(res.exitCode))" : res.stderr
                    return
                }
                do {
                    let decoded = try JSONDecoder().decode(OffloadGeminiResultPayload.self, from: res.stdout)
                    if decoded.ok {
                        if let hint = decoded.agy_read_hint, !hint.isEmpty {
                            let pb = NSPasteboard.general
                            pb.clearContents()
                            pb.setString(hint, forType: .string)
                        }
                        let savedK = Double(decoded.saved_tokens_est ?? 0) / 1000.0
                        self.feedback = String(
                            format: "已落盘精简简报（约省 %.1fK tokens），读取指令已写入剪贴板",
                            savedK
                        )
                        self.refreshSummary()
                    } else {
                        self.errorMessage = decoded.reason ?? "外包分流未执行：\(decoded.status)"
                    }
                } catch {
                    self.errorMessage = "外包回执解码失败：\(error.localizedDescription)"
                }
            }
        }
    }
}

// MARK: - 复用原语 1：省额中心顶部 3 战果 KPI + Gemini App 外包分流阀

struct SavingsKpiRibbon: View {
    @StateObject private var bridgeStore = SavingsBridgeStore()
    @State private var isDropTargeted = false

    private func fmtK(_ tokens: Int) -> String {
        if tokens >= 1_000_000 {
            return String(format: "%.2fM", Double(tokens) / 1_000_000.0)
        }
        if tokens >= 1_000 {
            return String(format: "%.1fK", Double(tokens) / 1_000.0)
        }
        return "\(tokens)"
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(alignment: .top, spacing: 12) {
                kpiTile(
                    icon: "sparkles",
                    color: Theme.statusOk,
                    title: "今日累计省额",
                    value: fmtK(bridgeStore.summary?.total_saved_tokens_today ?? 0),
                    sub: "MCP 降噪 + Gemini 分流 + rtk"
                )
                kpiTile(
                    icon: "slider.horizontal.below.rectangle",
                    color: Theme.accent,
                    title: "MCP 裁剪降噪",
                    value: "-\(fmtK(bridgeStore.summary?.mcp_noise_reduction.saved_per_turn ?? 0))/轮",
                    sub: "当前底噪 \(fmtK(bridgeStore.summary?.mcp_noise_reduction.current_est_tokens ?? 0))/轮"
                )
                kpiTile(
                    icon: "paperplane.circle.fill",
                    color: DS.brandPurple,
                    title: "Gemini 外包 + rtk",
                    value: "\(bridgeStore.summary?.gemini_offload.count_total ?? 0) 次分流",
                    sub: "简报 \(bridgeStore.summary?.gemini_offload.briefs_count ?? 0) 份 · rtk 省 \(fmtK(bridgeStore.summary?.rtk.saved_tokens ?? 0))"
                )
            }
            .fixedSize(horizontal: false, vertical: true)

            // Gemini App 省额分流快捷阀（支持一键剪贴板外包 + 拖放文件）
            HStack(spacing: 10) {
                Image(systemName: "tray.and.arrow.up")
                    .font(.system(size: 13, weight: .semibold))
                    .foregroundStyle(isDropTargeted ? Theme.statusOk : Theme.accent)
                VStack(alignment: .leading, spacing: 2) {
                    Text("AGY ↔ 本机 Gemini App 省额分流阀")
                        .font(.system(size: 12.5, weight: .semibold))
                        .foregroundStyle(Theme.textPrimary)
                    Text(isDropTargeted ? "松手立即压缩并落盘到 .agy_briefs/" : "将大日志/文档拖放到此处，或一键把剪贴板外包提炼为 <2KB 简报")
                        .font(.system(size: 11))
                        .foregroundStyle(Theme.textSecondary)
                        .lineLimit(1)
                }
                Spacer(minLength: 8)
                Button {
                    bridgeStore.offloadClipboard(liveDispatch: false)
                } label: {
                    HStack(spacing: 4) {
                        Image(systemName: "doc.on.clipboard")
                            .font(.system(size: 11, weight: .semibold))
                        Text(bridgeStore.isOffloading ? "提炼中…" : "外包剪贴板")
                            .font(.system(size: 11.5, weight: .semibold))
                    }
                    .foregroundStyle(.white)
                    .padding(.horizontal, 11)
                    .padding(.vertical, 6)
                    .background(Capsule().fill(Theme.accent))
                    .lineLimit(1)
                    .fixedSize(horizontal: true, vertical: false)
                }
                .buttonStyle(.plain)
                .disabled(bridgeStore.isOffloading)

                Button {
                    bridgeStore.refreshSummary()
                } label: {
                    Image(systemName: "arrow.clockwise")
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundStyle(Theme.textSecondary)
                        .padding(6)
                        .background(Circle().fill(Theme.subtleBg))
                }
                .buttonStyle(.plain)
                .disabled(bridgeStore.isLoading)
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 9)
            .background(
                RoundedRectangle(cornerRadius: 12, style: .continuous)
                    .fill(isDropTargeted ? Theme.statusOk.opacity(0.10) : Theme.cardBg)
                    .overlay(
                        RoundedRectangle(cornerRadius: 12, style: .continuous)
                            .stroke(isDropTargeted ? Theme.statusOk : Theme.border, lineWidth: isDropTargeted ? 1 : 0.5)
                    )
            )
            .onDrop(of: [UTType.fileURL], isTargeted: $isDropTargeted) { providers in
                for provider in providers {
                    _ = provider.loadObject(ofClass: URL.self) { url, _ in
                        guard let url else { return }
                        Task { @MainActor in
                            bridgeStore.offloadFiles([url], liveDispatch: false)
                        }
                    }
                }
                return true
            }

            if !bridgeStore.feedback.isEmpty {
                Text(bridgeStore.feedback)
                    .font(.system(size: 11, weight: .medium))
                    .foregroundStyle(Theme.statusOk)
                    .lineLimit(1)
            }
            if !bridgeStore.errorMessage.isEmpty {
                Text(bridgeStore.errorMessage)
                    .font(.system(size: 11, weight: .medium))
                    .foregroundStyle(Theme.statusErr)
                    .lineLimit(1)
            }
        }
        .padding(.horizontal, 20)
        .padding(.top, 12)
        .padding(.bottom, 6)
        .onAppear {
            if bridgeStore.summary == nil {
                bridgeStore.refreshSummary()
            }
        }
    }

    private func kpiTile(icon: String, color: Color, title: String, value: String, sub: String) -> some View {
        BentoCard(compact: true, fillHeight: true) {
            VStack(alignment: .leading, spacing: 5) {
                HStack(spacing: 6) {
                    Image(systemName: icon)
                        .font(.system(size: 12, weight: .semibold))
                        .foregroundStyle(color)
                    Text(title)
                        .font(.system(size: 11.5, weight: .medium))
                        .foregroundStyle(Theme.textSecondary)
                        .lineLimit(1)
                }
                Text(value)
                    .font(.system(size: 18, weight: .bold).monospacedDigit())
                    .foregroundStyle(Theme.textPrimary)
                    .lineLimit(1)
                Text(sub)
                    .font(.system(size: 10.5))
                    .foregroundStyle(Theme.textSecondary)
                    .lineLimit(1)
            }
        }
    }
}

// MARK: - 复用原语 2：320pt 轻量菜单栏 4 行省额速控条（零玻璃叠玻璃）

struct CompactMenuBarQuotaStrip: View {
    @ObservedObject var store: SwitchStore
    @StateObject private var burnStore = QuotaBurnStore()
    @StateObject private var bridgeStore = SavingsBridgeStore()

    private var activeAccountId: String {
        store.status?.accounts.first(where: { $0.running })?.id ?? ""
    }

    private func ttlColor(_ state: String) -> Color {
        switch state {
        case "warm": return Theme.statusOk
        case "expiring": return Theme.statusWarn
        case "cold": return Theme.statusErr
        default: return Theme.textSecondary
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 7) {
            if let p = burnStore.payload {
                // Row 1: 5h WBU 余量 + 回血预告
                HStack(spacing: 6) {
                    Text(String(format: "5h WBU 余 %.0f%%", p.remain_pct_5h))
                        .font(.system(size: 11, weight: .semibold).monospacedDigit())
                        .foregroundStyle(p.remain_pct_5h <= 20 ? Theme.statusErr : Theme.statusOk)
                        .lineLimit(1)
                        .fixedSize(horizontal: true, vertical: false)
                    Spacer(minLength: 4)
                    HStack(spacing: 4) {
                        Circle()
                            .fill(ttlColor(p.cache_ttl.state))
                            .frame(width: 6, height: 6)
                        Text(p.cache_ttl.label)
                            .font(.system(size: 10.5, weight: .medium).monospacedDigit())
                            .foregroundStyle(ttlColor(p.cache_ttl.state))
                            .lineLimit(1)
                    }
                }

                // Row 2: 下一波回血倒计时
                Text(p.rolling_release.summary)
                    .font(.system(size: 10.5).monospacedDigit())
                    .foregroundStyle(Theme.textSecondary)
                    .lineLimit(1)

                // Row 3: Eco / Dev / Full 模式一键切换 + 底噪数字
                let curMode = p.mcp_mode?.semantic_mode ?? "custom"
                let target = p.mcp_mode?.target ?? "master"
                let estK = Double(p.mcp_mode?.est_tokens_per_turn ?? 0) / 1000.0
                HStack(spacing: 6) {
                    HStack(spacing: 2) {
                        miniModeBtn("eco-code", "Eco", curMode, target)
                        miniModeBtn("dev", "Dev", curMode, target)
                        miniModeBtn("full", "Full", curMode, target)
                    }
                    .padding(2)
                    .background(Capsule().fill(Theme.subtleBg))

                    Spacer(minLength: 4)

                    Text(String(format: "%.1fK/轮", estK))
                        .font(.system(size: 10.5, weight: .medium).monospacedDigit())
                        .foregroundStyle(estK <= 6.0 ? Theme.statusOk : Theme.textSecondary)
                        .lineLimit(1)
                }

                // Row 4: 黄金 /compact + 外包 Gemini 快捷按钮
                HStack(spacing: 6) {
                    Button {
                        burnStore.copyCompactPrompt()
                    } label: {
                        HStack(spacing: 3) {
                            Image(systemName: "scissors")
                                .font(.system(size: 10, weight: .semibold))
                            Text("黄金 /compact")
                                .font(.system(size: 10.5, weight: .semibold))
                        }
                        .foregroundStyle(Theme.accent)
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, 5)
                        .background(RoundedRectangle(cornerRadius: 7, style: .continuous).fill(Theme.accent.opacity(0.12)))
                    }
                    .buttonStyle(.plain)

                    Button {
                        bridgeStore.offloadClipboard(liveDispatch: false)
                    } label: {
                        HStack(spacing: 3) {
                            Image(systemName: "paperplane.fill")
                                .font(.system(size: 10, weight: .semibold))
                            Text(bridgeStore.isOffloading ? "提炼中…" : "外包 Gemini")
                                .font(.system(size: 10.5, weight: .semibold))
                        }
                        .foregroundStyle(DS.brandPurple)
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, 5)
                        .background(RoundedRectangle(cornerRadius: 7, style: .continuous).fill(DS.brandPurple.opacity(0.12)))
                    }
                    .buttonStyle(.plain)
                    .disabled(bridgeStore.isOffloading)
                }
            } else {
                HStack(spacing: 6) {
                    ProgressView().controlSize(.mini)
                    Text("加载 5h WBU 省额状态…")
                        .font(.system(size: 10.5))
                        .foregroundStyle(Theme.textSecondary)
                }
            }

            if !burnStore.statusFeedback.isEmpty {
                Text(burnStore.statusFeedback)
                    .font(.system(size: 10, weight: .medium))
                    .foregroundStyle(Theme.statusOk)
                    .lineLimit(1)
            } else if !bridgeStore.feedback.isEmpty {
                Text(bridgeStore.feedback)
                    .font(.system(size: 10, weight: .medium))
                    .foregroundStyle(Theme.statusOk)
                    .lineLimit(1)
            }
        }
        .padding(9)
        .background(
            RoundedRectangle(cornerRadius: 10, style: .continuous)
                .fill(Theme.subtleBg.opacity(0.65))
                .overlay(
                    RoundedRectangle(cornerRadius: 10, style: .continuous)
                        .stroke(Theme.border, lineWidth: 0.5)
                )
        )
        .onAppear {
            if burnStore.payload == nil {
                burnStore.refresh(accountId: activeAccountId)
            }
        }
    }

    private func miniModeBtn(_ id: String, _ title: String, _ cur: String, _ target: String) -> some View {
        let active = cur == id
        return Button {
            burnStore.applySemanticMode(id, target: target)
        } label: {
            Text(title)
                .font(.system(size: 10, weight: active ? .semibold : .medium))
                .foregroundStyle(active ? .white : Theme.textSecondary)
                .padding(.horizontal, 8)
                .padding(.vertical, 3)
                .background(Capsule().fill(active ? Theme.accent : Color.clear))
                .lineLimit(1)
                .fixedSize(horizontal: true, vertical: false)
        }
        .buttonStyle(.plain)
        .disabled(burnStore.isSwitchingMode)
    }
}
