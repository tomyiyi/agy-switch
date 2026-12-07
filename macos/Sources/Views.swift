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
                            .font(.system(size: 11.5, weight: .medium))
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
                if let a = activeAcc, a.calibrated, (a.remain_5h_pct <= store.lowQuotaThreshold || a.remain_7d_pct <= store.lowQuotaThreshold) {
                    HStack(spacing: 10) {
                        Image(systemName: "exclamationmark.triangle.fill")
                            .foregroundColor(DS.brandOrange)
                        Text("当前账号 \(a.label) 校准余量已 ≤ \(store.lowQuotaThreshold)%（5h: \(a.remain_5h_pct)% · 周: \(a.remain_7d_pct)%），建议立即跨家庭组接力。")
                            .font(.system(size: 12, weight: .medium))
                        Spacer()
                        Button("立即跨组接力") { store.switchTo("") }
                            .buttonStyle(PrimaryPillButtonStyle(compact: true, tint: DS.brandOrange))
                            .disabled(store.isBusy)
                    }
                    .padding(.horizontal, 14)
                    .padding(.vertical, 10)
                    .background(RoundedRectangle(cornerRadius: 10).fill(DS.brandOrange.opacity(0.12)))
                    .overlay(RoundedRectangle(cornerRadius: 10).stroke(DS.brandOrange.opacity(0.4), lineWidth: 1))
                }

                // MARK: Bento 旗舰双舱（宽屏 6:4 并排 · 并屏自动上下叠放）
                let heroCard = VStack(alignment: .leading, spacing: 14) {
                    // 顶行状态标签
                    HStack(spacing: 7) {
                        HStack(spacing: 5) {
                            Circle()
                                .fill(activeAcc != nil ? Color(red: 0.25, green: 0.90, blue: 0.63) : Color.gray)
                                .frame(width: 7, height: 7)
                            Text(activeAcc != nil ? "当前驾驶中" : "未运行")
                                .font(.system(size: 10.5, weight: .semibold))
                                .foregroundColor(.white.opacity(0.85))
                        }
                        .padding(.horizontal, 8)
                        .padding(.vertical, 3)
                        .background(Capsule().fill(Color.white.opacity(0.10)))

                        if let a = activeAcc, a.hasGemini4 {
                            HStack(spacing: 4) {
                                Circle().fill(Color(red: 0.72, green: 0.56, blue: 1.0)).frame(width: 5.5, height: 5.5)
                                Text(a.displayModelBadge)
                                    .font(.system(size: 10, weight: .bold))
                                    .foregroundColor(Color(red: 0.85, green: 0.76, blue: 1.0))
                            }
                            .padding(.horizontal, 8)
                            .padding(.vertical, 3)
                            .background(Capsule().fill(Color(red: 0.55, green: 0.36, blue: 0.96).opacity(0.28)))
                        }

                        if let a = activeAcc, a.pid > 0 {
                            Text("PID \(a.pid)")
                                .font(.system(size: 10, weight: .medium, design: .monospaced))
                                .foregroundColor(.white.opacity(0.55))
                        }

                        Spacer()

                        if let a = activeAcc, a.reset_5h_min > 0 {
                            Text("5h重置 \(a.reset_5h_min / 60)h\(a.reset_5h_min % 60)m")
                                .font(.system(size: 10.5, weight: .semibold, design: .monospaced))
                                .foregroundColor(Color(red: 1.0, green: 0.76, blue: 0.35))
                                .padding(.horizontal, 8)
                                .padding(.vertical, 3)
                                .background(Capsule().fill(Color.orange.opacity(0.18)))
                        }
                        if let a = activeAcc, let resetAt = a.cockpit_quota?.g4_reset_at, !resetAt.isEmpty {
                            Text("复位 \(resetAt)")
                                .font(.system(size: 10.5, weight: .semibold, design: .monospaced))
                                .foregroundColor(Color(red: 0.85, green: 0.76, blue: 1.0))
                                .padding(.horizontal, 8)
                                .padding(.vertical, 3)
                                .background(Capsule().fill(Color(red: 0.55, green: 0.36, blue: 0.96).opacity(0.28)))
                        }
                    }

                    // 账号主标题与邮箱
                    VStack(alignment: .leading, spacing: 4) {
                        Text(activeAcc?.shortTitle ?? "Antigravity 未启动")
                            .font(.system(size: 24, weight: .bold, design: .rounded))
                            .foregroundColor(.white)
                            .lineLimit(1)
                        HStack(spacing: 10) {
                            if let email = activeAcc?.displayEmail, !email.isEmpty {
                                Text(email)
                                    .font(.system(size: 11.5, design: .monospaced))
                                    .foregroundColor(.white.opacity(0.68))
                                    .lineLimit(1)
                            }
                            if let a = activeAcc, !a.displaySwitchIn.isEmpty {
                                let dur = a.sessionDurationMin
                                let durTxt = dur >= 60 ? "\(dur / 60)h\(dur % 60)m" : "\(max(1, dur))m"
                                Text("▶ 切入 \(a.displaySwitchIn) · 已跑 \(durTxt)")
                                    .font(.system(size: 10.5, weight: .semibold, design: .monospaced))
                                    .foregroundColor(Color(red: 0.25, green: 0.90, blue: 0.63))
                                    .padding(.horizontal, 7)
                                    .padding(.vertical, 2)
                                    .background(Capsule().fill(Color(red: 0.25, green: 0.90, blue: 0.63).opacity(0.16)))
                            }
                            if let a = activeAcc {
                                let fam = FamilyVisual.from(a)
                                if !fam.shortBadge.isEmpty {
                                    Text("\(fam.shortBadge)\(fam.isManager ? "·主" : "")\(fam.isSolo ? " · 独享" : "")")
                                        .font(.system(size: 10.5, weight: .medium))
                                        .foregroundColor(.white.opacity(0.6))
                                }
                            }
                        }
                    }

                    // 三列锐利大数字指标（无套娃）
                    HStack(spacing: 16) {
                        VStack(alignment: .leading, spacing: 2) {
                            Text("近 5 小时")
                                .font(.system(size: 10))
                                .foregroundColor(.white.opacity(0.5))
                            HStack(alignment: .firstTextBaseline, spacing: 3) {
                                Text("\(activeAcc?.turns_5h ?? 0)")
                                    .font(.system(size: 22, weight: .bold, design: .monospaced))
                                    .foregroundColor(.white)
                                Text("轮")
                                    .font(.system(size: 11))
                                    .foregroundColor(.white.opacity(0.55))
                            }
                        }
                        Rectangle().fill(Color.white.opacity(0.12)).frame(width: 1, height: 30)
                        VStack(alignment: .leading, spacing: 2) {
                            Text("近 7 天累计")
                                .font(.system(size: 10))
                                .foregroundColor(.white.opacity(0.5))
                            HStack(alignment: .firstTextBaseline, spacing: 3) {
                                Text("\(activeAcc?.turns_7d ?? 0)")
                                    .font(.system(size: 22, weight: .bold, design: .monospaced))
                                    .foregroundColor(.white)
                                Text("轮")
                                    .font(.system(size: 11))
                                    .foregroundColor(.white.opacity(0.55))
                            }
                        }
                        Rectangle().fill(Color.white.opacity(0.12)).frame(width: 1, height: 30)
                        VStack(alignment: .leading, spacing: 2) {
                            Text("可接力 / G4 池")
                                .font(.system(size: 10))
                                .foregroundColor(.white.opacity(0.5))
                            HStack(alignment: .firstTextBaseline, spacing: 4) {
                                Text("\(relayReadyCount)")
                                    .font(.system(size: 22, weight: .bold, design: .monospaced))
                                    .foregroundColor(Color(red: 0.25, green: 0.90, blue: 0.63))
                                Text("/ \(g4ReadyCount) G4")
                                    .font(.system(size: 11, weight: .semibold, design: .monospaced))
                                    .foregroundColor(Color(red: 0.78, green: 0.66, blue: 1.0))
                            }
                            Text("共 \(accounts.count) 号 · 1 运行\(cooldownCount > 0 ? " · \(cooldownCount) 冷却" : "")")
                                .font(.system(size: 9.5))
                                .foregroundColor(.white.opacity(0.55))
                        }
                        Spacer(minLength: 0)
                    }

                    // 底部发光主按钮 + 玻璃辅助操作
                    HStack(spacing: 9) {
                        Button(action: {
                            if let selId = selectedRecId, recommended.contains(where: { $0.id == selId }) {
                                store.switchTo(selId)
                            } else {
                                store.switchTo("")
                            }
                        }) {
                            HStack(spacing: 6) {
                                Image(systemName: "bolt.fill")
                                    .font(.system(size: 12, weight: .bold))
                                Text(selectedTarget != nil
                                    ? ((selectedRecId != nil && selectedTarget!.id == selectedRecId) ? "切换到 → \(selectedTarget!.label)" : "一键跨组接力 → \(selectedTarget!.label)")
                                    : "一键跨组接力")
                                    .font(.system(size: 12.5, weight: .bold))
                                    .lineLimit(1)
                            }
                            .foregroundColor(Color(red: 0.07, green: 0.09, blue: 0.14))
                            .padding(.horizontal, 15)
                            .padding(.vertical, 8.5)
                            .background(
                                Capsule()
                                    .fill(Color.white)
                                    .shadow(color: Color.white.opacity(0.22), radius: 8, y: 2)
                            )
                        }
                        .buttonStyle(.plain)
                        .fixedSize(horizontal: true, vertical: false)
                        .disabled(store.isBusy || recommended.isEmpty)

                        if let a = activeAcc {
                            Button(action: { store.inspectedAccountId = a.id }) {
                                Label("详情与校准", systemImage: "slider.horizontal.3")
                                    .font(.system(size: 11.5, weight: .semibold))
                                    .foregroundColor(.white.opacity(0.88))
                                    .padding(.horizontal, 11)
                                    .padding(.vertical, 8)
                                    .background(Capsule().fill(Color.white.opacity(0.11)))
                            }
                            .buttonStyle(.plain)
                            .fixedSize(horizontal: true, vertical: false)
                        }

                        Spacer(minLength: 0)
                    }
                }
                .padding(18)
                .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
                .background(
                    ZStack {
                        LinearGradient(
                            colors: [
                                Color(red: 0.082, green: 0.098, blue: 0.145),
                                Color(red: 0.106, green: 0.133, blue: 0.215),
                            ],
                            startPoint: .topLeading,
                            endPoint: .bottomTrailing
                        )
                        RadialGradient(
                            colors: [DS.brandBlue.opacity(0.32), Color.clear],
                            center: .topTrailing,
                            startRadius: 10,
                            endRadius: 240
                        )
                        RadialGradient(
                            colors: [DS.brandPurple.opacity(0.22), Color.clear],
                            center: .bottomLeading,
                            startRadius: 10,
                            endRadius: 200
                        )
                    }
                )
                .clipShape(RoundedRectangle(cornerRadius: 16, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: 16, style: .continuous)
                        .stroke(Color.white.opacity(0.12), lineWidth: 1)
                )
                .shadow(color: Color.black.opacity(0.16), radius: 14, y: 5)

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
                                .font(.system(size: 11.5, weight: .semibold))
                                .foregroundColor(DS.brandPurple)
                            Text("512K 上下文水晶瓶")
                                .font(.system(size: 12.5, weight: .bold))
                            Spacer()
                            Text(ttlStr)
                                .font(.system(size: 10, weight: .semibold, design: .monospaced))
                                .foregroundColor(ctx.cacheTTLSec > 0 ? DS.brandGreen : .secondary)
                                .padding(.horizontal, 7)
                                .padding(.vertical, 2.5)
                                .background(Capsule().fill(ctx.cacheTTLSec > 0 ? DS.brandGreen.opacity(0.12) : Color.primary.opacity(0.06)))
                            Button(action: { store.refreshAnalytics(showFeedback: true) }) {
                                Image(systemName: "arrow.clockwise")
                                    .font(.system(size: 10.5, weight: .semibold))
                                    .foregroundColor(.secondary)
                            }
                            .buttonStyle(.plain)
                        }

                        HStack(alignment: .firstTextBaseline, spacing: 6) {
                            Text(String(format: "%.1f%%", ctx.vialPct))
                                .font(.system(size: 26, weight: .bold, design: .monospaced))
                                .foregroundColor(ctx.vialPct >= 75 ? DS.brandRed : (ctx.vialPct >= 45 ? DS.brandOrange : .primary))
                            Text("\(UsageFormat.tokens(ctx.vialTotal)) / 512k")
                                .font(.system(size: 11.5, weight: .medium, design: .monospaced))
                                .foregroundColor(.secondary)
                            Spacer()
                            Text("命中 \(UsageFormat.percent(ctx.cache_hit_rate))")
                                .font(.system(size: 10.5, weight: .semibold))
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

                        // 2×2 四段精准成分方阵
                        LazyVGrid(columns: [GridItem(.flexible()), GridItem(.flexible())], spacing: 6) {
                            HStack(spacing: 5) {
                                Circle().fill(DS.brandPurple).frame(width: 6, height: 6)
                                Text("规则").font(.system(size: 10.5)).foregroundColor(.secondary)
                                Spacer()
                                Text(UsageFormat.tokens(ctx.rulesTok)).font(.system(size: 10.5, weight: .semibold, design: .monospaced))
                            }
                            HStack(spacing: 5) {
                                Circle().fill(DS.brandTeal).frame(width: 6, height: 6)
                                Text("Skills(\(ctx.skillsCnt))").font(.system(size: 10.5)).foregroundColor(.secondary)
                                Spacer()
                                Text(UsageFormat.tokens(ctx.skillsTok)).font(.system(size: 10.5, weight: .semibold, design: .monospaced))
                            }
                            HStack(spacing: 5) {
                                Circle().fill(DS.brandBlue).frame(width: 6, height: 6)
                                Text("对话").font(.system(size: 10.5)).foregroundColor(.secondary)
                                Spacer()
                                Text(UsageFormat.tokens(ctx.chatTok)).font(.system(size: 10.5, weight: .semibold, design: .monospaced))
                            }
                            HStack(spacing: 5) {
                                Circle().fill(DS.brandOrange).frame(width: 6, height: 6)
                                Text("工具").font(.system(size: 10.5)).foregroundColor(.secondary)
                                Spacer()
                                Text(UsageFormat.tokens(ctx.toolTok)).font(.system(size: 10.5, weight: .semibold, design: .monospaced))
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
                                .font(.system(size: 11.5))
                                .foregroundColor(.secondary)
                        }
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                    }
                }
                .padding(16)
                .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
                .background(RoundedRectangle(cornerRadius: 16, style: .continuous).fill(DS.cardBg))
                .overlay(RoundedRectangle(cornerRadius: 16, style: .continuous).stroke(DS.border, lineWidth: 1))

                ViewThatFits(in: .horizontal) {
                    HStack(alignment: .top, spacing: 14) {
                        heroCard.frame(minWidth: 400)
                        vialCard.frame(minWidth: 280, maxWidth: 360)
                    }
                    VStack(spacing: 12) {
                        heroCard
                        vialCard
                    }
                }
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
                                                .font(.system(size: 11.5, weight: .bold, design: .monospaced))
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
                                                    .font(.system(size: 9.5, design: .monospaced))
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
                                .font(.system(size: 12.5, weight: .bold))
                                .foregroundColor(DS.brandGreen)
                        }

                        VStack(alignment: .leading, spacing: 2) {
                            HStack(spacing: 6) {
                                Text(hasFamilyGroups ? "待轮换 · 跨家庭接力" : "待轮换 · 可立即接力")
                                    .font(.system(size: 14, weight: .bold))
                                Text("待轮换 \(readyToRotate.count)")
                                    .font(.system(size: 10.5, weight: .semibold, design: .monospaced))
                                    .foregroundColor(readyToRotate.count > 0 ? DS.brandGreen : .secondary)
                                    .padding(.horizontal, 7)
                                    .padding(.vertical, 2)
                                    .background(Capsule().fill((readyToRotate.count > 0 ? DS.brandGreen : Color.secondary).opacity(0.12)))
                                Text("支持 G4 \(g4ReadyCount)/\(accounts.count)")
                                    .font(.system(size: 10.5, weight: .semibold, design: .monospaced))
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
                                    onSetAccountNode: { node in store.setAccountNode(acc.id, node: node) }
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
                                .font(.system(size: 12.5, weight: .bold))
                                .foregroundColor(DS.brandOrange)
                        }

                        VStack(alignment: .leading, spacing: 2) {
                            HStack(spacing: 6) {
                                Text("已用 · 休息 / 冷却中")
                                    .font(.system(size: 14, weight: .bold))
                                Text("已用 \(usedAccounts.count)")
                                    .font(.system(size: 10.5, weight: .semibold, design: .monospaced))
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
                                    onSetAccountNode: { node in store.setAccountNode(acc.id, node: node) }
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
                                .font(.system(size: 11.5))
                            Text("最近接力：\(latest.time)  \(latest.from_id) → \(latest.to_id)")
                                .font(.system(size: 11.5, weight: .semibold).monospacedDigit())
                            if latest.cross_group == true {
                                Text("跨家庭组")
                                    .font(.system(size: 9.5, weight: .semibold))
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
                            .font(.system(size: 11.5, weight: .semibold))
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

// MARK: - 2. 账号池页（家庭组分区折叠 + 主号强区分 + 结构化分组编辑器）
struct AccountsView: View {
    @ObservedObject var store: SwitchStore
    @State private var filter: String = "all"
    @State private var onlyGemini4: Bool = false
    @State private var layoutMode: String = UserDefaults.standard.string(forKey: "agy_layout") ?? "grid"
    @State private var groupByFamily: Bool = UserDefaults.standard.object(forKey: "agy_group_family") == nil ? true : UserDefaults.standard.bool(forKey: "agy_group_family")
    @State private var sinkUsedToday: Bool = UserDefaults.standard.object(forKey: "agy_sink_used_today") == nil ? true : UserDefaults.standard.bool(forKey: "agy_sink_used_today")
    @State private var collapsedGroups: Set<String> = []
    @State private var searchText: String = ""

    @State private var showAddSheet: Bool = false
    @State private var newAccId: String = ""
    @State private var newAccGroup: String = ""
    @State private var newAccIsManager: Bool = false
    @State private var newAccNote: String = ""
    @State private var launchAfterAdd: Bool = false

    @State private var editingNoteAcc: AccountInfo? = nil
    @State private var deletingAcc: AccountInfo? = nil
    @State private var showDeleteConfirm: Bool = false

    private func accountSortRank(_ acc: AccountInfo) -> Int {
        if acc.running { return 0 }
        let isReady = acc.logged_in && acc.health != "cooldown" && !acc.isFlagged && !acc.isEmailMismatch
        if isReady {
            if acc.id == "main" { return 1 }
            return acc.hasGemini4 ? 2 : 3
        }
        if acc.health == "cooldown" { return 4 }
        return 5
    }

    private func isUsedToday(_ acc: AccountInfo) -> Bool {
        acc.running || acc.health == "cooldown" || acc.recencyTier == "recent_5h" || acc.recencyBadgeText.hasPrefix("今日用过")
    }

    private func nextRelaySuggestions(_ items: [AccountInfo]) -> [AccountInfo] {
        let candidates = sortAccountsForDisplay(items.filter {
            !$0.running && $0.logged_in && $0.health != "cooldown" && !$0.isFlagged && !$0.isEmailMismatch
        })
        let tier1 = candidates.filter { $0.hasGemini4 && !isUsedToday($0) }
        let tier2 = candidates.filter { $0.hasGemini4 && isUsedToday($0) && $0.recencyTier != "recent_5h" }
        let tier3 = candidates.filter { !$0.hasGemini4 && !isUsedToday($0) }
        return Array((tier1 + tier2 + tier3).prefix(2))
    }

    @ViewBuilder
    private func renderPartitionedAccounts(_ items: [AccountInfo], activeGroupKey: String?, topRecId: String?) -> some View {
        let fresh = items.filter { !isUsedToday($0) }
        let usedToday = items.filter { isUsedToday($0) }.sorted { a, b in
            if a.running != b.running { return !a.running }
            let aDone = (a.turns_5h == 0 && a.recencyTier != "recent_5h" && a.health != "cooldown" && a.cooldown_remaining_min == 0)
            let bDone = (b.turns_5h == 0 && b.recencyTier != "recent_5h" && b.health != "cooldown" && b.cooldown_remaining_min == 0)
            if aDone != bDone { return aDone }
            if a.estimatedResetMin != b.estimatedResetMin { return a.estimatedResetMin < b.estimatedResetMin }
            return a.label.localizedStandardCompare(b.label) == .orderedAscending
        }
        if sinkUsedToday && !fresh.isEmpty && !usedToday.isEmpty {
            VStack(alignment: .leading, spacing: 14) {
                VStack(alignment: .leading, spacing: 8) {
                    Text("今日未用 · 可直接选 (\(fresh.count))")
                        .font(DS.fontSub)
                        .foregroundColor(.secondary)
                    renderAccounts(fresh, activeGroupKey: activeGroupKey, topRecId: topRecId)
                }
                VStack(alignment: .leading, spacing: 8) {
                    Text("今日已用 · 按恢复时间排序 (\(usedToday.count))")
                        .font(DS.fontSub)
                        .foregroundColor(.secondary)
                    renderAccounts(usedToday, activeGroupKey: activeGroupKey, topRecId: topRecId)
                }
            }
        } else {
            renderAccounts(items, activeGroupKey: activeGroupKey, topRecId: topRecId)
        }
    }

    private func sortAccountsForDisplay(_ items: [AccountInfo]) -> [AccountInfo] {
        items.sorted { a, b in
            if a.id == "main" && b.id != "main" { return true }
            if b.id == "main" && a.id != "main" { return false }
            return a.label.localizedStandardCompare(b.label) == .orderedAscending
        }
    }

    private func buildSections(_ list: [AccountInfo]) -> [(key: String, tint: Color, isSoloSection: Bool, items: [AccountInfo])] {
        var bucket: [String: (tint: Color, items: [AccountInfo])] = [:]
        for acc in list {
            let fam = FamilyVisual.from(acc)
            var entry = bucket[fam.groupKey] ?? (tint: fam.tint, items: [])
            entry.items.append(acc)
            bucket[fam.groupKey] = entry
        }
        return bucket.map { (k, v) in
            let sortedItems = sortAccountsForDisplay(v.items)
            let isSolo = k != "未分组" && sortedItems.contains(where: { $0.isSoloGroup })
            return (key: k, tint: v.tint, isSoloSection: isSolo, items: sortedItems)
        }.sorted { a, b in
            if a.key == "未分组" { return false }
            if b.key == "未分组" { return true }
            if a.isSoloSection != b.isSoloSection { return a.isSoloSection }
            return a.key < b.key
        }
    }

    @ViewBuilder
    private func renderAccounts(_ items: [AccountInfo], activeGroupKey: String?, topRecId: String?) -> some View {
        if layoutMode == "list" {
            LazyVStack(spacing: 8) {
                ForEach(items) { acc in
                    AccountListRow(
                        acc: acc,
                        isBusy: store.isBusy,
                        onSwitch: { store.switchTo(acc.id) },
                        onToggleCooldown: { store.setCooldown(acc.id, hours: acc.health == "cooldown" ? 0 : 5) },
                        onEditNote: { editingNoteAcc = acc },
                        onDelete: {
                            deletingAcc = acc
                            showDeleteConfirm = true
                        }
                    )
                }
            }
        } else if layoutMode == "compact" {
            LazyVGrid(columns: DS.compactGridColumns, spacing: 10) {
                ForEach(items) { acc in
                    CompactMiniAccountCard(
                        acc: acc,
                        isBusy: store.isBusy,
                        onSwitch: { store.switchTo(acc.id) },
                        onEditNote: { editingNoteAcc = acc },
                        onSetModelTier: { tier in store.setModelTier(acc.id, tier: tier) }
                    )
                }
            }
        } else {
            LazyVGrid(columns: DS.cardGridColumns, spacing: DS.gridSpacing) {
                ForEach(items) { acc in
                    CockpitStyleAccountCard(
                        acc: acc,
                        isBusy: store.isBusy,
                        activeGroupKey: activeGroupKey,
                        isTopRecommended: acc.id == topRecId,
                        isSelected: store.inspectedAccountId == acc.id,
                        onSelect: {
                            withAnimation(.easeOut(duration: 0.15)) {
                                store.inspectedAccountId = (store.inspectedAccountId == acc.id) ? nil : acc.id
                            }
                        },
                        onSwitch: { store.switchTo(acc.id) },
                        onToggleCooldown: { store.setCooldown(acc.id, hours: acc.health == "cooldown" ? 0 : 5) },
                        onEditNote: { store.inspectedAccountId = acc.id },
                        onDelete: {
                            deletingAcc = acc
                            showDeleteConfirm = true
                        },
                        onSetModelTier: { tier in store.setModelTier(acc.id, tier: tier) }
                    )
                }
            }
        }
    }

    var body: some View {
        let all = store.status?.accounts ?? []
        let activeAcc = all.first(where: { $0.running })
        let activeGroupKey = activeAcc.map { FamilyVisual.from($0).groupKey }
        let topRecId = store.topRecommendedAccount?.id
        let filtered = sortAccountsForDisplay(all.filter { acc in
            let matchFilter = (filter == "all")
                || (filter == "fresh" && !isUsedToday(acc) && acc.logged_in && !acc.isFlagged && !acc.isEmailMismatch)
                || (filter == "used" && isUsedToday(acc))
                || (filter == "pending" && (!acc.logged_in || acc.isFlagged || acc.isEmailMismatch || acc.health == "cooldown"))
            let matchG4 = !onlyGemini4 || acc.hasGemini4
            let q = searchText.trimmingCharacters(in: .whitespaces)
            let matchSearch = q.isEmpty
                || acc.label.localizedCaseInsensitiveContains(q)
                || acc.displayEmail.localizedCaseInsensitiveContains(q)
                || acc.groupLetter.localizedCaseInsensitiveContains(q)
                || acc.note.localizedCaseInsensitiveContains(q)
                || acc.displayModelBadge.localizedCaseInsensitiveContains(q)
            return matchFilter && matchG4 && matchSearch
        })
        let sections = buildSections(filtered)

        VStack(alignment: .leading, spacing: 12) {
            // 响应式双行工具栏：全屏舒展、并屏窄窗绝不挤压成竖条或裁字
            VStack(alignment: .leading, spacing: 9) {
                // 第 1 行：搜索框 + 全局操作
                HStack(spacing: 8) {
                    TextField("搜索账号名、邮箱、家庭组或 G4...", text: $searchText)
                        .textFieldStyle(.roundedBorder)
                        .frame(minWidth: 160, maxWidth: 280)

                    Spacer(minLength: 8)

                    if all.contains(where: { $0.health == "cooldown" }) {
                        Button("解除冷却") { store.clearAllCooldowns() }
                            .buttonStyle(SubtlePillButtonStyle())
                            .fixedSize(horizontal: true, vertical: false)
                    }

                    Button(action: { store.refresh(showFeedback: true) }) {
                        Label("刷新", systemImage: "arrow.clockwise")
                    }
                    .buttonStyle(SubtlePillButtonStyle())
                    .fixedSize(horizontal: true, vertical: false)

                    Button(action: {
                        newAccId = ""
                        newAccGroup = ""
                        newAccIsManager = false
                        newAccNote = ""
                        launchAfterAdd = false
                        showAddSheet = true
                    }) {
                        Label("添加账号", systemImage: "plus")
                    }
                    .buttonStyle(PrimaryPillButtonStyle(compact: true))
                    .fixedSize(horizontal: true, vertical: false)
                }

                // 第 2 行：自适应状态筛选 + G4 专属过滤 + 分组/布局视图控制（窄窗自动换行绝不重叠）
                let g4Count = all.filter { $0.hasGemini4 }.count
                let pendingCount = all.filter { !$0.logged_in || $0.isFlagged || $0.isEmailMismatch || $0.health == "cooldown" }.count
                let statusPicker = Picker("", selection: $filter) {
                    Text("全部 (\(all.count))").tag("all")
                    Text("今日未用 (\(all.filter { !isUsedToday($0) && $0.logged_in && !$0.isFlagged && !$0.isEmailMismatch }.count))").tag("fresh")
                    Text("今日已用 (\(all.filter { isUsedToday($0) }.count))").tag("used")
                    if pendingCount > 0 {
                        Text("异常 (\(pendingCount))").tag("pending")
                    }
                }
                .pickerStyle(.segmented)
                .fixedSize(horizontal: true, vertical: false)

                let g4ToggleBtn = Button(action: { onlyGemini4.toggle() }) {
                    HStack(spacing: 4) {
                        Image(systemName: "sparkles")
                            .font(.system(size: 11, weight: .semibold))
                        Text("仅看 G4 (\(g4Count))")
                            .font(DS.fontSub)
                    }
                    .foregroundColor(onlyGemini4 ? DS.brandBlue : .primary)
                    .padding(.horizontal, 10)
                    .padding(.vertical, 5)
                    .background(
                        Capsule()
                            .fill(onlyGemini4 ? DS.brandBlue.opacity(0.10) : DS.cardBg)
                            .overlay(Capsule().stroke(onlyGemini4 ? DS.brandBlue.opacity(0.35) : DS.border, lineWidth: 1))
                    )
                }
                .buttonStyle(.plain)
                .fixedSize(horizontal: true, vertical: false)
                .help("只显示已升级 Gemini 4 的账号（可在卡片右键手动标记 G4 / G3.8）")

                let rightControls = HStack(spacing: 8) {
                    Button(action: {
                        sinkUsedToday.toggle()
                        UserDefaults.standard.set(sinkUsedToday, forKey: "agy_sink_used_today")
                    }) {
                        HStack(spacing: 4) {
                            Image(systemName: "arrow.down.to.line")
                                .font(.system(size: 11, weight: .semibold))
                            Text("已用沉底")
                                .font(DS.fontSub)
                        }
                        .foregroundColor(sinkUsedToday ? DS.brandBlue : .primary)
                        .padding(.horizontal, 10)
                        .padding(.vertical, 5)
                        .background(
                            Capsule()
                                .fill(sinkUsedToday ? DS.brandBlue.opacity(0.10) : DS.cardBg)
                                .overlay(Capsule().stroke(sinkUsedToday ? DS.brandBlue.opacity(0.35) : DS.border, lineWidth: 1))
                        )
                    }
                    .buttonStyle(.plain)
                    .fixedSize(horizontal: true, vertical: false)
                    .help("开启后将今日已用/使用中的账号沉底分区，组内仍按序号排列")

                    Button(action: {
                        groupByFamily.toggle()
                        UserDefaults.standard.set(groupByFamily, forKey: "agy_group_family")
                    }) {
                        HStack(spacing: 4) {
                            Image(systemName: groupByFamily ? "rectangle.3.group.fill" : "square.grid.2x2")
                                .font(.system(size: 11))
                            Text(groupByFamily ? "按家庭组" : "平铺")
                                .font(.system(size: 11.5, weight: .semibold))
                        }
                        .foregroundColor(groupByFamily ? DS.brandBlue : .primary)
                        .padding(.horizontal, 10)
                        .padding(.vertical, 5)
                        .background(
                            Capsule()
                                .fill(groupByFamily ? DS.brandBlue.opacity(0.12) : DS.cardBg)
                                .overlay(Capsule().stroke(groupByFamily ? DS.brandBlue.opacity(0.35) : DS.border, lineWidth: 1))
                        )
                    }
                    .buttonStyle(.plain)
                    .fixedSize(horizontal: true, vertical: false)

                    Picker("", selection: $layoutMode) {
                        Image(systemName: "square.grid.2x2").tag("grid")
                        Image(systemName: "square.grid.3x3").tag("compact")
                        Image(systemName: "list.bullet").tag("list")
                    }
                    .pickerStyle(.segmented)
                    .frame(width: 96)
                    .fixedSize(horizontal: true, vertical: false)
                    .onChange(of: layoutMode) { _, newVal in
                        UserDefaults.standard.set(newVal, forKey: "agy_layout")
                    }
                }

                ViewThatFits(in: .horizontal) {
                    HStack(spacing: 10) {
                        statusPicker
                        g4ToggleBtn
                        Spacer(minLength: 8)
                        rightControls
                    }
                    VStack(alignment: .leading, spacing: 8) {
                        HStack(spacing: 10) {
                            statusPicker
                            Spacer(minLength: 4)
                        }
                        HStack(spacing: 8) {
                            g4ToggleBtn
                            Spacer(minLength: 6)
                            rightControls
                        }
                    }
                }
            }
            .padding(.horizontal, DS.pagePadding)
            .padding(.top, 14)

            ScrollView {
                if groupByFamily && sections.contains(where: { $0.key != "未分组" }) {
                    VStack(alignment: .leading, spacing: 18) {
                        ForEach(sections, id: \.key) { sec in
                            let loggedCount = sec.items.filter { $0.logged_in }.count
                            let isCurrentGroup = sec.key != "未分组" && sec.key == activeGroupKey
                            let isCollapsed = collapsedGroups.contains(sec.key)
                            let subtitle = sec.isSoloSection
                                ? "独享 AI Pro · 跨组切号首选"
                                : (isCurrentGroup ? "当前运行所在组 · 切号建议避开" : "已登录 \(loggedCount)/\(sec.items.count)")

                            VStack(alignment: .leading, spacing: 10) {
                                Button(action: {
                                    if isCollapsed { collapsedGroups.remove(sec.key) } else { collapsedGroups.insert(sec.key) }
                                }) {
                                    HStack(spacing: 8) {
                                        Image(systemName: isCollapsed ? "chevron.right" : "chevron.down")
                                            .font(.system(size: 10, weight: .bold))
                                            .foregroundColor(.secondary)
                                            .frame(width: 12)
                                        RoundedRectangle(cornerRadius: 2.5)
                                            .fill(sec.tint)
                                            .frame(width: 4, height: 15)
                                        Text(sec.key)
                                            .font(.system(size: 13.5, weight: .bold))
                                            .foregroundColor(.primary)
                                        Text("\(sec.items.count) 个账号")
                                            .font(.system(size: 11, weight: .medium))
                                            .foregroundColor(.secondary)
                                            .padding(.horizontal, 7)
                                            .padding(.vertical, 2)
                                            .background(Capsule().fill(Color.primary.opacity(0.05)))
                                        Text(subtitle)
                                            .font(.system(size: 11, weight: (isCurrentGroup || sec.isSoloSection) ? .semibold : .regular))
                                            .foregroundColor(sec.isSoloSection ? DS.brandGreen : (isCurrentGroup ? DS.brandOrange : .secondary))
                                        Spacer()
                                    }
                                    .padding(.horizontal, 2)
                                    .contentShape(Rectangle())
                                }
                                .buttonStyle(.plain)

                                if !isCollapsed {
                                    renderPartitionedAccounts(sec.items, activeGroupKey: activeGroupKey, topRecId: topRecId)
                                }
                            }
                        }
                    }
                    .padding(.horizontal, 20)
                    .padding(.bottom, 24)
                } else {
                    renderPartitionedAccounts(filtered, activeGroupKey: activeGroupKey, topRecId: topRecId)
                        .padding(.horizontal, 20)
                        .padding(.bottom, 24)
                }
            }
        }
        .background(DS.canvasBg)
        .sheet(isPresented: $showAddSheet) {
            VStack(alignment: .leading, spacing: 14) {
                Text("添加新的隔离账号").font(.title3.bold())
                Text("自动创建独立 HOME 目录、软链全部共享 Skills 与桌面 .app 启动器，创建后走官方 Google 登录一次即可。")
                    .font(.caption).foregroundColor(.secondary)

                TextField("账号标识（如 11-myaccount）", text: $newAccId).textFieldStyle(.roundedBorder)

                VStack(alignment: .leading, spacing: 6) {
                    Text("所属 Google 家庭组（可选）").font(.caption).foregroundColor(.secondary)
                    Picker("", selection: $newAccGroup) {
                        Text("未分组").tag("")
                        ForEach(["A", "B", "C", "D", "E", "F"], id: \.self) { g in
                            Text("\(g) 组").tag(g)
                        }
                    }
                    .pickerStyle(.segmented)
                }

                if !newAccGroup.isEmpty {
                    Picker("组内角色", selection: $newAccIsManager) {
                        Text("★ 主账号 (管理员)").tag(true)
                        Text("成员 (子账号)").tag(false)
                    }
                    .pickerStyle(.segmented)
                }

                TextField("补充说明（可选，如 绑定邮箱 / 独享）", text: $newAccNote).textFieldStyle(.roundedBorder)
                Toggle("创建后立即切换到此号并打开登录", isOn: $launchAfterAdd).font(.callout)

                HStack {
                    Spacer()
                    Button("取消") { showAddSheet = false }
                    Button("确认创建") {
                        let idClean = newAccId.trimmingCharacters(in: .whitespaces)
                        if !idClean.isEmpty {
                            let composed = FamilyVisual.composeNote(
                                group: newAccGroup,
                                isManager: newAccIsManager,
                                isSolo: false,
                                isFlagged: false,
                                note: newAccNote
                            )
                            store.addAccount(id: idClean, note: composed, launchNow: launchAfterAdd)
                            showAddSheet = false
                        }
                    }
                    .buttonStyle(PrimaryPillButtonStyle(compact: true))
                    .disabled(newAccId.trimmingCharacters(in: .whitespaces).isEmpty)
                }
            }
            .padding(20)
            .frame(width: 440)
        }
        .sheet(item: $editingNoteAcc) { acc in
            NoteEditorSheet(
                title: "设置家庭组与备注：\(acc.label)",
                acc: acc,
                onCancel: { editingNoteAcc = nil },
                onSave: { newNote in
                    store.updateNote(acc.id, note: newNote)
                    editingNoteAcc = nil
                }
            )
        }
        .alert("确认删除账号？", isPresented: $showDeleteConfirm, presenting: deletingAcc) { target in
            Button("取消", role: .cancel) { deletingAcc = nil }
            Button("移入废纸篓", role: .destructive) {
                store.deleteAccount(target.id)
                deletingAcc = nil
            }
        } message: { target in
            Text("将把 \(target.label) 的隔离目录和桌面启动器安全移入废纸篓，随时可恢复。")
        }
    }
}

// MARK: - 3. 交接中心页
struct HandoffView: View {
    @ObservedObject var store: SwitchStore
    @State private var selectedPath: String = ""
    @State private var extraNote: String = ""

    var body: some View {
        let sessions = store.status?.sessions ?? []

        VStack(alignment: .leading, spacing: 14) {
            VStack(alignment: .leading, spacing: 10) {
                HStack {
                    Text("跨账号交接单 (HANDOFF_AUTO.md)")
                        .font(.headline)
                    Spacer()
                    Button("复制接力提示词") {
                        let prompt = store.status?.relay_prompt ?? "请先阅读 HANDOFF_AUTO.md，接力继续刚才未完成的工作。"
                        NSPasteboard.general.clearContents()
                        NSPasteboard.general.setString(prompt, forType: .string)
                        store.showToast("接力提示词已复制到剪贴板")
                    }
                    .buttonStyle(SubtlePillButtonStyle())
                }

                HStack {
                    Picker("来源会话", selection: $selectedPath) {
                        Text("自动选择最近活跃会话").tag("")
                        ForEach(sessions) { s in
                            Text("\(s.account_label) · \(s.time)").tag(s.path)
                        }
                    }
                    .frame(maxWidth: 380)
                    Spacer()
                    Button("生成交接单并复制接力词") {
                        store.saveHandoff(transcript: selectedPath, note: extraNote)
                    }
                    .buttonStyle(PrimaryPillButtonStyle(compact: true))
                    .disabled(store.isBusy)
                }
                TextField("可选：给下一个号的特别交代（例如：先完成 test_server.py 单测，不要改数据库）", text: $extraNote)
                    .textFieldStyle(.roundedBorder)

                if let gitRepos = store.status?.workspace_git?.repos, !gitRepos.isEmpty {
                    ScrollView(.horizontal, showsIndicators: false) {
                        HStack(spacing: 8) {
                            Image(systemName: "arrow.triangle.branch")
                                .font(.system(size: 10.5, weight: .bold))
                                .foregroundColor(DS.brandPurple)
                            ForEach(gitRepos) { r in
                                HStack(spacing: 4) {
                                    Text(r.name).font(.system(size: 10.5, weight: .semibold))
                                    Text(r.branch)
                                        .font(.system(size: 10, design: .monospaced))
                                        .foregroundColor(DS.brandBlue)
                                    if r.dirty > 0 {
                                        Text("*\(r.dirty)")
                                            .font(.system(size: 9.5, weight: .bold, design: .monospaced))
                                            .foregroundColor(DS.brandOrange)
                                    }
                                    if r.worktrees > 1 {
                                        Text("wt:\(r.worktrees)")
                                            .font(.system(size: 9.5, design: .monospaced))
                                            .foregroundColor(.secondary)
                                    }
                                }
                                .padding(.horizontal, 7)
                                .padding(.vertical, 3)
                                .background(Capsule().fill(Color.primary.opacity(0.055)))
                            }
                        }
                    }
                }
            }
            .padding(16)
            .background(RoundedRectangle(cornerRadius: 13).fill(DS.cardBg).shadow(color: .black.opacity(0.04), radius: 6, y: 2))
            .overlay(RoundedRectangle(cornerRadius: 13).stroke(DS.border, lineWidth: 1))

            HStack(spacing: 14) {
                VStack(alignment: .leading, spacing: 8) {
                    HStack {
                        Text("当前交接单预览").font(.subheadline.bold())
                        Spacer()
                        if let upd = store.status?.handoff_updated, !upd.isEmpty {
                            Text("更新于 \(upd)").font(.caption).foregroundColor(.secondary)
                        }
                    }
                    ScrollView {
                        if let preview = store.status?.handoff_preview, !preview.isEmpty {
                            MarkdownPreviewView(markdown: preview)
                        } else {
                            Text("尚未生成 HANDOFF_AUTO.md，点击上方按钮即可生成。")
                                .font(.system(size: 12))
                                .foregroundColor(.secondary)
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .padding(14)
                        }
                    }
                    .background(RoundedRectangle(cornerRadius: 12).fill(DS.cardBg))
                    .overlay(RoundedRectangle(cornerRadius: 12).stroke(DS.border, lineWidth: 1))
                }
                .frame(maxWidth: .infinity)

                VStack(alignment: .leading, spacing: 8) {
                    HStack {
                        Text("历史归档").font(.subheadline.bold())
                        Spacer()
                        Text("最近 10 份").font(.caption).foregroundColor(.secondary)
                    }
                    ScrollView {
                        LazyVStack(spacing: 8) {
                            let hist = store.status?.handoff_history ?? []
                            if hist.isEmpty {
                                Text("暂无历史归档\n每次更新交接单时自动备份")
                                    .font(.caption)
                                    .foregroundColor(.secondary)
                                    .multilineTextAlignment(.center)
                                    .padding(.top, 28)
                            } else {
                                ForEach(hist) { item in
                                    HStack {
                                        VStack(alignment: .leading, spacing: 2) {
                                            Text(item.name)
                                                .font(.system(size: 11, weight: .semibold, design: .monospaced))
                                                .lineLimit(1)
                                            Text("\(item.time) · \(String(format: "%.1f", item.kb)) KB")
                                                .font(.system(size: 10))
                                                .foregroundColor(.secondary)
                                        }
                                        Spacer()
                                        Button("恢复") { store.restoreHandoff(item.name) }
                                            .controlSize(.small)
                                    }
                                    .padding(9)
                                    .background(RoundedRectangle(cornerRadius: 8).fill(DS.insetBg))
                                }
                            }
                        }
                        .padding(10)
                    }
                    .background(RoundedRectangle(cornerRadius: 12).fill(DS.cardBg))
                    .overlay(RoundedRectangle(cornerRadius: 12).stroke(DS.border, lineWidth: 1))
                }
                .frame(width: 275)
            }
        }
        .padding(20)
        .background(DS.canvasBg)
    }
}

// MARK: - 4. 运行体检页（7 项巡检）
struct DoctorView: View {
    @ObservedObject var store: SwitchStore

    var body: some View {
        let checks = store.doctor?.checks ?? []
        let okCount = checks.filter { $0.status == "ok" }.count

        VStack(alignment: .leading, spacing: 14) {
            HStack {
                VStack(alignment: .leading, spacing: 3) {
                    HStack(spacing: 8) {
                        Text("本地运行环境体检").font(.title3.bold())
                        if !checks.isEmpty {
                            Text("通过 \(okCount)/\(checks.count)")
                                .font(.caption.bold())
                                .foregroundColor(okCount == checks.count ? DS.brandGreen : DS.brandOrange)
                                .padding(.horizontal, 8).padding(.vertical, 2)
                                .background(Capsule().fill((okCount == checks.count ? DS.brandGreen : DS.brandOrange).opacity(0.12)))
                        }
                    }
                    Text(store.doctor != nil ? "最近检查：\(store.doctor!.checked_at)" : "点击右侧开始检查")
                        .font(.caption).foregroundColor(.secondary)
                }
                Spacer()
                Button(action: { store.syncSharedAssets() }) {
                    Label("一键对齐 Skills 与插件", systemImage: "square.stack.3d.up.fill")
                }
                .buttonStyle(SubtlePillButtonStyle())
                .disabled(store.isBusy)
                .help("将主号与全部隔离号的 Skills、官方插件与 Rules 合流到单一主目录并全池软链共享")

                Button(action: { store.archiveOldSessions(days: 30) }) {
                    Label("归档 30 天旧会话到 3TB", systemImage: "archivebox")
                }
                .buttonStyle(SubtlePillButtonStyle())
                .disabled(store.isBusy)

                Button(action: { store.checkUpstreamReleases() }) {
                    Label(store.isCheckingUpstream ? "探测中..." : "查上游新版", systemImage: "antenna.radiowaves.left.and.right")
                }
                .buttonStyle(SubtlePillButtonStyle())
                .disabled(store.isCheckingUpstream)

                Button(action: { store.auditCache() }) {
                    Label(store.isAuditingCache ? "扫描中..." : "扫描缓存", systemImage: "internaldrive")
                }
                .buttonStyle(SubtlePillButtonStyle())
                .disabled(store.isAuditingCache)

                Button("重新体检") { store.runDoctor() }
                    .buttonStyle(PrimaryPillButtonStyle(compact: true))
            }

            ScrollView {
                LazyVStack(spacing: 10) {
                    if !store.upstreamRepos.isEmpty {
                        VStack(alignment: .leading, spacing: 8) {
                            Text("反重力生态上游版本雷达（点击打开 Release 页）")
                                .font(.system(size: 11.5, weight: .semibold))
                                .foregroundColor(.secondary)
                            LazyVGrid(columns: [GridItem(.adaptive(minimum: 185), spacing: 8)], spacing: 8) {
                                ForEach(store.upstreamRepos) { r in
                                    Button {
                                        if let u = URL(string: r.url) { NSWorkspace.shared.open(u) }
                                    } label: {
                                        HStack {
                                            Text(r.name)
                                                .font(.system(size: 11.5, weight: .semibold))
                                                .foregroundColor(.primary)
                                            Spacer()
                                            Text(r.latest_tag)
                                                .font(.system(size: 10.5, weight: .bold, design: .monospaced))
                                                .foregroundColor(DS.brandBlue)
                                        }
                                        .padding(.horizontal, 10)
                                        .padding(.vertical, 7)
                                        .background(RoundedRectangle(cornerRadius: 8).fill(DS.insetBg))
                                    }
                                    .buttonStyle(.plain)
                                }
                            }
                        }
                        .padding(12)
                        .background(RoundedRectangle(cornerRadius: 12).fill(DS.cardBg))
                        .overlay(RoundedRectangle(cornerRadius: 12).stroke(DS.border, lineWidth: 1))
                    }

                    if let ca = store.cacheAudit {
                        VStack(alignment: .leading, spacing: 10) {
                            HStack {
                                Text("全池缓存体积雷达（\(ca.scanned_at) · 总计 \(String(format: "%.1f", ca.total_mb)) MB）")
                                    .font(.system(size: 11.5, weight: .semibold))
                                    .foregroundColor(.secondary)
                                Spacer()
                                Text("Brain \(String(format: "%.1f", ca.brain_mb))M · 浏览器 \(String(format: "%.1f", ca.browser_mb))M · 可清理 \(String(format: "%.1f", ca.cleanable_mb))M")
                                    .font(.system(size: 10.5, design: .monospaced))
                                    .foregroundColor(.secondary)
                                Button("一键安全清理") { store.cleanSafeCaches() }
                                    .buttonStyle(SubtlePillButtonStyle())
                                    .disabled(ca.cleanable_mb < 0.1 || store.isBusy)
                            }
                            ForEach(ca.top_items.prefix(6)) { item in
                                HStack(spacing: 8) {
                                    Text(item.account_id)
                                        .font(.system(size: 10.5, weight: .bold, design: .monospaced))
                                        .foregroundColor(DS.brandBlue)
                                        .frame(width: 96, alignment: .leading)
                                    Text(item.name)
                                        .font(.system(size: 11))
                                        .lineLimit(1)
                                    Spacer()
                                    if item.cleanable {
                                        Text("可清理")
                                            .font(.system(size: 9.5, weight: .semibold))
                                            .foregroundColor(DS.brandGreen)
                                            .padding(.horizontal, 6).padding(.vertical, 2)
                                            .background(Capsule().fill(DS.brandGreen.opacity(0.12)))
                                    }
                                    Text("\(String(format: "%.1f", item.mb)) MB")
                                        .font(.system(size: 11, weight: .semibold, design: .monospaced))
                                }
                                .padding(.horizontal, 8).padding(.vertical, 4)
                                .background(RoundedRectangle(cornerRadius: 6).fill(DS.insetBg))
                            }
                        }
                        .padding(12)
                        .background(RoundedRectangle(cornerRadius: 12).fill(DS.cardBg))
                        .overlay(RoundedRectangle(cornerRadius: 12).stroke(DS.border, lineWidth: 1))
                    }

                    ForEach(checks) { item in
                        let icon = item.status == "ok" ? "checkmark.circle.fill" : (item.status == "warn" ? "exclamationmark.triangle.fill" : "xmark.octagon.fill")
                        let color: Color = item.status == "ok" ? DS.brandGreen : (item.status == "warn" ? DS.brandOrange : DS.brandRed)
                        HStack(alignment: .top, spacing: 12) {
                            Image(systemName: icon).foregroundColor(color).font(.title3)
                            VStack(alignment: .leading, spacing: 3) {
                                Text(item.name).font(.system(size: 13.5, weight: .semibold))
                                Text(item.detail).font(.caption).foregroundColor(.secondary)
                            }
                            Spacer()
                        }
                        .padding(14)
                        .background(RoundedRectangle(cornerRadius: 12).fill(DS.cardBg).shadow(color: .black.opacity(0.03), radius: 4, y: 1))
                        .overlay(RoundedRectangle(cornerRadius: 12).stroke(color.opacity(0.25), lineWidth: 1))
                    }
                }
            }
        }
        .padding(20)
        .background(DS.canvasBg)
        .onAppear { store.runDoctor() }
    }
}

// MARK: - 5. 通用设置页（零废弃 API 警告 + 自定义低余量预警阈值）
struct SettingsView: View {
    @ObservedObject var store: SwitchStore
    @State private var workspace: String = ""
    @State private var limit5h: Int = 200
    @State private var limit7d: Int = 1000
    @State private var themeMode: String = ThemeManager.currentMode

    var body: some View {
        Form {
            Section("外观与提醒") {
                Picker("明暗主题", selection: $themeMode) {
                    Text("跟随系统").tag("system")
                    Text("浅色").tag("light")
                    Text("深色").tag("dark")
                }
                .pickerStyle(.segmented)
                .onChange(of: themeMode) { _, newVal in
                    ThemeManager.apply(newVal)
                }

                Stepper(
                    "校准余量低于 \(store.lowQuotaThreshold)% 时通知提醒",
                    value: Binding(
                        get: { store.lowQuotaThreshold },
                        set: { store.setLowQuotaThreshold($0) }
                    ),
                    in: 5...50,
                    step: 5
                )
            }

            Section("常用接力工作区（多项目一键切换）") {
                ForEach(store.status?.workspaces ?? [workspace], id: \.self) { wsPath in
                    HStack {
                        Text(wsPath)
                            .font(.system(size: 12, design: .monospaced))
                            .lineLimit(1)
                        if wsPath == store.status?.workspace {
                            Text("当前")
                                .font(.caption2.bold())
                                .foregroundColor(DS.brandBlue)
                                .padding(.horizontal, 6).padding(.vertical, 2)
                                .background(Capsule().fill(DS.brandBlue.opacity(0.12)))
                        }
                        Spacer()
                        if wsPath != store.status?.workspace {
                            Button("设为当前") {
                                workspace = wsPath
                                store.manageWorkspace("use", path: wsPath)
                            }
                            .controlSize(.small)
                        }
                        Button(action: { NSWorkspace.shared.open(URL(fileURLWithPath: wsPath)) }) {
                            Image(systemName: "folder")
                        }
                        .buttonStyle(.plain)
                        if (store.status?.workspaces?.count ?? 1) > 1 {
                            Button(action: { store.manageWorkspace("remove", path: wsPath) }) {
                                Image(systemName: "trash").foregroundColor(.secondary)
                            }
                            .buttonStyle(.plain)
                        }
                    }
                }
                Button("+ 添加常用工作区目录...") {
                    let panel = NSOpenPanel()
                    panel.canChooseFiles = false
                    panel.canChooseDirectories = true
                    panel.allowsMultipleSelection = false
                    if panel.runModal() == .OK, let url = panel.url {
                        workspace = url.path
                        store.manageWorkspace("add", path: url.path)
                    }
                }
            }

            Section("本地轮数参考线") {
                Stepper("5 小时窗口参考：\(limit5h) 轮", value: $limit5h, in: 20...500, step: 10)
                Stepper("7 天周参考：\(limit7d) 轮", value: $limit7d, in: 100...3000, step: 50)
            }

            Section("系统集成与自动化") {
                Toggle("登录 macOS 时自动启动 AGY Switch", isOn: Binding(
                    get: { store.autoStartEnabled },
                    set: { store.setAutoStart($0) }
                ))
                Toggle("切号后自动粘贴接力词（仅焦点确为 Antigravity 时触发）", isOn: Binding(
                    get: { store.autoPasteEnabled },
                    set: { store.setAutoPaste($0) }
                ))
                HStack {
                    Toggle("Antigravity 免改包简体中文（不破坏官方自动更新）", isOn: Binding(
                        get: { store.zhUIEnabled },
                        set: { store.setZhUI($0) }
                    ))
                    Spacer()
                    Button("立即生效") { store.applyZhUINow() }
                        .buttonStyle(SubtlePillButtonStyle())
                }
            }

            Section("家庭组专属 Clash 代理节点（切号自动切换防关联）") {
                let nodes = store.clashStatus?.candidates.map(\.name) ?? []
                let groupNodes = store.status?.group_nodes ?? [:]
                ForEach(["A", "B", "C", "D", "E", "F"], id: \.self) { grp in
                    Picker("家庭组 \(grp)", selection: Binding(
                        get: { groupNodes[grp] ?? "" },
                        set: { store.setGroupNode(grp, node: $0) }
                    )) {
                        Text("不绑定（保持当前节点）").tag("")
                        ForEach(nodes, id: \.self) { n in
                            Text(n).tag(n)
                        }
                    }
                }
            }

            Section("终端 agy CLI 与项目首选家庭组") {
                Toggle("切号时自动同步终端 agy CLI 凭证作用域", isOn: Binding(
                    get: { store.syncAgyCliEnabled },
                    set: { store.setSyncAgyCli($0) }
                ))
                let wsList = store.status?.workspaces ?? [workspace]
                let wsGroups = store.status?.workspace_groups ?? [:]
                ForEach(wsList, id: \.self) { wsPath in
                    let shortName = (wsPath as NSString).lastPathComponent
                    Picker("项目 \(shortName)", selection: Binding(
                        get: { wsGroups[wsPath] ?? "" },
                        set: { store.setWorkspaceGroup(wsPath, group: $0) }
                    )) {
                        Text("不限（自动跨组）").tag("")
                        ForEach(["A", "B", "C", "D", "E", "F"], id: \.self) { g in
                            Text("优先 \(g) 组").tag(g)
                        }
                    }
                }
            }

            HStack {
                Spacer()
                Button("保存设置") {
                    store.saveConfig(workspace: workspace, limit5h: limit5h, limit7d: limit7d)
                }
                .buttonStyle(PrimaryPillButtonStyle(compact: true))
            }
        }
        .formStyle(.grouped)
        .padding(12)
        .background(DS.canvasBg)
        .onAppear {
            store.fetchAutoStart()
            if let s = store.status {
                workspace = s.workspace
                limit5h = s.warn_5h_limit
                limit7d = s.warn_7d_limit
            }
        }
    }
}

// MARK: - 6. 关于页（统一引用单一真相版本号 APP_VERSION）
struct AboutView: View {
    var body: some View {
        ScrollView {
            VStack(spacing: 16) {
                VStack(spacing: 0) {
                    HStack(spacing: 14) {
                        ZStack {
                            RoundedRectangle(cornerRadius: 12)
                                .fill(LinearGradient(colors: [DS.brandBlue, Color.cyan], startPoint: .topLeading, endPoint: .bottomTrailing))
                                .frame(width: 48, height: 48)
                            Image(systemName: "bolt.fill")
                                .font(.title2)
                                .foregroundColor(.white)
                        }
                        VStack(alignment: .leading, spacing: 3) {
                            Text("AGY Switch").font(.title3.bold())
                            Text("版本 v\(APP_VERSION) · macOS 原生多账号池与跨家庭组智能接力工具")
                                .font(.caption).foregroundColor(.secondary)
                        }
                        Spacer()
                        Button("检查更新") {
                            if let url = URL(string: "https://github.com/tomyiyi/agy-switch/releases") {
                                NSWorkspace.shared.open(url)
                            }
                        }
                        .buttonStyle(PrimaryPillButtonStyle(compact: true))
                    }
                    .padding(18)

                    Divider()

                    HStack(spacing: 10) {
                        Button("GitHub 仓库") {
                            if let url = URL(string: "https://github.com/tomyiyi/agy-switch") {
                                NSWorkspace.shared.open(url)
                            }
                        }
                        .buttonStyle(SubtlePillButtonStyle())

                        Button("更新日志 (CHANGELOG)") {
                            if let url = URL(string: "https://github.com/tomyiyi/agy-switch/blob/main/CHANGELOG.md") {
                                NSWorkspace.shared.open(url)
                            }
                        }
                        .buttonStyle(SubtlePillButtonStyle())

                        Spacer()
                    }
                    .padding(14)

                    Divider()

                    HStack {
                        Label("零第三方依赖 · 仅读本地文件与进程 · 严守 OAuth 安全边界", systemImage: "lock.shield.fill")
                            .font(.caption)
                            .foregroundColor(DS.brandGreen)
                        Spacer()
                        Button("去 GitHub 点 Star ⭐") {
                            if let url = URL(string: "https://github.com/tomyiyi/agy-switch") {
                                NSWorkspace.shared.open(url)
                            }
                        }
                        .buttonStyle(SubtlePillButtonStyle())
                    }
                    .padding(14)
                    .background(DS.brandGreen.opacity(0.07))
                }
                .background(RoundedRectangle(cornerRadius: 14).fill(DS.cardBg).shadow(color: .black.opacity(0.04), radius: 8, y: 2))
                .overlay(RoundedRectangle(cornerRadius: 14).stroke(DS.border, lineWidth: 1))
                .frame(maxWidth: 640)
            }
            .frame(maxWidth: .infinity)
            .padding(28)
        }
        .background(DS.canvasBg)
    }
}
