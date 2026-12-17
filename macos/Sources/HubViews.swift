import Cocoa
import SwiftUI

// MARK: - 极简 3 主导航枚举（驾驶舱 / 省额中心 / 账号与安全；设置与关于移至底部 ⌘, Sheet）
enum PrimaryNavTab: String, CaseIterable, Identifiable {
    case dashboard = "驾驶舱"
    case governance = "省额中心"
    case accounts = "账号与安全"

    var id: String { rawValue }

    var icon: String {
        switch self {
        case .dashboard: return "square.grid.2x2"
        case .governance: return "flame"
        case .accounts: return "person.2.badge.key"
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

// MARK: - ③ 账号与安全（Antigravity 池 / 19 项防风控体检 / Gemini 槽位 / 浏览器防混登 / 会话检索 / 专题 Lane）
struct AccountsHubView: View {
    @ObservedObject var store: SwitchStore
    @State private var subTab: SubTab = .antigravity

    enum SubTab: String, Identifiable {
        case antigravity
        case doctor
        case gemini
        case browser
        case search
        case lanes
        var id: String { rawValue }
    }

    var body: some View {
        let errCount = (store.doctor?.checks ?? []).filter { $0.status == "error" }.count
        let doctorLabel = errCount > 0 ? "防风控体检 (\(errCount)异常)" : "19 项防风控体检"

        VStack(spacing: 0) {
            HubSegmentBar(
                title: "账号与安全",
                items: [
                    (.antigravity, "Antigravity 池"),
                    (.doctor, doctorLabel),
                    (.gemini, "Gemini 槽位"),
                    (.browser, "浏览器矩阵"),
                    (.search, "会话检索"),
                    (.lanes, "专题 Lane"),
                ],
                selection: $subTab
            )

            Group {
                switch subTab {
                case .antigravity:
                    AccountsView(store: store)
                case .doctor:
                    DoctorView(store: store)
                case .gemini:
                    GeminiAppView(store: store)
                case .browser:
                    BrowserAccountsView(store: store)
                case .search:
                    SearchView(store: store)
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
                            BentoCard(compact: true) {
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

// MARK: - ② 省额中心（战果 KPI + Gemini 分流阀 + 烧额与三层治理 / 用量复盘 / 交接与接力）
struct GovernanceHubView: View {
    @ObservedObject var store: SwitchStore
    @State private var subTab: SubTab = .governance

    enum SubTab: String, Identifiable {
        case governance
        case analytics
        case handoff
        var id: String { rawValue }
    }

    var body: some View {
        VStack(spacing: 0) {
            HubSegmentBar(
                title: "省额中心",
                items: [
                    (.governance, "烧额归因与三层治理"),
                    (.analytics, "本机用量复盘"),
                    (.handoff, "交接与接力"),
                ],
                selection: $subTab
            )

            SavingsKpiRibbon()

            Group {
                switch subTab {
                case .governance:
                    GovernanceView(store: store)
                case .analytics:
                    AnalyticsView(store: store)
                case .handoff:
                    HandoffView(store: store)
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
        .background(Theme.canvasBg)
    }
}

// MARK: - ⑤ 系统维护（18 项防风控体检 / 本机用量看板）
struct HealthHubView: View {
    @ObservedObject var store: SwitchStore
    @State private var subTab: SubTab = .doctor

    enum SubTab: String, Identifiable {
        case doctor
        case analytics
        var id: String { rawValue }
    }

    var body: some View {
        VStack(spacing: 0) {
            HubSegmentBar(
                title: "系统维护",
                items: [
                    (.doctor, "18 项防风控体检"),
                    (.analytics, "本机用量看板"),
                ],
                selection: $subTab
            )

            Group {
                switch subTab {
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

// MARK: - ⑥ 设置（系统设置 / 关于与更新）
struct SettingsHubView: View {
    @ObservedObject var store: SwitchStore
    @State private var subTab: SubTab = .settings

    enum SubTab: String, Identifiable {
        case settings
        case about
        var id: String { rawValue }
    }

    var body: some View {
        VStack(spacing: 0) {
            HubSegmentBar(
                title: "设置",
                items: [
                    (.settings, "系统设置"),
                    (.about, "关于与更新"),
                ],
                selection: $subTab
            )

            Group {
                switch subTab {
                case .settings:
                    SettingsView(store: store)
                case .about:
                    AgyAboutView(store: store)
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
        .background(Theme.canvasBg)
    }
}
