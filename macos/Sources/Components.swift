import Cocoa
import SwiftUI

// MARK: - 真实本地用量指标微块（零假云端百分比）
struct RealUsageMetric: View {
    let title: String
    let valueText: String
    let subtext: String
    let accent: Color

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(title)
                .font(.system(size: 10, weight: .medium))
                .foregroundColor(.secondary)
                .lineLimit(1)
            Text(valueText)
                .font(.system(size: 14, weight: .bold).monospacedDigit())
                .foregroundColor(accent)
                .lineLimit(1)
            Text(subtext)
                .font(.system(size: 10).monospacedDigit())
                .foregroundColor(.secondary.opacity(0.85))
                .lineLimit(1)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(8)
        .background(RoundedRectangle(cornerRadius: 8).fill(DS.insetBg))
    }
}

// MARK: - 结构化家庭组与角色编辑弹窗（免手敲方括号语法）
struct NoteEditorSheet: View {
    let title: String
    let onCancel: () -> Void
    let onSave: (String) -> Void

    @State private var selectedGroup: String
    @State private var isManager: Bool
    @State private var isSolo: Bool
    @State private var isFlagged: Bool
    @State private var customNote: String

    init(
        title: String,
        acc: AccountInfo,
        onCancel: @escaping () -> Void,
        onSave: @escaping (String) -> Void
    ) {
        self.title = title
        self.onCancel = onCancel
        self.onSave = onSave

        let clean = acc.displayCleanNote
            .replacingOccurrences(of: "⚠️待二次验证", with: "")
            .replacingOccurrences(of: "⚠️", with: "")
            .replacingOccurrences(of: "独享 · ", with: "")
            .replacingOccurrences(of: "独享 AI Pro", with: "")
            .replacingOccurrences(of: "独享AI Pro", with: "")
            .replacingOccurrences(of: "独享", with: "")
            .trimmingCharacters(in: .whitespaces)
        _selectedGroup = State(initialValue: acc.groupLetter)
        _isManager = State(initialValue: acc.isGroupManager)
        _isSolo = State(initialValue: acc.isExplicitSolo)
        _isFlagged = State(initialValue: acc.isFlagged)
        _customNote = State(initialValue: clean)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text(title).font(.system(size: 15, weight: .bold))

            VStack(alignment: .leading, spacing: 6) {
                Text("所属 Google 家庭组").font(.caption).foregroundColor(.secondary)
                Picker("", selection: $selectedGroup) {
                    Text("未分组").tag("")
                    ForEach(["A", "B", "C", "D", "E", "F"], id: \.self) { g in
                        Text("\(g) 组").tag(g)
                    }
                }
                .pickerStyle(.segmented)
            }

            if !selectedGroup.isEmpty {
                HStack(spacing: 16) {
                    Picker("组内角色", selection: $isManager) {
                        Text("★ 主账号 (管理员)").tag(true)
                        Text("成员 (子账号)").tag(false)
                    }
                    .pickerStyle(.segmented)
                }

                Toggle("标记为独享组（未与他人共享，切号最高优先级）", isOn: $isSolo)
                    .font(.system(size: 12))
            }

            Toggle("⚠️ 标记异常 / 待二次验证（自动接力时跳过此号）", isOn: $isFlagged)
                .font(.system(size: 12))
                .foregroundColor(isFlagged ? DS.brandOrange : .primary)

            VStack(alignment: .leading, spacing: 6) {
                Text("补充说明（可选，如绑定邮箱、剩余邀请名额）").font(.caption).foregroundColor(.secondary)
                TextField("例如：AI Pro 5TB · 余 3 名额", text: $customNote)
                    .textFieldStyle(.roundedBorder)
            }

            HStack {
                Button("清空全部标签") {
                    onSave("")
                }
                .font(.caption)
                .foregroundColor(.secondary)
                .buttonStyle(.plain)

                Spacer()
                Button("取消", action: onCancel)
                Button("保存") {
                    let composed = FamilyVisual.composeNote(
                        group: selectedGroup,
                        isManager: isManager,
                        isSolo: isSolo,
                        isFlagged: isFlagged,
                        note: customNote
                    )
                    onSave(composed)
                }
                .buttonStyle(PrimaryPillButtonStyle(compact: true))
            }
        }
        .padding(20)
        .frame(width: 440)
    }
}

// MARK: - 标准网格精致卡片（强区分主账号 vs 子账号 + 跨组推荐徽章 + 右键快捷菜单）
struct CockpitStyleAccountCard: View {
    let acc: AccountInfo
    let isBusy: Bool
    var activeGroupKey: String? = nil
    var isTopRecommended: Bool = false
    var isSelected: Bool = false
    var onSelect: (() -> Void)? = nil
    let onSwitch: () -> Void
    let onToggleCooldown: () -> Void
    var onEditNote: (() -> Void)? = nil
    var onDelete: (() -> Void)? = nil
    var onSetModelTier: ((String) -> Void)? = nil
    var quotaLens: String = "5h"
    var boundNode: String = ""
    var clashCandidates: [String] = []
    var onSetAccountNode: ((String) -> Void)? = nil
    var guardStore: SwitchStore? = nil

    @State private var isHovered: Bool = false

    /// VoiceOver 朗读用的账号摘要（标签 + 家庭组 + 状态 + 余量）
    private var cardA11yLabel: String {
        var parts = [acc.label]
        if let g = acc.family_group, !g.isEmpty { parts.append("\(g) 组") }
        if acc.running { parts.append("使用中") }
        else if acc.isRelayReady { parts.append("可接力") }
        else if acc.health == "cooldown" { parts.append("冷却中") }
        else if !acc.logged_in { parts.append("待登录") }
        if acc.isEmailMismatch { parts.append("需重登") }
        if isTopRecommended { parts.append("首选推荐") }
        return parts.joined(separator: "，")
    }

    private var cardA11yValue: String {
        var parts: [String] = []
        if acc.calibrated {
            parts.append("5 小时窗口余量 \(acc.remain_5h_pct)%，周余量 \(acc.remain_7d_pct)%")
        }
        if let cq = acc.cockpit_quota {
            if let p = cq.g4_neon_pct ?? cq.g4_carbon_pct {
                parts.append("Gemini 已用 \(p)%")
            }
            if let c = cq.claude_pct {
                parts.append("Claude 已用 \(c)%")
            }
        }
        if acc.cooldown_remaining_min > 0 {
            parts.append("冷却还剩 \(acc.cooldown_remaining_min) 分钟")
        }
        if acc.turns_5h > 0 {
            parts.append("近 5 小时已用 \(acc.turns_5h) 轮")
        }
        return parts.isEmpty ? "无余量数据" : parts.joined(separator: "，")
    }

    private func formatDurationShort(_ mins: Int) -> String {
        if mins >= 1440 {
            let d = mins / 1440
            let h = (mins % 1440) / 60
            return h > 0 ? "\(d)天\(h)h" : "\(d)天"
        }
        if mins >= 60 {
            let h = mins / 60
            let m = mins % 60
            return m > 0 ? "\(h)h\(m)m" : "\(h)h"
        }
        return "\(max(1, mins))m"
    }

    @ViewBuilder
    private var sessionSpanBar: some View {
        let sin = acc.displaySwitchIn
        let sout = acc.displaySwitchOut
        let smin = acc.sessionDurationMin
        let idleSuffix: String = {
            guard !acc.running, let h = acc.idle_hours, h > 0 else { return "" }
            return h >= 24 ? " · 已冷 \(String(format: "%.1f", h / 24)) 天" : " · 已冷 \(String(format: "%.1f", h)) 小时"
        }()

        if acc.running && !sin.isEmpty {
            HStack(spacing: 6) {
                Image(systemName: "play.fill")
                    .font(.system(size: 8.5, weight: .bold))
                Text("切入 \(sin) · 已跑 \(formatDurationShort(max(1, smin)))")
                    .font(.system(size: 10, weight: .semibold, design: .monospaced))
                Spacer(minLength: 0)
            }
            .foregroundColor(DS.brandGreen)
            .padding(.horizontal, 8)
            .padding(.vertical, 3.5)
            .background(RoundedRectangle(cornerRadius: 6, style: .continuous).fill(DS.brandGreen.opacity(0.09)))
        } else if !sin.isEmpty && !sout.isEmpty && sout != "进行中" {
            let isUsed = acc.health == "cooldown" || acc.cooldown_remaining_min > 0 || acc.turns_5h > 0
            HStack(spacing: 6) {
                Image(systemName: "clock.badge.checkmark")
                    .font(.system(size: 10, weight: .semibold))
                Text("用过 \(sin) → 退出 \(sout)")
                    .font(.system(size: 10, weight: .semibold, design: .monospaced))
                    .lineLimit(1)
                Spacer(minLength: 4)
                if smin > 0 {
                    Text("用时 \(formatDurationShort(smin))")
                        .font(.system(size: 10, weight: .bold, design: .monospaced))
                }
            }
            .foregroundColor(isUsed ? DS.brandOrange : .primary.opacity(0.78))
            .padding(.horizontal, 8)
            .padding(.vertical, 3.5)
            .background(RoundedRectangle(cornerRadius: 6, style: .continuous).fill(isUsed ? DS.brandOrange.opacity(0.10) : Color.primary.opacity(0.05)))
        } else if !sout.isEmpty && sout != "进行中" {
            HStack(spacing: 6) {
                Image(systemName: "arrow.uturn.left.circle")
                    .font(.system(size: 10, weight: .semibold))
                Text("上次切出 \(sout)\(idleSuffix)")
                    .font(.system(size: 10, weight: .medium, design: .monospaced))
                Spacer(minLength: 0)
            }
            .foregroundColor(.secondary)
            .padding(.horizontal, 8)
            .padding(.vertical, 3.5)
            .background(RoundedRectangle(cornerRadius: 6, style: .continuous).fill(Color.primary.opacity(0.045)))
        } else if acc.turns_7d == 0 && acc.latest_active == "从未" {
            HStack(spacing: 6) {
                Image(systemName: "sparkles")
                    .font(.system(size: 10, weight: .semibold))
                Text("近期未使用 · 全新满血")
                    .font(.system(size: 10, weight: .medium))
                Spacer(minLength: 0)
            }
            .foregroundColor(DS.brandTeal)
            .padding(.horizontal, 8)
            .padding(.vertical, 3.5)
            .background(RoundedRectangle(cornerRadius: 6, style: .continuous).fill(DS.brandTeal.opacity(0.08)))
        } else if acc.logged_in && !acc.latest_active.isEmpty && acc.latest_active != "从未" {
            HStack(spacing: 6) {
                Image(systemName: "clock")
                    .font(.system(size: 10, weight: .medium))
                Text("最近活跃 \(acc.latest_active)")
                    .font(.system(size: 10, weight: .medium, design: .monospaced))
                Spacer(minLength: 0)
            }
            .foregroundColor(.secondary)
            .padding(.horizontal, 8)
            .padding(.vertical, 3.5)
            .background(RoundedRectangle(cornerRadius: 6, style: .continuous).fill(Color.primary.opacity(0.045)))
        }
    }

    @ViewBuilder
    private var resetStatusBar: some View {
        let cq = acc.cockpit_quota
        let resetAt = (cq?.g4_reset_at ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        let inMin = cq?.g4_reset_in_min ?? 0

        if acc.health == "cooldown" && acc.cooldown_remaining_min > 0 {
            HStack(spacing: 6) {
                Image(systemName: "snowflake")
                    .font(.system(size: 10, weight: .semibold))
                Text("冷却解除：约 \(formatDurationShort(acc.cooldown_remaining_min)) 后")
                    .font(.system(size: 10, weight: .semibold, design: .monospaced))
                Spacer(minLength: 4)
                if !resetAt.isEmpty {
                    Text("复位 \(resetAt)")
                        .font(.system(size: 10, weight: .medium, design: .monospaced))
                }
            }
            .foregroundColor(DS.brandOrange)
            .padding(.horizontal, 8)
            .padding(.vertical, 4)
            .background(RoundedRectangle(cornerRadius: 6, style: .continuous).fill(DS.brandOrange.opacity(0.11)))
        } else if !resetAt.isEmpty {
            HStack(spacing: 6) {
                Image(systemName: "clock.arrow.circlepath")
                    .font(.system(size: 10, weight: .semibold))
                Text("额度复位 \(resetAt)\(inMin > 0 ? "（\(formatDurationShort(inMin))后）" : "")")
                    .font(.system(size: 10, weight: .semibold, design: .monospaced))
                    .lineLimit(1)
                Spacer(minLength: 4)
                if acc.reset_5h_min > 0 {
                    Text("5h重置 \(formatDurationShort(acc.reset_5h_min))")
                        .font(.system(size: 10, weight: .medium, design: .monospaced))
                        .foregroundColor(.secondary)
                }
            }
            .foregroundColor(DS.brandPurple)
            .padding(.horizontal, 8)
            .padding(.vertical, 4)
            .background(RoundedRectangle(cornerRadius: 6, style: .continuous).fill(DS.brandPurple.opacity(0.09)))
        } else if acc.reset_5h_min > 0 {
            HStack(spacing: 6) {
                Image(systemName: "clock.fill")
                    .font(.system(size: 10, weight: .semibold))
                Text("5h 窗口重置：\(formatDurationShort(acc.reset_5h_min)) 后")
                    .font(.system(size: 10, weight: .semibold, design: .monospaced))
                Spacer(minLength: 0)
            }
            .foregroundColor(DS.brandBlue)
            .padding(.horizontal, 8)
            .padding(.vertical, 4)
            .background(RoundedRectangle(cornerRadius: 6, style: .continuous).fill(DS.brandBlue.opacity(0.09)))
        } else if acc.logged_in {
            HStack(spacing: 6) {
                Image(systemName: "checkmark.circle.fill")
                    .font(.system(size: 10, weight: .semibold))
                Text("额度就绪 · 空闲随时可切")
                    .font(.system(size: 10, weight: .medium))
                Spacer(minLength: 0)
            }
            .foregroundColor(DS.brandGreen)
            .padding(.horizontal, 8)
            .padding(.vertical, 4)
            .background(RoundedRectangle(cornerRadius: 6, style: .continuous).fill(DS.brandGreen.opacity(0.08)))
        }
    }

    var body: some View {
        let fam = FamilyVisual.from(acc)
        let rec = recencyVisual(for: acc)
        let isSameGroupAsActive = !acc.running && fam.groupKey != "未分组" && fam.groupKey == activeGroupKey
        let isReady = acc.logged_in && acc.health != "cooldown" && !acc.isFlagged && !acc.isEmailMismatch
        let badgeColor: Color = acc.running
            ? DS.brandBlue
            : (!acc.logged_in || acc.isEmailMismatch ? DS.brandOrange : (acc.health == "cooldown" ? DS.brandRed : (fam.isFlagged ? DS.brandOrange : rec.color)))
        let badgeText: String? = acc.running
            ? "当前运行"
            : (!acc.logged_in ? "待登录" : (acc.isEmailMismatch ? "需重登" : (acc.health == "cooldown" ? "冷却 \(acc.cooldown_remaining_min)m" : (fam.isFlagged ? "待验证" : (isSameGroupAsActive ? nil : rec.label)))))
        let sub5h = !acc.logged_in
            ? "需先登录"
            : (acc.reset_5h_min > 0 ? "\(acc.reset_5h_min / 60)h\(acc.reset_5h_min % 60)m 后重置" : "空闲满血")
        let sub7d = !acc.logged_in ? "无本地记录" : "活跃 \(acc.latest_active)"

        VStack(alignment: .leading, spacing: 10) {
            // 顶行：克制状态点 + 账号名 + 唯一焦点徽章
            HStack(alignment: .center, spacing: 7) {
                if fam.isManager {
                    Image(systemName: "crown.fill")
                        .font(.system(size: 10, weight: .semibold))
                        .foregroundColor(acc.running ? DS.brandBlue : .secondary)
                } else {
                    Circle().fill(badgeColor).frame(width: 6.5, height: 6.5)
                }

                Text(acc.label)
                    .font(.system(size: 13, weight: .semibold))
                    .foregroundColor(.primary)
                    .lineLimit(1)
                    .truncationMode(.middle)

                Spacer(minLength: 4)

                if isTopRecommended {
                    Label(activeGroupKey == nil ? "首选接力" : "跨组首选", systemImage: "sparkles")
                        .font(.system(size: 10, weight: .bold))
                        .foregroundColor(DS.brandGreen)
                        .padding(.horizontal, 6.5)
                        .padding(.vertical, 2)
                        .background(Capsule().fill(DS.brandGreen.opacity(0.13)))
                        .fixedSize(horizontal: true, vertical: false)
                } else if let bText = badgeText {
                    Text(bText)
                        .font(.system(size: 10, weight: .semibold))
                        .foregroundColor(badgeColor)
                        .padding(.horizontal, 6.5)
                        .padding(.vertical, 2)
                        .background(Capsule().fill(badgeColor.opacity(0.12)))
                        .fixedSize(horizontal: true, vertical: false)
                } else if isSameGroupAsActive {
                    Text("同组")
                        .font(.system(size: 10, weight: .medium))
                        .foregroundColor(.secondary)
                        .padding(.horizontal, 6)
                        .padding(.vertical, 2)
                        .background(Capsule().fill(Color.primary.opacity(0.05)))
                        .fixedSize(horizontal: true, vertical: false)
                }
            }

            // 次行：等宽邮箱 + Gemini 4 紫点微标（串号时醒目提示）
            HStack(spacing: 6) {
                if acc.isEmailMismatch {
                    Label(acc.displayMismatchHint.isEmpty ? "绑定邮箱错位，需重登" : acc.displayMismatchHint, systemImage: "exclamationmark.triangle.fill")
                        .font(.system(size: 10, weight: .semibold))
                        .foregroundColor(DS.brandOrange)
                        .lineLimit(1)
                        .truncationMode(.tail)
                } else if !acc.duplicateTarget.isEmpty {
                    Label(
                        acc.displayEmail.isEmpty
                            ? "与 \(acc.duplicateTarget) 重复"
                            : "\(acc.displayEmail) · 与 \(acc.duplicateTarget) 重复",
                        systemImage: "exclamationmark.triangle.fill"
                    )
                        .font(.system(size: 10, weight: .medium))
                        .foregroundColor(DS.brandOrange)
                        .lineLimit(1)
                        .truncationMode(.middle)
                } else if !acc.displayEmail.isEmpty {
                    Text(acc.displayEmail)
                        .font(.system(size: 10, design: .monospaced))
                        .foregroundColor(.secondary)
                        .lineLimit(1)
                        .truncationMode(.middle)
                }
                Spacer(minLength: 4)
                if acc.logged_in {
                    // Cockpit 只在其快照新鲜时作为实测来源；一旦过期（本项目常规形态是
                    // Cockpit 常年关闭以防连刷风控）就改用本地 transcript 轮次估算。
                    if let cq = acc.cockpit_quota, !cq.isStale {
                        let g4Pct = cq.g4_neon_pct ?? cq.g4_carbon_pct
                        let g4Color: Color = {
                            guard let p = g4Pct else { return DS.brandOrange }
                            if p <= 15 { return DS.brandRed }
                            if p <= 35 { return DS.brandOrange }
                            return DS.brandPurple
                        }()
                        HStack(spacing: 4) {
                            HStack(spacing: 3.5) {
                                Circle().fill(g4Color).frame(width: 5, height: 5)
                                Text(acc.displayModelBadge)
                                    .font(.system(size: 10, weight: .semibold, design: .monospaced))
                            }
                            .foregroundColor(g4Color)
                            .padding(.horizontal, 6)
                            .padding(.vertical, 1.5)
                            .background(Capsule().fill(g4Color.opacity(0.12)))
                            .fixedSize(horizontal: true, vertical: false)

                            if let cp = cq.claude_pct {
                                HStack(spacing: 3) {
                                    Circle().fill(DS.brandBlue).frame(width: 4.5, height: 4.5)
                                    Text("C \(cp)%")
                                        .font(.system(size: 9, weight: .semibold, design: .monospaced))
                                }
                                .foregroundColor(DS.brandBlue)
                                .padding(.horizontal, 5)
                                .padding(.vertical, 1.5)
                                .background(Capsule().fill(DS.brandBlue.opacity(0.10)))
                                .fixedSize(horizontal: true, vertical: false)
                            }
                        }
                        .help("实测：同步自 Cockpit Tools 本地缓存（更新于 \(cq.updated_at)）")
                    } else if acc.logged_in && (acc.remain_5h_pct > 0 || acc.remain_7d_pct > 0) {
                        // 本地轮次估算：完全不联网，也不碰 Token
                        let localRemain = min(acc.remain_5h_pct, acc.remain_7d_pct)
                        let localColor: Color = localRemain <= 15 ? DS.brandRed : (localRemain <= 35 ? DS.brandOrange : DS.brandGreen)
                        HStack(spacing: 4) {
                            HStack(spacing: 3.5) {
                                Circle().fill(localColor).frame(width: 5, height: 5)
                                Text("G4 估 \(localRemain)%")
                                    .font(.system(size: 10, weight: .semibold, design: .monospaced))
                            }
                            .foregroundColor(localColor)
                            .padding(.horizontal, 6)
                            .padding(.vertical, 1.5)
                            .background(Capsule().fill(localColor.opacity(0.12)))
                            .fixedSize(horizontal: true, vertical: false)

                            HStack(spacing: 3) {
                                Text("5h \(acc.remain_5h_pct)% · 7d \(acc.remain_7d_pct)%")
                                    .font(.system(size: 9, weight: .medium, design: .monospaced))
                            }
                            .foregroundColor(.secondary)
                            .padding(.horizontal, 5)
                            .padding(.vertical, 1.5)
                            .background(Capsule().fill(Color.primary.opacity(0.055)))
                            .fixedSize(horizontal: true, vertical: false)
                        }
                        .help(acc.calibrated
                              ? "本地测算（含手动校准）：5h 窗口剩 \(acc.remain_5h_pct)%，周窗口剩 \(acc.remain_7d_pct)%"
                              : "纯本地轮次估算：(1 - 已用轮数/额度)，不联网、不碰 Token。Cockpit 开启并刷新一次可换成实测值。")
                    } else {
                        let tierColor: Color = acc.hasGemini4 ? DS.brandPurple : (acc.modelTierCode == "g38" ? DS.brandOrange : .secondary)
                        HStack(spacing: 4) {
                            if acc.hasGemini4 {
                                Image(systemName: "sparkles").font(.system(size: 10, weight: .bold))
                            } else {
                                Circle().fill(tierColor).frame(width: 5.5, height: 5.5)
                            }
                            Text(acc.displayModelBadge)
                                .font(.system(size: 11, weight: acc.hasGemini4 ? .bold : .semibold))
                        }
                        .foregroundColor(acc.hasGemini4 ? .white : tierColor)
                        .padding(.horizontal, 8)
                        .padding(.vertical, 2.5)
                        .background(Capsule().fill(acc.hasGemini4 ? DS.brandPurple : tierColor.opacity(0.08)))
                        .fixedSize(horizontal: true, vertical: false)
                    }
                }
            }

            // 降噪元数据行：全中性低饱和，不抢主视觉
            HStack(spacing: 5) {
                if !fam.shortBadge.isEmpty {
                    Text(fam.isManager ? "\(fam.shortBadge)·主" : fam.shortBadge)
                        .font(.system(size: 10, weight: .medium))
                        .foregroundColor(.secondary)
                        .padding(.horizontal, 5.5)
                        .padding(.vertical, 1.5)
                        .background(Capsule().fill(Color.primary.opacity(0.055)))
                        .fixedSize(horizontal: true, vertical: false)
                }
                if fam.isSolo {
                    Text("独享")
                        .font(.system(size: 10, weight: .medium))
                        .foregroundColor(.secondary)
                        .padding(.horizontal, 5)
                        .padding(.vertical, 1.5)
                        .background(Capsule().fill(Color.primary.opacity(0.055)))
                        .fixedSize(horizontal: true, vertical: false)
                }
                if !fam.cleanNote.isEmpty {
                    Text(fam.cleanNote)
                        .font(.system(size: 10))
                        .foregroundColor(fam.isFlagged ? DS.brandOrange : .secondary.opacity(0.85))
                        .lineLimit(1)
                        .truncationMode(.tail)
                }
                Spacer(minLength: 0)
            }

            // 使用时段（切入 -> 结束）与额度复位时间对照
            if !boundNode.isEmpty {
                HStack(spacing: 4) {
                    Image(systemName: "network")
                        .font(.system(size: 9, weight: .semibold))
                    Text("专属节点：\(boundNode)")
                        .font(.system(size: 10, weight: .semibold))
                        .lineLimit(1)
                    Spacer(minLength: 0)
                }
                .foregroundColor(DS.brandBlue)
                .padding(.horizontal, 7)
                .padding(.vertical, 2.5)
                .background(RoundedRectangle(cornerRadius: 6, style: .continuous).fill(DS.brandBlue.opacity(0.09)))
            }
            sessionSpanBar
            resetStatusBar

            Divider().opacity(0.55)

            // 去套娃数据行：锐利等宽数字 + 细竖线分割（省 30% 垂直空间）
            HStack(alignment: .center, spacing: 10) {
                let paceSuffix = (acc.logged_in && (acc.paceCode == "tight" || acc.paceCode == "exhaust")) ? " · \(acc.paceLabel)" : ""
                let accent5h: Color = !acc.logged_in ? .secondary : (acc.paceCode == "exhaust" ? DS.brandRed : (acc.paceCode == "tight" ? DS.brandOrange : .primary))
                VStack(alignment: .leading, spacing: 1.5) {
                    HStack(alignment: .firstTextBaseline, spacing: 4) {
                        let show7d = (quotaLens == "7d")
                        Text(acc.logged_in ? "\(show7d ? acc.turns_7d : acc.turns_5h)" : "—")
                            .font(.system(size: 16, weight: .bold, design: .monospaced))
                            .foregroundColor(accent5h)
                        Text(show7d ? "轮 / 7d (余\(acc.remain_7d_pct)%)" : "轮 / 5h")
                            .font(.system(size: 10))
                            .foregroundColor(.secondary)
                    }
                    Text(sub5h + paceSuffix)
                        .font(.system(size: 10))
                        .foregroundColor(acc.paceCode == "exhaust" ? DS.brandRed : (acc.paceCode == "tight" ? DS.brandOrange : .secondary))
                        .lineLimit(1)
                }
                .frame(maxWidth: .infinity, alignment: .leading)

                Rectangle()
                    .fill(DS.border)
                    .frame(width: 1, height: 24)

                VStack(alignment: .leading, spacing: 1.5) {
                    HStack(alignment: .firstTextBaseline, spacing: 4) {
                        Text(acc.logged_in ? "\(acc.turns_7d)" : "—")
                            .font(.system(size: 16, weight: .bold, design: .monospaced))
                            .foregroundColor(.primary.opacity(0.88))
                        Text("轮 / 7d")
                            .font(.system(size: 10))
                            .foregroundColor(.secondary)
                    }
                    Text(sub7d)
                        .font(.system(size: 10))
                        .foregroundColor(.secondary)
                        .lineLimit(1)
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            }

            if let guardStore = guardStore {
                AccountBrowserGuardStrip(store: guardStore, accId: acc.id)
            }

            // 底行：轻量工具图标 + 单一主操作
            HStack(spacing: 10) {
                if acc.logged_in {
                    Button(action: onToggleCooldown) {
                        Image(systemName: acc.health == "cooldown" ? "bolt.heart" : "snowflake")
                            .font(.system(size: 11))
                            .foregroundColor(acc.health == "cooldown" ? DS.brandGreen : .secondary.opacity(0.75))
                    }
                    .buttonStyle(.plain)
                    .help(acc.health == "cooldown" ? "解除冷却" : "标记冷却 5 小时")
                }

                if let edit = onEditNote {
                    Button(action: edit) {
                        Image(systemName: "slider.horizontal.3")
                            .font(.system(size: 11))
                            .foregroundColor(.secondary.opacity(0.75))
                    }
                    .buttonStyle(.plain)
                    .help("编辑分组、备注或模型")
                }

                Spacer()

                Button(acc.isAssignedExternal ? "已禁用" : (acc.running ? "↻ 重启" : (!acc.logged_in ? "去登录" : (acc.isEmailMismatch ? "去重登" : (acc.health == "cooldown" ? "冷却中" : "切换"))))) {
                    onSwitch()
                }
                .buttonStyle(PrimaryPillButtonStyle(compact: true, tint: acc.isAssignedExternal ? .gray : (acc.running ? DS.brandBlue : (acc.isEmailMismatch ? DS.brandOrange : (isTopRecommended ? DS.brandGreen : (isReady ? DS.brandBlue : .gray))))))
                .fixedSize(horizontal: true, vertical: false)
                .disabled(acc.isAssignedExternal || !acc.app_exists || isBusy)
                .help(acc.isAssignedExternal ? "已设为「\(acc.assignedLabel)」，本机仅展示、禁止切换（右键可恢复）" : (acc.running ? "平滑重启当前账号（使新 MCP/配置立即生效，不计入切号频率）" : ""))
            }
        }
        .padding(13)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        .background(
            RoundedRectangle(cornerRadius: 11, style: .continuous)
                .fill(DS.cardBg)
                .shadow(color: Color.black.opacity(isHovered ? 0.06 : 0.025), radius: isHovered ? 8 : 3, y: 1.5)
        )
        .overlay(
            RoundedRectangle(cornerRadius: 11, style: .continuous)
                .stroke(
                    isSelected
                        ? DS.brandBlue
                        : (acc.running
                            ? DS.brandBlue.opacity(0.75)
                            : (acc.isEmailMismatch
                                ? DS.brandOrange.opacity(0.45)
                                : (isTopRecommended
                                    ? DS.brandGreen.opacity(0.60)
                                    : (isReady
                                        ? (isHovered ? DS.brandGreen.opacity(0.55) : DS.brandGreen.opacity(0.22))
                                        : (isHovered ? Color.primary.opacity(0.18) : DS.border))))),
                    lineWidth: (isSelected || acc.running) ? 1.6 : 1
                )
        )
        .opacity((!isReady && !acc.running && !isSelected) ? 0.68 : 1.0)
        .contentShape(RoundedRectangle(cornerRadius: 11, style: .continuous))
        // VoiceOver：整张卡合成一句话朗读，否则一屏会念出十几段碎片
        .agyA11yCombine(
            cardA11yLabel,
            value: cardA11yValue,
            hint: acc.running ? "当前正在使用的账号" : "回车或点按可查看该账号详情"
        )
        .onTapGesture {
            onSelect?()
        }
        .onHover { isHovered = $0 }
        .animation(.easeOut(duration: 0.15), value: isHovered)
        .contextMenu {
            if acc.running && !acc.isAssignedExternal && acc.app_exists {
                Button("平滑重启 \(acc.label)", action: onSwitch)
            } else if !acc.running && !acc.isAssignedExternal && acc.app_exists {
                Button("切换到 \(acc.label)", action: onSwitch)
            }
            if let edit = onEditNote {
                Button("编辑家庭组与备注...", action: edit)
            }
            if acc.logged_in {
                Button(acc.health == "cooldown" ? "放回「待轮换」(解除冷却)" : "移入「已用」(冷却 5h)", action: onToggleCooldown)
                if let onSetAccountNode = onSetAccountNode, !clashCandidates.isEmpty {
                    Menu("🌐 绑定专属 Clash 节点") {
                        ForEach(clashCandidates, id: \.self) { node in
                            Button(boundNode == node ? "✓ \(node)" : node) {
                                onSetAccountNode(node)
                            }
                        }
                        if !boundNode.isEmpty {
                            Divider()
                            Button("解除专属节点绑定") { onSetAccountNode("") }
                        }
                    }
                }
            }
            if let setTier = onSetModelTier {
                Menu("标记模型版本（当前：\(acc.displayModelBadge)）") {
                    Button("自动探测") { setTier("auto") }
                    Divider()
                    Button("Gemini 4 Neon") { setTier("g4_neon") }
                    Button("Gemini 4 Carbon") { setTier("g4_carbon") }
                    Button("Gemini 4") { setTier("g4") }
                    Button("Gemini 3.8（未升级）") { setTier("g38") }
                }
            }
            Button("复制账号名") {
                NSPasteboard.general.clearContents()
                NSPasteboard.general.setString(acc.label, forType: .string)
            }
        }
    }
}

// MARK: - 紧凑小卡片（高密度模式）
func recencyVisual(for acc: AccountInfo) -> (color: Color, label: String, tintBg: Color, border: Color) {
    let lbl = acc.recencyBadgeText
    switch acc.recencyTier {
    case "running":
        return (DS.brandBlue, lbl, DS.cardBg, DS.brandBlue.opacity(0.65))
    case "cooldown":
        return (DS.brandRed, lbl, DS.brandRed.opacity(0.03), DS.brandRed.opacity(0.35))
    case "recent_5h":
        return (DS.brandOrange, lbl, DS.brandOrange.opacity(0.035), DS.brandOrange.opacity(0.48))
    case "today_24h":
        return (DS.brandPurple, lbl, DS.brandPurple.opacity(0.025), DS.brandPurple.opacity(0.35))
    case "unlogged":
        return (.secondary, lbl, DS.cardBg, DS.border)
    default:
        return (DS.brandGreen, lbl, DS.cardBg, DS.border)
    }
}

struct CompactMiniAccountCard: View {
    let acc: AccountInfo
    let isBusy: Bool
    let onSwitch: () -> Void
    var onEditNote: (() -> Void)? = nil
    var onSetModelTier: ((String) -> Void)? = nil

    var body: some View {
        let fam = FamilyVisual.from(acc)
        let rec = recencyVisual(for: acc)
        let dotColor: Color = rec.color

        VStack(alignment: .leading, spacing: 7) {
            HStack(spacing: 5) {
                if fam.isManager {
                    Image(systemName: "crown.fill").font(.system(size: 10)).foregroundColor(fam.tint)
                } else {
                    Circle().fill(dotColor).frame(width: 6.5, height: 6.5)
                }
                Text(acc.label)
                    .font(.system(size: fam.isManager ? 12.5 : 12, weight: fam.isManager ? .bold : .semibold))
                    .lineLimit(1)
                Spacer()
                if acc.logged_in && acc.hasGemini4 {
                    Text(acc.displayModelBadge)
                        .font(.system(size: 10, weight: .bold))
                        .foregroundColor(.purple)
                        .padding(.horizontal, 6.5)
                        .padding(.vertical, 2)
                        .background(Capsule().fill(Color.purple.opacity(0.13)))
                } else if acc.logged_in && acc.modelTierCode == "g38" {
                    Text("G3.8")
                        .font(.system(size: 10, weight: .semibold))
                        .foregroundColor(DS.brandOrange)
                        .padding(.horizontal, 6.5)
                        .padding(.vertical, 2)
                        .background(Capsule().fill(DS.brandOrange.opacity(0.12)))
                }
                if !fam.shortBadge.isEmpty {
                    Text(fam.isManager ? "\(fam.shortBadge)·主" : fam.shortBadge)
                        .font(.system(size: 10, weight: .semibold))
                        .foregroundColor(fam.isManager ? .white : fam.tint)
                        .padding(.horizontal, 5.5)
                        .padding(.vertical, 1.5)
                        .background(Capsule().fill(fam.isManager ? fam.tint : fam.tint.opacity(0.13)))
                }
            }
            HStack(spacing: 6) {
                if acc.isEmailMismatch {
                    Text("需重登")
                        .font(.system(size: 10, weight: .bold))
                        .foregroundColor(DS.brandOrange)
                        .lineLimit(1)
                } else if !acc.duplicateTarget.isEmpty {
                    Text("与 \(acc.duplicateTarget) 撞车")
                        .font(.system(size: 10, weight: .semibold))
                        .foregroundColor(DS.brandOrange)
                        .lineLimit(1)
                } else {
                    Text(acc.logged_in ? "5h \(acc.turns_5h)轮" : "待登录")
                        .font(.system(size: 11, weight: .semibold).monospacedDigit())
                        .foregroundColor(acc.logged_in ? (acc.turns_5h == 0 ? DS.brandGreen : .primary) : DS.brandOrange)
                    if acc.logged_in {
                        Text("·").foregroundColor(.secondary)
                        Text("7d \(acc.turns_7d)轮")
                            .font(.system(size: 11).monospacedDigit())
                            .foregroundColor(.secondary)
                    }
                }
                Spacer()
                Button(acc.isAssignedExternal ? "已禁用" : (acc.running ? "↻ 重启" : (!acc.logged_in ? "去登录" : (acc.isEmailMismatch ? "去重登" : "切换")))) { onSwitch() }
                    .buttonStyle(PrimaryPillButtonStyle(compact: true, tint: acc.isAssignedExternal ? .gray : DS.brandBlue))
                    .disabled(acc.isAssignedExternal || !acc.app_exists || isBusy)
                    .help(acc.isAssignedExternal ? "已设为「\(acc.assignedLabel)」，本机仅展示、禁止切换" : (acc.running ? "平滑重启当前账号（使新 MCP/配置立即生效）" : ""))
            }
        }
        .padding(10)
        .background(RoundedRectangle(cornerRadius: 10).fill(rec.tintBg).shadow(color: .black.opacity(0.03), radius: 4, y: 1))
        .overlay(
            RoundedRectangle(cornerRadius: 10)
                .stroke(acc.running ? DS.brandBlue.opacity(0.65) : (acc.recencyTier == "recent_5h" || acc.recencyTier == "today_24h" ? rec.border : (fam.isManager ? fam.tint.opacity(0.4) : DS.border)), lineWidth: (acc.running || acc.recencyTier == "recent_5h" || fam.isManager) ? 1.4 : 1)
        )
        .contextMenu {
            if let edit = onEditNote { Button("编辑家庭组与备注...", action: edit) }
            if let setTier = onSetModelTier {
                Menu("标记模型版本（\(acc.displayModelBadge)）") {
                    Button("自动探测") { setTier("auto") }
                    Divider()
                    Button("Gemini 4 Neon") { setTier("g4_neon") }
                    Button("Gemini 4 Carbon") { setTier("g4_carbon") }
                    Button("Gemini 4") { setTier("g4") }
                    Button("Gemini 3.8（未升级）") { setTier("g38") }
                }
            }
        }
    }
}

// MARK: - 横向列表行（表格模式）
struct AccountListRow: View {
    let acc: AccountInfo
    let isBusy: Bool
    let onSwitch: () -> Void
    let onToggleCooldown: () -> Void
    let onEditNote: () -> Void
    let onDelete: () -> Void
    var isTopRecommended: Bool = false
    var onExhaustAndSwitchNext: (() -> Void)? = nil
    var guardStore: SwitchStore? = nil

    var body: some View {
        let fam = FamilyVisual.from(acc)
        let isCoolingOrRecent = acc.health == "cooldown" || acc.cooldown_remaining_min > 0 || acc.turns_5h > 0 || acc.recencyTier == "recent_5h"
        let activeLock = guardStore?.watchLocks[acc.id]
        let isLocked = activeLock?.isActiveNow == true
        let boundEgo = guardStore?.egoProfiles.first(where: { $0.bound_account_id == acc.id })
        let dotColor: Color = acc.isAnomalous ? Theme.statusWarn : (acc.running ? Theme.accent : (isCoolingOrRecent ? Theme.statusWarn : Theme.statusOk))
        let headlineColor: Color = acc.isAnomalous ? Theme.textSecondary : Theme.textPrimary

        HStack(spacing: 16) {
            HStack(spacing: 10) {
                Circle().fill(dotColor).frame(width: 6, height: 6)
                VStack(alignment: .leading, spacing: 2.5) {
                    HStack(spacing: 7) {
                        Text(acc.label)
                            .font(DS.fontTitle)
                            .lineLimit(1)
                        if acc.cleanModelTag == "G4" {
                            Text("G4")
                                .font(.system(size: 11, weight: .semibold))
                                .foregroundColor(.primary)
                                .padding(.horizontal, 6)
                                .padding(.vertical, 1)
                                .background(
                                    Capsule()
                                        .fill(Color.primary.opacity(0.08))
                                        .overlay(Capsule().stroke(Color.primary.opacity(0.14), lineWidth: 0.8))
                                )
                                .fixedSize(horizontal: true, vertical: false)
                        } else if acc.cleanModelTag == "G3.8" {
                            Text("G3.8")
                                .font(DS.fontCaption)
                                .foregroundColor(.secondary)
                                .fixedSize(horizontal: true, vertical: false)
                        }
                        if isTopRecommended && !acc.running && !acc.isAnomalous {
                            Text("首选")
                                .font(.system(size: 10, weight: .semibold))
                                .foregroundColor(Theme.statusOk)
                                .padding(.horizontal, 6)
                                .padding(.vertical, 1)
                                .background(Capsule().fill(Theme.statusOk.opacity(0.12)))
                                .fixedSize(horizontal: true, vertical: false)
                        }
                    }
                    let subEmail = !acc.duplicateTarget.isEmpty
                        ? (acc.displayEmail.isEmpty ? "与 \(acc.duplicateTarget) 邮箱重复" : "\(acc.displayEmail) · 与 \(acc.duplicateTarget) 重复")
                        : (acc.displayEmail.isEmpty ? fam.cleanNote : acc.displayEmail)
                    Text(subEmail)
                        .font(DS.fontCaption)
                        .foregroundColor(.secondary)
                        .lineLimit(1)
                        .truncationMode(.middle)
                }
            }
            .frame(minWidth: 190, maxWidth: 250, alignment: .leading)
            .layoutPriority(1)

            Spacer(minLength: 8)

            VStack(alignment: .leading, spacing: 2) {
                Text(acc.recoveryHeadline)
                    .font(DS.fontBody)
                    .foregroundColor(headlineColor)
                    .lineLimit(1)
                Text(acc.recoverySubline)
                    .font(DS.fontCaption)
                    .foregroundColor(.secondary)
                    .lineLimit(1)
            }
            .frame(minWidth: 135, alignment: .leading)

            VStack(alignment: .trailing, spacing: 2) {
                if acc.logged_in,
                   !(acc.cockpit_quota.map { !$0.isStale } ?? false),
                   (acc.remain_5h_pct > 0 || acc.remain_7d_pct > 0) {
                    // 列表视图的本地轮次估算徽章：不联网、不读 Token
                    let est = min(acc.remain_5h_pct, acc.remain_7d_pct)
                    let estColor: Color = est <= 15 ? Theme.statusErr : (est <= 35 ? Theme.statusWarn : Theme.statusOk)
                    Text("估 \(est)%")
                        .font(.system(size: 9.5, weight: .semibold, design: .monospaced))
                        .foregroundColor(estColor)
                        .padding(.horizontal, 5)
                        .padding(.vertical, 0.5)
                        .background(Capsule().fill(estColor.opacity(0.12)))
                        .fixedSize(horizontal: true, vertical: false)
                        .help("本地轮次估算：5h 窗口剩 \(acc.remain_5h_pct)%，周窗口剩 \(acc.remain_7d_pct)%（不联网、不碰 Token）")
                }
                Text(acc.logged_in ? "5h \(acc.turns_5h) 轮" : "—")
                    .font(DS.fontSub.monospacedDigit())
                    .foregroundColor(acc.turns_5h > 0 ? .primary : .secondary)
                Text(acc.logged_in ? "7d \(acc.turns_7d) · \(acc.weeklyLoadShort)" : "无记录")
                    .font(DS.fontCaption.monospacedDigit())
                    .foregroundColor(acc.weeklyLoadTier == "heavy" ? Theme.statusWarn : .secondary)
            }
            .frame(width: 88, alignment: .trailing)

                    if acc.isAssignedExternal {
                        StatusDot(color: Theme.statusWarn, label: acc.assignedLabel, size: 5.5)
                    }
                    if isLocked, let lock = activeLock {
                        StatusDot(color: Theme.statusWarn, label: "观察锁 \(lock.shortRemainingText)", size: 5.5)
                    }
                    if let gStore = guardStore, let ego = boundEgo {
                        Button(action: { gStore.openEgoProfile(acc.id) }) {
                            Image(systemName: "globe")
                                .font(.system(size: 11))
                                .foregroundStyle(Theme.textSecondary)
                        }
                        .buttonStyle(.plain)
                        .help("打开专属 Ego 浏览器（\(ego.display_name)）")
                    }
                    if acc.running, let onNext = onExhaustAndSwitchNext {
                        HStack(spacing: 6) {
                            if !acc.isAssignedExternal && acc.app_exists {
                                Button(action: onSwitch) {
                                    HStack(spacing: 3) {
                                        Image(systemName: "arrow.clockwise")
                                            .font(.system(size: 10, weight: .semibold))
                                        Text("重启")
                                            .font(.system(size: 11, weight: .medium))
                                    }
                                }
                                .buttonStyle(SubtlePillButtonStyle())
                                .fixedSize(horizontal: true, vertical: false)
                                .disabled(isBusy)
                                .help("平滑重启当前账号（使新 MCP/配置立即生效，不计入切号频率）")
                            }
                            Button(action: onNext) {
                                Text("打满换号")
                                    .font(.system(size: 11, weight: .medium))
                            }
                            .buttonStyle(SubtlePillButtonStyle())
                            .fixedSize(horizontal: true, vertical: false)
                            .disabled(isBusy)
                            .help("标记当前号 5h 冷却，并一键切到排名第 1 的满血轻载号")
                        }
                    } else {
                        Button(acc.isDuplicate ? "重复槽位" : (acc.isAssignedExternal ? "已禁用" : (acc.running ? "↻ 重启" : (!acc.logged_in ? "去登录" : "切换")))) { onSwitch() }
                            .buttonStyle(PrimaryPillButtonStyle(compact: true, tint: acc.isAssignedExternal ? .gray : DS.brandBlue))
                            .fixedSize(horizontal: true, vertical: false)
                            .disabled(acc.isDuplicate || acc.isAssignedExternal || !acc.app_exists || isBusy)
                            .help(acc.isAssignedExternal ? "已设为「\(acc.assignedLabel)」，本机仅展示、禁止切换（右键可恢复）" : (acc.running ? "平滑重启当前账号（使新 MCP/配置立即生效，不计入切号频率）" : ""))
                    }
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 10)
        .background(RoundedRectangle(cornerRadius: 10).fill(DS.cardBg))
        .overlay(
            RoundedRectangle(cornerRadius: 10)
                .stroke(acc.running ? DS.brandBlue.opacity(0.55) : DS.border, lineWidth: acc.running ? 1.4 : 1)
        )
        .contextMenu {
            if acc.running && !acc.isAssignedExternal && acc.app_exists {
                Button("平滑重启 \(acc.label)", action: onSwitch)
            }
            Button("编辑家庭组与备注...", action: onEditNote)
            if acc.logged_in {
                Button(acc.health == "cooldown" ? "解除冷却" : "标记冷却 5h", action: onToggleCooldown)
            }
            if let gStore = guardStore, acc.logged_in {
                Menu(acc.isAssignedExternal ? "本机禁切：\(acc.assignedLabel)" : "本机禁切 / 外设专用") {
                    if acc.isAssignedExternal {
                        Button("恢复本机切换（参与自动接力）") {
                            gStore.setAccountAssignment(acc.id, label: "")
                        }
                        Divider()
                    }
                    Button("禁用本机切换（仅展示）") {
                        gStore.setAccountAssignment(acc.id, label: "本机禁用")
                    }
                    Button("设为「黑苹果专用」（本机禁切）") {
                        gStore.setAccountAssignment(acc.id, label: "黑苹果专用")
                    }
                    Button("设为「Orca Bot 专用」（本机禁切）") {
                        gStore.setAccountAssignment(acc.id, label: "Orca Bot 专用")
                    }
                }
                if isLocked {
                    Button("移出观察区（解除观察锁）") {
                        gStore.setWatchLock(acc.id, hours: 0)
                    }
                } else {
                    Button("放入观察区（挂 24h 观察锁）") {
                        gStore.setWatchLock(acc.id, hours: 24, reason: "手动移入观察区，暂缓轮换")
                    }
                }
            }
            if acc.id != "main" {
                Divider()
                Button("移入废纸篓...", role: .destructive, action: onDelete)
            }
        }
    }
}

// MARK: - 极简 HUD 悬浮切号面板 (Cockpit HUD v5.6 · 真·全键盘 + 即时搜索 + 零重复)

final class HUDController: ObservableObject {
    @Published var searchText: String = ""
    @Published var selectedIndex: Int = 0
    @Published var focusTrigger: UUID = UUID()

    func resetForOpen() {
        searchText = ""
        selectedIndex = 0
        focusTrigger = UUID()
    }

    func moveSelection(delta: Int, count: Int) {
        guard count > 0 else {
            selectedIndex = 0
            return
        }
        selectedIndex = (selectedIndex + delta + count) % count
    }
}

struct QuickSwitchHUDView: View {
    @ObservedObject var store: SwitchStore
    @ObservedObject var hud: HUDController
    var onDismiss: () -> Void

    @FocusState private var searchFocused: Bool
    @State private var showNetworkPopover: Bool = false

    private var allCandidates: [AccountInfo] {
        guard let s = store.status else { return [] }
        return s.accounts.filter { acc in
            acc.logged_in && !acc.running && acc.health != "cooldown" && acc.app_exists && !acc.isFlagged
        }
    }

    var displayItems: [AccountInfo] {
        let clean = hud.searchText.trimmingCharacters(in: .whitespaces)
        if clean.isEmpty {
            let rec = store.recommendedAccounts
            if !rec.isEmpty { return Array(rec.prefix(8)) }
            return Array(allCandidates.prefix(8))
        }
        let q = clean.lowercased()
        return Array(allCandidates.filter { acc in
            acc.label.lowercased().contains(q) ||
            acc.id.lowercased().contains(q) ||
            acc.displayEmail.lowercased().contains(q) ||
            acc.groupLetter.lowercased().contains(q) ||
            acc.note.lowercased().contains(q)
        }.prefix(8))
    }

    private func triggerSwitch(_ acc: AccountInfo, isTopAuto: Bool = false) {
        onDismiss()
        store.switchTo(isTopAuto ? "" : acc.id)
    }

    var body: some View {
        let items = displayItems
        let safeIndex = items.isEmpty ? 0 : min(max(0, hud.selectedIndex), items.count - 1)

        VStack(spacing: 0) {
            // 顶栏：Liquid Glass AppIcon + 当前运行账号 + 真实邮箱 + 快捷键提示
            HStack(spacing: 9) {
                let activeId = store.status?.running_id ?? ""
                let activeAcc = store.status?.accounts.first(where: { a in a.running })
                let pct = activeAcc?.remain_5h_pct ?? 100

                ZStack(alignment: .bottomTrailing) {
                    Image(nsImage: NSApp.applicationIconImage)
                        .resizable()
                        .interpolation(.high)
                        .frame(width: 24, height: 24)
                    Circle()
                        .fill(activeId.isEmpty ? Color.gray : (pct >= 60 ? Theme.statusOk : (pct >= 20 ? Theme.statusWarn : Theme.statusErr)))
                        .frame(width: 8, height: 8)
                        .overlay(Circle().stroke(Theme.canvasBg, lineWidth: 1.5))
                        .offset(x: 2, y: 2)
                }

                VStack(alignment: .leading, spacing: 1) {
                    let activeTag = activeAcc.map { a -> String in
                        let g = a.groupLetter
                        return g.isEmpty ? a.label : "\(a.label) (\(g)组\(a.isGroupManager ? "·主" : ""))"
                    } ?? (activeId.isEmpty ? "无运行实例" : activeId)

                    Text("当前：\(activeTag)")
                        .font(.system(size: 13, weight: .semibold))
                        .foregroundColor(.primary)
                        .lineLimit(1)
                        .truncationMode(.tail)

                    if let email = activeAcc?.displayEmail, !email.isEmpty {
                        Text(email)
                            .font(.system(size: 10, design: .monospaced))
                            .foregroundColor(.secondary)
                            .lineLimit(1)
                            .truncationMode(.middle)
                    }
                }

                Spacer(minLength: 6)

                Text("↑↓ 选 · ↩ 切 · ⌘1-5 · Esc")
                    .font(.system(size: 10, weight: .medium))
                    .foregroundColor(.secondary)
                    .lineLimit(1)
                    .padding(.horizontal, 7)
                    .padding(.vertical, 3)
                    .background(RoundedRectangle(cornerRadius: 5).fill(Color.primary.opacity(0.06)))
            }
            .padding(.horizontal, 16)
            .padding(.vertical, 11)
            .background(Color.primary.opacity(0.03))

            Rectangle()
                .fill(Theme.hairline)
                .frame(height: 0.5)

            // 即时搜索框（呼出自动聚焦，输入回车直切当前选中项）
            HStack(spacing: 8) {
                Image(systemName: "magnifyingglass")
                    .font(.system(size: 12))
                    .foregroundColor(.secondary)

                TextField("搜索账号、邮箱、组别 (A/B/C/D) 或备注...", text: $hud.searchText)
                    .textFieldStyle(.plain)
                    .font(.system(size: 13))
                    .focused($searchFocused)
                    .onChange(of: hud.searchText) {
                        hud.selectedIndex = 0
                    }
                    .onSubmit {
                        if !items.isEmpty {
                            let target = items[safeIndex]
                            let isTopAuto = hud.searchText.trimmingCharacters(in: .whitespaces).isEmpty && safeIndex == 0
                            triggerSwitch(target, isTopAuto: isTopAuto)
                        }
                    }

                if !hud.searchText.isEmpty {
                    Button(action: { hud.searchText = "" }) {
                        Image(systemName: "xmark.circle.fill")
                            .font(.system(size: 12))
                            .foregroundColor(.secondary)
                    }
                    .buttonStyle(.plain)
                }
            }
            .padding(.horizontal, 14)
            .padding(.vertical, 9)
            .background(Color.primary.opacity(0.02))

            Divider()

            // 合并候选列表（第 0 项即为跨组首选黄金高亮，消除重复卡片）
            if items.isEmpty {
                VStack(spacing: 6) {
                    Image(systemName: "tray")
                        .font(.system(size: 20))
                        .foregroundColor(.secondary)
                    Text("未找到匹配的就绪账号")
                        .font(.system(size: 12))
                        .foregroundColor(.secondary)
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .padding(.vertical, 36)
            } else {
                ScrollViewReader { proxy in
                    ScrollView {
                        VStack(spacing: 6) {
                            ForEach(Array(items.enumerated()), id: \.element.id) { index, acc in
                                let fam = FamilyVisual.from(acc)
                                let isSelected = (index == safeIndex)
                                let isTopHero = (index == 0 && hud.searchText.trimmingCharacters(in: .whitespaces).isEmpty)

                                Button(action: {
                                    triggerSwitch(acc, isTopAuto: isTopHero)
                                }) {
                                    HStack(spacing: 10) {
                                        if isTopHero {
                                            ZStack {
                                                Circle()
                                                    .fill(LinearGradient(colors: [DS.brandBlue, Color.indigo], startPoint: .topLeading, endPoint: .bottomTrailing))
                                                    .frame(width: 28, height: 28)
                                                Image(systemName: "bolt.fill")
                                                    .font(.system(size: 12, weight: .bold))
                                                    .foregroundColor(.white)
                                            }
                                        } else {
                                            Text(index < 5 ? "⌘\(index + 1)" : "·")
                                                .font(.system(size: 10, weight: .bold, design: .monospaced))
                                                .foregroundColor(isSelected ? DS.brandBlue : .secondary)
                                                .frame(width: 26, height: 20)
                                                .background(RoundedRectangle(cornerRadius: 5).fill(isSelected ? DS.brandBlue.opacity(0.14) : Color.primary.opacity(0.06)))
                                        }

                                        VStack(alignment: .leading, spacing: 2) {
                                            HStack(spacing: 5) {
                                                Circle().fill(fam.tint).frame(width: 7, height: 7)
                                                Text(acc.label)
                                                    .font(.system(size: isTopHero ? 13 : 12.5, weight: isTopHero || isSelected ? .bold : .medium))
                                                    .foregroundColor(.primary)
                                                    .lineLimit(1)
                                                if fam.isManager {
                                                    Image(systemName: "crown.fill")
                                                        .font(.system(size: 10))
                                                        .foregroundColor(.orange)
                                                }
                                                if !fam.shortBadge.isEmpty {
                                                    Text(fam.shortBadge)
                                                        .font(.system(size: 10, weight: .semibold))
                                                        .foregroundColor(fam.tint)
                                                        .padding(.horizontal, 5)
                                                        .padding(.vertical, 1)
                                                        .background(Capsule().fill(fam.tint.opacity(0.13)))
                                                }
                                                if isTopHero {
                                                    Text("跨组首选")
                                                        .font(.system(size: 10, weight: .bold))
                                                        .foregroundColor(.white)
                                                        .padding(.horizontal, 6)
                                                        .padding(.vertical, 1.5)
                                                        .background(Capsule().fill(DS.brandBlue))
                                                }
                                            }

                                            let subtitle = !acc.displayEmail.isEmpty
                                                ? acc.displayEmail
                                                : (acc.recommendTag.isEmpty ? fam.cleanNote : acc.recommendTag)
                                            if !subtitle.isEmpty {
                                                Text(subtitle)
                                                    .font(.system(size: 10, design: !acc.displayEmail.isEmpty ? .monospaced : .default))
                                                    .foregroundColor(.secondary)
                                                    .lineLimit(1)
                                                    .truncationMode(.middle)
                                            }
                                        }

                                        Spacer(minLength: 6)

                                        VStack(alignment: .trailing, spacing: 2) {
                                            Text("5h \(acc.turns_5h)轮")
                                                .font(.system(size: 10, weight: .medium))
                                                .foregroundColor(acc.turns_5h == 0 ? DS.brandGreen : .secondary)
                                            if isSelected {
                                                Text("↩ 接力")
                                                    .font(.system(size: 10, weight: .bold))
                                                    .foregroundColor(DS.brandBlue)
                                            }
                                        }
                                    }
                                    .padding(.horizontal, 11)
                                    .padding(.vertical, isTopHero ? 9 : 7)
                                    .background(
                                        RoundedRectangle(cornerRadius: 9)
                                            .fill(isSelected ? DS.brandBlue.opacity(0.11) : (isTopHero ? DS.brandBlue.opacity(0.05) : Color.primary.opacity(0.03)))
                                    )
                                    .overlay(
                                        RoundedRectangle(cornerRadius: 9)
                                            .stroke(isSelected ? DS.brandBlue.opacity(0.6) : (isTopHero ? DS.brandBlue.opacity(0.25) : Color.clear), lineWidth: isSelected ? 1.4 : 1)
                                    )
                                }
                                .buttonStyle(.plain)
                                .id(acc.id)
                                .onHover { hovering in
                                    if hovering { hud.selectedIndex = index }
                                }
                            }
                        }
                        .padding(.horizontal, 12)
                        .padding(.vertical, 10)
                    }
                    .onChange(of: hud.selectedIndex) {
                        if !items.isEmpty {
                            withAnimation(.easeOut(duration: 0.1)) {
                                proxy.scrollTo(items[safeIndex].id, anchor: .center)
                            }
                        }
                    }
                }
            }

            Rectangle()
                .fill(Theme.hairline)
                .frame(height: 0.5)

            // 底部操作栏：复制接力词 + 3TB 状态 + 可点击重测的节点哨兵 + 完整控制台
            HStack(spacing: 8) {
                Button(action: {
                    onDismiss()
                    store.saveHandoff(transcript: "", note: "")
                }) {
                    Label("复制接力词", systemImage: "doc.on.clipboard")
                        .font(.system(size: 11))
                }
                .buttonStyle(.plain)

                Button(action: {
                    QuotaBurnStore.shared.copyCompactPrompt()
                    onDismiss()
                }) {
                    Label("/compact", systemImage: "scissors")
                        .font(.system(size: 11))
                        .foregroundColor(DS.brandBlue)
                }
                .buttonStyle(.plain)

                let tbOnline = store.status?.tb3_online ?? false
                HStack(spacing: 4) {
                    Circle()
                        .fill(tbOnline ? DS.brandGreen : Color.secondary.opacity(0.4))
                        .frame(width: 6, height: 6)
                    Text(tbOnline ? "3TB" : "3TB离线")
                        .font(.system(size: 10, weight: .medium))
                        .foregroundColor(tbOnline ? DS.brandGreen : .secondary)
                }
                .padding(.horizontal, 6)
                .padding(.vertical, 2)
                .background(Capsule().fill(Color.primary.opacity(0.05)))

                if let net = store.networkStatus ?? store.status?.network {
                    Button(action: { showNetworkPopover.toggle() }) {
                        HStack(spacing: 4) {
                            Circle()
                                .fill(net.clean_for_antigravity ? DS.brandGreen : Color.red)
                                .frame(width: 6, height: 6)
                            Text(store.isProbingNetwork || store.isSwitchingClash ? "测活中..." : net.badgeTitle)
                                .font(.system(size: 10, weight: .medium))
                                .foregroundColor(net.clean_for_antigravity ? DS.brandGreen : .red)
                                .lineLimit(1)
                        }
                        .padding(.horizontal, 6)
                        .padding(.vertical, 2)
                        .background(Capsule().fill(net.clean_for_antigravity ? Color.green.opacity(0.08) : Color.red.opacity(0.12)))
                    }
                    .buttonStyle(.plain)
                    .help(net.helpDetail)
                    .popover(isPresented: $showNetworkPopover, arrowEdge: .top) {
                        NetworkSentinelPopover(store: store)
                    }
                }

                Spacer()

                Button(action: {
                    onDismiss()
                    NSApp.activate(ignoringOtherApps: true)
                    NSApp.windows.first(where: { w in !(w is HUDWindow) })?.makeKeyAndOrderFront(nil)
                }) {
                    Text("控制台 ↗")
                        .font(.system(size: 11, weight: .medium))
                        .foregroundColor(DS.brandBlue)
                }
                .buttonStyle(.plain)
            }
            .padding(.horizontal, 14)
            .padding(.vertical, 9)
            .background(Color.primary.opacity(0.02))
        }
        .frame(width: 460, height: 430)
        .background(LiquidAuroraCanvasBackground())
        .agyGlass(.prominent, cornerRadius: 22, tint: nil, interactive: false)
        .clipShape(RoundedRectangle(cornerRadius: 22, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 22, style: .continuous)
                .stroke(
                    LinearGradient(
                        colors: [Color.white.opacity(0.32), Color.white.opacity(0.10), Color.white.opacity(0.04)],
                        startPoint: .top,
                        endPoint: .bottom
                    ),
                    lineWidth: 0.75
                )
        )
        .shadow(color: .black.opacity(0.34), radius: 28, x: 0, y: 12)
        .onAppear {
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.05) {
                searchFocused = true
            }
        }
        .onChange(of: hud.focusTrigger) {
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.05) {
                searchFocused = true
            }
        }
    }
}

// MARK: - 反重力代理哨兵 + Clash Verge 节点直控 Popover
struct NetworkSentinelPopover: View {
    @ObservedObject var store: SwitchStore
    @State private var selectedGroupName: String = ""

    var body: some View {
        let net = store.networkStatus ?? store.status?.network
        let clash = store.clashStatus ?? net?.clash ?? store.status?.clash
        let allGroups = clash?.groups ?? []
        let activeGroupObj: ClashGroupInfo? = {
            if !selectedGroupName.isEmpty, let g = allGroups.first(where: { $0.name == selectedGroupName }) {
                return g
            }
            return allGroups.first
        }()
        let targetGroupName = activeGroupObj?.name ?? (clash?.active_group ?? "")
        let currentNodeName = activeGroupObj?.active_node ?? (clash?.active_node ?? "")
        let candidates = activeGroupObj?.candidates ?? (clash?.candidates ?? [])

        VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 8) {
                Circle()
                    .fill((net?.clean_for_antigravity ?? false) ? DS.brandGreen : DS.brandRed)
                    .frame(width: 8, height: 8)
                Text("代理节点哨兵")
                    .font(.system(size: 13, weight: .bold))
                Spacer()
                Button(action: { store.probeNetwork(showFeedback: true) }) {
                    HStack(spacing: 4) {
                        if store.isProbingNetwork {
                            ProgressView().controlSize(.mini)
                        } else {
                            Image(systemName: "arrow.clockwise").font(.system(size: 10))
                        }
                        Text(store.isProbingNetwork ? "测活中" : "重测出口")
                            .font(.system(size: 11, weight: .medium))
                    }
                }
                .buttonStyle(SubtlePillButtonStyle())
                .disabled(store.isProbingNetwork || store.isSwitchingClash)
            }

            if let n = net {
                VStack(alignment: .leading, spacing: 5) {
                    HStack {
                        Text("出口 IP / 地区")
                            .font(.system(size: 11))
                            .foregroundColor(.secondary)
                        Spacer()
                        let typeSuffix = (n.ip_type_label?.isEmpty == false) ? " · \(n.ip_type_label!)" : ""
                        Text("\(n.exit_ip.isEmpty ? "未知" : n.exit_ip) · \(n.country.isEmpty ? "—" : n.country)\(typeSuffix)")
                            .font(.system(size: 11, weight: .semibold, design: .monospaced))
                    }
                    HStack {
                        Text("Antigravity 通道")
                            .font(.system(size: 11))
                            .foregroundColor(.secondary)
                        Spacer()
                        Text(n.clean_for_antigravity ? "畅通 (\(n.latency_ms)ms)" : (n.error_message.isEmpty ? "异常" : "受限/不可达"))
                            .font(.system(size: 11, weight: .semibold))
                            .foregroundColor(n.clean_for_antigravity ? DS.brandGreen : DS.brandRed)
                    }
                    if !n.clean_for_antigravity && !n.error_message.isEmpty {
                        Text(n.error_message)
                            .font(.system(size: 10))
                            .foregroundColor(DS.brandRed)
                            .fixedSize(horizontal: false, vertical: true)
                    } else if n.clean_for_antigravity && n.ip_type == "vps_dedicated" {
                        Text("独享 VPS 过渡模式：建议固定 1–2 个号，BiuBiu 重置后切回住宅 IP")
                            .font(.system(size: 10))
                            .foregroundColor(.orange)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
                .padding(10)
                .background(RoundedRectangle(cornerRadius: 9).fill(DS.insetBg))
            }

            if let c = clash, c.available {
                Divider()

                if allGroups.count > 1 {
                    ScrollView(.horizontal, showsIndicators: false) {
                        HStack(spacing: 6) {
                            ForEach(allGroups) { grp in
                                let isGrpSelected = (grp.name == targetGroupName)
                                Button(action: { selectedGroupName = grp.name }) {
                                    Text(grp.name)
                                        .font(.system(size: 11, weight: isGrpSelected ? .bold : .medium))
                                        .foregroundColor(isGrpSelected ? .white : .secondary)
                                        .padding(.horizontal, 9)
                                        .padding(.vertical, 4)
                                        .background(Capsule().fill(isGrpSelected ? DS.brandBlue : Color.primary.opacity(0.06)))
                                }
                                .buttonStyle(.plain)
                            }
                        }
                    }
                }

                HStack {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("Clash · \(targetGroupName)")
                            .font(.system(size: 11, weight: .semibold))
                            .foregroundColor(.secondary)
                        Text("当前：\(currentNodeName)")
                            .font(.system(size: 12, weight: .bold))
                            .lineLimit(1)
                    }
                    Spacer()
                    Button(action: { store.clashAutoSelect(group: targetGroupName) }) {
                        HStack(spacing: 4) {
                            if store.isSwitchingClash {
                                ProgressView().controlSize(.mini)
                            } else {
                                Image(systemName: "wand.and.stars").font(.system(size: 10))
                            }
                            Text(store.isSwitchingClash ? "优选中..." : "全组优选")
                        }
                    }
                    .buttonStyle(PrimaryPillButtonStyle(compact: true, tint: DS.brandBlue))
                    .disabled(store.isSwitchingClash)
                }

                if !candidates.isEmpty {
                    ScrollView {
                        VStack(spacing: 5) {
                            ForEach(candidates) { item in
                                Button(action: {
                                    if !item.selected {
                                        store.clashSwitchNode(group: targetGroupName, node: item.name)
                                    }
                                }) {
                                    HStack(spacing: 8) {
                                        Image(systemName: item.selected ? "checkmark.circle.fill" : "circle")
                                            .font(.system(size: 12))
                                            .foregroundColor(item.selected ? DS.brandGreen : .secondary.opacity(0.55))
                                        Text(item.name)
                                            .font(.system(size: 12, weight: item.selected ? .bold : .regular))
                                            .foregroundColor(.primary)
                                            .lineLimit(1)
                                            .truncationMode(.tail)
                                        Spacer()
                                        if item.selected {
                                            Text("使用中")
                                                .font(.system(size: 10, weight: .bold))
                                                .foregroundColor(DS.brandGreen)
                                                .padding(.horizontal, 6)
                                                .padding(.vertical, 2)
                                                .background(Capsule().fill(DS.brandGreen.opacity(0.14)))
                                        }
                                        if item.delay_ms > 0 {
                                            Text("\(item.delay_ms)ms")
                                                .font(.system(size: 10, weight: .medium, design: .monospaced))
                                                .foregroundColor(item.delay_ms < 220 ? DS.brandGreen : DS.brandOrange)
                                        } else if item.delay_ms < 0 {
                                            Text("点击切换")
                                                .font(.system(size: 10))
                                                .foregroundColor(.secondary.opacity(0.7))
                                        }
                                    }
                                    .padding(.horizontal, 9)
                                    .padding(.vertical, 6.5)
                                    .frame(maxWidth: .infinity, alignment: .leading)
                                    .contentShape(Rectangle())
                                    .background(
                                        RoundedRectangle(cornerRadius: 8)
                                            .fill(item.selected ? DS.brandGreen.opacity(0.11) : DS.insetBg.opacity(0.65))
                                    )
                                    .overlay(
                                        RoundedRectangle(cornerRadius: 8)
                                            .stroke(item.selected ? DS.brandGreen.opacity(0.55) : Color.clear, lineWidth: 1.2)
                                    )
                                }
                                .buttonStyle(.plain)
                                .disabled(store.isSwitchingClash)
                            }
                        }
                    }
                    .frame(maxHeight: 210)
                }
            } else {
                Text("未检测到本地 Clash Verge 控制通道，仅显示公网出口探测。")
                    .font(.system(size: 11))
                    .foregroundColor(.secondary)
            }
        }
        .padding(14)
        .frame(width: 350)
    }
}

// MARK: - 轻量交接单 Markdown 渲染（零第三方依赖，提升长文档可读性）
struct MarkdownPreviewView: View {
    let markdown: String

    var body: some View {
        let lines = markdown.components(separatedBy: "\n")
        VStack(alignment: .leading, spacing: 5) {
            ForEach(Array(lines.enumerated()), id: \.offset) { _, line in
                let trimmed = line.trimmingCharacters(in: .whitespaces)
                if trimmed.hasPrefix("# ") {
                    Text(String(trimmed.dropFirst(2)))
                        .font(.system(size: 15, weight: .bold))
                        .padding(.top, 4)
                } else if trimmed.hasPrefix("## ") {
                    Text(String(trimmed.dropFirst(3)))
                        .font(.system(size: 13, weight: .bold))
                        .foregroundColor(DS.brandBlue)
                        .padding(.top, 6)
                } else if trimmed.hasPrefix("### ") {
                    Text(String(trimmed.dropFirst(4)))
                        .font(.system(size: 12, weight: .semibold))
                        .padding(.top, 3)
                } else if trimmed == "---" || trimmed == "***" {
                    Divider().padding(.vertical, 3)
                } else if trimmed.hasPrefix("- ") || trimmed.hasPrefix("* ") {
                    HStack(alignment: .top, spacing: 6) {
                        Text("•").foregroundColor(DS.brandBlue).font(.system(size: 12, weight: .bold))
                        Text(String(trimmed.dropFirst(2)))
                            .font(.system(size: 12))
                            .fixedSize(horizontal: false, vertical: true)
                    }
                } else if trimmed.hasPrefix("> ") {
                    Text(String(trimmed.dropFirst(2)))
                        .font(.system(size: 11))
                        .foregroundColor(.secondary)
                        .padding(.leading, 8)
                        .overlay(Rectangle().fill(DS.brandBlue.opacity(0.4)).frame(width: 2), alignment: .leading)
                } else if !trimmed.isEmpty {
                    Text(line)
                        .font(.system(size: 12))
                        .fixedSize(horizontal: false, vertical: true)
                } else {
                    Spacer().frame(height: 3)
                }
            }
        }
        .textSelection(.enabled)
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(14)
    }
}
