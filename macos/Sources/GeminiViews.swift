import Cocoa
import SwiftUI

// MARK: - Gemini 添加隔离账号通用弹窗
struct GeminiAddAccountSheet: View {
    @ObservedObject var store: SwitchStore
    @Binding var isPresented: Bool
    @State private var newAccId: String = ""
    @State private var newAccNote: String = ""
    @State private var launchAfterAdd: Bool = true

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("添加 Gemini App 隔离账号").font(.title3.bold())
            Text("自动在 ~/.gemini_app_multi_instances/ 与桌面「Gemini多开管理」创建独立沙箱，自动桥接 Desktop 工作区与 Skills，绝不修改官方 Gemini.app 签名。")
                .font(.caption)
                .foregroundColor(.secondary)
            TextField("账号标识（如 2-work 或 3-personal）", text: $newAccId)
                .textFieldStyle(.roundedBorder)
            TextField("备注（可选，如 邮箱或用途）", text: $newAccNote)
                .textFieldStyle(.roundedBorder)
            Toggle("创建后立即打开该账号登录", isOn: $launchAfterAdd)
                .font(.callout)
            HStack {
                Spacer()
                Button("取消") { isPresented = false }
                Button("确认创建") {
                    let clean = newAccId.trimmingCharacters(in: .whitespaces)
                    if !clean.isEmpty {
                        store.addGeminiAccount(id: clean, note: newAccNote, launchNow: launchAfterAdd)
                        isPresented = false
                    }
                }
                .buttonStyle(PrimaryPillButtonStyle(compact: true, tint: DS.brandPurple))
                .disabled(newAccId.trimmingCharacters(in: .whitespaces).isEmpty)
            }
        }
        .padding(20)
        .frame(width: 440)
    }
}

// MARK: - Gemini 单张账号卡片（网格 / 紧凑 / 列表复用）
private struct GeminiAccountCard: View {
    let acc: GeminiAccountInfo
    let isBusy: Bool
    let compact: Bool
    let onSwitch: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: compact ? 8 : 11) {
            HStack(spacing: 7) {
                Circle()
                    .fill(acc.running ? DS.brandPurple : (acc.logged_in ? DS.brandGreen : DS.brandOrange))
                    .frame(width: 8, height: 8)
                Text(acc.label)
                    .font(.system(size: compact ? 13 : 14, weight: .bold))
                    .lineLimit(1)
                    .truncationMode(.tail)
                Spacer(minLength: 6)
                Text(acc.running ? "正在使用" : (acc.logged_in ? "就绪备用" : "待登录"))
                    .font(.system(size: 10.5, weight: .semibold))
                    .lineLimit(1)
                    .fixedSize()
                    .foregroundColor(acc.running ? .white : (acc.logged_in ? DS.brandGreen : DS.brandOrange))
                    .padding(.horizontal, 8)
                    .padding(.vertical, 2.5)
                    .background(Capsule().fill(acc.running ? DS.brandPurple : (acc.logged_in ? DS.brandGreen.opacity(0.12) : DS.brandOrange.opacity(0.14))))
            }

            if !acc.note.isEmpty {
                Text(acc.note)
                    .font(.system(size: 11.5))
                    .foregroundColor(.secondary)
                    .lineLimit(1)
            }

            if !compact {
                HStack(spacing: 6) {
                    Image(systemName: "folder.fill")
                        .font(.system(size: 10.5))
                        .foregroundColor(.secondary)
                    Text("工作目录：\(URL(fileURLWithPath: acc.workspace).lastPathComponent)")
                        .font(.system(size: 11, design: .monospaced))
                        .foregroundColor(.secondary)
                        .lineLimit(1)
                }
                .padding(.horizontal, 9)
                .padding(.vertical, 4.5)
                .background(RoundedRectangle(cornerRadius: 6, style: .continuous).fill(DS.insetBg))
            }

            HStack(spacing: 8) {
                if acc.pid > 0 {
                    Text("PID \(String(acc.pid))")
                        .font(.system(size: 11, design: .monospaced))
                        .foregroundColor(.secondary)
                        .lineLimit(1)
                } else {
                    Text(acc.id == "main" ? "官方主实例" : "独立隔离实例")
                        .font(.system(size: 11))
                        .foregroundColor(.secondary)
                        .lineLimit(1)
                }
                Spacer(minLength: 6)
                Button(action: onSwitch) {
                    Text(acc.running ? "重新拉起" : (acc.logged_in ? "切换" : "去登录"))
                        .lineLimit(1)
                        .fixedSize()
                }
                .buttonStyle(PrimaryPillButtonStyle(compact: true, tint: acc.running ? DS.brandPurple : (acc.logged_in ? DS.brandPurple : DS.brandOrange)))
                .disabled(isBusy || !acc.app_exists)
            }
        }
        .padding(compact ? 12 : 15)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(RoundedRectangle(cornerRadius: 13, style: .continuous).fill(DS.cardBg).shadow(color: .black.opacity(0.03), radius: 5, y: 2))
        .overlay(
            RoundedRectangle(cornerRadius: 13, style: .continuous)
                .stroke(acc.running ? DS.brandPurple.opacity(0.65) : DS.border, lineWidth: acc.running ? 1.5 : 1)
        )
    }
}

private struct GeminiAccountRow: View {
    let acc: GeminiAccountInfo
    let isBusy: Bool
    let onSwitch: () -> Void

    var body: some View {
        HStack(spacing: 12) {
            Circle()
                .fill(acc.running ? DS.brandPurple : (acc.logged_in ? DS.brandGreen : DS.brandOrange))
                .frame(width: 8, height: 8)
            Text(acc.label)
                .font(.system(size: 13, weight: .bold))
                .lineLimit(1)
                .frame(minWidth: 160, alignment: .leading)
            if !acc.note.isEmpty {
                Text(acc.note)
                    .font(.system(size: 11.5))
                    .foregroundColor(.secondary)
                    .lineLimit(1)
            }
            Spacer(minLength: 8)
            Text(acc.pid > 0 ? "PID \(String(acc.pid))" : (acc.id == "main" ? "官方主实例" : "独立隔离"))
                .font(.system(size: 11, design: .monospaced))
                .foregroundColor(.secondary)
                .fixedSize()
            Text(acc.running ? "正在使用" : (acc.logged_in ? "就绪备用" : "待登录"))
                .font(.system(size: 10.5, weight: .semibold))
                .foregroundColor(acc.running ? .white : (acc.logged_in ? DS.brandGreen : DS.brandOrange))
                .padding(.horizontal, 8)
                .padding(.vertical, 2.5)
                .background(Capsule().fill(acc.running ? DS.brandPurple : (acc.logged_in ? DS.brandGreen.opacity(0.12) : DS.brandOrange.opacity(0.14))))
                .fixedSize()
            Button(action: onSwitch) {
                Text(acc.running ? "重新拉起" : (acc.logged_in ? "切换" : "去登录"))
                    .lineLimit(1)
                    .fixedSize()
            }
            .buttonStyle(PrimaryPillButtonStyle(compact: true, tint: acc.running ? DS.brandPurple : (acc.logged_in ? DS.brandPurple : DS.brandOrange)))
            .disabled(isBusy || !acc.app_exists)
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 10)
        .background(RoundedRectangle(cornerRadius: 10, style: .continuous).fill(DS.cardBg))
        .overlay(
            RoundedRectangle(cornerRadius: 10, style: .continuous)
                .stroke(acc.running ? DS.brandPurple.opacity(0.55) : DS.border, lineWidth: acc.running ? 1.3 : 1)
        )
    }
}

// MARK: - 1. Gemini App 总览与工作接力页（单行不折行、宽裕留白、严格左对齐）
struct GeminiAppView: View {
    @ObservedObject var store: SwitchStore
    @State private var showAddSheet: Bool = false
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
        let cardColumns = Array(repeating: GridItem(.flexible(), spacing: 14), count: 2)

        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                // 顶部 Hero 卡片（分层排版，彻底杜绝标题/徽章/按钮折行）
                VStack(alignment: .leading, spacing: 14) {
                    HStack(alignment: .center, spacing: 12) {
                        ZStack {
                            RoundedRectangle(cornerRadius: 11, style: .continuous)
                                .fill(LinearGradient(colors: [DS.brandPurple, DS.brandPink], startPoint: .topLeading, endPoint: .bottomTrailing))
                                .frame(width: 40, height: 40)
                            Image(systemName: "sparkles")
                                .font(.system(size: 18, weight: .bold))
                                .foregroundColor(.white)
                        }

                        VStack(alignment: .leading, spacing: 4) {
                            HStack(spacing: 8) {
                                Text("Gemini App 总览与接力")
                                    .font(.system(size: 17, weight: .bold))
                                    .lineLimit(1)
                                    .fixedSize(horizontal: true, vertical: false)
                                if let meta = appMeta {
                                    Text(meta.installed ? (meta.runtime == "native" ? "macOS 原生多账号" : "独立 Data 沙箱") : "未安装")
                                        .font(.system(size: 10.5, weight: .semibold))
                                        .lineLimit(1)
                                        .fixedSize()
                                        .foregroundColor(meta.installed ? DS.brandPurple : DS.brandRed)
                                        .padding(.horizontal, 8)
                                        .padding(.vertical, 2.5)
                                        .background(Capsule().fill((meta.installed ? DS.brandPurple : DS.brandRed).opacity(0.12)))
                                }
                            }
                            HStack(spacing: 8) {
                                Text("运行中：\(activeAcc?.label ?? "未运行")")
                                    .font(.system(size: 12, weight: .medium))
                                    .foregroundColor(activeAcc != nil ? DS.brandPurple : .secondary)
                                    .lineLimit(1)
                                Text("·")
                                    .foregroundColor(.secondary)
                                Text("工作区：\(curWs.isEmpty ? "-" : URL(fileURLWithPath: curWs).lastPathComponent)")
                                    .font(.system(size: 12))
                                    .foregroundColor(.secondary)
                                    .lineLimit(1)
                                    .help(curWs)
                            }
                        }

                        Spacer(minLength: 10)

                        HStack(spacing: 8) {
                            Button(action: { store.syncGeminiAssets() }) {
                                Label("同步资产", systemImage: "link")
                                    .lineLimit(1)
                                    .fixedSize()
                            }
                            .buttonStyle(SubtlePillButtonStyle())
                            .disabled(store.isBusy)
                            .help("将真实 Desktop 工作区、~/.gemini/skills 与 MCP 列表软链共享至所有 Gemini 隔离实例")

                            Button(action: { store.refreshGemini(showFeedback: true) }) {
                                Label("刷新", systemImage: "arrow.clockwise")
                                    .lineLimit(1)
                                    .fixedSize()
                            }
                            .buttonStyle(SubtlePillButtonStyle())

                            if appMeta?.runtime == "native" {
                                Button(action: { store.switchGeminiTo("main") }) {
                                    Label("打开 Gemini", systemImage: "sparkles")
                                        .lineLimit(1)
                                        .fixedSize()
                                }
                                .buttonStyle(PrimaryPillButtonStyle(compact: false, tint: DS.brandPurple))
                                .disabled(store.isBusy || (appMeta?.installed == false))
                            } else {
                                Button(action: { showAddSheet = true }) {
                                    Label("添加账号", systemImage: "plus")
                                        .lineLimit(1)
                                        .fixedSize()
                                }
                                .buttonStyle(PrimaryPillButtonStyle(compact: false, tint: DS.brandPurple))
                                .disabled(store.isBusy || (appMeta?.installed == false))
                            }
                        }
                    }

                    Divider().opacity(0.55)

                    // 防新目录断档 · 一键工作区续接栏
                    VStack(alignment: .leading, spacing: 9) {
                        HStack(spacing: 8) {
                            Image(systemName: "arrow.triangle.branch")
                                .font(.system(size: 12, weight: .semibold))
                                .foregroundColor(DS.brandPurple)
                            Text("防新目录断档 · 一键工作区续接")
                                .font(.system(size: 12.5, weight: .bold))
                                .lineLimit(1)
                            if !nativeSlots.isEmpty {
                                Text("原生槽位：\(nativeSlots.joined(separator: ", "))\(activeSlot.isEmpty ? "" : "（当前 \(activeSlot)）")")
                                    .font(.system(size: 10.5, weight: .semibold))
                                    .lineLimit(1)
                                    .foregroundColor(DS.brandPurple)
                                    .padding(.horizontal, 8)
                                    .padding(.vertical, 2.5)
                                    .background(Capsule().fill(DS.brandPurple.opacity(0.10)))
                            }
                            if !handoffUpdated.isEmpty {
                                Text("更新于 \(handoffUpdated)")
                                    .font(.system(size: 11))
                                    .foregroundColor(.secondary)
                                    .lineLimit(1)
                            }
                            Spacer(minLength: 8)
                            if !curWs.isEmpty {
                                Button("在访达打开工作区") {
                                    NSWorkspace.shared.open(URL(fileURLWithPath: curWs))
                                }
                                .font(.system(size: 11.5, weight: .medium))
                                .buttonStyle(.plain)
                                .foregroundColor(DS.brandBlue)
                                .fixedSize()
                            }
                        }

                        HStack(spacing: 10) {
                            TextField("可选：写一句当前做到哪了（写入 HANDOFF_GEMINI.md 并带入续接词）...", text: $handoffNote)
                                .textFieldStyle(.roundedBorder)
                                .font(.system(size: 12.5))
                                .onSubmit {
                                    store.generateGeminiHandoff(note: handoffNote)
                                    handoffNote = ""
                                }

                            Button {
                                store.generateGeminiHandoff(note: handoffNote)
                                handoffNote = ""
                            } label: {
                                Label("生成交接单 & 复制续接词", systemImage: "doc.on.clipboard.fill")
                                    .lineLimit(1)
                                    .fixedSize()
                            }
                            .buttonStyle(PrimaryPillButtonStyle(compact: true, tint: DS.brandPurple))
                            .disabled(store.isBusy)
                        }
                    }
                }
                .padding(18)
                .background(
                    RoundedRectangle(cornerRadius: 14, style: .continuous)
                        .fill(DS.cardBg)
                        .shadow(color: DS.brandPurple.opacity(0.08), radius: 10, y: 3)
                )
                .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).stroke(DS.brandPurple.opacity(0.35), lineWidth: 1.2))

                if appMeta?.installed == false {
                    HStack(spacing: 10) {
                        Image(systemName: "exclamationmark.triangle.fill").foregroundColor(DS.brandOrange)
                        Text("未在 /Applications/ 或 ~/Applications/ 检测到 Gemini.app。如安装在其他位置，可设置环境变量 AGY_GEMINI_APP_PATH 后刷新。")
                            .font(.system(size: 12))
                    }
                    .padding(14)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(RoundedRectangle(cornerRadius: 10, style: .continuous).fill(DS.brandOrange.opacity(0.10)))
                    .overlay(RoundedRectangle(cornerRadius: 10, style: .continuous).stroke(DS.brandOrange.opacity(0.35), lineWidth: 1))
                }

                // 原生多账号槽位 / 快捷切换
                if appMeta?.runtime == "native" {
                    VStack(alignment: .leading, spacing: 10) {
                        HStack(spacing: 8) {
                            Text("Gemini 原生账号槽位（\(nativeSlots.count)）")
                                .font(.system(size: 14, weight: .bold))
                            Text("在 Gemini 左下角点击邮箱箭头即可 0.1 秒秒切或添加新号")
                                .font(.system(size: 11.5))
                                .foregroundColor(.secondary)
                            Spacer()
                        }

                        if nativeSlots.isEmpty {
                            HStack(spacing: 8) {
                                Image(systemName: "person.crop.circle")
                                    .foregroundColor(.secondary)
                                Text("暂未检测到原生账号槽位，请先打开 Gemini App 登录。")
                                    .font(.system(size: 12))
                                    .foregroundColor(.secondary)
                            }
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .padding(14)
                            .background(RoundedRectangle(cornerRadius: 11, style: .continuous).fill(DS.cardBg))
                            .overlay(RoundedRectangle(cornerRadius: 11, style: .continuous).stroke(DS.border, lineWidth: 1))
                        } else {
                            LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 12), count: 3), alignment: .leading, spacing: 12) {
                                ForEach(nativeSlots, id: \.self) { slot in
                                    let isActive = (slot == activeSlot)
                                    let detail = slotDetails.first(where: { $0.slot == slot })
                                    let slotEmail = (detail?.email ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
                                    let slotTier = (detail?.tier ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
                                    let isCooling = detail?.cooling ?? false
                                    let remMin = detail?.cooldown_remaining_min ?? 0
                                    let cdUntil = detail?.cooldown_until ?? ""
                                    let cdLabel: String = {
                                        if remMin >= 60 {
                                            return "\(remMin / 60)h\(remMin % 60)m"
                                        }
                                        return "\(max(remMin, 1))m"
                                    }()
                                    HStack(spacing: 8) {
                                        Button {
                                            store.switchGeminiTo("main")
                                        } label: {
                                            HStack(spacing: 10) {
                                                Image(systemName: isCooling ? "snowflake" : (isActive ? "person.crop.circle.fill.badge.checkmark" : "person.crop.circle.fill"))
                                                    .font(.system(size: 18))
                                                    .foregroundColor(isCooling ? DS.brandOrange : (isActive ? DS.brandPurple : .secondary))
                                                VStack(alignment: .leading, spacing: 2) {
                                                    HStack(spacing: 5) {
                                                        Text(slotEmail.isEmpty ? slot : slotEmail.components(separatedBy: "@").first ?? slotEmail)
                                                            .font(.system(size: 12.5, weight: .bold, design: .monospaced))
                                                            .foregroundColor(.primary)
                                                            .lineLimit(1)
                                                        if !slotTier.isEmpty {
                                                            Text(slotTier)
                                                                .font(.system(size: 9, weight: .bold))
                                                                .foregroundColor(slotTier == "FREE" ? .secondary : DS.brandPurple)
                                                                .padding(.horizontal, 5)
                                                                .padding(.vertical, 1)
                                                                .background(Capsule().fill((slotTier == "FREE" ? Color.secondary : DS.brandPurple).opacity(0.12)))
                                                        }
                                                    }
                                                    if isCooling {
                                                        Text("\(slot) · 冷却 \(cdLabel)\(cdUntil.isEmpty ? "" : "（至 \(cdUntil)）")")
                                                            .font(.system(size: 10.5, weight: .semibold))
                                                            .foregroundColor(DS.brandOrange)
                                                            .lineLimit(1)
                                                    } else {
                                                        Text(slotEmail.isEmpty ? (isActive ? "正在使用" : "就绪备用") : "\(slot) · \(isActive ? "正在使用" : "就绪备用")")
                                                            .font(.system(size: 10.5, weight: isActive ? .semibold : .regular))
                                                            .foregroundColor(isActive ? DS.brandPurple : .secondary)
                                                            .lineLimit(1)
                                                    }
                                                }
                                                Spacer(minLength: 2)
                                            }
                                        }
                                        .buttonStyle(.plain)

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
                                                .foregroundColor(.secondary)
                                        }
                                        .menuStyle(.borderlessButton)
                                        .fixedSize()
                                    }
                                    .padding(.horizontal, 12)
                                    .padding(.vertical, 10)
                                    .frame(maxWidth: .infinity, alignment: .leading)
                                    .background(RoundedRectangle(cornerRadius: 11, style: .continuous).fill(DS.cardBg))
                                    .overlay(RoundedRectangle(cornerRadius: 11, style: .continuous).stroke(isCooling ? DS.brandOrange.opacity(0.6) : (isActive ? DS.brandPurple.opacity(0.6) : DS.border), lineWidth: (isActive || isCooling) ? 1.4 : 1))
                                    .help(slotEmail.isEmpty ? slot : "\(slotEmail) (\(slot))")
                                }
                            }
                        }

                        if !unlinkedAgy.isEmpty {
                            VStack(alignment: .leading, spacing: 8) {
                                HStack(spacing: 8) {
                                    Text("尚未接入 Gemini App（\(unlinkedAgy.count) 个 AGY 账号）")
                                        .font(.system(size: 12.5, weight: .bold))
                                        .foregroundColor(.primary)
                                    Text("在 Gemini 点「+ 添加账号」补登后点上方「同步资产」，MCP 与 15 目录自动就位")
                                        .font(.system(size: 11))
                                        .foregroundColor(.secondary)
                                        .lineLimit(1)
                                    Spacer()
                                }
                                LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 10), count: 3), alignment: .leading, spacing: 8) {
                                    ForEach(unlinkedAgy) { item in
                                        let tier = (item.tier ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
                                        HStack(spacing: 8) {
                                            Image(systemName: "plus.circle.dashed")
                                                .font(.system(size: 14))
                                                .foregroundColor(DS.brandOrange)
                                            VStack(alignment: .leading, spacing: 1.5) {
                                                HStack(spacing: 4) {
                                                    Text(item.label)
                                                        .font(.system(size: 11.5, weight: .semibold, design: .monospaced))
                                                        .foregroundColor(.primary)
                                                        .lineLimit(1)
                                                    if !tier.isEmpty {
                                                        Text(tier)
                                                            .font(.system(size: 8.5, weight: .bold))
                                                            .foregroundColor(tier == "FREE" ? .secondary : DS.brandOrange)
                                                            .padding(.horizontal, 4.5)
                                                            .padding(.vertical, 1)
                                                            .background(Capsule().fill((tier == "FREE" ? Color.secondary : DS.brandOrange).opacity(0.12)))
                                                    }
                                                }
                                                Text(item.email)
                                                    .font(.system(size: 10, design: .monospaced))
                                                    .foregroundColor(.secondary)
                                                    .lineLimit(1)
                                                    .truncationMode(.middle)
                                            }
                                            Spacer(minLength: 2)
                                        }
                                        .padding(.horizontal, 10)
                                        .padding(.vertical, 7)
                                        .frame(maxWidth: .infinity, alignment: .leading)
                                        .background(RoundedRectangle(cornerRadius: 9, style: .continuous).fill(DS.brandOrange.opacity(0.05)))
                                        .overlay(RoundedRectangle(cornerRadius: 9, style: .continuous).stroke(DS.brandOrange.opacity(0.25), style: StrokeStyle(lineWidth: 1, dash: [4, 3])))
                                    }
                                }
                            }
                            .padding(.top, 6)
                        }
                    }
                } else {
                    VStack(alignment: .leading, spacing: 10) {
                        HStack(spacing: 8) {
                            Text("快捷切换（\(accounts.count)）")
                                .font(.system(size: 14, weight: .bold))
                            Text("独立沙箱 · 切号自动更新 HANDOFF_GEMINI.md")
                                .font(.system(size: 11.5))
                                .foregroundColor(.secondary)
                            Spacer()
                        }

                        if accounts.isEmpty {
                            VStack(spacing: 10) {
                                Image(systemName: "sparkles.rectangle.stack")
                                    .font(.system(size: 28))
                                    .foregroundColor(DS.brandPurple.opacity(0.6))
                                Text("暂无 Gemini App 账号实例")
                                    .font(.headline)
                                Text("点击右上角「添加账号」，为每个 Google 账号生成独立沙箱与免重登启动器。")
                                    .font(.caption)
                                    .foregroundColor(.secondary)
                            }
                            .frame(maxWidth: .infinity)
                            .padding(32)
                            .background(RoundedRectangle(cornerRadius: 13, style: .continuous).fill(DS.cardBg))
                            .overlay(RoundedRectangle(cornerRadius: 13, style: .continuous).stroke(DS.border, lineWidth: 1))
                        } else {
                            LazyVGrid(columns: cardColumns, alignment: .leading, spacing: 14) {
                                ForEach(Array(accounts.prefix(4))) { acc in
                                    GeminiAccountCard(acc: acc, isBusy: store.isBusy, compact: false) {
                                        store.switchGeminiTo(acc.id)
                                    }
                                }
                            }
                        }
                    }
                }

                // Gemini App 最近自动生成的任务目录（~/.gemini/tasks/c_*）
                if !recentTasks.isEmpty {
                    VStack(alignment: .leading, spacing: 10) {
                        HStack(spacing: 8) {
                            Text("Gemini 最近任务目录（~/.gemini/tasks）")
                                .font(.system(size: 13.5, weight: .bold))
                            Text("点击在访达打开，核对旧账号产物位置")
                                .font(.system(size: 11.5))
                                .foregroundColor(.secondary)
                            Spacer()
                        }
                        LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 10), count: 3), spacing: 10) {
                            ForEach(recentTasks) { t in
                                Button {
                                    NSWorkspace.shared.open(URL(fileURLWithPath: t.path))
                                } label: {
                                    HStack(spacing: 8) {
                                        Image(systemName: "folder.fill")
                                            .font(.system(size: 12))
                                            .foregroundColor(DS.brandPurple.opacity(0.8))
                                        VStack(alignment: .leading, spacing: 2) {
                                            Text(t.id)
                                                .font(.system(size: 11.5, weight: .semibold, design: .monospaced))
                                                .foregroundColor(.primary)
                                                .lineLimit(1)
                                            Text(t.files.isEmpty ? "\(t.updated_at) · 空目录" : "\(t.updated_at) · \(t.files.joined(separator: ", "))")
                                                .font(.system(size: 10.5))
                                                .foregroundColor(.secondary)
                                                .lineLimit(1)
                                        }
                                        Spacer(minLength: 4)
                                    }
                                    .padding(.horizontal, 11)
                                    .padding(.vertical, 8.5)
                                    .frame(maxWidth: .infinity, alignment: .leading)
                                    .background(RoundedRectangle(cornerRadius: 9, style: .continuous).fill(DS.cardBg))
                                    .overlay(RoundedRectangle(cornerRadius: 9, style: .continuous).stroke(DS.border, lineWidth: 1))
                                }
                                .buttonStyle(.plain)
                            }
                        }
                    }
                }

                // 3 步接力引导条
                HStack(spacing: 10) {
                    Label("3 步无缝接力", systemImage: "sparkles")
                        .foregroundColor(DS.brandPurple)
                        .font(.system(size: 11.5, weight: .bold))
                        .fixedSize()
                    Text("① 点「生成交接单 & 复制续接词」 → ② 切到新账号（原生或隔离均可） → ③ 直接 Cmd+V 连回原工作区继续")
                        .font(.system(size: 11.5))
                        .foregroundColor(.secondary)
                        .lineLimit(2)
                    Spacer(minLength: 0)
                }
                .padding(.horizontal, 14)
                .padding(.vertical, 11)
                .background(RoundedRectangle(cornerRadius: 10, style: .continuous).fill(DS.cardBg))
                .overlay(RoundedRectangle(cornerRadius: 10, style: .continuous).stroke(DS.border, lineWidth: 1))
            }
            .padding(22)
        }
        .background(DS.canvasBg)
        .onAppear { store.refreshGemini(showFeedback: false) }
        .sheet(isPresented: $showAddSheet) {
            GeminiAddAccountSheet(store: store, isPresented: $showAddSheet)
        }
    }
}

// MARK: - 2. Gemini App 独立账号池页（对标反重力账号池：搜索 + 网格/紧凑/列表三视图，轻松管理 10+ 账号）
struct GeminiAccountsView: View {
    @ObservedObject var store: SwitchStore
    @State private var searchText: String = ""
    @State private var layoutMode: Int = 0 // 0=网格 1=紧凑 2=列表
    @State private var showAddSheet: Bool = false

    var body: some View {
        let accounts = store.geminiStatus?.accounts ?? []
        let filtered = accounts.filter { acc in
            let q = searchText.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
            if q.isEmpty { return true }
            return acc.id.lowercased().contains(q)
                || acc.label.lowercased().contains(q)
                || acc.note.lowercased().contains(q)
        }
        let installed = store.geminiStatus?.app.installed ?? false

        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                // 顶部标题 + 搜索 + 三视图切换 + 添加按钮
                HStack(spacing: 10) {
                    VStack(alignment: .leading, spacing: 3) {
                        HStack(spacing: 8) {
                            Text("Gemini 账号池")
                                .font(.system(size: 19, weight: .bold))
                                .lineLimit(1)
                            Text("共 \(accounts.count) 个")
                                .font(.system(size: 11, weight: .semibold))
                                .foregroundColor(DS.brandPurple)
                                .padding(.horizontal, 8)
                                .padding(.vertical, 2.5)
                                .background(Capsule().fill(DS.brandPurple.opacity(0.12)))
                        }
                        Text("独立沙箱隔离 · 支持多账号检索与三视图切换")
                            .font(.system(size: 11.5))
                            .foregroundColor(.secondary)
                    }

                    Spacer(minLength: 10)

                    HStack(spacing: 6) {
                        Image(systemName: "magnifyingglass")
                            .font(.system(size: 11.5))
                            .foregroundColor(.secondary)
                        TextField("搜索账号 / 备注...", text: $searchText)
                            .textFieldStyle(.plain)
                            .font(.system(size: 12))
                            .frame(width: 150)
                        if !searchText.isEmpty {
                            Button { searchText = "" } label: {
                                Image(systemName: "xmark.circle.fill")
                                    .font(.system(size: 11))
                                    .foregroundColor(.secondary)
                            }
                            .buttonStyle(.plain)
                        }
                    }
                    .padding(.horizontal, 10)
                    .padding(.vertical, 6)
                    .background(RoundedRectangle(cornerRadius: 8, style: .continuous).fill(DS.cardBg))
                    .overlay(RoundedRectangle(cornerRadius: 8, style: .continuous).stroke(DS.border, lineWidth: 1))

                    Picker("", selection: $layoutMode) {
                        Image(systemName: "square.grid.2x2").tag(0)
                        Image(systemName: "rectangle.grid.3x2").tag(1)
                        Image(systemName: "list.bullet").tag(2)
                    }
                    .pickerStyle(.segmented)
                    .frame(width: 96)

                    Button(action: { showAddSheet = true }) {
                        Label("添加账号", systemImage: "plus")
                            .lineLimit(1)
                            .fixedSize()
                    }
                    .buttonStyle(PrimaryPillButtonStyle(compact: true, tint: DS.brandPurple))
                    .disabled(store.isBusy || !installed)
                }

                if filtered.isEmpty {
                    VStack(spacing: 10) {
                        Image(systemName: "person.2.slash")
                            .font(.system(size: 28))
                            .foregroundColor(.secondary)
                        Text(accounts.isEmpty ? "暂无 Gemini 账号实例" : "未找到匹配的 Gemini 账号")
                            .font(.system(size: 13.5, weight: .semibold))
                        Text(accounts.isEmpty ? "点击右上角「添加账号」创建独立沙箱实例" : "请调整搜索关键词")
                            .font(.system(size: 11.5))
                            .foregroundColor(.secondary)
                    }
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 60)
                    .background(RoundedRectangle(cornerRadius: 13, style: .continuous).fill(DS.cardBg))
                    .overlay(RoundedRectangle(cornerRadius: 13, style: .continuous).stroke(DS.border, lineWidth: 1))
                } else if layoutMode == 2 {
                    LazyVStack(spacing: 8) {
                        ForEach(filtered) { acc in
                            GeminiAccountRow(acc: acc, isBusy: store.isBusy) {
                                store.switchGeminiTo(acc.id)
                            }
                        }
                    }
                } else {
                    let cols = Array(repeating: GridItem(.flexible(), spacing: 12), count: layoutMode == 0 ? 2 : 3)
                    LazyVGrid(columns: cols, alignment: .leading, spacing: 12) {
                        ForEach(filtered) { acc in
                            GeminiAccountCard(acc: acc, isBusy: store.isBusy, compact: layoutMode == 1) {
                                store.switchGeminiTo(acc.id)
                            }
                        }
                    }
                }
            }
            .padding(22)
        }
        .background(DS.canvasBg)
        .onAppear { store.refreshGemini(showFeedback: false) }
        .sheet(isPresented: $showAddSheet) {
            GeminiAddAccountSheet(store: store, isPresented: $showAddSheet)
        }
    }
}
