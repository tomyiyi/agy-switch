import Cocoa
import SwiftUI

// MARK: - 更新日志解析模型（只读应用内置 CHANGELOG.md）
struct ChangelogEntry: Identifiable {
    let id = UUID()
    let tag: String       // "新增" / "修复" / "改进"
    let tagTint: Color
    let text: String
}

struct ChangelogRelease: Identifiable {
    let id: String
    let version: String
    let date: String
    let headline: String
    let items: [ChangelogEntry]
}

private enum ChangelogLoader {
    static func loadRecent(limit: Int = 5) -> [ChangelogRelease] {
        let candidateURLs: [URL] = [
            Bundle.main.url(forResource: "CHANGELOG", withExtension: "md"),
            URL(fileURLWithPath: FileManager.default.currentDirectoryPath).appendingPathComponent("CHANGELOG.md"),
        ].compactMap { $0 }

        guard let raw = candidateURLs.lazy.compactMap({ try? String(contentsOf: $0, encoding: .utf8) }).first else {
            return []
        }

        var releases: [ChangelogRelease] = []
        var curVersion = ""
        var curDate = ""
        var curHeadline = ""
        var curItems: [ChangelogEntry] = []

        func flush() {
            guard !curVersion.isEmpty else { return }
            releases.append(
                ChangelogRelease(
                    id: curVersion,
                    version: curVersion,
                    date: curDate,
                    headline: curHeadline,
                    items: Array(curItems.prefix(6))
                )
            )
        }

        for rawLine in raw.components(separatedBy: .newlines) {
            let line = rawLine.trimmingCharacters(in: .whitespaces)
            if line.hasPrefix("## v") {
                flush()
                if releases.count >= limit { break }
                curItems = []
                let rest = String(line.dropFirst(3))
                let parts = rest.components(separatedBy: " — ")
                let left = parts.first ?? rest
                curHeadline = parts.count > 1 ? parts.dropFirst().joined(separator: " — ") : ""
                if let openIdx = left.firstIndex(of: "("), let closeIdx = left.firstIndex(of: ")"), openIdx < closeIdx {
                    curVersion = left[..<openIdx].trimmingCharacters(in: .whitespaces)
                    curDate = String(left[left.index(after: openIdx)..<closeIdx])
                } else {
                    curVersion = left.trimmingCharacters(in: .whitespaces)
                    curDate = ""
                }
            } else if !curVersion.isEmpty && (line.hasPrefix("- ") || rawLine.hasPrefix("  - ")) {
                let isSub = rawLine.hasPrefix("  - ")
                if isSub && curItems.count >= 6 { continue }
                let cleaned = cleanMarkdown(String(line.dropFirst(2)))
                if cleaned.isEmpty { continue }
                let (tag, tint) = classifyEntry(cleaned)
                curItems.append(ChangelogEntry(tag: tag, tagTint: tint, text: cleaned))
            }
        }
        if releases.count < limit {
            flush()
        }
        return releases
    }

    private static func cleanMarkdown(_ s: String) -> String {
        var out = s
            .replacingOccurrences(of: "**", with: "")
            .replacingOccurrences(of: "`", with: "")
        if out.hasSuffix("：") || out.hasSuffix(":") {
            out = String(out.dropLast())
        }
        return out.trimmingCharacters(in: .whitespaces)
    }

    private static func classifyEntry(_ text: String) -> (String, Color) {
        if text.contains("修复") || text.contains("误判") || text.contains("漏洞") || text.contains("报错") {
            return ("修复", Theme.statusErr)
        }
        if text.contains("新增") || text.contains("新建") || text.contains("落地") || text.contains("支持") || text.contains("集成") || text.contains("补齐") {
            return ("新增", Theme.statusOk)
        }
        return ("改进", Theme.accent)
    }
}

// MARK: - 开源生态致敬数据（完整收录所有持续跟进学习的参考项目）
private struct ReferenceProject: Identifiable {
    let id: String
    let name: String
    let repoSlug: String
    let learned: String
    let icon: String
}

private let openSourceReferences: [ReferenceProject] = [
    ReferenceProject(
        id: "cc-switch",
        name: "CC-Switch",
        repoSlug: "farion1231/cc-switch",
        learned: "活跃热力图下钻、轻量托盘交互、关于页与版本更新提醒体验",
        icon: "square.grid.3x3.topleft.filled"
    ),
    ReferenceProject(
        id: "cockpit-tools",
        name: "Cockpit Tools",
        repoSlug: "jlcodes99/cockpit-tools",
        learned: "账号级独立代理思路、周配额更早重置优先与多入口路径记忆",
        icon: "gauge.with.dots.needle.67percent"
    ),
    ReferenceProject(
        id: "agy-manager",
        name: "Antigravity-Manager",
        repoSlug: "lbjlaq/Antigravity-Manager",
        learned: "5H / 7D 双时间透镜与精确进程收敛退出编排",
        icon: "clock.arrow.2.circlepath"
    ),
    ReferenceProject(
        id: "t3-code",
        name: "T3 Code",
        repoSlug: "pingdotgg/t3code",
        learned: "Git Worktree 隔离与跨会话交接单（HANDOFF）接力联动",
        icon: "arrow.triangle.branch"
    ),
    ReferenceProject(
        id: "codexbar",
        name: "CodexBar",
        repoSlug: "steipete/CodexBar",
        learned: "macOS 原生菜单栏状态胶囊与零登录本地用量监控标杆",
        icon: "menubar.rectangle"
    ),
    ReferenceProject(
        id: "ccusage",
        name: "ccusage",
        repoSlug: "ryoppippi/ccusage",
        learned: "极轻量本地只读 CLI / Statusline 用量统计思路",
        icon: "terminal"
    ),
    ReferenceProject(
        id: "agy-switcher-ext",
        name: "AGY Account Switcher",
        repoSlug: "BoyGR/antigravity-account-switcher",
        learned: "聚合配额耗尽通知与一键切换最佳可用号体验",
        icon: "bell.badge"
    ),
    ReferenceProject(
        id: "aiusagebar",
        name: "AIUsageBar",
        repoSlug: "mttpla/aiusagebar",
        learned: "按套餐类型自适应展示 5h / 7d 窗口行",
        icon: "chart.bar.xaxis"
    ),
    ReferenceProject(
        id: "liquid-glass-spec",
        name: "Liquid Glass Design Spec",
        repoSlug: "Duoasa/Liquid-Glass-Design-Spec",
        learned: "macOS 26+ 原生 Liquid Glass 光学规范、色板与四态无障碍降级",
        icon: "sparkles"
    ),
    ReferenceProject(
        id: "agy-powertools",
        name: "Agy Powertools",
        repoSlug: "WhiteBr1ck/agy-powertools",
        learned: "窗口内中文界面、上下文拆解、SQLite 竞态快照与只读风控雷达",
        icon: "puzzlepiece.extension"
    ),
]

// MARK: - 关于页面（对标 CC Switch 清晰结构 + AGY Switch 零风控开源理念）
struct AgyAboutView: View {
    @ObservedObject var store: SwitchStore
    @AppStorage("agy_hide_star_banner") private var hideStarBanner: Bool = false
    @State private var showChangelogSheet: Bool = false

    private let repoURL = "https://github.com/tomyiyi/agy-switch"
    private let changelogURL = "https://github.com/tomyiyi/agy-switch/blob/main/CHANGELOG.md"
    private let docsURL = "https://github.com/tomyiyi/agy-switch/blob/main/docs/ANTI_RISK_AND_ROADMAP.md"
    private let issuesURL = "https://github.com/tomyiyi/agy-switch/issues"

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: Theme.sectionGap) {
                // 顶部标题栏
                HStack(spacing: 8) {
                    Image(systemName: "info.circle")
                        .font(.system(size: 16, weight: .semibold))
                        .foregroundStyle(Theme.accent)
                    Text("关于")
                        .font(.system(size: 16, weight: .semibold))
                        .foregroundStyle(Theme.textPrimary)
                    Spacer(minLength: 0)
                    Text("MIT 开源 · by Tom (@tomyiyi)")
                        .font(Theme.metaFont)
                        .foregroundStyle(Theme.textSecondary)
                }

                // 1. 核心身份与更新卡片（对标 CC Switch 关于主卡）
                BentoCard {
                    VStack(alignment: .leading, spacing: 14) {
                        HStack(spacing: 14) {
                            Image(nsImage: NSApp.applicationIconImage)
                                .resizable()
                                .interpolation(.high)
                                .frame(width: 48, height: 48)
                                .shadow(color: Theme.accent.opacity(0.22), radius: 6, y: 2)

                            VStack(alignment: .leading, spacing: 3) {
                                Text("AGY Switch")
                                    .font(.system(size: 17, weight: .semibold))
                                    .foregroundStyle(Theme.textPrimary)
                                HStack(spacing: 8) {
                                    Text("版本 v\(store.currentAppVersion)")
                                        .font(Theme.monoMetaFont)
                                        .foregroundStyle(Theme.textSecondary)
                                    Text("·")
                                        .foregroundStyle(Theme.textSecondary.opacity(0.72))
                                    Text("纯本地零风控 Antigravity 多号协调器")
                                        .font(Theme.metaFont)
                                        .foregroundStyle(Theme.textSecondary)
                                        .lineLimit(1)
                                }
                            }

                            Spacer(minLength: 8)

                            if store.hasNewAppRelease, let latest = store.latestReleaseVersion {
                                Button {
                                    openURL(store.latestReleaseURL ?? "\(repoURL)/releases")
                                } label: {
                                    HStack(spacing: 5) {
                                        Image(systemName: "arrow.down.circle.fill")
                                            .font(.system(size: 11, weight: .semibold))
                                        Text("更新到 v\(latest)")
                                            .lineLimit(1)
                                            .fixedSize(horizontal: true, vertical: false)
                                    }
                                }
                                .buttonStyle(PrimaryPillButtonStyle(compact: true, tint: Theme.statusWarn))
                            } else {
                                Button {
                                    store.checkAppUpdate(manual: true)
                                } label: {
                                    HStack(spacing: 5) {
                                        if store.checkingAppUpdate {
                                            ProgressView()
                                                .controlSize(.mini)
                                        } else {
                                            Image(systemName: "arrow.clockwise")
                                                .font(.system(size: 11, weight: .semibold))
                                        }
                                        Text(store.checkingAppUpdate ? "检查中..." : "检查更新")
                                            .lineLimit(1)
                                            .fixedSize(horizontal: true, vertical: false)
                                    }
                                }
                                .buttonStyle(PrimaryPillButtonStyle(compact: true, tint: Theme.accent))
                                .disabled(store.checkingAppUpdate)
                            }
                        }

                        if !store.appUpdateStatusText.isEmpty {
                            Rectangle()
                                .fill(Theme.hairline)
                                .frame(height: 0.5)

                            HStack(spacing: 6) {
                                Image(systemName: store.appUpdateStatusIsError ? "exclamationmark.triangle.fill" : (store.hasNewAppRelease ? "sparkles" : "checkmark.circle.fill"))
                                    .font(.system(size: 11))
                                    .foregroundStyle(store.appUpdateStatusIsError ? Theme.statusErr : (store.hasNewAppRelease ? Theme.statusWarn : Theme.statusOk))
                                Text(store.appUpdateStatusText)
                                    .font(Theme.metaFont)
                                    .foregroundStyle(store.appUpdateStatusIsError ? Theme.statusErr : Theme.textSecondary)
                                Spacer(minLength: 0)
                            }
                        }

                        Rectangle()
                            .fill(Theme.hairline)
                            .frame(height: 0.5)

                        // 自动检查新版本开关（对标 CC Switch）
                        HStack(spacing: 12) {
                            VStack(alignment: .leading, spacing: 2) {
                                Text("自动检查 GitHub 新版本")
                                    .font(.system(size: 13, weight: .medium))
                                    .foregroundStyle(Theme.textPrimary)
                                Text("有新版本时在侧栏亮绿点并推送系统通知（每 6 小时仅查本项目 GitHub Releases）")
                                    .font(.system(size: 11))
                                    .foregroundStyle(Theme.textSecondary)
                            }
                            Spacer(minLength: 8)
                            Toggle("", isOn: Binding(
                                get: { store.autoCheckAppUpdate },
                                set: { store.setAutoCheckAppUpdate($0) }
                            ))
                            .labelsHidden()
                            .toggleStyle(.switch)
                        }

                        Rectangle()
                            .fill(Theme.hairline)
                            .frame(height: 0.5)

                        // 5 个快捷操作按钮
                        HStack(spacing: 8) {
                            quickLinkButton(title: "GitHub 仓库", icon: "globe") {
                                openURL(repoURL)
                            }
                            quickLinkButton(title: "更新日志", icon: "arrow.up.right.square") {
                                openURL(changelogURL)
                            }
                            quickLinkButton(title: "近期更新", icon: "sparkles") {
                                showChangelogSheet = true
                            }
                            quickLinkButton(title: "防风控手册", icon: "book") {
                                openURL(docsURL)
                            }
                            quickLinkButton(title: "反馈建议", icon: "bubble.left.and.exclamationmark.bubble.right") {
                                openURL(issuesURL)
                            }
                            Spacer(minLength: 0)
                        }

                        // 底部 Star 引导条（可关闭）
                        if !hideStarBanner {
                            HStack(spacing: 10) {
                                Image(systemName: "star.fill")
                                    .font(.system(size: 13))
                                    .foregroundStyle(Theme.statusWarn)

                                Text("如果 AGY Switch 帮到了你，欢迎在 GitHub 点个 Star，这是项目持续维护的最大动力")
                                    .font(.system(size: 12, weight: .medium))
                                    .foregroundStyle(Theme.textPrimary)
                                    .lineLimit(2)

                                Spacer(minLength: 8)

                                Button {
                                    openURL(repoURL)
                                } label: {
                                    HStack(spacing: 4) {
                                        Image(systemName: "star")
                                            .font(.system(size: 11, weight: .semibold))
                                        Text("去点 Star")
                                            .lineLimit(1)
                                            .fixedSize(horizontal: true, vertical: false)
                                    }
                                }
                                .buttonStyle(SubtlePillButtonStyle())

                                Button {
                                    withAnimation(.easeOut(duration: 0.16)) {
                                        hideStarBanner = true
                                    }
                                } label: {
                                    Image(systemName: "xmark")
                                        .font(.system(size: 10, weight: .semibold))
                                        .foregroundStyle(Theme.textSecondary)
                                        .frame(width: 22, height: 22)
                                        .contentShape(Rectangle())
                                }
                                .buttonStyle(.plain)
                                .help("暂时隐藏提示")
                            }
                            .padding(.horizontal, 12)
                            .padding(.vertical, 10)
                            .background(
                                RoundedRectangle(cornerRadius: Theme.innerRadius, style: .continuous)
                                    .fill(Theme.statusWarn.opacity(0.11))
                                    .overlay(
                                        RoundedRectangle(cornerRadius: Theme.innerRadius, style: .continuous)
                                            .stroke(Theme.statusWarn.opacity(0.28), lineWidth: 0.5)
                                    )
                            )
                        }
                    }
                }

                // 2. 推荐搭配 · Agy Powertools（外层隔离 + 内层增强互补）
                powertoolsCompanionCard

                // 3. 开源初心卡片
                BentoCard {
                    VStack(alignment: .leading, spacing: 10) {
                        HStack(spacing: 7) {
                            Image(systemName: "heart.text.square")
                                .font(.system(size: 13, weight: .semibold))
                                .foregroundStyle(Theme.accent)
                            Text("为什么开发 AGY Switch")
                                .font(Theme.cardTitleFont)
                                .foregroundStyle(Theme.textPrimary)
                        }

                        Text("自从 Google 推出 Antigravity 这么好用的工具后，手头几个不同的账号都能派上用场，但手动来回切换账号既麻烦又容易踩坑，于是从零开发了这个开源工具。")
                            .font(.system(size: 13))
                            .foregroundStyle(Theme.textPrimary)
                            .lineSpacing(4)

                        Text("一路迭代到现在，把大家日常最常遇到的坑——多账号物理隔离、切号稳定性、网络与浏览器防风控，以及超长会话缓存与额度消耗优化——都做成了自动化兜底，让新手用户上手也不用折腾。")
                            .font(.system(size: 13))
                            .foregroundStyle(Theme.textSecondary)
                            .lineSpacing(4)
                    }
                }

                // 3. 持续学习与开源生态参考卡片（9 个开源项目 + 一键看更新）
                BentoCard {
                    VStack(alignment: .leading, spacing: 12) {
                        HStack(spacing: 7) {
                            Image(systemName: "sparkles.rectangle.stack")
                                .font(.system(size: 13, weight: .semibold))
                                .foregroundStyle(Theme.statusOk)
                            Text("持续学习与开源生态参考（\(openSourceReferences.count) 个项目）")
                                .font(Theme.cardTitleFont)
                                .foregroundStyle(Theme.textPrimary)
                            Spacer(minLength: 0)
                            Text("只吸收纯本地零风控实践")
                                .font(.system(size: 11, weight: .medium))
                                .foregroundStyle(Theme.statusOk)
                        }

                        Text("AGY Switch 会持续跟踪开源社区的优秀项目与新版本升级，不断学习、叠加、迭代并保持更新；点击右侧「看更新」可直达对应仓库 Releases 跟踪最新动态。")
                            .font(.system(size: 12.5))
                            .foregroundStyle(Theme.textSecondary)
                            .lineSpacing(3)

                        VStack(spacing: 0) {
                            ForEach(Array(openSourceReferences.enumerated()), id: \.element.id) { idx, ref in
                                if idx > 0 {
                                    Rectangle()
                                        .fill(Theme.hairline)
                                        .frame(height: 0.5)
                                }
                                HStack(alignment: .center, spacing: 10) {
                                    Image(systemName: ref.icon)
                                        .font(.system(size: 12, weight: .medium))
                                        .foregroundStyle(Theme.accent)
                                        .frame(width: 20, alignment: .center)

                                    VStack(alignment: .leading, spacing: 1) {
                                        Text(ref.name)
                                            .font(.system(size: 12.5, weight: .semibold))
                                            .foregroundStyle(Theme.textPrimary)
                                            .lineLimit(1)
                                        Text(ref.repoSlug)
                                            .font(.system(size: 10, design: .monospaced))
                                            .foregroundStyle(Theme.textSecondary.opacity(0.75))
                                            .lineLimit(1)
                                    }
                                    .frame(width: 175, alignment: .leading)

                                    Text(ref.learned)
                                        .font(.system(size: 12))
                                        .foregroundStyle(Theme.textSecondary)
                                        .lineLimit(2)

                                    Spacer(minLength: 8)

                                    Button {
                                        openURL("https://github.com/\(ref.repoSlug)/releases")
                                    } label: {
                                        HStack(spacing: 3) {
                                            Text("看更新")
                                            Image(systemName: "arrow.up.right.square")
                                                .font(.system(size: 10))
                                        }
                                        .font(.system(size: 11, weight: .medium))
                                        .foregroundStyle(Theme.accent)
                                        .lineLimit(1)
                                        .fixedSize(horizontal: true, vertical: false)
                                    }
                                    .buttonStyle(.plain)
                                    .help("打开 https://github.com/\(ref.repoSlug)/releases")
                                }
                                .padding(.vertical, 8)
                            }
                        }
                    }
                }
            }
            .padding(Theme.cardPadding)
            .frame(maxWidth: 920, alignment: .leading)
        }
        .sheet(isPresented: $showChangelogSheet) {
            ChangelogSheetView(
                currentVersion: store.currentAppVersion,
                changelogURL: changelogURL
            )
        }
        .onAppear {
            store.fetchPowertoolsStatus()
        }
    }

    private var powertoolsCompanionCard: some View {
        let pt = store.powertoolsStatus
        let installed = pt?.installed ?? false
        let hasConflicts = (pt?.conflict_count ?? 0) > 0
        let needsOpt = pt?.needs_optimize ?? false
        let badgeText: String = {
            guard let pt = pt else { return "检测中" }
            if !pt.installed { return "未安装" }
            if pt.conflict_count > 0 { return "v\(pt.version) · \(pt.conflict_count) 项冲突" }
            if pt.needs_optimize { return "v\(pt.version) · 可优化" }
            return "v\(pt.version) · 协同正常"
        }()
        let badgeTint: Color = {
            guard let pt = pt else { return Theme.textSecondary }
            if !pt.installed { return Theme.textSecondary }
            if pt.conflict_count > 0 { return Theme.statusWarn }
            if pt.needs_optimize { return Theme.accent }
            return Theme.statusOk
        }()

        return BentoCard {
            VStack(alignment: .leading, spacing: 10) {
                HStack(spacing: 8) {
                    Image(systemName: "puzzlepiece.extension")
                        .font(.system(size: 13, weight: .semibold))
                        .foregroundStyle(Theme.accent)
                    Text("推荐搭配 · Agy Powertools")
                        .font(Theme.cardTitleFont)
                        .foregroundStyle(Theme.textPrimary)
                    Spacer(minLength: 8)
                    Text(badgeText)
                        .font(.system(size: 11, weight: .medium))
                        .monospacedDigit()
                        .foregroundStyle(badgeTint)
                        .padding(.horizontal, 8)
                        .padding(.vertical, 3)
                        .background(Capsule().fill(badgeTint.opacity(0.12)))
                        .lineLimit(1)
                        .fixedSize(horizontal: true, vertical: false)
                }

                Text("AGY Switch 负责外层多账号物理隔离、Clash 出口容灾与浏览器防风控；Agy Powertools 负责 Antigravity 窗口内的中文界面、上下文/缓存诊断与会话分支，两者完全互补。")
                    .font(.system(size: 12.5))
                    .foregroundStyle(Theme.textSecondary)
                    .lineSpacing(3)

                if let pt = pt, pt.installed {
                    HStack(spacing: 12) {
                        Text("覆盖实例 \(pt.enabled_instances)/\(pt.total_instances)")
                            .font(Theme.monoMetaFont)
                            .monospacedDigit()
                            .foregroundStyle(Theme.textPrimary)
                        Text("·")
                            .foregroundStyle(Theme.textSecondary.opacity(0.6))
                        Text("缓存 \(String(format: "%.1f", pt.cache_mb)) MB")
                            .font(Theme.monoMetaFont)
                            .monospacedDigit()
                            .foregroundStyle(Theme.textSecondary)
                        if hasConflicts {
                            Text("·")
                                .foregroundStyle(Theme.textSecondary.opacity(0.6))
                            Text("建议关闭多账号/代理/自动重启冲突开关")
                                .font(Theme.metaFont)
                                .foregroundStyle(Theme.statusWarn)
                                .lineLimit(1)
                        } else if !pt.optimizable_items.isEmpty {
                            Text("·")
                                .foregroundStyle(Theme.textSecondary.opacity(0.6))
                            Text(pt.optimizable_items.prefix(2).joined(separator: "、"))
                                .font(Theme.metaFont)
                                .foregroundStyle(Theme.textSecondary)
                                .lineLimit(1)
                        }
                        Spacer(minLength: 0)
                    }
                }

                HStack(spacing: 8) {
                    if !installed {
                        Button {
                            store.installPowertools()
                        } label: {
                            HStack(spacing: 5) {
                                if store.isInstallingPowertools {
                                    ProgressView().controlSize(.mini)
                                } else {
                                    Image(systemName: "arrow.down.circle.fill")
                                        .font(.system(size: 11, weight: .semibold))
                                }
                                Text(store.isInstallingPowertools ? "安装中..." : "一键安装 Powertools")
                                    .lineLimit(1)
                                    .fixedSize(horizontal: true, vertical: false)
                            }
                        }
                        .buttonStyle(PrimaryPillButtonStyle(compact: true, tint: Theme.accent))
                        .disabled(store.isInstallingPowertools)
                    } else {
                        if hasConflicts || needsOpt {
                            Button {
                                store.optimizePowertools(cleanCache: false)
                            } label: {
                                HStack(spacing: 5) {
                                    if store.isOptimizingPowertools {
                                        ProgressView().controlSize(.mini)
                                    } else {
                                        Image(systemName: "wand.and.stars")
                                            .font(.system(size: 11, weight: .semibold))
                                    }
                                    Text(store.isOptimizingPowertools ? "优化中..." : "一键优化协同配置")
                                        .lineLimit(1)
                                        .fixedSize(horizontal: true, vertical: false)
                                }
                            }
                            .buttonStyle(PrimaryPillButtonStyle(compact: true, tint: hasConflicts ? Theme.statusWarn : Theme.accent))
                            .disabled(store.isOptimizingPowertools)
                        } else {
                            quickLinkButton(
                                title: store.isOptimizingPowertools ? "优化中..." : "重新校验优化",
                                icon: "checkmark.shield"
                            ) {
                                store.optimizePowertools(cleanCache: false)
                            }
                            .disabled(store.isOptimizingPowertools)
                        }

                        quickLinkButton(
                            title: store.isInstallingPowertools ? "更新中..." : "更新 / 重装",
                            icon: "arrow.clockwise"
                        ) {
                            store.installPowertools()
                        }
                        .disabled(store.isInstallingPowertools)

                        if (pt?.cache_mb ?? 0) >= 20.0 {
                            quickLinkButton(
                                title: "清理缓存 (\(String(format: "%.0f", pt?.cache_mb ?? 0)) MB)",
                                icon: "trash"
                            ) {
                                store.optimizePowertools(cleanCache: true)
                            }
                            .disabled(store.isOptimizingPowertools)
                        }
                    }

                    quickLinkButton(title: "GitHub 仓库", icon: "globe") {
                        openURL(pt?.repo_url ?? "https://github.com/WhiteBr1ck/agy-powertools")
                    }
                    Spacer(minLength: 0)
                }
            }
        }
    }

    private func quickLinkButton(title: String, icon: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            HStack(spacing: 5) {
                Image(systemName: icon)
                    .font(.system(size: 11, weight: .medium))
                Text(title)
                    .lineLimit(1)
                    .fixedSize(horizontal: true, vertical: false)
            }
        }
        .buttonStyle(SubtlePillButtonStyle())
    }

    private func openURL(_ urlString: String) {
        guard let url = URL(string: urlString) else { return }
        NSWorkspace.shared.open(url)
    }
}

// MARK: - 近期更新原生弹窗（对标 CC Switch 更新日志弹窗）
private struct ChangelogSheetView: View {
    let currentVersion: String
    let changelogURL: String
    @Environment(\.dismiss) private var dismiss
    @State private var releases: [ChangelogRelease] = []

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            VStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 7) {
                    Image(systemName: "sparkles")
                        .font(.system(size: 15, weight: .semibold))
                        .foregroundStyle(Theme.accent)
                    Text("近期更新 · v\(currentVersion)")
                        .font(.system(size: 16, weight: .semibold))
                        .foregroundStyle(Theme.textPrimary)
                    Spacer(minLength: 0)
                }
                Text("基于内置 CHANGELOG.md 自动整理的最近版本记录")
                    .font(Theme.metaFont)
                    .foregroundStyle(Theme.textSecondary)
            }
            .padding(.horizontal, 20)
            .padding(.top, 18)
            .padding(.bottom, 12)

            Rectangle()
                .fill(Theme.hairline)
                .frame(height: 0.5)

            ScrollView {
                VStack(alignment: .leading, spacing: 18) {
                    if releases.isEmpty {
                        Text("暂未读取到本地更新日志，请点击下方按钮前往 GitHub 查看完整记录。")
                            .font(.system(size: 13))
                            .foregroundStyle(Theme.textSecondary)
                            .padding(.vertical, 24)
                    } else {
                        ForEach(releases, id: \.id) { (rel: ChangelogRelease) in
                            VStack(alignment: .leading, spacing: 8) {
                                HStack(alignment: .firstTextBaseline, spacing: 8) {
                                    Text(rel.version)
                                        .font(.system(size: 14, weight: .semibold))
                                        .foregroundStyle(Theme.textPrimary)
                                        .monospacedDigit()
                                    if !rel.date.isEmpty {
                                        Text(rel.date)
                                            .font(Theme.monoMetaFont)
                                            .foregroundStyle(Theme.textSecondary.opacity(0.72))
                                    }
                                    Spacer(minLength: 0)
                                    Button {
                                        if let url = URL(string: changelogURL) {
                                            NSWorkspace.shared.open(url)
                                        }
                                    } label: {
                                        HStack(spacing: 3) {
                                            Text("详情")
                                            Image(systemName: "arrow.up.right.square")
                                                .font(.system(size: 10))
                                        }
                                        .font(.system(size: 11, weight: .medium))
                                        .foregroundStyle(Theme.textSecondary)
                                    }
                                    .buttonStyle(.plain)
                                }

                                if !rel.headline.isEmpty {
                                    Text(rel.headline)
                                        .font(.system(size: 12, weight: .medium))
                                        .foregroundStyle(Theme.textSecondary)
                                }

                                VStack(alignment: .leading, spacing: 6) {
                                    ForEach(rel.items) { entry in
                                        HStack(alignment: .top, spacing: 8) {
                                            Text(entry.tag)
                                                .font(.system(size: 10, weight: .semibold))
                                                .foregroundStyle(entry.tagTint)
                                                .padding(.horizontal, 6)
                                                .padding(.vertical, 2)
                                                .background(
                                                    RoundedRectangle(cornerRadius: 4, style: .continuous)
                                                        .fill(entry.tagTint.opacity(0.14))
                                                )
                                                .fixedSize()

                                            Text(entry.text)
                                                .font(.system(size: 12))
                                                .foregroundStyle(Theme.textPrimary)
                                                .lineSpacing(2)
                                                .fixedSize(horizontal: false, vertical: true)
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
                .padding(.horizontal, 20)
                .padding(.vertical, 16)
            }

            Rectangle()
                .fill(Theme.hairline)
                .frame(height: 0.5)

            HStack(spacing: 10) {
                Spacer(minLength: 0)
                Button {
                    if let url = URL(string: changelogURL) {
                        NSWorkspace.shared.open(url)
                    }
                } label: {
                    Text("查看完整更新内容")
                        .lineLimit(1)
                        .fixedSize(horizontal: true, vertical: false)
                }
                .buttonStyle(SubtlePillButtonStyle())

                Button {
                    dismiss()
                } label: {
                    Text("知道了")
                        .lineLimit(1)
                        .fixedSize(horizontal: true, vertical: false)
                }
                .buttonStyle(PrimaryPillButtonStyle(compact: true, tint: Theme.accent))
            }
            .padding(.horizontal, 20)
            .padding(.vertical, 14)
        }
        .frame(width: 540, height: 520)
        .background(Theme.canvasBg)
        .onAppear {
            releases = ChangelogLoader.loadRecent(limit: 5)
        }
    }
}
