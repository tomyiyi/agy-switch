import SwiftUI

// MARK: - 数值格式化辅助
enum UsageFormat {
    static func tokens(_ n: Int) -> String {
        if n >= 1_000_000_000 {
            return String(format: "%.2fB", Double(n) / 1_000_000_000.0)
        } else if n >= 1_000_000 {
            return String(format: "%.2fM", Double(n) / 1_000_000.0)
        } else if n >= 1_000 {
            return String(format: "%.1fK", Double(n) / 1_000.0)
        }
        return "\(n)"
    }

    static func percent(_ rate: Double) -> String {
        String(format: "%.1f%%", rate * 100.0)
    }

    static func cost(usd: Double, cny: Double, useCNY: Bool) -> String {
        if useCNY {
            return String(format: "¥%.2f", cny)
        }
        return String(format: "$%.2f", usd)
    }
}

// MARK: - P1 可复用组件：512K 四段上下文成分水晶条（规则 / Skills / 对话 / 工具 + 缓存保鲜倒计时）
struct ActiveContextBanner: View {
    let ctx: ActiveContextInfo
    var onRefresh: (() -> Void)? = nil

    private var accentColor: Color {
        if ctx.vialPct >= 75.0 || ctx.alert_level == "high" { return DS.brandRed }
        if ctx.vialPct >= 45.0 || ctx.alert_level == "warn" { return DS.brandOrange }
        return DS.brandGreen
    }

    private var cacheTTLText: String {
        let sec = ctx.cacheTTLSec
        if sec <= 0 { return "缓存已冷" }
        let m = sec / 60
        let s = sec % 60
        return m > 0 ? "缓存保鲜 \(m)m\(String(format: "%02d", s))s" : "缓存保鲜 \(s)s"
    }

    private func segPct(_ tok: Int, total: Int) -> Int {
        guard total > 0 else { return 0 }
        return Int(round(Double(tok) / Double(total) * 100.0))
    }

    var body: some View {
        let sumSeg = max(1, ctx.rulesTok + ctx.skillsTok + ctx.chatTok + ctx.toolTok)
        let vialMax = max(1, ctx.vialMax)
        let totalFillRatio = min(1.0, max(0.02, Double(ctx.vialTotal) / Double(vialMax)))

        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 7) {
                Image(systemName: ctx.alert_level == "high" ? "exclamationmark.triangle.fill" : "drop.fill")
                    .font(.system(size: 12, weight: .semibold))
                    .foregroundColor(accentColor)
                Text("512K 上下文成分")
                    .font(.system(size: 12, weight: .bold))
                Text(ctx.account_id)
                    .font(.system(size: 10, weight: .semibold))
                    .foregroundColor(DS.brandBlue)
                    .padding(.horizontal, 6)
                    .padding(.vertical, 2)
                    .background(Capsule().fill(DS.brandBlue.opacity(0.12)))
                Text(ctx.title)
                    .font(.system(size: 11))
                    .foregroundColor(.secondary)
                    .lineLimit(1)
                    .truncationMode(.tail)
                Spacer()
                if ctx.cache_drops > 0 {
                    Text("掉缓存 ×\(ctx.cache_drops)")
                        .font(.system(size: 10, weight: .bold))
                        .foregroundColor(.white)
                        .padding(.horizontal, 7)
                        .padding(.vertical, 2)
                        .background(Capsule().fill(DS.brandRed))
                }
                if ctx.compactions > 0 {
                    Text("已压缩 ×\(ctx.compactions)")
                        .font(.system(size: 10, weight: .semibold))
                        .foregroundColor(DS.brandOrange)
                        .padding(.horizontal, 7)
                        .padding(.vertical, 2)
                        .background(Capsule().fill(DS.brandOrange.opacity(0.14)))
                }
                Text(cacheTTLText)
                    .font(.system(size: 10, weight: .semibold, design: .monospaced))
                    .foregroundColor(ctx.cacheTTLSec > 0 ? DS.brandGreen : .secondary)
                    .padding(.horizontal, 7)
                    .padding(.vertical, 2)
                    .background(Capsule().fill(ctx.cacheTTLSec > 0 ? DS.brandGreen.opacity(0.12) : Color.primary.opacity(0.06)))
                    .help("Gemini 4 隐式 Prompt Cache 约 5 分钟过期；倒计时归零后再次提问会重新冷启动计费")
                Text("命中 \(UsageFormat.percent(ctx.cache_hit_rate))")
                    .font(.system(size: 10, weight: .semibold))
                    .foregroundColor(ctx.cache_hit_rate >= 0.6 ? DS.brandGreen : .secondary)
                if let onRefresh = onRefresh {
                    Button(action: onRefresh) {
                        Image(systemName: "arrow.clockwise")
                            .font(.system(size: 11, weight: .semibold))
                            .foregroundColor(.secondary)
                    }
                    .buttonStyle(.plain)
                    .help("刷新上下文成分")
                }
            }

            // 四段成分液位条（紫=规则 / 青=Skills / 蓝=对话 / 橙=工具）
            HStack(spacing: 10) {
                GeometryReader { geo in
                    let fillW = max(8, geo.size.width * CGFloat(totalFillRatio))
                    let wRules = fillW * CGFloat(Double(ctx.rulesTok) / Double(sumSeg))
                    let wSkills = fillW * CGFloat(Double(ctx.skillsTok) / Double(sumSeg))
                    let wChat = fillW * CGFloat(Double(ctx.chatTok) / Double(sumSeg))
                    let wTool = max(0, fillW - wRules - wSkills - wChat)

                    ZStack(alignment: .leading) {
                        Capsule().fill(Color.primary.opacity(0.08))
                        HStack(spacing: 0.5) {
                            if wRules > 0.5 { Rectangle().fill(Color.purple).frame(width: wRules) }
                            if wSkills > 0.5 { Rectangle().fill(Color.teal).frame(width: wSkills) }
                            if wChat > 0.5 { Rectangle().fill(DS.brandBlue).frame(width: wChat) }
                            if wTool > 0.5 { Rectangle().fill(DS.brandOrange).frame(width: wTool) }
                        }
                        .clipShape(Capsule())
                    }
                }
                .frame(height: 7)

                Text("\(UsageFormat.tokens(ctx.vialTotal)) / \(UsageFormat.tokens(vialMax)) (\(String(format: "%.1f%%", ctx.vialPct)))")
                    .font(.system(size: 11, weight: .semibold, design: .monospaced))
                    .foregroundColor(.primary)
                Text("· \(ctx.updated_at)")
                    .font(.system(size: 10))
                    .foregroundColor(.secondary)
            }

            // 四段图例明细
            HStack(spacing: 12) {
                breakdownPill(color: .purple, label: "规则", tok: ctx.rulesTok, pct: segPct(ctx.rulesTok, total: sumSeg))
                breakdownPill(color: .teal, label: "Skills(\(ctx.skillsCnt))", tok: ctx.skillsTok, pct: segPct(ctx.skillsTok, total: sumSeg))
                breakdownPill(color: DS.brandBlue, label: "对话", tok: ctx.chatTok, pct: segPct(ctx.chatTok, total: sumSeg))
                breakdownPill(color: DS.brandOrange, label: "工具", tok: ctx.toolTok, pct: segPct(ctx.toolTok, total: sumSeg))
                Spacer()
                Text("固定税 \(UsageFormat.tokens(ctx.rulesTok + ctx.skillsTok))")
                    .font(.system(size: 10, weight: .medium, design: .monospaced))
                    .foregroundColor(.secondary)
            }
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 11)
        .background(
            RoundedRectangle(cornerRadius: 12, style: .continuous)
                .fill(DS.cardBg)
        )
        .overlay(
            RoundedRectangle(cornerRadius: 12, style: .continuous)
                .stroke(ctx.alert_level == "high" ? DS.brandRed.opacity(0.35) : DS.border, lineWidth: 1)
        )
    }

    private func breakdownPill(color: Color, label: String, tok: Int, pct: Int) -> some View {
        HStack(spacing: 4) {
            Circle().fill(color).frame(width: 6, height: 6)
            Text("\(label) \(UsageFormat.tokens(tok))")
                .font(.system(size: 10, weight: .medium, design: .monospaced))
                .foregroundColor(.primary.opacity(0.85))
            Text("(\(pct)%)")
                .font(.system(size: 10, design: .monospaced))
                .foregroundColor(.secondary)
        }
    }
}

// MARK: - P0 全池本地只读用量看板
struct AnalyticsView: View {
    @ObservedObject var store: SwitchStore
    @State private var selectedDay: HeatmapDay? = nil

    private let dayOptions: [(label: String, value: Int)] = [
        ("7天", 7),
        ("30天", 30),
        ("90天", 90),
        ("全部", 0)
    ]

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                headerBar

                if let payload = store.analytics {
                    if let ctx = payload.active_context {
                        ActiveContextBanner(ctx: ctx) {
                            store.refreshAnalytics(showFeedback: true)
                        }
                    }

                    kpiGrid(summary: payload.summary)
                    heatmapCard(days: payload.heatmap, usdToCny: payload.usd_to_cny)
                    UsageDistributionSplitCard(payload: payload)
                    TrafficLedgerCard(
                        summary: store.trafficLedger,
                        isLoading: store.isLoadingTrafficLedger,
                        onRefresh: { store.refreshTrafficLedger(showFeedback: true) },
                        onAddOffload: { host in store.addDomainToVpsOffload(host) }
                    )
                    accountRankCard(accounts: payload.by_account)
                    recentSessionsCard(sessions: payload.recent_sessions, usdToCny: payload.usd_to_cny)
                } else if store.isLoadingAnalytics {
                    VStack(spacing: 12) {
                        ProgressView()
                        Text("正在只读扫描本地会话日志（零公网请求）...")
                            .font(.system(size: 12))
                            .foregroundColor(.secondary)
                    }
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 80)
                } else {
                    VStack(spacing: 10) {
                        Image(systemName: "chart.bar.xaxis")
                            .font(.system(size: 32))
                            .foregroundColor(.secondary)
                        Text("暂无本地用量统计数据")
                            .font(.system(size: 14, weight: .semibold))
                        Button("立即扫描") {
                            store.refreshAnalytics(showFeedback: true)
                        }
                        .buttonStyle(.borderedProminent)
                    }
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 80)
                }
            }
            .padding(20)
        }
        .background(DS.canvasBg)
        .onAppear {
            if store.analytics == nil && !store.isLoadingAnalytics {
                store.refreshAnalytics(showFeedback: false)
            }
            if store.trafficLedger == nil && !store.isLoadingTrafficLedger {
                store.refreshTrafficLedger(showFeedback: false)
            }
        }
    }

    // MARK: 顶部筛选栏
    private var headerBar: some View {
        HStack(alignment: .center, spacing: 10) {
            VStack(alignment: .leading, spacing: 3) {
                HStack(spacing: 8) {
                    Text("全池用量与缓存看板")
                        .font(.system(size: 20, weight: .bold))
                    Text("100% 本地只读")
                        .font(.system(size: 10, weight: .semibold))
                        .foregroundColor(DS.brandGreen)
                        .padding(.horizontal, 8)
                        .padding(.vertical, 2.5)
                        .background(Capsule().fill(DS.brandGreen.opacity(0.13)))
                }
                if let p = store.analytics {
                    Text("更新于 \(p.generated_at) · 耗时 \(p.elapsed_ms)ms · 已自动去重 \(p.shared_deduped_count) 份共享会话")
                        .font(.system(size: 11))
                        .foregroundColor(.secondary)
                } else {
                    Text("只读解析全账号池本地 transcript.jsonl 与 SQLite，绝不触碰云端接口")
                        .font(.system(size: 11))
                        .foregroundColor(.secondary)
                }
            }

            Spacer()

            // 时间窗口切换
            HStack(spacing: 2) {
                ForEach(dayOptions, id: \.value) { opt in
                    let active = store.analyticsDays == opt.value
                    Button {
                        store.refreshAnalytics(days: opt.value, showFeedback: false)
                    } label: {
                        Text(opt.label)
                            .font(.system(size: 11, weight: active ? .bold : .medium))
                            .foregroundColor(active ? .white : .primary)
                            .padding(.horizontal, 10)
                            .padding(.vertical, 5)
                            .background(
                                RoundedRectangle(cornerRadius: 7, style: .continuous)
                                    .fill(active ? DS.brandBlue : Color.clear)
                            )
                    }
                    .buttonStyle(.plain)
                }
            }
            .padding(3)
            .background(RoundedRectangle(cornerRadius: 9, style: .continuous).fill(DS.cardBg))
            .overlay(RoundedRectangle(cornerRadius: 9, style: .continuous).stroke(DS.border, lineWidth: 1))

            // 账号筛选
            Menu {
                Button("全部账号（全池去重）") {
                    store.refreshAnalytics(account: "", showFeedback: false)
                }
                if let accs = store.status?.accounts {
                    Divider()
                    ForEach(accs) { acc in
                        Button(acc.id) {
                            store.refreshAnalytics(account: acc.id, showFeedback: false)
                        }
                    }
                }
            } label: {
                HStack(spacing: 5) {
                    Image(systemName: "person.crop.circle")
                    Text(store.analyticsAccount.isEmpty ? "全池账号" : store.analyticsAccount)
                        .lineLimit(1)
                    Image(systemName: "chevron.down")
                        .font(.system(size: 9))
                }
                .font(.system(size: 11, weight: .semibold))
                .padding(.horizontal, 10)
                .padding(.vertical, 6)
                .background(RoundedRectangle(cornerRadius: 8, style: .continuous).fill(DS.cardBg))
                .overlay(RoundedRectangle(cornerRadius: 8, style: .continuous).stroke(DS.border, lineWidth: 1))
            }
            .menuStyle(.borderlessButton)
            .fixedSize()

            // 币种切换
            Button {
                store.analyticsCurrencyCNY.toggle()
            } label: {
                Text(store.analyticsCurrencyCNY ? "¥ CNY" : "$ USD")
                    .font(.system(size: 11, weight: .semibold, design: .monospaced))
                    .padding(.horizontal, 9)
                    .padding(.vertical, 6)
                    .background(RoundedRectangle(cornerRadius: 8, style: .continuous).fill(DS.cardBg))
                    .overlay(RoundedRectangle(cornerRadius: 8, style: .continuous).stroke(DS.border, lineWidth: 1))
            }
            .buttonStyle(.plain)

            // 刷新
            Button {
                store.refreshAnalytics(showFeedback: true)
            } label: {
                if store.isLoadingAnalytics {
                    ProgressView().scaleEffect(0.6).frame(width: 28, height: 28)
                } else {
                    Image(systemName: "arrow.clockwise")
                        .font(.system(size: 12, weight: .semibold))
                        .frame(width: 28, height: 28)
                }
            }
            .buttonStyle(.plain)
            .background(RoundedRectangle(cornerRadius: 8, style: .continuous).fill(DS.cardBg))
            .overlay(RoundedRectangle(cornerRadius: 8, style: .continuous).stroke(DS.border, lineWidth: 1))
            .help("重新扫描本地日志")
        }
    }

    // MARK: 4 张核心 KPI 卡片
    private func kpiGrid(summary: AnalyticsSummary) -> some View {
        LazyVGrid(columns: [GridItem(.flexible(), spacing: 12), GridItem(.flexible(), spacing: 12), GridItem(.flexible(), spacing: 12), GridItem(.flexible(), spacing: 12)], spacing: 12) {
            kpiCard(
                title: "总 Token 吞吐",
                value: UsageFormat.tokens(summary.total_tokens),
                subtitle: "新入 \(UsageFormat.tokens(summary.fresh_input_tokens)) · 缓存 \(UsageFormat.tokens(summary.cache_read_tokens)) · 出 \(UsageFormat.tokens(summary.output_tokens))",
                icon: "cpu.fill",
                tint: DS.brandBlue
            )
            kpiCard(
                title: "缓存命中率",
                value: UsageFormat.percent(summary.cache_hit_rate),
                subtitle: summary.cache_drops > 0 ? "检出 \(summary.cache_drops) 次短间隔异常掉缓存" : "缓存复用稳定 · 无异常掉缓存",
                icon: "bolt.shield.fill",
                tint: summary.cache_drops > 0 ? DS.brandOrange : DS.brandGreen
            )
            kpiCard(
                title: "等效 API 参考价",
                value: UsageFormat.cost(usd: summary.cost_usd, cny: summary.cost_cny, useCNY: store.analyticsCurrencyCNY),
                subtitle: "按公开列表价估算（订阅制非按量计费）",
                icon: "yensign.circle.fill",
                tint: DS.brandPurple
            )
            kpiCard(
                title: "请求与稳定性",
                value: "\(summary.requests) 次",
                subtitle: "\(summary.turns) 轮 · \(summary.sessions) 会话 · 压缩 \(summary.compactions) · 错 \(summary.errors)",
                icon: "checklist",
                tint: summary.errors > 50 ? DS.brandOrange : DS.brandTeal
            )
        }
    }

    private func kpiCard(title: String, value: String, subtitle: String, icon: String, tint: Color) -> some View {
        VStack(alignment: .leading, spacing: 7) {
            HStack(spacing: 6) {
                Image(systemName: icon)
                    .font(.system(size: 12, weight: .semibold))
                    .foregroundColor(tint)
                Text(title)
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundColor(.secondary)
                Spacer()
            }
            Text(value)
                .font(.system(size: 22, weight: .bold, design: .rounded))
                .foregroundColor(.primary)
                .lineLimit(1)
                .minimumScaleFactor(0.75)
            Text(subtitle)
                .font(.system(size: 10))
                .foregroundColor(.secondary)
                .lineLimit(1)
                .truncationMode(.tail)
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(RoundedRectangle(cornerRadius: 12, style: .continuous).fill(DS.cardBg))
        .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).stroke(DS.border, lineWidth: 1))
    }

    // MARK: 活跃热力图（自适应裁剪左侧空白周 + 月份标注）
    private func heatmapMonthLabel(for week: [HeatmapDay], prevWeek: [HeatmapDay]?) -> String {
        guard let first = week.first else { return "" }
        let parts = first.date.split(separator: "-")
        guard parts.count >= 2, let m = Int(parts[1]) else { return "" }
        if let prev = prevWeek?.first {
            let prevParts = prev.date.split(separator: "-")
            if prevParts.count >= 2, Int(prevParts[1]) == m {
                return ""
            }
        }
        return "\(m)月"
    }

    private func heatmapCard(days: [HeatmapDay], usdToCny: Double) -> some View {
        let allWeeks: [[HeatmapDay]] = stride(from: 0, to: days.count, by: 7).map { idx in
            Array(days[idx..<min(idx + 7, days.count)])
        }
        let firstActive = allWeeks.firstIndex(where: { $0.contains(where: { $0.requests > 0 || $0.total_tokens > 0 }) })
        let startIdx = min(firstActive ?? max(0, allWeeks.count - 8), max(0, allWeeks.count - 8))
        let weeks = Array(allWeeks[startIdx...])

        return BentoCard(compact: true) {
            VStack(alignment: .leading, spacing: 10) {
                HStack {
                    Text("近 \(weeks.count) 周活跃热力图")
                        .font(Theme.cardTitleFont)
                        .foregroundStyle(Theme.textPrimary)
                    Spacer()
                    if let d = selectedDay {
                        Text("\(d.date) · \(d.requests) 次请求 · \(UsageFormat.tokens(d.total_tokens)) Token · \(UsageFormat.cost(usd: d.cost_usd, cny: d.cost_usd * usdToCny, useCNY: store.analyticsCurrencyCNY))")
                            .font(Theme.monoMetaFont)
                            .foregroundStyle(Theme.accent)
                    } else {
                        HStack(spacing: 4) {
                            Text("少").font(.system(size: 10)).foregroundStyle(Theme.textSecondary)
                            ForEach(0..<5, id: \.self) { lvl in
                                RoundedRectangle(cornerRadius: 2.5, style: .continuous)
                                    .fill(heatColor(level: lvl))
                                    .frame(width: 11, height: 11)
                            }
                            Text("多").font(.system(size: 10)).foregroundStyle(Theme.textSecondary)
                        }
                    }
                }

                // 顶部月份标签行（每逢跨月首周标注）
                HStack(spacing: 5) {
                    ForEach(Array(weeks.enumerated()), id: \.offset) { idx, week in
                        let prev = idx > 0 ? weeks[idx - 1] : nil
                        let label = heatmapMonthLabel(for: week, prevWeek: prev)
                        Text(label)
                            .font(.system(size: 10, weight: .medium).monospacedDigit())
                            .foregroundStyle(Theme.textSecondary)
                            .lineLimit(1)
                            .frame(maxWidth: .infinity, alignment: .leading)
                    }
                }

                HStack(alignment: .top, spacing: 5) {
                    ForEach(Array(weeks.enumerated()), id: \.offset) { _, week in
                        VStack(spacing: 5) {
                            ForEach(week) { day in
                                let isSelected = selectedDay?.date == day.date
                                RoundedRectangle(cornerRadius: 3.5, style: .continuous)
                                    .fill(heatColor(level: day.level))
                                    .frame(height: 15)
                                    .overlay(
                                        RoundedRectangle(cornerRadius: 3.5, style: .continuous)
                                            .stroke(isSelected ? Theme.accent : Color.clear, lineWidth: 1.5)
                                    )
                                    .onTapGesture {
                                        selectedDay = (selectedDay?.date == day.date) ? nil : day
                                    }
                                    .help("\(day.date): \(day.requests) 次请求 · \(UsageFormat.tokens(day.total_tokens)) Token")
                            }
                        }
                        .frame(maxWidth: .infinity)
                    }
                }
            }
        }
    }

    private func heatColor(level: Int) -> Color {
        switch level {
        case 1: return DS.brandBlue.opacity(0.22)
        case 2: return DS.brandBlue.opacity(0.45)
        case 3: return DS.brandBlue.opacity(0.72)
        case 4: return DS.brandBlue
        default: return Color.primary.opacity(0.06)
        }
    }

    // MARK: 账号用量排行
    private func accountRankCard(accounts: [AccountUsageStat]) -> some View {
        let maxTokens = max(1, accounts.map(\.total_tokens).max() ?? 1)
        return VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text("各账号用量分布")
                    .font(.system(size: 13, weight: .bold))
                Text("点击账号可下钻筛选")
                    .font(.system(size: 11))
                    .foregroundColor(.secondary)
                Spacer()
                if !store.analyticsAccount.isEmpty {
                    Button("清除筛选") {
                        store.refreshAnalytics(account: "", showFeedback: false)
                    }
                    .font(.system(size: 11, weight: .semibold))
                    .buttonStyle(.plain)
                    .foregroundColor(DS.brandBlue)
                }
            }

            if accounts.isEmpty {
                Text("所选时间窗口内暂无记录")
                    .font(.system(size: 12))
                    .foregroundColor(.secondary)
                    .padding(.vertical, 8)
            } else {
                VStack(spacing: 8) {
                    ForEach(accounts) { acc in
                        let ratio = Double(acc.total_tokens) / Double(maxTokens)
                        Button {
                            let next = (store.analyticsAccount == acc.account_id) ? "" : acc.account_id
                            store.refreshAnalytics(account: next, showFeedback: false)
                        } label: {
                            VStack(alignment: .leading, spacing: 5) {
                                HStack(spacing: 8) {
                                    Text(acc.account_id)
                                        .font(.system(size: 12, weight: .bold))
                                        .foregroundColor(.primary)
                                    Text("\(acc.sessions) 会话 · \(acc.requests) 请求")
                                        .font(.system(size: 11))
                                        .foregroundColor(.secondary)
                                    if acc.cache_drops > 0 {
                                        Text("掉缓存 ×\(acc.cache_drops)")
                                            .font(.system(size: 10, weight: .bold))
                                            .foregroundColor(DS.brandRed)
                                            .padding(.horizontal, 5)
                                            .padding(.vertical, 1.5)
                                            .background(Capsule().fill(DS.brandRed.opacity(0.12)))
                                    }
                                    Spacer()
                                    Text("命中 \(UsageFormat.percent(acc.cache_hit_rate))")
                                        .font(.system(size: 11, weight: .semibold))
                                        .foregroundColor(acc.cache_hit_rate >= 0.5 ? DS.brandGreen : .secondary)
                                    Text(UsageFormat.tokens(acc.total_tokens))
                                        .font(.system(size: 11, weight: .bold, design: .monospaced))
                                        .frame(width: 68, alignment: .trailing)
                                    Text(UsageFormat.cost(usd: acc.cost_usd, cny: acc.cost_cny, useCNY: store.analyticsCurrencyCNY))
                                        .font(.system(size: 11, weight: .semibold, design: .monospaced))
                                        .foregroundColor(DS.brandPurple)
                                        .frame(width: 66, alignment: .trailing)
                                }

                                GeometryReader { geo in
                                    ZStack(alignment: .leading) {
                                        Capsule().fill(Color.primary.opacity(0.06))
                                        Capsule()
                                            .fill(store.analyticsAccount == acc.account_id ? DS.brandPurple : DS.brandBlue)
                                            .frame(width: max(4, geo.size.width * CGFloat(ratio)))
                                    }
                                }
                                .frame(height: 5)
                            }
                            .padding(.vertical, 4)
                            .padding(.horizontal, 8)
                            .background(
                                RoundedRectangle(cornerRadius: 8, style: .continuous)
                                    .fill(store.analyticsAccount == acc.account_id ? DS.brandBlue.opacity(0.08) : DS.insetBg)
                            )
                        }
                        .buttonStyle(.plain)
                    }
                }
            }
        }
        .padding(14)
        .background(RoundedRectangle(cornerRadius: 12, style: .continuous).fill(DS.cardBg))
        .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).stroke(DS.border, lineWidth: 1))
    }

    // MARK: 最近活跃会话明细
    private func recentSessionsCard(sessions: [SessionUsageItem], usdToCny: Double) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text("最近活跃会话明细")
                    .font(.system(size: 13, weight: .bold))
                Text("展示 Top 20 最新会话的 Context 占用、缓存复用与压缩记录")
                    .font(.system(size: 11))
                    .foregroundColor(.secondary)
                Spacer()
            }

            if sessions.isEmpty {
                Text("暂无会话记录")
                    .font(.system(size: 12))
                    .foregroundColor(.secondary)
                    .padding(.vertical, 8)
            } else {
                VStack(spacing: 6) {
                    ForEach(sessions) { item in
                        HStack(spacing: 10) {
                            VStack(alignment: .leading, spacing: 2.5) {
                                HStack(spacing: 6) {
                                    Text(item.title)
                                        .font(.system(size: 12, weight: .semibold))
                                        .lineLimit(1)
                                    if item.cache_drops > 0 {
                                        Text("掉缓存 ×\(item.cache_drops)")
                                            .font(.system(size: 10, weight: .bold))
                                            .foregroundColor(.white)
                                            .padding(.horizontal, 5.5)
                                            .padding(.vertical, 1)
                                            .background(Capsule().fill(DS.brandRed))
                                    }
                                    if item.compactions > 0 {
                                        Text("压缩 ×\(item.compactions)")
                                            .font(.system(size: 10, weight: .semibold))
                                            .foregroundColor(DS.brandOrange)
                                            .padding(.horizontal, 5.5)
                                            .padding(.vertical, 1)
                                            .background(Capsule().fill(DS.brandOrange.opacity(0.14)))
                                    }
                                }
                                HStack(spacing: 6) {
                                    Text(item.account_id)
                                        .font(.system(size: 10, weight: .semibold))
                                        .foregroundColor(DS.brandBlue)
                                    if !item.workspace.isEmpty {
                                        Text("· \(item.workspace)")
                                            .font(.system(size: 10))
                                            .foregroundColor(.secondary)
                                    }
                                    Text("· \(item.requests) 请求 / \(item.turns) 轮 · \(item.updated_at)")
                                        .font(.system(size: 10))
                                        .foregroundColor(.secondary)
                                }
                            }

                            Spacer()

                            VStack(alignment: .trailing, spacing: 2) {
                                Text("Ctx \(UsageFormat.tokens(item.context_tokens))")
                                    .font(.system(size: 11, weight: .semibold, design: .monospaced))
                                    .foregroundColor(item.context_tokens >= 500_000 ? DS.brandOrange : .primary)
                                Text("命中 \(UsageFormat.percent(item.cache_hit_rate)) · \(UsageFormat.cost(usd: item.cost_usd, cny: item.cost_usd * usdToCny, useCNY: store.analyticsCurrencyCNY))")
                                    .font(.system(size: 10, design: .monospaced))
                                    .foregroundColor(.secondary)
                            }
                        }
                        .padding(.horizontal, 10)
                        .padding(.vertical, 8)
                        .background(RoundedRectangle(cornerRadius: 8, style: .continuous).fill(DS.insetBg))
                    }
                }
            }
        }
        .padding(14)
        .background(RoundedRectangle(cornerRadius: 12, style: .continuous).fill(DS.cardBg))
        .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).stroke(DS.border, lineWidth: 1))
    }
}
