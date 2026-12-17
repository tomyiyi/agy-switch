import Foundation
import SwiftUI

@MainActor
struct DiagnosticDrawerView: View {
    private typealias Command = AgyEngineBridge.DoctorCommand

    private enum State: Equatable {
        case idle, running, passed, failed, cancelled, parseError

        var title: String {
            switch self {
            case .idle: return "未运行"
            case .running: return "运行中"
            case .passed: return "通过"
            case .failed: return "未通过"
            case .cancelled: return "已中止"
            case .parseError: return "解析失败"
            }
        }

        var icon: String {
            switch self {
            case .idle: return "circle"
            case .running: return "clock"
            case .passed: return "checkmark.circle.fill"
            case .failed, .parseError: return "exclamationmark.circle.fill"
            case .cancelled: return "stop.circle"
            }
        }

        var color: Color {
            switch self {
            case .idle, .cancelled: return Theme.textSecondary
            case .running: return Theme.accent
            case .passed: return Theme.statusOk
            case .failed: return Theme.statusErr
            case .parseError: return Theme.statusWarn
            }
        }
    }

    private struct Report {
        var state: State = .idle
        var summary = ""
        var logs: [String] = []
        var droppedLogs = false
    }

    private struct Decoded: Sendable {
        let passed: Bool
        let summary: String
    }

    private struct InvalidReport: LocalizedError {
        let reason: String
        var errorDescription: String? { reason }
    }

    let scriptPath: String
    let bridge: AgyEngineBridge

    @Environment(\.colorSchemeContrast) private var contrast
    @State private var reports: [Command: Report] = [:]
    @State private var selected: Command = .doctor
    @State private var batchID: UUID?
    @State private var activeID: UUID?
    @State private var work: Task<Void, Never>?
    @State private var stopping = false

    init(scriptPath: String, bridge: AgyEngineBridge = .shared) {
        self.scriptPath = scriptPath
        self.bridge = bridge
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 12) {
                header
                ViewThatFits(in: .horizontal) {
                    HStack(spacing: 8) { lights }
                    VStack(alignment: .leading, spacing: 8) { lights }
                }
                details
            }
            .padding(16)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .background(Theme.cardBg)
        .onDisappear { closeDrawer() }
    }

    private var header: some View {
        HStack {
            Text("本地诊断")
                .font(Theme.cardTitleFont)
                .foregroundStyle(Theme.textPrimary)
                .accessibilityAddTraits(.isHeader)
            Spacer()
            if batchID != nil {
                Button(stopping ? "正在中止" : "中止") { stopCurrent() }
                    .disabled(stopping)
                    .tint(Theme.statusErr)
            } else {
                Button("一键三连自检") { start(Command.allCases) }
                    .tint(Theme.accent)
            }
        }
        .buttonStyle(.bordered)
    }

    @ViewBuilder
    private var lights: some View {
        ForEach(Command.allCases, id: \.self) { command in
            let state = reports[command]?.state ?? .idle
            VStack(alignment: .leading, spacing: 5) {
                Button { selected = command } label: {
                    Label(title(command) + " · " + state.title, systemImage: state.icon)
                        .font(Theme.metaFont)
                        .foregroundStyle(contrast == .increased ? Theme.textPrimary : state.color)
                        .fixedSize(horizontal: true, vertical: false)
                        .padding(.horizontal, 9)
                        .padding(.vertical, 6)
                        .agyGlassCapsule(tint: state.color, interactive: true)
                        .overlay(Capsule().strokeBorder(
                            selected == command ? Theme.accent : Theme.textSecondary.opacity(0.25),
                            lineWidth: contrast == .increased ? 2 : 1
                        ))
                }
                .buttonStyle(.plain)
                .accessibilityAddTraits(selected == command ? .isSelected : [])
                Button("运行此项") { start([command]) }
                    .font(Theme.metaFont)
                    .buttonStyle(.borderless)
                    .disabled(batchID != nil)
                    .accessibilityLabel("运行" + title(command))
            }
        }
    }

    private var details: some View {
        let report = reports[selected] ?? Report()
        return BentoCard(compact: true) {
            VStack(alignment: .leading, spacing: 10) {
                Text(title(selected) + " · 工程 JSON 摘要")
                    .font(Theme.cardTitleFont)
                    .foregroundStyle(Theme.textPrimary)
                    .accessibilityAddTraits(.isHeader)
                Text(report.summary.isEmpty ? report.state.title : report.summary)
                    .font(Theme.metaFont)
                    .foregroundStyle(Theme.textPrimary)
                    .textSelection(.enabled)
                    .frame(maxWidth: .infinity, alignment: .leading)

                Divider()

                Text("诊断日志")
                    .font(Theme.cardTitleFont)
                    .foregroundStyle(Theme.textPrimary)
                    .accessibilityAddTraits(.isHeader)
                ScrollView(.vertical) {
                    VStack(alignment: .leading, spacing: 4) {
                        if report.droppedLogs {
                            Text("显示最近日志，较早输出已折叠。")
                        }
                        Text(report.logs.isEmpty ? "暂无纯文本日志。当前后端的 JSON 通常在命令结束时一次返回。"
                             : report.logs.joined(separator: "\n"))
                            .textSelection(.enabled)
                    }
                    .font(Theme.monoMetaFont)
                    .foregroundStyle(contrast == .increased ? Theme.textPrimary : Theme.textSecondary)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(8)
                }
                .frame(height: 180)
                .background(Theme.subtleBg, in: RoundedRectangle(cornerRadius: 8))
            }
        }
    }

    private func title(_ command: Command) -> String {
        switch command {
        case .doctor: return "20 项体检"
        case .egressHealth: return "出口同源"
        case .phase1Audit: return "防风控审计"
        }
    }

    private func start(_ commands: [Command]) {
        guard batchID == nil, let first = commands.first else { return }
        let batch = UUID()
        batchID = batch
        selected = first
        stopping = false
        commands.forEach { reports[$0] = Report() }
        let path = scriptPath
        work = Task { @MainActor in
            defer {
                if batchID == batch {
                    activeID = nil
                    batchID = nil
                    stopping = false
                    work = nil
                }
            }
            for command in commands {
                guard batchID == batch, !Task.isCancelled else { break }
                let id = UUID()
                activeID = id
                reports[command] = Report(state: .running, summary: "采集本机诊断数据。")
                let (lines, sink) = AsyncStream<String>.makeStream(bufferingPolicy: .bufferingNewest(128))
                let reader = Task { @MainActor in
                    var jsonStarted = false
                    for await line in lines {
                        guard batchID == batch, activeID == id else { break }
                        let s = line.trimmingCharacters(in: .whitespacesAndNewlines)
                        if s.hasPrefix("{") || s.hasPrefix("[") && !s.hasPrefix("[INFO]") {
                            jsonStarted = true
                        }
                        if !jsonStarted, !s.isEmpty { appendLog(line, for: command) }
                    }
                }
                let result = await bridge.runDoctorStream(scriptPath: path, command: command,
                                                          runID: id) { line in
                    sink.yield(line)
                }
                sink.finish()
                await reader.value
                guard batchID == batch, activeID == id else { break }
                for line in result.stderr.split(whereSeparator: \.isNewline).suffix(80) {
                    appendLog("stderr · " + line, for: command)
                }
                if result.cancelled || Task.isCancelled {
                    set(command, .cancelled, "已中止；剩余项目未启动。")
                    break
                }
                if result.timedOut {
                    set(command, .failed, "诊断超时，未取得完整结果。")
                } else if result.exitCode != 0 {
                    set(command, .failed, "未取得结果（退出码 \(result.exitCode)）。详见日志。")
                } else {
                    let parsed = await Task.detached(priority: .userInitiated) {
                        Result { try Self.decode(result.stdout, command: command) }
                    }.value
                    guard batchID == batch, activeID == id else { break }
                    if Task.isCancelled {
                        set(command, .cancelled, "已中止；剩余项目未启动。")
                        break
                    }
                    switch parsed {
                    case .success(let value):
                        set(command, value.passed ? .passed : .failed, value.summary)
                    case .failure(let error):
                        set(command, .parseError, error.localizedDescription)
                    }
                }
            }
        }
    }

    private func stopCurrent() {
        stopping = true
        work?.cancel()
        if let id = activeID { Task { await bridge.cancelStream(runID: id) } }
    }

    private func closeDrawer() {
        stopCurrent()
        if let command = reports.first(where: { $0.value.state == .running })?.key {
            set(command, .cancelled, "抽屉已关闭；正在清理本次进程。")
        }
        batchID = nil
        activeID = nil
        work = nil
        stopping = false
    }

    private func appendLog(_ line: String, for command: Command) {
        var report = reports[command] ?? Report()
        report.logs.append(String(line.prefix(1000)))
        if report.logs.count > 120 {
            report.logs.removeFirst(report.logs.count - 120)
            report.droppedLogs = true
        }
        reports[command] = report
    }

    private func set(_ command: Command, _ state: State, _ summary: String) {
        var report = reports[command] ?? Report()
        report.state = state
        report.summary = summary
        reports[command] = report
    }

    private nonisolated static func decode(_ data: Data, command: Command) throws -> Decoded {
        guard let obj = try JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            throw InvalidReport(reason: "诊断回执不是单一 JSON 对象。stdout 没有被当作成功。")
        }
        switch command {
        case .doctor:
            guard let checks = obj["checks"] as? [[String: Any]], !checks.isEmpty else {
                throw InvalidReport(reason: "体检回执缺少 checks。")
            }
            var clean = 0
            var warnings = 0
            var errors = 0
            var details: [String] = []
            for check in checks {
                guard let name = check["name"] as? String, let status = check["status"] as? String
                else { throw InvalidReport(reason: "存在缺少名称或状态的体检项。") }
                switch status {
                case "ok": clean += 1
                case "warn": warnings += 1
                case "error": errors += 1
                default: throw InvalidReport(reason: "存在未识别的体检状态。")
                }
                if status != "ok", details.count < 8 {
                    let detail = String((check["detail"] as? String ?? "").prefix(220))
                    details.append(name + (detail.isEmpty ? "" : "：" + detail))
                }
            }
            let complete = checks.count == 20
            let counts = "实收 \(checks.count)/20 项：正常 \(clean)，警告 \(warnings)，失败 \(errors)。"
            let suffix = complete ? "" : "\n项目数不符，需检查后端版本。"
            return Decoded(passed: complete && warnings == 0 && errors == 0,
                           summary: ([counts + suffix] + details).joined(separator: "\n"))

        case .egressHealth:
            guard let ok = obj["ok"] as? Bool, let online = obj["clash_online"] as? Bool,
                  let node = obj["egress_node"] as? String, let count = obj["total_connections"] as? Int,
                  let leaks = obj["leaks"] as? [String], let nodes = obj["split_nodes"] as? [String],
                  let summary = obj["summary"] as? String else {
                throw InvalidReport(reason: "出口回执缺少必需字段。")
            }
            let sufficient = online && !node.isEmpty && count > 0
            let evidence = sufficient ? "\n仅代表本机连接快照，不证明公网连通。" : "\n连接证据不足，不标通过。"
            return Decoded(passed: ok && sufficient && leaks.isEmpty && nodes.count <= 1,
                           summary: String(summary.prefix(350)) + evidence)

        case .phase1Audit:
            guard let ok = obj["ok"] as? Bool,
                  obj["phase"] as? String == "phase1_read_only_audit",
                  let accounts = obj["accounts_and_cli"] as? [String: Any],
                  let drift = accounts["drift_summary"] as? [String: Any],
                  let count = accounts["account_count"] as? Int,
                  let differences = drift["mcp_drift_count"] as? Int,
                  let empty = drift["empty_config_count"] as? Int,
                  let broken = drift["broken_links_count"] as? Int,
                  let parse = drift["parse_error_count"] as? Int,
                  let burn = obj["burn_guard"] as? [String: Any],
                  let light = burn["overall_light"] as? String else {
                throw InvalidReport(reason: "一期审计回执缺少必需字段。")
            }
            let summary = "隔离实例 \(count)；MCP 漂移 \(differences)，空配置 \(empty)，断链 \(broken)，解析错误 \(parse)。烧额信号：\(light)。"
            return Decoded(passed: ok && count > 0 && differences == 0 && empty == 0 &&
                           broken == 0 && parse == 0 && light.lowercased() == "green", summary: summary)
        }
    }
}
