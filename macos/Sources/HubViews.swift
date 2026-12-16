import Cocoa
import SwiftUI

// MARK: - v8.5 极简 6 栏一级导航枚举
enum PrimaryNavTab: String, CaseIterable, Identifiable {
    case dashboard = "仪表盘"
    case accounts = "账号与通道"
    case browserAccounts = "浏览器账号"
    case assets = "资产与规则"
    case search = "会话检索"
    case health = "健康与维护"
    case settings = "系统设置"
    case about = "关于"

    var id: String { rawValue }

    var icon: String {
        switch self {
        case .dashboard: return "square.grid.2x2"
        case .accounts: return "person.2"
        case .browserAccounts: return "globe"
        case .assets: return "shippingbox"
        case .search: return "magnifyingglass"
        case .health: return "wrench.and.screwdriver"
        case .settings: return "gearshape"
        case .about: return "info.circle"
        }
    }
}

// MARK: - 通用极简双色顶部分段条
private struct HubSegmentBar<Tab: Hashable & Identifiable>: View {
    let title: String
    let items: [(Tab, String)]
    @Binding var selection: Tab

    var body: some View {
        HStack(spacing: 12) {
            Text(title)
                .font(.system(size: 14, weight: .semibold))
                .foregroundStyle(Theme.textPrimary)
                .lineLimit(1)

            HStack(spacing: 4) {
                ForEach(items, id: \.0.id) { item, label in
                    let active = (selection == item)
                    Button {
                        withAnimation(.easeInOut(duration: 0.16)) {
                            selection = item
                        }
                    } label: {
                        Text(label)
                            .font(.system(size: 12, weight: active ? .semibold : .regular))
                            .foregroundStyle(active ? Theme.textPrimary : Theme.textSecondary)
                            .padding(.horizontal, 11)
                            .padding(.vertical, 5)
                            .background(
                                RoundedRectangle(cornerRadius: 7, style: .continuous)
                                    .fill(active ? Theme.cardBg : Color.clear)
                            )
                            .overlay(
                                RoundedRectangle(cornerRadius: 7, style: .continuous)
                                    .stroke(active ? Theme.border : Color.clear, lineWidth: 1)
                            )
                    }
                    .buttonStyle(.plain)
                }
            }
            .padding(3)
            .background(
                RoundedRectangle(cornerRadius: 9, style: .continuous)
                    .fill(Theme.subtleBg)
            )

            Spacer(minLength: 0)
        }
        .padding(.horizontal, 20)
        .padding(.vertical, 10)
        .background(Theme.canvasBg)
        .overlay(alignment: .bottom) {
            Rectangle()
                .fill(Theme.border)
                .frame(height: 1)
        }
    }
}

// MARK: - ② 账号与通道（Antigravity 池 / Gemini 原生槽位 / 专题 Lane 监控）
struct AccountsHubView: View {
    @ObservedObject var store: SwitchStore
    @State private var subTab: SubTab = .antigravity

    enum SubTab: String, Identifiable {
        case antigravity
        case gemini
        case lanes
        var id: String { rawValue }
    }

    var body: some View {
        VStack(spacing: 0) {
            HubSegmentBar(
                title: "账号与通道",
                items: [
                    (.antigravity, "Antigravity 池"),
                    (.gemini, "Gemini 原生槽位"),
                    (.lanes, "专题 Lane 监控"),
                ],
                selection: $subTab
            )

            Group {
                switch subTab {
                case .antigravity:
                    AccountsView(store: store)
                case .gemini:
                    GeminiAppView(store: store)
                case .lanes:
                    LanesBoardCard()
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
        .background(Theme.canvasBg)
    }
}

// MARK: - 专题 Lane 只读监控视图（直读本地 lanes.json 与 bridge_history.jsonl）
struct LanesBoardCard: View {
    private struct LaneEntry: Identifiable {
        let slug: String
        let name: String
        let brief: String
        let conversationId: String
        let conversationTitle: String
        let workspaceDir: String
        let outboxDir: String
        let runCount: Int

        var id: String { slug }
        var isBound: Bool { !conversationId.isEmpty }
    }

    @State private var lanes: [LaneEntry] = []
    @State private var lastLoaded: String = ""

    private var lanesRegistryURL: URL {
        URL(fileURLWithPath: NSHomeDirectory())
            .appendingPathComponent("Desktop/workspace/gemini-lanes/lanes.json")
    }

    private var bridgeHistoryURL: URL {
        URL(fileURLWithPath: NSHomeDirectory())
            .appendingPathComponent(".agy-switch/bridge_history.jsonl")
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: Theme.sectionGap) {
                HStack(alignment: .center) {
                    VStack(alignment: .leading, spacing: 3) {
                        Text("专题 Lane 并发通道（\(lanes.count)）")
                            .font(Theme.heroTitleFont)
                            .foregroundStyle(Theme.textPrimary)
                        Text("纯本地只读监测 ~/Desktop/workspace/gemini-lanes/lanes.json · 零云端请求")
                            .font(Theme.metaFont)
                            .foregroundStyle(Theme.textSecondary)
                    }
                    Spacer()
                    if !lastLoaded.isEmpty {
                        Text("刷新于 \(lastLoaded)")
                            .font(Theme.metaFont)
                            .foregroundStyle(Theme.textSecondary)
                    }
                    Button {
                        reloadLanes()
                    } label: {
                        Label("刷新", systemImage: "arrow.clockwise")
                    }
                    .buttonStyle(SubtlePillButtonStyle())
                }

                if lanes.isEmpty {
                    BentoCard {
                        VStack(alignment: .leading, spacing: 6) {
                            Text("暂未检测到专题通道配置")
                                .font(Theme.cardTitleFont)
                                .foregroundStyle(Theme.textPrimary)
                            Text("确认 \(lanesRegistryURL.path) 存在后点击刷新。")
                                .font(Theme.metaFont)
                                .foregroundStyle(Theme.textSecondary)
                        }
                    }
                } else {
                    let cols = Array(repeating: GridItem(.flexible(), spacing: Theme.gridGap), count: 2)
                    LazyVGrid(columns: cols, spacing: Theme.gridGap) {
                        ForEach(lanes) { lane in
                            BentoCard(topAccent: lane.isBound ? Theme.statusOk : nil, compact: true) {
                                VStack(alignment: .leading, spacing: 10) {
                                    HStack(alignment: .center) {
                                        Text(lane.name.isEmpty ? lane.slug : lane.name)
                                            .font(Theme.cardTitleFont)
                                            .foregroundStyle(Theme.textPrimary)
                                            .lineLimit(1)
                                        Spacer(minLength: 6)
                                        StatusDot(
                                            color: lane.isBound ? Theme.statusOk : Theme.textSecondary.opacity(0.45),
                                            label: lane.isBound ? "已绑定对话" : "待绑定"
                                        )
                                    }

                                    Text(lane.brief.isEmpty ? "专题独立推进通道" : lane.brief)
                                        .font(Theme.metaFont)
                                        .foregroundStyle(Theme.textSecondary)
                                        .lineLimit(2)

                                    HStack(spacing: 8) {
                                        Text(lane.slug)
                                            .font(Theme.monoMetaFont)
                                            .foregroundStyle(Theme.textSecondary)
                                            .padding(.horizontal, 7)
                                            .padding(.vertical, 2.5)
                                            .background(Capsule().fill(Theme.subtleBg))

                                        if lane.runCount > 0 {
                                            Text("累计派单 \(lane.runCount) 次")
                                                .font(Theme.metaFont)
                                                .foregroundStyle(Theme.textSecondary)
                                        }

                                        Spacer(minLength: 4)

                                        if !lane.outboxDir.isEmpty {
                                            Button("打开产物") {
                                                NSWorkspace.shared.open(URL(fileURLWithPath: lane.outboxDir))
                                            }
                                            .buttonStyle(SubtlePillButtonStyle())
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }
            .padding(Theme.cardPadding)
        }
        .background(Theme.canvasBg)
        .onAppear { reloadLanes() }
    }

    private func reloadLanes() {
        var counts: [String: Int] = [:]
        if let rawHist = try? String(contentsOf: bridgeHistoryURL, encoding: .utf8) {
            for line in rawHist.split(separator: "\n") {
                guard let data = line.data(using: .utf8),
                      let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
                      let slug = obj["lane"] as? String,
                      !slug.isEmpty else { continue }
                counts[slug, default: 0] += 1
            }
        }

        var loaded: [LaneEntry] = []
        if let data = try? Data(contentsOf: lanesRegistryURL),
           let root = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
           let dict = root["lanes"] as? [String: [String: Any]] {
            for (slug, item) in dict {
                loaded.append(LaneEntry(
                    slug: slug,
                    name: item["name"] as? String ?? slug,
                    brief: item["brief"] as? String ?? "",
                    conversationId: item["conversation_id"] as? String ?? "",
                    conversationTitle: item["conversation_title"] as? String ?? "",
                    workspaceDir: item["workspace_dir"] as? String ?? "",
                    outboxDir: item["outbox_dir"] as? String ?? "",
                    runCount: counts[slug] ?? 0
                ))
            }
        }
        loaded.sort { $0.name.localizedStandardCompare($1.name) == .orderedAscending }
        lanes = loaded

        let f = DateFormatter()
        f.dateFormat = "HH:mm:ss"
        lastLoaded = f.string(from: Date())
    }
}

// MARK: - ③ 资产与规则（交接与接力 / MCP 与 Skills）
struct AssetsHubView: View {
    @ObservedObject var store: SwitchStore
    @State private var subTab: SubTab = .handoff

    enum SubTab: String, Identifiable {
        case handoff
        case mcpSkills
        var id: String { rawValue }
    }

    var body: some View {
        VStack(spacing: 0) {
            HubSegmentBar(
                title: "资产与规则",
                items: [
                    (.handoff, "交接与接力"),
                    (.mcpSkills, "MCP 与 Skills"),
                ],
                selection: $subTab
            )

            Group {
                switch subTab {
                case .handoff:
                    HandoffView(store: store)
                case .mcpSkills:
                    LocalAssetsOverviewView(store: store)
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
        .background(Theme.canvasBg)
    }
}

// MARK: - 本地 MCP 与 Skills 只读总览卡片
private struct LocalAssetsOverviewView: View {
    @ObservedObject var store: SwitchStore
    @State private var mcpServers: [String] = []
    @State private var activeSkillsCount: Int = 0
    @State private var curatedSkillsCount: Int = 0

    private var geminiDir: URL {
        URL(fileURLWithPath: NSHomeDirectory()).appendingPathComponent(".gemini")
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: Theme.sectionGap) {
                HStack {
                    VStack(alignment: .leading, spacing: 3) {
                        Text("本机 MCP 与精选 Skills")
                            .font(Theme.heroTitleFont)
                            .foregroundStyle(Theme.textPrimary)
                        Text("纯本地只读扫描 ~/.gemini 配置目录 · 支持一键同步至全账号池")
                            .font(Theme.metaFont)
                            .foregroundStyle(Theme.textSecondary)
                    }
                    Spacer()
                    Button("对齐反重力资产") {
                        store.syncSharedAssets()
                    }
                    .buttonStyle(SubtlePillButtonStyle())
                    .disabled(store.isBusy)

                    Button("同步 Gemini 资产") {
                        store.syncGeminiAssets()
                    }
                    .buttonStyle(PrimaryPillButtonStyle(compact: true, tint: Theme.accent))
                    .disabled(store.isBusy)
                }

                let cols = Array(repeating: GridItem(.flexible(), spacing: Theme.gridGap), count: 3)
                LazyVGrid(columns: cols, spacing: Theme.gridGap) {
                    BentoCard(topAccent: Theme.accent, compact: true) {
                        VStack(alignment: .leading, spacing: 6) {
                            Text("已配置 MCP 服务")
                                .font(Theme.metaFont)
                                .foregroundStyle(Theme.textSecondary)
                            Text("\(mcpServers.count)")
                                .font(Theme.kpiNumberFont)
                                .foregroundStyle(Theme.textPrimary)
                            Text("~/.gemini/settings.json")
                                .font(Theme.monoMetaFont)
                                .foregroundStyle(Theme.textSecondary)
                                .lineLimit(1)
                        }
                    }

                    BentoCard(compact: true) {
                        VStack(alignment: .leading, spacing: 6) {
                            Text("已启用 Skills")
                                .font(Theme.metaFont)
                                .foregroundStyle(Theme.textSecondary)
                            Text("\(activeSkillsCount)")
                                .font(Theme.kpiNumberFont)
                                .foregroundStyle(Theme.textPrimary)
                            Text("~/.gemini/skills")
                                .font(Theme.monoMetaFont)
                                .foregroundStyle(Theme.textSecondary)
                                .lineLimit(1)
                        }
                    }

                    BentoCard(compact: true) {
                        VStack(alignment: .leading, spacing: 6) {
                            Text("精选共享技能库")
                                .font(Theme.metaFont)
                                .foregroundStyle(Theme.textSecondary)
                            Text("\(curatedSkillsCount)")
                                .font(Theme.kpiNumberFont)
                                .foregroundStyle(Theme.textPrimary)
                            Text("~/.gemini/gemini_app_skills")
                                .font(Theme.monoMetaFont)
                                .foregroundStyle(Theme.textSecondary)
                                .lineLimit(1)
                        }
                    }
                }

                BentoCard {
                    VStack(alignment: .leading, spacing: 12) {
                        HStack {
                            Text("本地 MCP 服务清单")
                                .font(Theme.cardTitleFont)
                                .foregroundStyle(Theme.textPrimary)
                            Spacer()
                            Button("打开 ~/.gemini") {
                                NSWorkspace.shared.open(geminiDir)
                            }
                            .buttonStyle(SubtlePillButtonStyle())
                        }

                        if mcpServers.isEmpty {
                            Text("暂未在 ~/.gemini/settings.json 检测到 mcpServers 配置。")
                                .font(Theme.metaFont)
                                .foregroundStyle(Theme.textSecondary)
                        } else {
                            VStack(spacing: 8) {
                                ForEach(mcpServers, id: \.self) { name in
                                    HStack {
                                        Text(name)
                                            .font(Theme.monoMetaFont)
                                            .foregroundStyle(Theme.textPrimary)
                                        Spacer()
                                        StatusDot(color: Theme.statusOk, label: "已配置")
                                    }
                                    .padding(.vertical, 4)
                                }
                            }
                        }
                    }
                }
            }
            .padding(Theme.cardPadding)
        }
        .background(Theme.canvasBg)
        .onAppear { scanLocalAssets() }
    }

    private func scanLocalAssets() {
        let fm = FileManager.default
        let settingsURL = geminiDir.appendingPathComponent("settings.json")
        if let data = try? Data(contentsOf: settingsURL),
           let root = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
           let servers = root["mcpServers"] as? [String: Any] {
            mcpServers = servers.keys.sorted()
        } else {
            mcpServers = []
        }

        let skillsDir = geminiDir.appendingPathComponent("skills")
        let curatedDir = geminiDir.appendingPathComponent("gemini_app_skills")
        activeSkillsCount = ((try? fm.contentsOfDirectory(atPath: skillsDir.path)) ?? [])
            .filter { !$0.hasPrefix(".") }.count
        curatedSkillsCount = ((try? fm.contentsOfDirectory(atPath: curatedDir.path)) ?? [])
            .filter { !$0.hasPrefix(".") }.count
    }
}

// MARK: - ⑤ 健康与维护（18 项体检 / 用量看板 / 爆额与资产治理）
struct HealthHubView: View {
    @ObservedObject var store: SwitchStore
    @State private var subTab: SubTab = .governance

    enum SubTab: String, Identifiable {
        case governance
        case doctor
        case analytics
        var id: String { rawValue }
    }

    var body: some View {
        VStack(spacing: 0) {
            HubSegmentBar(
                title: "健康与维护",
                items: [
                    (.governance, "爆额与资产治理"),
                    (.doctor, "18 项防风控体检"),
                    (.analytics, "本机用量看板"),
                ],
                selection: $subTab
            )

            Group {
                switch subTab {
                case .governance:
                    GovernanceView(store: store)
                case .doctor:
                    DoctorView(store: store)
                case .analytics:
                    AnalyticsView(store: store)
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
        .background(Theme.canvasBg)
    }
}

// MARK: - ⑥ 系统设置（吸收原独立「关于」信息）
struct SettingsHubView: View {
    @ObservedObject var store: SwitchStore

    private var appVersion: String {
        Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? APP_VERSION
    }

    var body: some View {
        VStack(spacing: 0) {
            SettingsView(store: store)
            HStack(spacing: 10) {
                Text("AGY Switch v\(appVersion)")
                    .font(Theme.monoMetaFont)
                    .foregroundStyle(Theme.textPrimary)
                Text("· 纯本地零风控多号协调器 · 严禁云端 OAuth 轮询与反代")
                    .font(Theme.metaFont)
                    .foregroundStyle(Theme.textSecondary)
                    .lineLimit(1)
                Spacer()
            }
            .padding(.horizontal, 20)
            .padding(.vertical, 10)
            .background(Theme.cardBg)
            .overlay(alignment: .top) {
                Rectangle()
                    .fill(Theme.border)
                    .frame(height: 1)
            }
        }
        .background(Theme.canvasBg)
    }
}
