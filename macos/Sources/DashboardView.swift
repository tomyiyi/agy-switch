import Cocoa
import SwiftUI

// MARK: - 1. 总览页（状态舱 + 工作区快切 + Hero 主卡 + 跨家庭组智能推荐池 + 接力轨迹）
struct DashboardView: View {
    @ObservedObject var store: SwitchStore
    @State private var showCalibrate: Bool = false
    @State private var showNetworkPopover: Bool = false
    @State private var selectedRecId: String? = nil
    @State private var cal5h: Double = 80
    @State private var cal7d: Double = 95
    @AppStorage("agy_quota_lens") private var quotaLens: String = "5h"

    var body: some View {
        let accounts = store.status?.accounts ?? []
        let activeAcc = accounts.first(where: { $0.running })
        let activeGroupKey = activeAcc.map { FamilyVisual.from($0).groupKey }
        let relayReadyCount = accounts.filter { !$0.running && $0.logged_in && $0.health != "cooldown" && !$0.isFlagged }.count
        let cooldownCount = accounts.filter { !$0.running && $0.health == "cooldown" }.count
        let g4ReadyCount = accounts.filter { $0.hasGemini4 && $0.logged_in }.count
        let recommended = Array(store.recommendedAccounts.prefix(6))
        let recIds = Set(recommended.map(\.id))
        let otherAccounts = recommended + accounts.filter { !$0.running && !recIds.contains($0.id) }
        let topTarget = recommended.first
        let selectedTarget = recommended.first(where: { $0.id == selectedRecId }) ?? topTarget

        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                // 后端/解码异常诊断横幅（彻底杜绝静默白屏）
                if !store.lastDecodeError.isEmpty {
                    HStack(spacing: 10) {
                        Image(systemName: "xmark.octagon.fill")
                            .foregroundColor(DS.brandRed)
                        Text(store.lastDecodeError)
                            .font(.system(size: 11, weight: .medium))
                            .lineLimit(2)
                        Spacer()
                        Button("重试") { store.refresh(showFeedback: true) }
                            .buttonStyle(PrimaryPillButtonStyle(compact: true, tint: DS.brandRed))
                    }
                    .padding(.horizontal, 14)
                    .padding(.vertical, 10)
                    .background(RoundedRectangle(cornerRadius: 10).fill(DS.brandRed.opacity(0.11)))
                    .overlay(RoundedRectangle(cornerRadius: 10).stroke(DS.brandRed.opacity(0.35), lineWidth: 1))
                }

                // 低余量预警横幅
                if let a = activeAcc, (a.remain_5h_pct <= store.lowQuotaThreshold || a.remain_7d_pct <= store.lowQuotaThreshold) {
                    HStack(spacing: 10) {
                        Image(systemName: "exclamationmark.triangle.fill")
                            .foregroundColor(DS.brandOrange)
                        Text("当前账号 \(a.label) 余量已 ≤ \(store.lowQuotaThreshold)%（5h: \(a.remain_5h_pct)% · 周: \(a.remain_7d_pct)%\(a.calibrated ? "，已校准" : "，本地估算")），建议立即跨家庭组接力。")
                            .font(.system(size: 12, weight: .medium))
                        Spacer()
                        Button("立即跨组接力") { store.switchTo("") }
                            .buttonStyle(PrimaryPillButtonStyle(compact: true, tint: DS.brandOrange))
                            .agyA11yLabel("立即跨组接力")
                            .agyA11yHint("当前账号余量告急，切到其他家庭组的可用账号")
                            .disabled(store.isBusy)
                    }
                    .padding(.horizontal, 14)
                    .padding(.vertical, 10)
                    .background(RoundedRectangle(cornerRadius: 10).fill(DS.brandOrange.opacity(0.12)))
                    .overlay(RoundedRectangle(cornerRadius: 10).stroke(DS.brandOrange.opacity(0.4), lineWidth: 1))
                }

                // MARK: v8.5 极简双色 4-KPI + 活动账户/防风控健康双栏
                DashboardHeroBento(
                    store: store,
                    selectedRecId: $selectedRecId,
                    relayReadyCount: relayReadyCount,
                    cooldownCount: cooldownCount,
                    g4ReadyCount: g4ReadyCount,
                    selectedTarget: selectedTarget
                )

                // 右侧：512K 上下文光学水晶瓶 Bento 卡
                let vialCard = VStack(alignment: .leading, spacing: 11) {
                    if let ctx = store.analytics?.active_context {
                        let sumSeg = max(1, ctx.rulesTok + ctx.skillsTok + ctx.chatTok + ctx.toolTok)
                        let fillRatio = min(1.0, max(0.03, Double(ctx.vialTotal) / Double(max(1, ctx.vialMax))))
                        let ttlStr: String = {
                            let s = ctx.cacheTTLSec
                            if s <= 0 { return "缓存已冷" }
                            return s >= 60 ? "保鲜 \(s/60)m\(String(format: "%02d", s%60))s" : "保鲜 \(s)s"
                        }()

                        HStack(spacing: 6) {
                            Image(systemName: "drop.fill")
                                .font(.system(size: 11, weight: .semibold))
                                .foregroundColor(DS.brandPurple)
                            Text("512K 上下文水晶瓶")
                                .font(.system(size: 12, weight: .bold))
                            Spacer()
                            Text(ttlStr)
                                .font(.system(size: 10, weight: .semibold, design: .monospaced))
                                .foregroundColor(ctx.cacheTTLSec > 0 ? DS.brandGreen : .secondary)
                                .padding(.horizontal, 7)
                                .padding(.vertical, 2.5)
                                .background(Capsule().fill(ctx.cacheTTLSec > 0 ? DS.brandGreen.opacity(0.12) : Color.primary.opacity(0.06)))
                            Button(action: { store.refreshAnalytics(showFeedback: true) }) {
                                Image(systemName: "arrow.clockwise")
                                    .font(.system(size: 10, weight: .semibold))
                                    .foregroundColor(.secondary)
                            }
                            .buttonStyle(.plain)
                        }

                        HStack(alignment: .firstTextBaseline, spacing: 6) {
                            Text(String(format: "%.1f%%", ctx.vialPct))
                                .font(.system(size: 26, weight: .bold, design: .monospaced))
                                .foregroundColor(ctx.vialPct >= 75 ? DS.brandRed : (ctx.vialPct >= 45 ? DS.brandOrange : .primary))
                            Text("\(UsageFormat.tokens(ctx.vialTotal)) / 512k")
                                .font(.system(size: 11, weight: .medium, design: .monospaced))
                                .foregroundColor(.secondary)
                            Spacer()
                            Text("命中 \(UsageFormat.percent(ctx.cache_hit_rate))")
                                .font(.system(size: 10, weight: .semibold))
                                .foregroundColor(ctx.cache_hit_rate >= 0.6 ? DS.brandGreen : .secondary)
                        }

                        // 11pt 高质感四色光学液位条
                        GeometryReader { geo in
                            let fillW = max(10, geo.size.width * CGFloat(fillRatio))
                            let wR = fillW * CGFloat(Double(ctx.rulesTok) / Double(sumSeg))
                            let wS = fillW * CGFloat(Double(ctx.skillsTok) / Double(sumSeg))
                            let wC = fillW * CGFloat(Double(ctx.chatTok) / Double(sumSeg))
                            let wT = max(0, fillW - wR - wS - wC)
                            ZStack(alignment: .leading) {
                                RoundedRectangle(cornerRadius: 6, style: .continuous)
                                    .fill(Color.primary.opacity(0.07))
                                HStack(spacing: 1) {
                                    if wR > 0.5 { Rectangle().fill(DS.brandPurple).frame(width: wR) }
                                    if wS > 0.5 { Rectangle().fill(DS.brandTeal).frame(width: wS) }
                                    if wC > 0.5 { Rectangle().fill(DS.brandBlue).frame(width: wC) }
                                    if wT > 0.5 { Rectangle().fill(DS.brandOrange).frame(width: wT) }
                                }
                                .clipShape(RoundedRectangle(cornerRadius: 6, style: .continuous))
                            }
                        }
                        .frame(height: 11)

                        // 2×2 四段精准成分方阵（列间 24pt 呼吸间距，防数值与右列圆点相撞）
                        LazyVGrid(columns: [GridItem(.flexible(), spacing: 24), GridItem(.flexible())], spacing: 8) {
                            HStack(spacing: 5) {
                                Circle().fill(DS.brandPurple).frame(width: 6, height: 6)
                                Text("规则").font(.system(size: 10)).foregroundColor(.secondary)
                                Spacer()
                                Text(UsageFormat.tokens(ctx.rulesTok)).font(.system(size: 10, weight: .semibold, design: .monospaced))
                            }
                            HStack(spacing: 5) {
                                Circle().fill(DS.brandTeal).frame(width: 6, height: 6)
                                Text("Skills(\(ctx.skillsCnt))").font(.system(size: 10)).foregroundColor(.secondary)
                                Spacer()
                                Text(UsageFormat.tokens(ctx.skillsTok)).font(.system(size: 10, weight: .semibold, design: .monospaced))
                            }
                            HStack(spacing: 5) {
                                Circle().fill(DS.brandBlue).frame(width: 6, height: 6)
                                Text("对话").font(.system(size: 10)).foregroundColor(.secondary)
                                Spacer()
                                Text(UsageFormat.tokens(ctx.chatTok)).font(.system(size: 10, weight: .semibold, design: .monospaced))
                            }
                            HStack(spacing: 5) {
                                Circle().fill(DS.brandOrange).frame(width: 6, height: 6)
                                Text("工具").font(.system(size: 10)).foregroundColor(.secondary)
                                Spacer()
                                Text(UsageFormat.tokens(ctx.toolTok)).font(.system(size: 10, weight: .semibold, design: .monospaced))
                            }
                        }

                        Text("固定税 \(UsageFormat.tokens(ctx.rulesTok + ctx.skillsTok)) · \(ctx.title)")
                            .font(.system(size: 10))
                            .foregroundColor(.secondary)
                            .lineLimit(1)
                            .truncationMode(.tail)
                    } else {
                        HStack {
                            ProgressView().controlSize(.small)
                            Text("正在测算 512K 上下文成分...")
                                .font(.system(size: 11))
                                .foregroundColor(.secondary)
                        }
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                    }
                }
                .padding(16)
                .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
                .background(RoundedRectangle(cornerRadius: 16, style: .continuous).fill(DS.cardBg))
                .overlay(RoundedRectangle(cornerRadius: 16, style: .continuous).stroke(DS.border, lineWidth: 1))

                vialCard
                .sheet(isPresented: $showCalibrate) {
                    VStack(alignment: .leading, spacing: 14) {
                        Text("记录真实余量快照：\(activeAcc?.label ?? "")").font(.headline)
                        Text("对照 Antigravity 右下角弹窗里的真实余量记录，低于设置阈值时将主动发出通知。")
                            .font(.caption).foregroundColor(.secondary)
                        VStack(alignment: .leading, spacing: 6) {
                            Text("5 小时窗口剩余：\(Int(cal5h))%").font(.callout.monospacedDigit())
                            Slider(value: $cal5h, in: 0...100, step: 1)
                        }
                        VStack(alignment: .leading, spacing: 6) {
                            Text("本周 (7d) 剩余：\(Int(cal7d))%").font(.callout.monospacedDigit())
                            Slider(value: $cal7d, in: 0...100, step: 1)
                        }
                        HStack {
                            Spacer()
                            Button("取消") { showCalibrate = false }
                            Button("保存") {
                                if let a = activeAcc { store.calibrate(a.id, pct5h: Int(cal5h), pct7d: Int(cal7d)) }
                                showCalibrate = false
                            }
                            .buttonStyle(PrimaryPillButtonStyle(compact: true))
                        }
                    }
                    .padding(20)
                    .frame(width: 380)
                }

                if let pools = store.status?.family_pools, pools.contains(where: { $0.is_shared_pool }) {
                    let hasAnyFamily = pools.contains { $0.group.count == 1 }
                    VStack(alignment: .leading, spacing: 8) {
                        HStack {
                            Text(hasAnyFamily ? "独立家庭组真实额度池（去重）" : "独立账号真实额度池")
                                .font(.system(size: 12, weight: .semibold))
                                .foregroundColor(.secondary)
                            Spacer()
                            let g4Pools = pools.filter { $0.has_gemini4 }
                            Text("共 \(g4Pools.count) 个独立 G4 池")
                                .font(.system(size: 11, design: .monospaced))
                                .foregroundColor(.secondary)
                        }
                        LazyVGrid(columns: [GridItem(.adaptive(minimum: 155), spacing: 8)], spacing: 8) {
                            ForEach(pools) { pool in
                                let pctText = pool.g4_pct != nil ? "G4 \(pool.g4_pct!)%" : (pool.flash_pct != nil ? "Flash \(pool.flash_pct!)%" : "未探测")
                                let shareText = pool.is_shared_pool ? "共享·\(pool.member_count)号" : "独享"
                                let poolTitle = pool.group.count == 1 ? "\(pool.group)组" : pool.group
                                Button {
                                    if !pool.has_running && pool.needs_relogin_count < pool.member_count {
                                        store.switchTo(pool.primary_account_id)
                                    }
                                } label: {
                                    VStack(alignment: .leading, spacing: 4) {
                                        HStack {
                                            Text(poolTitle)
                                                .font(.system(size: 12, weight: .bold))
                                                .lineLimit(1)
                                            Text(shareText)
                                                .font(.system(size: 10))
                                                .foregroundColor(.secondary)
                                            Spacer()
                                            Text(pctText)
                                                .font(.system(size: 11, weight: .bold, design: .monospaced))
                                                .foregroundColor(pool.has_gemini4 ? DS.brandBlue : .secondary)
                                        }
                                        HStack {
                                            Text(pool.has_running ? "● 运行中" : pool.primary_account_id)
                                                .font(.system(size: 10))
                                                .foregroundColor(pool.has_running ? DS.brandGreen : .secondary)
                                                .lineLimit(1)
                                            Spacer()
                                            if !pool.reset_at.isEmpty {
                                                Text("\(pool.reset_at) 复位")
                                                    .font(.system(size: 10, design: .monospaced))
                                                    .foregroundColor(.secondary)
                                            }
                                        }
                                    }
                                    .padding(9)
                                    .background(RoundedRectangle(cornerRadius: 10).fill(DS.cardBg))
                                    .overlay(RoundedRectangle(cornerRadius: 10).stroke(pool.has_running ? DS.brandGreen.opacity(0.6) : DS.border, lineWidth: 1))
                                }
                                .buttonStyle(.plain)
                                .disabled(store.isBusy)
                            }
                        }
                    }
                }

                // 跨家庭 / 全池账号接力总览（双区隔：待轮换 vs 已用·冷却中）
                let hasFamilyGroups = (store.status?.accounts ?? []).contains { !$0.groupLetter.isEmpty }
                let usedAccounts = otherAccounts.filter {
                    $0.health == "cooldown" || $0.cooldown_remaining_min > 0 || $0.turns_5h > 0 || $0.remain_5h_pct < 100
                }
                let readyToRotate = otherAccounts.filter { acc in
                    !usedAccounts.contains(where: { $0.id == acc.id })
                }

                VStack(alignment: .leading, spacing: 12) {
                    HStack(spacing: 10) {
                        ZStack {
                            RoundedRectangle(cornerRadius: 8, style: .continuous)
                                .fill(
                                    LinearGradient(
                                        colors: [DS.brandGreen.opacity(0.22), DS.brandTeal.opacity(0.16)],
                                        startPoint: .topLeading,
                                        endPoint: .bottomTrailing
                                    )
                                )
                                .frame(width: 28, height: 28)
                            Image(systemName: "arrow.triangle.branch")
                                .font(.system(size: 12, weight: .bold))
                                .foregroundColor(DS.brandGreen)
                        }

                        VStack(alignment: .leading, spacing: 2) {
                            HStack(spacing: 6) {
                                Text(hasFamilyGroups ? "待轮换 · 跨家庭接力" : "待轮换 · 可立即接力")
                                    .font(.system(size: 14, weight: .bold))
                                Text("待轮换 \(readyToRotate.count)")
                                    .font(.system(size: 10, weight: .semibold, design: .monospaced))
                                    .foregroundColor(readyToRotate.count > 0 ? DS.brandGreen : .secondary)
                                    .padding(.horizontal, 7)
                                    .padding(.vertical, 2)
                                    .background(Capsule().fill((readyToRotate.count > 0 ? DS.brandGreen : Color.secondary).opacity(0.12)))
                                Text("支持 G4 \(g4ReadyCount)/\(accounts.count)")
                                    .font(.system(size: 10, weight: .semibold, design: .monospaced))
                                    .foregroundColor(DS.brandPurple)
                                    .padding(.horizontal, 7)
                                    .padding(.vertical, 2)
                                    .background(Capsule().fill(DS.brandPurple.opacity(0.12)))
                            }
                            Text(hasFamilyGroups ? "自动避开当前家庭组 · 满血与 G4 账号优先" : "满血空闲账号 · 按 G4 模型与可用性智能排序")
                                .font(.system(size: 11))
                                .foregroundColor(.secondary)
                        }

                        Spacer(minLength: 8)

                        HStack(spacing: 2) {
                            ForEach([("5h", "5H"), ("7d", "7D")], id: \.0) { key, label in
                                Button(label) { quotaLens = key }
                                    .buttonStyle(.plain)
                                    .font(.system(size: 10, weight: .bold, design: .monospaced))
                                    .foregroundColor(quotaLens == key ? .white : .secondary)
                                    .padding(.horizontal, 7)
                                    .padding(.vertical, 3)
                                    .background(Capsule().fill(quotaLens == key ? DS.brandBlue : Color.clear))
                            }
                        }
                        .padding(2)
                        .background(Capsule().fill(Color.primary.opacity(0.06)))

                        if let topAcc = recommended.first, !topAcc.running, topAcc.app_exists {
                            Button {
                                store.switchTo(topAcc.id)
                            } label: {
                                Label("切到首选 \(topAcc.label)", systemImage: "bolt.fill")
                            }
                            .buttonStyle(PrimaryPillButtonStyle(compact: true, tint: DS.brandGreen))
                            .fixedSize(horizontal: true, vertical: false)
                            .disabled(store.isBusy)
                        }
                    }

                    if readyToRotate.isEmpty {
                        HStack(spacing: 8) {
                            Image(systemName: "checkmark.seal")
                                .foregroundColor(.secondary)
                            Text("当前暂无满血待轮换账号，可在下方「已用」区查看冷却复位时间。")
                                .font(.system(size: 12))
                                .foregroundColor(.secondary)
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(14)
                        .background(RoundedRectangle(cornerRadius: 11, style: .continuous).fill(DS.insetBg))
                    } else {
                        LazyVGrid(columns: DS.cardGridColumns, spacing: DS.gridSpacing) {
                            ForEach(readyToRotate) { acc in
                                CockpitStyleAccountCard(
                                    acc: acc,
                                    isBusy: store.isBusy,
                                    activeGroupKey: activeGroupKey,
                                    isTopRecommended: acc.id == recommended.first?.id,
                                    isSelected: selectedRecId == acc.id || store.inspectedAccountId == acc.id,
                                    onSelect: {
                                        withAnimation(.easeOut(duration: 0.15)) {
                                            selectedRecId = (selectedRecId == acc.id) ? nil : acc.id
                                            store.inspectedAccountId = acc.id
                                        }
                                    },
                                    onSwitch: { store.switchTo(acc.id) },
                                    onToggleCooldown: { store.setCooldown(acc.id, hours: 5) },
                                    onSetModelTier: { tier in store.setModelTier(acc.id, tier: tier) },
                                    quotaLens: quotaLens,
                                    boundNode: store.status?.account_nodes?[acc.id] ?? "",
                                    clashCandidates: (store.clashStatus ?? store.status?.clash)?.candidates.map { $0.name } ?? [],
                                    onSetAccountNode: { node in store.setAccountNode(acc.id, node: node) },
                                    guardStore: store
                                )
                            }
                        }
                    }
                }
                .padding(14)
                .background(
                    RoundedRectangle(cornerRadius: DS.cardRadius, style: .continuous)
                        .fill(DS.cardBg.opacity(0.65))
                )
                .overlay(
                    RoundedRectangle(cornerRadius: DS.cardRadius, style: .continuous)
                        .stroke(DS.border, lineWidth: 1)
                )

                // 已用 · 刚切出 / 冷却中（独立暖琥珀区隔）
                VStack(alignment: .leading, spacing: 12) {
                    HStack(spacing: 10) {
                        ZStack {
                            RoundedRectangle(cornerRadius: 8, style: .continuous)
                                .fill(DS.brandOrange.opacity(0.18))
                                .frame(width: 28, height: 28)
                            Image(systemName: "clock.badge.checkmark")
                                .font(.system(size: 12, weight: .bold))
                                .foregroundColor(DS.brandOrange)
                        }

                        VStack(alignment: .leading, spacing: 2) {
                            HStack(spacing: 6) {
                                Text("已用 · 休息 / 冷却中")
                                    .font(.system(size: 14, weight: .bold))
                                Text("已用 \(usedAccounts.count)")
                                    .font(.system(size: 10, weight: .semibold, design: .monospaced))
                                    .foregroundColor(DS.brandOrange)
                                    .padding(.horizontal, 7)
                                    .padding(.vertical, 2)
                                    .background(Capsule().fill(DS.brandOrange.opacity(0.15)))
                            }
                            Text("近 5 小时内使用过或冷却中 · 展示切入→退出时间与用时 · 窗口复位后自动回到待轮换，也可右键提前放回")
                                .font(.system(size: 11))
                                .foregroundColor(.secondary)
                        }
                        Spacer(minLength: 0)
                    }

                    if usedAccounts.isEmpty {
                        HStack(spacing: 8) {
                            Image(systemName: "sparkles")
                                .foregroundColor(DS.brandTeal)
                            Text("当前暂无已用账号，全池满血可轮换")
                                .font(.system(size: 12))
                                .foregroundColor(.secondary)
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(12)
                        .background(RoundedRectangle(cornerRadius: 11, style: .continuous).fill(DS.insetBg))
                    } else {
                        LazyVGrid(columns: DS.cardGridColumns, spacing: DS.gridSpacing) {
                            ForEach(usedAccounts) { acc in
                                CockpitStyleAccountCard(
                                    acc: acc,
                                    isBusy: store.isBusy,
                                    activeGroupKey: activeGroupKey,
                                    isTopRecommended: false,
                                    isSelected: selectedRecId == acc.id || store.inspectedAccountId == acc.id,
                                    onSelect: {
                                        withAnimation(.easeOut(duration: 0.15)) {
                                            selectedRecId = (selectedRecId == acc.id) ? nil : acc.id
                                            store.inspectedAccountId = acc.id
                                        }
                                    },
                                    onSwitch: { store.switchTo(acc.id) },
                                    onToggleCooldown: { store.setCooldown(acc.id, hours: 5) },
                                    onSetModelTier: { tier in store.setModelTier(acc.id, tier: tier) },
                                    quotaLens: quotaLens,
                                    boundNode: store.status?.account_nodes?[acc.id] ?? "",
                                    clashCandidates: (store.clashStatus ?? store.status?.clash)?.candidates.map { $0.name } ?? [],
                                    onSetAccountNode: { node in store.setAccountNode(acc.id, node: node) },
                                    guardStore: store
                                )
                            }
                        }
                    }
                }
                .padding(14)
                .background(
                    RoundedRectangle(cornerRadius: DS.cardRadius, style: .continuous)
                        .fill(DS.brandOrange.opacity(0.055))
                )
                .overlay(
                    RoundedRectangle(cornerRadius: DS.cardRadius, style: .continuous)
                        .stroke(DS.brandOrange.opacity(0.28), lineWidth: 1)
                )

                // 最近接力轨迹 + 3 步引导合并底栏
                VStack(alignment: .leading, spacing: 8) {
                    if let hist = store.status?.switch_history, let latest = hist.first {
                        HStack(spacing: 8) {
                            Image(systemName: "clock.arrow.circlepath")
                                .foregroundColor(DS.brandBlue)
                                .font(.system(size: 11))
                            Text("最近接力：\(latest.time)  \(latest.from_id) → \(latest.to_id)")
                                .font(.system(size: 11, weight: .semibold).monospacedDigit())
                            if latest.cross_group == true {
                                Text("跨家庭组")
                                    .font(.system(size: 10, weight: .semibold))
                                    .foregroundColor(DS.brandGreen)
                                    .padding(.horizontal, 6).padding(.vertical, 1.5)
                                    .background(Capsule().fill(DS.brandGreen.opacity(0.12)))
                            }
                            Spacer()
                        }
                    }

                    HStack(alignment: .top, spacing: 8) {
                        Label("无缝续接 3 步：", systemImage: "lightbulb.fill")
                            .foregroundColor(DS.brandBlue)
                            .font(.system(size: 11, weight: .semibold))
                            .fixedSize(horizontal: true, vertical: false)
                        Text("① 点「一键跨组接力」自动生成 HANDOFF_AUTO.md 并安全退旧号  →  ② 新号窗口自动拉起并同步历史  →  ③ 新对话直接 Cmd+V 发送接力词")
                            .fixedSize(horizontal: false, vertical: true)
                        Spacer(minLength: 0)
                    }
                    .font(.system(size: 11))
                    .foregroundColor(.secondary)
                }
                .padding(.horizontal, 14)
                .padding(.vertical, 10)
                .background(RoundedRectangle(cornerRadius: 10).fill(DS.cardBg))
                .overlay(RoundedRectangle(cornerRadius: 10).stroke(DS.border, lineWidth: 1))
            }
            .padding(20)
        }
        .background(DS.canvasBg)
    }
}
