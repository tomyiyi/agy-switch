import Cocoa
import SwiftUI

// MARK: - 防爆驾驶舱首页顶部模块（4 新版 KPI + 高危会话即时止血条 + 活动账户/防风控双栏）
struct DashboardHeroBento: View {
    @ObservedObject var store: SwitchStore
    @Binding var selectedRecId: String?
    let relayReadyCount: Int
    let cooldownCount: Int
    let g4ReadyCount: Int
    let selectedTarget: AccountInfo?

    private var accounts: [AccountInfo] {
        store.status?.accounts ?? []
    }

    private var activeAcc: AccountInfo? {
        accounts.first(where: { $0.running })
    }

    private var recommended: [AccountInfo] {
        Array(store.recommendedAccounts.prefix(6))
    }

    private var geminiActiveSlot: String {
        store.geminiStatus?.active_slot ?? ""
    }

    private var geminiSlotDetail: GeminiNativeSlotDetail? {
        guard !geminiActiveSlot.isEmpty else { return nil }
        return store.geminiStatus?.native_slot_details?.first(where: { $0.slot == geminiActiveSlot })
    }

    private var geminiSlotsCount: Int {
        store.geminiStatus?.native_slots?.count ?? 0
    }

    private var doctorChecks: [DoctorCheck] {
        store.doctor?.checks ?? []
    }

    var body: some View {
        VStack(alignment: .leading, spacing: Theme.sectionGap) {
            kpiRow
            BurnMicroscopeCard(store: store, targetAccount: selectedTarget)
            if let snap = store.governanceSnapshot,
               (snap.burn.active_red_count > 0 || snap.burn.active_yellow_count > 0) {
                burnAlertBanner(snap)
            }
            ViewThatFits(in: .horizontal) {
                HStack(alignment: .top, spacing: Theme.gridGap) {
                    activeAccountsCard
                    healthStatusCard
                }
                VStack(spacing: Theme.gridGap) {
                    activeAccountsCard
                    healthStatusCard
                }
            }
        }
        .onAppear {
            if store.governanceSnapshot == nil && !store.isLoadingGovernance {
                store.fetchGovernanceSnapshot()
            }
        }
    }

    private func fmtTokensShort(_ n: Int) -> String {
        if n >= 1000 {
            return String(format: "%.1fK", Double(n) / 1000.0)
        }
        return "\(n)"
    }

    // MARK: - 顶行：4 张新版防爆与驾驶舱 KPI 卡片（严格对齐 DESIGN.md，无装饰色条）
    private var kpiRow: some View {
        let gov = store.governanceSnapshot
        let okChecks = doctorChecks.filter { $0.status == "ok" }.count
        let errChecks = doctorChecks.filter { $0.status == "error" }.count
        let netClean = store.networkStatus?.clean_for_antigravity ?? false

        let burnValue: String = {
            guard let b = gov?.burn else { return store.isLoadingGovernance ? "扫描中…" : "待体检" }
            if b.active_red_count == 0 && b.active_yellow_count == 0 { return "全绿健康" }
            return "\(b.active_red_count) 红 · \(b.active_yellow_count) 黄"
        }()
        let burnColor: Color = {
            guard let b = gov?.burn else { return Theme.textSecondary }
            if b.active_red_count > 0 { return Theme.statusErr }
            if b.active_yellow_count > 0 { return Theme.statusWarn }
            return Theme.statusOk
        }()
        let burnSub: String = {
            guard let b = gov?.burn else { return "点击进入防爆与资产页" }
            return "峰值 \(fmtTokensShort(b.max_context_tokens)) · 切模 \(b.total_model_switches) 次"
        }()

        let activeValue: String = {
            if let acc = activeAcc {
                return "\(acc.turns_5h) / \(max(1, acc.limit_5h))"
            }
            return "\(relayReadyCount) 可接力"
        }()
        let activeSub: String = {
            let gTag = geminiSlotsCount > 0 ? " · Gemini \(geminiSlotsCount) 槽" : ""
            return "\(g4ReadyCount) G4 · \(relayReadyCount) 可接力\(gTag)"
        }()

        let poolValue: String = {
            guard let p = gov?.pool else { return "— / 20K" }
            return "\(fmtTokensShort(p.estimated_tokens)) / \(fmtTokensShort(p.budget_tokens))"
        }()
        let poolColor: Color = {
            guard let p = gov?.pool else { return Theme.textSecondary }
            if p.over_budget { return Theme.statusErr }
            if p.usage_pct >= 80 { return Theme.statusWarn }
            return Theme.statusOk
        }()
        let poolSub: String = {
            guard let p = gov?.pool else { return "正在估算定制池水位…" }
            return String(format: "%.1f%% · %d Skills · %d 工具", p.usage_pct, p.skills_count, p.mcp_tools_count)
        }()

        let healthHeadline: String = {
            if !doctorChecks.isEmpty { return "\(okChecks)/\(doctorChecks.count)" }
            if store.networkStatus == nil { return "待检测" }
            return netClean ? "正常" : "异常"
        }()
        let healthColor: Color = {
            if errChecks > 0 || (store.networkStatus != nil && !netClean) { return Theme.statusErr }
            if !doctorChecks.isEmpty && okChecks < doctorChecks.count { return Theme.statusWarn }
            return Theme.statusOk
        }()
        let healthSub: String = {
            let cliTag = (gov?.cli_manifest.approved_verified == true) ? " · CLI 已批准" : ""
            if let net = store.networkStatus {
                let cc = net.country.isEmpty ? "未知" : net.country
                return net.clean_for_antigravity ? "\(cc) \(net.latency_ms)ms\(cliTag)" : "代理或出口受限"
            }
            return "纯本地零云端轮询\(cliTag)"
        }()

        let columns = Array(repeating: GridItem(.flexible(), spacing: Theme.gridGap), count: 4)

        return LazyVGrid(columns: columns, spacing: Theme.gridGap) {
            kpiCard(
                icon: "flame.fill",
                iconColor: burnColor,
                title: "实时爆额红绿灯",
                value: burnValue,
                subtitle: burnSub
            ) {
                store.navigate(to: .governance)
            }
            kpiCard(
                icon: "bolt.circle.fill",
                iconColor: Theme.accent,
                title: activeAcc == nil ? "账号池接力态" : "当前 5h 轮次",
                value: activeValue,
                subtitle: activeSub
            ) {
                store.navigate(to: .accounts)
            }
            kpiCard(
                icon: "gauge.with.dots.needle.67percent",
                iconColor: poolColor,
                title: "20K 定制池水位",
                value: poolValue,
                subtitle: poolSub
            ) {
                store.navigate(to: .governance)
            }
            kpiCard(
                icon: "checkmark.shield.fill",
                iconColor: healthColor,
                title: "防风控与跨端",
                value: healthHeadline,
                subtitle: healthSub
            ) {
                store.navigate(to: .accounts)
            }
        }
    }

    private func kpiCard(
        icon: String,
        iconColor: Color,
        title: String,
        value: String,
        subtitle: String,
        action: @escaping () -> Void
    ) -> some View {
        Button(action: action) {
            BentoCard(compact: true, fillHeight: true) {
                VStack(alignment: .leading, spacing: 6) {
                    HStack(spacing: 6) {
                        Image(systemName: icon)
                            .font(.system(size: 12, weight: .semibold))
                            .foregroundStyle(iconColor)
                        Text(title)
                            .font(Theme.metaFont)
                            .foregroundStyle(Theme.textSecondary)
                            .lineLimit(1)
                    }
                    Text(value)
                        .font(.system(size: 20, weight: .semibold, design: .rounded))
                        .monospacedDigit()
                        .foregroundStyle(Theme.textPrimary)
                        .lineLimit(1)
                        .minimumScaleFactor(0.85)
                        .agyNumericTransition()
                        .agyStatusAnimation(value)
                    Text(subtitle)
                        .font(Theme.monoMetaFont)
                        .monospacedDigit()
                        .foregroundStyle(Theme.textSecondary)
                        .lineLimit(1)
                        .minimumScaleFactor(0.85)
                        .truncationMode(.tail)
                        .agyA11yDecorative()
                }
            }
        }
        .buttonStyle(.plain)
    }

    // MARK: - 首屏高危会话即时止血条
    private func burnAlertBanner(_ snap: GovernanceSnapshotPayload) -> some View {
        let isRed = snap.burn.active_red_count > 0
        let top2 = Array(snap.burn.top_sessions.prefix(2))
        return BentoCard(compact: true) {
            HStack(alignment: .center, spacing: 12) {
                Image(systemName: isRed ? "exclamationmark.triangle.fill" : "flame")
                    .font(.system(size: 16, weight: .semibold))
                    .foregroundStyle(isRed ? Theme.statusErr : Theme.statusWarn)

                VStack(alignment: .leading, spacing: 4) {
                    HStack(spacing: 8) {
                        Text(isRed ? "检测到高烧超限会话（>150K 红线，缓存易击穿）" : "检测到高上下文预警会话（>120K 黄线）")
                            .font(.system(size: 13, weight: .semibold))
                            .foregroundStyle(Theme.textPrimary)
                            .lineLimit(1)
                        if let attr = snap.burn.attribution {
                            Text(String(format: "缓存击穿约 %.0f%% · 插图/膨胀 %.0f%%", attr.cache_thrash_pct, attr.context_image_bloat_pct))
                                .font(Theme.monoMetaFont)
                                .monospacedDigit()
                                .foregroundStyle(Theme.textSecondary)
                                .lineLimit(1)
                        }
                    }

                    if !top2.isEmpty {
                        HStack(spacing: 10) {
                            ForEach(top2) { s in
                                Text("\(s.account_id) · \(fmtTokensShort(s.latest_context_tokens))\(s.model_switch_count > 0 ? " · 切模\(s.model_switch_count)" : "")")
                                    .font(Theme.monoMetaFont)
                                    .monospacedDigit()
                                    .foregroundStyle(s.active_risk == "red" ? Theme.statusErr : Theme.statusWarn)
                                    .lineLimit(1)
                                    .minimumScaleFactor(0.85)
                            }
                        }
                    }
                }

                Spacer(minLength: 8)

                Button {
                    store.saveHandoff(transcript: "", note: "首屏高烧会话一键止血交接")
                } label: {
                    Label("生成交接卡", systemImage: "doc.on.clipboard")
                        .lineLimit(1)
                        .fixedSize(horizontal: true, vertical: false)
                }
                .buttonStyle(PrimaryPillButtonStyle(compact: true, tint: isRed ? Theme.statusErr : Theme.statusWarn))
                .disabled(store.isBusy)

                Button {
                    store.navigate(to: .governance)
                } label: {
                    Label("防爆详情", systemImage: "arrow.right.circle")
                        .lineLimit(1)
                        .fixedSize(horizontal: true, vertical: false)
                }
                .buttonStyle(SubtlePillButtonStyle())
            }
        }
    }

    // MARK: - 中行左卡：当前活动账户（Antigravity + Gemini 双端状态）
    private var activeAccountsCard: some View {
        let agyRunning = activeAcc != nil
        let targetBtnLabel: String = {
            guard let target = selectedTarget else { return "一键跨组接力" }
            if let selId = selectedRecId, target.id == selId {
                return "切换到 \(target.label)"
            }
            return "一键接力 · \(target.label)"
        }()

        let pct5h = min(1.0, max(0.0, Double(activeAcc?.turns_5h ?? 0) / Double(max(1, activeAcc?.limit_5h ?? 40))))
        let pct7d = min(1.0, max(0.0, Double(activeAcc?.turns_7d ?? 0) / Double(max(1, activeAcc?.limit_7d ?? 240))))

        return BentoCard {
            VStack(alignment: .leading, spacing: 14) {
                HStack(alignment: .center) {
                    Text("当前活动账户")
                        .font(Theme.cardTitleFont)
                        .foregroundStyle(Theme.textPrimary)
                    Spacer()
                    StatusDot(
                        color: agyRunning ? Theme.statusOk : Theme.textSecondary.opacity(0.45),
                        label: agyRunning ? "Antigravity 运行中" : "Antigravity 未启动"
                    )
                }

                VStack(alignment: .leading, spacing: 4) {
                    HStack(alignment: .firstTextBaseline, spacing: 8) {
                        Text(activeAcc?.shortTitle ?? "Antigravity 未运行")
                            .font(Theme.heroTitleFont)
                            .foregroundStyle(Theme.textPrimary)
                            .lineLimit(1)
                        if let a = activeAcc, a.pid > 0 {
                            Text("PID \(a.pid)")
                                .font(Theme.monoMetaFont)
                                .foregroundStyle(Theme.textSecondary)
                        }
                    }

                    HStack(spacing: 8) {
                        if let email = activeAcc?.displayEmail, !email.isEmpty {
                            Text(email)
                                .font(Theme.monoMetaFont)
                                .foregroundStyle(Theme.textSecondary)
                                .lineLimit(1)
                                .truncationMode(.middle)
                        }
                        if let a = activeAcc, !a.displaySwitchIn.isEmpty {
                            let dur = a.sessionDurationMin
                            let durTxt = dur >= 60 ? "\(dur / 60)h\(dur % 60)m" : "\(max(1, dur))m"
                            Text("· 切入 \(a.displaySwitchIn)（已跑 \(durTxt)）")
                                .font(Theme.metaFont)
                                .foregroundStyle(Theme.textSecondary)
                                .lineLimit(1)
                        }
                    }
                }

                // 极简本地 5H / 7D 细进度条（严格双色文字 + 单色进度填充）
                HStack(spacing: 14) {
                    miniProgressBar(
                        label: "近 5h 本地",
                        valueText: "\(activeAcc?.turns_5h ?? 0) 轮",
                        ratio: pct5h
                    )
                    miniProgressBar(
                        label: "近 7d 累计",
                        valueText: "\(activeAcc?.turns_7d ?? 0) 轮",
                        ratio: pct7d
                    )
                }

                HStack(spacing: 8) {
                    Button {
                        if let selId = selectedRecId, recommended.contains(where: { $0.id == selId }) {
                            store.switchTo(selId)
                        } else {
                            store.switchTo("")
                        }
                    } label: {
                        Label(targetBtnLabel, systemImage: "bolt.fill")
                            .lineLimit(1)
                    }
                    .buttonStyle(PrimaryPillButtonStyle(compact: true, tint: Theme.accent))
                    .keyboardShortcut(AgyShortcut.relay)
                    .agyA11yLabel(targetBtnLabel)
                    .agyA11yHint("按当前策略选出一个跨家庭组账号并切换")
                    .disabled(store.isBusy || recommended.isEmpty)

                    if let a = activeAcc {
                        Button {
                            store.inspectedAccountId = a.id
                        } label: {
                            Text("详情与校准")
                                .lineLimit(1)
                        }
                        .buttonStyle(SubtlePillButtonStyle())

                        Button {
                            store.markExhaustedAndRelay(a.id, autoSwitch: true)
                        } label: {
                            Label("已限额·接力", systemImage: "gauge.with.dots.needle.0percent")
                                .lineLimit(1)
                                .foregroundStyle(Theme.statusErr)
                        }
                        .buttonStyle(SubtlePillButtonStyle())
                        .disabled(store.isBusy)
                        .help("标为 0% 冷却、用当前真实消耗自适应校准 5h 上限，并立即切到推荐跨组号")
                    }
                    Spacer(minLength: 0)
                }
                .agyGlassGroup(spacing: 8)

                if let pool = activeAcc?.pool_turns_5h {
                    let gCnt = pool["gemini"] ?? 0
                    let cCnt = pool["claude"] ?? 0
                    let fCnt = pool["flash"] ?? 0
                    if gCnt + cCnt + fCnt > 0 {
                        HStack(spacing: 10) {
                            Text("5h 分池步数")
                                .font(Theme.metaFont)
                                .foregroundStyle(Theme.textSecondary)
                            Text("G4 \(gCnt) · Claude \(cCnt) · Flash \(fCnt)")
                                .font(Theme.monoMetaFont)
                                .foregroundStyle(Theme.textSecondary)
                            if let w5 = activeAcc?.weighted_turns_5h {
                                Text("· 等效 \(String(format: "%.1f", w5))/\(activeAcc?.limit_5h ?? 200)")
                                    .font(Theme.monoMetaFont)
                                    .foregroundStyle(Theme.textSecondary)
                            }
                            Spacer(minLength: 0)
                        }
                    }
                }

                // 接力决策结论（由 relay_strategy 计算，纯本地只读）
                if let plan = store.status?.relay_plan {
                    HStack(spacing: 6) {
                        Image(systemName: plan.wantsSwitch ? "arrow.triangle.branch" : (plan.isBlocked ? "pause.circle" : "checkmark.circle"))
                            .font(.system(size: 10, weight: .semibold))
                            .foregroundStyle(plan.wantsSwitch ? Theme.accent : (plan.isBlocked ? Theme.statusWarn : Theme.statusOk))
                        Text(plan.headline)
                            .font(.system(size: 11))
                            .foregroundStyle(Theme.textSecondary)
                            .lineLimit(1)
                            .help(plan.headline)
                        if let st = plan.strategy, !st.isEmpty {
                            Text(st)
                                .font(.system(size: 9, weight: .medium))
                                .padding(.horizontal, 5)
                                .padding(.vertical, 1)
                                .background(Capsule().fill(Theme.subtleBg))
                                .foregroundStyle(Theme.textSecondary)
                        }
                        Spacer(minLength: 0)
                    }
                    .agyA11yCombine(
                        plan.wantsSwitch ? "建议接力" : "暂不接力",
                        value: plan.headline,
                        hint: "该结论来自本地只读配额快照与家庭组排序，可在命令行用 agys --cli-relay-plan 查看完整候选"
                    )
                }

                Rectangle()
                    .fill(Theme.border)
                    .frame(height: 1)
                    .agyA11yDecorative()

                // Gemini App 原生槽位紧凑联动行
                HStack(spacing: 10) {
                    let gEmail = (geminiSlotDetail?.email ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
                    let gCooling = geminiSlotDetail?.cooling ?? false
                    let gRunning = !(store.geminiStatus?.running_id.isEmpty ?? true)
                    let gLabel = gEmail.isEmpty
                        ? (geminiActiveSlot.isEmpty ? "Gemini App 未就绪" : "Gemini · \(geminiActiveSlot)")
                        : "Gemini · \(gEmail.components(separatedBy: "@").first ?? gEmail)"

                    VStack(alignment: .leading, spacing: 2) {
                        Text(gLabel)
                            .font(.system(size: 12, weight: .semibold))
                            .foregroundStyle(Theme.textPrimary)
                            .lineLimit(1)
                        StatusDot(
                            color: gCooling ? Theme.statusWarn : (gRunning ? Theme.statusOk : Theme.textSecondary.opacity(0.45)),
                            label: gCooling
                                ? "本地冷却中（至 \(geminiSlotDetail?.cooldown_until ?? "-")）"
                                : (gRunning ? "原生槽位 \(geminiActiveSlot) 运行中" : "原生槽位待命")
                        )
                    }

                    Spacer(minLength: 6)

                    Button("交接单") {
                        store.generateGeminiHandoff()
                    }
                    .buttonStyle(SubtlePillButtonStyle())
                    .disabled(store.isBusy)

                    Button("同步资产") {
                        store.syncGeminiAssets()
                    }
                    .buttonStyle(SubtlePillButtonStyle())
                    .disabled(store.isBusy)
                }
            }
        }
    }

    private func miniProgressBar(label: String, valueText: String, ratio: Double) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            HStack {
                Text(label)
                    .font(Theme.metaFont)
                    .foregroundStyle(Theme.textSecondary)
                Spacer()
                Text(valueText)
                    .font(Theme.monoMetaFont)
                    .foregroundStyle(Theme.textPrimary)
            }
            GeometryReader { geo in
                ZStack(alignment: .leading) {
                    Capsule().fill(Theme.subtleBg)
                    Capsule()
                        .fill(ratio >= 0.85 ? Theme.statusWarn : Theme.accent)
                        .frame(width: max(ratio > 0 ? 6 : 0, geo.size.width * CGFloat(ratio)))
                }
            }
            .frame(height: 5)
        }
    }

    // MARK: - 中行右卡：数据与防风控健康状态
    private var healthStatusCard: some View {
        let signCheck = doctorChecks.first(where: { $0.name.contains("官方原版签名") })
        let cockpitCheck = doctorChecks.first(where: { $0.name.contains("Cockpit") })
        let net = store.networkStatus
        let tb3Online = store.status?.tb3_online ?? false

        return BentoCard {
            VStack(alignment: .leading, spacing: 14) {
                HStack {
                    Text("数据与防风控健康")
                        .font(Theme.cardTitleFont)
                        .foregroundStyle(Theme.textPrimary)
                    Spacer()
                    if let checkedAt = store.doctor?.checked_at, !checkedAt.isEmpty {
                        Text("更新于 \(checkedAt)")
                            .font(Theme.metaFont)
                            .foregroundStyle(Theme.textSecondary)
                    }
                }

                VStack(spacing: 11) {
                    healthRow(
                        title: "官方原版签名",
                        dotColor: statusColor(signCheck?.status ?? "ok"),
                        statusText: signCheck == nil ? "EQHXZ8M8AV" : (signCheck?.status == "ok" ? "签名完整" : "签名异常")
                    )
                    healthRow(
                        title: "代理与出口哨兵",
                        dotColor: net == nil ? Theme.textSecondary.opacity(0.45) : (net?.clean_for_antigravity == true ? Theme.statusOk : Theme.statusErr),
                        statusText: {
                            guard let n = net else { return "待探测" }
                            if !n.clean_for_antigravity { return "出口受限" }
                            let cc = n.country.isEmpty ? "已连通" : n.country
                            let ip = n.exit_ip.isEmpty ? "" : " · \(n.exit_ip)"
                            return "\(cc)\(ip)"
                        }()
                    )
                    healthRow(
                        title: "Cockpit 零轮询守卫",
                        dotColor: statusColor(cockpitCheck?.status ?? "ok"),
                        statusText: cockpitCheck?.status == "error" ? "检测到异常轮询" : "全 -1 · 零常驻"
                    )
                    healthRow(
                        title: "实例隔离与幽灵缓存",
                        dotColor: (store.governanceSnapshot?.ghost_caches?.ghost_count ?? 0) > 0 ? Theme.statusWarn : (tb3Online ? Theme.statusOk : Theme.statusWarn),
                        statusText: {
                            let gc = store.governanceSnapshot?.ghost_caches?.ghost_count ?? 0
                            let ghostTag = gc > 0 ? " · \(gc) 处幽灵缓存" : " · 缓存干净"
                            return "\(accounts.count) 实例\(ghostTag)"
                        }()
                    )
                }

                Spacer(minLength: 2)

                Rectangle()
                    .fill(Theme.hairline)
                    .frame(height: 0.5)

                let doctorCount = store.doctor?.checks.count ?? 18
                HStack(spacing: 8) {
                    Button {
                        store.navigate(to: .governance)
                    } label: {
                        Label("防爆与资产治理", systemImage: "flame")
                            .lineLimit(1)
                    }
                    .buttonStyle(SubtlePillButtonStyle())

                    Button {
                        store.runDoctor()
                    } label: {
                        Label("运行 \(doctorCount) 项体检", systemImage: "stethoscope")
                            .lineLimit(1)
                    }
                    .buttonStyle(SubtlePillButtonStyle())
                    .disabled(store.isBusy)

                    Spacer(minLength: 0)
                }
                .agyGlassGroup(spacing: 8)
            }
        }
    }

    private func healthRow(title: String, dotColor: Color, statusText: String) -> some View {
        HStack(spacing: 8) {
            Text(title)
                .font(Theme.bodyFont)
                .foregroundStyle(Theme.textPrimary)
                .lineLimit(1)
            Spacer(minLength: 8)
            StatusDot(color: dotColor, label: statusText)
        }
    }

    private func statusColor(_ status: String) -> Color {
        switch status {
        case "ok": return Theme.statusOk
        case "warn": return Theme.statusWarn
        case "error": return Theme.statusErr
        default: return Theme.textSecondary.opacity(0.45)
        }
    }
}
