import Cocoa
import SwiftUI

// MARK: - Gemini App 原生多槽位总览与工作接力页（v8.5 严格双色文字 + 无旧 $HOME 沙盒残留）
struct GeminiAppView: View {
    @ObservedObject var store: SwitchStore
    @State private var handoffNote: String = ""

    var body: some View {
        let gStatus = store.geminiStatus
        let appMeta = gStatus?.app
        let accounts = gStatus?.accounts ?? []
        let activeAcc = accounts.first(where: { $0.running })
        let curWs = gStatus?.workspace ?? store.status?.workspace ?? ""
        let nativeSlots = gStatus?.native_slots ?? []
        let activeSlot = gStatus?.active_slot ?? ""
        let slotDetails = gStatus?.native_slot_details ?? []
        let unlinkedAgy = gStatus?.unlinked_agy_accounts ?? []
        let handoffUpdated = gStatus?.handoff_updated ?? ""
        let recentTasks = gStatus?.recent_tasks ?? []

        ScrollView {
            VStack(alignment: .leading, spacing: Theme.sectionGap) {
                // 顶部主卡：原生运行态 + 一键工作区续接栏
                BentoCard(topAccent: Theme.accent) {
                    VStack(alignment: .leading, spacing: 14) {
                        HStack(alignment: .center, spacing: 12) {
                            VStack(alignment: .leading, spacing: 4) {
                                HStack(spacing: 8) {
                                    Text("Gemini App 原生槽位与接力")
                                        .font(Theme.heroTitleFont)
                                        .foregroundStyle(Theme.textPrimary)
                                        .lineLimit(1)
                                    StatusDot(
                                        color: (appMeta?.installed == true)
                                            ? (activeAcc != nil ? Theme.statusOk : Theme.textSecondary.opacity(0.45))
                                            : Theme.statusErr,
                                        label: (appMeta?.installed == true)
                                            ? (activeAcc != nil ? "运行中（\(activeSlot.isEmpty ? "原生" : activeSlot)）" : "已安装 · 待命")
                                            : "未检测到 Gemini.app"
                                    )
                                }

                                HStack(spacing: 8) {
                                    Text("工作区：\(curWs.isEmpty ? "-" : URL(fileURLWithPath: curWs).lastPathComponent)")
                                        .font(Theme.metaFont)
                                        .foregroundStyle(Theme.textSecondary)
                                        .lineLimit(1)
                                        .help(curWs)
                                    if !handoffUpdated.isEmpty {
                                        Text("· 交接单更新于 \(handoffUpdated)")
                                            .font(Theme.metaFont)
                                            .foregroundStyle(Theme.textSecondary)
                                            .lineLimit(1)
                                    }
                                }
                            }

                            Spacer(minLength: 8)

                            HStack(spacing: 8) {
                                Button {
                                    store.syncGeminiAssets()
                                } label: {
                                    Label("同步资产", systemImage: "link")
                                        .lineLimit(1)
                                        .fixedSize()
                                }
                                .buttonStyle(SubtlePillButtonStyle())
                                .disabled(store.isBusy)
                                .help("将精选 Skills、目录书签与本地 MCP 配置增量同步至 Gemini App 原生槽位")

                                Button {
                                    store.refreshGemini(showFeedback: true)
                                } label: {
                                    Label("刷新", systemImage: "arrow.clockwise")
                                        .lineLimit(1)
                                        .fixedSize()
                                }
                                .buttonStyle(SubtlePillButtonStyle())

                                Button {
                                    store.switchGeminiTo("main")
                                } label: {
                                    Label("打开 Gemini", systemImage: "sparkles")
                                        .lineLimit(1)
                                        .fixedSize()
                                }
                                .buttonStyle(PrimaryPillButtonStyle(compact: true, tint: Theme.accent))
                                .disabled(store.isBusy || (appMeta?.installed == false))
                            }
                        }

                        Rectangle()
                            .fill(Theme.border)
                            .frame(height: 1)

                        VStack(alignment: .leading, spacing: 8) {
                            HStack(spacing: 8) {
                                Text("防新目录断档 · 一键工作区续接")
                                    .font(Theme.cardTitleFont)
                                    .foregroundStyle(Theme.textPrimary)
                                Spacer()
                                if !curWs.isEmpty {
                                    Button("在访达打开工作区") {
                                        NSWorkspace.shared.open(URL(fileURLWithPath: curWs))
                                    }
                                    .font(Theme.metaFont)
                                    .buttonStyle(.plain)
                                    .foregroundStyle(Theme.textSecondary)
                                }
                            }

                            HStack(spacing: 10) {
                                TextField("可选：写一句当前进度（写入 HANDOFF_GEMINI.md 并复制续接词）...", text: $handoffNote)
                                    .textFieldStyle(.roundedBorder)
                                    .font(Theme.bodyFont)
                                    .onSubmit {
                                        store.generateGeminiHandoff(note: handoffNote)
                                        handoffNote = ""
                                    }

                                Button {
                                    store.generateGeminiHandoff(note: handoffNote)
                                    handoffNote = ""
                                } label: {
                                    Label("生成交接单 & 复制续接词", systemImage: "doc.on.clipboard")
                                        .lineLimit(1)
                                        .fixedSize()
                                }
                                .buttonStyle(PrimaryPillButtonStyle(compact: true, tint: Theme.accent))
                                .disabled(store.isBusy)
                            }
                        }
                    }
                }

                if appMeta?.installed == false {
                    BentoCard(topAccent: Theme.statusWarn, compact: true) {
                        HStack(spacing: 10) {
                            StatusDot(color: Theme.statusWarn, label: "未检测到 Gemini.app")
                            Text("请确认已安装到 /Applications/Gemini.app，或设置 AGY_GEMINI_APP_PATH 后刷新。")
                                .font(Theme.metaFont)
                                .foregroundStyle(Theme.textSecondary)
                        }
                    }
                }

                // 原生多账号槽位卡片网格（含本地冷却可视进度条与快捷 2h/5h 按钮）
                VStack(alignment: .leading, spacing: 10) {
                    HStack(spacing: 8) {
                        Text("原生账号槽位（\(nativeSlots.count)）")
                            .font(Theme.cardTitleFont)
                            .foregroundStyle(Theme.textPrimary)
                        Text("在 Gemini 左下角点击邮箱箭头即可秒切；此处支持绑定邮箱与纯本地冷却倒计时")
                            .font(Theme.metaFont)
                            .foregroundStyle(Theme.textSecondary)
                            .lineLimit(1)
                        Spacer()
                    }

                    if nativeSlots.isEmpty {
                        BentoCard(compact: true) {
                            Text("暂未检测到原生账号槽位，请先打开 Gemini App 登录。")
                                .font(Theme.metaFont)
                                .foregroundStyle(Theme.textSecondary)
                        }
                    } else {
                        let slotCols = Array(repeating: GridItem(.flexible(), spacing: Theme.gridGap), count: 3)
                        LazyVGrid(columns: slotCols, alignment: .leading, spacing: Theme.gridGap) {
                            ForEach(nativeSlots, id: \.self) { slot in
                                nativeSlotCard(
                                    slot: slot,
                                    isActive: slot == activeSlot,
                                    detail: slotDetails.first(where: { $0.slot == slot }),
                                    unlinkedAgy: unlinkedAgy
                                )
                            }
                        }
                    }
                }

                // 尚未接入 Gemini App（6 个 PRO 可点击引导卡）
                if !unlinkedAgy.isEmpty {
                    VStack(alignment: .leading, spacing: 10) {
                        HStack(spacing: 8) {
                            Text("尚未接入 Gemini App（\(unlinkedAgy.count) 个 AGY 账号）")
                                .font(Theme.cardTitleFont)
                                .foregroundStyle(Theme.textPrimary)
                            Text("点击卡片一键复制邮箱，在 Gemini 左下角补登后回来点上方槽位 ... 绑定并「同步资产」")
                                .font(Theme.metaFont)
                                .foregroundStyle(Theme.textSecondary)
                                .lineLimit(1)
                            Spacer()
                        }

                        let cols = Array(repeating: GridItem(.flexible(), spacing: Theme.gridGap), count: 3)
                        LazyVGrid(columns: cols, alignment: .leading, spacing: Theme.gridGap) {
                            ForEach(unlinkedAgy) { item in
                                unlinkedAccountCard(item)
                            }
                        }
                    }
                }

                // 最近自动生成的任务目录（~/.gemini/tasks）
                if !recentTasks.isEmpty {
                    VStack(alignment: .leading, spacing: 10) {
                        HStack(spacing: 8) {
                            Text("最近任务目录（~/.gemini/tasks）")
                                .font(Theme.cardTitleFont)
                                .foregroundStyle(Theme.textPrimary)
                            Text("点击在访达中打开")
                                .font(Theme.metaFont)
                                .foregroundStyle(Theme.textSecondary)
                            Spacer()
                        }

                        let taskCols = Array(repeating: GridItem(.flexible(), spacing: Theme.gridGap), count: 3)
                        LazyVGrid(columns: taskCols, spacing: Theme.gridGap) {
                            ForEach(recentTasks) { t in
                                Button {
                                    NSWorkspace.shared.open(URL(fileURLWithPath: t.path))
                                } label: {
                                    BentoCard(compact: true) {
                                        VStack(alignment: .leading, spacing: 4) {
                                            Text(t.id)
                                                .font(Theme.monoMetaFont)
                                                .foregroundStyle(Theme.textPrimary)
                                                .lineLimit(1)
                                            Text(t.files.isEmpty ? "\(t.updated_at) · 空目录" : "\(t.updated_at) · \(t.files.joined(separator: ", "))")
                                                .font(Theme.metaFont)
                                                .foregroundStyle(Theme.textSecondary)
                                                .lineLimit(1)
                                        }
                                    }
                                }
                                .buttonStyle(.plain)
                            }
                        }
                    }
                }

                // 3 步极简接力提示条
                BentoCard(compact: true) {
                    HStack(spacing: 10) {
                        Text("3 步接力")
                            .font(Theme.cardTitleFont)
                            .foregroundStyle(Theme.textPrimary)
                            .fixedSize()
                        Text("① 生成交接单 & 复制续接词 → ② 在 Gemini 左下角切到备用槽位 → ③ 直接 Cmd+V 连回原工作区继续")
                            .font(Theme.metaFont)
                            .foregroundStyle(Theme.textSecondary)
                            .lineLimit(2)
                        Spacer(minLength: 0)
                    }
                }
            }
            .padding(Theme.cardPadding)
        }
        .background(Theme.canvasBg)
        .onAppear { store.refreshGemini(showFeedback: false) }
    }

    // MARK: - 原生槽位卡片（双色字 + 冷却进度条 + 快捷 2h/5h 冷却）
    private func nativeSlotCard(
        slot: String,
        isActive: Bool,
        detail: GeminiNativeSlotDetail?,
        unlinkedAgy: [GeminiUnlinkedAccount]
    ) -> some View {
        let slotEmail = (detail?.email ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        let slotTier = (detail?.tier ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        let isReset = detail?.slot_reset ?? false
        let staleEmail = (detail?.stale_email ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        let isCooling = detail?.cooling ?? false
        let remMin = detail?.cooldown_remaining_min ?? 0
        let cdUntil = detail?.cooldown_until ?? ""
        let cdLabel = remMin >= 60 ? "\(remMin / 60)h\(remMin % 60)m" : "\(max(remMin, 1))m"
        let cooldownRatio = min(1.0, max(0.05, Double(remMin) / 300.0))

        let displayName = slotEmail.isEmpty
            ? slot
            : (slotEmail.components(separatedBy: "@").first ?? slotEmail)
        let dotColor: Color = (isReset || isCooling)
            ? Theme.statusWarn
            : (isActive ? Theme.statusOk : Theme.textSecondary.opacity(0.45))
        let statusLabel: String = isReset
            ? "\(slot) · 槽位已换号，请点 ⋯ 重新绑定"
            : (isCooling
                ? "冷却 \(cdLabel)\(cdUntil.isEmpty ? "" : "（至 \(cdUntil)）")"
                : "\(slot) · \(isActive ? "正在使用" : "就绪备用")")

        return BentoCard(topAccent: (isReset || isCooling) ? Theme.statusWarn : (isActive ? Theme.accent : nil), compact: true) {
            VStack(alignment: .leading, spacing: 10) {
                HStack(alignment: .center, spacing: 6) {
                    Button {
                        store.switchGeminiTo("main")
                    } label: {
                        HStack(spacing: 6) {
                            Text(displayName)
                                .font(.system(size: 13, weight: .semibold, design: .monospaced))
                                .foregroundStyle(Theme.textPrimary)
                                .lineLimit(1)
                            if !slotTier.isEmpty {
                                Text(slotTier)
                                    .font(.system(size: 10, weight: .semibold))
                                    .foregroundStyle(Theme.textSecondary)
                                    .padding(.horizontal, 6)
                                    .padding(.vertical, 1.5)
                                    .background(Capsule().fill(Theme.subtleBg))
                            }
                        }
                    }
                    .buttonStyle(.plain)

                    Spacer(minLength: 4)

                    Menu {
                        if isCooling {
                            Button("解除冷却标记") {
                                store.setGeminiNativeCooldown(slot: slot, hours: 0)
                            }
                        } else {
                            Button("标记本地冷却 2 小时") {
                                store.setGeminiNativeCooldown(slot: slot, hours: 2)
                            }
                            Button("标记本地冷却 5 小时") {
                                store.setGeminiNativeCooldown(slot: slot, hours: 5)
                            }
                        }
                        if !unlinkedAgy.isEmpty {
                            Divider()
                            Menu("绑定到未接入邮箱") {
                                ForEach(unlinkedAgy) { item in
                                    Button("\(item.label) · \(item.email)") {
                                        store.bindGeminiNativeEmail(slot: slot, email: item.email)
                                    }
                                }
                            }
                        }
                        if !slotEmail.isEmpty {
                            Divider()
                            Button("解除邮箱绑定") {
                                store.bindGeminiNativeEmail(slot: slot, email: "")
                            }
                        }
                    } label: {
                        Image(systemName: "ellipsis.circle")
                            .font(.system(size: 13))
                            .foregroundStyle(Theme.textSecondary)
                    }
                    .menuStyle(.borderlessButton)
                    .fixedSize()
                }

                StatusDot(color: dotColor, label: statusLabel)

                if isReset && !staleEmail.isEmpty {
                    Text("原绑定 \(staleEmail) 已失效（检测到本地槽位目录重建）")
                        .font(.system(size: 11))
                        .foregroundStyle(Theme.statusWarn)
                        .lineLimit(2)
                }

                if isCooling {
                    VStack(alignment: .leading, spacing: 6) {
                        GeometryReader { geo in
                            ZStack(alignment: .leading) {
                                Capsule().fill(Theme.subtleBg)
                                Capsule()
                                    .fill(Theme.statusWarn)
                                    .frame(width: max(8, geo.size.width * CGFloat(cooldownRatio)))
                            }
                        }
                        .frame(height: 5)

                        HStack {
                            Spacer()
                            Button("解除冷却") {
                                store.setGeminiNativeCooldown(slot: slot, hours: 0)
                            }
                            .font(.system(size: 11, weight: .medium))
                            .foregroundStyle(Theme.textPrimary)
                            .buttonStyle(.plain)
                            .disabled(store.isBusy)
                        }
                    }
                } else {
                    HStack(spacing: 6) {
                        Button("冷却 2h") {
                            store.setGeminiNativeCooldown(slot: slot, hours: 2)
                        }
                        .font(.system(size: 11, weight: .medium))
                        .foregroundStyle(Theme.textSecondary)
                        .padding(.horizontal, 8)
                        .padding(.vertical, 3.5)
                        .background(Capsule().fill(Theme.subtleBg))
                        .buttonStyle(.plain)
                        .disabled(store.isBusy)

                        Button("冷却 5h") {
                            store.setGeminiNativeCooldown(slot: slot, hours: 5)
                        }
                        .font(.system(size: 11, weight: .medium))
                        .foregroundStyle(Theme.textSecondary)
                        .padding(.horizontal, 8)
                        .padding(.vertical, 3.5)
                        .background(Capsule().fill(Theme.subtleBg))
                        .buttonStyle(.plain)
                        .disabled(store.isBusy)

                        Spacer(minLength: 0)
                    }
                }
            }
        }
        .help(slotEmail.isEmpty ? slot : "\(slotEmail) (\(slot))")
    }

    // MARK: - 未接入 PRO 可点击引导卡
    private func unlinkedAccountCard(_ item: GeminiUnlinkedAccount) -> some View {
        let tier = (item.tier ?? "").trimmingCharacters(in: .whitespacesAndNewlines)

        return BentoCard(compact: true) {
            VStack(alignment: .leading, spacing: 8) {
                HStack(spacing: 6) {
                    Text(item.label)
                        .font(.system(size: 12, weight: .semibold, design: .monospaced))
                        .foregroundStyle(Theme.textPrimary)
                        .lineLimit(1)
                    if !tier.isEmpty {
                        Text(tier)
                            .font(.system(size: 10, weight: .semibold))
                            .foregroundStyle(Theme.textSecondary)
                            .padding(.horizontal, 6)
                            .padding(.vertical, 1.5)
                            .background(Capsule().fill(Theme.subtleBg))
                    }
                    Spacer(minLength: 4)
                    StatusDot(color: Theme.statusWarn, label: "待补登", size: 6)
                }

                Text(item.email)
                    .font(Theme.monoMetaFont)
                    .foregroundStyle(Theme.textSecondary)
                    .lineLimit(1)
                    .truncationMode(.middle)

                HStack(spacing: 6) {
                    Button {
                        copyEmail(item.email, openGemini: false)
                    } label: {
                        Label("复制邮箱", systemImage: "doc.on.doc")
                            .font(.system(size: 11, weight: .medium))
                            .foregroundStyle(Theme.textPrimary)
                            .padding(.horizontal, 8)
                            .padding(.vertical, 4)
                            .background(Capsule().fill(Theme.subtleBg))
                    }
                    .buttonStyle(.plain)

                    Button {
                        copyEmail(item.email, openGemini: true)
                    } label: {
                        Text("去补登")
                            .font(.system(size: 11, weight: .medium))
                            .foregroundStyle(Theme.textSecondary)
                            .padding(.horizontal, 8)
                            .padding(.vertical, 4)
                            .overlay(Capsule().stroke(Theme.border, lineWidth: 1))
                    }
                    .buttonStyle(.plain)
                    .disabled(store.isBusy)

                    Spacer(minLength: 0)
                }
            }
        }
    }

    private func copyEmail(_ email: String, openGemini: Bool) {
        let pb = NSPasteboard.general
        pb.clearContents()
        pb.setString(email, forType: .string)
        if openGemini {
            store.showToast("已复制 \(email) 并打开 Gemini，补登后回来在上方槽位点 ... 绑定邮箱", kind: .success)
            store.switchGeminiTo("main")
        } else {
            store.showToast("已复制 \(email)，可在 Gemini 左下角「+ 添加账号」直接粘贴", kind: .success)
        }
    }
}
