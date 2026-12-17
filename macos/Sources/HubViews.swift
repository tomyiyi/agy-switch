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

// MARK: - 设置（系统设置 / 关于与更新，通过侧栏底部 ⌘, Sheet 打开）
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
